"""Counts what the train-data builder yields past v1's candidates.

The dry run's train.jsonl (about 5 MB) is not committed; its sha256, in the
output and in dry-run-manifest.json (the dry run's manifest.json),
identifies it. To remake both from the repository root, with DRY a folder
outside the repository (in Git Bash on Windows, prefix the two docker
commands with MSYS_NO_PATHCONV=1):

    docker compose --profile dev build test
    docker compose --profile dev run --rm --volume DRY:/out test \\
        python scripts/train_data.py --candidates 10400 --output-dir /out
    uv run --frozen python -I docs/decisions/evidence/pool-v1/dry_run.py \\
        DRY data/train/v1 docs/decisions/evidence/pool-v1/dry-run.json

Never let the builder write to its default --output-dir, data/train/v1.

The builder labels one sampler seed's candidates in index order, so a
longer build starts with v1's rows. Before counting, this script requires
that each manifest names the sha256 of its own train.jsonl, that the two
manifests agree on the sampler seed, probes, tools and dev and test gold,
that v1's train.jsonl is a byte prefix of the dry run's, and that the rows
past it, the pool, come from candidates v1 never sampled. The drop counts
past v1, the dry run's minus v1's, also assume that v1's drops recur for
its own candidates, which the rows cannot show and
``scripts/train_data.py --check`` on data/train/v1 does.

The pool is counted in budgets of 500 candidates past v1, budget B being
candidates 2,400 to 2,399 + B, under four readings of a rule on the frames
the three train probes select:

- ``none``: no such rule.
- ``ready_vs_v1_ready``: a ready row goes when its frames equal those of a
  v1 ready row; needs_clarification rows stay.
- ``all_vs_v1_ready``: any row goes when its frames equal those of a v1
  ready row, the scope of the builder's dev_test_frames rule.
- ``all_vs_v1_all``: any row goes when its frames equal those of any v1
  row.

For ``ready_vs_v1_ready`` each budget also gives the needs_clarification
cap that keeps v1's ratio, floor(ready x v1 needs_clarification / v1
ready), and the rows the pool would hold under it.

Usage: uv run --frozen python -I dry_run.py DRY_RUN_DIR V1_DIR OUTPUT_JSON
Exit 0 on success, 1 with the reason when a check fails.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

from dfilterforge.train_combos import ngrams

STEP = 500
CAPPED = "ready_vs_v1_ready"
_AGREE = ("sampler_seed", "probes", "tools", "dev_test")
Row = dict[str, Any]
Frames = tuple[tuple[int, ...], ...]
Words = frozenset[tuple[str, ...]]


class DryRunError(Exception):
    """A check before counting failed."""


def _frames(row: Row) -> Frames:
    return tuple(tuple(selected) for selected in row["frames"])


def _ready(row: Row) -> bool:
    return row["target"]["status"] == "ready"


def _count(values: Iterable[object]) -> dict[str, int]:
    return dict(sorted(Counter(str(value) for value in values).items()))


def _load(directory: Path) -> tuple[bytes, dict[str, Any]]:
    """Returns one build's train.jsonl bytes and its manifest."""
    data = (directory / "train.jsonl").read_bytes()
    manifest = json.loads((directory / "manifest.json").read_text("utf-8"))
    if manifest["files"]["train.jsonl"] != hashlib.sha256(data).hexdigest():
        raise DryRunError(
            f"{directory.name}/manifest.json names another train.jsonl"
        )
    return data, manifest


def _rows(data: bytes) -> list[Row]:
    return [json.loads(line) for line in data.split(b"\n") if line]


def _split(
    v1_dir: Path, dry_dir: Path
) -> tuple[list[Row], list[Row], dict[str, Any]]:
    """Returns v1's rows, the pool's rows and the inputs, after the checks."""
    v1_bytes, v1_manifest = _load(v1_dir)
    dry_bytes, dry_manifest = _load(dry_dir)
    for key in _AGREE:
        if v1_manifest[key] != dry_manifest[key]:
            raise DryRunError(f"the two manifests differ in {key}")
    first = int(v1_manifest["candidates"])
    last = int(dry_manifest["candidates"])
    if last <= first or (last - first) % STEP:
        raise DryRunError(
            f"the dry run must sample a positive multiple of {STEP}"
            " candidates past v1"
        )
    if not dry_bytes.startswith(v1_bytes):
        raise DryRunError("the dry run's train.jsonl does not start with v1's")
    v1 = _rows(v1_bytes)
    pool = _rows(dry_bytes[len(v1_bytes) :])
    if any(row["candidate"] >= first for row in v1) or any(
        not first <= row["candidate"] < last for row in pool
    ):
        raise DryRunError("a row lies outside its build's candidate range")
    dropped = {
        rule: dry_manifest["dropped"][rule] - v1_manifest["dropped"][rule]
        for rule in sorted(dry_manifest["dropped"])
    }
    inputs = {
        "dry_run_candidates": last,
        "dry_run_train_sha256": hashlib.sha256(dry_bytes).hexdigest(),
        "dropped_past_v1": {"candidates": [first, last - 1], **dropped},
        "v1_candidates": first,
        "v1_train_sha256": hashlib.sha256(v1_bytes).hexdigest(),
    }
    return v1, pool, inputs


def _readings(v1: Sequence[Row]) -> dict[str, Callable[[Row], bool]]:
    """Returns which pool rows each reading keeps."""
    ready = frozenset(_frames(row) for row in v1 if _ready(row))
    every = frozenset(_frames(row) for row in v1)
    return {
        "none": lambda row: True,
        CAPPED: lambda row: not (_ready(row) and _frames(row) in ready),
        "all_vs_v1_ready": lambda row: _frames(row) not in ready,
        "all_vs_v1_all": lambda row: _frames(row) not in every,
    }


def _tally(rows: Sequence[Row], v1_words: Words) -> dict[str, Any]:
    ready = sum(1 for row in rows if _ready(row))
    return {
        "rows": len(rows),
        "ready": ready,
        "needs_clarification": len(rows) - ready,
        "distinct_frame_sets": len({_frames(row) for row in rows}),
        "predicates": _count(row["predicates"] for row in rows),
        "depth": _count(row["depth"] for row in rows),
        "missing_slots": _count(
            slot for row in rows for slot in row["target"]["missing_slots"]
        ),
        "shares_8_word_run_with_v1": sum(
            1 for row in rows if ngrams(row["request"]) & v1_words
        ),
    }


def _overlap(v1: Sequence[Row], pool: Sequence[Row]) -> dict[str, int]:
    """Counts pool rows that repeat a v1 row's text, key or filter."""
    seen = {
        key: {row[key] for row in v1}
        for key in ("request", "canonical_key", "filter")
    }
    repeats = Counter(row["request"] for row in pool)
    counts = {
        f"same_{key}_as_v1": sum(1 for row in pool if row[key] in values)
        for key, values in seen.items()
    }
    counts["repeated_request_in_pool"] = sum(
        count - 1 for count in repeats.values()
    )
    return counts


def _steps(
    kept: dict[str, list[Row]],
    span: tuple[int, int],
    v1_words: Words,
    ratio: tuple[int, int],
) -> list[dict[str, Any]]:
    """Tallies each reading's rows per budget; ratio is v1's (nc, ready)."""
    first, last = span
    steps: list[dict[str, Any]] = []
    for budget in range(STEP, last - first + 1, STEP):
        end = first + budget
        step: dict[str, Any] = {
            "budget": budget,
            "candidates": [first, end - 1],
        }
        for name, rows in kept.items():
            step[name] = _tally(
                [row for row in rows if row["candidate"] < end], v1_words
            )
        _cap(step[CAPPED], ratio)
        steps.append(step)
    return steps


def _cap(tally: dict[str, Any], ratio: tuple[int, int]) -> None:
    """Adds the needs_clarification cap that keeps v1's (nc, ready) ratio."""
    clarify, ready = ratio
    cap = tally["ready"] * clarify // ready
    tally["needs_clarification_cap"] = cap
    tally["rows_with_cap"] = tally["ready"] + min(
        cap, tally["needs_clarification"]
    )


def _summary(v1: Sequence[Row]) -> dict[str, int]:
    ready = sum(1 for row in v1 if _ready(row))
    return {
        "rows": len(v1),
        "ready": ready,
        "needs_clarification": len(v1) - ready,
        "frame_sets_ready": len({_frames(row) for row in v1 if _ready(row)}),
        "frame_sets_all": len({_frames(row) for row in v1}),
    }


def _words(rows: Sequence[Row]) -> Words:
    return frozenset[tuple[str, ...]]().union(
        *(ngrams(row["request"]) for row in rows)
    )


def count(dry_dir: Path, v1_dir: Path) -> dict[str, Any]:
    """Returns the yield report; raises DryRunError when a check fails."""
    v1, pool, inputs = _split(v1_dir, dry_dir)
    summary = _summary(v1)
    kept = {
        name: [row for row in pool if keep(row)]
        for name, keep in _readings(v1).items()
    }
    return {
        "schema_version": "pool-v1-dry-run/1.1",
        "inputs": inputs,
        "v1": summary,
        "overlap_with_v1": _overlap(v1, pool),
        "steps": _steps(
            kept,
            (int(inputs["v1_candidates"]), int(inputs["dry_run_candidates"])),
            _words(v1),
            (summary["needs_clarification"], summary["ready"]),
        ),
    }


def _table(report: dict[str, Any]) -> str:
    names = ("none", CAPPED, "all_vs_v1_ready", "all_vs_v1_all")
    lines = [
        "budget (candidates) | rows (ready/needs_clarification): "
        + " | ".join(names)
        + f" | {CAPPED} with cap"
    ]
    for step in report["steps"]:
        cells = [
            f"{step[n]['rows']} ({step[n]['ready']}/"
            f"{step[n]['needs_clarification']})"
            for n in names
        ]
        capped = step[CAPPED]
        cells.append(
            f"{capped['rows_with_cap']} ({capped['ready']}/"
            f"{capped['rows_with_cap'] - capped['ready']})"
        )
        low, high = step["candidates"]
        lines.append(f"{step['budget']} ({low}-{high}) | " + " | ".join(cells))
    return "\n".join(lines)


def main(argv: Sequence[str]) -> int:
    """Writes the report and prints the yield table; returns the status."""
    dry_dir, v1_dir, output = (Path(arg) for arg in argv)
    try:
        report = count(dry_dir, v1_dir)
    except DryRunError as error:
        print(error, file=sys.stderr)
        return 1
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    output.write_bytes(text.encode("ascii"))
    print(_table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
