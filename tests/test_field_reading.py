"""The field reading on small hand-built runs of both sets."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.canonical import canonical_json
from dfilterforge.errors import DFilterForgeError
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
_ROWS = ("base", "s17", "s42", "s2026")
_PRINT = "vllm-0.21.0-84f508c7"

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


def _sent(row: str) -> dict[str, Any]:
    """What a row's test pass sent, and so what its field runs must send."""
    return {
        "settings": {"model_id": f"model-{row}", "temperature": 0.0},
        "prices": {"usd_per_million_input": 0.01},
        "endpoint_host": "server.invalid",
        "max_attempts": 3,
        "min_interval_seconds": 1.0,
    }


def _write(
    results: Path,
    run: str,
    row: str,
    items: list[ItemOutcomeV1],
    fingerprint: str = _PRINT,
) -> None:
    """Publishes one run as its row registers it, and scores it."""
    published = results / run
    (published / "completions").mkdir(parents=True)
    (published / "run_manifest.json").write_text(
        json.dumps(_sent(row)), "utf-8"
    )
    replies = [
        {"status": "completed", "system_fingerprint": fingerprint}
        for _ in items
    ]
    (published / "completions" / "C4.json").write_text(
        json.dumps({"completions": replies}), "utf-8"
    )
    scored = published / "scored"
    scored.mkdir()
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
    """Writes the eight runs: set A's rows from ``rows``, B's from the other.

    Each row's 2026-10-07 test pass is written too, as the runs must match.
    """
    results = tmp_path / "results"
    for row in _ROWS:
        manifest = results / reading.row_test_pass(row) / "run_manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps(_sent(row)), "utf-8")
    for split, exact in ((SEEN, rows), (NEW, new_rows)):
        for row, run in reading.run_ids(split).items():
            _write(results, run, row, _items(split, exact[row]))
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


def test_each_set_is_shown_by_coverage_and_set_b_by_field(
    tmp_path: Path,
) -> None:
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
    seen: dict[str, Any] = built["sets"][SEEN]
    assert set(seen["coverage"]) == set(new["coverage"])
    assert "fields" not in seen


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


def test_an_r2_pass_answers_for_its_row_but_never_beside_it(
    tmp_path: Path,
) -> None:
    every = _both(range(_CASES))
    rows = _rows(set(), every, every, every)
    results = _tree(tmp_path, rows, rows)
    run = reading.run_ids(SEEN)["s42"]
    rerun = reading.rerun_id(run)
    (results / run).rename(results / rerun)

    built = reading.build(results)
    _write(results, run, "s42", _items(SEEN, every))
    repeated = reading.main(["--results", str(results)])

    assert rerun == f"seenfield-qwen3-1.7b-sft-s42-r2-{reading.PREPARED}"
    assert built["sets"][SEEN]["runs"]["s42"] == rerun
    assert built["sets"][SEEN]["registered_reading"] == "gain"
    assert repeated == 2


def test_a_set_with_a_recorded_lost_row_is_reported_not_run(
    tmp_path: Path,
) -> None:
    every = _both(range(_CASES))
    rows = _rows(set(), every, every, every)
    results = _tree(tmp_path, rows, rows)
    lost = reading.run_ids(NEW)["s17"]
    shutil.rmtree(results / lost)
    reason = "no complete pass after its -r2"

    unrecorded = reading.main(["--results", str(results)])
    record = results / reading.NOT_RUN
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(
        json.dumps(
            {"schema_version": "field-not-run/1.0", "runs": {lost: reason}}
        ),
        "utf-8",
    )
    built = reading.build(results)

    assert unrecorded == 2
    assert built["sets"][NEW]["registered_reading"] == "not run"
    assert built["sets"][NEW]["not_run"] == {lost: reason}
    assert built["sets"][SEEN]["registered_reading"] == "gain"
    assert built["seen_gain_minus_new_gain"] is None


@pytest.mark.parametrize("change", ["another_row", "another_image"])
def test_a_run_not_sent_as_registered_is_refused(
    tmp_path: Path, change: str
) -> None:
    every = _both(range(_CASES))
    rows = _rows(set(), every, every, every)
    results = _tree(tmp_path, rows, rows)
    run = reading.run_ids(NEW)["s42"]
    if change == "another_row":
        # Seed 17's adapter and config, sent under seed 42's run id.
        (results / run / "run_manifest.json").write_text(
            json.dumps(_sent("s17")), "utf-8"
        )
    else:
        # The image was rebuilt between two runs of the session.
        shutil.rmtree(results / run)
        _write(results, run, "s42", _items(NEW, every), "vllm-0.21.0-feedbeef")

    with pytest.raises(DFilterForgeError) as refused:
        reading.build(results)

    assert refused.value.code == "not_registered"
