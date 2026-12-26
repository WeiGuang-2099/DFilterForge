"""The dev self-check a sampling session must pass before it samples.

``docs/decisions/preference-stage.md`` (Sampling) registers it. The offline
engine answers the 40 dev C4 prompts greedily, and its answers are set
against the ones the server gave with the same adapter. It catches a wrong
chat template, thinking left on or a broken parser. It does not show that
the two paths are equivalent, and it bounds no reading.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from dfilterforge.generation import GenerationError
from dfilterforge.generation import parse_typed_ir_response

ITEMS = 40
# How many fewer answers may parse than of the served ones, net.
MAX_PARSE_DROP = 4
# How many answers must equal the served one byte for byte, of ITEMS.
MIN_EQUAL = 32
_THINK_TAGS = ("<think>", "</think>")


@dataclass(frozen=True, slots=True)
class SelfCheck:
    """What one self-check counted.

    Attributes:
        served_parsed: Served answers that parse under the C4 contract.
        parsed: Offline answers that do.
        thinking: Offline answers that hold a think tag.
        distinct: Different offline answers.
        equal: Offline answers equal to the served one byte for byte.
    """

    served_parsed: int
    parsed: int
    thinking: int
    distinct: int
    equal: int

    @property
    def passed(self) -> bool:
        """Whether sampling may start."""
        return (
            self.served_parsed - self.parsed <= MAX_PARSE_DROP
            and self.thinking == 0
            and self.distinct > 1
            and self.equal >= MIN_EQUAL
        )


def _parses(text: str) -> bool:
    try:
        parse_typed_ir_response(text)
    except GenerationError:
        return False
    return True


def self_check(answers: Sequence[str], served: Sequence[str]) -> SelfCheck:
    """Counts what the registered conditions read.

    Args:
        answers: The offline engine's greedy answers, in item order.
        served: The served answers of the same adapter, in the same order.

    Raises:
        ValueError: If either side does not hold one answer per item.
    """
    if len(answers) != ITEMS or len(served) != ITEMS:
        raise ValueError(f"the self-check compares {ITEMS} answers")
    return SelfCheck(
        served_parsed=sum(map(_parses, served)),
        parsed=sum(map(_parses, answers)),
        thinking=sum(
            any(tag in text for tag in _THINK_TAGS) for text in answers
        ),
        distinct=len(set(answers)),
        equal=sum(a == b for a, b in zip(answers, served, strict=True)),
    )
