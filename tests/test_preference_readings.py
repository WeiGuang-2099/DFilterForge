"""Labelling and reading a small sampler output end to end."""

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

from dfilterforge.canonical import canonical_json

_ROOT = Path(__file__).resolve().parents[1]
_TRAIN = _ROOT / "data" / "train"
_LINUX = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Runner requires a Linux container",
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "preference_readings", _ROOT / "scripts" / "preference_readings.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("preference_readings cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


readings = _load()
pool_labels = readings.pool_labels


def _write(path: Path, rows: list[dict[str, Any]]) -> str:
    """Writes JSON lines and returns their digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(canonical_json(row) + "\n" for row in rows).encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _sampled(
    folder: Path,
    seed: int,
    sampling: int,
    answers: dict[str, list[str]],
    cut: str = "",
) -> None:
    """Writes one seed's sampler output, each row's prompt named after it.

    Without answers it is the output of a run that its self-check stopped.
    The token cap ended every answer that reads ``cut``.
    """

    def line(name: str, number: int, text: str) -> dict[str, Any]:
        return {
            "id": name,
            "number": number,
            "text": text,
            "finish_reason": "length" if text == cut else "stop",
            "prompt_sha256": f"prompt of {name}",
        }

    rows = {
        "samples.jsonl": [
            line(name, number, text)
            for name, found in answers.items()
            for number, text in enumerate(found, 1)
        ],
        "self_check.jsonl": [],
    }
    if sampling == 1:
        rows["greedy.jsonl"] = [
            line(name, 1, found[0]) for name, found in answers.items()
        ]
    run = {
        "seed": seed,
        "sampling": sampling,
        "self_check": {"passed": bool(answers)},
        "files": {
            name: _write(folder / name, found)
            for name, found in rows.items()
            if answers or name == "self_check.jsonl"
        },
    }
    _write(folder / "run_manifest.json", [run])


@pytest.fixture(name="sources")
def fixture_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[int, list[Path]]:
    """A few rows, and each seed's output for them by sampling."""
    pool = {row["id"]: row for row in _jsonl(_TRAIN / "pool-v1/pool.jsonl")}
    seen = _jsonl(_TRAIN / "v1" / "train.jsonl")[0]
    right = {
        row["id"]: json.dumps(row["target"]) for row in (seen, *pool.values())
    }
    # What the near-miss of tests/test_train_labels.py answers.
    wider = right["pool-0139"]
    # Frame 56 is among this row's own wherever a probe that labels has one,
    # and not on two of the audit's. So only the audit tells this filter from
    # the row's right answers.
    mixed = pool["pool-0003"]
    mixed["filter"] += " || frame.number == 56"
    # It selects nothing before the witness tail.
    late = pool["pool-0221"]
    waiting = pool["pool-0005"]
    paired = (mixed, late, waiting)
    held = [pool[name] for name in ("pool-0001", "pool-0004", "pool-0009")]
    train = tmp_path / "data" / "train"
    _write(train / "v1" / "train.jsonl", [seen])
    _write(train / "pool-v1" / "pool.jsonl", [*paired, *held])
    results = tmp_path / "docs" / "results"
    monkeypatch.setattr(pool_labels, "ROOT", tmp_path)
    monkeypatch.setattr(pool_labels, "TRAIN", train)
    monkeypatch.setattr(pool_labels, "RESULTS", results / "preference")
    port = json.dumps(waiting["target"] | {"missing_slots": ["port"]})
    answers = {
        # Only the paired side gives pairs and audited answers.
        seen["id"]: ["no JSON"] + [right[seen["id"]]] * 7,
        # Verifier v1 accepts the near-miss here, cannot judge it on the
        # next row and rejects it on the first held-out one.
        mixed["id"]: [wider] + [right[mixed["id"]]] * 7,
        late["id"]: [wider] + [right[late["id"]]] * 7,
        waiting["id"]: [right[waiting["id"]]] * 4 + [port] * 4,
        # str, unlike bytes, splits lines at this character.
        **{row["id"]: ["no\u2028JSON"] * 8 for row in held},
    }
    answers[held[0]["id"]][-1] = wider
    # The fallback answers the paired side alone, twice as often.
    again = {row["id"]: answers[row["id"]] * 2 for row in paired}
    folders: dict[int, list[Path]] = {1: [], 2: []}
    for seed in readings.SEEDS:
        for sampling, asked in ((1, answers), (2, again)):
            folder = tmp_path / "artifacts" / f"sampling-{sampling}-s{seed}"
            _sampled(
                folder, seed, sampling, asked, wider if seed == 2026 else ""
            )
            folders[sampling].append(folder)
        _write(
            results
            / f"test-qwen3-1.7b-sft-s{seed}-2026-10-07/scored/outcomes.jsonl",
            [
                {
                    "case_id": "tcp-source-testnet",
                    "condition": condition,
                    "gold_status": "ready",
                    "outcome": outcome,
                }
                for condition, outcome in (
                    ("C1", "invalid"),
                    ("C4", "strong_exact"),
                )
            ],
        )
    return folders


@_LINUX
def test_labels_pairs_and_readings_of_a_small_run(
    sources: dict[int, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(readings, "MIN_PAIRS", 3)
    for source in sources[1]:
        assert pool_labels.main(["--source", str(source)]) == 0
    assert readings.main([]) == 0

    folder = pool_labels.RESULTS / "sampling-1"
    document = json.loads((folder / "readings.json").read_text("utf-8"))
    seed = document["seeds"]["17"]
    assert seed["pairs"] == 3
    assert seed["pairs_by_status"] == {"needs_clarification": 1, "ready": 2}
    assert seed["pairs_by_rejected_outcome"] == {
        "abstained": 1,
        "silent_wrong": 2,
    }
    assert (seed["audited_chosen"], seed["audit_rejects"]) == (2, 1)
    assert (seed["ready_samples"], seed["v1_accepts_v2_rejects"]) == (48, 1)
    assert seed["v1_cannot_judge"] == 1
    assert seed["groups"]["paired"]["histogram"] == [0, 0, 0, 0, 1, 0, 0, 2, 0]
    assert seed["groups"]["held_out"]["histogram"][0] == 3
    assert seed["groups"]["v1"]["mixed_format_only"] == 1
    assert seed["ladder"]["paired"] == {"2": [0, 2], "open": [1, 1]}
    assert document["test_rung"]["seeds"]["42"] == {"2": [1, 1]}
    # Seed 2026's two silent-wrong answers were cut, so neither is rejected,
    # and one seed short of pairs is enough for a second sampling.
    assert document["seeds"]["2026"]["pairs"] == 1
    assert document["enough_pairs"] is False
    # Undecided, had the other sides been read too.
    assert document["gate"]["reading"] == "go"
    pairs = gzip.decompress((folder / "s42" / "pairs.jsonl.gz").read_bytes())
    chosen = [json.loads(line) for line in pairs.splitlines()]
    assert [
        (row["id"], row["chosen_number"], row["prompt_sha256"])
        for row in chosen
    ] == [
        ("pool-0003", 2, "prompt of pool-0003"),
        ("pool-0221", 2, "prompt of pool-0221"),
        ("pool-0005", 1, "prompt of pool-0005"),
    ]

    assert readings.main(["--check"]) == 0
    assert pool_labels.main(["--check"]) == 0


@_LINUX
def test_a_fallback_gives_pairs_alone(
    sources: dict[int, list[Path]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(readings, "MIN_PAIRS", 1)
    for source in sources[2]:
        assert pool_labels.main(["--source", str(source)]) == 0
    assert readings.main(["--sampling", "2"]) == 0

    folder = pool_labels.RESULTS / "sampling-2"
    document = json.loads((folder / "readings.json").read_text("utf-8"))
    assert document["samples_per_row"] == 16
    assert document["seeds"]["17"]["pairs"] == 3
    assert document["enough_pairs"] is True
    assert not {"gate", "test_rung"} & set(document)
    assert not {"groups", "ladder"} & set(document["seeds"]["17"])
    # The first sampling, not labelled here, still needs its own.
    assert readings.main([]) == 2
    assert "not_labelled" in capsys.readouterr().err


@_LINUX
def test_a_failed_self_check_ends_the_session_and_leaves_the_gate_not_run(
    sources: dict[int, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(readings, "MIN_PAIRS", 3)
    # Seed 2026 is never started once seed 42 is stopped.
    first, stopped, _ = sources[1]
    _sampled(stopped, 42, 1, {})
    assert pool_labels.main(["--source", str(first)]) == 0
    assert readings.main([]) == 2
    assert pool_labels.main(["--source", str(stopped)]) == 0
    assert readings.main([]) == 0

    folder = pool_labels.RESULTS / "sampling-1"
    assert sorted(path.name for path in (folder / "s42").iterdir()) == [
        "manifest.json",
        "self_check.jsonl",
    ]
    document = json.loads((folder / "readings.json").read_text("utf-8"))
    assert document["not_sampled"] == [42, 2026]
    assert list(document["seeds"]) == ["17"]
    assert document["gate"]["reading"] == "not run"
    assert document["enough_pairs"] is False
    assert readings.main(["--check"]) == 0


@_LINUX
def test_a_changed_label_is_found(
    sources: dict[int, list[Path]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert pool_labels.main(["--check"]) == 2
    assert pool_labels.main(["--source", str(sources[1][0])]) == 0
    folder = pool_labels.RESULTS / "sampling-1" / "s17"
    path = folder / "samples.jsonl.gz"
    text = gzip.decompress(path.read_bytes())
    text = text.replace(b'"silent_wrong"', b'"invalid"')
    text = text.replace(b'"audit_rejects":false', b'"audit_rejects":true')
    path.write_bytes(gzip.compress(text))
    # A label edited alone no longer has the digest its manifest records.
    assert pool_labels.main(["--check"]) == 2
    manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    manifest["files"]["samples.jsonl"] = hashlib.sha256(text).hexdigest()
    (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    capsys.readouterr()

    assert pool_labels.main(["--check"]) == 1
    # Each line names its sampling: every sampling has a folder for a seed.
    assert sorted(capsys.readouterr().out.splitlines()) == [
        "sampling-1/s17 pool-0001 sample 8",
        "sampling-1/s17 pool-0003 sample 1",
        "sampling-1/s17 pool-0221 sample 1",
        "sampling-1/s17 pool-0221 sample 2 audit",
    ]
    # Another seed's folder under this name is not this seed's.
    folder.rename(folder.with_name("s42"))
    assert pool_labels.main(["--check"]) == 2
    assert "misplaced: sampling-1/s42 holds" in capsys.readouterr().err


def test_a_file_the_sampler_did_not_write_is_refused(
    sources: dict[int, list[Path]], capsys: pytest.CaptureFixture[str]
) -> None:
    source = sources[1][0]
    with (source / "samples.jsonl").open("a", encoding="utf-8") as file:
        file.write("{}\n")

    assert pool_labels.main(["--source", str(source)]) == 2
    assert "digest_mismatch" in capsys.readouterr().err
    assert not pool_labels.RESULTS.exists()
