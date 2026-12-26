"""The registered pair rule, pass counts and gate on small examples."""

from __future__ import annotations

import pytest

from dfilterforge.preference_pairs import format_only
from dfilterforge.preference_pairs import gate
from dfilterforge.preference_pairs import GateReading
from dfilterforge.preference_pairs import pair
from dfilterforge.preference_pairs import pass_counts
from dfilterforge.preference_pairs import PassCounts
from dfilterforge.preference_pairs import Sample
from dfilterforge.preference_pairs import wilson
from dfilterforge.score_summary import OutcomeV1

_NAMES = {
    "+": OutcomeV1.STRONG_EXACT,
    "w": OutcomeV1.SILENT_WRONG,
    "i": OutcomeV1.INVALID,
    "m": OutcomeV1.MALFORMED,
}


def _group(marks: str) -> list[Sample]:
    """One sample per mark; an upper-case one was cut at the token cap."""
    return [
        Sample(
            number,
            f"answer {number}",
            "length" if mark.isupper() else "stop",
            _NAMES[mark.lower()],
            mark == "+",
        )
        for number, mark in enumerate(marks, 1)
    ]


@pytest.mark.parametrize(
    ("marks", "numbers"),
    [
        ("+w", (1, 2)),
        ("iw++", (3, 2)),  # Silent-wrong comes before an earlier failure.
        ("mi+", (3, 1)),
        ("M+i", (2, 3)),  # An answer cut at the cap is never rejected.
        ("M+", None),
        ("++", None),
        ("wim", None),
    ],
)
def test_a_row_gives_its_first_right_and_first_silent_wrong_answer(
    marks: str, numbers: tuple[int, int] | None
) -> None:
    # The order the samples are stored in does not matter.
    found = pair(_group(marks)[::-1])

    assert (found and (found.chosen.number, found.rejected.number)) == numbers


def test_pass_counts_and_the_kind_of_variance() -> None:
    groups = [_group(marks) for marks in ("++", "+m", "+w", "wm")]

    counts = pass_counts(groups, 2)

    assert counts.histogram == (1, 2, 1)
    assert (counts.rows, counts.mixed) == (4, 2)
    assert (counts.pass_at_1, counts.pass_at_size) == (0.5, 0.75)
    assert format_only(groups) == 1
    with pytest.raises(ValueError):
        pass_counts(groups, 3)


def test_wilson_interval_matches_published_values() -> None:
    assert wilson(10, 20) == pytest.approx((0.2993, 0.7007), abs=5e-5)
    assert wilson(0, 10) == pytest.approx((0.0, 0.2775), abs=5e-5)


@pytest.mark.parametrize(
    ("mixed", "reading"),
    [
        ((270, 270, 270), "go"),
        ((200, 190, 200), "no-go"),
        ((270, 270, 245), "undecided"),
        ((270, 270, 190), "undecided"),
    ],
)
def test_the_gate_needs_every_seed_on_one_side(
    mixed: tuple[int, int, int], reading: GateReading
) -> None:
    counts = {
        seed: PassCounts(8, (749 - n, n, *(0,) * 7))
        for seed, n in zip((17, 42, 2026), mixed, strict=True)
    }

    assert gate(counts) == reading
