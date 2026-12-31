"""Score committed C4 answers again with each unknown field name snapped.

``docs/decisions/list-consistency.md`` (The name snap) registers the rule. An
answer that scoring found invalid because it uses a field name the frozen
catalog lacks is changed: each such name becomes the nearest name of the
request's own list. The scorer then reads the changed answer as it reads any
other. Two rules are scored. ``protocol`` considers the listed names with the
same part before the first dot, or all of them if none has it, and is the
rule a reading uses. ``distance`` considers all of them and is only shown.

The rows are the base model's and the SFT adapters' runs on the test set and
both field sets, and the list-consistent adapters' once they are scored. No
answer to a flipped list is snapped.

``--check`` rebuilds ``docs/results/list-consistency/name-snap.json`` and
compares it byte for byte. It needs the test image's tshark and catalog.
Exit 0 on success, 1 on a mismatch, 2 when a run cannot be read or scored.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Any, cast

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.catalog_runtime import unknown_names
from dfilterforge.completions import CompletionV1
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.generation import PreparedPromptV1
from dfilterforge.model_split import ModelSplitArtifacts
from dfilterforge.model_split import split_artifacts
from dfilterforge.run_store import load_run
from dfilterforge.run_store import selected_cases
from dfilterforge.runner import TsharkRunner
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.scoring import score_item

SCHEMA_VERSION = "name-snap/1.0"
RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
OUTPUT = Path("list-consistency") / "name-snap.json"
CONDITION = "C4"
RULES = ("protocol", "distance")
SPLITS = ("test", *FIELD_SPLITS)
# The day each set's base and SFT runs were prepared.
PREPARED = {"test": "2026-10-07"} | dict.fromkeys(FIELD_SPLITS, "2026-12-19")
SEEDS = (17, 42, 2026)
WORKERS = 4
_MISMATCH = 1
_FAILURE = 2


def distance(first: str, second: str) -> int:
    """The Levenshtein distance: an insertion, deletion or change costs 1."""
    above = list(range(len(second) + 1))
    for row, letter in enumerate(first, 1):
        line = [row]
        for column, other in enumerate(second, 1):
            line.append(
                min(
                    above[column] + 1,
                    line[-1] + 1,
                    above[column - 1] + (letter != other),
                )
            )
        above = line
    return above[-1]


def nearest(name: str, listed: Sequence[str], rule: str) -> str:
    """The listed name an unknown one becomes; ``listed`` is best first."""
    pool = listed
    if rule == "protocol":
        part = name.partition(".")[0]
        pool = [other for other in listed if other.partition(".")[0] == part]
    # min keeps the first of equals, which is the better ranked.
    return min(pool or listed, key=lambda other: distance(name, other))


def _names(node: Any) -> Iterator[str]:
    """Every field name in a typed IR read as plain JSON."""
    if isinstance(node, list):
        for child in cast(list[Any], node):
            yield from _names(child)
    elif isinstance(node, dict):
        branch = cast(dict[str, Any], node)
        if isinstance(branch.get("field"), str):
            yield branch["field"]
        for child in branch.values():
            yield from _names(child)


def _renamed(node: Any, names: Mapping[str, str]) -> Any:
    """The same JSON value with each field name replaced as ``names`` says."""
    if isinstance(node, list):
        return [_renamed(child, names) for child in cast(list[Any], node)]
    if not isinstance(node, dict):
        return node
    return {
        key: (
            names.get(value, value)
            if key == "field" and isinstance(value, str)
            else _renamed(value, names)
        )
        for key, value in cast(dict[str, Any], node).items()
    }


def snap(
    answer: Mapping[str, Any],
    listed: Sequence[str],
    unknown: Collection[str],
    rule: str,
) -> tuple[dict[str, str], str]:
    """The names one answer changes, and the changed answer's text."""
    names = {name: nearest(name, listed, rule) for name in sorted(unknown)}
    intent = _renamed(answer["intent_ir"], names)
    return names, json.dumps({**answer, "intent_ir": intent})


def run_ids(results: Path) -> list[str]:
    """Every run the snap reads, by set and then by row."""
    found: list[str] = []
    for split in SPLITS:
        rows = ("", *(f"-sft-s{seed}" for seed in SEEDS))
        found += [f"{split}-qwen3-1.7b{r}-{PREPARED[split]}" for r in rows]
        found += sorted(
            path.parent.name
            for path in results.glob(f"{split}-qwen3-1.7b-lcs-s*/scored")
            if "-flip-" not in path.parent.name
        )
    return found


def _split(run: str) -> str:
    """The set a run id starts with."""
    return run.partition("-")[0]


def _outcomes(run_dir: Path) -> dict[str, ItemOutcomeV1]:
    """A run's committed C4 outcomes by item id."""
    text = (run_dir / "scored" / "outcomes.jsonl").read_text("utf-8")
    items = map(ItemOutcomeV1.model_validate_json, text.splitlines())
    return {i.item_id: i for i in items if i.condition == CONDITION}


def snapped_run(
    run_dir: Path, artifacts: ModelSplitArtifacts, runner: TsharkRunner
) -> dict[str, Any]:
    """Scores one run's changed answers, and counts what they become.

    Raises:
        DFilterForgeError: The run cannot be read, or an answer cannot be
            scored for a reason that is not its own.
    """
    loaded = load_run(run_dir)
    prompts = loaded.prepared[CONDITION][0].prompts
    routes, _, _ = selected_cases(prompts, artifacts.gold, _split(run_dir.name))
    requests = {item.item_id: item.intent for item in artifacts.inputs}
    replies = {
        reply.item_id: reply
        for reply in loaded.completions[CONDITION].completions
    }
    manifest = loaded.manifest
    assert manifest is not None

    def rescore(
        prompt: PreparedPromptV1, reply: CompletionV1, text: str
    ) -> dict[str, Any]:
        outcome, _, _ = score_item(
            prompt,
            reply.model_copy(update={"response_text": text}),
            routes[prompt.item_id],
            artifacts.inputs_path.parent / "captures",
            run_id=run_dir.name,
            created_at=manifest.created_at,
            code_revision=SCHEMA_VERSION,
            model_hash=SCHEMA_VERSION,
            runner=runner,
            request=requests[prompt.item_id],
        )
        return {"outcome": outcome.outcome, "error_code": outcome.error_code}

    def change(prompt: PreparedPromptV1) -> dict[str, Any]:
        reply = replies[prompt.item_id]
        answer = json.loads(reply.response_text or "")
        unknown = unknown_names(set(_names(answer["intent_ir"])))
        listed = [field.abbreviation for field in prompt.retrieved_fields]
        found: dict[str, Any] = {}
        scored: dict[str, dict[str, Any]] = {}
        for rule in RULES:
            names, text = snap(answer, listed, unknown, rule)
            if text not in scored:
                scored[text] = rescore(prompt, reply, text)
            found[rule] = {"names": names, **scored[text]}
        return found

    outcomes = _outcomes(run_dir)
    changed = [
        prompt
        for prompt in prompts
        if outcomes[prompt.item_id].error_code == "unknown_field"
    ]
    with ThreadPoolExecutor(WORKERS) as pool:
        answers = dict(
            zip(
                (prompt.item_id for prompt in changed),
                pool.map(change, changed),
                strict=True,
            )
        )
    return {
        "answers": answers,
        "became": {
            rule: Counter(
                answer[rule]["outcome"] for answer in answers.values()
            )
            for rule in RULES
        },
    }


def build(results: Path) -> dict[str, Any]:
    """Snaps and scores every run's answers with an unknown field name.

    Raises:
        DFilterForgeError: As :func:`snapped_run`.
    """
    runner = TsharkRunner()
    runs: dict[str, Any] = {}
    sources: dict[str, str] = {}
    with TemporaryDirectory(prefix="dfilterforge-name-snap-") as staging:
        # Dev and test are written together, and so are the field sets.
        written = {
            split: split_artifacts(Path(staging) / split, split)
            for split in (SPLITS[0], FIELD_SPLITS[0])
        }
        for run in run_ids(results):
            artifacts = written.get(_split(run), written[FIELD_SPLITS[0]])
            runs[run] = snapped_run(results / run, artifacts, runner)
            for name in (
                f"completions/{CONDITION}.json",
                "scored/outcomes.jsonl",
            ):
                sources[f"docs/results/{run}/{name}"] = file_sha256(
                    results / run / name
                )
    return {
        "schema_version": SCHEMA_VERSION,
        "post_hoc": True,
        "condition": CONDITION,
        "runs": runs,
        "sources": sources,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the snapped scores; returns the exit status."""
    parser = argparse.ArgumentParser(description="Score snapped answers.")
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args(argv)
    try:
        scores = build(options.results)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    target = options.results / OUTPUT
    # Bytes, so a Windows checkout writes and compares what CI does.
    encoded = (canonical_json(scores) + "\n").encode("utf-8")
    if not options.check:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
    elif not target.is_file() or target.read_bytes() != encoded:
        print(f"{target} differs from its rebuild", file=sys.stderr)
        return _MISMATCH
    return 0


if __name__ == "__main__":
    sys.exit(main())
