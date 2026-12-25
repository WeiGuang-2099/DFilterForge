"""The train-probe labels against scoring's outcomes and the pinned tshark."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.intent_ir import MissingSlot
from dfilterforge.model_cases import model_non_ready_cases
from dfilterforge.model_split import copy_with_witnesses
from dfilterforge.model_split import model_semantic_cases
from dfilterforge.runner import RunnerError
from dfilterforge.runner import RunnerLimits
from dfilterforge.runner import RunResult
from dfilterforge.runner import TsharkRunner
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.train_labels import Gold
from dfilterforge.train_labels import label_answers
from dfilterforge.train_labels import LabelError
from dfilterforge.train_labels import tail_free_accepts
from dfilterforge.witness_replay import tail_free

_ROOT = Path(__file__).resolve().parents[1]
_RESULTS = _ROOT / "docs" / "results"
_LINUX = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Runner requires a Linux container",
)
# The dev captures scoring reads (dfilterforge.model_split).
_DEV = ("semantic-11", "semantic-17", "semantic-23")
# The base model's and the three SFT seeds' dev answers: 160 C4 answers that
# meet every outcome but a provider failure and a shortcut.
_RUNS = (
    "dev-qwen3-1.7b-2026-10-07",
    *(f"dev-qwen3-1.7b-sft-s{seed}-2026-10-07" for seed in (17, 42, 2026)),
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "train_data", _ROOT / "scripts" / "train_data.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("train_data cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


train_data = _load()


def _committed(run: str) -> list[tuple[str, str, dict[str, Any]]]:
    """Each C4 item's request, answer and published outcome row."""
    folder = _RESULTS / run

    def load(name: str) -> dict[str, Any]:
        return json.loads((folder / name / "C4.json").read_text("utf-8"))

    requests = {
        prompt["item_id"]: prompt["messages"][-1]["content"]
        for prompt in load("prepared")["prompts"]
    }
    answers = {
        reply["item_id"]: reply["response_text"]
        for reply in load("completions")["completions"]
    }
    lines = (folder / "scored" / "outcomes.jsonl").read_text("utf-8")
    return [
        (requests[row["item_id"]], answers[row["item_id"]], row)
        for row in map(json.loads, lines.splitlines())
        if row["condition"] == "C4"
    ]


@_LINUX
@pytest.mark.skipif(not _RESULTS.is_dir(), reason="no docs/ tree")
def test_dev_answers_get_the_outcomes_scoring_published(tmp_path: Path) -> None:
    probes = copy_with_witnesses(_DEV, tmp_path)
    ready = {case.case_id: case for case in model_semantic_cases()}
    slots = {
        case.case_id: frozenset(case.missing_slots)
        for case in model_non_ready_cases()
    }
    golds: dict[str, Gold] = {}
    published: dict[tuple[str, str], dict[str, Any]] = {}
    for run in _RUNS:
        for request, answer, row in _committed(run):
            case = ready.get(row["case_id"])
            if case is not None:
                gold = Gold(
                    request,
                    case.reference_filter,
                    tuple(case.labels(probes[name]) for name in _DEV),
                )
            elif slots[row["case_id"]]:
                gold = Gold(request, "", (), slots[row["case_id"]])
            else:
                continue  # No training row is not_expressible.
            golds[row["item_id"]] = gold
            published[row["item_id"], answer] = row

    labels = label_answers(
        golds,
        published,
        [probes[name].capture_path for name in _DEV],
        TsharkRunner(),
    )

    seen = {row["outcome"] for row in published.values()}
    assert seen == set(OutcomeV1) - {
        OutcomeV1.PROVIDER_FAILED,
        OutcomeV1.SHORTCUT,
    }
    for pair, row in published.items():
        label = labels[pair]
        assert label.outcome == row["outcome"], pair
        assert label.error_code == row["error_code"], pair
        if golds[pair[0]].slots:
            # Scoring asks for one slot in common, a training label for all.
            assert not label.passed or row["slot_match"], pair
        else:
            assert label.passed == (row["outcome"] == "strong_exact"), pair


# Row pool-0003 asks for TCP with ACK or a DNS rcode of 0. Row pool-0139 adds
# TCP from port 443, which only a witness packet carries without an ACK. Row
# pool-0005 leaves the value open.
_ROW, _WIDER, _WAITING = "pool-0003", "pool-0139", "pool-0005"


def _pool() -> dict[str, dict[str, Any]]:
    path = _ROOT / "data" / "train" / "pool-v1" / "pool.jsonl"
    rows = map(json.loads, path.read_text("utf-8").splitlines())
    return {row["id"]: row for row in rows}


def _gold(row: dict[str, Any]) -> Gold:
    return Gold(
        row["request"],
        row["filter"],
        tuple(tuple(frames) for frames in row["frames"]),
        frozenset(map(MissingSlot, row["target"]["missing_slots"])),
    )


def _answer(target: dict[str, Any], **changes: object) -> str:
    return json.dumps(target | changes)


def _shortcut(target: dict[str, Any]) -> str:
    """The same answer, or a frame number below 1, which no frame has."""
    never = {
        "kind": "predicate",
        "field": "frame.number",
        "operator": "lt",
        "value": 1,
    }
    ir = target["intent_ir"]
    either = {"kind": "any", "children": [ir["expression"], never]}
    return _answer(target, intent_ir=ir | {"expression": either})


@pytest.fixture(name="probes", scope="module")
def fixture_probes(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The train probes that the pool's frames were read from."""
    return train_data.write_probes(tmp_path_factory.mktemp("probes"))


@_LINUX
def test_an_answer_passes_only_on_every_frame_without_a_shortcut(
    probes: Any, tmp_path: Path
) -> None:
    pool = _pool()
    target, wider = pool[_ROW]["target"], pool[_WIDER]["target"]
    answers = {
        "right": _answer(target),
        "wider": _answer(wider),
        "shortcut": _shortcut(target),
        "wider shortcut": _shortcut(wider),
        "asks": _answer(pool[_WAITING]["target"]),
        "asks for nothing": _answer(pool[_WAITING]["target"], missing_slots=[]),
        "prose": "ip.ttl < 64",
    }
    golds = {_ROW: _gold(pool[_ROW])}
    captures = [probe.capture_path for probe in probes]
    runner = TsharkRunner()

    labels = label_answers(
        golds, [(_ROW, text) for text in answers.values()], captures, runner
    )

    found = {name: labels[_ROW, text] for name, text in answers.items()}
    assert {name: label.outcome.value for name, label in found.items()} == {
        "right": "strong_exact",
        "wider": "silent_wrong",
        "shortcut": "shortcut",
        "wider shortcut": "silent_wrong",
        "asks": "abstained",
        "asks for nothing": "abstained",
        "prose": "malformed",
    }
    assert [name for name, label in found.items() if label.passed] == ["right"]
    # Verifier v1, which has no witness packets, takes the wider filter, but
    # no shortcut either.
    pairs = tail_free(probes, tmp_path)
    accepts = tail_free_accepts(
        golds,
        labels,
        [pair.path for pair in pairs],
        [pair.frames for pair in pairs],
        runner,
    )
    assert accepts == {
        (_ROW, answers["wider"]): True,
        (_ROW, answers["wider shortcut"]): False,
    }


@_LINUX
def test_a_waiting_row_wants_its_own_slots_and_runs_nothing(
    probes: Any,
) -> None:
    pool = _pool()
    target = pool[_WAITING]["target"]
    answers = {
        "right": _answer(target),
        "other slot": _answer(target, missing_slots=["port"]),
        "one more": _answer(target, missing_slots=["value", "port"]),
        "ready": _answer(pool[_ROW]["target"]),
    }

    labels = label_answers(
        {_WAITING: _gold(pool[_WAITING])},
        [(_WAITING, text) for text in answers.values()],
        [probe.capture_path for probe in probes],
        TsharkRunner(),
    )

    found = {name: labels[_WAITING, text] for name, text in answers.items()}
    assert [name for name, label in found.items() if label.passed] == ["right"]
    assert found["other slot"].outcome is OutcomeV1.ABSTAINED
    assert found["ready"].outcome is OutcomeV1.FALSE_READY
    assert found["ready"].frames is None


@_LINUX
def test_a_resource_bound_is_the_answers_fault_only_if_the_gold_runs(
    probes: Any,
) -> None:
    pool = _pool()
    row = pool[_ROW]
    # Everything but TCP from port 443 and rcode 0: more frames than the row's.
    broad = _answer(pool["pool-0001"]["target"])
    most = max(map(len, row["frames"]))
    captures = [probe.capture_path for probe in probes]

    def label(limit: int) -> Any:
        runner = TsharkRunner(limits=RunnerLimits(max_frames=limit))
        golds = {row["id"]: _gold(row)}
        answers = [(row["id"], broad)]
        return label_answers(golds, answers, captures, runner)

    charged = label(most)[row["id"], broad]
    assert charged.outcome is OutcomeV1.INVALID
    assert charged.error_code == "frame_limit"
    with pytest.raises(LabelError):
        label(most - 1)


class _Stalled(TsharkRunner):
    """Meets the time limit on its first run of each filter."""

    def __init__(self) -> None:
        super().__init__()
        self._seen: set[str] = set()

    def run(self, capture: Path, display_filter: str) -> RunResult:
        if display_filter not in self._seen:
            self._seen.add(display_filter)
            raise RunnerError("timeout", "stalled")
        return super().run(capture, display_filter)


@_LINUX
def test_a_stall_of_the_machine_is_not_the_answers_fault(probes: Any) -> None:
    row = _pool()[_ROW]
    right = _answer(row["target"])

    labels = label_answers(
        {_ROW: _gold(row)},
        [(_ROW, right)],
        [probe.capture_path for probe in probes],
        _Stalled(),
    )

    assert labels[_ROW, right].passed
