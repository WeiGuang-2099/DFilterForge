"""Pairs, pass counts and the GRPO gate, read from labelled samples.

``docs/decisions/preference-stage.md`` registers every rule here: Pairs,
GRPO gate, and Described, never read. Nothing here runs tshark or a model.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Literal

from dfilterforge.score_summary import OutcomeV1

# The normal quantile of a two-sided 95 percent interval.
_Z = 1.959963984540054
GATE = 0.30

GateReading = Literal["go", "no-go", "undecided"]


@dataclass(frozen=True, slots=True)
class Sample:
    """One labelled answer to one row's prompt.

    Attributes:
        number: Its place in the order the engine returned the row's
            samples, from 1.
        text: The answer, verbatim.
        finish_reason: ``stop``, or ``length`` when the token cap cut it.
        outcome: The label's outcome.
        passed: Whether the label passes it.
    """

    number: int
    text: str
    finish_reason: str
    outcome: OutcomeV1
    passed: bool


@dataclass(frozen=True, slots=True)
class Pair:
    """The two answers of one row that a preference pair holds."""

    chosen: Sample
    rejected: Sample


def pair(samples: Sequence[Sample]) -> Pair | None:
    """Returns the row's one pair, or None when it gives none.

    Of the samples that finished with ``stop``, the chosen is the first
    that passes. The rejected is the first silent-wrong one, else the first
    other one that fails.
    """
    finished = sorted(
        (sample for sample in samples if sample.finish_reason == "stop"),
        key=lambda sample: sample.number,
    )
    right = [sample for sample in finished if sample.passed]
    wrong = [sample for sample in finished if not sample.passed]
    silent = [s for s in wrong if s.outcome is OutcomeV1.SILENT_WRONG]
    if not right or not wrong:
        return None
    return Pair(right[0], (silent or wrong)[0])


@dataclass(frozen=True, slots=True)
class PassCounts:
    """How often a set of rows is answered right in ``size`` samples.

    Attributes:
        size: Samples per row.
        histogram: Rows by number of passing samples, 0 to ``size``.
    """

    size: int
    histogram: tuple[int, ...]

    @property
    def rows(self) -> int:
        """How many rows were sampled."""
        return sum(self.histogram)

    @property
    def mixed(self) -> int:
        """Rows with both a passing and a failing sample."""
        return sum(self.histogram[1:-1])

    @property
    def pass_at_1(self) -> float:
        """The share of all samples that pass."""
        right = sum(n * rows for n, rows in enumerate(self.histogram))
        return right / (self.rows * self.size)

    @property
    def pass_at_size(self) -> float:
        """The share of rows with at least one passing sample."""
        return 1 - self.histogram[0] / self.rows


def pass_counts(groups: Sequence[Sequence[Sample]], size: int) -> PassCounts:
    """Counts passing samples per row.

    Raises:
        ValueError: If a row does not hold exactly ``size`` samples.
    """
    if any(len(group) != size for group in groups):
        raise ValueError(f"every row needs {size} samples")
    found = Counter(sum(s.passed for s in group) for group in groups)
    return PassCounts(size, tuple(found[n] for n in range(size + 1)))


def format_only(groups: Sequence[Sequence[Sample]]) -> int:
    """Mixed rows whose failing samples are all malformed."""
    return sum(
        any(sample.passed for sample in group)
        and not all(sample.passed for sample in group)
        and all(
            sample.passed or sample.outcome is OutcomeV1.MALFORMED
            for sample in group
        )
        for group in groups
    )


def wilson(hits: int, n: int) -> tuple[float, float]:
    """The Wilson score interval of ``hits`` in ``n`` at 95 percent."""
    if not 0 <= hits <= n or n == 0:
        raise ValueError("hits must lie in 0 to n, with n above 0")
    share, spread = hits / n, _Z * _Z / n
    centre = share + spread / 2
    half = _Z * math.sqrt(share * (1 - share) / n + spread / (4 * n))
    return (centre - half) / (1 + spread), (centre + half) / (1 + spread)


def gate(counts: Mapping[int, PassCounts]) -> GateReading:
    """Reads the GRPO gate from every seed's counts on the paired pool.

    Go only if every seed's lower bound is above ``GATE``, No-Go only if
    every seed's upper bound is below it.

    Raises:
        ValueError: If there is no seed to read.
    """
    if not counts:
        raise ValueError("the gate reads every seed")
    bounds = [wilson(seed.mixed, seed.rows) for seed in counts.values()]
    if all(low > GATE for low, _ in bounds):
        return "go"
    if all(high < GATE for _, high in bounds):
        return "no-go"
    return "undecided"
