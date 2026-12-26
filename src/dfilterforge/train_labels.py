"""Labels answers to training prompts with pinned tshark.

``docs/decisions/preference-stage.md`` (Labels and the verifier) registers
the rules. An answer to a ready row is judged as
:func:`dfilterforge.scoring.score_item` judges a C4 answer, against the
frames the row's gold selects on the train probes. That module reads the
dev and test gold, which nothing that labels training data may, so its
rules are restated here, and ``tests/test_train_labels.py`` holds the two
to each other on the base model's and the SFT seeds' dev C4 answers.

An answer to a needs_clarification row passes when its status is
needs_clarification and its slots are exactly the row's.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from dfilterforge.catalog_runtime import bind_catalog
from dfilterforge.catalog_runtime import tshark_types
from dfilterforge.compiler import compile_intent
from dfilterforge.compiler import CompileError
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_catalog import CatalogError
from dfilterforge.generation import GenerationError
from dfilterforge.generation import parse_typed_ir_response
from dfilterforge.intent_ir import GenerationResultV1
from dfilterforge.intent_ir import GenerationStatus
from dfilterforge.intent_ir import MissingSlot
from dfilterforge.runner import RunnerError
from dfilterforge.runner import TsharkRunner
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.shortcuts import find_shortcuts
from dfilterforge.shortcuts import references

# The codes scoring charges to an answer (dfilterforge.scoring). A bound of
# the last set can be the gold's fault too, so it is charged only once the
# gold runs clean.
_CATALOG_CODES = frozenset(
    "unknown_field ambiguous_field unsupported_type unsupported_operator"
    " type_mismatch".split()
)
_FILTER_CODES = frozenset(
    "filter_invalid filter_too_large filter_rejected"
    " filter_unknown_field".split()
)
_BOUND_CODES = frozenset({"timeout", "output_limit", "frame_limit"})
WORKERS = 8

Frames = tuple[tuple[int, ...], ...]


@dataclass(frozen=True, slots=True)
class Gold:
    """What a right answer to one training prompt is.

    Attributes:
        request: The request the model saw, which grounds an answer's values.
        display_filter: The row's own filter.
        frames: The frames it selects on each probe.
        slots: What the row leaves open; empty for a ready row.
    """

    request: str
    display_filter: str
    frames: Frames
    slots: frozenset[MissingSlot] = frozenset()


@dataclass(frozen=True, slots=True)
class Label:
    """The verdict on one answer, under scoring's outcome names.

    Attributes:
        outcome: The outcome; of a needs_clarification row's answers only
            ``abstained`` can pass.
        passed: Whether the answer is right.
        error_code: Why the answer is malformed or invalid.
        display_filter: The filter a ready answer compiles to.
        frames: The frames it selects on each probe, once it ran.
    """

    outcome: OutcomeV1
    passed: bool = False
    error_code: str | None = None
    display_filter: str | None = None
    frames: Frames | None = None


@dataclass(frozen=True, slots=True)
class _Read:
    """One answer's text, read once for every row that got it."""

    parsed: GenerationResultV1 | None = None
    display_filter: str | None = None
    error_code: str | None = None


def _read(text: str, runner: TsharkRunner) -> _Read:
    """Parses an answer and compiles a ready one."""
    try:
        parsed = parse_typed_ir_response(text)
    except GenerationError as error:
        return _Read(error_code=error.code)
    if parsed.intent_ir is None:
        return _Read(parsed)
    try:
        catalog = bind_catalog(runner, (parsed.intent_ir,))
        compiled = compile_intent(parsed.intent_ir, catalog)
    except CatalogError as error:
        if error.code not in _CATALOG_CODES:
            raise
        return _Read(parsed, error_code=error.code)
    except CompileError as error:
        if error.code != "invalid_value":
            raise
        return _Read(parsed, error_code=error.code)
    return _Read(parsed, compiled)


def select(
    runner: TsharkRunner, captures: Sequence[Path], filters: Iterable[str]
) -> dict[str, Frames | str]:
    """Runs each filter once on every capture, ``WORKERS`` at a time.

    One that meets a resource bound runs again, alone, since its neighbours
    may be what slowed it.

    Returns:
        By filter, the frames it selects on each capture, or the error code
        that tshark's refusal or a resource bound gives it.
    """

    def run(display_filter: str) -> Frames | str:
        try:
            return tuple(
                runner.run(capture, display_filter).frames
                for capture in captures
            )
        except RunnerError as error:
            if error.code in _FILTER_CODES | _BOUND_CODES:
                return error.code
            raise

    ordered = sorted(set(filters))
    runner.version()
    with ThreadPoolExecutor(WORKERS) as pool:
        ran = dict(zip(ordered, pool.map(run, ordered), strict=True))
    return {
        text: run(text) if found in _BOUND_CODES else found
        for text, found in ran.items()
    }


class LabelError(DFilterForgeError):
    """A failure that no answer can be charged with."""


def _shortcut(read: _Read, request: str) -> bool:
    """Whether a ready answer breaks a shortcut rule against its request."""
    assert read.parsed is not None and read.parsed.intent_ir is not None
    found = references(read.parsed.intent_ir)
    return bool(find_shortcuts(found, request, tshark_types(found.fields)))


def _label(gold: Gold, read: _Read, ran: Mapping[str, Frames | str]) -> Label:
    """Judges one answer to one row."""
    parsed = read.parsed
    if parsed is None:
        return Label(OutcomeV1.MALFORMED, error_code=read.error_code)
    if parsed.status is not GenerationStatus.READY:
        asks = parsed.status is GenerationStatus.NEEDS_CLARIFICATION
        # An answer may ask and name no slot, which is right for no row.
        named = frozenset(parsed.missing_slots)
        right = asks and bool(gold.slots) and named == gold.slots
        return Label(OutcomeV1.ABSTAINED, passed=right)
    if gold.slots:
        return Label(OutcomeV1.FALSE_READY, display_filter=read.display_filter)
    if read.display_filter is None:
        return Label(OutcomeV1.INVALID, error_code=read.error_code)
    frames = ran[read.display_filter]
    if isinstance(frames, str):
        return Label(
            OutcomeV1.INVALID,
            error_code=frames,
            display_filter=read.display_filter,
        )
    outcome = OutcomeV1.SILENT_WRONG
    if frames == gold.frames:
        outcome = (
            OutcomeV1.SHORTCUT
            if _shortcut(read, gold.request)
            else OutcomeV1.STRONG_EXACT
        )
    return Label(
        outcome,
        passed=outcome is OutcomeV1.STRONG_EXACT,
        display_filter=read.display_filter,
        frames=frames,
    )


def label_answers(
    golds: Mapping[str, Gold],
    answers: Iterable[tuple[str, str]],
    captures: Sequence[Path],
    runner: TsharkRunner,
) -> dict[tuple[str, str], Label]:
    """Labels each distinct answer to each row.

    Args:
        golds: Every row's gold by row id.
        answers: (row id, answer text) pairs; repeats are labelled once.
        captures: The probes that ``Gold.frames`` lists, in its order.
        runner: The pinned bounded runner.

    Raises:
        LabelError: If an answer meets a resource bound that the row's own
            filter meets too, so neither can be judged.
    """
    pairs = tuple(dict.fromkeys(answers))
    read = {text: _read(text, runner) for text in {t for _, t in pairs}}
    # An answer to a needs_clarification row is never executed.
    filters = {
        (row, text): read[text].display_filter
        for row, text in pairs
        if not golds[row].slots
    }
    ran = select(runner, captures, filter(None, filters.values()))
    bounded = {
        row
        for (row, _), text in filters.items()
        if text is not None and ran[text] in _BOUND_CODES
    }
    clean = select(
        runner, captures, (golds[row].display_filter for row in bounded)
    )
    for row in sorted(bounded):
        if clean[golds[row].display_filter] != golds[row].frames:
            raise LabelError("row_aborted", f"{row}: its gold does not run")
    return {
        (row, text): _label(golds[row], read[text], ran) for row, text in pairs
    }


def tail_free_accepts(
    golds: Mapping[str, Gold],
    labels: Mapping[tuple[str, str], Label],
    captures: Sequence[Path],
    lengths: Sequence[int],
    runner: TsharkRunner,
) -> dict[tuple[str, str], bool | None]:
    """Asks verifier v1 about every answer that v2 finds silent-wrong.

    Verifier v1 reads the same probes without the witness tail, so its label
    is the row's cut to the frames before it.

    Args:
        golds: Every row's gold by row id.
        labels: What :func:`label_answers` returned.
        captures: The probes cut before the witness tail.
        lengths: How many frames each of them holds.
        runner: The pinned bounded runner.

    Returns:
        By (row id, answer): whether v1 finds it strong exact, or None for a
        row that selects nothing before the tail, which v1 cannot score.
    """
    wrong = {
        pair: label.display_filter
        for pair, label in labels.items()
        if label.outcome is OutcomeV1.SILENT_WRONG
        and label.display_filter is not None
    }
    ran = select(runner, captures, wrong.values())
    accepts: dict[tuple[str, str], bool | None] = {}
    for (row, text), display_filter in wrong.items():
        gold = golds[row]
        cut = tuple(
            tuple(frame for frame in frames if frame <= length)
            for frames, length in zip(gold.frames, lengths, strict=True)
        )
        accepts[row, text] = (
            ran[display_filter] == cut
            and not _shortcut(_read(text, runner), gold.request)
            if any(cut)
            else None
        )
    return accepts
