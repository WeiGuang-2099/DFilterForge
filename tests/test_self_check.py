"""The registered self-check on the committed served dev answers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfilterforge.self_check import ITEMS
from dfilterforge.self_check import self_check

_RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
pytestmark = pytest.mark.skipif(not _RESULTS.is_dir(), reason="no docs/ tree")


@pytest.fixture(name="served")
def fixture_served() -> list[str]:
    path = _RESULTS / "dev-qwen3-1.7b-sft-s17-2026-10-07" / "completions"
    batch = json.loads((path / "C4.json").read_text("utf-8"))
    return [reply["response_text"] for reply in batch["completions"]]


def test_the_served_answers_pass_against_themselves(served: list[str]) -> None:
    check = self_check(served, served)

    assert check.passed
    assert check.equal == ITEMS
    assert 0 < check.parsed == check.served_parsed < ITEMS


def test_each_registered_condition_stops_the_session(
    served: list[str],
) -> None:
    def change(count: int, text: str, keep_parsing: bool = False) -> list[str]:
        """Replaces ``count`` answers, those that parse unless told not to."""
        answers = list(served)
        for index, answer in enumerate(served):
            parses = self_check([answer] * ITEMS, served).parsed > 0
            if count and parses is not keep_parsing:
                answers[index] = text + ("" if keep_parsing else answer)
                count -= 1
        assert not count
        return answers

    assert self_check(change(4, "x"), served).passed
    assert not self_check(change(5, "x"), served).passed
    assert not self_check(change(1, "<think>\n"), served).passed
    assert not self_check([served[0]] * ITEMS, served).passed
    # Spaces outside the JSON change bytes and no parse.
    assert self_check(change(8, " "), served).passed
    assert not self_check(change(9, " "), served).passed
