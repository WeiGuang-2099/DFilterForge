"""Answer the training and pool prompts with one SFT seed's adapter.

``docs/decisions/preference-stage.md`` (Sampling) registers every setting
here. In order, this script checks the adapter's digests, answers the 40 dev
C4 prompts and stops unless they agree with the served answers
(``dfilterforge.self_check``), decodes every prompt once greedily for the
memorisation ladder, and draws the samples. The fallback reads the paired
pool's prompts alone and has no greedy pass. ``modal/sample_pool.py`` runs it
on the self-served stack's GPU type and image.

It writes ``self_check.jsonl``, ``greedy.jsonl``, ``samples.jsonl`` and, last,
``run_manifest.json``. Every answer's line carries the digest of the prompt
the engine read, which training compares with its own render. A directory
without the manifest is a run the platform stopped: nothing reads it, and the
next start removes it and begins again. Exit 0 when the run is complete, 3
when the self-check stopped it.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator, Sequence
from dataclasses import asdict
from datetime import datetime
from datetime import timezone
import gzip
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, NamedTuple, Protocol

from dfilterforge.self_check import self_check

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "data" / "train" / "sampling"
RESULTS = ROOT / "docs" / "results"
# training/train_sft.py's model, revision, seeds and LoRA rank.
MODEL = "Qwen/Qwen3-1.7B"
REVISION = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"
SEEDS = (17, 42, 2026)
LORA_RANK = 16
# The adapter's files whose digests are published.
ADAPTER_FILES = ("adapter_model.safetensors", "adapter_config.json")
LIBRARIES = ("vllm", "torch", "transformers", "tokenizers", "xgrammar")
# Every sampling field but the count, the temperature and the seed. Each is
# passed, so the model's generation_config.json fills none.
SETTINGS = {
    "top_p": 1.0,
    "top_k": 0,
    "min_p": 0.0,
    "repetition_penalty": 1.0,
    "presence_penalty": 0.0,
    "frequency_penalty": 0.0,
    "max_tokens": 2048,
}
# Sampling: samples per prompt and temperature, and the registered fallback.
FIRST = (8, 0.8)
FALLBACK = (16, 1.0)
# The prompts pairs can come from, the only ones the fallback answers.
PAIRED = "paired"
# Greedy decoding draws nothing; the served rows sent this seed.
GREEDY_SEED = 17
# Prompts handed to the engine at once, so that a long run logs its pace.
CHUNK = 512
MANIFEST = "run_manifest.json"
EXIT_STOPPED = 3

Messages = list[dict[str, str]]


class Ask(NamedTuple):
    """One prompt and how to decode it."""

    messages: Messages
    temperature: float
    samples: int
    seed: int


class Answer(NamedTuple):
    """One decoded answer.

    Attributes:
        text: The answer without its stop token.
        finish_reason: ``stop``, or ``length`` at the token cap.
        tokens: Its length in tokens, the stop token included.
        prompt_tokens: The length of the prompt the engine read.
        prompt_sha256: That prompt's :func:`prompt_digest`.
    """

    text: str
    finish_reason: str
    tokens: int
    prompt_tokens: int
    prompt_sha256: str


class Engine(Protocol):
    """What this script needs of an inference engine.

    Attributes:
        fingerprint: vLLM's version and a hash of the engine's configuration,
            as the server reports it with every answer.
        device: The GPU's name and driver.
    """

    fingerprint: str
    device: str

    def answer(self, asks: Sequence[Ask]) -> list[list[Answer]]:
        """Decodes each ask; returns its answers in the engine's order."""

    def close(self) -> None:
        """Ends the engine, which would otherwise keep the GPU billed."""


def prompt_digest(token_ids: Sequence[int]) -> str:
    """The SHA-256 of a prompt's token ids, written as a JSON list."""
    return hashlib.sha256(json.dumps(list(token_ids)).encode()).hexdigest()


class Vllm:
    """vLLM as ``vllm serve`` runs it for the served rows, with one adapter.

    The server adds thinking off, the adapter and the output bound to each
    request itself; an offline call has to pass them. A misspelled template
    argument is dropped without an error, which is why the self-check also
    compares each prompt's token count with the served one.
    """

    def __init__(self, adapter: Path, seed: int) -> None:
        """Starts the engine and loads the adapter (GPU only).

        Raises:
            SystemExit: If the adapter does not load.
        """
        # As ``vllm serve`` starts its engine; vLLM reads it at the start.
        os.environ["VLLM_WORKER_MULTIPROC_METHOD"] = "spawn"
        # pylint: disable=import-outside-toplevel
        import vllm
        from vllm.entrypoints.openai import fingerprint
        from vllm.lora.request import LoRARequest

        self._vllm = vllm
        self.device = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version",
                "--format=csv,noheader",
            ],
            capture_output=True,
            check=True,
            text=True,
        ).stdout.strip()
        self._engine = vllm.LLM(
            model=MODEL,
            revision=REVISION,
            tokenizer_revision=REVISION,
            dtype="bfloat16",
            enable_lora=True,
            max_lora_rank=LORA_RANK,
            # The server's default on this GPU; an offline engine's is 8,192.
            max_num_batched_tokens=2048,
        )
        try:
            self.fingerprint = fingerprint.build_system_fingerprint(
                self._engine.llm_engine.vllm_config
            )
            self._adapter = LoRARequest(f"sft-s{seed}", 1, str(adapter))
            if not self._engine.llm_engine.add_lora(self._adapter):
                raise SystemExit(f"{adapter} did not load")
        except BaseException:
            self.close()
            raise

    def _settings(self, ask: Ask) -> Any:
        structured = self._vllm.sampling_params.StructuredOutputsParams
        return self._vllm.SamplingParams(
            n=ask.samples,
            temperature=ask.temperature,
            seed=ask.seed,
            structured_outputs=structured(json_object=True),
            **SETTINGS,
        )

    def answer(self, asks: Sequence[Ask]) -> list[list[Answer]]:
        """Decodes the asks as one batch."""
        outputs = self._engine.chat(
            [ask.messages for ask in asks],
            [self._settings(ask) for ask in asks],
            use_tqdm=False,
            lora_request=self._adapter,
            chat_template_kwargs={"enable_thinking": False},
        )
        answers: list[list[Answer]] = []
        for output in outputs:
            prompt = output.prompt_token_ids
            read = (len(prompt), prompt_digest(prompt))
            answers.append(
                [
                    Answer(
                        found.text,
                        found.finish_reason,
                        len(found.token_ids),
                        *read,
                    )
                    for found in output.outputs
                ]
            )
        return answers

    def close(self) -> None:
        """Ends the engine's process, which Python would wait for at exit."""
        self._engine.llm_engine.engine_core.shutdown()


def make_engine(adapter: Path, seed: int) -> Engine:
    """Starts the engine the tests replace."""
    return Vllm(adapter, seed)


def first_seed(seed: int, fallback: bool) -> int:
    """The sampling seed of the first prompt's first answer.

    The engine gives a prompt's n-th answer the prompt's seed plus n, and
    prompts are 16 seeds apart, so 2 ** 20 leaves room for 65,536 prompts and
    no two answers of any adapter or sampling share a seed.
    """
    return (2 * SEEDS.index(seed) + fallback) << 20


def load_prompts() -> tuple[str, list[dict[str, Any]]]:
    """Reads every prompt and the digest of their lines.

    Raises:
        SystemExit: If the lines are not the ones their manifest names.
    """
    lines = gzip.decompress((PROMPTS / "prompts.jsonl.gz").read_bytes())
    manifest = json.loads((PROMPTS / "manifest.json").read_text("utf-8"))
    digest = hashlib.sha256(lines).hexdigest()
    if digest != manifest["files"]["prompts.jsonl"]:
        raise SystemExit("prompts.jsonl.gz does not match its manifest")
    return digest, [json.loads(line) for line in lines.splitlines()]


def adapter_digests(adapter: Path, seed: int) -> dict[str, str]:
    """The digests of the adapter's files, by name.

    Raises:
        SystemExit: If a file is not the published one.
    """
    listed = (RESULTS / "sft-v1" / "adapters.sha256").read_text("utf-8")
    published = {
        path: digest for digest, path in map(str.split, listed.splitlines())
    }
    found: dict[str, str] = {}
    for file in ADAPTER_FILES:
        name = f"sft-v1-s{seed}/adapter/{file}"
        found[file] = hashlib.sha256((adapter / file).read_bytes()).hexdigest()
        if found[file] != published[name]:
            raise SystemExit(f"{adapter / file} is not the published {name}")
    return found


def dev_items(
    seed: int,
) -> tuple[list[str], list[Messages], list[dict[str, Any]]]:
    """The 40 dev C4 items, their prompts and the served completions."""
    prepared = RESULTS / "dev-qwen3-1.7b-2026-10-07" / "prepared" / "C4.json"
    served = RESULTS / f"dev-qwen3-1.7b-sft-s{seed}-2026-10-07" / "completions"
    prompts = json.loads(prepared.read_text("utf-8"))["prompts"]
    replies = json.loads((served / "C4.json").read_text("utf-8"))["completions"]
    names = [prompt["item_id"] for prompt in prompts]
    if names != [reply["item_id"] for reply in replies]:
        raise SystemExit("the served dev answers are not the prepared items'")
    return (
        names,
        [prompt["messages"] for prompt in prompts],
        replies,
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(path: Path, rows: Iterator[dict[str, Any]]) -> int:
    """Writes one JSON object per line and returns how many."""
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=True) + "\n")
            count += 1
    return count


def _decode(
    engine: Engine,
    rows: Sequence[dict[str, Any]],
    samples: int,
    temperature: float,
    seed: int,
) -> Iterator[dict[str, Any]]:
    """Yields each row's answers in the prompts' order, a chunk at a time.

    ``seed`` is the first prompt's; a greedy pass sends it with every prompt.
    """
    started = time.monotonic()
    for start in range(0, len(rows), CHUNK):
        chunk = rows[start : start + CHUNK]
        asks = [
            Ask(
                row["messages"],
                temperature,
                samples,
                seed + (start + offset) * FALLBACK[0] if temperature else seed,
            )
            for offset, row in enumerate(chunk)
        ]
        for row, ask, found in zip(
            chunk, asks, engine.answer(asks), strict=True
        ):
            for number, answer in enumerate(found, 1):
                yield {
                    "id": row["id"],
                    "number": number,
                    "seed": ask.seed + (number - 1 if temperature else 0),
                } | answer._asdict()
        done = start + len(chunk)
        spent = (time.monotonic() - started) / 60
        print(
            f"temperature {temperature}: {done} of {len(rows)} prompts in"
            f" {spent:.1f} min, {spent * (len(rows) - done) / done:.0f} min"
            " to go",
            flush=True,
        )


def run(
    engine: Engine,
    args: argparse.Namespace,
    rows: Sequence[dict[str, Any]],
    record: dict[str, Any],
) -> bool:
    """Runs the self-check and, if it passes, decodes the prompts.

    Args:
        engine: The engine, with the seed's adapter loaded.
        args: The command line; its output directory is empty.
        rows: The prompts to answer.
        record: What the caller adds to the run's manifest.

    Returns:
        Whether the self-check passed. It also fails if a dev prompt has
        another length than the one the server read, a prompt rendered wrong.
    """
    output: Path = args.output_dir
    names, prompts, replies = dev_items(args.seed)
    # One at a time, as the served rows were sent.
    found = [
        engine.answer([Ask(messages, 0.0, 1, GREEDY_SEED)])[0][0]
        for messages in prompts
    ]
    served = [reply["response_text"] for reply in replies]
    check = self_check([answer.text for answer in found], served)
    same_lengths = [answer.prompt_tokens for answer in found] == [
        reply["prompt_tokens"] for reply in replies
    ]
    passed = check.passed and same_lengths
    _write(
        output / "self_check.jsonl",
        (
            {"id": name, "served": was} | answer._asdict()
            for name, was, answer in zip(names, served, found, strict=True)
        ),
    )
    print(
        f"self-check {'passed' if passed else 'FAILED'}: {check}, prompt"
        f" lengths {'the same' if same_lengths else 'DIFFER'}",
        flush=True,
    )
    samples, temperature = FALLBACK if args.fallback else FIRST
    counts: dict[str, int] = {}
    if passed and not args.fallback:
        counts["greedy"] = _write(
            output / "greedy.jsonl",
            _decode(engine, rows, 1, 0.0, GREEDY_SEED),
        )
    if passed:
        start = first_seed(args.seed, args.fallback)
        counts["samples"] = _write(
            output / "samples.jsonl",
            _decode(engine, rows, samples, temperature, start),
        )
    document = record | {
        "schema_version": "sampling-run/1.0",
        "seed": args.seed,
        "sampling": 2 if args.fallback else 1,
        "model": {"id": MODEL, "revision": REVISION},
        "settings": SETTINGS | {"samples": samples, "temperature": temperature},
        "engine": engine.fingerprint,
        "served_engine": sorted(
            {reply["system_fingerprint"] for reply in replies}
        ),
        "device": engine.device,
        "self_check": asdict(check)
        | {"same_prompt_lengths": same_lengths, "passed": passed},
        "answers": counts,
        "files": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(output.glob("*.jsonl"))
        },
        "finished_at": _now(),
    }
    (output / MANIFEST).write_text(
        json.dumps(document, sort_keys=True) + "\n", "utf-8"
    )
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    """Samples one seed into an empty directory; returns the exit status."""
    parser = argparse.ArgumentParser(description="Sample one SFT seed.")
    parser.add_argument("--seed", type=int, choices=SEEDS, required=True)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--fallback", action="store_true")
    args = parser.parse_args(argv)
    finished = args.output_dir / MANIFEST
    if finished.exists():
        print(f"nothing to do: {finished} is a finished run's", flush=True)
        check = json.loads(finished.read_text("utf-8"))["self_check"]
        return 0 if check["passed"] else EXIT_STOPPED
    digest, rows = load_prompts()
    if args.fallback:
        rows = [row for row in rows if row["set"] == PAIRED]
    record = {
        "adapter": adapter_digests(args.adapter, args.seed),
        "libraries": {name: version(name) for name in LIBRARIES},
        "prompts_sha256": digest,
        "started_at": _now(),
    }
    if args.output_dir.exists():
        shutil.rmtree(args.output_dir)
    args.output_dir.mkdir(parents=True)
    engine = make_engine(args.adapter, args.seed)
    print(engine.fingerprint, engine.device, record["libraries"], flush=True)
    try:
        passed = run(engine, args, rows, record)
    finally:
        engine.close()
    return 0 if passed else EXIT_STOPPED


if __name__ == "__main__":
    sys.exit(main())
