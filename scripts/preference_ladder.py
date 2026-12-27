"""Write the preference ladder from the committed test scores.

``docs/decisions/preference-stage.md`` registers every number here. The
primary reading (Rows and reading) is the three-seed mean of DPO minus
control on test C4 strong exact, with the SFT headline's case-paired
estimator and reading rule and then the seed guard. The estimator and the
guard come from the scripts that register them, loaded by path:
``scripts/sft_headline.py``'s ``Universe`` and ``scripts/dpo_power.py``'s
``guard``. Each seed's difference is shown and enters only through the
guard. Shown and never read (Described, never read): base, SFT, DPO and
control side by side with the difference of each step, and every row's
coverage split and guardrails. Where this file and the note differ, the
note holds.

A preference row answers through its registered run or, after an outage,
that run's ``-r2`` re-run, never both. A lost row must be named with a
reason in ``docs/results/preference/not-run.json``: the primary reading is
then "not run", and what the lost row enters is left out. The base and SFT
rows are the 2026-10-07 runs unless the evaluation session built a new
image, on which the self-served note's four ``-img`` runs answer for them.
Those runs' results directories are seeded before the session and removed
after one that reused the image, so a directory left means a new image.
Every row read must have answered the base row's 2026-10-07 prompts under
that run's settings, but for its own model id, and all on one fingerprint.
A fingerprint names vLLM's version and configuration and not the image, so
the sessions' deploy logs are what shows that one image served every row.

``--check`` rebuilds ``docs/results/preference/ladder.json`` and compares
it byte for byte. Exit 0 on success, 1 on a mismatch, 2 when a row is
neither scored nor recorded not run, a run was not sent as registered, or
its summary reports another C4 rate.
"""

# The rebuild's command line and report are those of the other readings.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Annotated, Any, Literal

from pydantic import Field
from pydantic import ValidationError

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError
from dfilterforge.intent_ir import FrozenModel
from dfilterforge.score_summary import BOOTSTRAP_RESAMPLES
from dfilterforge.score_summary import BOOTSTRAP_SEED
from dfilterforge.score_summary import case_means
from dfilterforge.score_summary import ConditionSummaryV1
from dfilterforge.score_summary import HIGH_PERCENTILE
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import LOW_PERCENTILE
from dfilterforge.score_summary import MIN_DISCORDANT_CASES
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.score_summary import ScoreSummaryV1
from dfilterforge.sft_rates import coverage
from dfilterforge.sft_tables import STRATA


def _load_power() -> ModuleType:
    """Loads scripts/dpo_power.py by path, for the guard and the headline."""
    spec = importlib.util.spec_from_file_location(
        "preference_ladder_dpo_power", Path(__file__).with_name("dpo_power.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/dpo_power.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The seed guard and the words it reads, and the SFT headline's estimator
# and rows, which the power script loads for itself.
power = _load_power()
headline: ModuleType = power.headline

SCHEMA_VERSION = "preference-ladder/1.0"
RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
OUTPUT = Path("preference") / "ladder.json"
NOT_RUN = Path("preference") / "not-run.json"
NOT_RUN_WORD = "not run"
CONDITION: str = headline.CONDITION
SEEDS: tuple[int, ...] = tuple(headline.SEEDS)
# The day the two prompt sets were prepared, which each new run id carries.
PREPARED = "2026-12-27"
# Each seed's adapters, by the tag that run ids and served names carry.
ARMS = {"sft": "sft", "dpo": "dpo", "control": "ctl"}
MODELS = {
    f"{arm}-s{seed}": f"qwen3-1.7b-{tag}-s{seed}"
    for arm, tag in ARMS.items()
    for seed in SEEDS
}
# The ladder's described steps, each the first arm minus the second.
STEPS = (("sft", "base"), ("dpo", "sft"), ("control", "sft"))
# What every row sent as the base row's 2026-10-07 test pass did.
_SENT_AS_BASE = tuple(
    "prices endpoint_host max_attempts min_interval_seconds".split()
)
_THINK = ("<think>", "</think>")
_EXACT = OutcomeV1.STRONG_EXACT
_MISMATCH = 1
_FAILURE = 2

Shares = dict[str, float]


def run_ids(new_image: bool) -> dict[str, str]:
    """Each row's registered test run, in ladder order."""

    def run(tags: str) -> str:
        return f"test-qwen3-1.7b{tags}-{PREPARED}"

    if new_image:
        rows = {"base": run("-img")}
        rows |= {f"sft-s{seed}": run(f"-sft-s{seed}-img") for seed in SEEDS}
    else:
        rows = {"base": headline.BASE}
        rows |= {f"sft-s{seed}": headline.SEEDS[seed] for seed in SEEDS}
    for arm in ("dpo", "control"):
        rows |= {f"{arm}-s{s}": run(f"-{ARMS[arm]}-s{s}") for s in SEEDS}
    return rows


def seed_of(row: str) -> int | None:
    """The SFT seed a row's adapter comes from; None for the base row."""
    _, _, seed = row.partition("-s")
    return int(seed) if seed else None


def rerun_id(run: str) -> str:
    """The id of a run's outage re-run, ``-r2`` after its tags."""
    return f"{run.removesuffix(f'-{PREPARED}')}-r2-{PREPARED}"


class NotRunV1(FrozenModel):
    """The committed reason each lost row's registered run was not run."""

    schema_version: Literal["preference-not-run/1.0"]
    runs: dict[str, Annotated[str, Field(min_length=1)]] = Field(min_length=1)


def _not_run(results: Path) -> dict[str, str]:
    """The recorded reasons by registered run id; none without a record.

    Raises:
        DFilterForgeError: The record cannot be read or names a run that
            this stage did not register.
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
    unknown = sorted(set(record.runs) - set(run_ids(True).values()))
    if unknown:
        raise DFilterForgeError(
            "not_run_invalid", f"{NOT_RUN} names other runs: {unknown}"
        )
    return dict(record.runs)


def _on_new_image(results: Path, reasons: Mapping[str, str]) -> bool:
    """Whether an ``-img`` run is committed, seeded or recorded not run."""
    registered = set(run_ids(True).values()) - set(run_ids(False).values())
    return any(
        run in reasons
        or (results / run).is_dir()
        or (results / rerun_id(run)).is_dir()
        for run in registered
    )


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


@dataclass(frozen=True)
class Pass:
    """A row's committed test pass.

    Attributes:
        manifest: The run manifest, as plain data.
        prompts: The bytes of the C4 prompt file it answered.
        replies: Its C4 completions, as plain data.
        items: Its ready C4 outcomes by item id.
        summary: The scorer's C4 summary, over ready and non-ready items.
    """

    manifest: Mapping[str, Any]
    prompts: bytes
    replies: Sequence[Mapping[str, Any]]
    items: Mapping[str, ItemOutcomeV1]
    summary: ConditionSummaryV1


def _read(results: Path, run: str) -> Pass:
    """Reads one published and scored test pass.

    Raises:
        DFilterForgeError: One of the files is missing.
    """
    folder = results / run
    try:
        manifest = (folder / "run_manifest.json").read_bytes()
        prompts = (folder / "prepared" / f"{CONDITION}.json").read_bytes()
        replies = (folder / "completions" / f"{CONDITION}.json").read_bytes()
        outcomes = (folder / "scored" / "outcomes.jsonl").read_text("utf-8")
        summary = (folder / "scored" / "summary.json").read_bytes()
    except OSError:
        raise DFilterForgeError(
            "run_not_scored", f"{run} is not published and scored"
        ) from None
    items = map(ItemOutcomeV1.model_validate_json, outcomes.splitlines())
    return Pass(
        manifest=json.loads(manifest),
        prompts=prompts,
        replies=json.loads(replies)["completions"],
        items={
            item.item_id: item
            for item in items
            if item.condition == CONDITION and item.gold_status == "ready"
        },
        summary=ScoreSummaryV1.model_validate_json(summary).conditions[
            CONDITION
        ],
    )


def _registered(row: str, run: str, sent: Pass, base: Pass) -> str:
    """Refuses a pass not sent as registered; returns its fingerprint.

    Raises:
        DFilterForgeError: The pass answered other prompts or sent other
            settings, prices, host or call options than the base row's
            2026-10-07 pass, its model id apart, or its completed replies
            do not carry exactly one fingerprint.
    """
    settings = dict(base.manifest["settings"])
    settings["model_id"] = MODELS.get(row, settings["model_id"])
    prints = {
        reply.get("system_fingerprint")
        for reply in sent.replies
        if reply["status"] == "completed"
    }
    checks = {
        "prompts": sent.prompts == base.prompts,
        "settings": sent.manifest["settings"] == settings,
        "fingerprint": len(prints) == 1 and None not in prints,
    }
    for name in _SENT_AS_BASE:
        checks[name] = sent.manifest[name] == base.manifest[name]
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise DFilterForgeError(
            "not_registered",
            f"{run} was not sent as registered: {', '.join(failed)}",
        )
    return str(prints.pop())


def _exact(items: Mapping[str, ItemOutcomeV1]) -> Shares:
    """Per case, the share of its items that are strong exact."""
    return case_means(
        [(i.case_id, float(i.outcome is _EXACT)) for i in items.values()]
    )


def _mean(seeds: Sequence[Shares]) -> Shares:
    """The seeds' case shares, averaged case by case."""
    return {
        case: sum(seed[case] for seed in seeds) / len(seeds)
        for case in seeds[0]
    }


def _arm(exact: Mapping[str, Shares], arm: str) -> dict[int, Shares]:
    """One arm's rows by seed, the lost ones left out; base is every seed's."""
    names = {s: "base" if arm == "base" else f"{arm}-s{s}" for s in SEEDS}
    return {s: exact[name] for s, name in names.items() if name in exact}


def _compare(
    universe: Any,
    exact: Mapping[str, Shares],
    arms: tuple[str, str],
    words: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The first arm minus the second, per seed and as three-seed means.

    A seed that lost a row on either side is left out, and then there is no
    mean. ``words`` None leaves the mean unread, as every seed is.
    """
    first, second = (_arm(exact, arm) for arm in arms)
    seeds = [seed for seed in SEEDS if seed in first and seed in second]
    mean = None
    if len(seeds) == len(SEEDS):
        mean = universe.paired(
            _mean(list(first.values())),
            _mean(list(second.values())),
            universe.ones,
            words,
        )
    return {
        "first": arms[0],
        "second": arms[1],
        "seeds": [
            {
                "seed": seed,
                **universe.paired(
                    first[seed], second[seed], universe.ones, None
                ),
            }
            for seed in seeds
        ],
        "mean": mean,
    }


def _primary(universe: Any, exact: Mapping[str, Shares]) -> dict[str, Any]:
    """DPO minus control, with the registered reading under the guard.

    The guard was chosen after the test scores were public, and the note has
    it labelled post hoc wherever it is shown.
    """
    found = _compare(universe, exact, ("dpo", "control"), power.WORDS)
    found["seed_guard"] = {"post_hoc": True}
    mean = found["mean"]
    if mean is None:
        return {**found, "reading": NOT_RUN_WORD}
    reading = power.guard(
        mean.pop("reading"),
        [seed["difference"]["value"] for seed in found["seeds"]],
        mean["difference"]["value"],
    )
    return {**found, "reading": reading}


def _means(universe: Any, exact: Mapping[str, Shares]) -> dict[str, Any]:
    """Each arm's three-seed mean; None for an arm that lost a row."""
    found: dict[str, Any] = {}
    for arm in ARMS:
        rows = list(_arm(exact, arm).values())
        found[arm] = None
        if len(rows) == len(SEEDS):
            rate = universe.rate(_mean(rows), universe.ones)
            found[arm] = rate.model_dump()
    return found


def _guardrails(found: Pass) -> dict[str, Any]:
    """The registered guardrails of one row, over every C4 item.

    An answer that did not parse under the C4 contract is what the scorer
    calls malformed; an item whose request failed for good has no answer.
    """
    summary = found.summary
    answers = summary.items - summary.outcomes[OutcomeV1.PROVIDER_FAILED.value]
    parsed = answers - summary.outcomes[OutcomeV1.MALFORMED.value]
    counted = summary.items - summary.usage.usage_missing
    return {
        "items": summary.items,
        "answers": answers,
        "parsed": parsed,
        "parse_share": round(parsed / answers, 6) if answers else None,
        "cut_at_token_cap": summary.finish_reasons.get("length", 0),
        "think_blocks": sum(
            any(tag in (reply.get("response_text") or "") for tag in _THINK)
            for reply in found.replies
        ),
        "mean_completion_tokens": (
            round(summary.usage.completion_tokens / counted, 1)
            if counted
            else None
        ),
        "over_abstention": summary.over_abstention.model_dump(),
        "false_ready_by_status": {
            status: rate.model_dump()
            for status, rate in summary.false_ready_by_status.items()
        },
        "slot_match": (
            None
            if summary.slot_match is None
            else summary.slot_match.model_dump()
        ),
    }


def build(results: Path) -> dict[str, Any]:
    """Computes the ladder from the committed scores under ``results``.

    Raises:
        DFilterForgeError: A row is neither scored nor recorded not run, a
            run was not sent as registered, the runs read carry more than
            one fingerprint, or a summary reports another C4 rate.
    """
    reasons = _not_run(results)
    new_image = _on_new_image(results, reasons)
    answered = {
        row: _resolve(results, run, reasons)
        for row, run in run_ids(new_image).items()
    }
    runs = {row: run for row, run in answered.items() if run is not None}
    # The published base pass every row is held to, on a new image too.
    base = _read(results, headline.BASE)
    passes = {row: _read(results, run) for row, run in runs.items()}
    prints = {
        _registered(row, runs[row], found, base)
        for row, found in passes.items()
    }
    if len(prints) != 1:
        raise DFilterForgeError(
            "not_registered", "the rows do not carry one fingerprint"
        )
    universe = headline.Universe(base.items)
    exact = {row: _exact(found.items) for row, found in passes.items()}
    for row, found in passes.items():
        if found.summary.strong_exact != universe.rate(
            exact[row], universe.ones
        ):
            raise DFilterForgeError(
                "summary_mismatch", f"{runs[row]} reports another C4 rate"
            )
    strata = coverage({row: found.items for row, found in passes.items()})
    sources = [Path(run, "scored", "outcomes.jsonl") for run in runs.values()]
    if reasons:
        sources.append(NOT_RUN)
    # canonical_json writes the keys sorted, whatever their order here.
    return {
        "schema_version": SCHEMA_VERSION,
        "split": "test",
        "condition": CONDITION,
        "metric": "strong_exact",
        "cases": len(universe.case_ids),
        "items": len(base.items),
        "bootstrap": {
            "seed": BOOTSTRAP_SEED,
            "resamples": BOOTSTRAP_RESAMPLES,
            "low_percentile": LOW_PERCENTILE,
            "high_percentile": HIGH_PERCENTILE,
            "min_discordant_cases": MIN_DISCORDANT_CASES,
        },
        "new_image": new_image,
        "fingerprint": prints.pop(),
        "not_run": reasons,
        "primary": _primary(universe, exact),
        "steps": [_compare(universe, exact, arms) for arms in STEPS],
        "means": _means(universe, exact),
        "coverage_items": {
            name: sum(map(keep, base.items.values()))
            for name, keep in STRATA.items()
        },
        "rows": [
            {
                "arm": row.partition("-")[0],
                "seed": seed_of(row),
                "run": runs[row],
                "rate": found.summary.strong_exact.model_dump(),
                "coverage": split["strata"],
                "guardrails": _guardrails(found),
            }
            for (row, found), split in zip(passes.items(), strata, strict=True)
        ],
        "sources": {
            f"docs/results/{path.as_posix()}": file_sha256(results / path)
            for path in sources
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the ladder; returns the exit status."""
    parser = argparse.ArgumentParser(description="Write the preference ladder.")
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    output = args.results / OUTPUT
    try:
        document = build(args.results)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    # Bytes, so a Windows checkout writes and compares what CI does.
    data = (canonical_json(document) + "\n").encode("utf-8")
    if not args.check:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        print(f"primary reading: {document['primary']['reading']}")
        return 0
    if output.is_file() and output.read_bytes() == data:
        return 0
    print(f"{output} differs from its rebuild", file=sys.stderr)
    return _MISMATCH


if __name__ == "__main__":
    sys.exit(main())
