"""The field reading on small hand-built runs of both sets."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.canonical import canonical_json
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.field_cases import load_cases
from dfilterforge.field_cases import NEW
from dfilterforge.field_cases import SEEN
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.score_summary import summarize

_ROOT = Path(__file__).resolve().parents[1]
_CASES = 12
_FIRST_ITEM = {SEEN: 2001, NEW: 2501}

Exact = set[tuple[int, int]]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "field_reading", _ROOT / "scripts" / "field_reading.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("field_reading cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


reading = _load()


def _items(split: str, exact: Exact) -> list[ItemOutcomeV1]:
    """Two items per case; the first has every gold field retrieved."""
    return [
        ItemOutcomeV1(
            condition="C4",
            item_id=f"mei-{_FIRST_ITEM[split] + 2 * case + paraphrase}",
            case_id=f"{split}-{case + 1:03d}",
            outcome=(
                OutcomeV1.STRONG_EXACT
                if (case, paraphrase) in exact
                else OutcomeV1.SILENT_WRONG
            ),
            gold_field_count=2,
            retrieved_gold_field_count=2 - paraphrase,
            latency_ms=1.0,
        )
        for case in range(_CASES)
        for paraphrase in (0, 1)
    ]


def _write(results: Path, run: str, items: list[ItemOutcomeV1]) -> None:
    scored = results / run / "scored"
    scored.mkdir(parents=True)
    (scored / "outcomes.jsonl").write_text(
        "".join(canonical_json(item) + "\n" for item in items), "utf-8"
    )
    summary = summarize(
        items,
        run=run,
        model_id="qwen3-1.7b",
        split=items[0].case_id.split("-")[0],
        gold_hash="0" * 64,
        capture_hashes={},
        batch_hashes={},
    )
    (scored / "summary.json").write_text(canonical_json(summary), "utf-8")


def _both(cases: range) -> Exact:
    return {(case, paraphrase) for case in cases for paraphrase in (0, 1)}


def _tree(
    tmp_path: Path, rows: dict[str, Exact], new_rows: dict[str, Exact]
) -> Path:
    """Writes the eight runs: set A's rows from ``rows``, B's from the other."""
    results = tmp_path / "results"
    for split, exact in ((SEEN, rows), (NEW, new_rows)):
        for row, run in reading.run_ids(split).items():
            _write(results, run, _items(split, exact[row]))
    return results


def _rows(
    base: Exact, s17: Exact, s42: Exact, s2026: Exact
) -> dict[str, Exact]:
    return {"base": base, "s17": s17, "s42": s42, "s2026": s2026}


def test_run_ids_name_both_sets_by_their_prepare_date() -> None:
    assert reading.run_ids(NEW) == {
        "base": f"newfield-qwen3-1.7b-{reading.PREPARED}",
        "s17": f"newfield-qwen3-1.7b-sft-s17-{reading.PREPARED}",
        "s42": f"newfield-qwen3-1.7b-sft-s42-{reading.PREPARED}",
        "s2026": f"newfield-qwen3-1.7b-sft-s2026-{reading.PREPARED}",
    }


def test_a_gain_every_seed_shares_stands(tmp_path: Path) -> None:
    """Eleven of twelve cases gained by every seed is a registered gain."""
    gained = _both(range(1, _CASES))
    rows = _rows(set(), gained, gained, gained)
    flat = _rows(set(), set(), set(), set())

    built = reading.build(_tree(tmp_path, rows, flat))

    seen = built["sets"][SEEN]
    assert seen["mean"]["discordant_cases"] == 11
    assert seen["mean"]["reading"] == "gain"
    assert seen["registered_reading"] == "gain"
    assert built["sets"][NEW]["registered_reading"] == "inconclusive"
    assert built["seen_gain_minus_new_gain"] == pytest.approx(
        seen["mean"]["difference"]["value"], abs=1e-9
    )


def test_one_seed_against_the_mean_stops_the_reading(tmp_path: Path) -> None:
    """Two seeds gain on every case while the third loses the base cases."""
    every = _both(range(_CASES))
    rows = _rows(_both(range(2)), every, every, set())

    built = reading.build(_tree(tmp_path, rows, rows))

    for split in FIELD_SPLITS:
        found = built["sets"][split]
        assert found["mean"]["reading"] == "gain"
        assert found["seeds"]["s2026"]["difference"]["value"] < 0
        assert found["registered_reading"] == "seeds disagree, no conclusion"
        assert "reading" not in found["seeds"]["s17"]


def test_set_b_is_shown_by_coverage_and_by_field(tmp_path: Path) -> None:
    every = _both(range(_CASES))
    rows = _rows(set(), every, every, every)
    used: dict[str, int] = {}
    for case in load_cases()[128 : 128 + _CASES]:
        for name in {p.field for _, p in walk_predicates(case.expression)}:
            used[name] = used.get(name, 0) + 2

    built = reading.build(_tree(tmp_path, rows, rows))

    new: dict[str, Any] = built["sets"][NEW]
    assert {name: row["items"] for name, row in new["coverage"].items()} == {
        "every_gold_field_retrieved": _CASES,
        "some_gold_field_missing": _CASES,
    }
    assert {name: row["items"] for name, row in new["fields"].items()} == used
    for row in new["fields"].values():
        assert row["mean"]["difference"]["value"] == pytest.approx(1.0)
        assert "reading" not in row["mean"]
    assert "coverage" not in built["sets"][SEEN]


def test_rows_that_answer_other_items_are_refused(tmp_path: Path) -> None:
    every = _both(range(_CASES))
    rows = _rows(set(), every, every, every)
    results = _tree(tmp_path, rows, rows)
    run = reading.run_ids(NEW)["s42"]
    outcomes = results / run / "scored" / "outcomes.jsonl"
    lines = outcomes.read_text("utf-8").splitlines()
    outcomes.write_text("\n".join(lines[:-1]) + "\n", "utf-8")

    exit_code = reading.main(["--results", str(results)])

    assert exit_code == 2
    assert not (results / reading.OUTPUT).exists()


def test_check_passes_only_on_the_written_reading(tmp_path: Path) -> None:
    every = _both(range(_CASES))
    rows = _rows(every, every, every, every)
    results = _tree(tmp_path, rows, rows)

    missing = reading.main(["--check", "--results", str(results)])
    written = reading.main(["--results", str(results)])
    checked = reading.main(["--check", "--results", str(results)])

    document = json.loads((results / reading.OUTPUT).read_text("utf-8"))
    assert (missing, written, checked) == (1, 0, 0)
    assert document["sets"][SEEN]["cases"] == _CASES
    assert document["sets"][NEW]["items"] == 2 * _CASES
