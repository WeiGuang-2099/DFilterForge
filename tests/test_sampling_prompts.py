"""The sampler's prompts are SFT's and the pool's C4 prompts, and no label."""

from __future__ import annotations

from collections import Counter
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.catalog_runtime import DEFAULT_CATALOG_PATH

_ROOT = Path(__file__).resolve().parents[1]
_TRAIN = _ROOT / "data" / "train"
_INPUT_PREFIX = "INPUT_JSON\n"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "sft_dataset", _ROOT / "scripts" / "sft_dataset.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("sft_dataset cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _packed(path: Path) -> bytes:
    return gzip.decompress(path.read_bytes())


def _rows(data: bytes) -> list[dict[str, Any]]:
    return [json.loads(line) for line in data.decode("utf-8").splitlines()]


def _intent(row: dict[str, Any]) -> str:
    """The request in a prompt's user message."""
    content = row["messages"][1]["content"]
    return json.loads(content.removeprefix(_INPUT_PREFIX))["intent"]


@pytest.fixture(name="prompts", scope="module")
def fixture_prompts() -> list[dict[str, Any]]:
    """The committed prompts, once their digest is checked."""
    data = _packed(_TRAIN / "sampling" / "prompts.jsonl.gz")
    manifest = json.loads(
        (_TRAIN / "sampling" / "manifest.json").read_text("utf-8")
    )
    assert hashlib.sha256(data).hexdigest() == (
        manifest["files"]["prompts.jsonl"]
    )
    rows = _rows(data)
    # A label here would reach the sampler with the prompt.
    assert all(set(row) == {"set", "id", "messages"} for row in rows)
    assert Counter(row["set"] for row in rows) == manifest["rows"]
    return rows


def test_v1_rows_keep_the_prompts_sft_trained_on(
    prompts: list[dict[str, Any]],
) -> None:
    trained = _rows(_packed(_TRAIN / "v1" / "sft.jsonl.gz"))

    assert [
        (row["id"], row["messages"]) for row in prompts if row["set"] == "v1"
    ] == [(row["id"], row["messages"]) for row in trained]


@pytest.mark.skipif(
    not DEFAULT_CATALOG_PATH.is_file(),
    reason="needs the frozen catalog of the test image",
)
def test_pool_rows_get_the_c4_prompt_of_their_request(
    prompts: list[dict[str, Any]],
) -> None:
    pool = _rows((_TRAIN / "pool-v1" / "pool.jsonl").read_bytes())
    built = [row for row in prompts if row["set"] != "v1"]
    assert [(row["id"], row["set"], _intent(row)) for row in built] == [
        (row["id"], row["side"], row["request"]) for row in pool
    ]
    # Retrieval takes most of the time, so one row in 27 is built again.
    drawn = built[::27]
    rebuilt = _load().c4_prompts(
        [(row["id"], _intent(row)) for row in drawn], "train"
    )
    assert [
        [
            {"role": message.role, "content": message.content}
            for message in prompt.messages
        ]
        for prompt in rebuilt
    ] == [row["messages"] for row in drawn]
