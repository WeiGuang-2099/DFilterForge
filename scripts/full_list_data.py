"""Write the entries the full-list arm puts into the ranker's field lists.

This is the gold side of that arm (``docs/decisions/list-arms.md``), and
the only part of it that reads a reference answer. For each ready dev and
test request it takes the field and protocol names the reference answer
tests and drops those the request's own list of 16 already shows. Each name
left, in alphabetical order, takes the place of one of the lowest-ranked
entries the reference answer does not use. A completed list therefore keeps
its length, loses no name the answer needs, and differs from the ranker's
in exactly the entries written here. Each entry reads as the ranker itself
shows that field. A request whose list was complete, or that has no
reference answer, is not named.

``scripts/model_run.py prepare --list-arm full`` reads the file through
``dfilterforge.full_lists`` and imports nothing from here.

``--check`` rebuilds ``data/field-lists/full.json`` and compares it byte
for byte. Exit 0 on success, 1 on a mismatch, 2 when the catalog cannot be
read or does not show a needed name.
"""

from __future__ import annotations

import argparse
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from dfilterforge.canonical import canonical_json
from dfilterforge.catalog_runtime import DEFAULT_CATALOG_PATH
from dfilterforge.catalog_runtime import open_frozen_catalog
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_retrieval import FieldRetrievalItemV1
from dfilterforge.field_retrieval import retrieve_fields
from dfilterforge.full_lists import FULL_LISTS_PATH
from dfilterforge.full_lists import FullListsV1
from dfilterforge.generation import RetrievedFieldV1
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.model_split import generate_model_split

OUTPUT = Path(__file__).resolve().parents[1] / FULL_LISTS_PATH
# The depth every hosted C2 and C4 prompt was prepared with.
TOP_K = 16
_FAILURE = 2
_MISMATCH = 1

Fields = tuple[RetrievedFieldV1, ...]


def _ranked(
    catalog: Path, queries: Mapping[str, str], top_k: int
) -> dict[str, Fields]:
    """The ranker's list for each query, by the query's key."""
    items = [
        FieldRetrievalItemV1(item_id=key, intent=query)
        for key, query in queries.items()
    ]
    return {
        result.item_id: result.fields
        for result in retrieve_fields(catalog, items, top_k=top_k)
    }


def _shown(catalog: Path, names: Collection[str]) -> dict[str, Fields]:
    """Each name as the ranker shows it, asked for by the name itself.

    Raises:
        DFilterForgeError: The ranker puts another field first.
    """
    found = _ranked(catalog, {name: name for name in sorted(names)}, 1)
    for name, fields in found.items():
        if [field.abbreviation for field in fields] != [name]:
            raise DFilterForgeError(
                "field_not_shown", f"the catalog does not show {name}"
            )
    return found


def entries_for(
    fields: Fields, needed: Collection[str], shown: Mapping[str, Fields]
) -> Fields:
    """The entries that complete one list, in rank order; none if it is.

    Args:
        fields: The ranker's list, best first.
        needed: The names the reference answer tests.
        shown: Each missing name's own entry, as :func:`_shown` returns it.
    """
    listed = {field.abbreviation for field in fields}
    missing = sorted(set(needed) - listed)
    spare = [field.rank for field in fields if field.abbreviation not in needed]
    places = spare[len(spare) - len(missing) :]
    return tuple(
        shown[name][0].model_copy(update={"rank": rank})
        for rank, name in zip(places, missing, strict=True)
    )


def build(catalog: Path) -> FullListsV1:
    """Derives every entry from the split's gold and the frozen catalog."""
    with TemporaryDirectory(prefix="dfilterforge-full-lists-") as staging:
        split = generate_model_split(Path(staging))
    fields = {
        case.case_id: {
            predicate.field
            for _, predicate in walk_predicates(
                case.spec.canonical_ir.expression
            )
        }
        for case in split.gold.cases
    }
    needed = {
        item: fields[case]
        for item, case in split.gold.item_to_case.items()
        if case in fields
    }
    with open_frozen_catalog(catalog) as frozen:
        lists = _ranked(
            frozen.sqlite_path,
            {
                item.item_id: item.intent
                for item in split.inputs
                if item.item_id in needed
            },
            TOP_K,
        )
        missing = {
            name
            for item, names in needed.items()
            for name in names - {field.abbreviation for field in lists[item]}
        }
        shown = _shown(frozen.sqlite_path, missing)
    entries = {
        item: entries_for(lists[item], names, shown)
        for item, names in needed.items()
    }
    return FullListsV1(
        top_k=TOP_K,
        entries={item: placed for item, placed in entries.items() if placed},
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
    """Writes or checks the full-list file; returns the exit status."""
    parser = argparse.ArgumentParser(description="Complete the field lists.")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args(argv)
    try:
        encoded = encode(build(options.catalog))
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    if not options.check:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_bytes(encoded)
        return 0
    if options.output.is_file() and options.output.read_bytes() == encoded:
        return 0
    print(f"{options.output} differs from its rebuild", file=sys.stderr)
    return _MISMATCH


if __name__ == "__main__":
    sys.exit(main())
