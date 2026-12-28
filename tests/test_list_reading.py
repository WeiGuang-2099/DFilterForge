"""The list-arm reading on small hand-built runs of every arm."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import importlib.util
import json
from pathlib import Path
import shutil
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.canonical import file_sha256
from dfilterforge.errors import DFilterForgeError

_ROOT = Path(__file__).resolve().parents[1]
_CASES = 12
# Each case's request needs one name its list holds and one it lacks, and a
# protocol, which the full arm adds but no reading counts as a field name.
# Case 0's list is complete; case 1's lacks the protocol alone.
_HELD = "ip.held"
_LACKED = "ip.lacked"
_PROTOCOL = "ip"
_LISTS = {0: (_HELD, _LACKED, _PROTOCOL), 1: (_HELD, _LACKED)}
_REASON = "no complete pass after its -r2"
_PRICES = {"usd_per_million_input": 1.0, "usd_per_million_output": 2.0}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "list_reading", _ROOT / "scripts" / "list_reading.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("list_reading cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


reading = _load()

# What one arm answers for a case: its outcome, and the names it uses.
Says = Callable[[int], tuple[str, tuple[str, ...]]]


def _always(outcome: str, *names: str) -> Says:
    return lambda _: (outcome, names)


BOTH = _always("strong_exact", _HELD, _LACKED)
ONE = _always("silent_wrong", _HELD)


def _reply(condition: str, names: tuple[str, ...]) -> str:
    if condition in ("C1", "C2"):
        return json.dumps(
            {"display_filter": " && ".join(f"{name} == 1" for name in names)}
        )
    return json.dumps(
        {"intent_ir": {"operands": [{"field": name} for name in names]}}
    )


def _item(case: int) -> str:
    return f"mei-{case + 1:04d}"


def _write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), "utf-8")


def _run(
    results: Path, name: str, says: Mapping[str, Says], arm: str | None = None
) -> None:
    """Publishes one scored run; ``says`` gives each condition's answers."""
    run = results / name
    failed = {
        condition: sum(
            said(case)[0] == "provider_failed" for case in range(_CASES)
        )
        for condition, said in says.items()
    }
    prepare = {
        "conditions": [{"sha256": label} for label in says],
        **({"list_arm": {"name": arm}} if arm else {}),
    }
    _write(run / "prepare.json", prepare)
    _write(
        run / "run_manifest.json",
        {
            "run_id": name,
            "status": "complete",
            "conditions": [
                {"completed": _CASES - lost, "failed": lost, "pending": 0}
                for lost in failed.values()
            ],
            "charged_usd_upper_bound": 0.25,
            "settings": {"temperature": 0.0},
            "prices": _PRICES,
            "endpoint_host": "server.invalid",
            "max_attempts": 3,
            "min_interval_seconds": 1.0,
            "prepare": prepare,
            "prepare_sha256": file_sha256(run / "prepare.json"),
            "invocations": [
                {"started_at": "t0", "finished_at": "t1", "stop_reason": None}
            ],
        },
    )
    rows: list[str] = []
    for condition, said in says.items():
        answers = {_item(case): said(case) for case in range(_CASES)}
        _write(
            run / "completions" / f"{condition}.json",
            {
                "completions": [
                    {
                        "item_id": item,
                        "response_text": _reply(condition, names),
                        "prompt_tokens": 1000,
                        "completion_tokens": 100,
                        "cost_usd": 0.0012,
                        "reasoning_tokens": 0,
                        "reasoning_present": False,
                    }
                    for item, (_, names) in answers.items()
                ]
            },
        )
        rows += [
            json.dumps(
                {
                    "condition": condition,
                    "item_id": item,
                    "case_id": f"case-{item}",
                    "outcome": outcome,
                    "gold_status": "ready",
                }
            )
            for item, (outcome, _) in answers.items()
        ]
    (run / "scored").mkdir()
    (run / "scored" / "outcomes.jsonl").write_text(
        "\n".join(rows) + "\n", "utf-8"
    )
    for case in range(_CASES):
        _write(
            run / "scored" / "specs" / f"case-{_item(case)}.json",
            {
                "canonical_ir": {
                    "operands": [
                        {"field": name} for name in (_HELD, _LACKED, _PROTOCOL)
                    ]
                }
            },
        )
    _write(
        run / "prepared" / "C2.json",
        {
            "prompts": [
                {
                    "item_id": _item(case),
                    "retrieved_fields": [
                        {"abbreviation": name}
                        for name in _LISTS.get(case, (_HELD,))
                    ],
                }
                for case in range(_CASES)
            ]
        },
    )


def _pass(none: Says, closed: Says) -> dict[str, Says]:
    return {"C1": none, "C2": closed, "C3": none, "C4": closed}


def _arm(says: Says) -> dict[str, Says]:
    return {"C2": says, "C4": says}


@pytest.fixture(name="results")
def fixture_results(tmp_path: Path) -> Path:
    """Every registered run and its model's 2026-09-26 test pass, scored.

    Without a list, and with the open or the full one, every answer uses
    both names and is right; under the closed list it uses the held one.
    """
    results = tmp_path / "results"
    for model in reading.MODELS:
        _run(results, reading.test_pass(model), _pass(BOTH, ONE))
        _run(results, reading.run_id(model, "frozen"), _pass(BOTH, ONE))
        for arm in ("open", "full"):
            _run(results, reading.run_id(model, arm), _arm(BOTH), arm)
    return results


def _cell(
    results: Path, contrast: str, metric: str, subset: str = "all"
) -> dict[str, Any]:
    built: Any = reading.registered(results)
    return built["contrasts"][contrast][subset][metric]["pooled"]


def _shares(cell: dict[str, Any]) -> tuple[int, int, int, float]:
    return (
        cell["counted"],
        cell["first"],
        cell["second"],
        cell["difference"]["value"],
    )


def test_a_name_counts_once_for_each_pair_whose_list_lacks_it(
    results: Path,
) -> None:
    """Ten lists lack one field name, in three models' two answer forms."""
    lacked = _cell(results, "open_minus_closed", "lacked_names")
    held = _cell(results, "open_minus_closed", "held_names")

    assert _shares(lacked) == (60, 60, 0, 1.0)
    assert (lacked["cases_up"], lacked["reading"]) == (10, "above zero")
    # Two lists hold both names, so their requests count twice here.
    assert _shares(held) == (84, 84, 72, pytest.approx(12 / 84))
    assert held["reading"] == "inconclusive"


def test_the_requests_whose_list_the_full_arm_changed_are_read_apart(
    results: Path,
) -> None:
    """A list that lacks nothing but a protocol name was changed too."""
    exact = {
        subset: _shares(
            _cell(results, "full_minus_closed", "strong_exact", subset)
        )
        for subset in ("all", "changed_lists", "unchanged_lists")
    }

    assert exact == {
        "all": (72, 72, 0, 1.0),
        "changed_lists": (66, 66, 0, 1.0),
        "unchanged_lists": (6, 6, 0, 1.0),
    }
    document: Any = reading.registered(results)
    assert document["requests"] == _CASES
    assert document["requests_with_changed_lists"] == _CASES - 1


def test_a_pair_with_a_provider_failure_counts_on_neither_side(
    results: Path,
) -> None:
    run = reading.run_id(reading.MODELS[0], "open")
    shutil.rmtree(results / run)

    def _lost(case: int) -> tuple[str, tuple[str, ...]]:
        return BOTH(case) if case else ("provider_failed", ())

    _run(results, run, _arm(_lost), "open")

    # The lost case is lost in both answer forms of that one model.
    assert _cell(results, "open_minus_closed", "strong_exact")["counted"] == 70
    assert _cell(results, "full_minus_closed", "strong_exact")["counted"] == 72


def test_every_contrast_is_read_again_without_the_reset_cases(
    results: Path,
) -> None:
    """Three of the ten lacked names become one that no answer uses."""
    specs = results / reading.test_pass(reading.MODELS[0]) / "scored" / "specs"
    for case in (2, 3, 4):
        path = specs / f"case-{_item(case)}.json"
        text = path.read_text("utf-8").replace(_LACKED, "tcp.flags.reset")
        path.write_text(text, "utf-8")

    every = _cell(results, "open_minus_closed", "lacked_names")
    without = "without_tcp_flags_reset"
    lacked = _cell(results, "open_minus_closed", "lacked_names", without)

    assert _shares(every) == (60, 42, 0, pytest.approx(0.7))
    assert _shares(lacked) == (42, 42, 0, 1.0)
    assert (lacked["cases_up"], lacked["reading"]) == (7, "inconclusive")
    for first, second in reading.CONTRASTS:
        cell = _cell(results, f"{first}_minus_{second}", "invalid", without)
        assert cell["counted"] == 54


def test_every_contrast_is_read_again_without_the_port_443_cases(
    results: Path,
) -> None:
    """Their request asks for more than their reference answer tests."""
    scored = results / reading.test_pass(reading.MODELS[0]) / "scored"
    rows = (scored / "outcomes.jsonl").read_text("utf-8")
    names = ("https-without-syn", "https-syn-no-ack", "https-syn-or-reset")
    for case, name in enumerate(names):
        rows = rows.replace(f'"case-{_item(case)}"', f'"{name}"')
        spec = scored / "specs" / f"case-{_item(case)}.json"
        spec.rename(spec.with_name(f"{name}.json"))
    (scored / "outcomes.jsonl").write_text(rows, "utf-8")

    built: Any = reading.registered(results)

    for contrast in built["contrasts"].values():
        without = contrast["without_port_443_exclusions"]["strong_exact"]
        assert contrast["all"]["strong_exact"]["pooled"]["counted"] == 72
        assert without["pooled"]["counted"] == 54


def test_silent_errors_are_read_by_form_and_by_what_the_gold_tests(
    results: Path,
) -> None:
    """Four reference answers test a flag; the others compare with 1."""
    specs = results / reading.test_pass(reading.MODELS[0]) / "scored" / "specs"
    for case in range(_CASES):
        path = specs / f"case-{_item(case)}.json"
        spec = json.loads(path.read_text("utf-8"))
        operands = spec["canonical_ir"]["operands"]
        operands[0]["value"] = 1
        operands[1]["value"] = [False, True, False, True, 1][min(case, 4)]
        _write(path, spec)
    run = reading.run_id(reading.MODELS[0], "open")
    shutil.rmtree(results / run)
    # One model's display filters stay wrong under the open list.
    _run(results, run, {"C2": ONE, "C4": BOTH}, "open")

    built: Any = reading.registered(results)

    assert set(built["silent_wrong_by_flag"]) == set(built["contrasts"])
    cells = built["silent_wrong_by_flag"]["open_minus_closed"]
    assert {
        (form, flag): _shares(cell)
        for form, by_flag in cells["all"].items()
        for flag, cell in by_flag.items()
    } == {
        ("display_filter", "flag"): (12, 4, 12, pytest.approx(-2 / 3)),
        ("display_filter", "no_flag"): (24, 8, 24, pytest.approx(-2 / 3)),
        ("typed_ir", "flag"): (12, 0, 12, -1.0),
        ("typed_ir", "no_flag"): (24, 0, 24, -1.0),
    }
    # Only the first case's list lacks nothing, and its gold tests a flag.
    assert {
        (subset, flag): cells[subset]["typed_ir"][flag]["counted"]
        for subset in ("changed_lists", "unchanged_lists")
        for flag in ("flag", "no_flag")
    } == {
        ("changed_lists", "flag"): 9,
        ("changed_lists", "no_flag"): 24,
        ("unchanged_lists", "flag"): 3,
        ("unchanged_lists", "no_flag"): 0,
    }


@pytest.mark.parametrize(
    "evidence", [{"reasoning_tokens": 7}, {"reasoning_present": True}]
)
def test_an_answer_that_reasoned_is_left_out_and_counted(
    results: Path, evidence: dict[str, Any]
) -> None:
    """One closed answer reasoned, so its pair falls out of each contrast."""
    run = reading.run_id("qwen3-32b", "frozen")
    path = results / run / "completions" / "C2.json"
    batch = json.loads(path.read_text("utf-8"))
    batch["completions"][3].update(evidence)
    _write(path, batch)

    built: Any = reading.registered(results)

    assert built["sent"][run]["reasoned"] == 1
    contrasts = built["contrasts"]
    for contrast, counted in (
        ("open_minus_closed", 71),
        ("closed_minus_none", 71),
        ("open_minus_none", 72),
    ):
        exact = contrasts[contrast]["all"]["strong_exact"]["pooled"]
        assert exact["counted"] == counted


@pytest.mark.parametrize(
    ("form", "text", "names"),
    [
        (0, '{"display_filter": "tcp.port == 80 || udp"}', {"tcp.port", "udp"}),
        (0, '{"display_filter": null}', set[str]()),
        # Not a valid typed IR, yet it says which field it would test.
        (1, '{"intent_ir": {"field": "ip.src", "op": 3}}', {"ip.src"}),
        (1, '{"field": "ip.src", "intent_ir": null}', set[str]()),
        (1, '["ip.src"]', set[str]()),
        (1, "ip.src", set[str]()),
        (0, None, set[str]()),
    ],
)
def test_names_are_read_from_the_answer_and_nowhere_else(
    form: int, text: str | None, names: set[str]
) -> None:
    assert reading.used_names(form, {"response_text": text}) == names


@pytest.mark.parametrize("depth", [2_000, 100_000])
def test_an_answer_nested_too_deep_uses_no_name(depth: int) -> None:
    text = '{"intent_ir": ' + '{"child": ' * depth + "0" + "}" * depth + "}"

    assert reading.used_names(1, {"response_text": text}) == frozenset()


def test_answers_are_counted_by_their_charge_against_the_listed_price(
    results: Path,
) -> None:
    """A dearer answer, a cheaper one, one with no charge or no tokens."""
    run = reading.run_id("qwen3-32b", "open")
    path = results / run / "completions" / "C4.json"
    batch = json.loads(path.read_text("utf-8"))
    for reply, cost in zip(batch["completions"], (0.0018, 0.00096, None)):
        reply["cost_usd"] = cost
    batch["completions"][3].update(prompt_tokens=None, completion_tokens=0)
    _write(path, batch)

    built: Any = reading.registered(results)

    assert built["sent"][run] == {
        "started_at": "t0",
        "finished_at": "t1",
        "answered": 24,
        "prompts": 24,
        "reasoned": 0,
        "charged": {
            "C2": {"below": 0, "at": 12, "above": 0},
            "C4": {"below": 1, "at": 8, "above": 1},
        },
    }


def test_a_rerun_answers_for_its_run_but_never_beside_it(
    results: Path,
) -> None:
    run = reading.run_id("qwen3-32b", "open")
    rerun = reading.rerun_id(run)
    # The prompt set stays where it was committed, whichever run answered it.
    (results / run).rename(results / rerun)
    (results / run).mkdir()
    shutil.copy(results / rerun / "prepare.json", results / run)
    _first_try(results, run, 11)

    built: Any = reading.registered(results)
    _run(results, run, _arm(BOTH), "open")
    with pytest.raises(DFilterForgeError) as both:
        reading.registered(results)

    assert rerun == f"test-qwen3-32b-open-r2-{reading.PREPARED}"
    assert rerun in built["sent"] and run not in built["sent"]
    assert built["sent"][rerun]["first_try"] == {
        "answered": 11,
        "prompts": 24,
        "charged_usd_at_most": 0.02,
    }
    assert both.value.code == "run_not_resolved"


def _first_try(
    results: Path,
    run: str,
    answered: int,
    pending: int = 0,
    stops: Sequence[str | None] = (None,),
) -> None:
    """Publishes the manifest of a run whose re-run answers for it."""
    counts = {
        "completed": answered,
        "failed": 24 - answered - pending,
        "pending": pending,
    }
    _write(
        results / reading.FOLDER / f"first-try-{run}.json",
        {
            "run_id": run,
            "conditions": [counts],
            "invocations": [{"stop_reason": stop} for stop in stops],
            "charged_usd_upper_bound": 0.02,
        },
    )


@pytest.mark.parametrize(
    ("answered", "pending", "stops", "counts"),
    [
        (11, 0, [None], True),
        (0, 20, ["budget"], True),
        (5, 19, ["transient_failure"] * 30, True),
        (5, 19, ["transient_failure"] * 29, False),
        (1, 23, ["thinking_not_honoured"], False),
        (11, 0, ["thinking_not_honoured"], False),
        (3, 21, [None], False),
        (8, 16, ["budget"], False),
    ],
    ids=[
        "lost",
        "no answer",
        "30 calls",
        "29 calls",
        "gate",
        "gate at the last prompt",
        "not ended",
        "budget",
    ],
)
def test_only_an_ended_outage_is_sent_again(
    results: Path,
    answered: int,
    pending: int,
    stops: list[str | None],
    counts: bool,
) -> None:
    """A gate stop is not run, and an unended run is resumed instead."""
    run = reading.run_id("qwen3-32b", "open")
    (results / run).rename(results / reading.rerun_id(run))
    (results / run).mkdir()
    shutil.copy(results / reading.rerun_id(run) / "prepare.json", results / run)
    _first_try(results, run, answered, pending, stops)

    if counts:
        assert reading.rerun_id(run) in reading.registered(results)["sent"]
        return
    with pytest.raises(DFilterForgeError) as refused:
        reading.registered(results)
    assert refused.value.code == "not_registered"


def test_a_rerun_counts_only_after_a_published_outage(results: Path) -> None:
    """Half of the prompts answered is no outage, so nothing is replaced."""
    run = reading.run_id("qwen3-32b", "open")
    (results / run).rename(results / reading.rerun_id(run))
    (results / run).mkdir()
    shutil.copy(results / reading.rerun_id(run) / "prepare.json", results / run)

    with pytest.raises(DFilterForgeError) as unpublished:
        reading.registered(results)
    _first_try(results, run, 12)
    with pytest.raises(DFilterForgeError) as answered:
        reading.registered(results)
    # An outage, but another run's.
    other = reading.run_id("qwen3.5-9b", "open")
    _first_try(results, other, 11)
    folder = results / reading.FOLDER
    shutil.copy(
        folder / f"first-try-{other}.json", folder / f"first-try-{run}.json"
    )
    with pytest.raises(DFilterForgeError) as misnamed:
        reading.registered(results)

    assert f"first-try-{run}.json" in str(unpublished.value)
    assert answered.value.code == misnamed.value.code == "not_registered"


def test_a_model_without_an_arm_leaves_only_that_arms_contrasts(
    results: Path,
) -> None:
    """The lost run needs a recorded reason before anything is read."""
    lost = reading.run_id("qwen3.5-9b", "full")
    shutil.rmtree(results / lost)
    with pytest.raises(DFilterForgeError) as unrecorded:
        reading.registered(results)
    _write(results / reading.FOLDER / "not-run.json", {lost: _REASON})

    built: Any = reading.registered(results)

    assert unrecorded.value.code == "run_not_resolved"
    assert built["not_run"] == {lost: _REASON}
    contrasts = built["contrasts"]
    scopes = contrasts["full_minus_none"]["all"]["strong_exact"]
    assert set(scopes) == {"pooled", "qwen3-32b", "deepseek-v4-pro-0813"}
    assert scopes["pooled"]["counted"] == 48
    opened = contrasts["open_minus_closed"]["all"]["strong_exact"]
    assert opened["pooled"]["counted"] == 72


def test_what_nobody_ran_and_what_no_list_lacks_is_not_read(
    results: Path,
) -> None:
    """An inconclusive reading needs something that was counted."""
    lacks_none = _cell(
        results, "full_minus_closed", "lacked_names", "unchanged_lists"
    )
    lost = [reading.run_id(model, "full") for model in reading.MODELS]
    for run in lost:
        shutil.rmtree(results / run)
    _write(
        results / reading.FOLDER / "not-run.json",
        {run: _REASON for run in lost},
    )

    never_sent = _cell(results, "full_minus_none", "strong_exact")

    for cell in (lacks_none, never_sent):
        assert (cell["counted"], cell["reading"]) == (0, "not read")
    held = _cell(results, "open_minus_closed", "held_names")
    assert held["reading"] == "inconclusive"


@pytest.mark.parametrize(
    ("run", "path", "value"),
    [
        ("open", ("settings", "temperature"), 1.0),
        ("open", ("prices", "usd_per_million_output"), 1.6),
        ("open", ("endpoint_host",), "other.invalid"),
        ("open", ("max_attempts",), 1),
        ("open", ("min_interval_seconds",), 0.5),
        ("open", ("status",), "partial"),
        # Fewer than half of the prompts answered, and a stopped gate.
        (
            "open",
            ("conditions", 1),
            {"completed": 0, "failed": 13, "pending": 0},
        ),
        ("open", ("invocations", 0, "stop_reason"), "thinking_not_honoured"),
        # The full lists were sent under the open arm's run id.
        ("open", ("prepare", "list_arm", "name"), "full"),
        # Other prompts than the committed set's, and than the frozen ones.
        ("open", ("prepare_sha256",), "0" * 64),
        ("frozen", ("prepare", "conditions"), []),
    ],
)
def test_a_run_not_sent_as_registered_is_refused(
    results: Path, run: str, path: tuple[str | int, ...], value: Any
) -> None:
    target = results / reading.run_id("qwen3-32b", run) / "run_manifest.json"
    manifest = json.loads(target.read_text("utf-8"))
    node = manifest
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    _write(target, manifest)

    with pytest.raises(DFilterForgeError) as refused:
        reading.registered(results)

    assert refused.value.code == "not_registered"


def test_a_run_with_half_of_its_prompts_answered_is_no_outage(
    results: Path,
) -> None:
    run = reading.run_id("qwen3-32b", "open")
    target = results / run / "run_manifest.json"
    manifest = json.loads(target.read_text("utf-8"))
    manifest["conditions"][1].update(completed=0, failed=_CASES)
    _write(target, manifest)

    built: Any = reading.registered(results)

    sent = built["sent"][run]
    assert (sent["answered"], sent["prompts"]) == (12, 24)


def test_the_registered_reading_waits_for_a_scored_arm(results: Path) -> None:
    """Before that, only the finding the arms follow up is written."""
    folder = results / reading.FOLDER
    shutil.rmtree(results)
    for split, models in reading.POST_HOC.items():
        for model in models:
            _run(results, reading.test_pass(model, split), _pass(BOTH, ONE))

    missing = reading.main(["--check", "--results", str(results)])
    written = reading.main(["--results", str(results)])
    checked = reading.main(["--check", "--results", str(results)])

    assert (missing, written, checked) == (1, 0, 0)
    assert [path.name for path in folder.iterdir()] == ["post-hoc.json"]
    _run(results, reading.run_id("qwen3-32b", "open"), _arm(BOTH), "open")
    assert reading.main(["--results", str(results)]) == 2
    assert not (folder / "reading.json").exists()
