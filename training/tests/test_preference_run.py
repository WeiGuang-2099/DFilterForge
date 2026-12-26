"""The two preference trainers on CPU, and every registered stop.

docs/decisions/preference-stage.md (Training) registers what these tests
hold the code to: the two arms' settings, the reference check, the stop on a
value that is not finite, the out-of-memory rule and what a run records.
They run in the training image, on the tiny random Qwen3 the CPU smoke
uses, with an adapter made for it.
"""

import argparse
from collections.abc import Callable, Iterator
import dataclasses
import gc
import hashlib
import json
from pathlib import Path
import signal
import subprocess
import sys
from typing import Any

import pytest
from safetensors.torch import load_file
from safetensors.torch import save_file
import torch
from transformers import TrainerControl
from transformers import TrainerState
from transformers import TrainingArguments

_TRAINING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TRAINING))

# pylint: disable=wrong-import-position
import pair_rows
import preference_run
import train_control
import train_dpo

# pylint: enable=wrong-import-position

_SEED = 17
# Stands in for an arm's script: it notes the batch it was started with,
# with an r for a rehearsal, and exits with the status statuses.json gives
# that batch, 0 by default. A negative status is a signal, which it dies of.
_FAKE_ARM = """
import json
import os
from pathlib import Path
import sys

here = Path(__file__).parent
batch = sys.argv[sys.argv.index("--batch-size") + 1]
with (here / "calls").open("a", encoding="utf-8") as calls:
    calls.write(batch + "r" * ("--rehearsal" in sys.argv) + "\\n")
status = json.loads((here / "statuses.json").read_text("utf-8")).get(batch, 0)
if status < 0:
    os.kill(os.getpid(), -status)
raise SystemExit(status)
"""


@pytest.fixture(name="free_memory", autouse=True)
def fixture_free_memory() -> Iterator[None]:
    """Frees each test's model before the next one loads its own."""
    yield
    gc.collect()


def _args(
    output: Path, batch: int | None = None, rehearsal: bool = False
) -> argparse.Namespace:
    return argparse.Namespace(
        cpu_smoke=True,
        seed=_SEED,
        output_dir=output,
        adapter=None,
        batch_size=batch,
        rehearsal=rehearsal,
    )


def _read(path: Path) -> Any:
    return json.loads(path.read_text("utf-8"))


def _log(output: Path) -> list[dict[str, Any]]:
    lines = (output / preference_run.LOG).read_text("utf-8").splitlines()
    return [json.loads(line) for line in lines]


def _fake_arm(directory: Path, statuses: dict[str, int]) -> Path:
    script = directory / "arm.py"
    script.write_text(_FAKE_ARM, encoding="utf-8")
    (directory / "statuses.json").write_text(
        json.dumps(statuses), encoding="utf-8"
    )
    (directory / "calls").write_text("", encoding="utf-8")
    return script


def _calls(directory: Path) -> list[str]:
    return (directory / "calls").read_text("utf-8").split()


def test_both_arms_train_the_smoke_and_record_it(tmp_path: Path):
    """Each script's smoke ends with an adapter, a log and a manifest.

    The two arms take the same steps at the same learning rates. DPO's
    first rewards are 0 and later ones are not, so the reference is the
    start and stays frozen while the adapter trains; the saved adapter
    holds no reference.
    """
    runs: dict[str, Path] = {}
    for arm, script in (
        ("dpo", "train_dpo.py"),
        ("control", "train_control.py"),
    ):
        runs[arm] = tmp_path / arm
        command = [sys.executable, str(_TRAINING / script), "--cpu-smoke"]
        command += ["--seed", str(_SEED), "--output-dir", str(runs[arm])]
        done = subprocess.run(command, check=False)
        assert done.returncode == 0, arm
        again = subprocess.run(command, check=False, capture_output=True)
        assert again.returncode == 1 and b"is not empty" in again.stderr

    logs = {arm: _log(run) for arm, run in runs.items()}
    steps = {
        arm: [(e["step"], e["learning_rate"]) for e in log if "loss" in e]
        for arm, log in logs.items()
    }
    pairs = pair_rows.load(_SEED)
    for arm, run in runs.items():
        manifest = _read(run / preference_run.MANIFEST)
        adapter = run / "adapter"
        assert (manifest["arm"], manifest["mode"]) == (arm, "cpu-smoke")
        assert manifest["rehearsal"] is False
        assert (manifest["seed"], manifest["steps"]) == (_SEED, 9)
        assert manifest["epochs"] == 3.0
        assert manifest["recipe"]["lora_dropout"] == 0.0
        assert manifest["out_of_memory"] == []
        assert manifest["pairs"]["file"] == pairs.file
        assert manifest["pairs"]["lines_sha256"] == pairs.lines_sha256
        assert manifest["pairs"]["rows"] == preference_run.SMOKE["rows"]
        assert manifest["loss_curve"] == [
            [entry["step"], entry["loss"]]
            for entry in logs[arm]
            if "loss" in entry
        ]
        assert manifest["adapter"] == {
            name: hashlib.sha256((adapter / name).read_bytes()).hexdigest()
            for name in preference_run.ADAPTER_FILES
        }
        assert set(manifest["code"]) == {
            f"train_{arm}.py",
            *preference_run.CODE,
        }
        assert not (adapter / train_dpo.REFERENCE).exists()
        weights = load_file(adapter / preference_run.ADAPTER_FILES[0])
        assert weights and not any(
            train_dpo.REFERENCE in key for key in weights
        )
        assert not (run / preference_run.STOPPED).exists()
    assert steps["dpo"] == steps["control"] and len(steps["dpo"]) == 9
    first, *later = (entry for entry in logs["dpo"] if "loss" in entry)
    assert all(
        abs(first[name]) <= preference_run.REWARD_TOLERANCE
        for name in preference_run.REWARDS
    )
    assert all(
        abs(later[-1][name]) > preference_run.REWARD_TOLERANCE
        for name in preference_run.REWARDS
    )
    assert not any(
        name in entry
        for entry in logs["control"]
        for name in preference_run.REWARDS
    )


def test_a_reference_that_is_not_the_start_stops_the_run(tmp_path: Path):
    """Off first rewards are a pipeline defect, kept until someone looks."""

    def train(args: argparse.Namespace) -> dict[str, Any]:
        ready = preference_run.prepare(args, train_dpo.RECIPE)
        trainer = train_dpo.make_trainer(ready, args.seed, args.output_dir)
        with torch.no_grad():
            for name, weight in trainer.model.named_parameters():
                if "lora_B.default" in name:
                    weight.add_(0.5)
        trainer.train()
        raise AssertionError("the run went on")

    output = tmp_path / "run"

    status = preference_run.attempt(_args(output), train)

    stopped = _read(output / preference_run.STOPPED)
    (first,) = _log(output)
    assert status == stopped["exit_status"] == preference_run.EXIT_DEFECT
    assert stopped["kind"] == "pipeline defect"
    assert "rewards" in stopped["reason"]
    assert any(
        abs(first[name]) > preference_run.REWARD_TOLERANCE
        for name in preference_run.REWARDS
    )
    assert not (output / preference_run.MANIFEST).exists()
    assert preference_run.claim(output) == preference_run.EXIT_DEFECT
    assert (output / preference_run.STOPPED).exists()


def test_a_first_log_without_rewards_stops_a_dpo_run(tmp_path: Path):
    """The reference check cannot pass by finding nothing to check."""
    guard = preference_run.Guard(reference=True)
    arguments = TrainingArguments(output_dir=str(tmp_path), report_to="none")
    state = TrainerState(global_step=1, log_history=[{"loss": 0.69}])
    control = TrainerControl()

    with pytest.raises(preference_run.Defect, match="rewards"):
        guard.on_log(arguments, state, control, logs={"loss": 0.69})

    assert _log(tmp_path) == [{"loss": 0.69}]
    passed = preference_run.Guard(reference=True)
    zero = {name: 0.0 for name in preference_run.REWARDS}
    moved = {name: 0.2 for name in preference_run.REWARDS}
    passed.on_log(arguments, state, control, logs={"loss": 0.69, **zero})
    passed.on_log(arguments, state, control, logs={"loss": 0.61, **moved})
    preference_run.Guard(reference=False).on_log(
        arguments, state, control, logs={"loss": 2.5}
    )


def test_the_log_is_kept_as_the_run_goes(tmp_path: Path):
    """Each logged step is on disk at once, so an error's run has its log."""
    guard = preference_run.Guard(reference=False)
    arguments = TrainingArguments(output_dir=str(tmp_path), report_to="none")
    state = TrainerState(global_step=1, log_history=[{"loss": 2.5}])
    control = TrainerControl()

    guard.on_log(arguments, state, control, logs={"loss": 2.5})
    assert _log(tmp_path) == [{"loss": 2.5}]

    state.log_history.append({"loss": 2.25})
    guard.on_log(arguments, state, control, logs={"loss": 2.25})
    assert _log(tmp_path) == [{"loss": 2.5}, {"loss": 2.25}]


def test_a_loss_that_is_not_finite_stops_the_run_as_a_failure(tmp_path: Path):
    """The trainer logs such a loss as it is, and the run ends there."""

    def train(args: argparse.Namespace) -> dict[str, Any]:
        ready = preference_run.prepare(args, train_control.RECIPE)
        trainer = train_control.make_trainer(ready, args.seed, args.output_dir)
        with torch.no_grad():
            for name, weight in trainer.model.named_parameters():
                if "lora_A.default" in name:
                    weight.fill_(float("nan"))
        trainer.train()
        raise AssertionError("the run went on")

    output = tmp_path / "run"

    status = preference_run.attempt(_args(output), train)

    stopped = _read(output / preference_run.STOPPED)
    assert status == stopped["exit_status"] == 1
    assert stopped["kind"] == "failure"
    assert "the logged loss is nan" in stopped["reason"]
    assert len(_log(output)) == 1


def test_a_saved_weight_that_is_not_finite_is_a_failure(tmp_path: Path):
    """The saved adapter is read back, and one such value ends the run."""
    file = tmp_path / preference_run.ADAPTER_FILES[0]
    save_file({"a": torch.ones(2), "b": torch.tensor([0.5, -0.5])}, file)
    preference_run.check_weights(tmp_path)

    save_file({"a": torch.ones(2), "b": torch.tensor([0.5, torch.inf])}, file)
    with pytest.raises(preference_run.Failure, match="1 saved weights"):
        preference_run.check_weights(tmp_path)


def test_out_of_memory_halves_the_batch_and_fails_at_one_pair(tmp_path: Path):
    """Above 1 pair the attempt asks for the next batch; at 1 it fails.

    Every attempt's error is kept. Another error is a failure at once,
    whatever the batch. A failure keeps the log so far; an attempt that the
    next batch makes again leaves none behind.
    """
    logged = [{"loss": 0.69, "step": 1}]

    def out_of_memory(args: argparse.Namespace) -> dict[str, Any]:
        preference_run.write_log(args.output_dir, logged)
        raise torch.OutOfMemoryError("CUDA out of memory. Tried to allocate")

    def library(args: argparse.Namespace) -> dict[str, Any]:
        raise RuntimeError("CUDA error: CUBLAS_STATUS_ALLOC_FAILED")

    def broken(args: argparse.Namespace) -> dict[str, Any]:
        preference_run.write_log(args.output_dir, logged)
        raise ValueError("shapes do not match")

    output = tmp_path / "run"
    notes = output / preference_run.OUT_OF_MEMORY

    assert preference_run.attempt(_args(output, 4), out_of_memory) == 4
    assert not (output / preference_run.LOG).exists()
    assert preference_run.attempt(_args(output, 2), library) == 4
    assert not (output / preference_run.STOPPED).exists()
    assert preference_run.attempt(_args(output, 1), out_of_memory) == 1

    assert _log(output) == logged
    stopped = _read(output / preference_run.STOPPED)
    assert (stopped["kind"], stopped["reason"]) == (
        "failure",
        "out of memory at 1 pair per device",
    )
    assert [
        json.loads(line)["batch_size"]
        for line in notes.read_text("utf-8").splitlines()
    ] == [4, 2, 1]
    other = tmp_path / "other"
    assert preference_run.attempt(_args(other, 4), broken) == 1
    failure = _read(other / preference_run.STOPPED)
    assert failure["kind"] == "failure"
    assert "ValueError: shapes do not match" in failure["reason"]
    assert _log(other) == logged
    assert [
        batch * preference_run.at_batch(batch)["gradient_accumulation"]
        for batch in preference_run.BATCHES
    ] == [preference_run.EFFECTIVE_BATCH] * 3


def test_each_batch_is_tried_in_a_process_of_its_own(tmp_path: Path):
    """The batches follow in turn until one does not run out of memory.

    An attempt that crashes is a failure of the run, recorded for it. One
    that is killed from outside leaves no record, so the run starts again.
    """
    output = tmp_path / "run"
    script = _fake_arm(tmp_path, {"4": 4, "2": 4})
    assert preference_run.halve([sys.executable, str(script)], output) == 0
    assert _calls(tmp_path) == ["4", "2", "1"]

    script = _fake_arm(tmp_path, {"4": preference_run.EXIT_DEFECT})
    assert preference_run.halve([sys.executable, str(script)], output) == 3
    assert _calls(tmp_path) == ["4"]

    script = _fake_arm(tmp_path, {"4": -signal.SIGKILL})
    killed = preference_run.halve([sys.executable, str(script)], output)
    assert killed == -signal.SIGKILL and not output.exists()

    script = _fake_arm(tmp_path, {"4": 4, "2": -signal.SIGSEGV})
    assert preference_run.halve([sys.executable, str(script)], output) == 1
    assert _calls(tmp_path) == ["4", "2"]
    stopped = _read(output / preference_run.STOPPED)
    assert (stopped["kind"], stopped["exit_status"]) == ("failure", 1)
    assert "at 2 pairs per device died of SIGSEGV" in stopped["reason"]
    assert preference_run.claim(output) == 1


def test_a_start_leaves_a_settled_run_and_restarts_a_partial_one(
    tmp_path: Path,
):
    """A finished or stopped run is not run again; a cut-off one is."""

    def unused(args: argparse.Namespace) -> dict[str, Any]:
        raise AssertionError("the batches run in processes of their own")

    def start(output: Path) -> int:
        argv = ["--seed", str(_SEED), "--adapter", str(tmp_path)]
        argv += ["--output-dir", str(output)]
        return preference_run.main(str(script), "an arm", unused, argv)

    script = _fake_arm(tmp_path, {})
    finished, stopped, partial = (tmp_path / name for name in "fsp")
    for run in (finished, stopped, partial):
        run.mkdir()
    (finished / preference_run.MANIFEST).write_text("{}", encoding="utf-8")
    (stopped / preference_run.STOPPED).write_text(
        json.dumps({"kind": "pipeline defect", "exit_status": 3}),
        encoding="utf-8",
    )
    (partial / preference_run.LOG).write_text("{}\n", encoding="utf-8")
    (partial / preference_run.OUT_OF_MEMORY).write_text(
        "{}\n", encoding="utf-8"
    )

    assert (start(finished), start(stopped)) == (0, 3)
    assert _calls(tmp_path) == []
    assert start(partial) == 0
    assert _calls(tmp_path) == ["4"]
    assert not partial.exists()
    assert (finished / preference_run.MANIFEST).exists()


def test_a_rehearsal_is_two_steps_of_the_run_and_says_so(tmp_path: Path):
    """A rehearsal takes the run's path and ends after its second step.

    The reference check has run by then, and the manifest says what the
    record is, so that it cannot pass for a run's. The first step is the
    schedule's warmup, at a rate of 0, and the second is at the peak.
    """
    output = tmp_path / "run"

    status = preference_run.attempt(
        _args(output, rehearsal=True), train_dpo.train
    )

    manifest = _read(output / preference_run.MANIFEST)
    first, second = (entry for entry in _log(output) if "loss" in entry)
    assert status == 0 and manifest["rehearsal"] is True
    assert manifest["steps"] == preference_run.REHEARSAL_STEPS == 2
    assert manifest["recipe"]["max_steps"] == 2
    assert (first["step"], second["step"]) == (1, 2)
    assert first["learning_rate"] == 0
    assert second["learning_rate"] == manifest["recipe"]["learning_rate"]
    assert all(
        abs(first[name]) <= preference_run.REWARD_TOLERANCE
        for name in preference_run.REWARDS
    )
    assert set(manifest["adapter"]) == set(preference_run.ADAPTER_FILES)


def test_a_rehearsal_writes_where_no_run_does_and_starts_over(tmp_path: Path):
    """A rehearsal's directory is under ``rehearsal``; a run's never is.

    An earlier rehearsal there is removed and made again, finished or not.
    A command that mixes the two is refused and removes nothing.
    """

    def unused(args: argparse.Namespace) -> dict[str, Any]:
        raise AssertionError("the batches run in processes of their own")

    def start(output: Path, *flags: str) -> int:
        argv = ["--seed", str(_SEED), "--adapter", str(tmp_path)]
        argv += ["--output-dir", str(output), *flags]
        return preference_run.main(str(script), "an arm", unused, argv)

    script = _fake_arm(tmp_path, {})
    rehearsal = tmp_path / preference_run.REHEARSAL / "dpo"
    run = tmp_path / "dpo"
    for directory in (rehearsal, run):
        directory.mkdir(parents=True)
        (directory / preference_run.MANIFEST).write_text("{}", encoding="utf-8")

    assert start(rehearsal, "--rehearsal") == 0
    assert _calls(tmp_path) == ["4r"]
    assert not rehearsal.exists()
    with pytest.raises(SystemExit):
        start(run, "--rehearsal")
    with pytest.raises(SystemExit):
        start(rehearsal)
    assert _calls(tmp_path) == ["4r"]
    assert (run / preference_run.MANIFEST).exists()


def test_a_command_that_cannot_start_is_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Without CUDA or the seed's published adapter, nothing is written.

    Neither is a stop of a run, so no record is left for a later start to
    honour, whether the adapter's files are missing or are not the ones
    published for the seed.
    """
    start, output = tmp_path / "start", tmp_path / "run"
    argv = ["--seed", str(_SEED), "--adapter", str(start), "--batch-size", "4"]
    argv += ["--output-dir", str(output)]
    with pytest.raises(SystemExit, match="needs CUDA"):
        train_dpo.main(argv)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    with pytest.raises(SystemExit, match="is not the published"):
        train_control.main(argv)
    start.mkdir()
    for name in preference_run.ADAPTER_FILES:
        (start / name).write_bytes(b"{}")
    with pytest.raises(SystemExit, match="is not the published"):
        train_dpo.main(argv)
    assert not output.exists()


def _dropout(model: torch.nn.Module) -> set[float]:
    """The rate of every dropout module in the model."""
    return {
        module.p
        for module in model.modules()
        if isinstance(module, torch.nn.Dropout)
    }


def test_both_arms_train_with_dropout_off(tmp_path: Path):
    """The start adapter's dropout of 0.05 is zeroed before a step, in both.

    DPO's reference, a copy of the start, has none left either.
    """
    for make, recipe in (
        (train_dpo.make_trainer, train_dpo.RECIPE),
        (train_control.make_trainer, train_control.RECIPE),
    ):
        ready = preference_run.prepare(_args(tmp_path), recipe)
        assert 0.05 in _dropout(ready.model)

        trainer = make(ready, _SEED, tmp_path)

        assert _dropout(trainer.model) == {0.0}


def test_a_reference_kept_elsewhere_stops_the_dpo_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Without TRL's copy of the start under its name, nothing is trained."""
    monkeypatch.setattr(train_dpo, "REFERENCE", "reference")
    ready = preference_run.prepare(_args(tmp_path), train_dpo.RECIPE)

    with pytest.raises(preference_run.Defect, match="no copy of the start"):
        train_dpo.make_trainer(ready, _SEED, tmp_path)


def test_the_arms_differ_in_the_learning_rate_alone(tmp_path: Path):
    """Every training argument but one is the same in both arms.

    The values are the registered table's, and each arm's own settings are
    the ones it names.
    """
    batch = preference_run.at_batch(preference_run.BATCHES[0])
    dpo = train_dpo.dpo_config(
        {**train_dpo.RECIPE, **batch}, _SEED, tmp_path, smoke=True
    )
    control = train_control.control_config(
        {**train_control.RECIPE, **batch}, _SEED, tmp_path, smoke=True
    )

    differing = {
        field.name
        for field in dataclasses.fields(TrainingArguments)
        if getattr(dpo, field.name) != getattr(control, field.name)
    }
    assert differing == {"learning_rate"}
    assert (dpo.learning_rate, control.learning_rate) == (5e-5, 2e-4)
    assert (dpo.beta, dpo.loss_type, dpo.disable_dropout) == (
        0.1,
        ["sigmoid"],
        True,
    )
    assert dpo.max_length is None and control.max_length is None
    assert (control.packing, control.completion_only_loss) == (False, True)
    assert (dpo.num_train_epochs, dpo.max_steps) == (3, -1)
    assert dpo.per_device_train_batch_size == 4
    assert dpo.gradient_accumulation_steps == 4
    assert (dpo.lr_scheduler_type, dpo.warmup_steps) == ("cosine", 0.03)
    assert (dpo.optim, dpo.weight_decay, dpo.max_grad_norm) == (
        "adamw_torch",
        0.0,
        0.3,
    )
    assert (dpo.seed, dpo.data_seed) == (_SEED, _SEED)
    assert (dpo.logging_first_step, dpo.logging_steps) == (True, 5)
    assert dpo.save_strategy == "no"
    assert not dpo.logging_nan_inf_filter


def _order(
    make: Callable[[preference_run.Ready, int, Path], Any],
    recipe: dict[str, Any],
    sides: int,
    batch: int,
    rows: int,
    output: Path,
) -> list[list[str]]:
    """The pairs two epochs of an arm's batches hold, in order.

    A DPO batch has two sides, every chosen sequence and then every
    rejected one; the control's has the chosen side alone.
    """
    ready = preference_run.prepare(_args(output), recipe)
    encoded = [
        preference_run.encode(ready.tokenizer, row)
        for row in ready.pairs.rows[:rows]
    ]
    ids = {
        tuple(row["prompt_ids"] + row["chosen_ids"]): row["id"]
        for row in encoded
    }
    trainer = make(
        ready._replace(
            encoded=encoded,
            recipe={**ready.recipe, **preference_run.at_batch(batch)},
        ),
        _SEED,
        output,
    )
    loader = trainer.get_train_dataloader()
    epochs: list[list[str]] = []
    for _ in range(2):
        epochs.append([])
        for fed in loader:
            chosen = len(fed["input_ids"]) // sides
            for tokens, kept in zip(
                fed["input_ids"][:chosen], fed["attention_mask"][:chosen]
            ):
                epochs[-1].append(ids[tuple(tokens[kept.bool()].tolist())])
    return epochs


def test_both_arms_see_the_pairs_in_one_order_at_every_batch(tmp_path: Path):
    """An optimizer step holds the same pairs in both arms, halved or not."""
    rows = 23
    orders = [
        _order(make, recipe, sides, batch, rows, tmp_path)
        for make, recipe, sides in (
            (train_dpo.make_trainer, train_dpo.RECIPE, 2),
            (train_control.make_trainer, train_control.RECIPE, 1),
        )
        for batch in preference_run.BATCHES
    ]

    first, second = orders[0]
    assert all(order == orders[0] for order in orders)
    assert len(set(first)) == rows and sorted(first) == sorted(second)
    assert first != second
    assert first != [row.id for row in pair_rows.load(_SEED).rows[:rows]]
