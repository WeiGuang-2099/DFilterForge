"""What the two preference trainers share: a run, its stops and its record.

``docs/decisions/preference-stage.md`` (Training) registers the rules.
``train_dpo.py`` and ``train_control.py`` each start from one seed's SFT
adapter and train on that seed's pairs. Everything that has to be the same
in both arms is here: the pairs' tokens, the start, the checks on the log
and on the saved weights, the out-of-memory rule and the run manifest.

A run directory is in one of three states. ``run_manifest.json``, written
last, marks a finished run, and a start there does nothing. ``stopped.json``
marks a run that a registered check or an error ended, with its kind, a
pipeline defect or a failure: nothing starts there again until someone
removes the directory, so no run is repeated unseen. Any other directory is
a run the platform stopped from outside; the next start removes it and
begins again. A command that refuses to start (no CUDA, a start adapter or
pairs other than the committed ones, a directory in use) is not a run and
writes nothing.

Out of memory: each attempt is a process of its own, first with 4 pairs per
device and 4 accumulation steps, then 2 and 8, then 1 and 16. An attempt
that runs out of CUDA memory adds a line to ``out_of_memory.jsonl`` and
exits 4; at 1 pair per device it is a failure instead. An attempt that dies
of a crash signal wrote no record, so the failure is recorded for it.

A rehearsal (``--rehearsal``) is a run's path on the GPU for two optimizer
steps: the same start, pairs, recipe, checks and record. It is none of the
six runs. It writes under a directory named ``rehearsal``, where no run
writes, and starts over each time, since nothing reads what it leaves but a
person.

Exit status: 0 for a finished run, 3 for a pipeline defect (the length check
or the reference check), 4 for out of memory above 1 pair per device, and 1
for a failure: a value that is not finite, out of memory at 1 pair per
device, or any other error. A command that refuses to start exits 1 too, or
2 for a command line it cannot read, and only a stop leaves ``stopped.json``.
A run cut off from outside ends with whatever status the signal gives it.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import traceback
from typing import Any, NamedTuple

import pair_rows
from peft import get_peft_model
from peft import LoraConfig
from peft import PeftModel
from safetensors.torch import load_file
import torch
import train_sft
from transformers import PreTrainedTokenizerBase
from transformers import set_seed
from transformers import Trainer
from transformers import TrainerCallback
from transformers import TrainerControl
from transformers import TrainerState
from transformers import TrainingArguments
from transformers.trainer_utils import TrainOutput

# Pairs per optimizer step, whatever the batch per device.
EFFECTIVE_BATCH = 16
# Pairs per device, in the order the out-of-memory rule tries them.
BATCHES = (4, 2, 1)
# The smoke: SFT's, but by epochs and with accumulation, as a real run. A
# pair's two sequences and the tiny model's full vocabulary fit the compose
# service's memory only one pair at a time.
SMOKE: dict[str, Any] = {
    **train_sft.SMOKE,
    "max_steps": -1,
    "batch_size": 1,
    "gradient_accumulation": 2,
    "rows": 5,
}
# A rehearsal's optimizer steps: the first has the schedule's warmup rate of
# 0, the second its peak. Its output directory's parent has this name.
REHEARSAL_STEPS = 2
REHEARSAL = "rehearsal"
# The first logged rewards may be this far from 0.
REWARD_TOLERANCE = 0.001
REWARDS = ("rewards/chosen", "rewards/rejected")
EXIT_DEFECT = 3
EXIT_OUT_OF_MEMORY = 4
# The signals a process dies of by a fault of its own. A platform that stops
# a run from outside sends none of them.
CRASHES = (
    signal.SIGABRT,
    signal.SIGBUS,
    signal.SIGFPE,
    signal.SIGILL,
    signal.SIGSEGV,
)
# How a CUDA library other than PyTorch says that it could not allocate.
ALLOCATION_FAILURES = (
    "out of memory",
    "CUBLAS_STATUS_ALLOC_FAILED",
    "CUDNN_STATUS_ALLOC_FAILED",
)
MANIFEST = "run_manifest.json"
STOPPED = "stopped.json"
OUT_OF_MEMORY = "out_of_memory.jsonl"
LOG = "log.jsonl"
# The adapter's files whose digests are recorded.
ADAPTER_FILES = ("adapter_model.safetensors", "adapter_config.json")
# The code a run's manifest records the digests of, beside the arm's script.
CODE = ("pair_rows.py", "preference_run.py", "train_sft.py")


class Stop(Exception):
    """A run ended by a registered check: its kind and exit status."""

    kind = "failure"
    status = 1


class Failure(Stop):
    """A value that is not finite, out of memory at 1 pair, or an error."""


class Defect(Stop):
    """The length check or the reference check: a defect, not a result."""

    kind = "pipeline defect"
    status = EXIT_DEFECT


class Ready(NamedTuple):
    """One attempt's inputs.

    Attributes:
        smoke: Whether this is the CPU smoke.
        recipe: The arm's recipe with the batch this attempt runs at.
        tokenizer: The Qwen3-1.7B tokenizer.
        pairs: The seed's pairs, as committed.
        encoded: :func:`encode` of each pair this attempt trains on.
        start: The start adapter's digests; None in the smoke.
        model: The base model with the start adapter, trainable.
    """

    smoke: bool
    recipe: dict[str, Any]
    tokenizer: PreTrainedTokenizerBase
    pairs: pair_rows.Pairs
    encoded: list[dict[str, Any]]
    start: dict[str, str] | None
    model: PeftModel


def encode(
    tokenizer: PreTrainedTokenizerBase, row: pair_rows.Row
) -> dict[str, Any]:
    """The pair as text and as tokens: the prompt, each answer and the stop.

    The text is the rendered prompt and the two answers as sampled; each
    answer's tokens end with the stop token, as SFT's targets do.

    Raises:
        Defect: If the prompt does not render to the tokens the sampler read.
    """
    prompt = train_sft.render_prompt(tokenizer, row.messages)
    prompt_ids = tokenizer(prompt, add_special_tokens=False)["input_ids"]
    if pair_rows.prompt_digest(prompt_ids) != row.prompt_sha256:
        raise Defect(f"{row.id}: the prompt is not the one the sampler read")
    stop = tokenizer.convert_tokens_to_ids(train_sft.STOP)
    chosen, rejected = (
        tokenizer(answer, add_special_tokens=False)["input_ids"] + [stop]
        for answer in (row.chosen, row.rejected)
    )
    return {
        "id": row.id,
        "prompt": prompt,
        "chosen": row.chosen,
        "rejected": row.rejected,
        "prompt_ids": prompt_ids,
        "chosen_ids": chosen,
        "rejected_ids": rejected,
    }


def published_start(adapter: Path, seed: int) -> dict[str, str]:
    """The digests of the start adapter's files, by name.

    Raises:
        SystemExit: If a file is missing or is not the seed's published SFT
            adapter's.
    """
    results = pair_rows.ROOT / "docs" / "results" / "sft-v1"
    listed = (results / "adapters.sha256").read_text("utf-8")
    published = {
        path: digest for digest, path in map(str.split, listed.splitlines())
    }
    found: dict[str, str] = {}
    for file in ADAPTER_FILES:
        name = f"sft-v1-s{seed}/adapter/{file}"
        path = adapter / file
        if not path.is_file() or _sha256(path) != published.get(name):
            raise SystemExit(f"{path} is not the published {name}")
        found[file] = published[name]
    return found


def smoke_adapter(directory: Path) -> Path:
    """Saves an adapter of SFT's shape for the tiny model; returns its path.

    A new adapter's B matrices are zero, so it would equal the base model and
    a reference taken from the wrong one would go unseen. They are drawn at
    random here, as a trained adapter's are not zero.
    """
    recipe = train_sft.RECIPE
    model = get_peft_model(
        train_sft.load_model(smoke=True),
        LoraConfig(
            r=recipe["lora_r"],
            lora_alpha=recipe["lora_alpha"],
            lora_dropout=recipe["lora_dropout"],
            target_modules=recipe["lora_targets"],
            task_type="CAUSAL_LM",
        ),
    )
    with torch.no_grad():
        for name, weight in model.named_parameters():
            if "lora_B" in name:
                weight.normal_(std=0.05)
    model.save_pretrained(str(directory))
    return directory


def load_start(smoke: bool, adapter: Path) -> PeftModel:
    """SFT's base model with one adapter loaded as ``default``, trainable."""
    return PeftModel.from_pretrained(
        train_sft.load_model(smoke), str(adapter), is_trainable=True
    )


def at_batch(batch: int) -> dict[str, int]:
    """The recipe's two batch fields with this many pairs per device.

    Halving the batch doubles the accumulation, so an optimizer step still
    sees EFFECTIVE_BATCH pairs and the steps stay the same.
    """
    return {
        "batch_size": batch,
        "gradient_accumulation": EFFECTIVE_BATCH // batch,
    }


def prepare(args: argparse.Namespace, recipe: dict[str, Any]) -> Ready:
    """Seeds the run, encodes the seed's pairs and loads its start.

    Raises:
        SystemExit: If the run cannot start: no CUDA, pairs or prompts other
            than the committed ones, or a start adapter that is not the
            published one.
        Defect: If a pair's prompt is not the one the sampler read.
    """
    smoke = bool(args.cpu_smoke)
    if not smoke and not torch.cuda.is_available():
        raise SystemExit("the QLoRA run needs CUDA; use --cpu-smoke on CPU")
    recipe = {**recipe, **(SMOKE if smoke else at_batch(args.batch_size))}
    if args.rehearsal:
        recipe["max_steps"] = REHEARSAL_STEPS
    set_seed(args.seed)
    pairs = pair_rows.load(args.seed)
    start = None if smoke else published_start(args.adapter, args.seed)
    tokenizer = train_sft.load_tokenizer()
    encoded = [encode(tokenizer, row) for row in pairs.rows[: recipe["rows"]]]
    if smoke:
        with tempfile.TemporaryDirectory() as scratch:
            model = load_start(smoke, smoke_adapter(Path(scratch)))
    else:
        model = load_start(smoke, args.adapter)
    return Ready(smoke, recipe, tokenizer, pairs, encoded, start, model)


class Guard(TrainerCallback):
    """Ends a run at a registered check on what the trainer logs.

    A loss or gradient norm that is not finite is a failure. In DPO the
    first logged rewards are taken before any update, against a reference
    that is a copy of the start, so they must be 0: a reward further off
    than the tolerance, or a first log without the rewards, is a pipeline
    defect. The log so far is written at every logged step, so a run that
    a check or an error ends keeps it.

    Attributes:
        reference: Whether the first log must hold rewards of 0, as DPO's.
    """

    def __init__(self, reference: bool) -> None:
        self.reference = reference
        self._logged = False

    def on_log(  # pylint: disable=unused-argument
        self,
        args: TrainingArguments,
        state: TrainerState,
        control: TrainerControl,
        logs: dict[str, float] | None = None,
        **kwargs: Any,
    ) -> None:
        """Checks one logged step.

        Raises:
            Failure: If a loss or a gradient norm is not finite.
            Defect: If the first logged rewards are not 0.
        """
        logs = logs or {}
        step = state.global_step
        write_log(Path(args.output_dir), state.log_history)
        stop: Stop | None = None
        for name in ("loss", "grad_norm", "train_loss"):
            if stop is None and not math.isfinite(logs.get(name, 0.0)):
                stop = Failure(
                    f"step {step}: the logged {name} is {logs[name]}"
                )
        if self.reference and not self._logged and stop is None:
            rewards = {name: logs.get(name) for name in REWARDS}
            if not all(
                value is not None and abs(value) <= REWARD_TOLERANCE
                for value in rewards.values()
            ):
                stop = Defect(
                    f"step {step}: the first logged rewards are {rewards},"
                    " where the reference is the start and both must be 0"
                )
        self._logged = True
        if stop is not None:
            raise stop


def write_log(output: Path, history: Sequence[dict[str, Any]]) -> None:
    """Writes what the trainer logged, one step per line."""
    output.mkdir(parents=True, exist_ok=True)
    with (output / LOG).open("w", encoding="utf-8") as log:
        log.writelines(json.dumps(entry) + "\n" for entry in history)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_weights(adapter: Path) -> None:
    """Stops if a saved adapter weight is not finite.

    Raises:
        Failure: If one is NaN or infinite.
    """
    weights = load_file(adapter / ADAPTER_FILES[0])
    unsound = sorted(
        name
        for name, weight in weights.items()
        if not torch.isfinite(weight.float()).all()
    )
    if unsound:
        raise Failure(
            f"{len(unsound)} saved weights are not finite, {unsound[0]} first"
        )


def finish(
    arm: str,
    script: str,
    args: argparse.Namespace,
    ready: Ready,
    trainer: Trainer,
    result: TrainOutput,
) -> dict[str, Any]:
    """Saves the trained adapter and the log; returns the run manifest.

    Args:
        arm: ``dpo`` or ``control``.
        script: The arm's script, whose digest the manifest records.
        args: The command line.
        ready: The attempt's inputs.
        trainer: The trainer after its last step, holding one adapter.
        result: What its ``train`` returned.

    Raises:
        Failure: If a saved weight is not finite.
    """
    output: Path = args.output_dir
    adapter = output / "adapter"
    trainer.save_model(str(adapter))
    history = trainer.state.log_history
    write_log(output, history)
    check_weights(adapter)
    notes = output / OUT_OF_MEMORY
    encoded = ready.encoded
    model = train_sft.SMOKE_MODEL if ready.smoke else train_sft.MODEL
    code = [Path(script), *(Path(__file__).with_name(name) for name in CODE)]
    return {
        "schema_version": "preference-run/1.0",
        "arm": arm,
        "mode": "cpu-smoke" if ready.smoke else "qlora",
        "rehearsal": bool(args.rehearsal),
        "model": {"id": model[0], "revision": model[1]},
        "tokenizer": {"id": train_sft.MODEL[0], "revision": train_sft.MODEL[1]},
        "start": ready.start,
        "pairs": {
            "file": ready.pairs.file,
            "lines_sha256": ready.pairs.lines_sha256,
            "prompts_sha256": ready.pairs.prompts_sha256,
            "rows": len(encoded),
            "prompt_tokens": sum(len(row["prompt_ids"]) for row in encoded),
            "chosen_tokens": sum(len(row["chosen_ids"]) for row in encoded),
            "rejected_tokens": sum(len(row["rejected_ids"]) for row in encoded),
            "max_tokens": max(
                len(row["prompt_ids"])
                + max(len(row["chosen_ids"]), len(row["rejected_ids"]))
                for row in encoded
            ),
        },
        "seed": args.seed,
        "recipe": ready.recipe,
        "out_of_memory": (
            [json.loads(line) for line in notes.read_text("utf-8").splitlines()]
            if notes.exists()
            else []
        ),
        "checkpoint": "final step; no selection on dev or test",
        "steps": trainer.state.global_step,
        "epochs": trainer.state.epoch,
        "train_loss": result.training_loss,
        "loss_curve": [
            [entry["step"], entry["loss"]]
            for entry in history
            if "loss" in entry
        ],
        "runtime_seconds": round(result.metrics["train_runtime"], 1),
        "device": "cpu" if ready.smoke else torch.cuda.get_device_name(0),
        "image": os.environ.get("MODAL_IMAGE_ID"),
        "libraries": train_sft.versions(),
        "code": {path.name: _sha256(path) for path in code},
        "adapter": {name: _sha256(adapter / name) for name in ADAPTER_FILES},
    }


def _settle(output: Path, kind: str, reason: str, status: int) -> int:
    """Marks the run as stopped; returns its exit status."""
    output.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": "preference-stop/1.0",
        "kind": kind,
        "reason": reason,
        "exit_status": status,
    }
    (output / STOPPED).write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    print(f"stopped, {kind}: {reason}", file=sys.stderr, flush=True)
    return status


def out_of_memory(error: Exception) -> bool:
    """Whether CUDA ran out of memory.

    PyTorch's allocator raises its own error. cuBLAS, cuDNN and the driver
    allocate for themselves and fail with a RuntimeError that says so.
    """
    return isinstance(error, torch.OutOfMemoryError) or (
        isinstance(error, RuntimeError)
        and any(text in str(error) for text in ALLOCATION_FAILURES)
    )


def attempt(
    args: argparse.Namespace,
    train: Callable[[argparse.Namespace], dict[str, Any]],
) -> int:
    """Runs one attempt and settles its directory; returns the exit status.

    Raises:
        SystemExit: If the directory holds anything but out-of-memory notes,
            or the run cannot start (:func:`prepare`).
    """
    output: Path = args.output_dir
    if output.exists() and any(
        path.name != OUT_OF_MEMORY for path in output.iterdir()
    ):
        raise SystemExit(f"{output} is not empty")
    try:
        manifest = train(args)
    except Stop as stop:
        return _settle(output, stop.kind, str(stop), stop.status)
    except Exception as error:  # pylint: disable=broad-exception-caught
        # Any error but running out of memory is a failure, as registered.
        if not out_of_memory(error):
            return _settle(
                output, Failure.kind, traceback.format_exc(), Failure.status
            )
        output.mkdir(parents=True, exist_ok=True)
        note = {"batch_size": args.batch_size, "error": str(error)}
        with (output / OUT_OF_MEMORY).open("a", encoding="utf-8") as notes:
            notes.write(json.dumps(note) + "\n")
        if args.batch_size in BATCHES[:-1]:
            # The next attempt starts over and writes a log of its own.
            (output / LOG).unlink(missing_ok=True)
            print(f"out of memory: {note}", file=sys.stderr, flush=True)
            return EXIT_OUT_OF_MEMORY
        return _settle(
            output,
            Failure.kind,
            "out of memory at 1 pair per device",
            Failure.status,
        )
    (output / MANIFEST).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: manifest[k] for k in ("arm", "steps", "train_loss")}))
    return 0


def claim(output: Path) -> int | None:
    """Readies the directory for a run from scratch.

    Returns:
        None if the run may start, else the exit status of the run that is
        settled there: 0 for a finished one, its own for a stopped one.
    """
    if (output / MANIFEST).exists():
        print(f"nothing to do: {output} holds a finished run", flush=True)
        return 0
    if (output / STOPPED).exists():
        stopped = json.loads((output / STOPPED).read_text("utf-8"))
        print(
            f"{output} holds a stopped run, {stopped['kind']}; it starts"
            " again only once the directory is removed",
            file=sys.stderr,
            flush=True,
        )
        return stopped["exit_status"]
    if output.exists():
        shutil.rmtree(output)
    return None


def halve(command: Sequence[str], output: Path) -> int:
    """Attempts the run at each batch in turn, each in its own process.

    An attempt that dies of a crash signal is an error of the run, which
    could not record it: the failure is settled here. One killed from
    outside leaves no record, as registered.

    Args:
        command: The attempt's argv, without its batch size.
        output: The run directory.

    Returns:
        The exit status of the first attempt that did not run out of memory.
    """
    status = EXIT_OUT_OF_MEMORY
    for batch in BATCHES:
        status = subprocess.run(
            [*command, "--batch-size", str(batch)], check=False
        ).returncode
        if -status in CRASHES:
            reason = (
                f"the attempt at {batch} pairs per device died of"
                f" {signal.Signals(-status).name}"
            )
            return _settle(output, Failure.kind, reason, Failure.status)
        if status != EXIT_OUT_OF_MEMORY:
            break
    return status


def main(
    script: str,
    description: str,
    train: Callable[[argparse.Namespace], dict[str, Any]],
    argv: Sequence[str] | None = None,
) -> int:
    """Parses an arm's command line and runs it; returns the exit status.

    Args:
        script: The arm's script, which :func:`halve` starts once a batch.
        description: The first line of its help.
        train: Trains one attempt and returns its run manifest.
        argv: The command line, by default the process's.
    """
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--seed", type=int, choices=pair_rows.SEEDS, required=True
    )
    parser.add_argument(
        "--adapter", type=Path, help="the seed's SFT adapter, the start"
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--batch-size",
        type=int,
        choices=BATCHES,
        help="pairs per device for one attempt; by default each in turn,"
        " halving when CUDA runs out of memory",
    )
    parser.add_argument("--cpu-smoke", action="store_true")
    parser.add_argument(
        "--rehearsal",
        action="store_true",
        help=f"take {REHEARSAL_STEPS} optimizer steps and stop; the output"
        f" directory's parent must be named {REHEARSAL}",
    )
    args = parser.parse_args(argv)
    if args.cpu_smoke:
        return attempt(args, train)
    if args.adapter is None:
        parser.error("--adapter is required without --cpu-smoke")
    if args.rehearsal != (args.output_dir.parent.name == REHEARSAL):
        parser.error(
            f"a rehearsal, and nothing else, writes to a directory whose"
            f" parent is named {REHEARSAL}"
        )
    if args.batch_size is not None:
        return attempt(args, train)
    if args.rehearsal:
        # Nothing reads a rehearsal's output, so each one starts over.
        if args.output_dir.exists():
            shutil.rmtree(args.output_dir)
    else:
        settled = claim(args.output_dir)
        if settled is not None:
            return settled
    return halve([sys.executable, script, *argv], args.output_dir)
