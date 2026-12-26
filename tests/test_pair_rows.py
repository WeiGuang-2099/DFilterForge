"""training/pair_rows.py hands the trainers the committed pairs, only those.

The module imports the standard library alone, so it loads in the test
image, which has no torch. The trainers that read their rows from it are
tested in the training image (training/tests).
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

_ROOT = Path(__file__).resolve().parents[1]
_RESULTS = _ROOT / "docs" / "results" / "preference"
_MESSAGES = [
    {"role": "system", "content": "Answer in JSON."},
    {"role": "user", "content": "Which hosts sent DNS queries?"},
]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "pair_rows", _ROOT / "training" / "pair_rows.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("pair_rows cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pair_rows = _load()


def _lines(rows: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


def _pair(prompt: str) -> dict[str, Any]:
    return {
        "id": prompt,
        "prompt_sha256": "0" * 64,
        "chosen": '{"status":"ready"}',
        "rejected": '{"status":"needs_clarification"}',
    }


@pytest.fixture(name="tree")
def fixture_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A prompt set with one paired and one held-out prompt, and no pairs."""
    prompts = _lines(
        [
            {"id": "pool-0001", "set": "paired", "messages": _MESSAGES},
            {"id": "pool-0002", "set": "held_out", "messages": _MESSAGES},
            {"id": "train-0001", "set": "v1", "messages": _MESSAGES},
        ]
    )
    manifest = {"files": {"prompts.jsonl": hashlib.sha256(prompts).hexdigest()}}
    sampling = tmp_path / "data" / "train" / "sampling"
    sampling.mkdir(parents=True)
    (sampling / "prompts.jsonl.gz").write_bytes(gzip.compress(prompts))
    (sampling / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    monkeypatch.setattr(pair_rows, "ROOT", tmp_path)
    monkeypatch.setattr(pair_rows, "PROMPTS", sampling)
    monkeypatch.setattr(pair_rows, "SAMPLING", tmp_path / "sampling-2")
    return tmp_path


def _commit(tree: Path, seed: int, prompts: list[str]) -> bytes:
    lines = _lines([_pair(prompt) for prompt in prompts])
    path = tree / "sampling-2" / f"s{seed}" / "pairs.jsonl.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(lines))
    return lines


def test_a_pair_comes_with_the_prompt_of_its_id(tree: Path) -> None:
    """The messages are looked up by id; the pair's own fields are kept."""
    lines = _commit(tree, 17, ["pool-0001"])

    pairs = pair_rows.load(17)

    assert pairs.file == "sampling-2/s17/pairs.jsonl.gz"
    assert pairs.lines_sha256 == hashlib.sha256(lines).hexdigest()
    assert pairs.rows == [
        pair_rows.Row(
            "pool-0001",
            _MESSAGES,
            "0" * 64,
            '{"status":"ready"}',
            '{"status":"needs_clarification"}',
        )
    ]


@pytest.mark.parametrize("prompt", ["pool-0002", "train-0001", "pool-0999"])
def test_a_pair_outside_the_paired_pool_is_refused(
    tree: Path, prompt: str
) -> None:
    """The held-out side of the pool and SFT's own rows train no pair."""
    _commit(tree, 42, ["pool-0001", prompt])

    with pytest.raises(SystemExit, match=f"{prompt} is not a prompt"):
        pair_rows.load(42)


def test_prompts_other_than_the_manifest_s_are_refused(tree: Path) -> None:
    """The prompts must be the ones the sampler answered."""
    _commit(tree, 17, ["pool-0001"])
    path = tree / "data" / "train" / "sampling" / "prompts.jsonl.gz"
    path.write_bytes(
        gzip.compress(gzip.decompress(path.read_bytes()) + b"{}\n")
    )

    with pytest.raises(SystemExit, match="does not match its manifest"):
        pair_rows.load(17)


def test_each_seed_trains_on_its_own_pairs_of_the_fallback_sampling() -> None:
    """The committed pairs load whole, in the file's order, and only they.

    The counts are the ones the fallback's readings publish, and no pair of
    a seed is read from another seed's file or from the first sampling.
    """
    if not _RESULTS.is_dir():
        pytest.skip("the test image carries no docs/ tree")
    readings = json.loads(
        (_RESULTS / "sampling-2" / "readings.json").read_text("utf-8")
    )
    lines = gzip.decompress(
        (
            _ROOT / "data" / "train" / "sampling" / "prompts.jsonl.gz"
        ).read_bytes()
    )
    prompts = {
        prompt["id"]: prompt for prompt in map(json.loads, lines.splitlines())
    }

    assert pair_rows.SEEDS == tuple(sorted(map(int, readings["seeds"])))
    assert readings["enough_pairs"] is True
    for seed in pair_rows.SEEDS:
        path = _RESULTS / "sampling-2" / f"s{seed}" / "pairs.jsonl.gz"
        committed = [
            json.loads(line)
            for line in gzip.decompress(path.read_bytes()).splitlines()
        ]

        pairs = pair_rows.load(seed)

        assert pairs.file == path.relative_to(_ROOT).as_posix()
        assert len(pairs.rows) == readings["seeds"][str(seed)]["pairs"]
        assert len({row.id for row in pairs.rows}) == len(pairs.rows)
        assert [
            (row.id, row.prompt_sha256, row.chosen, row.rejected)
            for row in pairs.rows
        ] == [
            (
                pair["id"],
                pair["prompt_sha256"],
                pair["chosen"],
                pair["rejected"],
            )
            for pair in committed
        ]
        for row in pairs.rows:
            assert prompts[row.id]["set"] == "paired"
            assert row.messages == prompts[row.id]["messages"]
