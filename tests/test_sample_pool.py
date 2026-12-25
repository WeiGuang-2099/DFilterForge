"""training/sample_pool.py end to end, with an engine that needs no GPU."""

from __future__ import annotations

from collections.abc import Sequence
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_ANSWER = {
    "schema_version": "1.0",
    "status": "needs_clarification",
    "assumptions": [],
    "clarifying_question": "Which port?",
    "missing_slots": ["port"],
    "intent_ir": None,
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "sample_pool", _ROOT / "training" / "sample_pool.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("sample_pool cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sampler = _load()


class _Engine:
    """Answers a dev prompt with its own text and records every ask."""

    fingerprint = "vllm-0"
    device = "none"

    def __init__(self, right: bool = True, prompt_tokens: int = 7) -> None:
        self.right = right
        self.prompt = list(range(prompt_tokens))
        self.asks: list[Any] = []
        self.closed = False

    def answer(self, asks: Sequence[Any]) -> list[list[Any]]:
        """Returns as many answers as each ask wants."""
        self.asks += asks
        return [
            [
                sampler.Answer(
                    ask.messages[0]["content"] if self.right else "?",
                    "stop",
                    3,
                    len(self.prompt),
                    sampler.prompt_digest(self.prompt),
                )
                for _ in range(ask.samples)
            ]
            for ask in asks
        ]

    def close(self) -> None:
        """Records that the script ended the engine."""
        self.closed = True


@pytest.fixture(name="argv")
def fixture_argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Inputs for seed 17: forty dev items, three prompts and an adapter.

    The second of the three prompts is a paired row's.
    """
    monkeypatch.setattr(sampler, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(sampler, "PROMPTS", tmp_path / "sampling")
    monkeypatch.setattr(sampler, "CHUNK", 2)
    # The test image has no vLLM.
    monkeypatch.setattr(sampler, "LIBRARIES", ("pydantic",))

    def write(path: str, data: bytes) -> str:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    texts = [
        json.dumps(_ANSWER | {"clarifying_question": f"Which port, {n}?"})
        for n in range(40)
    ]
    prompts = [
        {"item_id": f"mei-{n}", "messages": [{"role": "user", "content": text}]}
        for n, text in enumerate(texts)
    ]
    replies = [
        {
            "item_id": f"mei-{n}",
            "response_text": text,
            "prompt_tokens": 7,
            "system_fingerprint": "vllm-served",
        }
        for n, text in enumerate(texts)
    ]
    write(
        "results/dev-qwen3-1.7b-2026-10-07/prepared/C4.json",
        json.dumps({"prompts": prompts}).encode(),
    )
    write(
        "results/dev-qwen3-1.7b-sft-s17-2026-10-07/completions/C4.json",
        json.dumps({"completions": replies}).encode(),
    )
    lines = "".join(
        json.dumps(
            {
                "set": group,
                "id": f"row-{n}",
                "messages": [{"role": "user", "content": f"Request {n}"}],
            }
        )
        + "\n"
        for n, group in enumerate(("v1", "paired", "held_out"))
    ).encode()
    write("sampling/prompts.jsonl.gz", gzip.compress(lines, mtime=0))
    digest = hashlib.sha256(lines).hexdigest()
    write(
        "sampling/manifest.json",
        json.dumps({"files": {"prompts.jsonl": digest}}).encode(),
    )
    listed = "".join(
        f"{write(f'adapter/{file}', file.encode())}  sft-v1-s17/adapter/{file}\n"
        for file in sampler.ADAPTER_FILES
    )
    write("results/sft-v1/adapters.sha256", listed.encode())
    return [
        "--seed",
        "17",
        "--adapter",
        str(tmp_path / "adapter"),
        "--output-dir",
        str(tmp_path / "out"),
    ]


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _use(monkeypatch: pytest.MonkeyPatch, engine: _Engine) -> None:
    def make(_adapter: Path, _seed: int) -> _Engine:
        return engine

    monkeypatch.setattr(sampler, "make_engine", make)


def test_a_seed_that_agrees_with_the_server_is_sampled(
    argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _Engine()
    _use(monkeypatch, engine)
    out = tmp_path / "out"
    out.mkdir()
    (out / "samples.jsonl").write_text("a stopped run's", "utf-8")

    assert sampler.main(argv) == 0
    assert engine.closed

    samples = _lines(out / "samples.jsonl")
    assert [(row["id"], row["number"]) for row in samples] == [
        (f"row-{row}", number) for row in range(3) for number in range(1, 9)
    ]
    assert len({row["seed"] for row in samples}) == 24
    # Training compares its own render of a prompt with this digest.
    assert {row["prompt_sha256"] for row in samples} == {
        hashlib.sha256(b"[0, 1, 2, 3, 4, 5, 6]").hexdigest()
    }
    firsts = [sampler.first_seed(s, f) for s in sampler.SEEDS for f in (0, 1)]
    assert len(set(firsts)) == 6
    assert min(b - a for a, b in zip(firsts, firsts[1:])) >= 16 * 10_000
    assert [row["id"] for row in _lines(out / "greedy.jsonl")] == [
        "row-0",
        "row-1",
        "row-2",
    ]
    # The self-check and the ladder are greedy, and only then come samples.
    assert [ask.temperature for ask in engine.asks] == [0.0] * 43 + [0.8] * 3
    manifest = json.loads((out / "run_manifest.json").read_text("utf-8"))
    assert manifest["self_check"]["equal"] == 40
    assert manifest["self_check"]["parsed"] == 40
    assert manifest["answers"] == {"greedy": 3, "samples": 24}
    assert manifest["engine"] == "vllm-0"
    assert manifest["served_engine"] == ["vllm-served"]
    assert manifest["settings"]["samples"] == 8
    written = (out / "samples.jsonl").read_bytes()
    assert manifest["files"]["samples.jsonl"] == (
        hashlib.sha256(written).hexdigest()
    )
    # Started again, a finished run costs nothing and keeps its files.
    asked = len(engine.asks)
    assert sampler.main(argv) == 0
    assert len(engine.asks) == asked
    assert (out / "samples.jsonl").read_bytes() == written


def test_the_fallback_asks_the_paired_prompts_alone(
    argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _Engine()
    _use(monkeypatch, engine)

    assert sampler.main([*argv, "--fallback"]) == 0

    samples = _lines(tmp_path / "out" / "samples.jsonl")
    assert [(row["id"], row["number"]) for row in samples] == [
        ("row-1", number) for number in range(1, 17)
    ]
    assert not (tmp_path / "out" / "greedy.jsonl").exists()
    assert [ask.temperature for ask in engine.asks] == [0.0] * 40 + [1.0]


@pytest.mark.parametrize(
    "engine", [_Engine(right=False), _Engine(prompt_tokens=11)]
)
def test_a_seed_that_does_not_is_not_sampled(
    engine: _Engine,
    argv: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Other answers stop it, and so does a prompt of another length."""
    _use(monkeypatch, engine)

    assert sampler.main(argv) == 3
    assert engine.closed

    out = tmp_path / "out"
    assert not (out / "samples.jsonl").exists()
    assert len(_lines(out / "self_check.jsonl")) == 40
    manifest = json.loads((out / "run_manifest.json").read_text("utf-8"))
    assert manifest["self_check"]["passed"] is False
    assert sampler.main(argv) == 3


def test_vllm_gets_every_registered_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wrapper's own code, over stubs of vLLM and nvidia-smi."""
    vllm = MagicMock()
    for name in (
        "vllm",
        "vllm.entrypoints",
        "vllm.entrypoints.openai",
        "vllm.lora",
        "vllm.lora.request",
    ):
        monkeypatch.setitem(sys.modules, name, vllm)
    monkeypatch.setattr(sampler.subprocess, "run", MagicMock())
    monkeypatch.setenv("VLLM_WORKER_MULTIPROC_METHOD", "fork")
    engine = vllm.LLM.return_value
    decoded = SimpleNamespace(
        text="{}", finish_reason="stop", token_ids=[8, 9, 10]
    )
    engine.chat.return_value = [
        SimpleNamespace(prompt_token_ids=[1, 2], outputs=[decoded, decoded])
    ]
    messages = [{"role": "user", "content": "Request"}]

    wrapped = sampler.Vllm(tmp_path, 17)
    answers = wrapped.answer([sampler.Ask(messages, 0.8, 2, 5)])
    wrapped.close()

    digest = hashlib.sha256(b"[1, 2]").hexdigest()
    assert answers == [[("{}", "stop", 3, 2, digest)] * 2]
    assert vllm.LLM.call_args.kwargs["dtype"] == "bfloat16"
    assert vllm.LLM.call_args.kwargs["revision"] == sampler.REVISION
    assert vllm.LoRARequest.call_args.args == ("sft-s17", 1, str(tmp_path))
    assert engine.chat.call_args.kwargs == {
        "use_tqdm": False,
        "lora_request": vllm.LoRARequest.return_value,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    structured = vllm.sampling_params.StructuredOutputsParams
    assert structured.call_args.kwargs == {"json_object": True}
    assert vllm.SamplingParams.call_args.kwargs == {
        "n": 2,
        "temperature": 0.8,
        "seed": 5,
        "structured_outputs": structured.return_value,
        "top_p": 1.0,
        "top_k": 0,
        "min_p": 0.0,
        "repetition_penalty": 1.0,
        "presence_penalty": 0.0,
        "frequency_penalty": 0.0,
        "max_tokens": 2048,
    }
    engine.llm_engine.engine_core.shutdown.assert_called_once_with()


def test_an_adapter_that_is_not_the_published_one_is_refused(
    argv: list[str], tmp_path: Path
) -> None:
    path = tmp_path / "adapter" / "adapter_model.safetensors"
    path.write_bytes(b"other weights")

    with pytest.raises(SystemExit, match="is not the published"):
        sampler.main(argv)
    assert not (tmp_path / "out").exists()
