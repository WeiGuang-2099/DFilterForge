"""Publish the six preference training runs' records, and check them.

``docs/decisions/preference-stage.md`` (Training) registers the recipe, what
ends a run and what a run records. The owner copies the six run directories
from the adapters volume into the ignored ``artifacts/`` tree, and
``--source`` names that copy. Each run's manifest and log go to
``docs/results/preference/training/<run>/`` as they are, with its
out-of-memory notes if it wrote any. Two files go beside the six folders:
``adapters.sha256``, the digests of each trained adapter's weights and
config, and ``unchanged.json``, how many entries of an adapter still hold the
value its SFT start holds, the A and the B matrices apart. The adapters
themselves stay in ``artifacts/``; ``--starts`` names the SFT ones there.

A run is finished once its manifest is written (the note's entry of
2026-12-27). A process that then dies of a fault of its own leaves a stop
record beside the manifest: the run is published as a finished one, with
both. A run that stopped as a failure is published as one, by its
``stopped.json`` and the log so far, and the stage's primary reading is then
reported not run. A pipeline defect is not a result. The six are published
together, and not while one of them is a defect, was cut off or has not run.
Nothing is written unless the records pass the check below, and a published
record is not written again.

``--check`` holds the committed records to the note without the adapters.
Each is its arm's and seed's, a run and no rehearsal or smoke. It trained on
the seed's committed pairs, from the seed's published SFT adapter, on that
adapter's base model and GPU, for the registered steps. The six ran on one
image, one set of libraries and one copy of each script. Both arms have the
Training table's recipe, so they differ in the loss and the learning rate
alone. DPO's first logged rewards are 0, and no logged loss or gradient norm
is a NaN or an infinity. A stop record beside a manifest is the one a process
leaves that died once the run had ended, and no other. The two files beside
the folders name the adapters the manifests record. Where this file and the
note differ, the note holds.

Exit 0 on success, 1 when a record is not what the note registers, 2 when
the source or the records cannot be read, may not be published or cannot be
written.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import gzip
import hashlib
import json
import math
import operator
from pathlib import Path
import shutil
import struct
import sys
from tempfile import TemporaryDirectory
from typing import Any, cast, Literal, NamedTuple, TypeGuard
import zlib

from dfilterforge.canonical import canonical_json
from dfilterforge.errors import DFilterForgeError

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "docs" / "results"
# The records' directory, under the results.
TRAINING = Path("preference") / "training"
SEEDS = (17, 42, 2026)
# Each arm, and what its runs' directories are named on the volume.
NAMES = {"dpo": "dpo-v1", "control": "ctl-v1"}
# What a run leaves in its directory (training/preference_run.py).
MANIFEST = "run_manifest.json"
STOPPED = "stopped.json"
OUT_OF_MEMORY = "out_of_memory.jsonl"
LOG = "log.jsonl"
# The adapter's files whose digests are recorded: its weights, its config.
ADAPTER_FILES = ("adapter_model.safetensors", "adapter_config.json")
WEIGHTS = ADAPTER_FILES[0]
# The code a manifest has the digests of, beside the arm's own script.
CODE = ("pair_rows.py", "preference_run.py", "train_sft.py")
SCRIPTS = {"dpo": "train_dpo.py", "control": "train_control.py"}
# What publishing writes beside the six runs' folders.
DIGESTS = "adapters.sha256"
UNCHANGED = "unchanged.json"
COUNTS = "preference-unchanged/1.0"
COMPARED = (
    "each entry of a run's saved adapter with the same entry of its SFT"
    " start, as stored, bit for bit"
)

# The fallback sampling's pairs (the note's entry of 2026-12-26). Three
# epochs of them at 16 pairs a step take 33, 27 and 36 optimizer steps.
PAIRS = {17: 173, 42: 138, 2026: 180}
EPOCHS = 3
EFFECTIVE_BATCH = 16
STEPS = {
    seed: EPOCHS * math.ceil(pairs / EFFECTIVE_BATCH)
    for seed, pairs in PAIRS.items()
}
# Pairs per device, in the order the out-of-memory rule tries them.
BATCHES = (4, 2, 1)
# The Training table's settings, as a run manifest's recipe names them.
RECIPE: dict[str, Any] = {
    "quantization": "nf4, double quant, bf16 compute",
    "lora_r": 16,
    "lora_alpha": 32,
    "lora_dropout": 0.0,
    "lora_targets": (
        "q_proj k_proj v_proj o_proj gate_proj up_proj down_proj".split()
    ),
    "epochs": EPOCHS,
    "max_steps": -1,
    "lr_scheduler": "cosine",
    "warmup": 0.03,
    "max_grad_norm": 0.3,
    "optim": "adamw_torch",
    "logging_steps": 5,
    "rows": None,
    "max_length": None,
}
# What the two arms' recipes differ in: the loss and the learning rate.
ARMS: dict[str, dict[str, Any]] = {
    "dpo": {"learning_rate": 5e-5, "loss": "sigmoid", "beta": 0.1},
    "control": {"learning_rate": 2e-4, "loss": "cross_entropy"},
}
# The libraries the Training table names.
LIBRARIES = {"transformers": "5.18.0", "trl": "1.14.1", "peft": "0.21.2"}
# DPO's first logged rewards may be this far from 0.
REWARDS = ("rewards/chosen", "rewards/rejected")
REWARD_TOLERANCE = 0.001
# What a log may hold no NaN and no infinity in.
FINITE = ("loss", "grad_norm", "train_loss")
# A stop record, and the kind of stop that is published.
STOP = "preference-stop/1.0"
FAILURE = "failure"
# The signals a process dies of by a fault of its own, and the reason the
# process that started it then writes into the stop record.
CRASHES = ("SIGABRT", "SIGBUS", "SIGFPE", "SIGILL", "SIGSEGV")
CRASH = "the attempt at {batch} pairs per device died of {signal}"
# The matrices a LoRA adapter holds, as its tensors' names have them.
PARTS = ("lora_A", "lora_B")
# The floating-point types an adapter is saved in, each with the unsigned
# type of its width, as which two entries' bits are compared.
_BITS: dict[str, Literal["Q", "I", "H"]] = {
    "F64": "Q",
    "F32": "I",
    "F16": "H",
    "BF16": "H",
}

Row = dict[str, Any]


class RunsError(DFilterForgeError):
    """A source or record that cannot be read, published or written."""


class Checked(NamedTuple):
    """What a check of the records found.

    Attributes:
        findings: What is not as registered, a line each.
        failed: The runs published as failures, after which the primary
            reading is reported not run.
        died: A line for each finished run whose process died once the run
            had ended.
    """

    findings: list[str]
    failed: list[str]
    died: list[str]


class Run(NamedTuple):
    """One of the six runs.

    Attributes:
        name: Its directory, on the volume and among the records.
        arm: ``dpo`` or ``control``.
        seed: The seed of the SFT adapter it starts from.
    """

    name: str
    arm: str
    seed: int


# Seed by seed, DPO before its control, as the session runs them.
RUNS = tuple(
    Run(f"{prefix}-s{seed}", arm, seed)
    for seed in SEEDS
    for arm, prefix in NAMES.items()
)


def _named(path: Path, parts: int = 2) -> str:
    """A file by its last folders and its name: each run holds one of a name."""
    return "/".join(path.parts[-parts:])


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise RunsError("unreadable", f"{_named(path)}: {error}") from error


def _record(path: Path) -> Row:
    """A file's JSON object."""
    try:
        record = json.loads(_read(path))
    except ValueError as error:
        raise RunsError("unreadable", f"{_named(path)}: {error}") from error
    if not isinstance(record, dict):
        raise RunsError("unreadable", f"{_named(path)} holds no JSON object")
    return cast(Row, record)


def _lines(path: Path) -> list[Row]:
    """A file's JSON objects, one a line."""
    try:
        rows = [json.loads(line) for line in _read(path).splitlines()]
    except ValueError as error:
        raise RunsError("unreadable", f"{_named(path)}: {error}") from error
    if not all(isinstance(row, dict) for row in rows):
        raise RunsError(
            "unreadable", f"{_named(path)}: a line is no JSON object"
        )
    return rows


def _listed(path: Path) -> dict[str, str]:
    """A digest list as sha256sum writes it: each file's digest by its path."""
    try:
        lines = _read(path).decode("utf-8").splitlines()
        return {name: digest for digest, name in map(str.split, lines)}
    except ValueError as error:
        raise RunsError("unreadable", f"{_named(path)}: {error}") from error


def _gunzip(path: Path) -> bytes:
    try:
        return gzip.decompress(_read(path))
    except (OSError, EOFError, zlib.error) as error:
        raise RunsError("unreadable", f"{_named(path)}: {error}") from error


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _show(value: object) -> str:
    """A JSON value as text, in which 1, 1.0 and true are three values."""
    return json.dumps(value, sort_keys=True)


def _row(value: object) -> Row:
    """The value if it is a JSON object, else an empty one."""
    return cast(Row, value) if isinstance(value, dict) else {}


def _at(record: object, *keys: str) -> Any:
    """A field of a record, or of one inside it; None where there is none."""
    for key in keys:
        record = _row(record).get(key)
    return record


def _differences(
    found: Mapping[str, object], registered: Mapping[str, object], what: str
) -> list[str]:
    """Names each field that is missing, added or not the registered one."""
    return [
        f"{what}{key} is {_show(found[key]) if key in found else 'missing'},"
        f" where {_show(registered[key]) if key in registered else 'nothing'}"
        " is registered"
        for key in sorted(found.keys() | registered.keys())
        if key not in found
        or key not in registered
        or _show(found[key]) != _show(registered[key])
    ]


class _Tensor(NamedTuple):
    """One tensor of a safetensors file: its type, shape and entries' bits."""

    dtype: str
    shape: list[int]
    bits: memoryview


def _tensors(path: Path) -> dict[str, _Tensor]:
    """A safetensors file's tensors by name.

    The file is eight bytes of little-endian header length, the header as
    JSON, then the data; a tensor's offsets count from where the data starts
    (the format's specification, github.com/huggingface/safetensors).

    Raises:
        RunsError: If the file is not one, or a tensor is not of a
            floating-point type or not of its shape.
    """
    data = _read(path)
    found: dict[str, _Tensor] = {}
    try:
        (size,) = struct.unpack_from("<Q", data)
        header = _row(json.loads(data[8 : 8 + size]))
        header.pop("__metadata__", None)
        values = memoryview(data)[8 + size :]
        for name, entry in header.items():
            dtype, shape = entry["dtype"], entry["shape"]
            begin, end = entry["data_offsets"]
            width = _BITS.get(dtype)
            if width is None:
                raise RunsError("other_adapter", f"{name} is stored as {dtype}")
            stored = values[begin:end]
            if len(stored) != math.prod(shape) * struct.calcsize(width):
                raise RunsError("other_adapter", f"{name} is not of its shape")
            found[name] = _Tensor(dtype, shape, stored.cast(width))
    except (struct.error, LookupError, TypeError, ValueError) as error:
        raise RunsError(
            "unreadable", f"{_named(path, 3)} is no safetensors file: {error!r}"
        ) from error
    return found


def unchanged(start: Path, adapter: Path) -> Row:
    """Counts the adapter's entries that still hold the start's value.

    An entry is compared as it is stored, bit for bit. On a 4-bit model the
    trained adapter is kept in bf16, where a step smaller than half the
    distance to the next value leaves a weight as it is (the note's entry of
    2026-12-26, a limit known before the runs).

    Args:
        start: The weights of the SFT adapter the run started from.
        adapter: The weights the run saved.

    Returns:
        The type the entries are stored in, and for the A matrices, the B
        matrices and both together how many entries there are and how many
        are unchanged.

    Raises:
        RunsError: If the two files do not hold the same LoRA matrices in
            one floating-point type.
    """
    before, after = _tensors(start), _tensors(adapter)
    stored = {tensor.dtype for tensor in after.values()}
    if before.keys() != after.keys():
        raise RunsError("other_adapter", "the two adapters name other tensors")
    if len(stored) != 1:
        raise RunsError("other_adapter", "the adapter is not of one type")
    counts = {part: {"entries": 0, "unchanged": 0} for part in PARTS}
    for name, tensor in after.items():
        was = before[name]
        part = next((part for part in PARTS if f".{part}." in name), None)
        if part is None or was[:2] != tensor[:2]:
            raise RunsError(
                "other_adapter",
                f"{name} is not a LoRA matrix of the start's type and shape",
            )
        counts[part]["entries"] += len(tensor.bits)
        counts[part]["unchanged"] += sum(
            map(operator.eq, tensor.bits, was.bits)
        )
    total = {
        key: sum(counts[part][key] for part in PARTS)
        for key in ("entries", "unchanged")
    }
    return {"dtype": stored.pop(), **counts, "total": total}


def _finished(folder: Path, name: str) -> bool:
    """Whether a run on the volume's copy finished; False for a failure.

    A manifest makes a finished run, also with a stop record beside it,
    which the check holds to the one such record a finished run may have.

    Raises:
        RunsError: If it has no record, or stopped as anything but a
            failure.
    """
    if (folder / MANIFEST).is_file():
        return True
    if not (folder / STOPPED).is_file():
        raise RunsError(
            "not_settled",
            f"{name} has no manifest and no stop record: the run was cut"
            " off or never started, and starts again from scratch",
        )
    kind = _record(folder / STOPPED).get("kind")
    if kind != FAILURE:
        raise RunsError(
            "not_a_result",
            f"{name} stopped as {_show(kind)}, which is not a result: the"
            " note names a correction, and the run is made again",
        )
    return False


def _digest_list(manifests: Mapping[str, Row]) -> bytes:
    """The adapters' digests as sha256sum lists them, by the volume's paths."""
    return "".join(
        f"{_at(manifest, 'adapter', file)}  {name}/adapter/{file}\n"
        for name, manifest in manifests.items()
        for file in ADAPTER_FILES
    ).encode("utf-8")


def _counted(run: Run, manifest: Row, adapter: Path, starts: Path) -> Row:
    """One finished run's count, on the files its manifest records.

    Raises:
        RunsError: If the adapter or its start is not the manifest's, or
            the two cannot be compared entry by entry.
    """
    start = starts / f"sft-v1-s{run.seed}" / "adapter" / WEIGHTS
    digests = {file: _sha256(_read(adapter / file)) for file in ADAPTER_FILES}
    began = _sha256(_read(start))
    if digests != manifest.get("adapter"):
        raise RunsError(
            "other_adapter",
            f"{run.name}: the adapter is not the one its manifest records",
        )
    if began != _at(manifest, "start", WEIGHTS):
        raise RunsError(
            "other_adapter",
            f"{run.name}: sft-v1-s{run.seed} is not the start its manifest"
            " records",
        )
    try:
        counts = unchanged(start, adapter / WEIGHTS)
    except RunsError as error:
        raise RunsError(error.code, f"{run.name}: {error}") from error
    return {
        "start_sha256": began,
        "adapter_sha256": digests[WEIGHTS],
        **counts,
    }


def collect(source: Path, starts: Path) -> dict[str, bytes]:
    """Reads the six runs from the copy of the volume.

    Args:
        source: The directory that holds the six run directories.
        starts: The directory that holds the SFT runs' directories, each
            with the adapter its seed's two runs started from.

    Returns:
        The records to publish, by path under the records' directory.

    Raises:
        RunsError: If a run has not ended as a finished run or a failure,
            if a finished run's log is missing, if an adapter or its start
            is not the file the run's manifest records, or if the two
            cannot be compared entry by entry.
    """
    files: dict[str, bytes] = {}
    manifests: dict[str, Row] = {}
    counted: dict[str, Row] = {}
    for run in RUNS:
        folder = source / run.name
        # A failure may have stopped before its first log; a finished run
        # has one, and its copy is refused here if it is missing. A finished
        # run has a stop record only if its process died afterwards.
        kept = [STOPPED]
        if _finished(folder, run.name):
            kept = [MANIFEST, LOG]
            manifests[run.name] = _record(folder / MANIFEST)
            counted[run.name] = _counted(
                run, manifests[run.name], folder / "adapter", starts
            )
        kept += [
            file
            for file in (STOPPED, LOG, OUT_OF_MEMORY)
            if file not in kept and (folder / file).is_file()
        ]
        files |= {f"{run.name}/{file}": _read(folder / file) for file in kept}
    document = {"schema_version": COUNTS, "compared": COMPARED, "runs": counted}
    files[DIGESTS] = _digest_list(manifests)
    files[UNCHANGED] = (canonical_json(document) + "\n").encode("utf-8")
    return files


def _registered(run: Run, results: Path) -> Row:
    """What the note and the committed files fix of one run's manifest.

    The pairs are the seed's of the fallback sampling, the start is the
    seed's published SFT adapter, and the base model, its tokenizer and the
    GPU are the ones that adapter was trained with.
    """
    sft = results / "sft-v1"
    published = _listed(sft / DIGESTS)
    trained = _record(sft / f"sft-v1-s{run.seed}" / MANIFEST)
    sampling = Path("preference") / "sampling-2" / f"s{run.seed}"
    pairs = sampling / "pairs.jsonl.gz"
    sampler = _record(results / sampling / "manifest.json")
    return {
        "schema_version": "preference-run/1.0",
        "arm": run.arm,
        "seed": run.seed,
        "mode": "qlora",
        "rehearsal": False,
        "steps": STEPS[run.seed],
        "epochs": float(EPOCHS),
        "pairs.file": f"docs/results/{pairs.as_posix()}",
        "pairs.lines_sha256": _sha256(_gunzip(results / pairs)),
        "pairs.prompts_sha256": _at(sampler, "run", "prompts_sha256"),
        "pairs.rows": PAIRS[run.seed],
        "start": {
            file: published.get(f"sft-v1-s{run.seed}/adapter/{file}")
            for file in ADAPTER_FILES
        },
        **{
            name: trained.get(name) for name in ("model", "tokenizer", "device")
        },
        **{f"libraries.{name}": version for name, version in LIBRARIES.items()},
    }


def _recipe(run: Run, manifest: Row) -> list[str]:
    """The recipe against the Training table, at the batch the run ended on.

    Halving the batch doubles the accumulation and changes no step, so every
    batch of the out-of-memory rule is the registered recipe.
    """
    recipe = _row(manifest.get("recipe"))
    batches = {_show(batch): batch for batch in BATCHES}
    batch = batches.get(_show(recipe.get("batch_size")), BATCHES[0])
    registered = (
        RECIPE
        | ARMS[run.arm]
        | {
            "batch_size": batch,
            "gradient_accumulation": EFFECTIVE_BATCH // batch,
        }
    )
    return _differences(recipe, registered, "the recipe's ")


def _finite(value: object) -> TypeGuard[float]:
    """Whether a logged value is a number a float holds, and no NaN."""
    try:
        return isinstance(value, (int, float)) and math.isfinite(value)
    except OverflowError:
        # A whole number of more digits than a float's range has.
        return False


def _logged(run: Run, manifest: Row, log: Sequence[Row]) -> list[str]:
    """The log against the registered logging and the two checks on it.

    The manifest's loss curve and average loss tie the log to its run.
    """
    every: int = RECIPE["logging_steps"]
    steps = [1, *range(every, STEPS[run.seed] + 1, every)]
    losses = [entry for entry in log if "loss" in entry]
    findings: list[str] = []
    if [entry.get("step") for entry in losses] != steps:
        findings.append(
            f"the log's steps are not the first and then every {every}th of"
            f" {STEPS[run.seed]}"
        )
    curve = [[entry.get("step"), entry["loss"]] for entry in losses]
    summary = log[-1] if log else {}
    if _show([curve, summary.get("train_loss")]) != _show(
        [manifest.get("loss_curve"), manifest.get("train_loss")]
    ):
        findings.append("the log is not the one the manifest's losses are from")
    unsound = [
        f"{name} at step {entry.get('step')}"
        for entry in log
        for name in FINITE
        if name in entry and not _finite(entry[name])
    ]
    if unsound:
        findings.append(
            f"the log's {unsound[0]} is not finite, which makes the run a"
            " failure"
        )
    first = losses[0] if losses else {}
    rewards = [first.get(name) for name in REWARDS]
    if run.arm == "dpo" and not all(
        _finite(reward) and abs(reward) <= REWARD_TOLERANCE
        for reward in rewards
    ):
        findings.append(
            f"the first logged rewards are {_show(rewards)}, where the"
            " reference is the start and both must be 0"
        )
    return findings


def _memory(manifest: Row, folder: Path) -> list[str]:
    """The out-of-memory notes against the batch the run ended on."""
    notes = manifest.get("out_of_memory")
    batch = _at(manifest, "recipe", "batch_size")
    tried = [
        _at(note, "batch_size")
        for note in cast(list[object], notes if isinstance(notes, list) else [])
    ]
    kept = folder / OUT_OF_MEMORY
    findings: list[str] = []
    if batch not in BATCHES or tried != [b for b in BATCHES if b > batch]:
        findings.append(
            f"it ran out of memory at {_show(tried)} and trained at"
            f" {_show(batch)} pairs per device, where the batch halves from"
            f" {BATCHES[0]}"
        )
    if (_lines(kept) if kept.is_file() else []) != notes:
        findings.append(f"{OUT_OF_MEMORY} is not the manifest's notes")
    return findings


def _strays(folder: Path, record: Sequence[str]) -> list[str]:
    """Names what a folder holds beside its record, an adapter included."""
    return [
        f"{path.name} is no part of the record"
        for path in sorted(folder.iterdir())
        if path.name not in record
    ]


def _run(run: Run, folder: Path, manifest: Row, results: Path) -> list[str]:
    """One finished run's manifest, log and folder against the note."""
    registered = _registered(run, results)
    found = {field: _at(manifest, *field.split(".")) for field in registered}
    return [
        f"{run.name}: {finding}"
        for finding in (
            *_differences(found, registered, ""),
            *_recipe(run, manifest),
            *_logged(run, manifest, _lines(folder / LOG)),
            *_memory(manifest, folder),
            *_strays(folder, (MANIFEST, LOG, OUT_OF_MEMORY, STOPPED)),
        )
    ]


def _after(
    run: Run, folder: Path, manifest: Row
) -> tuple[list[str], list[str]]:
    """A finished run's stop record, which it has if its process then died.

    The process that starts an attempt writes one when the attempt dies of
    a fault of its own, also once the attempt has written the manifest. The
    run is finished all the same (the note's entry of 2026-12-27), and no
    other stop record has a place beside a manifest.

    Returns:
        What is not as registered, and what the record says of the run.
    """
    if not (folder / STOPPED).is_file():
        return [], []
    stopped = _show(_record(folder / STOPPED))
    batch = _at(manifest, "recipe", "batch_size")
    for signal in CRASHES:
        left = {
            "schema_version": STOP,
            "kind": FAILURE,
            "reason": CRASH.format(batch=batch, signal=signal),
            "exit_status": 1,
        }
        if stopped == _show(left):
            return [], [
                f"{run.name} finished, and its process then died of"
                f" {signal}: the stop record is published beside the"
                " manifest"
            ]
    return [
        f"{run.name}: {STOPPED} is beside a manifest, where only the record"
        " of a process that died of a fault of its own at the run's"
        f" {_show(batch)} pairs per device may be"
    ], []


def _stop(run: Run, folder: Path) -> list[str]:
    """A stopped run's record: only a failure is published."""
    stopped = _record(folder / STOPPED)
    findings = _strays(folder, (STOPPED, LOG, OUT_OF_MEMORY))
    if (stopped.get("schema_version"), stopped.get("kind")) != (STOP, FAILURE):
        findings.append(
            f"it stopped as {_show(stopped.get('kind'))}; only a failure is"
            " published, and a pipeline defect is no result"
        )
    return [f"{run.name}: {finding}" for finding in findings]


def _shared(manifests: Mapping[str, Row]) -> list[str]:
    """What the runs must share: the image, the libraries and the scripts."""
    found: dict[str, set[str]] = {}
    findings: list[str] = []
    for run in RUNS:
        if run.name not in manifests:
            continue
        manifest = manifests[run.name]
        code = _row(manifest.get("code"))
        if code.keys() != {SCRIPTS[run.arm], *CODE}:
            findings.append(
                f"{run.name}: the code is {_show(sorted(code))}, where the"
                " arm's script and the three it shares are recorded"
            )
        if not manifest.get("image"):
            findings.append(f"{run.name}: no image is recorded")
        found.setdefault("images", set()).add(_show(manifest.get("image")))
        found.setdefault("sets of libraries", set()).add(
            _show(manifest.get("libraries"))
        )
        for file, digest in code.items():
            found.setdefault(f"copies of {file}", set()).add(_show(digest))
    return findings + [
        f"the runs record {len(values)} {what}, where they share one"
        for what, values in sorted(found.items())
        if len(values) != 1
    ]


def _arms(manifests: Mapping[str, Row]) -> list[str]:
    """The two arms of a seed train on the same pairs' tokens."""
    return [
        f"seed {seed}: the two arms record other pairs or tokens"
        for seed in SEEDS
        if len(
            {
                _show(manifests[run.name].get("pairs"))
                for run in RUNS
                if run.seed == seed and run.name in manifests
            }
        )
        > 1
    ]


def _whole(number: object) -> bool:
    """Whether a JSON value is a count: 0 or more, and no true or 1.0."""
    return (
        isinstance(number, int) and not isinstance(number, bool) and number >= 0
    )


def _adds_up(count: Row) -> bool:
    """Whether a run's counts are whole numbers and the total is their sum."""
    rows = [_row(count.get(part)) for part in (*PARTS, "total")]
    pairs = [(row.get("entries"), row.get("unchanged")) for row in rows]
    if not all(_whole(number) for pair in pairs for number in pair):
        return False
    *parts, total = cast(list[tuple[int, int]], pairs)
    return total == (
        sum(entries for entries, _ in parts),
        sum(kept for _, kept in parts),
    ) and all(kept <= entries for entries, kept in parts)


def _adapters(records: Path, manifests: Mapping[str, Row]) -> list[str]:
    """The digest list and the counts against the manifests' adapters."""
    findings: list[str] = []
    if _read(records / DIGESTS) != _digest_list(manifests):
        findings.append(
            f"{DIGESTS} does not list the adapters the manifests record"
        )
    counts = _record(records / UNCHANGED)
    counted = _row(counts.get("runs"))
    if (counts.get("schema_version"), counted.keys()) != (
        COUNTS,
        manifests.keys(),
    ):
        findings.append(f"{UNCHANGED} does not count each finished run")
    for name, manifest in manifests.items():
        count = _row(counted.get(name))
        on = (count.get("start_sha256"), count.get("adapter_sha256"))
        recorded = (
            _at(manifest, "start", WEIGHTS),
            _at(manifest, "adapter", WEIGHTS),
        )
        if name in counted and (on != recorded or not _adds_up(count)):
            findings.append(
                f"{UNCHANGED}: {name} is not counted on the adapter and the"
                " start its manifest records, or its counts do not add up"
            )
    return findings


def check(records: Path, results: Path) -> Checked:
    """Holds the records to the note and to the committed files they name.

    Args:
        records: The six runs' folders and the two files beside them.
        results: The committed results: each seed's pairs, and the SFT
            adapters' digests and manifests.

    Returns:
        What is not as registered, the runs published as failures, and the
        finished runs whose process died once they had ended.

    Raises:
        RunsError: If no record is published or a file cannot be read.
    """
    if not records.is_dir() or not any(records.iterdir()):
        raise RunsError("not_published", "no training run is published")
    findings = _strays(
        records, (*(run.name for run in RUNS), DIGESTS, UNCHANGED)
    )
    manifests: dict[str, Row] = {}
    failed: list[str] = []
    died: list[str] = []
    for run in RUNS:
        folder = records / run.name
        if (folder / MANIFEST).is_file():
            manifests[run.name] = _record(folder / MANIFEST)
            findings += _run(run, folder, manifests[run.name], results)
            unsound, after = _after(run, folder, manifests[run.name])
            findings += unsound
            died += after
        elif (folder / STOPPED).is_file():
            failed.append(run.name)
            findings += _stop(run, folder)
        else:
            findings.append(f"{run.name}: no record is published")
    findings += _shared(manifests) + _arms(manifests)
    return Checked(findings + _adapters(records, manifests), failed, died)


def _write(folder: Path, files: Mapping[str, bytes]) -> None:
    try:
        for name, data in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    except OSError as error:
        raise RunsError("unwritable", f"{folder.name}: {error}") from error


def publish(source: Path, starts: Path, results: Path) -> Checked:
    """Publishes the six runs' records, unless the check finds one unsound.

    Returns:
        What the check found. With a finding, nothing is written.

    Raises:
        RunsError: As :func:`collect` and :func:`check`, if records are
            already published, or if they cannot be written, and then none
            is left behind.
    """
    records = results / TRAINING
    if records.exists():
        raise RunsError(
            "already_published",
            f"{TRAINING.as_posix()} exists, and a published record is not"
            " written again",
        )
    files = collect(source, starts)
    with TemporaryDirectory(prefix="dfilterforge-runs-") as staging:
        _write(Path(staging), files)
        checked = check(Path(staging), results)
    if not checked.findings:
        try:
            _write(records, files)
        except RunsError:
            # Half a record would pass for a published one at the next try.
            shutil.rmtree(records, ignore_errors=True)
            raise
    return checked


def _summary(checked: Checked) -> str:
    said = f"{len(RUNS)} runs, all finished"
    if checked.failed:
        said = (
            f"{len(RUNS)} runs, {len(checked.failed)} a failure"
            f" ({', '.join(checked.failed)}): the primary reading is reported"
            " not run"
        )
    return "\n".join([said, *checked.died])


def main(argv: Sequence[str] | None = None) -> int:
    """Publishes the runs' records or checks the committed ones."""
    parser = argparse.ArgumentParser(
        description="Publish or check the preference training runs' records."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--source",
        type=Path,
        help="the six run directories, as copied from the adapters volume",
    )
    mode.add_argument("--check", action="store_true")
    parser.add_argument(
        "--starts",
        type=Path,
        help="with --source: the SFT runs' directories, as copied likewise",
    )
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    if (args.source is None) != (args.starts is None):
        parser.error("--source and --starts go together")
    try:
        if args.check:
            checked = check(args.results / TRAINING, args.results)
        else:
            checked = publish(args.source, args.starts, args.results)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    if checked.findings:
        print("\n".join(checked.findings))
        if not args.check:
            print("nothing is published", file=sys.stderr)
        return 1
    print(_summary(checked))
    return 0


if __name__ == "__main__":
    sys.exit(main())
