"""Read what the field list does to an answer, from committed scores.

``docs/decisions/list-arms.md`` registers four arms, each in both answer
forms (display filter, typed IR): ``none`` is C1 and C3, ``closed`` is C2
and C4, ``open`` is C2 and C4 with the open sentence about the list, and
``full`` is C2 and C4 with the list completed from the reference answer.

A needed name is a field name with a dot in the reference answer's
canonical IR. The ranker's list for the request either holds it or lacks
it. An answer uses a name when its display filter mentions it, or when a
``field`` of its typed IR is that name; an answer that parses as JSON is
read even if scoring calls it malformed, and any other answer uses none.

A pair is one model, ready request and answer form answered in both arms
of a contrast. A pair is left out when either side is a provider failure or
reasoned, which every run turned off. Each reading is the first arm's share
minus the second's: of needed names used, or of pairs with one outcome.
Pairs are summed inside their case, and the interval comes from the
project's bootstrap over all ready cases of the split (1,000 resamples,
seed 17). A reading is above or below zero only if its interval excludes 0
and at least 10 cases have unequal sums, and inconclusive otherwise; where
nothing was counted it is not read.

Two documents go to ``docs/results/list-arms/``. ``post-hoc.json`` reads
closed minus none in the hosted passes of 2026-09-26, the finding the arms
follow up. ``reading.json`` holds the registered readings of the arms'
test runs; it is written once one of them is scored. Each model's
``frozen`` run answers none and closed, its ``open`` and ``full`` runs the
other two. A run answers for itself or, after an outage, through its
``-r2`` re-run. A run with neither needs a reason in ``not-run.json``, and
its model then leaves the contrasts that need it. A run is refused unless
it sent the settings, prices, host, attempts and pacing of its model's
2026-09-26 test pass and the committed prompt set of its arm. An outage, a
run that the reasoning gate stopped and a re-run of a run that was no outage
are refused too. Beside the readings the document says when each run was
sent, how many of its prompts were answered, how many answers reasoned, and
how many were charged below, at and above its listed prices.

``--check`` rebuilds both documents and compares them byte for byte. Exit
0 on success, 1 on a mismatch, 2 when a run is missing or refused.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator, Mapping, Sequence
import json
from pathlib import Path
import sys
from typing import Any, cast, NamedTuple

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError
from dfilterforge.score_summary import BOOTSTRAP_RESAMPLES
from dfilterforge.score_summary import BOOTSTRAP_SEED
from dfilterforge.score_summary import discordance
from dfilterforge.score_summary import draw_indices
from dfilterforge.score_summary import MIN_DISCORDANT_CASES
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.score_summary import RateV1
from dfilterforge.score_summary import ratio_rate
from dfilterforge.shortcuts import references

RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
FOLDER = "list-arms"
SCHEMA_VERSION = "list-reading/1.0"
# The day the arms' prompt sets were prepared, which every run id carries.
PREPARED = "2026-12-28"
MODELS = ("qwen3-32b", "qwen3.5-9b", "deepseek-v4-pro-0813")
# The hosted passes over the whole dev and test splits, the A/A pair's
# second pass left out, as the protocol never pools it.
POST_HOC = {
    "test": (
        "qwen3-32b",
        "qwen3.5-9b",
        "qwen3.5-122b-a10b",
        "deepseek-v4-pro-0813",
    ),
    "dev": (
        "deepseek-v4-pro-0813",
        "glm-5.2",
        "granite-4.2-8b",
        "kimi-k2.6",
        "ministral-8b-2512",
        "mistral-medium-3-5",
        "nemotron-3-super-120b-a12b",
        "qwen3-32b",
        "qwen3.5-122b-a10b",
        "qwen3.5-9b",
    ),
}
# Each arm's run and its display-filter and typed-IR conditions.
ARMS = {
    "none": ("frozen", ("C1", "C3")),
    "closed": ("frozen", ("C2", "C4")),
    "open": ("open", ("C2", "C4")),
    "full": ("full", ("C2", "C4")),
}
CONTRASTS = (
    ("open", "closed"),
    ("closed", "none"),
    ("open", "none"),
    ("full", "closed"),
    ("full", "none"),
)
# The three test cases whose requests also leave out packets from port 443.
# Their reference answers do not test that, so no list offers tcp.srcport.
_PORT_443_CASES = frozenset(
    {"https-without-syn", "https-syn-no-ack", "https-syn-or-reset"}
)
# What an arm's run must have sent as its model's 2026-09-26 test pass did.
_SENT_AS_BEFORE = tuple(
    "settings prices endpoint_host max_attempts min_interval_seconds".split()
)
# After this many calls a run has ended, whatever is still pending.
_MAX_CALLS = 30
_FAILURE = 2
_MISMATCH = 1


class Request(NamedTuple):
    """One ready request: its case, the names it needs, the names shown.

    ``flag`` says whether its reference answer tests a flag, that is,
    compares a field with true or false.
    """

    case_id: str
    needed: frozenset[str]
    listed: frozenset[str]
    flag: bool


class Answer(NamedTuple):
    """One scored answer and the field names it uses."""

    outcome: OutcomeV1
    names: frozenset[str]


# An arm's answers by answer form (0 display filter, 1 typed IR) and item.
Answers = dict[tuple[int, str], Answer]
# What one reading counts for a request: a weight, and an answer's hits.
Metric = Callable[[Request, Answer], tuple[int, int]]


def _names(held: bool) -> Metric:
    """Counts a request's dotted names its list holds, or those it lacks."""

    def count(request: Request, answer: Answer) -> tuple[int, int]:
        names = {
            name
            for name in request.needed
            if "." in name and (name in request.listed) == held
        }
        return len(names), len(names & answer.names)

    return count


def _outcome(wanted: OutcomeV1) -> Metric:
    """Counts an answer once, as a hit when it has the outcome."""
    return lambda _, answer: (1, int(answer.outcome is wanted))


METRICS: dict[str, Metric] = {
    "lacked_names": _names(False),
    "held_names": _names(True),
    **{
        outcome.value: _outcome(outcome)
        for outcome in (
            OutcomeV1.STRONG_EXACT,
            OutcomeV1.SILENT_WRONG,
            OutcomeV1.INVALID,
            OutcomeV1.ABSTAINED,
        )
    },
}
# Every contrast is read over all requests and, as the registered
# sensitivity, without the cases that need tcp.flags.reset, which no list
# shows them, and without the port-443 cases. The full arm changes a list
# only where it lacks a needed name, protocol names included, and repeats the
# closed prompt elsewhere, so its contrasts are also read over each of these
# two groups. So are silent errors by flag, which a complete list can add too.
SUBSETS: dict[str, Callable[[Request], bool]] = {
    "all": lambda _: True,
    "without_tcp_flags_reset": lambda request: (
        "tcp.flags.reset" not in request.needed
    ),
    "without_port_443_exclusions": lambda request: (
        request.case_id not in _PORT_443_CASES
    ),
}
FULL_SUBSETS: dict[str, Callable[[Request], bool]] = {
    **SUBSETS,
    "changed_lists": lambda request: not request.needed <= request.listed,
    "unchanged_lists": lambda request: request.needed <= request.listed,
}


def _read(path: Path) -> Any:
    """One published JSON document of a run.

    Raises:
        DFilterForgeError: The document cannot be read.
    """
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise DFilterForgeError(
            "run_not_scored", f"{path.parent}/{path.name} is unreadable"
        ) from None


def _predicates(node: Any) -> Iterator[dict[str, Any]]:
    """Every object of a JSON tree that names a ``field``."""
    if isinstance(node, dict):
        branch = cast(dict[str, Any], node)
        if isinstance(branch.get("field"), str):
            yield branch
        for value in branch.values():
            yield from _predicates(value)
    elif isinstance(node, list):
        for value in cast(list[Any], node):
            yield from _predicates(value)


def _fields(node: Any) -> frozenset[str]:
    """The field names of a typed IR."""
    return frozenset(predicate["field"] for predicate in _predicates(node))


def used_names(form: int, reply: Mapping[str, Any]) -> frozenset[str]:
    """The field names one recorded reply uses, read as the note defines."""
    try:
        parsed = json.loads(reply.get("response_text") or "")
        if not isinstance(parsed, dict):
            return frozenset()
        answer = cast(dict[str, Any], parsed)
        if form:
            return _fields(answer.get("intent_ir"))
    except (ValueError, RecursionError):
        # Scoring calls an answer nested this deep malformed as well.
        return frozenset()
    display_filter = answer.get("display_filter")
    if not isinstance(display_filter, str):
        return frozenset()
    return frozenset(references(display_filter).fields)


def _scored(run_dir: Path) -> list[Any]:
    """A run's outcome rows.

    Raises:
        DFilterForgeError: The run is not scored.
    """
    try:
        text = (run_dir / "scored" / "outcomes.jsonl").read_text("utf-8")
    except OSError:
        raise DFilterForgeError(
            "run_not_scored", f"{run_dir.name} is not scored"
        ) from None
    return [json.loads(line) for line in text.splitlines()]


def _replies(run_dir: Path, condition: str) -> list[Any]:
    """Every recorded reply of one condition."""
    return _read(run_dir / "completions" / f"{condition}.json")["completions"]


def reasoned(reply: Mapping[str, Any]) -> bool:
    """Says whether a reply reports reasoning, which every run turns off."""
    return bool(reply["reasoning_tokens"] or reply["reasoning_present"])


def answers(run_dir: Path, conditions: Sequence[str]) -> Answers:
    """One arm's answers from the run that sent its two conditions.

    An answer that reasoned was not given as asked. It counts as one the
    provider failed to give, so its pairs are left out.
    """
    outcomes = {
        (row["condition"], row["item_id"]): OutcomeV1(row["outcome"])
        for row in _scored(run_dir)
    }
    return {
        (form, reply["item_id"]): Answer(
            (
                OutcomeV1.PROVIDER_FAILED
                if reasoned(reply)
                else outcomes[(condition, reply["item_id"])]
            ),
            used_names(form, reply),
        )
        for form, condition in enumerate(conditions)
        for reply in _replies(run_dir, condition)
    }


def requests(run_dir: Path) -> dict[str, Request]:
    """The ready requests of a run whose C2 prompts show the ranker's lists."""
    cases = {
        row["item_id"]: row["case_id"]
        for row in _scored(run_dir)
        if row["gold_status"] == "ready"
    }
    specs = run_dir / "scored" / "specs"
    gold = {
        case: _read(specs / f"{case}.json")["canonical_ir"]
        for case in sorted(set(cases.values()))
    }
    return {
        prompt["item_id"]: Request(
            case_id=cases[prompt["item_id"]],
            needed=_fields(gold[cases[prompt["item_id"]]]),
            listed=frozenset(
                field["abbreviation"] for field in prompt["retrieved_fields"]
            ),
            flag=any(
                isinstance(predicate.get("value"), bool)
                for predicate in _predicates(gold[cases[prompt["item_id"]]])
            ),
        )
        for prompt in _read(run_dir / "prepared" / "C2.json")["prompts"]
        if prompt["item_id"] in cases
    }


def _word(difference: RateV1, discordant: int) -> str:
    """Reads an interval by the project's rule."""
    if difference.value is None:
        return "not read"
    if (
        difference.low is None
        or difference.high is None
        or discordant < MIN_DISCORDANT_CASES
        or difference.low <= 0 <= difference.high
    ):
        return "inconclusive"
    return "above zero" if difference.low > 0 else "below zero"


def _tally(
    asked: Mapping[str, Request],
    pairs: Sequence[tuple[Answers, Answers]],
    metric: Metric,
    keep: Callable[[Request], bool],
) -> dict[str, tuple[int, int, int]]:
    """By case: what was counted, and the first and second arm's hits."""
    tally: dict[str, tuple[int, int, int]] = {}
    for first, second in pairs:
        for key in first.keys() & second.keys():
            request = asked.get(key[1])
            sides = (first[key], second[key])
            if (
                request is None
                or not keep(request)
                or any(
                    side.outcome is OutcomeV1.PROVIDER_FAILED for side in sides
                )
            ):
                continue
            (weight, one), (_, two) = (metric(request, side) for side in sides)
            if weight:
                row = tally.get(request.case_id, (0, 0, 0))
                tally[request.case_id] = (
                    row[0] + weight,
                    row[1] + one,
                    row[2] + two,
                )
    return tally


def cell(
    asked: Mapping[str, Request],
    pairs: Sequence[tuple[Answers, Answers]],
    metric: Metric,
    keep: Callable[[Request], bool] = SUBSETS["all"],
) -> dict[str, Any]:
    """One reading: the first arm's share minus the second's.

    Args:
        asked: Every ready request of the split, whose cases are resampled.
        pairs: For each model pooled, its answers in the two arms.
        metric: What is counted for each pair of answers.
        keep: The requests to count.
    """
    tally = _tally(asked, pairs, metric, keep)
    differences = {case: float(row[1] - row[2]) for case, row in tally.items()}
    case_ids = tuple(sorted({request.case_id for request in asked.values()}))
    difference = ratio_rate(
        differences,
        {case: float(row[0]) for case, row in tally.items()},
        draw_indices(len(case_ids)),
        case_ids,
    )
    wins = discordance(differences)
    return {
        "counted": sum(row[0] for row in tally.values()),
        "first": sum(row[1] for row in tally.values()),
        "second": sum(row[2] for row in tally.values()),
        "difference": difference.model_dump(mode="json"),
        "cases_up": wins.first_better,
        "cases_down": wins.second_better,
        "reading": _word(difference, wins.discordant),
    }


def _paired(
    models: Mapping[str, Mapping[str, Answers]], first: str, second: str
) -> dict[str, tuple[Answers, Answers]]:
    """The two arms' answers of every model that has both."""
    return {
        model: (arms[first], arms[second])
        for model, arms in models.items()
        if {first, second} <= arms.keys()
    }


def _contrast(
    asked: Mapping[str, Request],
    models: Mapping[str, Mapping[str, Answers]],
    first: str,
    second: str,
) -> dict[str, Any]:
    """Every metric of one contrast, pooled and per model with both arms."""
    paired = _paired(models, first, second)
    scopes = {"pooled": list(paired.values())} | {
        model: [pair] for model, pair in paired.items()
    }
    subsets = FULL_SUBSETS if first == "full" else SUBSETS
    return {
        subset: {
            name: {
                scope: cell(asked, pairs, metric, keep)
                for scope, pairs in scopes.items()
            }
            for name, metric in METRICS.items()
        }
        for subset, keep in subsets.items()
    }


def _silent_by_flag(
    asked: Mapping[str, Request],
    models: Mapping[str, Mapping[str, Answers]],
    first: str,
    second: str,
) -> dict[str, Any]:
    """One contrast's silent-wrong answers by answer form and by flag."""

    def read(
        form: int, flag: bool, keep: Callable[[Request], bool]
    ) -> dict[str, Any]:
        # Only keys that both arms hold are paired, so one side picks the form.
        pairs = [
            ({key: one[key] for key in one if key[0] == form}, two)
            for one, two in _paired(models, first, second).values()
        ]
        return cell(
            asked,
            pairs,
            METRICS[OutcomeV1.SILENT_WRONG.value],
            lambda request: request.flag is flag and keep(request),
        )

    return {
        subset: {
            name: {
                "flag": read(form, True, keep),
                "no_flag": read(form, False, keep),
            }
            for form, name in enumerate(("display_filter", "typed_ir"))
        }
        for subset, keep in FULL_SUBSETS.items()
    }


def _digests(results: Path, runs: Sequence[str]) -> dict[str, str]:
    """The digest of every outcome file a document was computed from."""
    return {
        f"docs/results/{run}/scored/outcomes.jsonl": file_sha256(
            results / run / "scored" / "outcomes.jsonl"
        )
        for run in runs
    }


def _document(reading: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Adds what both documents state about how they were computed."""
    return {
        "schema_version": SCHEMA_VERSION,
        "reading": reading,
        "bootstrap": {
            "min_discordant_cases": MIN_DISCORDANT_CASES,
            "resamples": BOOTSTRAP_RESAMPLES,
            "seed": BOOTSTRAP_SEED,
        },
        **body,
    }


def test_pass(model: str, split: str = "test") -> str:
    """The run id of a model's 2026-09-26 pass over a split."""
    return f"{split}-{model}-2026-09-26"


def post_hoc(results: Path) -> dict[str, Any]:
    """Closed minus none in the hosted passes of 2026-09-26."""
    splits: dict[str, Any] = {}
    read: list[str] = []
    for split, names in POST_HOC.items():
        runs = {model: test_pass(model, split) for model in names}
        read += runs.values()
        models = {
            model: {
                arm: answers(results / run, ARMS[arm][1])
                for arm in ("none", "closed")
            }
            for model, run in runs.items()
        }
        asked = requests(results / runs[names[0]])
        splits[split] = {
            "requests": len(asked),
            "closed_minus_none": _contrast(asked, models, "closed", "none"),
            "silent_wrong_by_flag": _silent_by_flag(
                asked, models, "closed", "none"
            ),
        }
    return _document(
        "post hoc", {"splits": splits, "sources": _digests(results, read)}
    )


def run_id(model: str, run: str) -> str:
    """The registered test run of one model over one prompt set."""
    return f"test-{model}-{run}-{PREPARED}"


def rerun_id(run: str) -> str:
    """The id of a run's outage re-run, ``-r2`` after its tags."""
    return f"{run.removesuffix(f'-{PREPARED}')}-r2-{PREPARED}"


def _not_run(results: Path) -> dict[str, str]:
    """The recorded reasons by registered run id; none without a record.

    Raises:
        DFilterForgeError: The record names a run that is not registered.
    """
    path = results / FOLDER / "not-run.json"
    if not path.exists():
        return {}
    reasons = dict(_read(path))
    known = {run_id(model, run) for model in MODELS for run, _ in ARMS.values()}
    if not reasons.keys() <= known or not all(reasons.values()):
        raise DFilterForgeError(
            "not_run_invalid", "not-run.json gives no reason, or names no run"
        )
    return reasons


def _resolve(results: Path, run: str, reasons: Mapping[str, str]) -> str | None:
    """The run that answers for a registered one, or None if none was made.

    Raises:
        DFilterForgeError: Both the run and its re-run are scored, one is
            scored although a reason says it was not run, or neither is
            scored and no reason is recorded.
    """
    scored = [
        name
        for name in (run, rerun_id(run))
        if (results / name / "scored").is_dir()
    ]
    if len(scored) + (run in reasons) != 1:
        raise DFilterForgeError(
            "run_not_resolved",
            f"{run} needs one scored run or one reason: {scored}",
        )
    return scored[0] if scored else None


def charges(
    replies: Sequence[Mapping[str, Any]], prices: Mapping[str, Any]
) -> dict[str, int]:
    """Counts answers by their charge against the listed prices.

    The pinned provider also sells these models in a cheaper and a dearer
    service tier, and no answer names the tier that served it. Its charge
    hints at it: a dearer tier's lies above the listed price, a cheaper
    tier's below, where a prompt served from a cache lies too. An answer
    whose charge or tokens were not recorded is not counted.
    """
    counts = {"below": 0, "at": 0, "above": 0}
    for reply in replies:
        listed = (
            (reply["prompt_tokens"] or 0) * prices["usd_per_million_input"]
            + (reply["completion_tokens"] or 0)
            * prices["usd_per_million_output"]
        ) / 1e6
        if reply["cost_usd"] is None or not listed:
            continue
        ratio = reply["cost_usd"] / listed
        if ratio < 0.99:
            counts["below"] += 1
        elif ratio > 1.01:
            counts["above"] += 1
        else:
            counts["at"] += 1
    return counts


def _answered(manifest: Mapping[str, Any]) -> tuple[int, int]:
    """How many of a run's prompts were answered, and how many it has."""
    return (
        sum(each["completed"] for each in manifest["conditions"]),
        sum(
            each["completed"] + each["failed"] + each["pending"]
            for each in manifest["conditions"]
        ),
    )


def _first_try(results: Path, run: str) -> dict[str, Any]:
    """What the outage that a re-run replaces answered and was charged at most.

    Raises:
        DFilterForgeError: Its manifest is not published, or is another
            run's, or shows no outage.
    """
    manifest = _read(results / FOLDER / f"first-try-{run}.json")
    answered, prompts = _answered(manifest)
    stops = [each["stop_reason"] for each in manifest["invocations"]]
    ended = (
        not any(each["pending"] for each in manifest["conditions"])
        or len(stops) >= _MAX_CALLS
        or (not answered and stops[-1] == "budget")
    )
    if (
        manifest["run_id"] != run
        or 2 * answered >= prompts
        or not ended
        or "thinking_not_honoured" in stops
    ):
        raise DFilterForgeError(
            "not_registered", f"{run} was no outage, so no re-run counts"
        )
    return {
        "answered": answered,
        "prompts": prompts,
        "charged_usd_at_most": manifest["charged_usd_upper_bound"],
    }


def _check_sent(
    results: Path, model: str, run: str, name: str
) -> dict[str, Any]:
    """Holds a run to its model's 2026-09-26 test pass and to its arm.

    Returns:
        When its first request was sent and its last invocation ended, how
        many prompts it has and how many were answered, how many answers
        reasoned, and what each condition's answers were charged.

    Raises:
        DFilterForgeError: The run is incomplete, was an outage or stopped
            at the reasoning gate, or sent other settings, prices, attempts,
            pacing or prompts.
    """
    sent = _read(results / name / "run_manifest.json")
    before = _read(results / test_pass(model) / "run_manifest.json")
    wrong = [key for key in _SENT_AS_BEFORE if sent.get(key) != before.get(key)]
    if sent["status"] != "complete":
        wrong.append("status")
    answered, prompt_count = _answered(sent)
    if 2 * answered < prompt_count:
        wrong.append("an outage")
    if any(
        each["stop_reason"] == "thinking_not_honoured"
        for each in sent["invocations"]
    ):
        wrong.append("stopped by the reasoning gate")
    arm = sent["prepare"].get("list_arm") or {"name": "frozen"}
    if arm["name"] != run:
        wrong.append("list_arm")
    # One prompt set serves every model, committed under the first one's id.
    prompt_set = results / run_id(MODELS[0], run) / "prepare.json"
    prompts, frozen = (
        [condition["sha256"] for condition in each["prepare"]["conditions"]]
        for each in (sent, before)
    )
    if (
        not prompt_set.is_file()
        or sent["prepare_sha256"] != file_sha256(prompt_set)
        or (run == "frozen" and prompts != frozen)
    ):
        wrong.append("prompts")
    if wrong:
        raise DFilterForgeError(
            "not_registered",
            f"{name} was not sent as registered: {', '.join(wrong)}",
        )
    conditions = sorted(
        label
        for source, labels in ARMS.values()
        if source == run
        for label in labels
    )
    return {
        "started_at": sent["invocations"][0]["started_at"],
        "finished_at": sent["invocations"][-1]["finished_at"],
        "answered": answered,
        "prompts": prompt_count,
        "reasoned": sum(
            reasoned(reply)
            for condition in conditions
            for reply in _replies(results / name, condition)
        ),
        "charged": {
            condition: charges(
                _replies(results / name, condition), sent["prices"]
            )
            for condition in conditions
        },
    }


def registered(results: Path) -> dict[str, Any]:
    """The registered readings of the arms' test runs."""
    reasons = _not_run(results)
    sent: dict[str, dict[str, Any]] = {}
    models: dict[str, dict[str, Answers]] = {}
    for model in MODELS:
        models[model] = {}
        for run in dict.fromkeys(run for run, _ in ARMS.values()):
            name = _resolve(results, run_id(model, run), reasons)
            if name is None:
                continue
            sent[name] = _check_sent(results, model, run, name)
            if name != run_id(model, run):
                sent[name]["first_try"] = _first_try(
                    results, run_id(model, run)
                )
            for arm, (source, conditions) in ARMS.items():
                if source == run:
                    models[model][arm] = answers(results / name, conditions)
    # The frozen prompts are the 2026-09-26 ones, so that pass's lists and
    # reference answers serve every arm.
    asked = requests(results / test_pass(MODELS[0]))
    return _document(
        "registered",
        {
            "requests": len(asked),
            "requests_with_changed_lists": sum(
                map(FULL_SUBSETS["changed_lists"], asked.values())
            ),
            "not_run": reasons,
            "sent": sent,
            "contrasts": {
                f"{first}_minus_{second}": _contrast(
                    asked, models, first, second
                )
                for first, second in CONTRASTS
            },
            "silent_wrong_by_flag": {
                f"{first}_minus_{second}": _silent_by_flag(
                    asked, models, first, second
                )
                for first, second in CONTRASTS
            },
            "sources": _digests(results, list(sent)),
        },
    )


def documents(results: Path) -> dict[str, dict[str, Any]]:
    """Both documents by file name; the second once an arm's run is scored."""
    built = {"post-hoc.json": post_hoc(results)}
    names = [run_id(model, run) for model in MODELS for run, _ in ARMS.values()]
    if (results / FOLDER / "not-run.json").exists() or any(
        (results / name / "scored").is_dir()
        for run in names
        for name in (run, rerun_id(run))
    ):
        built["reading.json"] = registered(results)
    return built


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the documents; returns the exit status."""
    parser = argparse.ArgumentParser(description="Read the list arms.")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--results", type=Path, default=RESULTS)
    options = parser.parse_args(argv)
    folder = options.results / FOLDER
    try:
        built = documents(options.results)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    status = 0
    for name, document in built.items():
        # Bytes, so a Windows checkout writes and compares what CI does.
        encoded = (canonical_json(document) + "\n").encode("utf-8")
        target = folder / name
        if not options.check:
            folder.mkdir(parents=True, exist_ok=True)
            target.write_bytes(encoded)
        elif not target.is_file() or target.read_bytes() != encoded:
            print(f"{target} differs from its rebuild", file=sys.stderr)
            status = _MISMATCH
    return status


if __name__ == "__main__":
    sys.exit(main())
