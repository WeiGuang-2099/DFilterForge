"""Write the list-consistency readings from the committed scores.

``docs/decisions/list-consistency.md`` registers every number here, and holds
where this file and it differ. The rows are the base model, the three SFT
adapters and the three list-consistent ones (``lcs``). They answered the test
set and both field sets under the ranker's lists, and the field sets again
under lists with each needed name's membership flipped. Every reading is a
difference of two arms, paired by case and seed by seed, on the SFT
headline's estimator, which comes from the script that registers it, loaded
by path. It stands only if every row of the one arm lies on that side of
every row of the other. What the note describes without reading it stands
under ``described``.

A row answers through its registered run or, after an outage, that run's
``-r2`` re-run, never both. A lost row must be named with a reason in
``docs/results/list-consistency/not-run.json``; each reading that needs it is
then "not run". A run must have been sent with the settings, prices, host and
call options of its set's published base run, its model id apart, on the
pinned fingerprint, and with that run's prompts or with the flipped ones. A
list-consistent adapter must have been trained as its seed's SFT adapter was,
the lists apart.

``--check`` rebuilds ``docs/results/list-consistency/reading.json`` and
compares it byte for byte. Until the first new run is scored there is nothing
to read, and it only checks that no reading is committed. Exit 0 on success,
1 on a mismatch, 2 when a run is missing or was not sent as registered.
"""

# The rebuild's command line and report are those of the other readings.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Field
from pydantic import ValidationError

from dfilterforge.answer_classes import fields
from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.field_cases import load_cases
from dfilterforge.field_cases import NEW
from dfilterforge.field_cases import SEEN
from dfilterforge.full_lists import FLIPPED_LISTS_PATH
from dfilterforge.intent_ir import FrozenModel
from dfilterforge.score_summary import BOOTSTRAP_RESAMPLES
from dfilterforge.score_summary import BOOTSTRAP_SEED
from dfilterforge.score_summary import case_means
from dfilterforge.score_summary import HIGH_PERCENTILE
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import LOW_PERCENTILE
from dfilterforge.score_summary import MIN_DISCORDANT_CASES
from dfilterforge.score_summary import OutcomeV1


def _load(name: str) -> ModuleType:
    """Loads one script from this directory by path."""
    spec = importlib.util.spec_from_file_location(
        f"list_consistency_{name}", Path(__file__).with_name(f"{name}.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"scripts/{name}.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The field sets' runs, and through this script the headline's estimator; and
# how an answer is said to use a name.
field_reading = _load("field_reading")
list_reading = _load("list_reading")
headline: ModuleType = field_reading.headline

_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "list-consistency/1.0"
RESULTS = _ROOT / "docs" / "results"
FOLDER = Path("list-consistency")
OUTPUT = FOLDER / "reading.json"
NOT_RUN = FOLDER / "not-run.json"
SNAP = FOLDER / "name-snap.json"
NOT_RUN_WORD = "not run"
CONDITION: str = headline.CONDITION
SEEDS: tuple[int, ...] = tuple(headline.SEEDS)
ROWS = (
    "base",
    *(f"{arm}-s{seed}" for arm in ("sft", "lcs") for seed in SEEDS),
)
# The day the prompt sets were made, which each new run id carries.
PREPARED = "2026-12-31"
FINGERPRINT = "vllm-0.21.0-84f508c7"
ABOVE, BELOW, INCONCLUSIVE = "above 0", "below 0", "inconclusive"
OVERLAP = "rows overlap, no conclusion"
OPEN = "open"
# The uses a list effect is made of: under the list that holds the name, and
# under the one that lacks it.
PARTS = ("use_when_listed", "use_when_unlisted")
# What every run must have sent as its set's published base run did.
_SENT_AS_BASE = tuple(
    "prices endpoint_host max_attempts min_interval_seconds".split()
)
# What an adapter's training manifest must share with its SFT twin's.
_TRAINED_ALIKE = tuple(
    "mode model tokenizer seed recipe checkpoint steps epochs device libraries"
    " rows completion_tokens".split()
)
_TRAINING_SET = "data/train/lcs-v1/sft-manifest.json"
# A case has two requests of two or three needed names, so four or six
# effects. Twelfths keep each case's mean whole, and equal means equal.
_WHOLE = 12
_MISMATCH = 1
_FAILURE = 2

Items = Mapping[str, ItemOutcomeV1]
Shares = dict[str, float]
Test = Callable[[ItemOutcomeV1], bool]


class Reading(NamedTuple):
    """One registered reading: the first arm minus the second.

    A ``check`` follows counts that were public when it was registered.
    """

    kind: Literal["primary", "secondary", "check"]
    split: str
    measure: str
    arms: tuple[str, str]
    expected: str


_NEW_MINUS_SFT = ("lcs", "sft")
READINGS = (
    Reading("primary", NEW, "covered_strong_exact", _NEW_MINUS_SFT, ABOVE),
    Reading("primary", NEW, "list_effect", _NEW_MINUS_SFT, ABOVE),
    Reading("secondary", NEW, "covered_unknown_name", _NEW_MINUS_SFT, BELOW),
    Reading(
        "secondary", NEW, "covered_strong_exact", ("lcs", "snapped-sft"), OPEN
    ),
    Reading(
        "secondary",
        NEW,
        "covered_strong_exact",
        ("snapped-lcs", "snapped-sft"),
        OPEN,
    ),
    Reading("secondary", "test", "strong_exact", _NEW_MINUS_SFT, OPEN),
    Reading("secondary", SEEN, "list_effect", _NEW_MINUS_SFT, OPEN),
    Reading("check", NEW, "list_effect", ("sft", "base"), BELOW),
    Reading("check", SEEN, "list_effect", ("sft", "base"), BELOW),
)


def run_ids(split: str, flipped: bool = False) -> dict[str, str]:
    """Each row's registered run on one prompt set."""

    def new(row: str) -> str:
        tag = "" if row == "base" else f"-{row}"
        flip = "-flip" if flipped else ""
        return f"{split}-qwen3-1.7b{tag}{flip}-{PREPARED}"

    rows = {row: new(row) for row in ROWS}
    if flipped:
        return rows
    if split in FIELD_SPLITS:
        known = field_reading.run_ids(split)
    else:
        known = {"base": headline.BASE}
        known |= {f"s{seed}": run for seed, run in headline.SEEDS.items()}
        if split == "dev":
            known = {
                row: run.replace("test-", "dev-", 1)
                for row, run in known.items()
            }
    rows["base"] = known["base"]
    return rows | {f"sft-s{seed}": known[f"s{seed}"] for seed in SEEDS}


def new_runs() -> list[str]:
    """Every run this slice registers."""
    asked = [run_ids(split) for split in ("dev", "test", *FIELD_SPLITS)]
    return [
        *(run for ids in asked for row, run in ids.items() if row[:3] == "lcs"),
        *(
            run
            for split in FIELD_SPLITS
            for run in run_ids(split, True).values()
        ),
    ]


def rerun_id(run: str) -> str:
    """The id of a run's outage re-run, ``-r2`` after its tags."""
    return f"{run.removesuffix(f'-{PREPARED}')}-r2-{PREPARED}"


class NotRunV1(FrozenModel):
    """The committed reason each lost row's registered run was not run."""

    schema_version: Literal["list-consistency-not-run/1.0"]
    runs: dict[str, Annotated[str, Field(min_length=1)]] = Field(min_length=1)


def _not_run(results: Path) -> dict[str, str]:
    """The recorded reasons by registered run id; none without a record.

    Raises:
        DFilterForgeError: The record cannot be read or names another run.
    """
    path = results / NOT_RUN
    if not path.exists():
        return {}
    try:
        record = NotRunV1.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        raise DFilterForgeError(
            "not_run_invalid", f"{NOT_RUN} is not a not-run record"
        ) from None
    unknown = sorted(set(record.runs) - set(new_runs()))
    if unknown:
        raise DFilterForgeError(
            "not_run_invalid", f"{NOT_RUN} names other runs: {unknown}"
        )
    return dict(record.runs)


def _resolve(results: Path, run: str, reasons: Mapping[str, str]) -> str | None:
    """The run that answers for a row; None for one recorded not run.

    Raises:
        DFilterForgeError: A run and its re-run are both scored, or a run
            is scored though recorded not run, or neither.
    """
    scored = [
        name
        for name in (run, rerun_id(run))
        if (results / name / "scored").is_dir()
    ]
    if len(scored) + (run in reasons) != 1:
        raise DFilterForgeError(
            "run_not_resolved",
            f"{run} needs one scored run or one reason, not {scored}",
        )
    return scored[0] if scored else None


@dataclass(frozen=True)
class Pass:
    """One row's committed answers to one prompt set.

    Attributes:
        run: The run id.
        manifest: The run manifest, as plain data.
        prompts: The bytes of the C4 prompt file it answered.
        listed: The names each prompt's list shows, by item id.
        prints: The fingerprints its completed replies carry.
        used: The names each answer uses, by item id.
        items: Its ready C4 outcomes by item id.
    """

    run: str
    manifest: Mapping[str, Any]
    prompts: bytes
    listed: Mapping[str, frozenset[str]]
    prints: frozenset[str | None]
    used: Mapping[str, frozenset[str]]
    items: Items


def _read(results: Path, run: str) -> Pass:
    """Reads one published and scored run.

    Raises:
        DFilterForgeError: One of its files is missing.
    """
    folder = results / run
    try:
        manifest = (folder / "run_manifest.json").read_bytes()
        prompts = (folder / "prepared" / f"{CONDITION}.json").read_bytes()
        replies = (folder / "completions" / f"{CONDITION}.json").read_bytes()
        outcomes = (folder / "scored" / "outcomes.jsonl").read_text("utf-8")
    except OSError:
        raise DFilterForgeError(
            "run_not_scored", f"{run} is not published and scored"
        ) from None
    answers = json.loads(replies)["completions"]
    items = map(ItemOutcomeV1.model_validate_json, outcomes.splitlines())
    return Pass(
        run=run,
        manifest=json.loads(manifest),
        prompts=prompts,
        listed={
            prompt["item_id"]: frozenset(
                field["abbreviation"] for field in prompt["retrieved_fields"]
            )
            for prompt in json.loads(prompts)["prompts"]
        },
        prints=frozenset(
            answer["system_fingerprint"]
            for answer in answers
            if answer["status"] == "completed"
        ),
        used={
            answer["item_id"]: list_reading.used_names(1, answer)
            for answer in answers
        },
        items={
            item.item_id: item
            for item in items
            if item.condition == CONDITION and item.gold_status == "ready"
        },
    )


def _check_sent(
    row: str, sent: Pass, base: Pass, lists: Mapping[str, str] | None
) -> None:
    """Refuses a run not sent as registered.

    Args:
        row: The row it answers for.
        sent: The run.
        base: Its set's published base run.
        lists: The list arm its prompts must come from, or None if they
            must be the base run's own.

    Raises:
        DFilterForgeError: It answered other prompts or items, or sent other
            settings, prices, host or call options than its set's published
            base run, its model id apart, or a reply carries another
            fingerprint than the pinned one.
    """
    settings = dict(base.manifest["settings"])
    if row != "base":
        settings["model_id"] = f"qwen3-1.7b-{row}"
    checks = {
        "list arm": sent.manifest["prepare"].get("list_arm") == lists,
        "prompts": lists is not None or sent.prompts == base.prompts,
        "items": {i: item.case_id for i, item in sent.items.items()}
        == {i: item.case_id for i, item in base.items.items()},
        "settings": sent.manifest["settings"] == settings,
        "fingerprint": sent.prints == frozenset({FINGERPRINT}),
    }
    for name in _SENT_AS_BASE:
        checks[name] = sent.manifest[name] == base.manifest[name]
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise DFilterForgeError(
            "not_registered",
            f"{sent.run} was not sent as registered: {', '.join(failed)}",
        )


def _trained(results: Path, arm: str, seed: int) -> dict[str, Any]:
    """One adapter's training manifest, its data set's entries among the rest.

    Raises:
        DFilterForgeError: The manifest is not published.
    """
    path = Path(f"{arm}-v1", f"{arm}-v1-s{seed}", "run_manifest.json")
    try:
        manifest = json.loads((results / path).read_bytes())
    except OSError:
        raise DFilterForgeError(
            "training_not_published", f"{path.as_posix()} is missing"
        ) from None
    return manifest | manifest["dataset"]


def _check_trained(results: Path, seed: int) -> None:
    """Refuses a list-consistent adapter not trained as registered.

    Raises:
        DFilterForgeError: It saw another training set than the committed
            one, or differs from its seed's SFT adapter in something else
            than the lists, or a training manifest is missing.
    """
    sft, lcs = (_trained(results, arm, seed) for arm in ("sft", "lcs"))
    differ = [key for key in _TRAINED_ALIKE if sft[key] != lcs[key]]
    lines = json.loads((_ROOT / _TRAINING_SET).read_bytes())["files"]
    if lcs["lines_sha256"] != lines["sft.jsonl"]:
        differ.append("training set")
    if differ:
        raise DFilterForgeError(
            "not_registered",
            f"lcs-v1-s{seed} was not trained as registered: {differ}",
        )


def _passes(
    results: Path, split: str, flipped: bool, reasons: Mapping[str, str]
) -> dict[str, Pass]:
    """Every row's answers to one prompt set, the lost ones left out."""
    base = _read(results, run_ids(split)["base"])
    lists = None
    if flipped:
        digest = file_sha256(_ROOT / FLIPPED_LISTS_PATH)
        lists = {"name": "flipped", "lists_sha256": digest}
    found: dict[str, Pass] = {}
    for row, run in run_ids(split, flipped).items():
        name = _resolve(results, run, reasons) if run in new_runs() else run
        if name is None:
            continue
        found[row] = _read(results, name)
        _check_sent(row, found[row], base, lists)
        if row.startswith("lcs"):
            _check_trained(results, int(row.removeprefix("lcs-s")))
    return found


def _exact(item: ItemOutcomeV1) -> bool:
    return item.outcome is OutcomeV1.STRONG_EXACT


def _unknown_name(item: ItemOutcomeV1) -> bool:
    return item.error_code == "unknown_field"


def _shares(items: Items, keep: Test, hit: Test) -> Shares:
    """Per case, the share of its items that ``keep`` takes and ``hit`` is."""
    return case_means(
        [(i.case_id, float(keep(i) and hit(i))) for i in items.values()]
    )


def _names(case_ids: set[str]) -> dict[str, frozenset[str]]:
    """The names each field-set case's reference answer tests."""
    return {
        case.case_id: fields(case.expression)
        for case in load_cases()
        if case.case_id in case_ids
    }


def _under(
    ranked: Pass, flipped: Pass, item_id: str, name: str
) -> tuple[bool, bool]:
    """Whether the item's two answers use a name: under the list that holds
    it, and under the one that lacks it.

    Raises:
        DFilterForgeError: Both lists hold the name, or neither does.
    """
    held = [run for run in (ranked, flipped) if name in run.listed[item_id]]
    if len(held) != 1:
        raise DFilterForgeError(
            "list_not_flipped",
            f"{item_id}: {name} is in {len(held)} of the two lists",
        )
    lacks = flipped if held[0] is ranked else ranked
    return name in held[0].used[item_id], name in lacks.used[item_id]


def _effects(
    ranked: Pass,
    flipped: Pass,
    needed: Mapping[str, frozenset[str]],
    measure: str,
) -> Shares:
    """Each case's mean list effect or one of its ``PARTS``, in twelfths."""
    effects = dict.fromkeys(needed, 0.0)
    for item in ranked.items.values():
        names = needed[item.case_id]
        for name in names:
            held, lacking = _under(ranked, flipped, item.item_id, name)
            used = {PARTS[0]: held, PARTS[1]: lacking}
            effects[item.case_id] += used.get(measure, held - lacking) * (
                _WHOLE // (2 * len(names))
            )
    return effects


def _mean(rows: Sequence[Shares]) -> Shares:
    """The rows' case shares, averaged case by case."""
    return {
        case: sum(row[case] for row in rows) / len(rows) for case in rows[0]
    }


def _apart(
    reading: str, first: Sequence[float], second: Sequence[float]
) -> str:
    """The reading once each row of one arm has met each of the other.

    Above or below 0 stands only if no two rows of the two arms overlap; a
    tie is an overlap.
    """
    if reading == ABOVE and min(first) <= max(second):
        return OVERLAP
    if reading == BELOW and max(first) >= min(second):
        return OVERLAP
    return reading


def _paired(
    universe: Any,
    first: Shares,
    second: Shares,
    denominators: Shares,
    words: Sequence[str] | None,
) -> dict[str, Any]:
    """The estimator's difference, its two counts named for its sign.

    The headline calls them better cases; more unknown names are not.
    """
    told: dict[str, Any] = universe.paired(first, second, denominators, words)
    told["cases_up"] = told.pop("first_better_cases")
    told["cases_down"] = told.pop("second_better_cases")
    return told


def _compare(
    universe: Any,
    shares: Mapping[str, Shares],
    arms: tuple[str, str],
    denominators: Shares,
) -> dict[str, Any]:
    """The first arm minus the second, seed by seed, and its reading.

    The base row stands against every seed. A row that was not run leaves
    the reading not run.
    """
    names = [
        [arm if arm == "base" else f"{arm}-s{seed}" for seed in SEEDS]
        for arm in arms
    ]
    if not {*names[0], *names[1]} <= shares.keys():
        return {"reading": NOT_RUN_WORD}
    first, second = ([shares[row] for row in side] for side in names)
    mean = _paired(
        universe,
        _mean(first),
        _mean(second),
        denominators,
        (ABOVE, BELOW, INCONCLUSIVE),
    )
    # The shares are whole multiples of a power of two or whole twelfths, so
    # these sums are exact and equal rows tie.
    levels = [
        [sum(row[case] for case in denominators) for row in side]
        for side in (first, second)
    ]
    return {
        "rows": {
            row: universe.rate(shares[row], denominators).value
            for side in names
            for row in side
        },
        "seeds": [
            {"seed": seed, **_paired(universe, one, other, denominators, None)}
            for seed, one, other in zip(SEEDS, first, second, strict=True)
        ],
        "mean": mean,
        "reading": _apart(mean.pop("reading"), *levels),
    }


@dataclass(frozen=True)
class Set:
    """One set's rows, ready to compare.

    Attributes:
        universe: Its cases and their resample vectors.
        ranked: Each row's answers under the ranker's lists.
        flipped: The same under the flipped lists; none on dev and test.
        covered: The items whose ranker's list holds every needed name.
        needed: The names each case's reference answer tests; none on dev
            and test.
    """

    universe: Any
    ranked: Mapping[str, Pass]
    flipped: Mapping[str, Pass]
    covered: frozenset[str]
    needed: Mapping[str, frozenset[str]]

    def covers(self, item: ItemOutcomeV1) -> bool:
        """Whether the ranker's list holds every name the item needs."""
        return item.item_id in self.covered

    def names(self) -> list[str]:
        """Every name some case of the set needs."""
        return sorted(frozenset[str]().union(*self.needed.values()))

    def weights(self, keep: Test) -> Shares:
        """The share of each case's items ``keep`` takes, zeros left out."""
        items = self.ranked["base"].items
        taken = _shares(items, keep, lambda _: True)
        return {case: share for case, share in taken.items() if share}


def read_set(results: Path, split: str, reasons: Mapping[str, str]) -> Set:
    """Reads one set's rows under both kinds of list.

    Args:
        results: The ``docs/results`` directory.
        split: ``dev``, ``test`` or a field set.
        reasons: Why each run that was not made was not, by run id.

    Raises:
        DFilterForgeError: A run is missing without a reason, or was not
            sent as registered.
    """
    ranked = _passes(results, split, False, reasons)
    base = ranked["base"].items
    flipped: dict[str, Pass] = {}
    needed: dict[str, frozenset[str]] = {}
    if split in FIELD_SPLITS:
        flipped = _passes(results, split, True, reasons)
        needed = _names({item.case_id for item in base.values()})
    return Set(
        universe=headline.Universe(base),
        ranked=ranked,
        flipped=flipped,
        covered=frozenset(
            key
            for key, item in base.items()
            if item.retrieved_gold_field_count == item.gold_field_count
        ),
        needed=needed,
    )


def _snapped(results: Path, ranked: Mapping[str, Pass]) -> dict[str, Items]:
    """The adapters' rows with each snapped answer's outcome in its place.

    Raises:
        DFilterForgeError: The snapped scores lack one of the runs.
    """
    path = results / SNAP
    runs: dict[str, Any] = {}
    if path.is_file():
        runs = json.loads(path.read_bytes())["runs"]
    found: dict[str, Items] = {}
    for row, sent in ranked.items():
        if row == "base":
            continue
        if sent.run not in runs:
            raise DFilterForgeError(
                "snap_not_current", f"{SNAP.as_posix()} lacks {sent.run}"
            )
        became = {
            key: OutcomeV1(answer["protocol"]["outcome"])
            for key, answer in runs[sent.run]["answers"].items()
        }
        found[f"snapped-{row}"] = {
            key: item.model_copy(
                update={"outcome": became.get(key, item.outcome)}
            )
            for key, item in sent.items.items()
        }
    return found


def compare(
    results: Path,
    found: Set,
    measure: str,
    arms: tuple[str, str],
    without: str | None = None,
) -> dict[str, Any]:
    """Two arms' difference on one measure of one set, read.

    Args:
        results: The ``docs/results`` directory, for the snapped answers.
        found: The set.
        measure: ``strong_exact`` on every request, ``covered_strong_exact``
            or ``covered_unknown_name`` on the covered ones, or
            ``list_effect`` or one of its ``PARTS``.
        arms: The first arm and the one subtracted from it: ``base``,
            ``sft``, ``lcs`` or, for strong exact, ``snapped-sft`` or
            ``snapped-lcs``.
        without: A needed name whose requests are left out, on a field set.
    """

    def keep(item: ItemOutcomeV1) -> bool:
        left = without is None or without not in found.needed[item.case_id]
        return left and (
            not measure.startswith("covered") or found.covers(item)
        )

    if measure in ("list_effect", *PARTS):
        # A case's requests need the same names, so whole cases are left out.
        denominators = dict.fromkeys(found.weights(keep), float(_WHOLE))
        shares = {
            row: _effects(found.ranked[row], sent, found.needed, measure)
            for row, sent in found.flipped.items()
            if row in found.ranked
        }
    else:
        rows: dict[str, Items] = {
            row: sent.items for row, sent in found.ranked.items()
        }
        if arms[1].startswith("snapped"):
            rows |= _snapped(results, found.ranked)
        hit = _unknown_name if measure.endswith("unknown_name") else _exact
        denominators = found.weights(keep)
        shares = {row: _shares(items, keep, hit) for row, items in rows.items()}
    return _compare(found.universe, shares, arms, denominators)


def _counts(items: Items, keep: Test) -> dict[str, int]:
    """The kept items by outcome, unknown names apart from other faults."""
    return dict(
        Counter(
            "unknown_name" if _unknown_name(item) else item.outcome.value
            for item in items.values()
            if keep(item)
        )
    )


def _use(
    ranked: Pass | None, flipped: Pass | None, found: Set
) -> dict[str, Any]:
    """How many needed names a row uses, by whether its list holds them."""
    use: dict[str, Any] = {}
    for lists, sent in (("ranked", ranked), ("flipped", flipped)):
        if sent is None:
            continue
        counts = {"listed": [0, 0], "unlisted": [0, 0]}
        for item in sent.items.values():
            for name in found.needed[item.case_id]:
                key = (
                    "listed"
                    if name in sent.listed[item.item_id]
                    else "unlisted"
                )
                counts[key][0] += name in sent.used[item.item_id]
                counts[key][1] += 1
        use[lists] = {
            key: dict(zip(("used", "of"), pair)) for key, pair in counts.items()
        }
    if ranked is not None and flipped is not None:
        use["list_effect"] = found.universe.rate(
            _effects(ranked, flipped, found.needed, "list_effect"),
            dict.fromkeys(found.universe.case_ids, float(_WHOLE)),
        ).model_dump()
    return use


def _described_set(found: Set) -> list[dict[str, Any]]:
    """Every row of one set: its rate, its outcomes and the names it uses."""
    rows: list[dict[str, Any]] = []
    for lists, passes in (("ranked", found.ranked), ("flipped", found.flipped)):
        for row, sent in passes.items():
            rate = found.universe.rate(
                _shares(sent.items, lambda _: True, _exact), found.universe.ones
            )
            told: dict[str, Any] = {
                "lists": lists,
                "row": row,
                "run": sent.run,
                "strong_exact": rate.model_dump(),
                "outcomes": {
                    "covered": _counts(sent.items, found.covers),
                    "not_covered": _counts(
                        sent.items, lambda item: not found.covers(item)
                    ),
                },
            }
            # Once a row, beside its ranker's lists unless that run is lost.
            if found.needed and (lists == "ranked" or row not in found.ranked):
                told["needed_names"] = _use(
                    found.ranked.get(row), found.flipped.get(row), found
                )
            rows.append(told)
    return rows


def _by_field(found: Set) -> dict[str, Any]:
    """Each row's exact and unknown-name answers to one field's requests.

    Only the covered requests that need the field count.
    """
    told: dict[str, Any] = {}
    for name in found.names():

        def needs(item: ItemOutcomeV1, name: str = name) -> bool:
            return found.covers(item) and name in found.needed[item.case_id]

        told[name] = {
            "requests": sum(map(needs, found.ranked["base"].items.values())),
            "rows": {
                row: {
                    "strong_exact": sum(
                        needs(i) and _exact(i) for i in sent.items.values()
                    ),
                    "unknown_name": sum(
                        needs(i) and _unknown_name(i)
                        for i in sent.items.values()
                    ),
                }
                for row, sent in found.ranked.items()
            },
        }
    return told


def _read_out(results: Path, found: Set, reading: Reading) -> dict[str, Any]:
    """One reading, with the parts of a list effect beside it.

    A primary reading is taken again with each needed field's requests left
    out in turn.
    """
    asked = (results, found, reading.measure, reading.arms)
    told = {**reading._asdict(), **compare(*asked)}
    if reading.measure == "list_effect":
        told["parts"] = {
            part: compare(results, found, part, reading.arms).get("mean")
            for part in PARTS
        }
    if reading.kind == "primary":
        told["without_field"] = {
            name: compare(*asked, without=name) for name in found.names()
        }
    return told


def build(results: Path) -> dict[str, Any]:
    """Computes every reading and table from the committed scores.

    Raises:
        DFilterForgeError: A run is missing without a reason or was not
            sent as registered, or a flipped list is not one.
    """
    reasons = _not_run(results)
    sets = {
        split: read_set(results, split, reasons)
        for split in ("dev", "test", *FIELD_SPLITS)
    }
    sources = [
        Path(sent.run, name)
        for found in sets.values()
        for passes in (found.ranked, found.flipped)
        for sent in passes.values()
        for name in ("scored/outcomes.jsonl", f"completions/{CONDITION}.json")
    ]
    sources += [SNAP, *([NOT_RUN] if reasons else [])]
    return {
        "schema_version": SCHEMA_VERSION,
        "post_hoc": True,
        "condition": CONDITION,
        "bootstrap": {
            "seed": BOOTSTRAP_SEED,
            "resamples": BOOTSTRAP_RESAMPLES,
            "low_percentile": LOW_PERCENTILE,
            "high_percentile": HIGH_PERCENTILE,
            "min_discordant_cases": MIN_DISCORDANT_CASES,
        },
        "fingerprint": FINGERPRINT,
        "not_run": reasons,
        "readings": [
            {
                "number": number,
                **_read_out(results, sets[reading.split], reading),
            }
            for number, reading in enumerate(READINGS, 1)
        ],
        "described": {
            "items": {
                split: {
                    "all": len(found.ranked["base"].items),
                    "covered": len(found.covered),
                }
                for split, found in sets.items()
            },
            "rows": {
                split: _described_set(found) for split, found in sets.items()
            },
            f"{NEW}_by_field": _by_field(sets[NEW]),
        },
        "sources": {
            f"docs/results/{path.as_posix()}": file_sha256(results / path)
            for path in sources
        },
    }


def started(results: Path) -> bool:
    """Whether a run of this slice is scored or recorded not run."""
    return (results / NOT_RUN).exists() or any(
        (results / name / "scored").is_dir()
        for run in new_runs()
        for name in (run, rerun_id(run))
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the readings; returns the exit status."""
    parser = argparse.ArgumentParser(
        description="Read the list-consistent runs."
    )
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    output = args.results / OUTPUT
    data = None
    try:
        if started(args.results):
            document = build(args.results)
            # Bytes, so a Windows checkout writes and compares what CI does.
            data = (canonical_json(document) + "\n").encode("utf-8")
            for reading in document["readings"]:
                print(f"reading {reading['number']}: {reading['reading']}")
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    if data is not None and not args.check:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        return 0
    if (output.read_bytes() if output.is_file() else None) == data:
        return 0
    print(f"{output} differs from its rebuild", file=sys.stderr)
    return _MISMATCH


if __name__ == "__main__":
    sys.exit(main())
