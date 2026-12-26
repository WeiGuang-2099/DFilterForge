"""Build the preference stage's prompt pool, pool-v1, and its pilot rows.

``docs/decisions/preference-stage.md`` registers both (Pool, and Reworded
requests); where this file and that note differ, the note holds.

``scripts/train_data.py``, imported unchanged, labels candidates 0 to
``CANDIDATES`` of the training sampler with pinned tshark and applies v1's
drop rules, so the first rows it keeps must be v1's byte for byte. Of the
candidates after v1's, a ready row that selects the frames of a v1 ready
row on the train probes is dropped too (``v1_frames``). Then:

- ``pool.jsonl``: what is kept of candidates 2,400 to 8,399, with
  needs_clarification rows capped at v1's share, each row on the paired or
  the held-out side of a 70/30 split by frame-set groups.
- ``pilot-1.jsonl`` and ``pilot-2.jsonl``: 30 rows each, drawn from what is
  kept of candidates 8,400 to 10,399. They only test the rewording.

The build stops unless its counts are the dry run's. ``--check`` rebuilds
the committed files and compares them byte for byte. Exit 0 on success, 1
on a mismatch, 2 on an execution failure.
"""

# The builders load a sibling script and report errors in the same lines.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
from typing import Any

from dfilterforge.canonical import canonical_json
from dfilterforge.catalog_runtime import bind_catalog
from dfilterforge.compiler import compile_intent
from dfilterforge.errors import DFilterForgeError
from dfilterforge.intent_ir import IntentIrV1
from dfilterforge.runner import RunResult
from dfilterforge.runner import TsharkRunner
from dfilterforge.train_combos import canonical_key
from dfilterforge.train_combos import sample_combo

ROOT = Path(__file__).resolve().parents[1]
V1 = ROOT / "data" / "train" / "v1" / "train.jsonl"
OUTPUT_DIR = ROOT / "data" / "train" / "pool-v1"
POOL = "pool.jsonl"
PILOTS = ("pilot-1.jsonl", "pilot-2.jsonl")
MANIFEST = "manifest.json"
SEED = 17
# The pool's candidates and the pilots', after the training set's 2,400.
POOL_RANGE = range(2400, 8400)
PILOT_RANGE = range(8400, 10400)
CANDIDATES = PILOT_RANGE.stop
# v1's needs_clarification and ready rows, whose ratio caps the pool's.
V1_RATIO = (211, 1088)
# Ready and needs_clarification rows of one pilot.
PILOT_ROWS = (25, 5)
# What the registered dry run counts at a budget of 6,000 candidates
# (docs/decisions/evidence/pool-v1/dry-run.json): ready rows,
# needs_clarification rows before and after the cap, and the pool.
DRY_RUN = (897, 452, 173, 1070)
WORKERS = 8
_MISMATCH = 1
_FAILURE = 2

Row = dict[str, Any]
Frames = tuple[tuple[int, ...], ...]


def _load_train_data() -> ModuleType:
    """Loads scripts/train_data.py by path, for its gate and probes."""
    spec = importlib.util.spec_from_file_location(
        "pool_data_train_data", Path(__file__).with_name("train_data.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/train_data.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


train_data = _load_train_data()


class PoolError(DFilterForgeError):
    """A pool that is not the registered one."""


class AheadRunner(TsharkRunner):
    """The pinned runner, which can run filters ahead of time in parallel.

    A result is kept by the probe's file name and the filter. The train
    probes are the same bytes under the same names wherever they are
    written, so a run made on one copy answers for every other.
    """

    def __init__(self) -> None:
        super().__init__()
        self._done: dict[tuple[str, str], RunResult] = {}

    def run(self, capture: Path, display_filter: str) -> RunResult:
        """Returns the kept result, or runs tshark and keeps it."""
        key = (capture.name, display_filter)
        if key not in self._done:
            self._done[key] = super().run(capture, display_filter)
        return self._done[key]

    def run_ahead(
        self, captures: Sequence[Path], filters: Iterable[str]
    ) -> None:
        """Runs every filter on every capture, ``WORKERS`` at a time."""
        jobs = [(path, text) for text in filters for path in captures]

        def run(job: tuple[Path, str]) -> None:
            self.run(*job)

        with ThreadPoolExecutor(WORKERS) as pool:
            # Reading every result raises the first run's error, if any.
            list(pool.map(run, jobs))


def frames_of(row: Row) -> Frames:
    """The frames a row's gold selects on each train probe."""
    return tuple(tuple(selected) for selected in row["frames"])


def is_ready(row: Row) -> bool:
    """Whether the row's request can be answered as it stands."""
    return row["target"]["status"] == "ready"


def read_rows(path: Path) -> list[Row]:
    """Reads one JSON object per line."""
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def label(candidates: int, runner: AheadRunner) -> tuple[list[Row], Row]:
    """Returns the rows and manifest scripts/train_data.py builds.

    Raises:
        PoolError: If the first rows are not v1's, byte for byte.
    """
    combos = [
        sample_combo(train_data.SAMPLER_SEED, index)
        for index in range(candidates)
    ]
    # The gate drops a repeated canonical key before it runs tshark, so
    # only the first candidate with each key is worth running ahead.
    first = {canonical_key(combo.expression): combo for combo in combos[::-1]}
    intents = [IntentIrV1(expression=c.expression) for c in first.values()]
    catalog = bind_catalog(runner, tuple(intents))
    with TemporaryDirectory(prefix="dfilterforge-pool-") as staging:
        probes = train_data.write_probes(Path(staging, "probes"))
        runner.run_ahead(
            [probe.capture_path for probe in probes],
            {compile_intent(intent, catalog) for intent in intents},
        )
        built = Path(staging, "rows")
        train_data.build(built, candidates, runner)
        data = (built / "train.jsonl").read_bytes()
        manifest = json.loads((built / "manifest.json").read_text("utf-8"))
        rows = read_rows(built / "train.jsonl")
    if not data.startswith(V1.read_bytes()):
        raise PoolError("v1_differs", "The build does not start with v1's rows")
    return rows, manifest


def keep(rows: Sequence[Row], candidates: range) -> list[Row]:
    """Returns the rows of ``candidates`` that ``v1_frames`` keeps."""
    seen = {
        frames_of(row)
        for row in rows
        if row["candidate"] < POOL_RANGE.start and is_ready(row)
    }
    return [
        row
        for row in rows
        if row["candidate"] in candidates
        and not (is_ready(row) and frames_of(row) in seen)
    ]


def cap(rows: Sequence[Row]) -> list[Row]:
    """Draws needs_clarification rows down to v1's share of the ready ones.

    Returns:
        Every ready row and the drawn ones, in their order in ``rows``.
    """
    ready = [row for row in rows if is_ready(row)]
    clarify = [row for row in rows if not is_ready(row)]
    limit = len(ready) * V1_RATIO[0] // V1_RATIO[1]
    if len(clarify) > limit:
        clarify = random.Random(SEED).sample(clarify, limit)
    kept = {row["id"] for row in (*ready, *clarify)}
    return [row for row in rows if row["id"] in kept]


def paired_ids(rows: Sequence[Row]) -> set[str]:
    """Returns the ids on the paired side of the 70/30 split.

    Rows that select the same frames on the train probes stay together.
    """
    groups: dict[Frames, list[str]] = {}
    for row in rows:
        groups.setdefault(frames_of(row), []).append(row["id"])
    order = sorted(groups)
    random.Random(SEED).shuffle(order)
    paired: set[str] = set()
    for frames in order:
        if 10 * len(paired) >= 7 * len(rows):
            break
        paired.update(groups[frames])
    return paired


def _named(rows: Iterable[Row], prefix: str) -> list[Row]:
    """Numbers rows in order under a prefix, in place of their v1-style ids."""
    return [
        row | {"id": f"{prefix}-{number:04d}"}
        for number, row in enumerate(rows, 1)
    ]


def make_pool(rows: Sequence[Row]) -> list[Row]:
    """Returns the registered pool from the labelled rows.

    Raises:
        PoolError: If the counts are not the dry run's.
    """
    kept = keep(rows, POOL_RANGE)
    ready = sum(map(is_ready, kept))
    pool = _named(cap(kept), "pool")
    counts = (ready, len(kept) - ready, len(pool) - ready, len(pool))
    if counts != DRY_RUN:
        raise PoolError("dry_run_differs", f"{counts} against {DRY_RUN}")
    paired = paired_ids(pool)
    return [
        row | {"side": "paired" if row["id"] in paired else "held_out"}
        for row in pool
    ]


def make_pilots(rows: Sequence[Row]) -> tuple[list[Row], list[Row]]:
    """Draws the two pilots' rows, each in candidate order."""
    kept = keep(rows, PILOT_RANGE)
    rng = random.Random(SEED)
    drawn = [
        rng.sample([row for row in kept if is_ready(row) is status], 2 * count)
        for status, count in zip((True, False), PILOT_ROWS)
    ]
    first, second = (
        sorted(
            (
                row
                for rows_of, count in zip(drawn, PILOT_ROWS)
                for row in rows_of[pilot * count : (pilot + 1) * count]
            ),
            key=lambda row: row["candidate"],
        )
        for pilot in range(2)
    )
    named = _named((*first, *second), "pilot")
    return named[: len(first)], named[len(first) :]


def tally(rows: Sequence[Row]) -> dict[str, object]:
    """Counts rows by status, open slot, predicates and depth."""
    values: dict[str, Iterable[object]] = {
        "status": (row["target"]["status"] for row in rows),
        "slot": (s for row in rows for s in row["target"]["missing_slots"]),
        "predicates": (row["predicates"] for row in rows),
        "depth": (row["depth"] for row in rows),
    }
    counts: dict[str, object] = {
        name: dict(sorted(Counter(map(str, value)).items()))
        for name, value in values.items()
    }
    return {"rows": len(rows)} | counts


def _encode(rows: Iterable[Row]) -> bytes:
    return "".join(canonical_json(row) + "\n" for row in rows).encode("utf-8")


def build(directory: Path, runner: AheadRunner) -> None:
    """Writes the pool, the two pilots and their manifest.

    Raises:
        DFilterForgeError: If the build does not start with v1's rows or
            does not reproduce the dry run's counts.
    """
    rows, labelled = label(CANDIDATES, runner)
    pool = make_pool(rows)
    pilots = make_pilots(rows)
    files = {POOL: _encode(pool)} | {
        name: _encode(pilot) for name, pilot in zip(PILOTS, pilots)
    }
    before = [row for row in rows if row["candidate"] in POOL_RANGE]
    kept = keep(rows, POOL_RANGE)
    manifest = {
        "schema_version": "pool-set/1.0",
        "sampler_seed": labelled["sampler_seed"],
        "candidates": [POOL_RANGE.start, POOL_RANGE.stop - 1],
        "kept_by_v1_rules": len(before),
        "dropped_by_v1_frames": len(before) - len(kept),
        "before_cap": tally(kept),
        "pool": tally(pool),
        "sides": {
            side: tally([row for row in pool if row["side"] == side])
            for side in ("paired", "held_out")
        },
        "frame_sets": len({frames_of(row) for row in pool}),
        "pilots": {
            "candidates": [PILOT_RANGE.start, PILOT_RANGE.stop - 1],
            **{name: tally(pilot) for name, pilot in zip(PILOTS, pilots)},
        },
        "probes": labelled["probes"],
        "tools": labelled["tools"],
        "files": {
            name: hashlib.sha256(data).hexdigest()
            for name, data in files.items()
        },
    }
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (directory / name).write_bytes(data)
    (directory / MANIFEST).write_bytes(
        (canonical_json(manifest) + "\n").encode("utf-8")
    )


def check(directory: Path, runner: AheadRunner) -> bool:
    """Rebuilds the files and compares them byte for byte."""
    with TemporaryDirectory(prefix="dfilterforge-pool-check-") as rebuilt:
        build(Path(rebuilt), runner)
        return all(
            (directory / name).is_file()
            and (directory / name).read_bytes()
            == Path(rebuilt, name).read_bytes()
            for name in (POOL, *PILOTS, MANIFEST)
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Builds or checks the pool; returns the exit status."""
    parser = argparse.ArgumentParser(description="Build the prompt pool.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.check:
            if check(args.output_dir, AheadRunner()):
                return 0
            print("the pool differs from its rebuild", file=sys.stderr)
            return _MISMATCH
        build(args.output_dir, AheadRunner())
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    except OSError as error:
        print(f"io_error: {error.strerror}", file=sys.stderr)
        return _FAILURE
    print((args.output_dir / MANIFEST).read_text("utf-8"), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
