"""The post hoc counts of the preference rows, on one small seed."""

from __future__ import annotations

from collections.abc import Mapping
import gzip
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType

from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import OutcomeV1

_ROOT = Path(__file__).resolve().parents[1]
_READY = '{"status":"ready","intent_ir":{}}'
_ASK = '{"status": "needs_clarification","intent_ir":null}'
# The key never closes, so the answer ran to the token cap.
_BROKEN = '{"status":"needs_clarification","intent_ir:null}\ufeff\ufeff'
_CLOSED = {"answers": 0, "asks": 0, "cut_at_token_cap": 0}

Answers = Mapping[str, tuple[OutcomeV1, str]]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "preference_analysis", _ROOT / "scripts" / "preference_analysis.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("preference_analysis cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


analysis = _load()

# Four ready items and, last, one whose gold is a question.
_SFT: Answers = {
    "a": (OutcomeV1.STRONG_EXACT, _READY),
    "b": (OutcomeV1.SILENT_WRONG, _READY),
    "c": (OutcomeV1.STRONG_EXACT, _READY),
    "d": (OutcomeV1.INVALID, _READY),
    "q": (OutcomeV1.ABSTAINED, _ASK),
}
_CONTROL: Answers = _SFT | {"b": (OutcomeV1.STRONG_EXACT, _READY)}
_DPO: Answers = {
    "a": (OutcomeV1.ABSTAINED, _ASK),
    "b": (OutcomeV1.MALFORMED, _BROKEN),
    "c": (OutcomeV1.STRONG_EXACT, _READY),
    "d": (OutcomeV1.STRONG_EXACT, _READY),
    "q": (OutcomeV1.ABSTAINED, _ASK),
}


def _write(results: Path, run: str, answers: Answers) -> None:
    (results / run / "scored").mkdir(parents=True)
    (results / run / "completions").mkdir()
    items = [
        ItemOutcomeV1(
            condition="C4",
            item_id=key,
            case_id=f"case-{key}",
            gold_status="needs_clarification" if key == "q" else "ready",
            outcome=outcome,
            gold_field_count=1,
            latency_ms=1.0,
        )
        for key, (outcome, _) in answers.items()
    ]
    replies = [
        {
            "item_id": key,
            "response_text": text,
            "finish_reason": "length" if text == _BROKEN else "stop",
        }
        for key, (_, text) in answers.items()
    ]
    (results / run / "scored" / "outcomes.jsonl").write_text(
        "\n".join(item.model_dump_json() for item in items), "utf-8"
    )
    (results / run / "completions" / "C4.json").write_text(
        json.dumps({"completions": replies}), "utf-8"
    )


def _tree(results: Path) -> Path:
    """One seed's three rows, the ladder that names them and its pairs."""
    arms = {"sft": _SFT, "dpo": _DPO, "control": _CONTROL}
    for arm, answers in arms.items():
        _write(results, f"run-{arm}", answers)
    rows = [{"arm": arm, "seed": 17, "run": f"run-{arm}"} for arm in arms]
    folder = results / "preference" / "sampling-2" / "s17"
    folder.mkdir(parents=True)
    (results / "preference" / "ladder.json").write_text(
        json.dumps({"rows": rows}), "utf-8"
    )
    pairs = [(_READY, _READY), (_ASK, _READY), (_ASK, "{"), (_READY, _ASK)]
    lines = [json.dumps({"chosen": c, "rejected": r}) for c, r in pairs]
    (folder / "pairs.jsonl.gz").write_bytes(
        gzip.compress("\n".join(lines).encode("utf-8"))
    )
    return results


def test_it_counts_the_asks_the_moves_and_what_the_pairs_teach(
    tmp_path: Path,
) -> None:
    built = analysis.build(_tree(tmp_path))

    rows = {row["arm"]: row for row in built["rows"]}
    assert built["post_hoc"] is True
    assert built["ready_items"] == 4
    assert rows["sft"]["asks"] == {
        "ready": 0,
        "needs_clarification": 1,
        "not_expressible": 0,
    }
    assert rows["sft"]["unclosed_intent_ir"] == _CLOSED
    # The ask that does not parse is an ask too.
    assert rows["dpo"]["asks"]["ready"] == 2
    assert rows["dpo"]["ready_asks_malformed"] == 1
    assert rows["dpo"]["unclosed_intent_ir"] == {
        "answers": 1,
        "asks": 1,
        "cut_at_token_cap": 1,
    }
    (seed,) = built["seeds"]
    assert seed["moves"][2] == {
        "first": "control",
        "second": "dpo",
        "outcomes": {
            "invalid": {"strong_exact": 1},
            "strong_exact": {
                "abstained": 1,
                "malformed": 1,
                "strong_exact": 1,
            },
        },
    }
    assert seed["split"] == {
        "dpo_asked": {"items": 2, "control_exact": 2, "dpo_exact": 0},
        "dpo_answered": {"items": 2, "control_exact": 1, "dpo_exact": 2},
    }
    assert seed["pairs"] == {
        "by_status": {
            "needs_clarification": {"ready": 1, "unreadable": 1},
            "ready": {"needs_clarification": 1, "ready": 1},
        },
        "toward_asking": 2,
        "away_from_asking": 1,
    }
    assert built["over_seeds"] == seed["split"] | {
        "toward_asking": 2,
        "away_from_asking": 1,
    }


def test_check_passes_only_on_the_written_counts(tmp_path: Path) -> None:
    results = _tree(tmp_path)
    where = ["--results", str(results)]

    missing = analysis.main(["--check", *where])
    written = analysis.main(where)
    checked = analysis.main(["--check", *where])
    (results / "run-dpo" / "scored" / "outcomes.jsonl").unlink()
    without = analysis.main(["--check", *where])

    assert (missing, written, checked, without) == (1, 0, 0, 2)
