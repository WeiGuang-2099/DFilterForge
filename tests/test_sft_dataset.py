"""The SFT set holds the prompts scoring sends and rebuilds byte for byte.

This is the message half of the train/serve parity: each training row's
messages are what ``scripts/model_run.py prepare`` sends for a C4 request.
The chat-template half, the tokens those messages become with thinking
off, is training/tests/test_parity.py in the training image.
"""

from __future__ import annotations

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
from dfilterforge.generation import parse_typed_ir_response
from dfilterforge.generation import PreparedBatchV1
from dfilterforge.intent_ir import GenerationResultV1
from dfilterforge.intent_ir import IntentIrV1
from dfilterforge.intent_ir import walk_predicates

_ROOT = Path(__file__).resolve().parents[1]
_DATA = _ROOT / "data" / "train" / "v1"
_INPUT_PREFIX = "INPUT_JSON\n"
_IMAGE = pytest.mark.skipif(
    not DEFAULT_CATALOG_PATH.is_file(),
    reason="needs the frozen catalog and tshark of the test image",
)


def _load(script: str, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        name, _ROOT / "scripts" / f"{script}.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{script} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sft_dataset = _load("sft_dataset", "sft_dataset")
# A name of its own, so test_model_run's module and its patches stay apart.
model_run = _load("model_run", "sft_parity_model_run")


def _jsonl(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines()]


def _rows(directory: Path) -> list[dict[str, Any]]:
    packed = (directory / sft_dataset.DATA).read_bytes()
    return _jsonl(gzip.decompress(packed).decode("utf-8"))


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    """The JSON a row's user message shows the model."""
    return json.loads(row["messages"][1]["content"][len(_INPUT_PREFIX) :])


def test_every_completion_is_its_rows_target_to_the_scorer() -> None:
    lines = gzip.decompress((_DATA / sft_dataset.DATA).read_bytes())
    manifest = json.loads((_DATA / sft_dataset.MANIFEST).read_text("utf-8"))
    assert hashlib.sha256(lines).hexdigest() == (
        manifest["files"][sft_dataset.LINES]
    )
    rows = _jsonl(lines.decode("utf-8"))
    train = _jsonl((_DATA / "train.jsonl").read_text("utf-8"))
    assert [row["id"] for row in rows] == [row["id"] for row in train]
    assert manifest["rows"] == len(rows) == 1299
    for row, source in zip(rows, train, strict=True):
        target = GenerationResultV1.model_validate(source["target"])
        assert parse_typed_ir_response(row["completion"]) == target
        assert row["status"] == target.status.value
        assert list(json.loads(row["completion"]))[:2] == [
            "schema_version",
            "status",
        ]


def test_the_manifest_counts_ready_targets_past_the_field_list() -> None:
    manifest = json.loads((_DATA / sft_dataset.MANIFEST).read_text("utf-8"))
    rows = _jsonl(
        gzip.decompress((_DATA / sft_dataset.DATA).read_bytes()).decode()
    )
    past = 0
    for row in rows:
        ir = parse_typed_ir_response(row["completion"]).intent_ir
        if ir is None:
            continue
        shown = json.loads(row["messages"][1]["content"][len(_INPUT_PREFIX) :])
        listed = {field["abbreviation"] for field in shown["retrieved_fields"]}
        used = {
            predicate.field for _, predicate in walk_predicates(ir.expression)
        }
        if not used <= listed:
            past += 1
    assert manifest["ready_with_unretrieved_field"] == past == 540


def test_the_consistent_set_changes_only_lists_that_lack_a_field() -> None:
    """And it changes them as the list-consistency note says."""
    train = _jsonl((_DATA / "train.jsonl").read_text("utf-8"))
    changed = 0
    for source, old, new in zip(
        train, _rows(_DATA), _rows(sft_dataset.CONSISTENT_DIR), strict=True
    ):
        intent = IntentIrV1.model_validate(source["ir"])
        needed = {p.field for _, p in walk_predicates(intent.expression)}
        before, after = _payload(old), _payload(new)
        shown, lists = before["retrieved_fields"], after["retrieved_fields"]
        assert after | {"retrieved_fields": shown} == before
        assert new["messages"][0] == old["messages"][0]
        assert new | {"messages": old["messages"]} == old
        assert [field["rank"] for field in lists] == list(range(1, 17))

        kept = [field["abbreviation"] for field in shown]
        listed = [field["abbreviation"] for field in lists]
        missing = needed.difference(kept)
        spare = [name for name in kept if name not in needed]
        left = spare[: len(spare) - len(missing)]
        # The lowest-ranked spare ones left, and the others keep their order.
        assert [name for name in listed if name not in missing] == [
            name for name in kept if name in needed or name in left
        ]
        assert needed <= set(listed)
        assert missing or lists == shown
        changed += bool(missing)
    manifest = json.loads(
        (sft_dataset.CONSISTENT_DIR / sft_dataset.MANIFEST).read_text("utf-8")
    )
    assert manifest["lists_completed"] == changed == 681
    assert manifest["ready_with_unretrieved_field"] == 0


@_IMAGE
def test_train_prompts_are_the_prompts_scoring_prepares(
    tmp_path: Path,
) -> None:
    prepared = tmp_path / "dev-parity"
    argv = ["prepare", "--output-dir", str(prepared)]
    assert model_run.main([*argv, "--source-revision", "parity"]) == 0
    scored = PreparedBatchV1.model_validate_json(
        (prepared / "prepared" / "C4.json").read_text("utf-8")
    ).prompts
    items = [
        (
            prompt.item_id,
            json.loads(prompt.messages[1].content[len(_INPUT_PREFIX) :])[
                "intent"
            ],
        )
        for prompt in scored
    ]
    assert sft_dataset.c4_prompts(items, "dev") == scored
    first = _jsonl(
        gzip.decompress((_DATA / sft_dataset.DATA).read_bytes()).decode()
    )[0]
    assert first["messages"][0]["content"] == scored[0].messages[0].content


@_IMAGE
@pytest.mark.parametrize("lists", ["ranked", "consistent"])
def test_the_committed_set_is_its_rebuild(lists: str) -> None:
    assert sft_dataset.main(["--check", "--lists", lists]) == 0
