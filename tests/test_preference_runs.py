"""The preference runs' records: published from a copy of the volume, checked.

``tests/data/preference_smoke`` holds what the two arms' CPU smokes left:
each one's manifest and log, and the weights DPO's saved. ``_tree`` dresses
them as the six runs the note registers, on a copy of the volume beside the
results those runs name. Only what a smoke changes for its size, and what a
run on Modal alone records, is set here; the rest of each manifest and log
is what the trainers wrote.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import sys
from types import ModuleType
from typing import Any, NamedTuple

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SMOKE = _ROOT / "tests" / "data" / "preference_smoke"
_SMOKES = {"dpo": "dpo-v1-s17", "control": "ctl-v1-s17"}
_TRAINERS = _ROOT / "training"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "preference_runs", _ROOT / "scripts" / "preference_runs.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("preference_runs cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runs = _load()

# The note's Training table and its entry of 2026-12-26, written out here on
# their own: each seed's pairs and steps, each arm's rate, and what a smoke
# changes of the recipe for its size.
_PAIRS = {17: 173, 42: 138, 2026: 180}
_STEPS = {17: 33, 42: 27, 2026: 36}
_RATES = {"dpo": 5e-5, "control": 2e-4}
_FULL: dict[str, Any] = {
    "quantization": "nf4, double quant, bf16 compute",
    "batch_size": 4,
    "gradient_accumulation": 4,
    "logging_steps": 5,
    "rows": None,
}
# What SFT's manifests record of the base model and the GPU.
_BASE = {
    "id": "Qwen/Qwen3-1.7B",
    "revision": "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e",
}
_SFT = {"model": _BASE, "tokenizer": _BASE, "device": "NVIDIA L4"}
_IMAGE = "im-0123456789abcdefghijkl"
_WEIGHTS = "adapter_model.safetensors"
_CONFIG = "adapter_config.json"
_OTHER = "0" * 64
_PROMPTS = hashlib.sha256(b"the prompt set").hexdigest()
_START_CONFIG = hashlib.sha256(b"the start's config").hexdigest()
# How many entries of its A and of its B matrix each arm's runs move.
_MOVED = {"dpo": (2, 1), "control": (6, 6)}
_NAME = "base_model.model.model.layers.0.self_attn.q_proj.{}.weight"
_WIDTHS = {"BF16": "H", "F16": "H", "F32": "I", "F64": "Q"}
_GONE: Any = object()
# What an attempt that ran out of memory leaves, a line an attempt.
_NOTE = {"batch_size": 4, "error": "CUDA out of memory."}

Edit = Callable[[Path], None]
Tensors = dict[str, tuple[str, list[int], bytes]]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _dump(path: Path, record: object) -> None:
    _put(path, (json.dumps(record, indent=2) + "\n").encode("utf-8"))


def _jsonl(rows: list[Any]) -> bytes:
    return "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")


def _files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def _safetensors(tensors: Tensors) -> bytes:
    """A safetensors file: its header's length, the header, then the data."""
    header: dict[str, Any] = {"__metadata__": {"format": "pt"}}
    data = b""
    for name, (dtype, shape, values) in tensors.items():
        offsets = [len(data), len(data) + len(values)]
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": offsets}
        data += values
    text = json.dumps(header).encode("utf-8")
    return struct.pack("<Q", len(text)) + text + data


def _matrices(
    first: int, moved: tuple[int, int] = (0, 0), dtype: str = "BF16"
) -> Tensors:
    """One 2x3 A matrix and one 3x2 B matrix, named as an adapter's are.

    Entry i of the twelve holds the bits of ``first + i``, but the first
    ``moved`` entries of each matrix, which hold another value.
    """
    found: Tensors = {}
    for part, shape, at, changed in (
        ("lora_A", [2, 3], 0, moved[0]),
        ("lora_B", [3, 2], 6, moved[1]),
    ):
        values = [
            first + at + entry + (0x1000 if entry < changed else 0)
            for entry in range(6)
        ]
        packed = struct.pack(f"<6{_WIDTHS[dtype]}", *values)
        found[_NAME.format(part)] = (dtype, shape, packed)
    return found


def _weights(
    first: int, moved: tuple[int, int] = (0, 0), dtype: str = "BF16"
) -> bytes:
    return _safetensors(_matrices(first, moved, dtype))


class _Tree(NamedTuple):
    """A copy of the volume, the SFT adapters and the committed results."""

    source: Path
    starts: Path
    results: Path

    @property
    def records(self) -> Path:
        return self.results / "preference" / "training"

    def publish(self) -> int:
        return runs.main(
            [
                *("--source", str(self.source)),
                *("--starts", str(self.starts)),
                *("--results", str(self.results)),
            ]
        )

    def check(self) -> int:
        return runs.main(["--check", "--results", str(self.results)])


def _finished(tree: _Tree, name: str, arm: str, seed: int) -> None:
    """One run's directory on the volume, as a finished run leaves it."""
    smoke = _SMOKE / _SMOKES[arm]
    manifest = json.loads((smoke / "run_manifest.json").read_bytes())
    log = [
        json.loads(line)
        for line in (smoke / "log.jsonl").read_bytes().splitlines()
    ]
    steps = _STEPS[seed]
    logged = [
        entry | {"step": step}
        for entry, step in zip(log, [1, *range(5, steps + 1, 5)])
    ]
    adapter = {_WEIGHTS: _weights(seed, _MOVED[arm]), _CONFIG: b'{"r": 16}\n'}
    start = tree.starts / f"sft-v1-s{seed}" / "adapter" / _WEIGHTS
    pairs = f"preference/sampling-2/s{seed}/pairs.jsonl.gz"
    manifest |= _SFT | {
        "mode": "qlora",
        "seed": seed,
        "start": {_WEIGHTS: _sha(start.read_bytes()), _CONFIG: _START_CONFIG},
        "steps": steps,
        "loss_curve": [[entry["step"], entry["loss"]] for entry in logged],
        "image": _IMAGE,
        "adapter": {file: _sha(data) for file, data in adapter.items()},
    }
    manifest["pairs"] |= {
        "file": f"docs/results/{pairs}",
        "lines_sha256": _sha(
            gzip.decompress((tree.results / pairs).read_bytes())
        ),
        "prompts_sha256": _PROMPTS,
        "rows": _PAIRS[seed],
    }
    manifest["recipe"] |= _FULL | {"learning_rate": _RATES[arm]}
    manifest["libraries"] |= {"torch": "2.14.1+cu126", "bitsandbytes": "0.50.2"}
    folder = tree.source / name
    _dump(folder / "run_manifest.json", manifest)
    _put(folder / "log.jsonl", _jsonl([*logged, log[-1] | {"step": steps}]))
    for file, data in adapter.items():
        _put(folder / "adapter" / file, data)


def _tree(tmp_path: Path) -> _Tree:
    """The six runs as the note registers them, beside what they name."""
    tree = _Tree(
        tmp_path / "volume", tmp_path / "sft", tmp_path / "docs" / "results"
    )
    listed = ""
    for seed in _PAIRS:
        start = _weights(seed)
        folder = f"sft-v1-s{seed}"
        _put(tree.starts / folder / "adapter" / _WEIGHTS, start)
        listed += f"{_sha(start)}  {folder}/adapter/{_WEIGHTS}\n"
        listed += f"{_START_CONFIG}  {folder}/adapter/{_CONFIG}\n"
        _dump(tree.results / "sft-v1" / folder / "run_manifest.json", _SFT)
        sampling = tree.results / "preference" / "sampling-2" / f"s{seed}"
        rows = _jsonl([{"id": f"s{seed}-{row}"} for row in range(_PAIRS[seed])])
        _put(sampling / "pairs.jsonl.gz", gzip.compress(rows, mtime=0))
        _dump(sampling / "manifest.json", {"run": {"prompts_sha256": _PROMPTS}})
    _put(tree.results / "sft-v1" / "adapters.sha256", listed.encode("utf-8"))
    for run in runs.RUNS:
        _finished(tree, run.name, run.arm, run.seed)
    return tree


def _set(file: str, *field: str, to: object) -> Edit:
    """Sets one field of a JSON file, or removes it with ``_GONE``."""

    def edit(folder: Path) -> None:
        document = json.loads((folder / file).read_bytes())
        *outer, last = field
        record = document
        for key in outer:
            record = record[key]
        if to is _GONE:
            del record[last]
        else:
            record[last] = to
        _dump(folder / file, document)

    return edit


def _amend(run: str, *field: str, to: object) -> Edit:
    """:func:`_set` in one run's manifest."""
    return _set(f"{run}/run_manifest.json", *field, to=to)


def _each(*field: str, to: object) -> Edit:
    """:func:`_set` in every run's manifest."""

    def edit(folder: Path) -> None:
        for run in runs.RUNS:
            _amend(run.name, *field, to=to)(folder)

    return edit


def _relog(run: str, line: int, fields: Mapping[str, object] | None) -> Edit:
    """Sets fields of one line of a run's log, or drops the line with None."""

    def edit(folder: Path) -> None:
        path = folder / run / "log.jsonl"
        log = [json.loads(entry) for entry in path.read_bytes().splitlines()]
        if fields is None:
            del log[line]
        else:
            log[line] = {
                key: value
                for key, value in (log[line] | fields).items()
                if value is not _GONE
            }
        _put(path, _jsonl(log))

    return edit


def _file(name: str, data: bytes) -> Edit:
    """Writes one file under the folder."""

    def edit(folder: Path) -> None:
        _put(folder / name, data)

    return edit


def _removed(name: str) -> Edit:
    """Removes one file or one folder under the folder."""

    def edit(folder: Path) -> None:
        if (folder / name).is_dir():
            shutil.rmtree(folder / name)
        else:
            (folder / name).unlink()

    return edit


def _stops(run: str, kind: str, status: int) -> Edit:
    """Puts a stop record in the manifest's place, beside what the run left."""

    def edit(folder: Path) -> None:
        (folder / run / "run_manifest.json").unlink()
        stop = {
            "schema_version": "preference-stop/1.0",
            "kind": kind,
            "reason": "1 saved weights are not finite",
            "exit_status": status,
        }
        _dump(folder / run / "stopped.json", stop)

    return edit


def _died(
    run: str, batch: int = 4, signal: str = "SIGSEGV", **other: object
) -> Edit:
    """Puts a stop record beside a run's manifest.

    By default the one the process that started an attempt writes when the
    attempt dies of a fault of its own; ``other`` makes it another record.
    """

    def edit(folder: Path) -> None:
        stop = {
            "schema_version": "preference-stop/1.0",
            "kind": "failure",
            "reason": (
                f"the attempt at {batch} pairs per device died of {signal}"
            ),
            "exit_status": 1,
        }
        _dump(folder / run / "stopped.json", stop | other)

    return edit


def _all(*edits: Edit) -> Edit:
    def edit(folder: Path) -> None:
        for one in edits:
            one(folder)

    return edit


def test_publishing_copies_each_runs_record_and_counts_what_it_left(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The six manifests and logs as they are, and no adapter.

    Beside them the digests of each adapter's two files, by the volume's
    paths, and the entries each run left as its start has them: DPO's runs
    here 4 of 6 in A and 5 of 6 in B, the control's none.
    """
    tree = _tree(tmp_path)

    assert tree.publish() == 0

    assert capsys.readouterr().out == "6 runs, all finished\n"
    published = _files(tree.records)
    volume = _files(tree.source)
    copied = {
        f"{run.name}/{file}": volume[f"{run.name}/{file}"]
        for run in runs.RUNS
        for file in ("run_manifest.json", "log.jsonl")
    }
    assert published.keys() == copied.keys() | {
        "adapters.sha256",
        "unchanged.json",
    }
    assert copied.items() <= published.items()
    assert published["adapters.sha256"].decode("utf-8") == "".join(
        f"{_sha(volume[f'{run.name}/adapter/{file}'])}"
        f"  {run.name}/adapter/{file}\n"
        for run in runs.RUNS
        for file in (_WEIGHTS, _CONFIG)
    )
    counts = json.loads(published["unchanged.json"])
    assert counts["schema_version"] == "preference-unchanged/1.0"
    assert set(counts["runs"]) == {run.name for run in runs.RUNS}
    assert counts["runs"]["dpo-v1-s42"] == {
        "start_sha256": _sha(_weights(42)),
        "adapter_sha256": _sha(volume[f"dpo-v1-s42/adapter/{_WEIGHTS}"]),
        "dtype": "BF16",
        "lora_A": {"entries": 6, "unchanged": 4},
        "lora_B": {"entries": 6, "unchanged": 5},
        "total": {"entries": 12, "unchanged": 9},
    }
    assert {
        name: count["total"]["unchanged"]
        for name, count in counts["runs"].items()
    } == {run.name: 9 if run.arm == "dpo" else 0 for run in runs.RUNS}
    assert tree.check() == 0
    assert capsys.readouterr().out == "6 runs, all finished\n"


def test_an_adapter_the_library_saved_is_read_entry_by_entry(
    tmp_path: Path,
) -> None:
    """The CPU smoke's adapter, which safetensors wrote: 28 float32 matrices.

    Against itself every entry is unchanged. With the first and the last
    bit of its data flipped, the first tensor's first entry and the last
    one's last entry are not.
    """
    weights = _SMOKE / "dpo-v1-s17" / "adapter" / _WEIGHTS
    data = bytearray(weights.read_bytes())
    (header,) = struct.unpack_from("<Q", data)
    data[8 + header] ^= 1
    data[-1] ^= 128
    moved = tmp_path / _WEIGHTS
    moved.write_bytes(data)

    assert runs.unchanged(weights, weights) == {
        "dtype": "F32",
        "lora_A": {"entries": 18_688, "unchanged": 18_688},
        "lora_B": {"entries": 35_328, "unchanged": 35_328},
        "total": {"entries": 54_016, "unchanged": 54_016},
    }
    assert runs.unchanged(weights, moved)["total"] == {
        "entries": 54_016,
        "unchanged": 54_014,
    }


@pytest.mark.parametrize("dtype", ["BF16", "F16", "F32", "F64"])
def test_unchanged_counts_whole_entries_of_each_matrix(
    tmp_path: Path, dtype: str
) -> None:
    """An entry counts once whatever its width, in the matrix it is of."""
    start, moved = tmp_path / "start", tmp_path / "moved"
    start.write_bytes(_weights(1, dtype=dtype))
    moved.write_bytes(_weights(1, (2, 1), dtype))

    assert runs.unchanged(start, moved) == {
        "dtype": dtype,
        "lora_A": {"entries": 6, "unchanged": 4},
        "lora_B": {"entries": 6, "unchanged": 5},
        "total": {"entries": 12, "unchanged": 9},
    }


def _renamed() -> bytes:
    tensors = _matrices(1)
    tensors["base_model.model.lm_head.weight"] = tensors.pop(
        _NAME.format("lora_B")
    )
    return _safetensors(tensors)


def _reshaped() -> bytes:
    tensors = _matrices(1)
    dtype, _, values = tensors[_NAME.format("lora_A")]
    tensors[_NAME.format("lora_A")] = (dtype, [3, 2], values)
    return _safetensors(tensors)


def _retyped(dtype: str) -> bytes:
    tensors = _matrices(1)
    _, shape, values = tensors[_NAME.format("lora_B")]
    tensors[_NAME.format("lora_B")] = (dtype, shape, values)
    return _safetensors(tensors)


_NO_ADAPTER = (
    f"unreadable: dpo-v1-s17/adapter/{_WEIGHTS} is no safetensors file"
)


def _beside_a_head() -> bytes:
    """An adapter that also saved a layer of the base model."""
    tensors = _matrices(1)
    tensors["base_model.model.lm_head.weight"] = ("BF16", [1], b"\0\0")
    return _safetensors(tensors)


@pytest.mark.parametrize(
    ("start", "adapter", "refusal"),
    [
        pytest.param(
            _weights(1),
            _renamed(),
            "other_adapter: the two adapters name other tensors",
            id="other-tensors",
        ),
        pytest.param(
            _weights(1),
            _reshaped(),
            "is not a LoRA matrix of the start's type and shape",
            id="other-shape",
        ),
        pytest.param(
            _weights(1),
            _weights(1, dtype="F16"),
            "is not a LoRA matrix of the start's type and shape",
            id="other-type",
        ),
        pytest.param(
            _weights(1),
            _retyped("F16"),
            "other_adapter: the adapter is not of one type",
            id="two-types",
        ),
        pytest.param(
            _beside_a_head(),
            _beside_a_head(),
            "base_model.model.lm_head.weight is not a LoRA matrix",
            id="not-lora",
        ),
        pytest.param(
            _weights(1),
            _retyped("I16"),
            "lora_B.weight is stored as I16",
            id="no-float",
        ),
        pytest.param(
            _weights(1),
            _weights(1)[:-2],
            "lora_B.weight is not of its shape",
            id="cut-short",
        ),
        pytest.param(
            _weights(1),
            b"not safetensors at all",
            _NO_ADAPTER,
            id="no-safetensors",
        ),
        pytest.param(
            _weights(1),
            b"",
            _NO_ADAPTER,
            id="empty",
        ),
    ],
)
def test_adapters_that_cannot_be_compared_entry_by_entry_refuse(
    tmp_path: Path, start: bytes, adapter: bytes, refusal: str
) -> None:
    """A file that is no adapter is named by its run, as the start's would."""
    began = tmp_path / "sft-v1-s17" / "adapter" / _WEIGHTS
    saved = tmp_path / "dpo-v1-s17" / "adapter" / _WEIGHTS
    _put(began, start)
    _put(saved, adapter)

    with pytest.raises(runs.RunsError) as raised:
        runs.unchanged(began, saved)

    assert refusal in f"{raised.value.code}: {raised.value}"


def test_failed_runs_are_published_as_failures_and_the_reading_is_not_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each failure's stop record, beside the log and the notes it left.

    One run saved an adapter with a weight that is not finite, one logged a
    NaN loss after halving its batch, and one crashed before its first step.
    No adapter of theirs is copied, listed or counted, and their logs are
    not held to a finished run's. The check that passes says, as publishing
    did, that the primary reading is reported not run.
    """
    tree = _tree(tmp_path)
    logged = (tree.source / "dpo-v1-s2026" / "log.jsonl").read_bytes()
    first = logged.splitlines(keepends=True)[0]
    for edit in (
        _stops("ctl-v1-s42", "failure", 1),
        _stops("dpo-v1-s2026", "failure", 1),
        _removed("dpo-v1-s2026/adapter"),
        _file(
            "dpo-v1-s2026/log.jsonl",
            first + _jsonl([{"loss": float("nan"), "step": 5}]),
        ),
        _file("dpo-v1-s2026/out_of_memory.jsonl", _jsonl([_NOTE])),
        _stops("ctl-v1-s2026", "failure", 1),
        _removed("ctl-v1-s2026/adapter"),
        _removed("ctl-v1-s2026/log.jsonl"),
    ):
        edit(tree.source)

    assert tree.publish() == 0

    said = capsys.readouterr().out
    assert said == (
        "6 runs, 3 a failure (ctl-v1-s42, dpo-v1-s2026, ctl-v1-s2026): the"
        " primary reading is reported not run\n"
    )
    published = _files(tree.records)
    volume = _files(tree.source)
    left = {
        "ctl-v1-s42": ["log.jsonl", "stopped.json"],
        "dpo-v1-s2026": ["log.jsonl", "out_of_memory.jsonl", "stopped.json"],
        "ctl-v1-s2026": ["stopped.json"],
    }
    finished = [run.name for run in runs.RUNS if run.name not in left]
    assert {
        file: data
        for file, data in published.items()
        if file.split("/")[0] in left
    } == {
        f"{name}/{file}": volume[f"{name}/{file}"]
        for name, files in left.items()
        for file in files
    }
    assert b'"loss": NaN' in published["dpo-v1-s2026/log.jsonl"]
    assert [
        line.split()[1].split("/")[0]
        for line in published["adapters.sha256"].decode("utf-8").splitlines()
    ] == [name for name in finished for _ in range(2)]
    assert sorted(json.loads(published["unchanged.json"])["runs"]) == sorted(
        finished
    )
    assert tree.check() == 0
    assert capsys.readouterr().out == said


def test_a_process_that_dies_once_its_run_has_ended_leaves_a_finished_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its stop record is published beside the manifest, and both say so.

    The note's entry of 2026-12-27: a run is finished once its manifest is
    written. One process died at 4 pairs per device and one at the 2 its
    run had halved to. Both adapters are listed and counted, and the
    primary reading is not reported not run.
    """
    tree = _tree(tmp_path)
    for edit in (
        _died("dpo-v1-s2026"),
        _amend("ctl-v1-s42", "recipe", "batch_size", to=2),
        _amend("ctl-v1-s42", "recipe", "gradient_accumulation", to=8),
        _amend("ctl-v1-s42", "out_of_memory", to=[_NOTE]),
        _file("ctl-v1-s42/out_of_memory.jsonl", _jsonl([_NOTE])),
        _died("ctl-v1-s42", 2, "SIGABRT"),
    ):
        edit(tree.source)

    assert tree.publish() == 0

    said = capsys.readouterr().out
    assert said.splitlines() == [
        "6 runs, all finished",
        "ctl-v1-s42 finished, and its process then died of SIGABRT: the stop"
        " record is published beside the manifest",
        "dpo-v1-s2026 finished, and its process then died of SIGSEGV: the"
        " stop record is published beside the manifest",
    ]
    published = _files(tree.records)
    volume = _files(tree.source)
    for name in ("ctl-v1-s42", "dpo-v1-s2026"):
        for file in ("run_manifest.json", "log.jsonl", "stopped.json"):
            assert published[f"{name}/{file}"] == volume[f"{name}/{file}"]
    assert sorted(
        file for file in published if file.endswith("stopped.json")
    ) == ["ctl-v1-s42/stopped.json", "dpo-v1-s2026/stopped.json"]
    assert [
        line.split()[1].split("/")[0]
        for line in published["adapters.sha256"].decode("utf-8").splitlines()
    ] == [run.name for run in runs.RUNS for _ in range(2)]
    assert set(json.loads(published["unchanged.json"])["runs"]) == {
        run.name for run in runs.RUNS
    }
    assert tree.check() == 0
    assert capsys.readouterr().out == said


def test_another_stop_record_beside_a_manifest_keeps_all_six_unpublished(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run's own stop writes no manifest, so the two are no run's record."""
    tree = _tree(tmp_path)
    _died("dpo-v1-s2026", reason="1 saved weights are not finite")(tree.source)

    assert tree.publish() == 1

    said = capsys.readouterr()
    assert said.out == (
        "dpo-v1-s2026: stopped.json is beside a manifest, where only the"
        " record of a process that died of a fault of its own at the run's 4"
        " pairs per device may be\n"
    )
    assert said.err == "nothing is published\n"
    assert not tree.records.exists()


@pytest.mark.parametrize(
    ("left", "refusal"),
    [
        pytest.param(
            _stops("dpo-v1-s2026", "pipeline defect", 3),
            'not_a_result: dpo-v1-s2026 stopped as "pipeline defect"',
            id="pipeline-defect",
        ),
        pytest.param(
            _removed("dpo-v1-s2026/run_manifest.json"),
            "not_settled: dpo-v1-s2026 has no manifest and no stop record",
            id="cut-off",
        ),
        pytest.param(
            _removed("dpo-v1-s2026"),
            "not_settled: dpo-v1-s2026 has no manifest and no stop record",
            id="never-started",
        ),
    ],
)
def test_a_run_that_is_no_result_keeps_all_six_unpublished(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    left: Edit,
    refusal: str,
) -> None:
    """A defect, or a run that was cut off or has not started."""
    tree = _tree(tmp_path)
    left(tree.source)

    assert tree.publish() == 2

    assert capsys.readouterr().err.startswith(refusal)
    assert not tree.records.exists()


@pytest.mark.parametrize(
    ("file", "refusal"),
    [
        (
            f"volume/ctl-v1-s17/adapter/{_WEIGHTS}",
            "ctl-v1-s17: the adapter is not the one its manifest records",
        ),
        (
            f"volume/ctl-v1-s17/adapter/{_CONFIG}",
            "ctl-v1-s17: the adapter is not the one its manifest records",
        ),
        (
            f"sft/sft-v1-s17/adapter/{_WEIGHTS}",
            "dpo-v1-s17: sft-v1-s17 is not the start its manifest records",
        ),
    ],
)
def test_an_adapter_other_than_its_manifests_is_not_counted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], file: str, refusal: str
) -> None:
    tree = _tree(tmp_path)
    (tmp_path / file).write_bytes(_weights(17, (1, 1)))

    assert tree.publish() == 2

    assert capsys.readouterr().err == f"other_adapter: {refusal}\n"
    assert not tree.records.exists()


def test_a_finished_run_without_its_log_is_not_published(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The copy of the volume is named, where a failure may have no log."""
    tree = _tree(tmp_path)
    _removed("ctl-v1-s42/log.jsonl")(tree.source)

    assert tree.publish() == 2

    refusal = capsys.readouterr().err
    assert refusal.startswith("unreadable: ctl-v1-s42/log.jsonl: ")
    assert str(tree.source / "ctl-v1-s42" / "log.jsonl") in refusal
    assert not tree.records.exists()


def test_a_count_that_cannot_be_made_names_its_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run that saved float32 weights where its start has bf16."""
    tree = _tree(tmp_path)
    saved = _weights(17, (6, 6), "F32")
    _file(f"ctl-v1-s17/adapter/{_WEIGHTS}", saved)(tree.source)
    _amend("ctl-v1-s17", "adapter", _WEIGHTS, to=_sha(saved))(tree.source)

    assert tree.publish() == 2

    refusal = capsys.readouterr().err
    assert refusal.startswith("other_adapter: ctl-v1-s17: base_model.")
    assert "is not a LoRA matrix of the start's type and shape" in refusal
    assert not tree.records.exists()


def test_a_write_that_fails_leaves_no_half_published_record(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exit 2, and the runs' folders written before it are removed.

    Half a record would pass for a published one at the next try.
    """
    tree = _tree(tmp_path)
    write = Path.write_bytes

    def full(path: Path, data: bytes) -> int:
        if path == tree.records / "adapters.sha256":
            raise OSError(28, "No space left on device")
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", full)

    assert tree.publish() == 2

    assert capsys.readouterr().err.startswith("unwritable: training: ")
    assert not tree.records.exists()


def test_publishing_asks_for_both_copies_of_the_volume(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as refused:
        runs.main(["--source", str(tmp_path)])

    assert refused.value.code == 2
    assert "--source and --starts go together" in capsys.readouterr().err


def test_records_the_check_refuses_are_not_published(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rehearsal copied into a run's place is found before anything is."""
    tree = _tree(tmp_path)
    _amend("dpo-v1-s17", "rehearsal", to=True)(tree.source)
    _amend("dpo-v1-s17", "recipe", "max_steps", to=2)(tree.source)

    assert tree.publish() == 1

    said = capsys.readouterr()
    assert said.out.splitlines() == [
        "dpo-v1-s17: rehearsal is true, where false is registered",
        "dpo-v1-s17: the recipe's max_steps is 2, where -1 is registered",
    ]
    assert said.err == "nothing is published\n"
    assert not tree.records.exists()


def test_a_published_record_is_not_written_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = _tree(tmp_path)
    assert tree.publish() == 0
    published = _files(tree.records)
    _stops("dpo-v1-s17", "failure", 1)(tree.source)

    assert tree.publish() == 2

    assert capsys.readouterr().err.startswith("already_published: ")
    assert _files(tree.records) == published


def test_a_run_that_halved_its_batch_has_the_registered_recipe(
    tmp_path: Path,
) -> None:
    """At 2 pairs per device and 8 accumulation steps, beside its notes.

    The seed's control stayed at 4: the two arms need not share the batch.
    """
    tree = _tree(tmp_path)
    for edit in (
        _amend("dpo-v1-s17", "recipe", "batch_size", to=2),
        _amend("dpo-v1-s17", "recipe", "gradient_accumulation", to=8),
        _amend("dpo-v1-s17", "out_of_memory", to=[_NOTE]),
        _file("dpo-v1-s17/out_of_memory.jsonl", _jsonl([_NOTE])),
    ):
        edit(tree.source)

    assert tree.publish() == 0

    published = tree.records / "dpo-v1-s17" / "out_of_memory.jsonl"
    assert published.read_bytes() == _jsonl([_NOTE])
    assert tree.check() == 0


_D17, _C17, _C42, _C2026 = (
    "dpo-v1-s17",
    "ctl-v1-s17",
    "ctl-v1-s42",
    "ctl-v1-s2026",
)
_NOT_REGISTERED = [
    pytest.param(
        _amend(_D17, "schema_version", to="preference-run/2.0"),
        'dpo-v1-s17: schema_version is "preference-run/2.0"',
        id="schema",
    ),
    pytest.param(
        _amend(_D17, "arm", to="control"),
        'dpo-v1-s17: arm is "control", where "dpo" is registered',
        id="arm",
    ),
    pytest.param(
        _amend(_C42, "seed", to=17),
        "ctl-v1-s42: seed is 17, where 42 is registered",
        id="seed",
    ),
    pytest.param(
        _amend(_D17, "rehearsal", to=True),
        "dpo-v1-s17: rehearsal is true, where false is registered",
        id="rehearsal",
    ),
    pytest.param(
        _amend(_D17, "mode", to="cpu-smoke"),
        'dpo-v1-s17: mode is "cpu-smoke", where "qlora" is registered',
        id="smoke",
    ),
    pytest.param(
        _amend(_D17, "recipe", "max_steps", to=2),
        "dpo-v1-s17: the recipe's max_steps is 2, where -1 is registered",
        id="max-steps",
    ),
    pytest.param(
        _amend(_D17, "pairs", "rows", to=172),
        "dpo-v1-s17: pairs.rows is 172, where 173 is registered",
        id="pairs",
    ),
    pytest.param(
        _amend(_C42, "steps", to=26),
        "ctl-v1-s42: steps is 26, where 27 is registered",
        id="steps",
    ),
    pytest.param(
        _amend(_C42, "epochs", to=2.9),
        "ctl-v1-s42: epochs is 2.9, where 3.0 is registered",
        id="epochs",
    ),
    pytest.param(
        _amend(_D17, "pairs", "lines_sha256", to=_OTHER),
        f'dpo-v1-s17: pairs.lines_sha256 is "{_OTHER}"',
        id="pairs-digest",
    ),
    pytest.param(
        _amend(_D17, "pairs", "prompts_sha256", to=_OTHER),
        f'dpo-v1-s17: pairs.prompts_sha256 is "{_OTHER}", where "{_PROMPTS}"',
        id="prompts-digest",
    ),
    pytest.param(
        _amend(_D17, "pairs", "file", to="docs/results/pairs.jsonl.gz"),
        'dpo-v1-s17: pairs.file is "docs/results/pairs.jsonl.gz"',
        id="pairs-file",
    ),
    pytest.param(
        _amend(_C17, "pairs", "chosen_tokens", to=1),
        "seed 17: the two arms record other pairs or tokens",
        id="arms-tokens",
    ),
    pytest.param(
        _amend(_D17, "start", _WEIGHTS, to=_OTHER),
        f'dpo-v1-s17: start is {{"{_CONFIG}": "{_START_CONFIG}", "{_WEIGHTS}"'
        f': "{_OTHER}"}}',
        id="start",
    ),
    pytest.param(
        _amend(_D17, "start", _CONFIG, to=_OTHER),
        f'dpo-v1-s17: start is {{"{_CONFIG}": "{_OTHER}"',
        id="start-config",
    ),
    pytest.param(
        _amend(_D17, "model", "revision", to="0" * 40),
        'dpo-v1-s17: model is {"id": "Qwen/Qwen3-1.7B", "revision": "0000',
        id="model",
    ),
    pytest.param(
        _amend(_D17, "tokenizer", "id", to="Qwen/Qwen3-0.6B"),
        'dpo-v1-s17: tokenizer is {"id": "Qwen/Qwen3-0.6B"',
        id="tokenizer",
    ),
    pytest.param(
        _amend(_D17, "device", to="NVIDIA T4"),
        'dpo-v1-s17: device is "NVIDIA T4", where "NVIDIA L4" is registered',
        id="gpu",
    ),
    pytest.param(
        _each("libraries", "trl", to="1.14.2"),
        'ctl-v1-s2026: libraries.trl is "1.14.2", where "1.14.1" is registered',
        id="library",
    ),
    pytest.param(
        _amend(_D17, "libraries", "torch", to="2.14.0+cu126"),
        "the runs record 2 sets of libraries, where they share one",
        id="two-library-sets",
    ),
    pytest.param(
        _amend(_C2026, "image", to="im-another"),
        "the runs record 2 images, where they share one",
        id="two-images",
    ),
    pytest.param(
        _each("image", to=None),
        "dpo-v1-s17: no image is recorded",
        id="no-image",
    ),
    pytest.param(
        _amend(_C2026, "code", "preference_run.py", to=_OTHER),
        "the runs record 2 copies of preference_run.py, where they share one",
        id="two-scripts",
    ),
    pytest.param(
        _amend(_D17, "code", "train_dpo.py", to=_GONE),
        'dpo-v1-s17: the code is ["pair_rows.py", "preference_run.py",'
        ' "train_sft.py"]',
        id="arm-script",
    ),
    pytest.param(
        _amend(_C42, "recipe", "learning_rate", to=5e-5),
        "ctl-v1-s42: the recipe's learning_rate is 5e-05, where 0.0002 is"
        " registered",
        id="rate",
    ),
    pytest.param(
        _amend(_D17, "recipe", "weight_decay", to=0.01),
        "dpo-v1-s17: the recipe's weight_decay is 0.01, where nothing is"
        " registered",
        id="added-setting",
    ),
    pytest.param(
        _amend(_D17, "recipe", "beta", to=_GONE),
        "dpo-v1-s17: the recipe's beta is missing, where 0.1 is registered",
        id="missing-setting",
    ),
    pytest.param(
        _amend(_C17, "recipe", "lora_dropout", to=0.05),
        "ctl-v1-s17: the recipe's lora_dropout is 0.05, where 0.0 is",
        id="dropout",
    ),
    pytest.param(
        _amend(_D17, "recipe", "batch_size", to=2),
        "dpo-v1-s17: the recipe's gradient_accumulation is 4, where 8 is",
        id="batch-without-accumulation",
    ),
    pytest.param(
        _amend(_D17, "recipe", "batch_size", to=2),
        "dpo-v1-s17: it ran out of memory at [] and trained at 2 pairs per"
        " device, where the batch halves from 4",
        id="batch-without-note",
    ),
    pytest.param(
        _amend(_D17, "out_of_memory", to=[_NOTE]),
        "dpo-v1-s17: it ran out of memory at [4] and trained at 4 pairs per",
        id="note-without-batch",
    ),
    pytest.param(
        _file(f"{_D17}/out_of_memory.jsonl", _jsonl([_NOTE])),
        "dpo-v1-s17: out_of_memory.jsonl is not the manifest's notes",
        id="notes-file",
    ),
    pytest.param(
        _relog(_D17, 0, {"rewards/chosen": 0.002}),
        "dpo-v1-s17: the first logged rewards are [0.002, 0.0], where the"
        " reference is the start and both must be 0",
        id="reward",
    ),
    pytest.param(
        _relog(_D17, 0, {"rewards/rejected": _GONE}),
        "dpo-v1-s17: the first logged rewards are [0.0, null]",
        id="no-reward",
    ),
    pytest.param(
        _relog(_C17, 1, {"loss": float("nan")}),
        "ctl-v1-s17: the log's loss at step 5 is not finite, which makes"
        " the run a failure",
        id="nan-loss",
    ),
    pytest.param(
        _relog(_D17, 2, {"grad_norm": float("inf")}),
        "dpo-v1-s17: the log's grad_norm at step 10 is not finite",
        id="infinite-gradient",
    ),
    pytest.param(
        _relog(_D17, -1, {"train_loss": float("nan")}),
        "dpo-v1-s17: the log's train_loss at step 33 is not finite",
        id="nan-mean-loss",
    ),
    pytest.param(
        _relog(_C2026, 4, {"grad_norm": 10**400}),
        "ctl-v1-s2026: the log's grad_norm at step 20 is not finite",
        id="number-past-a-float",
    ),
    pytest.param(
        _relog(_D17, 3, None),
        "dpo-v1-s17: the log's steps are not the first and then every 5th"
        " of 33",
        id="log-cut",
    ),
    pytest.param(
        _amend(_D17, "train_loss", to=0.5),
        "dpo-v1-s17: the log is not the one the manifest's losses are from",
        id="other-log",
    ),
    pytest.param(
        _file(f"{_D17}/{_WEIGHTS}", _weights(17)),
        f"dpo-v1-s17: {_WEIGHTS} is no part of the record",
        id="adapter-in-record",
    ),
    pytest.param(
        _file("rehearsal/dpo-v1-s17/run_manifest.json", b"{}"),
        "rehearsal is no part of the record",
        id="rehearsal-in-records",
    ),
    pytest.param(
        _amend(_D17, "adapter", _CONFIG, to=_OTHER),
        "adapters.sha256 does not list the adapters the manifests record",
        id="digest-list",
    ),
    pytest.param(
        _amend(_D17, "adapter", _WEIGHTS, to=_OTHER),
        "unchanged.json: dpo-v1-s17 is not counted on the adapter and the"
        " start its manifest records, or its counts do not add up",
        id="counted-on-another",
    ),
    pytest.param(
        _set("unchanged.json", "runs", _D17, "total", "unchanged", to=10),
        "unchanged.json: dpo-v1-s17 is not counted on the adapter and the"
        " start its manifest records, or its counts do not add up",
        id="counts-sum",
    ),
    pytest.param(
        _set("unchanged.json", "runs", _D17, "lora_A", to={"entries": 6}),
        "unchanged.json: dpo-v1-s17 is not counted on",
        id="counts-missing",
    ),
    pytest.param(
        _all(
            _set("unchanged.json", "runs", _D17, "lora_A", "unchanged", to=7),
            _set("unchanged.json", "runs", _D17, "total", "unchanged", to=12),
        ),
        "unchanged.json: dpo-v1-s17 is not counted on",
        id="more-unchanged-than-entries",
    ),
    pytest.param(
        _set("unchanged.json", "runs", _D17, to=_GONE),
        "unchanged.json does not count each finished run",
        id="run-not-counted",
    ),
    pytest.param(
        _stops(_D17, "pipeline defect", 3),
        'dpo-v1-s17: it stopped as "pipeline defect"; only a failure is'
        " published, and a pipeline defect is no result",
        id="defect-published",
    ),
    pytest.param(
        _removed(f"{_D17}/run_manifest.json"),
        "dpo-v1-s17: no record is published",
        id="run-missing",
    ),
    pytest.param(
        _died(_D17, 2),
        "dpo-v1-s17: stopped.json is beside a manifest, where only the"
        " record of a process that died of a fault of its own at the run's 4"
        " pairs per device may be",
        id="died-at-another-batch",
    ),
    pytest.param(
        _died(_D17, signal="SIGKILL"),
        "dpo-v1-s17: stopped.json is beside a manifest",
        id="killed-from-outside",
    ),
    pytest.param(
        _died(_D17, reason="1 saved weights are not finite"),
        "dpo-v1-s17: stopped.json is beside a manifest",
        id="failure-beside-a-manifest",
    ),
    pytest.param(
        _died(_D17, kind="pipeline defect", exit_status=3),
        "dpo-v1-s17: stopped.json is beside a manifest",
        id="defect-beside-a-manifest",
    ),
]


@pytest.mark.parametrize(("edit", "finding"), _NOT_REGISTERED)
def test_check_names_what_is_not_as_registered(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    edit: Edit,
    finding: str,
) -> None:
    """One changed record is found, by its run and by what the note fixes."""
    tree = _tree(tmp_path)
    assert tree.publish() == 0
    edit(tree.records)
    capsys.readouterr()

    assert tree.check() == 1

    assert finding in capsys.readouterr().out


@pytest.mark.parametrize(
    ("edit", "refusal"),
    [
        pytest.param(
            _file(f"{_D17}/run_manifest.json", b"{"),
            "unreadable: dpo-v1-s17/run_manifest.json: ",
            id="manifest",
        ),
        pytest.param(
            _file(f"{_D17}/log.jsonl", b"[1]\n"),
            "unreadable: dpo-v1-s17/log.jsonl: a line is no JSON object",
            id="log",
        ),
        pytest.param(
            _removed(f"{_D17}/log.jsonl"),
            "unreadable: dpo-v1-s17/log.jsonl: ",
            id="no-log",
        ),
        pytest.param(
            _file("unchanged.json", b"[]\n"),
            "unreadable: training/unchanged.json holds no JSON object",
            id="counts",
        ),
        pytest.param(
            _file("../../sft-v1/adapters.sha256", b"one field\nonly\n"),
            "unreadable: sft-v1/adapters.sha256: ",
            id="digest-list",
        ),
        pytest.param(
            _file("../sampling-2/s17/pairs.jsonl.gz", b"no gzip"),
            "unreadable: s17/pairs.jsonl.gz: ",
            id="pairs",
        ),
    ],
)
def test_check_refuses_what_it_cannot_read(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    edit: Edit,
    refusal: str,
) -> None:
    """Exit 2, by the folder of the file: six runs each hold one of a name."""
    tree = _tree(tmp_path)
    assert tree.publish() == 0
    edit(tree.records)

    assert tree.check() == 2

    assert capsys.readouterr().err.startswith(refusal)


def test_check_refuses_while_no_run_is_published(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exit 2 and not 0, so a step that runs it cannot pass on nothing."""
    tree = _tree(tmp_path)

    assert tree.check() == 2

    said = capsys.readouterr()
    assert said.err == "not_published: no training run is published\n"


def _assigned(script: Path, name: str) -> ast.expr:
    """The expression a script assigns to a name at its top level.

    The trainers import torch and the app imports modal, which the test
    image lacks, so they are parsed.
    """
    for node in ast.parse(script.read_text("utf-8")).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return value
    raise AssertionError(f"{script.name} assigns no {name}")


def _settings(script: str) -> dict[str, object]:
    """The settings a trainer's RECIPE names itself, beside what it takes."""
    recipe = _assigned(_TRAINERS / script, "RECIPE")
    assert isinstance(recipe, ast.Dict)
    found: dict[str, object] = {}
    for key, value in zip(recipe.keys, recipe.values, strict=True):
        if key is None:  # ``**train_sft.RECIPE``
            continue
        if isinstance(value, ast.Call) and isinstance(
            value.func, ast.Attribute
        ):
            # SFT's lora_targets: a string's ``split()``.
            assert value.func.attr == "split" and not value.args
            found[ast.literal_eval(key)] = ast.literal_eval(
                value.func.value
            ).split()
        else:
            found[ast.literal_eval(key)] = ast.literal_eval(value)
    return found


def test_the_script_reads_the_names_the_trainers_and_the_app_write() -> None:
    """The files, batches and reward tolerance, and each run's directory.

    Also the stop record of an attempt that died: the signals that count as
    a fault of its own, and the reason as the trainers word it.
    """
    shared = _TRAINERS / "preference_run.py"
    app = _ROOT / "modal" / "train_preference.py"
    nodes = list(ast.walk(ast.parse(shared.read_text("utf-8"))))
    written = {
        node.value
        for node in nodes
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    worded = {
        "".join(
            str(part.value) if isinstance(part, ast.Constant) else "{}"
            for part in node.values
        )
        for node in nodes
        if isinstance(node, ast.JoinedStr)
    }
    crashes = _assigned(shared, "CRASHES")

    for name in (
        "MANIFEST",
        "STOPPED",
        "OUT_OF_MEMORY",
        "LOG",
        "ADAPTER_FILES",
        "CODE",
        "BATCHES",
        "EFFECTIVE_BATCH",
        "REWARDS",
        "REWARD_TOLERANCE",
    ):
        assert getattr(runs, name) == ast.literal_eval(_assigned(shared, name))
    for name in ("NAMES", "SCRIPTS", "SEEDS"):
        assert getattr(runs, name) == ast.literal_eval(_assigned(app, name))
    assert {"preference-run/1.0", runs.STOP, runs.FAILURE} <= written
    assert runs.STOP == "preference-stop/1.0"
    assert isinstance(crashes, ast.Tuple)
    assert list(runs.CRASHES) == [
        signal.attr
        for signal in crashes.elts
        if isinstance(signal, ast.Attribute)
    ]
    assert len(runs.CRASHES) == len(crashes.elts)
    assert runs.CRASH.format(batch="{}", signal="{}") in worded
    assert [run.name for run in runs.RUNS] == [
        *("dpo-v1-s17", "ctl-v1-s17"),
        *("dpo-v1-s42", "ctl-v1-s42"),
        *("dpo-v1-s2026", "ctl-v1-s2026"),
    ]


def test_each_arm_is_held_to_the_recipe_its_trainer_trains_with() -> None:
    """SFT's recipe under the arm's own settings, at 4 pairs per device.

    So the two arms differ in the loss and the learning rate alone, and the
    steps are three epochs of each seed's pairs at 16 a step.
    """
    sft = _settings("train_sft.py")

    for arm, script in runs.SCRIPTS.items():
        held = runs.RECIPE | runs.ARMS[arm]
        assert held | {"batch_size": 4, "gradient_accumulation": 4} == (
            sft | _settings(script)
        )
    assert {
        key
        for key in runs.ARMS["dpo"].keys() | runs.ARMS["control"].keys()
        if runs.ARMS["dpo"].get(key) != runs.ARMS["control"].get(key)
    } == {"learning_rate", "loss", "beta"}
    assert [runs.ARMS[arm]["learning_rate"] for arm in runs.SCRIPTS] == [
        5e-5,
        2e-4,
    ]
    assert runs.PAIRS == _PAIRS
    assert runs.STEPS == _STEPS
