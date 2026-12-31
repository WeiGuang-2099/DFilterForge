"""The entries two list arms put into the ranker's field lists.

The full arm asks what a complete field list is worth
(``docs/decisions/list-arms.md``), and the flipped arm how far an answer
follows its list (``docs/decisions/list-consistency.md``). Both are
oracles: their lists are built from the reference answers on purpose.
``scripts/full_list_data.py`` reads those answers and writes each arm's
entries to a committed file. This module reads those files and nothing
else, so the prompt side still imports no gold.

An entry takes the place of the retrieved entry at its own rank: a list
keeps its length, and every other entry keeps its place. An item the file
does not name keeps the ranker's list.
"""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic import field_validator

from dfilterforge.errors import DFilterForgeError
from dfilterforge.generation import RetrievedFieldV1
from dfilterforge.intent_ir import FrozenModel

FULL_LISTS_PATH = "data/field-lists/full.json"
FLIPPED_LISTS_PATH = "data/field-lists/flipped.json"


class FullListsError(DFilterForgeError):
    """An unusable full-list file, or one made for other lists."""


class FullListsV1(FrozenModel):
    """The replacement entries by item id, and the depth they were made for."""

    schema_version: Literal["full-lists/1.0"] = "full-lists/1.0"
    top_k: int = Field(ge=1, le=32)
    entries: dict[str, tuple[RetrievedFieldV1, ...]]

    @field_validator("entries")
    @classmethod
    def validate_ranks(
        cls, value: dict[str, tuple[RetrievedFieldV1, ...]]
    ) -> dict[str, tuple[RetrievedFieldV1, ...]]:
        """Requires one entry per rank, in rank order, on every item named."""
        for fields in value.values():
            ranks = [field.rank for field in fields]
            if not ranks or ranks != sorted(set(ranks)):
                raise ValueError("entries must have distinct, ordered ranks")
        return value


def load_full_lists(path: Path) -> tuple[FullListsV1, str]:
    """Reads the committed entries and the digest of the file's bytes.

    Raises:
        FullListsError: With ``full_lists_unreadable`` if the file cannot
            be read or does not validate.
    """
    try:
        data = path.read_bytes()
        lists = FullListsV1.model_validate_json(data)
    except (OSError, ValueError):
        raise FullListsError(
            "full_lists_unreadable", "The full-list file is not usable"
        ) from None
    return lists, hashlib.sha256(data).hexdigest()


def completed(
    fields: Sequence[RetrievedFieldV1], entries: Sequence[RetrievedFieldV1]
) -> tuple[RetrievedFieldV1, ...]:
    """Puts each entry in the place of the retrieved field at its rank.

    Raises:
        FullListsError: With ``full_lists_mismatch`` if the list has no
            field at an entry's rank.
    """
    placed = {entry.rank: entry for entry in entries}
    if not placed.keys() <= {field.rank for field in fields}:
        raise FullListsError(
            "full_lists_mismatch", "A full-list entry has no place in its list"
        )
    return tuple(placed.get(field.rank, field) for field in fields)
