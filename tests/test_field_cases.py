"""The field generalization sets are isolated, reproducible and routed.

The committed cases are read through the module that serves them to the
split writer. The rebuild tests run the build's own code with the pinned
tshark, so they need the Linux test image like the rest of the suite's
execution tests.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
import gzip
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.field_atoms import FIELD_ATOMS
from dfilterforge.field_cases import atoms
from dfilterforge.field_cases import CASES_PATH
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.field_cases import FieldCaseError
from dfilterforge.field_cases import FieldCaseRecordV1
from dfilterforge.field_cases import load_cases
from dfilterforge.field_cases import load_manifest
from dfilterforge.field_cases import MANIFEST_PATH
from dfilterforge.field_cases import NEW
from dfilterforge.field_cases import PROBE_IDS
from dfilterforge.field_cases import PROBES
from dfilterforge.field_cases import sample_pair
from dfilterforge.field_cases import SEEN
from dfilterforge.field_cases import write_probes
from dfilterforge.intent_ir import IntentIrV1
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.model_split import copy_with_witnesses
from dfilterforge.model_split import generate_field_split
from dfilterforge.model_split import model_semantic_cases
from dfilterforge.train_atoms import ATOMS
from dfilterforge.train_combos import canonical_key
from dfilterforge.train_combos import sample_combo

_ROOT = Path(__file__).resolve().parents[1]
_LINUX = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Runner requires a Linux container",
)
# The fields the 2026-12-19 ruling chose for set B.
_UNSEEN_FIELDS = frozenset(
    "mdns data tcp.flags.push tcp.flags dns.flags udp.port udp.length"
    " ip.len frame.len".split()
)
_CASES_PER_SET = 128
# Cases of each predicate count the prefix rebuild keeps per set.
_PREFIX_QUOTA = 4


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "field_data", _ROOT / "scripts" / "field_data.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("field_data cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


field_data = _load()


def _records(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _fields(record: FieldCaseRecordV1) -> set[str]:
    return {p.field for _, p in walk_predicates(record.ir.expression)}


def _without_id(record: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in record.items() if name != "case_id"}


def _packets(capture: bytes) -> Iterator[bytes]:
    """Yields the packet bytes of a little-endian PCAP."""
    offset = 24
    while offset < len(capture):
        length = int.from_bytes(capture[offset + 8 : offset + 12], "little")
        yield capture[offset + 16 : offset + 16 + length]
        offset += 16 + length


def test_sampling_is_deterministic_and_splits_each_atoms_wordings() -> None:
    for split in FIELD_SPLITS:
        table = {canonical_json(atom.predicate): atom for atom in atoms(split)}
        for index in range(200):
            candidate = sample_pair(split, index)
            first, second = candidate.requests
            used = [
                table[canonical_json(predicate)]
                for _, predicate in walk_predicates(candidate.expression)
            ]

            assert sample_pair(split, index) == candidate
            assert first != second
            for atom in used:
                one, two = (w.removeprefix("are ") for w in atom.wordings)
                assert (one in first and two in second) or (
                    two in first and one in second
                )


def test_no_training_atom_row_or_gold_uses_an_unseen_field() -> None:
    unseen = {atom.predicate.field for atom in FIELD_ATOMS}
    trained = {atom.predicate.field for atom in ATOMS}
    rows = (_ROOT / "data" / "train" / "v1" / "train.jsonl").read_text("utf-8")
    row_fields = {
        p.field
        for line in rows.splitlines()
        for _, p in walk_predicates(
            IntentIrV1.model_validate(json.loads(line)["ir"]).expression
        )
    }
    gold_fields = {
        p.field
        for case in model_semantic_cases()
        for _, p in walk_predicates(case.expression)
    }

    assert unseen == _UNSEEN_FIELDS
    assert not unseen & trained
    assert row_fields and not unseen & row_fields
    assert not unseen & gold_fields


# How many SFT prompts list each unseen field among their retrieved
# candidates, and how many list at least one, as the field-generalization
# note's Limits give them.
_LISTED_IN_SFT_PROMPTS = {
    "dns.flags": 20,
    "ip.len": 6,
    "mdns": 122,
    "tcp.flags": 66,
    "udp.length": 42,
    "udp.port": 644,
}
_SFT_PROMPTS_LISTING_ONE = 799


def test_unseen_fields_reach_sft_prompts_only_as_unused_candidates() -> None:
    unseen = {atom.predicate.field for atom in FIELD_ATOMS}
    listed: Counter[str] = Counter()
    prompts = 0
    answered: set[str] = set()
    path = _ROOT / "data" / "train" / "v1" / "sft.jsonl.gz"
    with gzip.open(path, "rt", encoding="utf-8") as rows:
        for line in rows:
            row = json.loads(line)
            request = json.loads(
                row["messages"][1]["content"].removeprefix("INPUT_JSON\n")
            )
            names = unseen & {
                field["abbreviation"] for field in request["retrieved_fields"]
            }
            listed.update(names)
            prompts += bool(names)
            target = json.loads(row["completion"])["intent_ir"]
            if target is not None:
                answered |= {
                    p.field
                    for _, p in walk_predicates(
                        IntentIrV1.model_validate(target).expression
                    )
                }

    assert dict(listed) == _LISTED_IN_SFT_PROMPTS
    assert prompts == _SFT_PROMPTS_LISTING_ONE
    assert answered and not unseen & answered


def test_committed_sets_fill_their_quotas_from_their_own_atoms() -> None:
    records = [
        FieldCaseRecordV1.model_validate(record) for record in _records()
    ]
    manifest = load_manifest()
    seen_keys = {
        canonical_key(sample_combo(1, index).expression)
        for index in range(field_data.SEED_ONE_CANDIDATES)
    } | {canonical_key(case.expression) for case in model_semantic_cases()}

    assert [record.split for record in records] == (
        [SEEN] * _CASES_PER_SET + [NEW] * _CASES_PER_SET
    )
    assert len(load_cases()) == 2 * _CASES_PER_SET
    for split in FIELD_SPLITS:
        cases = [record for record in records if record.split == split]
        table = {canonical_json(atom.predicate) for atom in atoms(split)}
        build = manifest.sets[split]

        assert [case.case_id for case in cases] == [
            f"{split}-{number:03d}" for number in range(1, 129)
        ]
        assert Counter(case.predicates for case in cases) == {2: 64, 3: 64}
        assert len({case.canonical_key for case in cases}) == len(cases)
        assert build.kept == len(cases)
        assert build.examined == len(cases) + sum(build.dropped.values())
        for case in cases:
            candidate = sample_pair(split, case.candidate)
            predicates = walk_predicates(case.ir.expression)
            assert candidate.requests == case.requests
            assert candidate.expression == case.ir.expression
            assert case.canonical_key == canonical_key(case.ir.expression)
            assert {canonical_json(p) for _, p in predicates} <= table
            assert len(predicates) == case.predicates
    seen_cases = [record for record in records if record.split == SEEN]
    new_cases = [record for record in records if record.split == NEW]
    assert not {case.canonical_key for case in seen_cases} & seen_keys
    assert all(_fields(case) <= _UNSEEN_FIELDS for case in new_cases)
    assert all(not _fields(case) & _UNSEEN_FIELDS for case in seen_cases)


def test_field_probes_share_no_seed_or_packet_with_another_probe(
    tmp_path: Path,
) -> None:
    train = field_data.train_data
    others = [
        *copy_with_witnesses(
            [f"semantic-{index:02}" for index in range(1, 51)],
            tmp_path / "benchmark",
        ).values(),
        *train.write_probes(
            tmp_path / "train", train.PROBES + train.AUDIT_PROBES
        ),
    ]
    other_packets = {
        packet
        for probe in others
        for packet in _packets(probe.capture_path.read_bytes())
    }
    other_seeds = {*range(100, 150), 17, 42, 2026}
    other_seeds |= {seed for seed, *_ in train.PROBES + train.AUDIT_PROBES}

    probes = write_probes(tmp_path / "field")

    assert not {seed for seed, *_ in PROBES} & other_seeds
    for probe, row in zip(probes, load_manifest().probes, strict=True):
        packets = set(_packets(probe.capture_path.read_bytes()))
        assert probe.probe_id == row.probe_id
        assert file_sha256(probe.capture_path) == row.capture_sha256
        assert len(packets) == len(probe.recipes)
        assert not packets & other_packets


def test_loading_refuses_cases_that_are_not_the_built_bytes(
    tmp_path: Path,
) -> None:
    edited = tmp_path / "field_cases.jsonl"
    edited.write_bytes(CASES_PATH.read_bytes().replace(b"ip.len", b"ip.ttl"))

    with pytest.raises(FieldCaseError) as raised:
        load_cases(edited, MANIFEST_PATH)

    assert raised.value.code == "field_cases_invalid"


def test_the_field_split_routes_two_items_to_every_case(
    tmp_path: Path,
) -> None:
    artifacts = generate_field_split(tmp_path)
    committed = {record["case_id"]: record for record in _records()}
    items: dict[str, list[str]] = {split: [] for split in FIELD_SPLITS}
    for item in artifacts.inputs:
        items[item.split].append(item.item_id)

    assert items[SEEN] == [f"mei-{number}" for number in range(2001, 2257)]
    assert items[NEW] == [f"mei-{number}" for number in range(2501, 2757)]
    assert Counter(artifacts.gold.item_to_case.values()) == dict.fromkeys(
        committed, 2
    )
    assert not artifacts.gold.non_ready
    for case in artifacts.gold.cases:
        record = committed[case.case_id]
        spec = case.spec
        assert spec.review_status == "generated"
        assert spec.reference_filter == record["filter"]
        assert case.mutation_filter == record["mutation"]["filter"]
        assert [probe.probe_id for probe in spec.probes] == list(PROBE_IDS)
        assert {
            probe.probe_id: list(probe.expected_frames) for probe in spec.probes
        } == record["frames"]


@_LINUX
def test_a_prefix_rebuild_is_the_committed_cases_prefix(tmp_path: Path) -> None:
    taken: Counter[tuple[str, int]] = Counter()
    prefix: list[dict[str, Any]] = []
    for record in _records():
        count = (record["split"], record["predicates"])
        if taken[count] < _PREFIX_QUOTA:
            taken[count] += 1
            prefix.append(_without_id(record))

    exit_code = field_data.main(
        ["--quota", str(_PREFIX_QUOTA), "--output-dir", str(tmp_path)]
    )

    rebuilt = _records(tmp_path / "field_cases.jsonl")
    manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
    rebuilt_manifest = json.loads(
        (tmp_path / "field_cases.manifest.json").read_text("utf-8")
    )
    assert exit_code == 0
    assert [_without_id(record) for record in rebuilt] == prefix
    for name in ("probes", "exclusions", "tools"):
        assert rebuilt_manifest[name] == manifest[name]


@_LINUX
def test_the_cli_check_fails_when_the_cases_are_missing(
    tmp_path: Path,
) -> None:
    exit_code = field_data.main(
        ["--check", "--quota", "1", "--output-dir", str(tmp_path)]
    )

    assert exit_code == 1
