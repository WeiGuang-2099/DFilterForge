"""The pairs one preference run trains on, each beside its prompt.

``docs/decisions/preference-stage.md`` (Pairs, Training) registers them: a
seed trains on its own pairs of the fallback sampling and on nothing else. A
committed pair holds its prompt's id, the digest of the token ids the sampler
read and the two answers verbatim. :func:`load` looks the prompt's messages
up by that id in the prompt set the sampler answered. Both trainers read
their rows here, so the two arms get the same pairs in the same order.

Only the standard library is imported: the training image has no evaluation
package, and the test image has no torch.
"""

from __future__ import annotations

from collections.abc import Sequence
import gzip
import hashlib
import json
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
# The prompts training/sample_pool.py answered, and their manifest.
PROMPTS = ROOT / "data" / "train" / "sampling"
# The fallback sampling. Nothing trains on sampling-1's pairs.
SAMPLING = ROOT / "docs" / "results" / "preference" / "sampling-2"
SEEDS = (17, 42, 2026)
# The side of the pool pairs come from; the held-out side trains nothing.
PAIRED = "paired"


class Row(NamedTuple):
    """One pair and its prompt.

    Attributes:
        id: The pool row both answers were sampled for.
        messages: The C4 request the sampler rendered.
        prompt_sha256: :func:`prompt_digest` of the tokens the sampler read.
        chosen: The passing answer, verbatim and without a stop token.
        rejected: The failing answer, likewise.
    """

    id: str
    messages: list[dict[str, str]]
    prompt_sha256: str
    chosen: str
    rejected: str


class Pairs(NamedTuple):
    """One seed's pairs.

    Attributes:
        file: The pairs' file, as a repository path.
        lines_sha256: The SHA-256 of its uncompressed lines.
        prompts_sha256: The SHA-256 of the prompt set's uncompressed lines.
        rows: The pairs in the file's order.
    """

    file: str
    lines_sha256: str
    prompts_sha256: str
    rows: list[Row]


def prompt_digest(token_ids: Sequence[int]) -> str:
    """The sampler's digest of a prompt: its token ids as a JSON list."""
    return hashlib.sha256(json.dumps(list(token_ids)).encode()).hexdigest()


def pairs_file(seed: int) -> Path:
    """Where one seed's pairs are committed."""
    return SAMPLING / f"s{seed}" / "pairs.jsonl.gz"


def load(seed: int) -> Pairs:
    """Reads one seed's pairs and the prompt of each.

    Raises:
        SystemExit: If the prompt set is not the one its manifest names, or
            a pair's prompt is not in the paired side of that set.
    """
    prompt_lines = gzip.decompress((PROMPTS / "prompts.jsonl.gz").read_bytes())
    manifest = json.loads((PROMPTS / "manifest.json").read_text("utf-8"))
    prompts_sha256 = hashlib.sha256(prompt_lines).hexdigest()
    if prompts_sha256 != manifest["files"]["prompts.jsonl"]:
        raise SystemExit("prompts.jsonl.gz does not match its manifest")
    messages = {
        prompt["id"]: prompt["messages"]
        for prompt in map(json.loads, prompt_lines.splitlines())
        if prompt["set"] == PAIRED
    }
    path = pairs_file(seed)
    lines = gzip.decompress(path.read_bytes())
    rows: list[Row] = []
    for pair in map(json.loads, lines.splitlines()):
        if pair["id"] not in messages:
            raise SystemExit(f"{pair['id']} is not a prompt of the paired pool")
        rows.append(
            Row(
                pair["id"],
                messages[pair["id"]],
                pair["prompt_sha256"],
                pair["chosen"],
                pair["rejected"],
            )
        )
    return Pairs(
        path.relative_to(ROOT).as_posix(),
        hashlib.sha256(lines).hexdigest(),
        prompts_sha256,
        rows,
    )
