"""Write every prompt the preference stage's sampling session answers.

A v1 row keeps the prompt SFT trained on, from ``sft.jsonl.gz``. A pool row
gets the C4 prompt ``scripts/sft_dataset.py`` builds for its request, which
is the one scoring's prepare would build. A line holds its row's id, its
prompt and its set, ``v1`` or the pool's two sides, so no label can reach the
sampler with it.

``prompts.jsonl.gz`` is committed (gzip, no timestamp) beside
``manifest.json``, which counts the rows of each set and records the digest
of the uncompressed lines; the sampler refuses lines that do not match it.
``--check`` rebuilds both and compares them. Runs where the frozen catalog
is, which is the test image. Exit 0 on success, 1 on a mismatch, 2 on an
execution failure.
"""

# The builders load a sibling script and report errors in the same lines.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

from dfilterforge.canonical import canonical_json
from dfilterforge.errors import DFilterForgeError

TRAIN = Path(__file__).resolve().parents[1] / "data" / "train"
OUTPUT_DIR = TRAIN / "sampling"
POOL = "pool-v1"
DATA = "prompts.jsonl.gz"
LINES = "prompts.jsonl"
MANIFEST = "manifest.json"


def _load_sft_dataset() -> ModuleType:
    path = Path(__file__).resolve().parent / "sft_dataset.py"
    spec = importlib.util.spec_from_file_location("sft_dataset", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("sft_dataset.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sft_dataset = _load_sft_dataset()


def _v1() -> list[dict[str, Any]]:
    """The prompts SFT trained on, in file order."""
    packed = (TRAIN / "v1" / sft_dataset.DATA).read_bytes()
    rows = map(json.loads, gzip.decompress(packed).decode().splitlines())
    return [
        {"set": "v1", "id": row["id"], "messages": row["messages"]}
        for row in rows
    ]


def _pool() -> list[dict[str, Any]]:
    """The pool's prompts, in file order, each under its row's side."""
    lines = (TRAIN / POOL / "pool.jsonl").read_text("utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    prompts = sft_dataset.c4_prompts(
        [(row["id"], row["request"]) for row in rows], "train"
    )
    return [
        {
            "set": row["side"],
            "id": prompt.item_id,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in prompt.messages
            ],
        }
        for row, prompt in zip(rows, prompts, strict=True)
    ]


def build() -> dict[str, bytes]:
    """Returns the two files by name."""
    rows = [*_v1(), *_pool()]
    lines = "".join(canonical_json(row) + "\n" for row in rows).encode("utf-8")
    manifest = {
        "schema_version": "sampling-prompts/1.0",
        "condition": "C4",
        "rows": dict(Counter(row["set"] for row in rows)),
        "files": {LINES: hashlib.sha256(lines).hexdigest()},
    }
    return {
        DATA: gzip.compress(lines, compresslevel=9, mtime=0),
        MANIFEST: (canonical_json(manifest) + "\n").encode("utf-8"),
    }


def _unpacked(name: str, content: bytes) -> bytes:
    """What a check compares: a zlib may pack the same lines differently."""
    return gzip.decompress(content) if name == DATA else content


def main(argv: Sequence[str] | None = None) -> int:
    """Builds or checks the prompts; returns the exit status."""
    parser = argparse.ArgumentParser(description="Build the sampling prompts.")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        files = build()
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    if args.check:
        stale = [
            name
            for name, content in files.items()
            if _unpacked(name, (OUTPUT_DIR / name).read_bytes())
            != _unpacked(name, content)
        ]
        print(f"differs: {', '.join(stale)}" if stale else "unchanged")
        return 1 if stale else 0
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (OUTPUT_DIR / name).write_bytes(content)
    print(files[MANIFEST].decode().strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
