"""The list-consistency readings on made-up rows, and on committed ones."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
import contextlib
import functools
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.answer_classes import fields
from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.field_cases import load_cases
from dfilterforge.full_lists import FLIPPED_LISTS_PATH
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import OutcomeV1

_ROOT = Path(__file__).resolve().parents[1]
_CASES = 12
_PRINT = "vllm-0.21.0-84f508c7"
_ABOVE, _BELOW, _UNSURE = "above 0", "below 0", "inconclusive"
_UNKNOWN = "no.such.name"

Names = frozenset[str]
# What an answer is scored, and the names it uses, from the names it needs and
# the names its list shows.
Says = Callable[[Names, Names], tuple[OutcomeV1, Names]]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "list_consistency", _ROOT / "scripts" / "list_consistency.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("list_consistency cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _load()
_SEEDS: tuple[int, ...] = script.SEEDS


def _reads(needed: Names, listed: Names) -> tuple[OutcomeV1, Names]:
    """Uses the needed names its list shows, and no others."""
    exact = needed <= listed
    outcome = OutcomeV1.STRONG_EXACT if exact else OutcomeV1.SILENT_WRONG
    return outcome, needed & listed


def _recalls(needed: Names, _: Names) -> tuple[OutcomeV1, Names]:
    """Uses every needed name, listed or not."""
    return OutcomeV1.STRONG_EXACT, needed


def _invents(needed: Names, _: Names) -> tuple[OutcomeV1, Names]:
    """Uses every needed name, and one that no list and no catalog holds."""
    return OutcomeV1.INVALID, needed | {_UNKNOWN}


def _mistypes(needed: Names, _: Names) -> tuple[OutcomeV1, Names]:
    """Uses every needed name, one of them with a value of the wrong type."""
    return OutcomeV1.INVALID, needed


def _contradicts(needed: Names, listed: Names) -> tuple[OutcomeV1, Names]:
    """Uses the needed names its list lacks."""
    return OutcomeV1.SILENT_WRONG, needed - listed


def _reads_one(needed: Names, listed: Names) -> tuple[OutcomeV1, Names]:
    """Uses the first needed name if its list shows it."""
    return OutcomeV1.SILENT_WRONG, frozenset({min(needed)}) & listed


# What each arm says on each set. The readings below follow from it.
_SAYS: dict[tuple[str, str], Says] = {
    ("newfield", "base"): _reads,
    ("newfield", "sft"): _invents,
    ("newfield", "lcs"): _reads,
    ("seenfield", "base"): _reads,
    ("seenfield", "sft"): _recalls,
    ("seenfield", "lcs"): _reads,
    ("test", "base"): _invents,
    ("test", "sft"): _reads,
    ("test", "lcs"): _invents,
}


@functools.cache
def _cases(split: str) -> list[tuple[str, Names]]:
    """The set's first cases, and the names each needs."""
    if split not in FIELD_SPLITS:
        return [(f"{split}-{n:03d}", frozenset({"ip.src"})) for n in range(12)]
    cases = [case for case in load_cases() if case.split == split]
    return [(case.case_id, fields(case.expression)) for case in cases[:_CASES]]


def _write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), "utf-8")


def _publish(
    results: Path, run: str, split: str, model: str, says: Says, flipped: bool
) -> None:
    """One run: each case's first request has every needed name in the
    ranker's list, and its second has none of them."""
    prompts: list[dict[str, Any]] = []
    replies: list[dict[str, Any]] = []
    lines: list[str] = []
    for case_id, needed in _cases(split):
        for side in (0, 1):
            item_id = f"mei-{len(prompts) + 1:04d}"
            listed = {"frame"} | needed if side == flipped else {"frame"}
            outcome, used = says(needed, frozenset(listed))
            refused = "unknown_field" if _UNKNOWN in used else "type_mismatch"
            prompts.append(
                {
                    "item_id": item_id,
                    "retrieved_fields": [
                        {"abbreviation": name} for name in sorted(listed)
                    ],
                }
            )
            replies.append(
                {
                    "item_id": item_id,
                    "status": "completed",
                    "system_fingerprint": _PRINT,
                    "response_text": json.dumps(
                        {"intent_ir": [{"field": name} for name in used]}
                    ),
                }
            )
            item = ItemOutcomeV1(
                condition="C4",
                item_id=item_id,
                case_id=case_id,
                outcome=outcome,
                error_code=refused if outcome is OutcomeV1.INVALID else None,
                gold_field_count=len(needed),
                retrieved_gold_field_count=len(needed & listed),
                latency_ms=1.0,
            )
            lines.append(canonical_json(item) + "\n")
    arm = {
        "name": "flipped",
        "lists_sha256": file_sha256(_ROOT / FLIPPED_LISTS_PATH),
    }
    manifest = {
        "settings": {"model_id": model, "temperature": 0.0},
        "prices": {"usd_per_million_input": 0.01},
        "endpoint_host": "server.invalid",
        "max_attempts": 3,
        "min_interval_seconds": 1.0,
        "prepare": {"list_arm": arm if flipped else None},
    }
    folder = results / run
    _write(folder / "run_manifest.json", manifest)
    _write(folder / "prepared" / "C4.json", {"prompts": prompts})
    _write(folder / "completions" / "C4.json", {"completions": replies})
    (folder / "scored").mkdir()
    (folder / "scored" / "outcomes.jsonl").write_text("".join(lines), "utf-8")


def _train(results: Path, arm: str, seed: int) -> None:
    """One adapter's training manifest."""
    data = json.loads((_ROOT / script._TRAINING_SET).read_bytes())
    _write(
        results / f"{arm}-v1" / f"{arm}-v1-s{seed}" / "run_manifest.json",
        {
            **dict.fromkeys(script._TRAINED_ALIKE, "as registered"),
            "seed": seed,
            "dataset": {
                "rows": 1299,
                "completion_tokens": 122688,
                "lines_sha256": data["files"]["sft.jsonl"],
            },
        },
    )


def _tree(tmp_path: Path, changed: Mapping[tuple[str, str], Says]) -> Path:
    """Every row of every set; ``changed`` says otherwise for an arm or a row."""
    results = tmp_path / "results"
    right, wrong = OutcomeV1.STRONG_EXACT, OutcomeV1.SILENT_WRONG
    for split in ("dev", "test", *FIELD_SPLITS):
        for flipped in (False, True)[: 1 + (split in FIELD_SPLITS)]:
            for row, run in script.run_ids(split, flipped).items():
                says = _SAYS.get((split, row.partition("-")[0]), _invents)
                says = changed.get((split, row.partition("-")[0]), says)
                says = changed.get((split, row), says)
                model = "base" if row == "base" else f"qwen3-1.7b-{row}"
                _publish(results, run, split, model, says, flipped)
    for seed in _SEEDS:
        _train(results, "sft", seed)
        _train(results, "lcs", seed)
    # The snap turns the old adapters' answers into right ones and the new
    # ones' into wrong ones. It leaves each row's last case as it was.
    snapped = {
        run: {
            "answers": {
                f"mei-{number + 1:04d}": {
                    "protocol": {"outcome": right if old else wrong},
                    "distance": {"outcome": wrong if old else right},
                }
                for number in range(2 * _CASES - 2)
            }
        }
        for row, run in script.run_ids("newfield").items()
        if row != "base"
        for old in (row.startswith("sft"),)
    }
    _write(results / script.SNAP, {"runs": snapped})
    return results


@pytest.fixture(name="results", scope="module")
def fixture_results(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The rows as ``_SAYS`` has them, shared: a test undoes what it edits."""
    return _tree(tmp_path_factory.mktemp("rows"), {})


def _words(document: Mapping[str, Any]) -> list[str]:
    return [reading["reading"] for reading in document["readings"]]


def test_each_reading_compares_its_own_rows_on_its_own_measure(
    results: Path,
) -> None:
    document = script.build(results)

    assert [
        (reading["mean"]["difference"]["value"], reading["reading"])
        for reading in document["readings"]
    ] == [
        (1.0, _ABOVE),
        (1.0, _ABOVE),
        (-1.0, _BELOW),
        (0.083333, _UNSURE),
        (-0.833333, _BELOW),
        (-0.5, _BELOW),
        (1.0, _ABOVE),
        (-1.0, _BELOW),
        (-1.0, _BELOW),
    ]
    # Fewer unknown names: every case goes down, and none is called better.
    counts = document["readings"][2]["mean"]
    assert (counts["cases_up"], counts["cases_down"]) == (0, _CASES)


@pytest.mark.parametrize(
    ("row", "says"),
    [("sft-s17", _reads), ("lcs-s17", _invents)],
    ids=["an old one like the new", "a new one like the old"],
)
def test_an_adapter_like_the_other_side_leaves_no_conclusion(
    tmp_path: Path, row: str, says: Says
) -> None:
    results = _tree(tmp_path, {("newfield", row): says})

    document = script.build(results)

    # Two seeds at 1 and one at 0: no seed's own sign is against the mean's.
    seeds = document["readings"][0]["seeds"]
    assert [seed["difference"]["value"] for seed in seeds] == [0.0, 1.0, 1.0]
    assert _words(document)[:3] == ["rows overlap, no conclusion"] * 3


def test_only_a_name_the_catalog_lacks_is_an_unknown_name(
    tmp_path: Path,
) -> None:
    results = _tree(tmp_path, {("newfield", "sft"): _mistypes})

    third = script.build(results)["readings"][2]

    assert third["mean"]["difference"]["value"] == 0.0


def test_a_primary_reading_is_taken_again_without_each_field(
    results: Path,
) -> None:
    """All twelve cases differ. Without a field's own, too few may be left."""
    needed = [names for _, names in _cases("newfield")]
    left = {
        name: sum(name not in names for names in needed)
        for name in frozenset[str]().union(*needed)
    }
    few = {n for n, cases in left.items() if cases < 10}

    for reading in script.build(results)["readings"][:2]:
        without = reading["without_field"]
        assert left == {
            name: read["mean"]["discordant_cases"]
            for name, read in without.items()
        }
        assert few == {
            name for name, read in without.items() if read["reading"] != _ABOVE
        }


def test_a_list_effect_is_the_use_a_listed_name_gains(tmp_path: Path) -> None:
    says = {
        "base": _reads,
        "sft-s17": _recalls,
        "sft-s42": _contradicts,
        "sft-s2026": _reads_one,
    }
    results = _tree(
        tmp_path, {("newfield", row): said for row, said in says.items()}
    )

    rows = script.build(results)["described"]["rows"]["newfield"]

    told = [row["needed_names"]["list_effect"]["value"] for row in rows[:4]]
    # The last row reads one name of a case's two or three.
    part = sum(1 / len(names) for _, names in _cases("newfield")) / _CASES
    assert told == pytest.approx([1.0, 0.0, -1.0, part], abs=1e-6)


def test_the_parts_of_a_list_effect_say_which_use_moved(
    tmp_path: Path,
) -> None:
    """The old adapters use every name, the new ones only what is listed."""
    results = _tree(tmp_path, {("newfield", "sft"): _recalls})

    second = script.build(results)["readings"][1]

    moved = {
        part: told["difference"]["value"]
        for part, told in second["parts"].items()
    }
    assert moved == {"use_when_listed": 0.0, "use_when_unlisted": -1.0}
    assert second["reading"] == _ABOVE


def test_a_lost_row_costs_only_the_readings_that_need_it(
    tmp_path: Path,
) -> None:
    results = _tree(tmp_path, {})
    lost = [
        script.run_ids("newfield", True)["lcs-s42"],
        script.run_ids("seenfield")["lcs-s17"],
        script.run_ids("seenfield", True)["base"],
    ]
    for run in lost:
        (results / run).rename(tmp_path / run)
    _write(
        results / script.NOT_RUN,
        {
            "schema_version": "list-consistency-not-run/1.0",
            "runs": dict.fromkeys(lost, "The server was lost twice."),
        },
    )

    document = script.build(results)

    words = enumerate(_words(document), 1)
    assert [number for number, word in words if word == "not run"] == [2, 7, 9]
    # What the row did under its flipped lists is still told.
    (left,) = (
        row
        for row in document["described"]["rows"]["seenfield"]
        if row["row"] == "lcs-s17"
    )
    assert left["needed_names"].keys() == {"flipped"}


@contextlib.contextmanager
def _edited(
    path: Path, change: Callable[[Any], None]
) -> Generator[None, None, None]:
    """Changes one published file while the block runs."""
    kept = path.read_bytes()
    document = json.loads(kept)
    change(document)
    path.write_text(json.dumps(document), "utf-8")
    try:
        yield
    finally:
        path.write_bytes(kept)


def _put(*keys: str | int, value: Any) -> Callable[[Any], None]:
    """A change of the one entry of a document that ``keys`` lead to."""

    def change(document: Any) -> None:
        for key in keys[:-1]:
            document = document[key]
        document[keys[-1]] = value

    return change


_PLAIN = script.run_ids("newfield")["lcs-s17"]
_FLIPPED = script.run_ids("newfield", True)["lcs-s17"]


@pytest.mark.parametrize(
    ("name", "change", "code"),
    [
        (
            f"{_PLAIN}/run_manifest.json",
            _put("settings", "temperature", value=0.5),
            "not_registered",
        ),
        (
            f"{_PLAIN}/completions/C4.json",
            _put("completions", 3, "system_fingerprint", value="another"),
            "not_registered",
        ),
        (
            f"{_PLAIN}/prepared/C4.json",
            _put("prompts", 3, "messages", value="another"),
            "not_registered",
        ),
        (
            f"{_FLIPPED}/run_manifest.json",
            _put("prepare", "list_arm", value=None),
            "not_registered",
        ),
        (
            f"{_FLIPPED}/prepared/C4.json",
            _put(
                *("prompts", 0, "retrieved_fields"),
                value=[
                    {"abbreviation": name} for name in _cases("newfield")[0][1]
                ],
            ),
            "list_not_flipped",
        ),
        (
            "lcs-v1/lcs-v1-s17/run_manifest.json",
            _put("recipe", value="another"),
            "not_registered",
        ),
        (
            "lcs-v1/lcs-v1-s17/run_manifest.json",
            _put("dataset", "lines_sha256", value="0" * 64),
            "not_registered",
        ),
    ],
    ids=[
        "settings",
        "stack",
        "prompts",
        "list arm",
        "a needed name in both lists",
        "recipe",
        "training set",
    ],
)
def test_a_row_not_made_as_registered_is_refused(
    results: Path, name: str, change: Callable[[Any], None], code: str
) -> None:
    with _edited(results / name, change):
        with pytest.raises(DFilterForgeError) as refused:
            script.build(results)

    assert refused.value.code == code


def test_a_registered_run_needs_one_score_or_one_reason(results: Path) -> None:
    scored = results / _PLAIN / "scored"
    scored.rename(results / "unscored")
    try:
        with pytest.raises(DFilterForgeError) as refused:
            script.build(results)
    finally:
        (results / "unscored").rename(scored)

    assert refused.value.code == "run_not_resolved"


def test_the_check_compares_the_reading_with_its_rebuild(
    results: Path, tmp_path: Path
) -> None:
    """Before a run is scored there is nothing to read, and none may stand."""
    empty = ["--results", str(tmp_path / "empty")]
    assert script.main([*empty, "--check"]) == 0
    _write(tmp_path / "empty" / script.OUTPUT, {})
    assert script.main([*empty, "--check"]) == 1

    whole = ["--results", str(results)]
    assert script.main([*whole, "--check"]) == 1
    assert script.main(whole) == 0
    assert script.main([*whole, "--check"]) == 0


@pytest.mark.skipif(
    not (script.RESULTS / "field-v1").is_dir(), reason="docs/ is not mounted"
)
def test_committed_rows_give_the_published_differences() -> None:
    """SFT minus base, on this script's path, is what the older ones read."""
    unmade = {
        run: "not made here"
        for run in script.new_runs()
        if not any(
            (script.RESULTS / name / "scored").is_dir()
            for name in (run, script.rerun_id(run))
        )
    }
    published: dict[str, Any] = json.loads(
        (script.RESULTS / "field-v1" / "reading.json").read_bytes()
    )
    field = published["sets"]["newfield"]["coverage"]
    headline = json.loads(
        (script.RESULTS / "sft-v1" / "headline.json").read_bytes()
    )

    for split, measure, expected in (
        (
            "newfield",
            "covered_strong_exact",
            field["every_gold_field_retrieved"],
        ),
        ("test", "strong_exact", headline),
    ):
        found = script.read_set(script.RESULTS, split, unmade)
        read = script.compare(script.RESULTS, found, measure, ("sft", "base"))
        told = read["mean"]
        told["first_better_cases"] = told.pop("cases_up")
        told["second_better_cases"] = told.pop("cases_down")
        assert told.items() <= expected["mean"].items()
