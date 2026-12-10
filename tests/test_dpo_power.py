"""The DPO power evidence, on small hand-built runs.

Each tree holds the rows the SFT headline reads, and the headline that
scripts/sft_headline.py writes from them, so the self-check meets a
headline it did not write itself.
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

from dfilterforge.canonical import canonical_json
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.score_summary import summarize

_ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "dpo_power", _ROOT / "scripts" / "dpo_power.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("dpo_power cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


power = _load()
headline = power.headline
_CASES = 40
# The cases each seed solves on both paraphrases; no seed solves 24 to 39.
# Seed 42 gains 12 cases on seed 17, seed 2026 trades 6 for 6 with it and
# loses 12 to seed 42.
_SOLVED = {17: range(0, 12), 42: range(0, 24), 2026: range(6, 18)}
_TINY = 3


def _item(case: int, paraphrase: int, exact: bool) -> ItemOutcomeV1:
    return ItemOutcomeV1(
        condition="C4",
        item_id=f"mei-{case:02d}{paraphrase}",
        case_id=f"case-{case:02d}",
        outcome=OutcomeV1.STRONG_EXACT if exact else OutcomeV1.SILENT_WRONG,
        gold_field_count=2,
        retrieved_gold_field_count=2 if paraphrase == 0 else 1,
        latency_ms=1.0,
    )


def _write(results: Path, run: str, solved: range) -> None:
    """Writes a scored run that is strong exact on the cases ``solved``."""
    items = [
        _item(case, paraphrase, case in solved)
        for case in range(_CASES)
        for paraphrase in (0, 1)
    ]
    scored = results / run / "scored"
    scored.mkdir(parents=True)
    (scored / "outcomes.jsonl").write_text(
        "".join(canonical_json(item) + "\n" for item in items), encoding="utf-8"
    )
    summary = summarize(
        items,
        run=run,
        model_id=f"model-{run}",
        split="test",
        gold_hash="0" * 64,
        capture_hashes={},
        batch_hashes={},
    )
    (scored / "summary.json").write_text(canonical_json(summary), "utf-8")


def _tree(tmp_path: Path) -> Path:
    """The base row solves cases 0 and 1, as do the hosted rows."""
    results = tmp_path / "docs" / "results"
    _write(results, headline.BASE, range(2))
    for seed, run in headline.SEEDS.items():
        _write(results, run, _SOLVED[seed])
    for run in headline.HOSTED:
        _write(results, run, range(2))
    (results / "sft-v1").mkdir()
    # The pair report's folder, docs/decisions/evidence, takes the output.
    report = tmp_path / headline.RERUN_REPORT
    report.parent.mkdir(parents=True)
    report.write_text("{}\n", "utf-8")
    assert headline.main(["--results", str(results)]) == 0
    return results


def _argv(results: Path, *flags: str) -> list[str]:
    return ["--results", str(results), "--simulations", str(_TINY), *flags]


def test_the_self_check_holds_the_headline_or_stops_the_build(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The headline as written passes; one changed count, or none, fails."""
    results = _tree(tmp_path)
    path = results / headline.OUTPUT
    written: dict[str, Any] = json.loads(path.read_text("utf-8"))

    built = power.build(results, _TINY)["self_check"]
    tampered = json.loads(path.read_text("utf-8"))
    tampered["seeds"][1]["discordant_cases"] += 1
    path.write_text(canonical_json(tampered) + "\n", "utf-8")
    refused = power.main(_argv(results))
    refused_error = capsys.readouterr().err
    path.unlink()
    missing = power.main(_argv(results))

    for row, held in zip(built["seeds"], written["seeds"], strict=True):
        assert row == {key: held[key] for key in row}
    assert built["mean"] == {key: written["mean"][key] for key in built["mean"]}
    assert built["seeds"][0]["reading"] == "gain"
    assert refused == 2
    assert refused_error.startswith("self_check_failed: ")
    assert missing == 2
    assert capsys.readouterr().err.startswith("headline_missing: ")
    assert not (results.parent / power.OUTPUT).exists()


def test_seed_pairs_read_a_gain_a_tie_and_a_loss(tmp_path: Path) -> None:
    """Twelve cases one way reads; six each way does not."""
    pairs = power.build(_tree(tmp_path), _TINY)["seed_pairs"]["pairs"]
    by_seeds = {(row["first_seed"], row["second_seed"]): row for row in pairs}
    gain, tie, loss = by_seeds[42, 17], by_seeds[2026, 17], by_seeds[2026, 42]

    assert [row["first_seed"] for row in pairs] == [42, 2026, 2026]
    assert (gain["first_better_cases"], gain["second_better_cases"]) == (12, 0)
    assert gain["difference"]["value"] == pytest.approx(0.3)
    assert gain["reading"] == "gain"
    assert (tie["first_better_cases"], tie["second_better_cases"]) == (6, 6)
    assert tie["difference"]["value"] == 0.0
    assert tie["reading"] == "inconclusive"
    assert (loss["first_better_cases"], loss["second_better_cases"]) == (0, 12)
    assert loss["reading"] == "loss"


def test_the_guard_stops_a_conclusion_a_seed_contradicts() -> None:
    """A seed against the mean's sign stops it; a seed at 0 does not."""
    assert power.guard("gain", [0.1, 0.05, -0.025], 0.125 / 3) == (
        "seeds disagree, no conclusion"
    )
    assert power.guard("loss", [-0.1, 0.025, -0.05], -0.125 / 3) == (
        power.DISAGREE
    )
    assert power.guard("gain", [0.1, 0.0, 0.05], 0.05) == "gain"
    assert power.guard("inconclusive", [0.1, -0.2, 0.0], -0.1 / 3) == (
        "inconclusive"
    )


def test_the_strict_variant_also_stops_at_a_seed_at_zero() -> None:
    """It wants every seed on the mean's side of 0."""
    assert power.guard("gain", [0.1, 0.0, 0.05], 0.05, strict=True) == (
        power.DISAGREE
    )
    assert power.guard("gain", [0.1, 0.025, 0.05], 0.175 / 3, strict=True) == (
        "gain"
    )


def test_the_simulated_reading_is_the_registered_estimators() -> None:
    """Integer case sums read as paired() reads the means they stand for.

    Each sum is six times a three-seed mean of two-item case means, the
    simulation's scale on the test set.
    """
    items = {f"i{case}": _item(case, 0, False) for case in range(_CASES)}
    universe = headline.Universe(items)
    resamples = power.Resamples(universe.vectors)
    zero = dict.fromkeys(universe.case_ids, 0.0)
    rng = random.Random(3)
    seen: set[str] = set()

    for _ in range(300):
        drift = rng.choice((-1, 0, 1))
        density = rng.choice((0.2, 0.5, 0.8))
        sums = [
            rng.randint(-5, 5) + drift if rng.random() < density else 0
            for _ in range(_CASES)
        ]
        means = {key: total / 6 for key, total in zip(universe.case_ids, sums)}
        paired = universe.paired(means, zero, universe.ones, power.WORDS)
        assert resamples.read(sums) == paired["reading"]
        seen.add(paired["reading"])

    assert seen == {"gain", "loss", "inconclusive"}


def test_the_simulation_is_deterministic(tmp_path: Path) -> None:
    """Two builds draw the same replicates and read them alike."""
    results = _tree(tmp_path)

    first = power.build(results, _TINY)["simulation"]
    second = power.build(results, _TINY)["simulation"]

    runs = first["tau_sensitivity"]["runs"]

    assert first == second
    assert first["post_hoc"] is True
    assert first["registered_reading"] == "guard"
    assert first["calibration"]["items_by_seeds_solving"] == [32, 12, 24, 12]
    assert [run["tau"] for run in runs] == list(power.TAUS)
    for model in [*first["results"].values(), *(r["results"] for r in runs)]:
        assert set(model) == {"rule", "guard", "strict"}
        for reading in model.values():
            deltas = [point["delta"] for point in reading["points"]]
            assert deltas == list(power.GRID)
            assert (
                reading["false_gain_share"]
                == reading["points"][0]["gain_share"]
            )


def test_with_no_shift_two_arms_disagree_as_two_seeds_do(
    tmp_path: Path,
) -> None:
    """At tau 0 the unmatched arms meet the item calibration; a shift adds."""
    simulation = power.build(_tree(tmp_path), _TINY)["simulation"]
    runs = {run["tau"]: run for run in simulation["tau_sensitivity"]["runs"]}
    observed = simulation["calibration"]["seed_pair_item_disagreement"]

    assert runs[0.0]["expected_arm_item_disagreement"] == pytest.approx(
        observed
    )
    assert runs[1.0]["expected_arm_item_disagreement"] > observed


def test_item_chances_meet_the_seeds_pair_disagreement() -> None:
    """Shrunk chances make two seeds disagree on as many items as observed."""
    seeds = power.Seeds(
        cases=2,
        case_of=(0, 0, 1, 1),
        weights=(1, 1, 1, 1),
        scale=4,
        solved=(
            (True, True, False, False),
            (True, False, True, False),
            (True, True, True, False),
        ),
    )

    observed, shrinkage, chances = power.item_rates(seeds)

    assert observed == pytest.approx(4 / 3)
    assert shrinkage > 0
    assert sum(2 * p * (1 - p) for p in chances) == pytest.approx(observed)


def test_an_effect_lifts_the_dpo_arm_and_none_reads_nothing() -> None:
    """Arms that solve nothing: no effect reads nothing, the largest a gain.

    At every effect the DPO arm solves each item with the chance the
    effect asks, so the largest effect of the grid reads as a gain in
    every replicate, under every kind of reading.
    """
    items = {f"i{case}": _item(case, 0, False) for case in range(_CASES)}
    universe = headline.Universe(items)
    seeds = power.Seeds(
        cases=_CASES,
        case_of=tuple(item // 2 for item in range(2 * _CASES)),
        weights=(1,) * (2 * _CASES),
        scale=2 * _CASES,
        solved=((False,) * (2 * _CASES),) * 3,
    )
    model = power.Model([[0.0] * (2 * _CASES)] * 3, 0.0)

    counts = power.simulate(seeds, model, power.Resamples(universe.vectors), 5)

    for kind in power.READINGS:
        assert counts[0][kind] == {"inconclusive": 5}
        assert counts[-1][kind] == {"gain": 5}


def test_check_compares_the_committed_bytes(tmp_path: Path) -> None:
    """--check passes on a fresh write and fails once one byte changes."""
    results = _tree(tmp_path)
    output = results.parent / power.OUTPUT

    assert power.main(_argv(results)) == 0
    assert power.main(_argv(results, "--check")) == 0
    data = output.read_bytes()
    output.write_bytes(data[:-2] + bytes([data[-2] ^ 1]) + data[-1:])
    assert power.main(_argv(results, "--check")) == 1


def test_an_unscored_seed_writes_no_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every seed must be scored before anything is computed."""
    results = _tree(tmp_path)
    (results / headline.SEEDS[42] / "scored" / "outcomes.jsonl").unlink()

    assert power.main(_argv(results)) == 2
    assert capsys.readouterr().err.startswith("run_not_scored: ")
    assert not (results.parent / power.OUTPUT).exists()


def test_a_seed_that_answers_other_items_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A seed scored on fewer items than the base row stops the build."""
    results = _tree(tmp_path)
    path = results / headline.SEEDS[2026] / "scored" / "outcomes.jsonl"
    lines = path.read_text("utf-8").splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n", "utf-8")

    assert power.main(_argv(results)) == 2
    assert capsys.readouterr().err.startswith("rows_differ: ")


def test_a_replicate_count_below_one_is_refused(tmp_path: Path) -> None:
    """--simulations 0 stops at the parser, before any build."""
    with pytest.raises(SystemExit) as stopped:
        power.main(["--results", str(tmp_path), "--simulations", "0"])

    assert stopped.value.code == 2
