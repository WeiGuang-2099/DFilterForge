"""The preference ladder on small hand-built rows, and on committed ones."""

from __future__ import annotations

from collections.abc import Mapping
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
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.score_summary import summarize

_ROOT = Path(__file__).resolve().parents[1]
_CASES = 12
_PRINT = "vllm-0.21.0-84f508c7"
_BASE_MODEL = "Qwen/Qwen3-1.7B"
_HEADLINE = Path("sft-v1") / "headline.json"
_DISAGREE = "seeds disagree, no conclusion"

Exact = set[tuple[int, int]]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "preference_ladder", _ROOT / "scripts" / "preference_ladder.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("preference_ladder cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ladder = _load()
_SEEDS: tuple[int, ...] = ladder.SEEDS


def _both(cases: range) -> Exact:
    return {(case, side) for case in cases for side in (0, 1)}


_NONE: Exact = set()
_EVERY = _both(range(_CASES))


def _item(
    number: int, case: str, outcome: OutcomeV1, **fields: Any
) -> ItemOutcomeV1:
    defaults: dict[str, Any] = {
        "gold_field_count": 2,
        "retrieved_gold_field_count": 2 - number % 2,
        "latency_ms": 1.0,
        "prompt_tokens": 900,
        "completion_tokens": 100,
        "finish_reason": "stop",
    }
    return ItemOutcomeV1(
        condition="C4",
        item_id=f"mei-{1001 + number}",
        case_id=case,
        outcome=outcome,
        **(defaults | fields),
    )


def _items(exact: Exact) -> list[ItemOutcomeV1]:
    """Two ready items per case; the first has every gold field retrieved."""
    return [
        _item(
            2 * case + side,
            f"case-{case:02d}",
            (
                OutcomeV1.STRONG_EXACT
                if (case, side) in exact
                else OutcomeV1.SILENT_WRONG
            ),
        )
        for case in range(_CASES)
        for side in (0, 1)
    ]


def _write(
    results: Path,
    run: str,
    model: str,
    items: list[ItemOutcomeV1],
    fingerprint: str = _PRINT,
    texts: Mapping[str, str] | None = None,
) -> None:
    """Publishes and scores one row's test pass, sent as registered."""
    folder = results / run
    replies = [
        {
            "status": "completed",
            "system_fingerprint": fingerprint,
            "response_text": (texts or {}).get(item.item_id, "{}"),
        }
        for item in items
    ]
    summary = summarize(
        items,
        run=run,
        model_id=model,
        split="test",
        gold_hash="0" * 64,
        capture_hashes={},
        batch_hashes={},
    )
    manifest = {
        "settings": {"model_id": model, "temperature": 0.0},
        "prices": {"usd_per_million_input": 0.01},
        "endpoint_host": "server.invalid",
        "max_attempts": 3,
        "min_interval_seconds": 1.0,
    }
    files = {
        "run_manifest.json": json.dumps(manifest),
        "prepared/C4.json": '{"prompts": []}\n',
        "completions/C4.json": json.dumps({"completions": replies}),
        "scored/outcomes.jsonl": "".join(
            canonical_json(item) + "\n" for item in items
        ),
        "scored/summary.json": canonical_json(summary),
    }
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, "utf-8")


def _model(row: str) -> str:
    return ladder.MODELS.get(row, _BASE_MODEL)


def _tree(
    tmp_path: Path, dpo: tuple[Exact, ...], control: tuple[Exact, ...]
) -> Path:
    """The ten rows, base and SFT with no exact answer, the arms as given."""
    results = tmp_path / "results"
    exact = {f"dpo-s{s}": dpo[i] for i, s in enumerate(_SEEDS)}
    exact |= {f"control-s{s}": control[i] for i, s in enumerate(_SEEDS)}
    for row, run in ladder.run_ids(False).items():
        _write(results, run, _model(row), _items(exact.get(row, _NONE)))
    return results


def _refusal(results: Path) -> str:
    with pytest.raises(DFilterForgeError) as refused:
        ladder.build(results)
    return refused.value.code


@pytest.mark.parametrize(
    ("dpo", "control", "reading"),
    [
        ((_both(range(1, _CASES)),) * 3, (_NONE,) * 3, "gain"),
        ((_NONE,) * 3, (_both(range(1, _CASES)),) * 3, "loss"),
        # Nine discordant cases are one too few, whatever the interval.
        ((_both(range(3, _CASES)),) * 3, (_NONE,) * 3, "inconclusive"),
        # A seed at exactly 0 does not point against the mean.
        ((_EVERY, _EVERY, _NONE), (_NONE,) * 3, "gain"),
        ((_EVERY, _EVERY, _NONE), (_NONE, _NONE, _both(range(1))), _DISAGREE),
    ],
)
def test_the_primary_reading_is_dpo_minus_control_under_the_guard(
    tmp_path: Path,
    dpo: tuple[Exact, ...],
    control: tuple[Exact, ...],
    reading: str,
) -> None:
    primary = ladder.build(_tree(tmp_path, dpo, control))["primary"]

    assert (primary["first"], primary["second"]) == ("dpo", "control")
    assert primary["reading"] == reading
    assert primary["seed_guard"] == {"post_hoc": True}
    assert [seed["seed"] for seed in primary["seeds"]] == [17, 42, 2026]
    expected = [
        (len(dpo[i]) - len(control[i])) / (2 * _CASES) for i in range(3)
    ]
    shown = [seed["difference"]["value"] for seed in primary["seeds"]]
    assert shown == pytest.approx(expected, abs=1e-6)
    mean = primary["mean"]
    assert mean["difference"]["value"] == pytest.approx(
        sum(expected) / 3, abs=1e-6
    )
    # Only the primary reading is read, and it is given once.
    assert "reading" not in mean
    assert all("reading" not in seed for seed in primary["seeds"])


def test_the_ladder_shows_every_row_and_step_unread(tmp_path: Path) -> None:
    half = _both(range(6))
    results = _tree(tmp_path, (_EVERY,) * 3, (half,) * 3)

    built = ladder.build(results)

    assert [(row["arm"], row["seed"]) for row in built["rows"]] == [
        ("base", None),
        *(
            (arm, seed)
            for arm in ("sft", "dpo", "control")
            for seed in (17, 42, 2026)
        ),
    ]
    assert {arm: mean["value"] for arm, mean in built["means"].items()} == {
        "sft": 0.0,
        "dpo": 1.0,
        "control": 0.5,
    }
    steps = {
        (step["first"], step["second"]): step["mean"] for step in built["steps"]
    }
    assert {
        arms: (mean["difference"]["value"], mean["discordant_cases"])
        for arms, mean in steps.items()
    } == {
        ("sft", "base"): (0.0, 0),
        ("dpo", "sft"): (1.0, 12),
        ("control", "sft"): (0.5, 6),
    }
    assert not any("reading" in mean for mean in steps.values())
    assert built["coverage_items"] == {
        "every_gold_field_retrieved": _CASES,
        "some_gold_field_missing": _CASES,
    }
    control = built["rows"][-1]
    assert {
        name: rate["value"] for name, rate in control["coverage"].items()
    } == {"every_gold_field_retrieved": 0.5, "some_gold_field_missing": 0.5}


def test_the_guardrails_count_every_c4_item(tmp_path: Path) -> None:
    """One of each thing the note lists, on ready and non-ready items."""
    results = _tree(tmp_path, (_NONE,) * 3, (_NONE,) * 3)
    items = _items(_NONE)
    items[0] = _item(0, "case-00", OutcomeV1.MALFORMED, finish_reason="length")
    items[1] = _item(1, "case-00", OutcomeV1.MALFORMED)
    items[2] = _item(2, "case-01", OutcomeV1.ABSTAINED)
    items[3] = _item(
        3,
        "case-01",
        OutcomeV1.PROVIDER_FAILED,
        prompt_tokens=None,
        completion_tokens=None,
        finish_reason=None,
    )
    asks: dict[str, Any] = {"gold_status": "needs_clarification"}
    items += [
        _item(
            90,
            "open-1",
            OutcomeV1.ABSTAINED,
            slot_match=True,
            completion_tokens=127,
            **asks,
        ),
        _item(91, "open-1", OutcomeV1.FALSE_READY, slot_match=False, **asks),
        _item(
            92, "never-1", OutcomeV1.ABSTAINED, gold_status="not_expressible"
        ),
    ]
    run = ladder.run_ids(False)["control-s2026"]
    shutil.rmtree(results / run)
    _write(
        results,
        run,
        _model("control-s2026"),
        items,
        texts={"mei-1001": "<think>\n\n</think>\n\n{}"},
    )

    found = ladder.build(results)["rows"][-1]["guardrails"]

    assert {name: found[name] for name in found if "tokens" in name} == {
        "mean_completion_tokens": 101.0
    }
    assert (found["items"], found["answers"], found["parsed"]) == (27, 26, 24)
    assert found["parse_share"] == round(24 / 26, 6)
    assert (found["cut_at_token_cap"], found["think_blocks"]) == (1, 1)
    assert found["over_abstention"]["value"] == round(1 / 24, 6)
    assert {
        status: rate["value"]
        for status, rate in found["false_ready_by_status"].items()
    } == {"needs_clarification": 0.5, "not_expressible": 0.0}
    assert found["slot_match"]["value"] == 0.5


def test_a_recorded_lost_row_leaves_the_primary_reading_not_run(
    tmp_path: Path,
) -> None:
    results = _tree(tmp_path, (_EVERY,) * 3, (_NONE,) * 3)
    lost = ladder.run_ids(False)["control-s42"]
    shutil.rmtree(results / lost)
    unrecorded = _refusal(results)
    record = results / ladder.NOT_RUN
    record.parent.mkdir(parents=True)
    reason = "no complete pass after its -r2"
    record.write_text(
        json.dumps(
            {
                "schema_version": "preference-not-run/1.0",
                "runs": {lost: reason},
            }
        ),
        "utf-8",
    )

    built = ladder.build(results)

    primary = built["primary"]
    assert unrecorded == "run_not_scored"
    assert (primary["reading"], primary["mean"]) == ("not run", None)
    assert [seed["seed"] for seed in primary["seeds"]] == [17, 2026]
    assert built["not_run"] == {lost: reason}
    assert built["means"]["control"] is None
    # What the lost row does not enter is still shown.
    means = {step["first"]: step["mean"] for step in built["steps"]}
    assert means["control"] is None
    assert means["dpo"]["difference"]["value"] == 1.0
    assert len(built["rows"]) == 9


def test_on_a_new_image_the_img_runs_answer_for_base_and_sft(
    tmp_path: Path,
) -> None:
    """The ``-img`` seeds left after a session say that it built an image."""
    results = _tree(tmp_path, (_EVERY,) * 3, (_NONE,) * 3)
    fresh = "vllm-0.21.0-0badcafe"
    rows = ladder.run_ids(True)
    images = {row: run for row, run in rows.items() if "-img-" in run}
    for run in images.values():
        (results / run).mkdir()
    unsent = _refusal(results)
    for row, run in images.items():
        _write(results, run, _model(row), _items(_both(range(3))), fresh)
    mixed = _refusal(results)
    for row in rows.keys() - images.keys():
        exact = _EVERY if row.startswith("dpo") else _NONE
        _write(results, rows[row], _model(row), _items(exact), fresh)

    built = ladder.build(results)

    assert len(images) == 4
    assert (unsent, mixed) == ("run_not_scored", "not_registered")
    assert (built["new_image"], built["fingerprint"]) == (True, fresh)
    assert [row["run"] for row in built["rows"]] == list(rows.values())
    assert built["means"]["sft"]["value"] == 0.25


def test_an_r2_pass_answers_for_its_row_but_never_beside_it(
    tmp_path: Path,
) -> None:
    results = _tree(tmp_path, (_EVERY,) * 3, (_NONE,) * 3)
    run = ladder.run_ids(False)["dpo-s42"]
    rerun = ladder.rerun_id(run)
    (results / run).rename(results / rerun)

    built = ladder.build(results)
    _write(results, run, _model("dpo-s42"), _items(_EVERY))
    repeated = _refusal(results)

    assert rerun == f"test-qwen3-1.7b-dpo-s42-r2-{ladder.PREPARED}"
    assert built["rows"][5]["run"] == rerun
    assert built["primary"]["reading"] == "gain"
    assert repeated == "run_repeated"


@pytest.mark.parametrize("change", ["adapter", "settings", "prompts", "image"])
def test_a_row_not_sent_as_registered_is_refused(
    tmp_path: Path, change: str
) -> None:
    results = _tree(tmp_path, (_EVERY,) * 3, (_NONE,) * 3)
    run = ladder.run_ids(False)["dpo-s42"]
    manifest = results / run / "run_manifest.json"
    sent = json.loads(manifest.read_text("utf-8"))
    if change == "adapter":
        # The control's adapter answered under the DPO row's run id.
        sent["settings"]["model_id"] = _model("control-s42")
    elif change == "settings":
        sent["settings"]["temperature"] = 0.8
    elif change == "prompts":
        (results / run / "prepared" / "C4.json").write_text("{}", "utf-8")
    else:
        _write(results, run, _model("dpo-s42"), _items(_EVERY), "vllm-other")
    manifest.write_text(json.dumps(sent), "utf-8")

    assert _refusal(results) == "not_registered"


def test_check_passes_only_on_the_written_ladder(tmp_path: Path) -> None:
    results = _tree(tmp_path, (_EVERY,) * 3, (_NONE,) * 3)
    where = ["--results", str(results)]

    missing = ladder.main(["--check", *where])
    written = ladder.main(where)
    checked = ladder.main(["--check", *where])
    summary = results / ladder.run_ids(False)["base"] / "scored/summary.json"
    data = json.loads(summary.read_text("utf-8"))
    data["conditions"]["C4"]["strong_exact"]["value"] = 0.5
    summary.write_text(json.dumps(data), "utf-8")
    disagreeing = ladder.main(["--check", *where])

    assert (missing, written, checked, disagreeing) == (1, 0, 0, 2)


def test_on_the_committed_rows_the_estimator_gives_the_headline(
    tmp_path: Path,
) -> None:
    """The SFT rows as DPO and the base row as control are the headline.

    Its three-seed mean minus base, with interval, counts and reading, was
    written by another script, and the ladder's first step repeats it.
    """
    committed = ladder.RESULTS
    if not (committed / _HEADLINE).is_file():
        pytest.skip("the test image carries no docs/ tree")
    results = tmp_path / "results"
    runs = ladder.run_ids(False)
    for row, run in runs.items():
        source = {"dpo": f"sft-s{ladder.seed_of(row)}", "control": "base"}
        published = committed / runs[source.get(row.partition("-")[0], row)]
        for name in (
            "run_manifest.json",
            "prepared/C4.json",
            "completions/C4.json",
            "scored/outcomes.jsonl",
            "scored/summary.json",
        ):
            (results / run / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(published / name, results / run / name)
        path = results / run / "run_manifest.json"
        manifest = json.loads(path.read_text("utf-8"))
        manifest["settings"]["model_id"] = _model(row)
        path.write_text(json.dumps(manifest), "utf-8")
    headline = json.loads((committed / _HEADLINE).read_text("utf-8"))

    built = ladder.build(results)

    primary, first = built["primary"], built["steps"][0]
    assert (built["cases"], built["items"]) == (40, 80)
    assert built["means"]["sft"] == headline["mean"].pop("rate")
    assert primary["reading"] == headline["mean"].pop("reading")
    assert primary["mean"] == first["mean"] == headline["mean"]
    seeds = [
        {key: seed[key] for key in primary["seeds"][0]}
        for seed in headline["seeds"]
    ]
    assert primary["seeds"] == first["seeds"] == seeds
    assert built["rows"][0]["guardrails"]["items"] == 112
