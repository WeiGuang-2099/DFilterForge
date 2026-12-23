"""The committed prompt pool is new to the models and rebuilds.

Every test reads data/train/pool-v1. A full rebuild runs tshark some 20,000
times, so these label again only the pool's first candidates and a draw of
its rows; ``scripts/pool_data.py --check`` does the rest.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import random
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.canonical import file_sha256
from dfilterforge.catalog_runtime import bind_catalog
from dfilterforge.catalog_runtime import tshark_types
from dfilterforge.compiler import compile_intent
from dfilterforge.intent_ir import GenerationStatus
from dfilterforge.intent_ir import IntentIrV1
from dfilterforge.model_split import model_semantic_cases
from dfilterforge.runner import TsharkRunner
from dfilterforge.shortcuts import find_shortcuts
from dfilterforge.shortcuts import references
from dfilterforge.train_combos import canonical_key
from dfilterforge.train_combos import ngrams
from dfilterforge.train_combos import sample_combo

_ROOT = Path(__file__).resolve().parents[1]
_LINUX = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Runner requires a Linux container",
)
# How many of the pool's first candidates, and of its rows, tshark labels.
_PREFIX = 40
_DRAW = 30


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "pool_data", _ROOT / "scripts" / "pool_data.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("pool_data cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pd = _load()


def _rows(name: str) -> list[dict[str, Any]]:
    return pd.read_rows(pd.OUTPUT_DIR / name)


def _pilots() -> list[dict[str, Any]]:
    return [row for name in pd.PILOTS for row in _rows(name)]


def _ready_frames(rows: list[dict[str, Any]]) -> set[Any]:
    return {pd.frames_of(row) for row in rows if pd.is_ready(row)}


def test_no_pool_or_pilot_row_repeats_training_dev_or_test() -> None:
    """Neither a composition, a request, a long word run nor a frame set."""
    v1, pool, pilots = pd.read_rows(pd.V1), _rows(pd.POOL), _pilots()
    rows = pool + pilots
    gold_keys = {canonical_key(c.expression) for c in model_semantic_cases()}
    gold_runs: set[tuple[str, ...]] = set()
    for request in pd.train_data.dev_test_requests():
        gold_runs |= ngrams(request)

    for name in ("canonical_key", "request"):
        values = [row[name] for row in rows]
        assert len(set(values)) == len(values)
        assert not set(values) & {row[name] for row in v1}
    assert not {row["canonical_key"] for row in rows} & gold_keys
    assert all(
        row["canonical_key"]
        == canonical_key(IntentIrV1.model_validate(row["ir"]).expression)
        for row in rows
    )
    assert not any(ngrams(row["request"]) & gold_runs for row in rows)
    assert not _ready_frames(rows) & _ready_frames(v1)


def test_the_sides_split_the_pool_by_frame_sets() -> None:
    rows = _rows(pd.POOL)
    paired = {row["id"] for row in rows if row["side"] == "paired"}
    sides = {
        side: {pd.frames_of(row) for row in rows if row["side"] == side}
        for side in ("paired", "held_out")
    }

    assert paired == pd.paired_ids(rows)
    assert not sides["paired"] & sides["held_out"]
    assert 0.70 <= len(paired) / len(rows) < 0.71


def test_the_files_are_the_ones_their_manifest_counts() -> None:
    manifest = json.loads((pd.OUTPUT_DIR / pd.MANIFEST).read_text("utf-8"))
    rows = _rows(pd.POOL)
    ready = sum(map(pd.is_ready, rows))

    assert manifest["files"] == {
        name: file_sha256(pd.OUTPUT_DIR / name)
        for name in (pd.POOL, *pd.PILOTS)
    }
    assert manifest["pool"] == pd.tally(rows)
    assert (ready, len(rows) - ready, len(rows)) == (
        pd.DRY_RUN[0],
        *pd.DRY_RUN[2:],
    )
    for name in pd.PILOTS:
        pilot = _rows(name)
        ready = sum(map(pd.is_ready, pilot))
        assert (ready, len(pilot) - ready) == pd.PILOT_ROWS
        assert {row["candidate"] for row in pilot} <= set(pd.PILOT_RANGE)


@_LINUX
def test_tshark_labels_the_pool_as_committed(tmp_path: Path) -> None:
    """The first candidates admit the committed rows; a draw relabels.

    A candidate the gate admits and the pool lacks is a ready row with the
    frames of a v1 one, or a needs_clarification row over the cap.
    """
    runner = TsharkRunner()
    start = pd.POOL_RANGE.start
    combos = [
        sample_combo(pd.train_data.SAMPLER_SEED, index)
        for index in range(start + _PREFIX)
    ]
    catalog = bind_catalog(
        runner,
        tuple(IntentIrV1(expression=combo.expression) for combo in combos)
        + tuple(case.canonical_ir for case in model_semantic_cases()),
    )
    gate = pd.train_data.Gate(
        runner, pd.train_data.write_probes(tmp_path), catalog
    )
    gate.seen |= {canonical_key(combo.expression) for combo in combos[:start]}
    admitted = {
        combo.index: (combo.request, *found)
        for combo in combos[start:]
        if (found := gate.admit(combo)) is not None
    }
    rows = _rows(pd.POOL)
    committed = {
        row["candidate"]: (row["request"], row["filter"], pd.frames_of(row))
        for row in rows
        if row["candidate"] < start + _PREFIX
    }
    trained = _ready_frames(pd.read_rows(pd.V1))

    assert len(committed) > 5 and committed.items() <= admitted.items()
    for index in admitted.keys() - committed.keys():
        assert (
            combos[index].target.status is GenerationStatus.NEEDS_CLARIFICATION
            or admitted[index][2] in trained
        )
    everything = rows + _pilots()
    assert not {pd.frames_of(row) for row in everything} & gate.gold.frames
    named = {row["id"]: references(row["filter"]) for row in everything}
    types = tshark_types({f for found in named.values() for f in found.fields})
    for row in everything:
        intent = IntentIrV1.model_validate(row["ir"])
        assert compile_intent(intent, catalog) == row["filter"]
        assert not find_shortcuts(named[row["id"]], row["request"], types)
        assert not gate.degenerate(pd.frames_of(row))
    for row in random.Random(0).sample(everything, _DRAW):
        assert gate.frames(row["filter"]) == pd.frames_of(row)


def test_a_build_that_is_not_the_dry_runs_is_refused() -> None:
    with pytest.raises(pd.PoolError, match="against"):
        pd.make_pool(_rows(pd.POOL)[:100])


def _row(candidate: int, ready: bool, frame: int) -> dict[str, Any]:
    """A labelled candidate with only what the draws read."""
    return {
        "id": str(candidate),
        "candidate": candidate,
        "frames": [[frame]],
        "target": {"status": "ready" if ready else "needs_clarification"},
    }


def test_the_cap_draws_clarification_rows_at_v1s_ratio() -> None:
    """floor(20 x 211 / 1,088) = 3 of the 20 stay, in file order."""
    rows = [_row(number, number % 2 == 0, number) for number in range(40)]
    clarify = [row["id"] for row in rows if not pd.is_ready(row)]
    drawn = random.Random(17).sample(clarify, 3)

    assert [row["id"] for row in pd.cap(rows)] == [
        row["id"] for row in rows if pd.is_ready(row) or row["id"] in drawn
    ]


def test_only_ready_rows_meet_the_v1_frames_rule() -> None:
    first = pd.POOL_RANGE.start
    rows = [
        _row(0, True, 1),
        _row(1, False, 2),
        _row(first, True, 1),
        _row(first + 1, False, 1),
        _row(first + 2, True, 2),
    ]

    kept = pd.keep(rows, pd.POOL_RANGE)
    assert [row["candidate"] for row in kept] == [first + 1, first + 2]


def test_one_generator_draws_the_pilots_ready_rows_first() -> None:
    start = pd.PILOT_RANGE.start
    rows = [_row(start + n, n % 3 > 0, n) for n in range(150)]
    # The first ready candidate selects a v1 row's frames.
    dropped = start + 1
    ready = [
        row["candidate"]
        for row in rows
        if pd.is_ready(row) and row["candidate"] != dropped
    ]
    clarify = [row["candidate"] for row in rows if not pd.is_ready(row)]
    rng = random.Random(17)
    asked, unasked = rng.sample(ready, 50), rng.sample(clarify, 10)

    first, second = pd.make_pilots([_row(0, True, 1), *rows])
    assert [row["candidate"] for row in first] == sorted(
        asked[:25] + unasked[:5]
    )
    assert [row["candidate"] for row in second] == sorted(
        asked[25:] + unasked[5:]
    )
