"""The list arms' prompts, and the full lists' entries, reader and writer."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
import importlib.util
import json
from pathlib import Path
import sys
from typing import cast, Protocol

import pytest

from dfilterforge.canonical import canonical_json
from dfilterforge.catalog_runtime import DEFAULT_CATALOG_PATH
from dfilterforge.completions import PrepareManifestV1
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_catalog import FieldType
from dfilterforge.full_lists import completed
from dfilterforge.full_lists import FLIPPED_LISTS_PATH
from dfilterforge.full_lists import FULL_LISTS_PATH
from dfilterforge.full_lists import FullListsError
from dfilterforge.full_lists import load_full_lists
from dfilterforge.generation import PreparedBatchV1
from dfilterforge.generation import PreparedPromptV1
from dfilterforge.generation import RetrievedFieldV1

_ROOT = Path(__file__).resolve().parents[1]
_RESULTS = _ROOT / "docs" / "results"
# The two sentences about the list, as docs/decisions/list-arms.md has them.
_CLOSED = (
    "INPUT_JSON.retrieved_fields lists ranked catalog fields for this request;"
    " use only those field names. When that list is empty, no catalog field"
    " matched; use standard Wireshark field names."
)
_OPEN = (
    "INPUT_JSON.retrieved_fields lists ranked catalog fields for this request."
    " The list may be incomplete: when it lacks a field you need, use the"
    " standard Wireshark field name."
)

Fields = tuple[RetrievedFieldV1, ...]
Shown = Mapping[str, RetrievedFieldV1]


class _Writer(Protocol):
    """Typed view of the standalone script that writes the entries."""

    def entries_for(
        self, fields: Fields, needed: Collection[str], shown: Shown
    ) -> Fields:
        """Returns the entries that complete one list."""
        raise NotImplementedError

    def flipped_entries(
        self,
        fields: Fields,
        further: Fields,
        needed: Collection[str],
        shown: Shown,
    ) -> Fields:
        """Returns the entries that flip one list."""
        raise NotImplementedError

    def main(self, argv: Sequence[str] | None = None) -> int:
        """Writes or checks the committed files."""
        raise NotImplementedError


def _load() -> _Writer:
    spec = importlib.util.spec_from_file_location(
        "full_list_data", _ROOT / "scripts" / "full_list_data.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("full_list_data cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast(_Writer, module)


writer = _load()


def _field(name: str, rank: int = 1) -> RetrievedFieldV1:
    return RetrievedFieldV1(
        abbreviation=name,
        display_name=name,
        field_type=FieldType.INTEGER,
        protocol="ip",
        rank=rank,
    )


def _list(*names: str) -> Fields:
    return tuple(_field(name, rank) for rank, name in enumerate(names, 1))


def test_missing_names_take_the_lowest_places_the_answer_can_spare() -> None:
    """``ip.d`` ranks last but is needed, so the places above it are used."""
    ranked = _list("ip.a", "ip.b", "ip.c", "ip.d")
    needed = {"ip.y", "ip.d", "ip.x"}
    shown = {name: _field(name) for name in ("ip.x", "ip.y")}

    entries = writer.entries_for(ranked, needed, shown)

    assert completed(ranked, entries) == _list("ip.a", "ip.x", "ip.y", "ip.d")
    assert not writer.entries_for(ranked, {"ip.a", "ip.d"}, {})


@pytest.mark.parametrize(
    ("needed", "flipped"),
    [
        # As many missing as listed: they change places.
        ({"ip.b", "ip.x"}, ("ip.a", "ip.x", "ip.c", "ip.d")),
        # More missing: the rest take the lowest places it can spare.
        ({"ip.d", "ip.x", "ip.y"}, ("ip.a", "ip.b", "ip.y", "ip.x")),
        # Fewer missing: the ranker's next names follow, a needed one never.
        ({"ip.a", "ip.c", "ip.e"}, ("ip.e", "ip.b", "ip.f", "ip.d")),
        ({"ip.a", "ip.b"}, ("ip.e", "ip.f", "ip.c", "ip.d")),
    ],
    ids=["even", "more", "fewer", "none"],
)
def test_a_flipped_list_holds_the_needed_names_the_ranked_one_lacks(
    needed: set[str], flipped: tuple[str, ...]
) -> None:
    ranked = _list("ip.a", "ip.b", "ip.c", "ip.d")
    further = (_field("ip.e", 5), _field("ip.f", 6))
    shown = {name: _field(name) for name in ("ip.e", "ip.x", "ip.y")}

    entries = writer.flipped_entries(ranked, further, needed, shown)

    assert completed(ranked, entries) == _list(*flipped)


def test_a_list_the_ranker_cannot_refill_is_not_flipped() -> None:
    with pytest.raises(DFilterForgeError) as refused:
        writer.flipped_entries(_list("ip.a", "ip.b"), (), {"ip.a"}, {})

    assert refused.value.code == "candidates_too_few"


def test_an_entry_with_no_place_in_its_list_is_refused() -> None:
    with pytest.raises(FullListsError) as refused:
        completed(_list("ip.a", "ip.b"), [_field("ip.x", rank=3)])

    assert refused.value.code == "full_lists_mismatch"


@pytest.mark.parametrize(
    "ranks",
    [None, (), (2, 1), (1, 1)],
    ids=["missing", "none", "order", "twice"],
)
def test_an_unusable_file_is_refused(
    tmp_path: Path, ranks: tuple[int, ...] | None
) -> None:
    path = tmp_path / "full.json"
    if ranks is not None:
        entries = {"mei-0001": [_field("ip.x", rank) for rank in ranks]}
        path.write_text(
            canonical_json({"top_k": 16, "entries": entries}), "utf-8"
        )

    with pytest.raises(FullListsError) as refused:
        load_full_lists(path)

    assert refused.value.code == "full_lists_unreadable"


@pytest.mark.skipif(
    not DEFAULT_CATALOG_PATH.is_file(),
    reason="needs the frozen catalog of the test image",
)
def test_the_committed_entries_equal_their_rebuild() -> None:
    assert writer.main(["--check"]) == 0


def _request(prompt: PreparedPromptV1) -> str:
    user = prompt.messages[1].content.removeprefix("INPUT_JSON\n")
    return json.loads(user)["intent"]


def test_committed_arm_prompts_change_the_frozen_ones_as_registered() -> None:
    """``open`` swaps one sentence; the others put their file's entries in."""
    if not _RESULTS.is_dir():
        pytest.skip("the test image carries no docs/ tree")
    # Each arm's file, and the model whose frozen prompts it changes.
    files = {
        "full": load_full_lists(_ROOT / FULL_LISTS_PATH),
        "flipped": load_full_lists(_ROOT / FLIPPED_LISTS_PATH),
    }
    models = {"flipped": "qwen3-1.7b-2026-12-19"}
    for manifest_path in sorted(_RESULTS.glob("*/prepare.json")):
        manifest = PrepareManifestV1.model_validate_json(
            manifest_path.read_bytes()
        )
        arm = manifest.list_arm
        if arm is None:
            continue
        lists, digest = files.get(arm.name, (None, None))
        assert arm.lists_sha256 == digest
        model = models.get(arm.name, "qwen3-32b-2026-09-26")
        frozen = _RESULTS / f"{manifest.split}-{model}"
        for condition in manifest.conditions:
            shown, ranked = (
                PreparedBatchV1.model_validate_json(
                    (folder / condition.path).read_bytes()
                ).prompts
                for folder in (manifest_path.parent, frozen)
            )
            for new, old in zip(shown, ranked, strict=True):
                system, fields = old.messages[0].content, old.retrieved_fields
                if lists is None:
                    assert _CLOSED in system
                    system = system.replace(_CLOSED, _OPEN)
                else:
                    fields = completed(
                        fields, lists.entries.get(old.item_id, ())
                    )
                assert new.item_id == old.item_id
                assert _request(new) == _request(old)
                assert new.messages[0].content == system
                assert new.retrieved_fields == fields
