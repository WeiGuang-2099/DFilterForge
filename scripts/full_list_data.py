"""Write the entries two list arms put into the ranker's field lists.

This is the gold side of both arms, and the only part of them that reads a
reference answer. The names an answer needs are the fields and protocols
its reference answer tests. An entry reads as the ranker itself shows that
field, and every list keeps its length.

The full arm (``docs/decisions/list-arms.md``), on dev and test: each name
the request's own list of 16 lacks, in alphabetical order, takes the place
of one of the lowest-ranked entries the reference answer does not use. A
completed list therefore loses no name the answer needs. A request whose
list was complete, or that has no reference answer, is not named.

The flipped arm (``docs/decisions/list-consistency.md``), on the field
sets: the needed names the list lacks take the places of those it holds,
which leave it, so each needed name is in exactly one of a request's two
lists. Every request is named.

``scripts/model_run.py prepare --list-arm`` reads the files through
``dfilterforge.full_lists`` and imports nothing from here.

``--check`` rebuilds ``data/field-lists/full.json`` and ``flipped.json``
and compares them byte for byte. Exit 0 on success, 1 on a mismatch, 2 when
the catalog cannot be read, does not show a needed name or offers too few
fields to flip a list.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from dfilterforge.canonical import canonical_json
from dfilterforge.catalog_runtime import DEFAULT_CATALOG_PATH
from dfilterforge.catalog_runtime import open_frozen_catalog
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_retrieval import FieldRetrievalItemV1
from dfilterforge.field_retrieval import named_fields
from dfilterforge.field_retrieval import RetrievalLimits
from dfilterforge.field_retrieval import retrieve_fields
from dfilterforge.full_lists import FLIPPED_LISTS_PATH
from dfilterforge.full_lists import FULL_LISTS_PATH
from dfilterforge.full_lists import FullListsV1
from dfilterforge.generation import RetrievedFieldV1
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.model_split import generate_field_split
from dfilterforge.model_split import generate_model_split
from dfilterforge.model_split import ModelSplitArtifacts

_ROOT = Path(__file__).resolve().parents[1]
# The depth every C2 and C4 prompt was prepared with.
TOP_K = 16
_FAILURE = 2
_MISMATCH = 1

Fields = tuple[RetrievedFieldV1, ...]
Shown = Mapping[str, RetrievedFieldV1]


def entries_for(
    fields: Fields, needed: Collection[str], shown: Shown
) -> Fields:
    """The entries that complete one list, in rank order; none if it is.

    Args:
        fields: The ranker's list, best first.
        needed: The names the reference answer tests.
        shown: Each missing name's own entry.
    """
    listed = {field.abbreviation for field in fields}
    missing = sorted(set(needed) - listed)
    spare = [field.rank for field in fields if field.abbreviation not in needed]
    places = spare[len(spare) - len(missing) :]
    return tuple(
        shown[name].model_copy(update={"rank": rank})
        for rank, name in zip(places, missing, strict=True)
    )


def flipped_entries(
    fields: Fields, further: Fields, needed: Collection[str], shown: Shown
) -> Fields:
    """The entries that turn over which needed names one list holds.

    The missing names take the listed ones' places, best place first, and
    then the lowest places the answer can spare. Listed names' places still
    left go to the best further candidates the answer does not need.

    Args:
        fields: The ranker's list, best first.
        further: The ranker's next candidates, best first.
        needed: The names the reference answer tests.
        shown: Each missing name's own entry.

    Raises:
        DFilterForgeError: The ranker offers too few further candidates.
    """
    listed = [field.rank for field in fields if field.abbreviation in needed]
    spare = [field.rank for field in fields if field.abbreviation not in needed]
    missing = sorted(set(needed) - {field.abbreviation for field in fields})
    more = max(0, len(missing) - len(listed))
    places = [*listed, *spare[len(spare) - more :]]
    entering = [
        *(shown[name] for name in missing),
        *(field for field in further if field.abbreviation not in needed),
    ]
    if len(entering) < len(places):
        raise DFilterForgeError(
            "candidates_too_few", "the ranker offers too few fields to flip"
        )
    placed = dict(zip(places, entering, strict=False))
    return tuple(
        placed[rank].model_copy(update={"rank": rank})
        for rank in sorted(placed)
    )


def _needed(split: ModelSplitArtifacts) -> dict[str, set[str]]:
    """The names each ready request's reference answer tests, by item."""
    fields = {
        case.case_id: {
            predicate.field
            for _, predicate in walk_predicates(
                case.spec.canonical_ir.expression
            )
        }
        for case in split.gold.cases
    }
    return {
        item: fields[case]
        for item, case in split.gold.item_to_case.items()
        if case in fields
    }


def _build(
    catalog: Path,
    generate: Callable[[Path], ModelSplitArtifacts],
    depth: int,
    entries: Callable[[Fields, Collection[str], Shown], Fields],
) -> FullListsV1:
    """Derives one arm's entries from its splits' gold and the catalog.

    Args:
        catalog: The frozen catalog.
        generate: Writes the splits the arm covers.
        depth: How many of the ranker's candidates the arm's rule reads.
        entries: The arm's rule for one request.
    """
    with TemporaryDirectory(prefix="dfilterforge-lists-") as staging:
        split = generate(Path(staging))
    needed = _needed(split)
    items = [
        FieldRetrievalItemV1(item_id=item.item_id, intent=item.intent)
        for item in split.inputs
        if item.item_id in needed
    ]
    size = RetrievalLimits().max_items
    with open_frozen_catalog(catalog) as frozen:
        ranked = {
            result.item_id: result.fields
            for start in range(0, len(items), size)
            for result in retrieve_fields(
                frozen.sqlite_path, items[start : start + size], top_k=depth
            )
        }
        missing = {
            name
            for item, names in needed.items()
            for name in names
            - {field.abbreviation for field in ranked[item][:TOP_K]}
        }
        shown = named_fields(frozen.sqlite_path, missing)
    placed = {
        item: entries(ranked[item], names, shown)
        for item, names in needed.items()
    }
    return FullListsV1(
        top_k=TOP_K,
        entries={item: fields for item, fields in placed.items() if fields},
    )


def build_full(catalog: Path) -> FullListsV1:
    """The full arm's entries, for dev and test."""
    return _build(catalog, generate_model_split, TOP_K, entries_for)


def build_flipped(catalog: Path) -> FullListsV1:
    """The flipped arm's entries, for both field sets."""
    return _build(
        catalog,
        generate_field_split,
        RetrievalLimits().max_top_k,
        lambda ranked, needed, shown: flipped_entries(
            ranked[:TOP_K], ranked[TOP_K:], needed, shown
        ),
    )


def encode(lists: FullListsV1) -> bytes:
    """Serializes the entries with one request on each line."""
    rows = ",\n".join(
        f"{canonical_json(item)}:{canonical_json(fields)}"
        for item, fields in sorted(lists.entries.items())
    )
    return (
        f'{{"schema_version":"{lists.schema_version}","top_k":{lists.top_k},'
        f'"entries":{{\n{rows}\n}}}}\n'
    ).encode("utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks both arms' files; returns the exit status."""
    parser = argparse.ArgumentParser(description="Write the arms' lists.")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args(argv)
    try:
        encoded = {
            FULL_LISTS_PATH: encode(build_full(options.catalog)),
            FLIPPED_LISTS_PATH: encode(build_flipped(options.catalog)),
        }
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    status = 0
    for name, content in encoded.items():
        path = _ROOT / name
        if not options.check:
            path.write_bytes(content)
        elif not path.is_file() or path.read_bytes() != content:
            print(f"{name} differs from its rebuild", file=sys.stderr)
            status = _MISMATCH
    return status


if __name__ == "__main__":
    sys.exit(main())
