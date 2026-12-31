"""The Modal glue serves and trains the stack the self-served note names.

modal/serve_vllm.py, modal/train_sft.py, modal/sample_pool.py and
modal/train_preference.py import modal, which no test image installs, so
each is loaded over a stub module: only their plain functions and constants
run, and nothing is built, deployed or sent.
"""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
from pathlib import PurePath
from pathlib import PurePosixPath
from pathlib import PureWindowsPath
import re
import socket
import subprocess
import sys
from types import ModuleType
from typing import Any, cast, Protocol
from unittest.mock import MagicMock

import pytest

from dfilterforge import held_out
from dfilterforge.completions import RequestSettingsV1
from dfilterforge.model_client import OpenAiCompatibleBackend

_ROOT = Path(__file__).resolve().parents[1]
_NOTE = _ROOT / "docs" / "decisions" / "self-served-runs.md"
_TRAINER = _ROOT / "training" / "train_sft.py"
# What a preference trainer may import beside the standard library and its
# sibling scripts: the training lock's stack, and no evaluation code.
_TRAINING_STACK = {
    "datasets",
    "peft",
    "safetensors",
    "torch",
    "transformers",
    "trl",
}
_RUN_ID = re.compile(r"`((?:dev|test)-qwen3-1\.7b[a-z0-9.-]*)`")


class _Serve(Protocol):
    """Typed view of modal/serve_vllm.py."""

    MODEL_ID: str
    MODEL_REVISION: str
    VLLM_VERSION: str
    GPU: str
    SEEDS: tuple[int, ...]
    ARMS: tuple[str, ...]
    LORA_RANK: int
    APP_NAME: str
    THINKING_OFF: str
    HF_CACHE_VOLUME: str
    ADAPTER_VOLUME: str
    CACHE_ROOT: PurePosixPath
    ADAPTER_ROOT: PurePosixPath

    def adapter_name(self, seed: int, arm: str = "sft") -> str:
        ...

    def adapter_dir(self, seed: int, arm: str = "sft") -> str:
        ...

    def vllm_command(self, adapter_root: PurePath) -> list[str]:
        ...

    def wait_until_listening(
        self, process: subprocess.Popen[bytes], port: int
    ) -> None:
        ...


class _Train(Protocol):
    """Typed view of modal/train_sft.py."""

    GPU: str
    SEEDS: tuple[int, ...]
    HF_CACHE_VOLUME: str
    ADAPTER_VOLUME: str
    CACHE_ROOT: str
    REMOTE_ROOT: str
    DATA_DIRS: dict[str, str]
    FILES: tuple[str, ...]

    def output_dir(self, seed: int, arm: str = "sft") -> str:
        ...

    def train_command(self, seed: int, arm: str = "sft") -> list[str]:
        ...


class _Sample(Protocol):
    """Typed view of modal/sample_pool.py."""

    GPU: str
    VLLM_VERSION: str
    SEEDS: tuple[int, ...]
    CACHE_ROOT: str
    REMOTE_ROOT: str
    PACKAGE: str
    FILES: tuple[str, ...]

    def output_name(self, seed: int, fallback: bool) -> str:
        ...

    def sample_command(self, seed: int, fallback: bool) -> list[str]:
        ...


class _Preference(Protocol):
    """Typed view of modal/train_preference.py."""

    GPU: str
    SEEDS: tuple[int, ...]
    CACHE_ROOT: str
    REMOTE_ROOT: str
    SCRIPTS: dict[str, str]
    FILES: tuple[str, ...]
    REHEARSAL: str

    def output_dir(self, arm: str, seed: int, rehearsal: bool = False) -> str:
        ...

    def train_command(
        self, arm: str, seed: int, rehearsal: bool = False
    ) -> list[str]:
        ...


def _load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{path.name} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, "modal", MagicMock())
        spec.loader.exec_module(module)
    return module


serve = cast(_Serve, _load(_ROOT / "modal" / "serve_vllm.py", "modal_serve"))
trainer = cast(_Train, _load(_ROOT / "modal" / "train_sft.py", "modal_train"))
sampler = cast(
    _Sample, _load(_ROOT / "modal" / "sample_pool.py", "modal_sample")
)
preference = cast(
    _Preference,
    _load(_ROOT / "modal" / "train_preference.py", "modal_preference"),
)
# A name of its own, so test_model_run's module and its patches stay apart.
model_run = _load(_ROOT / "scripts" / "model_run.py", "modal_glue_model_run")


def _training_value(name: str) -> ast.expr:
    """Returns the expression training/train_sft.py assigns to a name.

    The script imports torch, which the test image lacks, so it is parsed.
    """
    for node in ast.parse(_TRAINER.read_text("utf-8")).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return value
    raise AssertionError(f"train_sft.py assigns no {name}")


def _imports(script: Path) -> set[str]:
    """The top-level packages and modules a script imports."""
    found = set[str]()
    for node in ast.walk(ast.parse(script.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    return found


def _recipe_lora_rank() -> object:
    recipe = _training_value("RECIPE")
    assert isinstance(recipe, ast.Dict)
    for key, value in zip(recipe.keys, recipe.values, strict=True):
        if isinstance(key, ast.Constant) and key.value == "lora_r":
            return ast.literal_eval(value)
    raise AssertionError("the recipe sets no lora_r")


def _flags(command: list[str]) -> dict[str, list[str]]:
    """Maps each flag after ``vllm serve MODEL`` to the values it takes."""
    flags: dict[str, list[str]] = {}
    current: list[str] = []
    for token in command[3:]:
        if token.startswith("--"):
            assert token not in flags, f"{token} is given twice"
            current = flags.setdefault(token, [])
        else:
            current.append(token)
    return flags


def test_the_call_template_sends_the_hosted_settings_to_the_server() -> None:
    """The template is a call config the client accepts for the server.

    It sends the hosted runs' settings with no OpenRouter options and the
    served hub id; an adapter run swaps in that adapter's name. Its prices
    are nominal and say so, because the real cost is GPU time.
    """
    data = (_ROOT / "modal" / "call-config.json").read_bytes()
    config = model_run.CallConfigV1.model_validate_json(data)
    settings = cast(RequestSettingsV1, config.settings)

    OpenAiCompatibleBackend(config.endpoint_url, settings, api_key="unused")

    assert settings == RequestSettingsV1(model_id=serve.MODEL_ID)
    assert (settings.temperature, settings.seed) == (0.0, 17)
    assert (settings.max_output_tokens, settings.json_mode) == (2048, True)
    assert settings.openrouter is None
    host = cast(str, config.endpoint_url).split("/")[2]
    assert host.endswith(f"--{serve.APP_NAME}-server.us-east.modal.direct")
    assert cast(str, config.prices.source).startswith("nominal, not charged")


def test_the_server_serves_the_trained_revision_with_thinking_off(
    tmp_path: Path,
) -> None:
    """vLLM gets the training pins, thinking off and every finished adapter.

    An adapter is served once its run manifest, which its trainer writes
    last, is on the volume; all of them follow one flag.
    """
    model = ast.literal_eval(_training_value("MODEL"))
    finished = (
        *(("sft", 17), ("sft", 2026), ("dpo", 42), ("ctl", 17)),
        ("lcs", 42),
    )
    for arm in serve.ARMS:
        for seed in serve.SEEDS:
            run = tmp_path / serve.adapter_dir(seed, arm)
            (run / "adapter").mkdir(parents=True)
            if (arm, seed) in finished:
                (run / "run_manifest.json").write_text("{}\n", "utf-8")

    command = serve.vllm_command(tmp_path)
    flags = _flags(command)

    assert (serve.MODEL_ID, serve.MODEL_REVISION) == model
    assert serve.SEEDS == ast.literal_eval(_training_value("SEEDS"))
    assert serve.LORA_RANK == _recipe_lora_rank()
    assert command[:3] == ["vllm", "serve", serve.MODEL_ID]
    assert flags["--served-model-name"] == [serve.MODEL_ID]
    assert flags["--revision"] == [serve.MODEL_REVISION]
    assert flags["--tokenizer-revision"] == [serve.MODEL_REVISION]
    assert flags["--dtype"] == ["bfloat16"]
    (kwargs,) = flags["--default-chat-template-kwargs"]
    assert json.loads(kwargs) == {"enable_thinking": False}
    assert flags["--enable-lora"] == []
    assert flags["--max-lora-rank"] == [str(serve.LORA_RANK)]
    assert flags["--lora-modules"] == [
        f"{serve.adapter_name(seed, arm)}="
        f"{tmp_path / serve.adapter_dir(seed, arm) / 'adapter'}"
        for arm, seed in finished
    ]
    assert "--lora-modules" not in serve.vllm_command(tmp_path / "empty")


def test_a_deploy_from_windows_hands_modal_posix_container_paths() -> None:
    """The owner deploys from Windows, where Path writes / as a backslash.

    The image build rejects such a cache variable as an escape. Modal
    rewrites mount points as POSIX itself; they are checked all the same.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pathlib.Path", PureWindowsPath)
        windows = _load(_ROOT / "modal" / "serve_vllm.py", "modal_serve_win")
    calls = cast(MagicMock, getattr(windows, "modal")).mock_calls

    (env,) = [args[0] for name, args, _ in calls if name.endswith(".env")]
    (volumes,) = [
        kwargs["volumes"]
        for name, _, kwargs in calls
        if name.endswith(".server")
    ]

    assert env["HF_HOME"] == "/cache/hf"
    assert set(volumes) == {"/cache", "/root/.cache/vllm", "/adapters"}


def test_the_server_start_fails_as_soon_as_vllm_exits() -> None:
    """The container is ready once vLLM listens, and fails if vLLM dies.

    A vLLM that exits on startup must not hold the GPU for the whole
    startup timeout before Modal marks the container failed.
    """
    dead = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])
    dead.wait()
    with pytest.raises(RuntimeError, match="exited with code 3"):
        serve.wait_until_listening(dead, 1)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        alive = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"]
        )
        try:
            serve.wait_until_listening(alive, listener.getsockname()[1])
        finally:
            alive.kill()
            alive.wait()


def test_training_writes_where_the_server_reads_on_the_same_gpu() -> None:
    """Each arm's run lands in the directory the server serves it from.

    The trainer keeps the repository paths of its script and data, since
    train_sft.py reads the data from its parent's parent. Each arm reads
    its own training set.
    """
    assert (trainer.GPU, trainer.SEEDS) == (serve.GPU, serve.SEEDS)
    assert (trainer.HF_CACHE_VOLUME, trainer.ADAPTER_VOLUME) == (
        serve.HF_CACHE_VOLUME,
        serve.ADAPTER_VOLUME,
    )
    assert PurePosixPath(trainer.CACHE_ROOT) == serve.CACHE_ROOT
    assert set(trainer.FILES) == {
        "training/train_sft.py",
        "data/train/v1/sft.jsonl.gz",
        "data/train/v1/sft-manifest.json",
        "data/train/lcs-v1/sft.jsonl.gz",
        "data/train/lcs-v1/sft-manifest.json",
    }
    assert all((_ROOT / name).is_file() for name in trainer.FILES)
    assert trainer.DATA_DIRS["sft"] == "data/train/v1"
    for arm, data in trainer.DATA_DIRS.items():
        for seed in serve.SEEDS:
            output = trainer.output_dir(seed, arm)
            served = serve.ADAPTER_ROOT / serve.adapter_dir(seed, arm)
            assert PurePosixPath(output) == served
            assert trainer.train_command(seed, arm)[1:] == [
                f"{trainer.REMOTE_ROOT}/training/train_sft.py",
                *("--seed", str(seed), "--data-dir", data),
                *("--output-dir", output),
            ]


def test_sampling_runs_the_served_stack_on_the_trained_adapters() -> None:
    """The sampler's image, GPU, caches and adapters are the server's.

    Only vLLM is pinned, so the image has the server's other packages as long
    as its first four steps are the server's, whose build Modal then reuses.
    ``training/sample_pool.py`` reads the package and its inputs from its
    parent's parent, so all of them keep their repository paths, and no two
    samplings write to one directory.
    """
    ours, theirs = (cast(Any, module).modal for module in (sampler, serve))
    steps = theirs.Image.mock_calls
    assert len(steps) == 4 and ours.Image.mock_calls[:4] == steps
    volumes = ours.Volume.from_name.call_args_list
    assert volumes and sorted(volumes) == sorted(
        theirs.Volume.from_name.call_args_list
    )
    assert (sampler.GPU, sampler.VLLM_VERSION, sampler.SEEDS) == (
        serve.GPU,
        serve.VLLM_VERSION,
        serve.SEEDS,
    )
    assert PurePosixPath(sampler.CACHE_ROOT) == serve.CACHE_ROOT
    assert (_ROOT / sampler.PACKAGE / "self_check.py").is_file()
    assert all(
        (_ROOT / name).is_file()
        for name in sampler.FILES
        if not name.startswith("docs/")
    )
    outputs = set[str]()
    for seed in serve.SEEDS:
        for fallback in (False, True):
            command = sampler.sample_command(seed, fallback)
            output = f"/adapters/{sampler.output_name(seed, fallback)}"
            outputs.add(output)
            served = serve.ADAPTER_ROOT / serve.adapter_dir(seed) / "adapter"
            assert command[1:] == [
                f"{sampler.REMOTE_ROOT}/training/sample_pool.py",
                *("--seed", str(seed), "--adapter", str(served)),
                *("--output-dir", output),
                *(["--fallback"] if fallback else []),
            ]
    assert len(outputs) == 6


def test_the_preference_arms_train_on_one_image_from_the_sft_adapters() -> None:
    """Both arms run on SFT's image and GPU, each from its seed's adapter.

    The image is built by the steps modal/train_sft.py's is, so the training
    lock alone sets its packages, and it holds both arms' files, so the six
    runs share it. Beside the scripts it holds what they read: the sampling
    prompts, each seed's pairs of the fallback sampling and the published
    adapters' digests. The scripts import the training stack and each other,
    never the evaluation package, which is not in the image. No two runs
    write to one directory, and none to an SFT run's: each writes to the
    one the server serves its arm and seed from.
    """
    ours, theirs = (cast(Any, module).modal for module in (preference, trainer))
    steps = theirs.Image.mock_calls[: -len(trainer.FILES)]
    assert len(steps) == 3
    assert ours.Image.mock_calls[: -len(preference.FILES)] == steps
    assert sorted(ours.Volume.from_name.call_args_list) == sorted(
        theirs.Volume.from_name.call_args_list
    )
    assert (preference.GPU, preference.SEEDS) == (serve.GPU, serve.SEEDS)
    assert PurePosixPath(preference.CACHE_ROOT) == serve.CACHE_ROOT
    scripts = {f"training/{script}" for script in preference.SCRIPTS.values()}
    modules = {name for name in preference.FILES if name.endswith(".py")}
    assert set(preference.SCRIPTS) == {"dpo", "control"}
    assert scripts < modules and len(scripts) == 2
    assert set(preference.FILES) - modules == {
        "data/train/sampling/prompts.jsonl.gz",
        "data/train/sampling/manifest.json",
        "docs/results/sft-v1/adapters.sha256",
        *(
            f"docs/results/preference/sampling-2/s{seed}/pairs.jsonl.gz"
            for seed in serve.SEEDS
        ),
    }
    assert all(
        (_ROOT / name).is_file()
        for name in preference.FILES
        if not name.startswith("docs/")
    )
    siblings = {Path(name).stem for name in modules}
    for name in modules:
        imported = _imports(_ROOT / name) - set(sys.stdlib_module_names)
        assert imported <= _TRAINING_STACK | siblings, name
    outputs = set[str]()
    for arm, script in preference.SCRIPTS.items():
        for seed in serve.SEEDS:
            output = preference.output_dir(arm, seed)
            outputs.add(output)
            start = serve.ADAPTER_ROOT / serve.adapter_dir(seed) / "adapter"
            assert preference.train_command(arm, seed)[1:] == [
                f"{preference.REMOTE_ROOT}/training/{script}",
                *("--seed", str(seed), "--adapter", str(start)),
                *("--output-dir", output),
            ]
    assert outputs == {
        str(serve.ADAPTER_ROOT / serve.adapter_dir(seed, arm))
        for arm in ("dpo", "ctl")
        for seed in serve.SEEDS
    }
    assert not outputs & {trainer.output_dir(seed) for seed in serve.SEEDS}


def test_a_rehearsal_is_the_run_command_under_a_directory_of_its_own() -> None:
    """A rehearsal runs a run's command with one flag and another directory.

    The directory is under the name the script asks a rehearsal's to have,
    and is neither a run's nor inside one, so no rehearsal can touch a run.
    """
    shared = ast.parse(
        (_ROOT / "training" / "preference_run.py").read_text("utf-8")
    )
    asked = [
        node.value
        for node in shared.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "REHEARSAL"
    ]
    assert [ast.literal_eval(value) for value in asked] == [
        preference.REHEARSAL
    ]
    runs = {
        preference.output_dir(arm, seed)
        for arm in preference.SCRIPTS
        for seed in serve.SEEDS
    }
    rehearsals = set[str]()
    for arm in preference.SCRIPTS:
        for seed in serve.SEEDS:
            run = preference.train_command(arm, seed)
            output = preference.output_dir(arm, seed, rehearsal=True)
            rehearsals.add(output)
            assert preference.train_command(arm, seed, rehearsal=True) == [
                *run[:-1],
                output,
                "--rehearsal",
            ]
            path = PurePosixPath(output)
            assert path.parent == serve.ADAPTER_ROOT / preference.REHEARSAL
            assert path.name == PurePosixPath(run[-1]).name
    parents = {str(PurePosixPath(output).parent) for output in rehearsals}
    assert len(rehearsals) == 6 and not (rehearsals | parents) & runs


def test_the_note_names_the_served_stack_and_usable_run_ids() -> None:
    """The self-served note records what the server runs, verbatim.

    Each run id it names is one the call step accepts, each prompt set it
    names is seeded under docs/results, and the freeze record admits the
    test one.
    """
    if not _NOTE.is_file():
        pytest.skip("the test image carries no docs/ tree")
    text = _NOTE.read_text("utf-8")
    run_ids = set(_RUN_ID.findall(text))
    result_dir = cast(re.Pattern[str], getattr(model_run, "_RESULT_DIR"))

    for value in (
        serve.MODEL_ID,
        serve.MODEL_REVISION,
        f"vLLM {serve.VLLM_VERSION}",
        f"one {serve.GPU}",
        serve.THINKING_OFF,
        *(
            serve.adapter_name(seed, arm)
            for arm in serve.ARMS
            for seed in serve.SEEDS
        ),
    ):
        assert value in text, value
    assert len(run_ids) >= 8
    assert all(result_dir.fullmatch(run_id) for run_id in run_ids)
    for split in ("dev", "test"):
        prepare = _ROOT / "docs" / "results" / f"{split}-qwen3-1.7b-2026-10-07"
        assert prepare.name in run_ids
        held_out.admit_prepare(split, (prepare / "prepare.json").read_bytes())
