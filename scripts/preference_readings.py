"""Make the preference stage's pairs and tables from its committed labels.

``docs/decisions/preference-stage.md`` registers every number here (Pairs,
GRPO gate, and Described, never read). ``scripts/pool_labels.py`` wrote the
labels. For each sampling this writes every seed's ``pairs.jsonl.gz`` and one
``readings.json`` beside them. A pair names its row and the digest of the
prompt the sampler read, and holds the two answers. The gate, the histograms
and the memorisation ladder read the first sampling alone; the fallback
answers the paired pool's prompts alone, and its readings hold its pairs and
the two counts. A seed that its self-check stopped, or that the session then
never started, has no tables, and the gate is not run. The note's entry that
commits the labels dates the gate.

``--check`` rebuilds both and compares them. Nothing here runs tshark or
changes a label. Exit 0 on success, 1 on a mismatch, 2 on an execution
failure.
"""

# The builders load a sibling script and report errors in the same lines.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
import gzip
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

from dfilterforge.canonical import canonical_json
from dfilterforge.errors import DFilterForgeError
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.model_test_cases import ready_test_cases
from dfilterforge.preference_pairs import format_only
from dfilterforge.preference_pairs import GATE
from dfilterforge.preference_pairs import gate
from dfilterforge.preference_pairs import pair
from dfilterforge.preference_pairs import pass_counts
from dfilterforge.preference_pairs import PassCounts
from dfilterforge.preference_pairs import Sample
from dfilterforge.preference_pairs import wilson
from dfilterforge.score_summary import OutcomeV1

SEEDS = (17, 42, 2026)
# Samples per prompt of the first sampling and of the fallback.
SIZES = {1: 8, 2: 16}
MIN_PAIRS = 100
# Every place that shows these answers says so (the note, Sampling).
PATH = "offline vLLM, a second path beside the server; train-probe labels"
SERVED = "the served 2026-10-07 test passes; test-probe scores"
PAIRS = "pairs.jsonl.gz"
READINGS = "readings.json"

Row = dict[str, Any]


def _load_pool_labels() -> ModuleType:
    path = Path(__file__).resolve().parent / "pool_labels.py"
    spec = importlib.util.spec_from_file_location("pool_labels", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("pool_labels.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pool_labels = _load_pool_labels()


def _histogram(groups: Sequence[Sequence[Sample]], size: int) -> Row:
    """Rows by passing samples, and the share the gate reads, split."""
    counts = pass_counts(groups, size)
    plain = format_only(groups)
    return {
        "rows": counts.rows,
        "histogram": list(counts.histogram),
        "pass_at_1": counts.pass_at_1,
        f"pass_at_{size}": counts.pass_at_size,
        "mixed": counts.mixed,
        "mixed_share": counts.mixed / counts.rows,
        "mixed_interval": list(wilson(counts.mixed, counts.rows)),
        "mixed_format_only": plain,
        "mixed_semantic": counts.mixed - plain,
    }


def _ladder(greedy: Iterable[Row], sampled: Mapping[str, Any]) -> Row:
    """Greedy answers right, of how many, by group and predicate count.

    needs_clarification rows are counted apart, under ``open``.
    """
    cells: dict[str, dict[str, list[int]]] = {}
    for row in greedy:
        member = sampled[row["id"]]
        key = str(member.predicates) if member.ready else "open"
        cell = cells.setdefault(member.group, {}).setdefault(key, [0, 0])
        cell[0] += row["passed"]
        cell[1] += 1
    return {name: dict(sorted(found.items())) for name, found in cells.items()}


def _test_rung() -> Row:
    """The ladder's test rung: each seed's served test C4 answers.

    It reads the committed scores of the 2026-10-07 passes, whose answers
    were served and scored on the test probes, unlike the other rungs'. The
    cut was chosen after those scores were public, so it is post hoc.
    """
    predicates = {
        case.case_id: str(len(list(walk_predicates(case.expression))))
        for case in ready_test_cases()
    }
    seeds: Row = {}
    for seed in SEEDS:
        run = f"test-qwen3-1.7b-sft-s{seed}-2026-10-07"
        path = pool_labels.RESULTS.parent / run / "scored" / "outcomes.jsonl"
        cells: dict[str, list[int]] = {}
        for row in map(json.loads, path.read_text("utf-8").splitlines()):
            if (row["condition"], row["gold_status"]) == ("C4", "ready"):
                cell = cells.setdefault(predicates[row["case_id"]], [0, 0])
                cell[0] += row["outcome"] == OutcomeV1.STRONG_EXACT.value
                cell[1] += 1
        seeds[str(seed)] = dict(sorted(cells.items()))
    return {"answers": SERVED, "post_hoc": True, "seeds": seeds}


def _pairs(
    samples: Sequence[Row],
    groups: Mapping[str, Sequence[Sample]],
    sampled: Mapping[str, Any],
) -> list[Row]:
    """The paired rows' pairs, in row order."""
    prompts = {row["id"]: row["prompt_sha256"] for row in samples}
    return [
        {
            "id": name,
            "status": "ready" if member.ready else "needs_clarification",
            "prompt_sha256": prompts[name],
            "chosen": found.chosen.text,
            "rejected": found.rejected.text,
            "chosen_number": found.chosen.number,
            "rejected_number": found.rejected.number,
            "rejected_outcome": found.rejected.outcome.value,
        }
        for name, member in sampled.items()
        if member.group == pool_labels.PAIRED
        and (found := pair(groups[name])) is not None
    ]


def _counts(
    pairs: Sequence[Row], samples: Sequence[Row], sampled: Mapping[str, Any]
) -> Row:
    """The pairs, what they reject, and the two verifier counts."""

    def by(key: str) -> Row:
        return dict(sorted(Counter(row[key] for row in pairs).items()))

    audited = [
        row["audit_rejects"]
        for row in samples
        if row["audit_rejects"] is not None
    ]
    return {
        "pairs": len(pairs),
        "pairs_by_status": by("status"),
        "pairs_by_rejected_outcome": by("rejected_outcome"),
        "audited_chosen": len(audited),
        "audit_rejects": sum(audited),
        "ready_samples": sum(sampled[row["id"]].ready for row in samples),
        "v1_accepts_v2_rejects": sum(
            row["v1_accepts"] is True for row in samples
        ),
        # Of rows that select nothing before the witness tail.
        "v1_cannot_judge": sum(
            row["outcome"] == OutcomeV1.SILENT_WRONG.value
            and row["v1_accepts"] is None
            for row in samples
        ),
    }


def _read_seed(
    source: Path, sampling: int, sampled: Mapping[str, Any]
) -> tuple[list[Row], Row, PassCounts]:
    """One seed's pairs, its tables and the counts the gate reads."""
    size = SIZES[sampling]
    samples = pool_labels.committed(source, pool_labels.SAMPLES)
    groups = pool_labels.samples_by_row(samples)
    if groups.keys() != sampled.keys() or any(
        len(group) != size for group in groups.values()
    ):
        raise pool_labels.LabelsError(
            "rows_missing", f"{source.name} does not cover the rows"
        )
    by_group: dict[str, list[Sequence[Sample]]] = {}
    for name, group in groups.items():
        by_group.setdefault(sampled[name].group, []).append(group)
    pairs = _pairs(samples, groups, sampled)
    tables = _counts(pairs, samples, sampled)
    if sampling == 1:
        greedy = pool_labels.committed(source, pool_labels.GREEDY)
        tables |= {
            "groups": {
                name: _histogram(found, size)
                for name, found in by_group.items()
            },
            "ladder": _ladder(greedy, sampled),
        }
    return pairs, tables, pass_counts(by_group[pool_labels.PAIRED], size)


def _sampled_seeds(folder: Path) -> list[int]:
    """The seeds to read: every one, unless a self-check stopped the session.

    The seeds after the stopped one then have no run. Without a stop, a seed
    that has none is still to be labelled, and reading it is refused.
    """
    ran = [seed for seed in SEEDS if (folder / f"s{seed}").is_dir()]
    passed = [
        seed for seed in ran if pool_labels.was_sampled(folder / f"s{seed}")
    ]
    return list(SEEDS) if passed == ran else passed


def read(sampling: int) -> dict[Path, bytes]:
    """Reads one sampling's committed labels.

    Returns:
        Each sampled seed's pairs, and the readings, by path.

    Raises:
        LabelsError: If a seed has no committed run, or its labels do not
            cover the rows it answers.
    """
    sampled = {
        name: member
        for name, member in pool_labels.members().items()
        if sampling == 1 or member.group == pool_labels.PAIRED
    }
    folder = pool_labels.RESULTS / f"sampling-{sampling}"
    files: dict[Path, bytes] = {}
    seeds: dict[str, Row] = {}
    paired: dict[int, PassCounts] = {}
    for seed in _sampled_seeds(folder):
        source = folder / f"s{seed}"
        pairs, seeds[str(seed)], paired[seed] = _read_seed(
            source, sampling, sampled
        )
        files[source / PAIRS] = pool_labels.pack(pool_labels.lines(pairs))
    complete = len(seeds) == len(SEEDS)
    document: Row = {
        "schema_version": "preference-readings/1.0",
        "answers": PATH,
        "sampling": sampling,
        "samples_per_row": SIZES[sampling],
        "min_pairs": MIN_PAIRS,
        "enough_pairs": complete
        and all(seed["pairs"] >= MIN_PAIRS for seed in seeds.values()),
        "not_sampled": [seed for seed in SEEDS if seed not in paired],
        "seeds": seeds,
    }
    if sampling == 1:
        document["gate"] = {
            "threshold": GATE,
            "reading": gate(paired) if complete else "not run",
        }
        document["test_rung"] = _test_rung()
    text = canonical_json(document) + "\n"
    files[folder / READINGS] = text.encode("utf-8")
    return files


def _unpacked(path: Path, data: bytes) -> bytes:
    """What a check compares: a zlib may pack the same lines differently."""
    return gzip.decompress(data) if path.suffix == ".gz" else data


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks one sampling's readings; returns the status."""
    parser = argparse.ArgumentParser(description="Read the labelled samples.")
    parser.add_argument("--sampling", type=int, choices=SIZES, default=1)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        files = read(args.sampling)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    if args.check:
        stale = [
            path.relative_to(pool_labels.RESULTS).as_posix()
            for path, data in files.items()
            if _unpacked(path, path.read_bytes()) != _unpacked(path, data)
        ]
        print("\n".join(stale) or "unchanged")
        return 1 if stale else 0
    for path, data in files.items():
        path.write_bytes(data)
        print(path.relative_to(pool_labels.RESULTS).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
