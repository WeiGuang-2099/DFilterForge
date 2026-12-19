"""Read the field generalization sets from their committed scores.

Each set gets one registered reading (``docs/protocol.md``, Field
generalization, 2026-12-19; ``docs/decisions/field-generalization.md``):
the three SFT seeds' mean C4 strong exact minus the base row's, on the SFT
headline's case-paired estimator and reading rule, then the preference
stage's seed guard. Set A, ``seenfield``, composes the training fields in
ways training never saw; set B, ``newfield``, uses only fields no training
atom uses. The estimator and the guard come from the scripts that register
them, loaded by path: ``scripts/sft_headline.py``'s ``Universe`` and
``scripts/dpo_power.py``'s ``guard``. Each seed's difference is shown and
enters only through the guard. Shown and never read: every row's rate,
A's mean gain minus B's (a point alone, since the sets share no case),
each set by retrieval coverage, and set B by field.

A row answers through its registered run or, after an outage, that run's
``-r2`` re-run, never both. A set whose row has neither is reported not
run, but only when ``docs/results/field-v1/not-run.json`` names the row's
registered run with a reason. Every run read must have sent the settings,
prices, endpoint host and call options of its row's 2026-10-07 test pass,
and every completed reply of every run read must carry one fingerprint.

``--check`` rebuilds ``docs/results/field-v1/reading.json`` and compares it
byte for byte. Exit 0 on success, 1 on a mismatch, 2 when a row is neither
scored nor recorded not run, a run was not sent as registered, its summary
reports another C4 rate, or the rows of a set answer different items.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Collection, Mapping, Sequence
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Annotated, Any, Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.field_cases import load_cases
from dfilterforge.field_cases import load_manifest
from dfilterforge.field_cases import NEW
from dfilterforge.field_cases import SEEN
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.score_summary import BOOTSTRAP_RESAMPLES
from dfilterforge.score_summary import BOOTSTRAP_SEED
from dfilterforge.score_summary import case_means
from dfilterforge.score_summary import HIGH_PERCENTILE
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import LOW_PERCENTILE
from dfilterforge.score_summary import MIN_DISCORDANT_CASES
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.score_summary import ScoreSummaryV1


def _load(name: str) -> ModuleType:
    """Loads one registering script from this directory by path."""
    spec = importlib.util.spec_from_file_location(
        f"field_reading_{name}", Path(__file__).with_name(f"{name}.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"scripts/{name}.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The SFT headline's estimator, and through the power script the seed
# guard and the reading words the guard expects.
headline = _load("sft_headline")
power = _load("dpo_power")
CONDITION: str = headline.CONDITION
STRATA: Mapping[str, Callable[[ItemOutcomeV1], bool]] = headline.STRATA
WORDS: tuple[str, str, str] = power.WORDS

SCHEMA_VERSION = "field-reading/1.0"
RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
OUTPUT = Path("field-v1") / "reading.json"
NOT_RUN = Path("field-v1") / "not-run.json"
NOT_RUN_WORD = "not run"
# The date both prompt sets were prepared, which every run id carries.
PREPARED = "2026-12-19"
SEEDS = (17, 42, 2026)
_TAGS = {"base": "", **{f"s{seed}": f"-sft-s{seed}" for seed in SEEDS}}
# What a field run must have sent as its row's 2026-10-07 test pass did.
_SENT_AS_TEST = tuple(
    "settings prices endpoint_host max_attempts min_interval_seconds".split()
)

Keep = Callable[[ItemOutcomeV1], bool]
Items = dict[str, ItemOutcomeV1]
Shares = dict[str, float]
_FAILURE = 2
_MISMATCH = 1


def run_ids(split: str) -> dict[str, str]:
    """A set's run ids: the base row's under "base", each seed's under s<N>."""
    return {
        row: f"{split}-qwen3-1.7b{tag}-{PREPARED}" for row, tag in _TAGS.items()
    }


def rerun_id(run: str) -> str:
    """The id of a run's outage re-run, ``-r2`` after its tags."""
    return f"{run.removesuffix(f'-{PREPARED}')}-r2-{PREPARED}"


def row_test_pass(row: str) -> str:
    """The 2026-10-07 test pass whose settings a row's field runs send."""
    return f"test-qwen3-1.7b{_TAGS[row]}-2026-10-07"


class NotRunV1(BaseModel):
    """The committed reason each lost row's registered run was not run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["field-not-run/1.0"]
    runs: dict[str, Annotated[str, Field(min_length=1)]] = Field(min_length=1)


def _not_run(results: Path) -> dict[str, str]:
    """The recorded reasons by registered run id; none without a record.

    Raises:
        DFilterForgeError: The record cannot be read or names a run that
            is not a registered field run.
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
    registered = {
        run for split in FIELD_SPLITS for run in run_ids(split).values()
    }
    unknown = sorted(set(record.runs) - registered)
    if unknown:
        raise DFilterForgeError(
            "not_run_invalid", f"{NOT_RUN} names other runs: {unknown}"
        )
    return dict(record.runs)


def _resolve(results: Path, run: str, reasons: Mapping[str, str]) -> str | None:
    """The run that answers for a row: its registered run or that run's -r2.

    Returns None for a row the not-run record names.

    Raises:
        DFilterForgeError: Both passes are scored, a recorded row is
            scored, or a row is neither scored nor recorded.
    """
    scored = [
        name
        for name in (run, rerun_id(run))
        if (results / name / "scored").is_dir()
    ]
    if len(scored) > 1:
        raise DFilterForgeError(
            "run_repeated", f"{run} and its re-run are both scored"
        )
    if run in reasons:
        if scored:
            raise DFilterForgeError(
                "not_run_scored", f"{run} is recorded not run but scored"
            )
        return None
    if not scored:
        raise DFilterForgeError("run_not_scored", f"{run} is not scored")
    return scored[0]


def _published(path: Path) -> Any:
    """One published JSON document of a run.

    Raises:
        DFilterForgeError: The document cannot be read.
    """
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise DFilterForgeError(
            "run_not_published", f"{path.name} of {path.parent} is unreadable"
        ) from None


def _registered(results: Path, row: str, run: str) -> str:
    """Refuses a run not sent as its row registers; returns its fingerprint.

    Raises:
        DFilterForgeError: The run sent other settings, prices, host or call
            options than its row's test pass, or its completed replies do
            not carry exactly one fingerprint.
    """
    sent = _published(results / run / "run_manifest.json")
    registered = _published(results / row_test_pass(row) / "run_manifest.json")
    replies = _published(results / run / "completions" / f"{CONDITION}.json")
    failed = [
        key for key in _SENT_AS_TEST if sent.get(key) != registered.get(key)
    ]
    prints = {
        reply.get("system_fingerprint")
        for reply in replies["completions"]
        if reply.get("status") == "completed"
    }
    if len(prints) != 1 or None in prints:
        failed.append("fingerprint")
    if failed:
        raise DFilterForgeError(
            "not_registered",
            f"{run} was not sent as registered: {', '.join(failed)}",
        )
    return str(prints.pop())


def _read_run(results: Path, run: str) -> tuple[Items, ScoreSummaryV1]:
    """A run's ready C4 items by item id, and its committed summary.

    Raises:
        DFilterForgeError: The run has no scored outcomes or summary.
    """
    directory = results / run / "scored"
    try:
        outcomes = (directory / "outcomes.jsonl").read_text("utf-8")
        summary = (directory / "summary.json").read_text("utf-8")
    except OSError:
        raise DFilterForgeError(
            "run_not_scored", f"{run} is not scored"
        ) from None
    ready = (
        item
        for item in map(
            ItemOutcomeV1.model_validate_json, outcomes.splitlines()
        )
        if item.condition == CONDITION and item.gold_status == "ready"
    )
    return {item.item_id: item for item in ready}, (
        ScoreSummaryV1.model_validate_json(summary)
    )


def _shape(item: ItemOutcomeV1) -> tuple[str, bool]:
    """What every row must agree on for an item: its case and coverage."""
    return (
        item.case_id,
        item.retrieved_gold_field_count == item.gold_field_count,
    )


def _exact_shares(items: Items, keep: Keep) -> Shares:
    """Per case, the share of its items ``keep`` takes that are exact."""
    hits: list[tuple[str, float]] = []
    for item in items.values():
        exact = keep(item) and item.outcome is OutcomeV1.STRONG_EXACT
        hits.append((item.case_id, float(exact)))
    return case_means(hits)


def _seed_mean(shares: Mapping[str, Shares]) -> Shares:
    """The seeds' case shares averaged case by case."""
    rows = [shares[f"s{seed}"] for seed in SEEDS]
    return {
        case: sum(row[case] for row in rows) / len(rows) for case in rows[0]
    }


def _against_base(
    universe: Any,
    shares: Mapping[str, Shares],
    denominators: Shares,
    words: Sequence[str] | None,
) -> dict[str, Any]:
    """Each seed's and the mean's rate and difference from the base row."""

    def versus(first: Shares, reading: Sequence[str] | None) -> dict[str, Any]:
        rate = universe.rate(first, denominators).model_dump()
        return {
            "rate": rate,
            **universe.paired(first, shares["base"], denominators, reading),
        }

    return {
        "base": universe.rate(shares["base"], denominators).model_dump(),
        "seeds": {
            f"s{seed}": versus(shares[f"s{seed}"], None) for seed in SEEDS
        },
        "mean": versus(_seed_mean(shares), words),
    }


def _subsets(
    universe: Any, rows: Mapping[str, Items], subsets: Mapping[str, Keep]
) -> dict[str, Any]:
    """The comparison inside each subset of items, as ratios, unread.

    A case weighs the share of its items in the subset, so each ratio is
    the subset's exact share with cases weighted as the full comparison
    weights them.
    """
    base = list(rows["base"].values())
    found: dict[str, Any] = {}
    for name, keep in subsets.items():
        inside = case_means(
            [(item.case_id, float(keep(item))) for item in base]
        )
        weights = {case: weight for case, weight in inside.items() if weight}
        exact = {row: _exact_shares(items, keep) for row, items in rows.items()}
        found[name] = {
            "items": sum(map(keep, base)),
            **_against_base(universe, exact, weights, None),
        }
    return found


def _uses(field: str, fields: Mapping[str, set[str]]) -> Keep:
    """Takes the items whose case names ``field``."""
    return lambda item: field in fields[item.case_id]


def _by_field(case_ids: Collection[str]) -> dict[str, Keep]:
    """One item filter per field these cases use, by field name."""
    fields = {
        case.case_id: {p.field for _, p in walk_predicates(case.expression)}
        for case in load_cases()
        if case.case_id in case_ids
    }
    names = sorted({name for used in fields.values() for name in used})
    return {name: _uses(name, fields) for name in names}


def _checked(
    results: Path, read: Mapping[str, str]
) -> tuple[dict[str, Items], Any, dict[str, Shares]]:
    """Reads a set's rows and holds them to the base row and their summaries.

    Returns:
        Each row's items, the base row's universe, and each row's exact
        share by case.

    Raises:
        DFilterForgeError: A run is not scored, a row answers other items
            than the base row, or a summary reports another C4 rate.
    """
    scored = {row: _read_run(results, run) for row, run in read.items()}
    rows = {row: items for row, (items, _) in scored.items()}
    shapes = {key: _shape(item) for key, item in rows["base"].items()}
    for row, items in rows.items():
        if {key: _shape(item) for key, item in items.items()} != shapes:
            raise DFilterForgeError(
                "rows_differ", f"{read[row]} does not answer the base items"
            )
    universe = headline.Universe(rows["base"])
    exact = {
        row: _exact_shares(items, lambda _: True) for row, items in rows.items()
    }
    for row, (_, summary) in scored.items():
        if summary.conditions[CONDITION].strong_exact != universe.rate(
            exact[row], universe.ones
        ):
            raise DFilterForgeError(
                "summary_mismatch", f"{read[row]} reports another C4 rate"
            )
    return rows, universe, exact


def _set(
    results: Path, split: str, reasons: Mapping[str, str]
) -> tuple[dict[str, Any], dict[str, str]]:
    """One set's rows, registered reading and breakdowns.

    Returns:
        The set's document and, by run id, the fingerprint of each run it
        read. A set the not-run record names a row of reads no run.

    Raises:
        DFilterForgeError: A row is neither scored nor recorded, a run was
            not sent as registered, a row answers other items than the base
            row, or a summary reports another C4 rate.
    """
    registered = run_ids(split)
    runs = {
        row: _resolve(results, run, reasons) for row, run in registered.items()
    }
    lost = {
        registered[row]: reasons[registered[row]]
        for row, run in runs.items()
        if run is None
    }
    if lost:
        return {
            "runs": runs,
            "not_run": lost,
            "registered_reading": NOT_RUN_WORD,
        }, {}
    read = {row: run for row, run in runs.items() if run is not None}
    prints = {run: _registered(results, row, run) for row, run in read.items()}
    rows, universe, exact = _checked(results, read)
    ladder = _against_base(universe, exact, universe.ones, WORDS)
    mean = ladder["mean"]
    reading = power.guard(
        mean["reading"],
        [ladder["seeds"][f"s{seed}"]["difference"]["value"] for seed in SEEDS],
        mean["difference"]["value"],
    )
    document: dict[str, Any] = {
        "cases": len(universe.case_ids),
        "items": len(rows["base"]),
        "runs": runs,
        **ladder,
        "registered_reading": reading,
        "coverage": _subsets(universe, rows, STRATA),
    }
    if split == NEW:
        document["fields"] = _subsets(
            universe, rows, _by_field(universe.case_ids)
        )
    return document, prints


def _gain(document: Mapping[str, Any]) -> float | None:
    """A set's mean gain over the base row, or None when it has none."""
    if "mean" not in document:
        return None
    return document["mean"]["difference"]["value"]


def build(results: Path) -> dict[str, Any]:
    """Computes the reading from the committed scores under ``results``.

    Raises:
        DFilterForgeError: A row is neither scored nor recorded not run, a
            run was not sent as registered, the runs read carry more than
            one fingerprint, a set's rows answer different items, or a
            summary reports another C4 rate.
    """
    reasons = _not_run(results)
    built = {split: _set(results, split, reasons) for split in FIELD_SPLITS}
    sets = {split: document for split, (document, _) in built.items()}
    prints = {
        run: found for _, read in built.values() for run, found in read.items()
    }
    if len(set(prints.values())) > 1:
        raise DFilterForgeError(
            "not_registered",
            "the runs read were answered on more than one image",
        )
    seen, new = _gain(sets[SEEN]), _gain(sets[NEW])
    shown = None if seen is None or new is None else round(seen - new, 6)
    sources = {
        f"docs/results/{run}/scored/outcomes.jsonl": file_sha256(
            results / run / "scored" / "outcomes.jsonl"
        )
        for run in prints
    }
    if reasons:
        sources[f"docs/results/{NOT_RUN.as_posix()}"] = file_sha256(
            results / NOT_RUN
        )
    # canonical_json writes the keys sorted, whatever their order here.
    return {
        "schema_version": SCHEMA_VERSION,
        "condition": CONDITION,
        "metric": "strong_exact",
        "bootstrap": {
            "min_discordant_cases": MIN_DISCORDANT_CASES,
            "seed": BOOTSTRAP_SEED,
            "resamples": BOOTSTRAP_RESAMPLES,
            "high_percentile": HIGH_PERCENTILE,
            "low_percentile": LOW_PERCENTILE,
        },
        "cases_sha256": load_manifest().cases_sha256,
        "fingerprint": next(iter(prints.values()), None),
        "sets": sets,
        "seen_gain_minus_new_gain": shown,
        "sources": sources,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the reading; returns the exit status."""
    parser = argparse.ArgumentParser(description="Read the field sets.")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--results", type=Path, default=RESULTS)
    options = parser.parse_args(argv)
    target = options.results / OUTPUT
    try:
        document = build(options.results)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    # Bytes, so a Windows checkout writes and compares what CI does.
    encoded = (canonical_json(document) + "\n").encode("utf-8")
    if not options.check:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
        return 0
    if target.is_file() and target.read_bytes() == encoded:
        return 0
    print(
        f"{target} differs from its rebuild; rerun without --check",
        file=sys.stderr,
    )
    return _MISMATCH


if __name__ == "__main__":
    sys.exit(main())
