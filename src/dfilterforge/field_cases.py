"""The field generalization sets: their probes, sampler and committed cases.

Two held-out sets ask whether the SFT gain carries beyond the fields
training used (``docs/decisions/field-generalization.md``). Both are drawn
by the grammar of :mod:`dfilterforge.train_combos` and labelled by pinned
tshark on three probes that no other split, training set or pool uses:

- ``seenfield``, set A: compositions of the training atoms that training
  never saw, by canonical key or by the frames they select on the train
  probes;
- ``newfield``, set B: compositions of :mod:`dfilterforge.field_atoms`,
  whose fields no training atom uses.

``scripts/field_data.py`` samples, labels and filters the candidates and
commits them beside this module, one case per line of ``field_cases.jsonl``
with ``field_cases.manifest.json``; this module reads those files and
nothing else. Each case has two requests, worded from complementary
wordings of its atoms and two different sentence frames, so it gives two
model items like every other case. The labels are the frames the reference
filter selects, so they are not authored apart from it as the dev and test
labels are.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
from pathlib import Path
import random
from typing import Annotated, Literal, TypeAlias

from pydantic import Field
from pydantic import model_validator

from dfilterforge.benchmark import BenchmarkProbe
from dfilterforge.benchmark import capture_bytes
from dfilterforge.benchmark import RECIPES
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_atoms import FIELD_ATOMS
from dfilterforge.intent_ir import Expression
from dfilterforge.intent_ir import FrozenModel
from dfilterforge.intent_ir import IntentIrV1
from dfilterforge.train_atoms import Atom
from dfilterforge.train_atoms import ATOMS
from dfilterforge.train_combos import FRAMES
from dfilterforge.train_combos import render
from dfilterforge.train_combos import sample_expression
from dfilterforge.witnesses import append_witnesses
from dfilterforge.witnesses import WITNESS_NAMES

FieldSplit: TypeAlias = Literal["seenfield", "newfield"]
SEEN: FieldSplit = "seenfield"
NEW: FieldSplit = "newfield"
FIELD_SPLITS: tuple[FieldSplit, ...] = (SEEN, NEW)
# Seed, recipe rotation, reversed, and how many leading recipes repeat, as
# for the train probes, on seeds no other probe uses.
PROBES: tuple[tuple[int, int, bool, int], ...] = (
    (7101, 5, False, 4),
    (7102, 11, True, 0),
    (7103, 17, False, 2),
)
PROBE_IDS: tuple[str, ...] = tuple(f"field-{seed}" for seed, *_ in PROBES)
CASES_PATH = Path(__file__).with_name("field_cases.jsonl")
MANIFEST_PATH = Path(__file__).with_name("field_cases.manifest.json")
_MAX_CASES_BYTES = 4 << 20
_Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_CaseId = Annotated[str, Field(pattern=r"^(seenfield|newfield)-[0-9]{3}$")]


class FieldCaseError(DFilterForgeError, ValueError):
    """The committed field cases or their manifest are unusable."""


def atoms(split: FieldSplit) -> tuple[Atom, ...]:
    """The atom table a set draws from."""
    return ATOMS if split == SEEN else FIELD_ATOMS


def write_probes(directory: Path) -> tuple[BenchmarkProbe, ...]:
    """Writes the three field probes, each with the witness tail.

    Each capture is named after its probe id, as the live evaluator looks
    it up.
    """
    directory.mkdir(parents=True, exist_ok=True)
    probes: list[BenchmarkProbe] = []
    for (seed, offset, backwards, repeats), probe_id in zip(
        PROBES, PROBE_IDS, strict=True
    ):
        recipes = RECIPES[offset:] + RECIPES[:offset]
        recipes = tuple(reversed(recipes)) if backwards else recipes
        recipes += recipes[:repeats]
        path = directory / f"{probe_id}.pcap"
        capture = capture_bytes(recipes, seed)
        path.write_bytes(append_witnesses(capture, seed, len(recipes)))
        probes.append(BenchmarkProbe(probe_id, path, recipes + WITNESS_NAMES))
    return tuple(probes)


@dataclass(frozen=True)
class FieldCandidate:
    """One sampled composition and its two requests.

    Attributes:
        index: The candidate number within its set.
        expression: The composition, in request order.
        requests: The two requests: each atom worded once in each, with
            its two wordings split between them, in two different frames.
    """

    index: int
    expression: Expression
    requests: tuple[str, str]


def sample_pair(split: FieldSplit, index: int) -> FieldCandidate:
    """Samples candidate ``index`` of a set.

    Args:
        split: The set, which picks the atom table and the seed string.
        index: The candidate number, from 0.

    Returns:
        The composition and its two requests.
    """
    rng = random.Random(f"field-combos/{split}/{index}")
    expression, used = sample_expression(rng, atoms(split))
    picks = [rng.randrange(2) for _ in used]
    first = {
        atom.predicate: atom.wordings[pick] for atom, pick in zip(used, picks)
    }
    second = {
        atom.predicate: atom.wordings[1 - pick]
        for atom, pick in zip(used, picks)
    }
    frame_one, frame_two = rng.sample(FRAMES, 2)
    return FieldCandidate(
        index,
        expression,
        (
            frame_one.format(render(expression, first)),
            frame_two.format(render(expression, second)),
        ),
    )


class MutationV1(FrozenModel):
    """The near-wrong filter a case records, and the edit that made it."""

    edit: str = Field(min_length=1)
    filter: str = Field(min_length=1)


class FieldCaseRecordV1(FrozenModel):
    """One committed case: requests, target, filters and labels."""

    case_id: _CaseId
    split: FieldSplit
    candidate: int = Field(ge=0)
    requests: tuple[str, str]
    ir: IntentIrV1
    canonical_key: _Sha256
    filter: str = Field(min_length=1)
    mutation: MutationV1
    frames: dict[str, tuple[int, ...]]
    depth: int = Field(ge=0)
    predicates: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_identity(self) -> "FieldCaseRecordV1":
        """Ties the case id to its set and the labels to the field probes."""
        if not self.case_id.startswith(f"{self.split}-"):
            raise ValueError("case_id must start with the case's set")
        if tuple(self.frames) != PROBE_IDS:
            raise ValueError("labels must name the field probes in order")
        if self.requests[0] == self.requests[1]:
            raise ValueError("a case's two requests must differ")
        return self


class FieldProbeV1(FrozenModel):
    """One field probe as the build wrote it."""

    probe_id: str
    seed: int
    recipes: tuple[str, ...]
    capture_sha256: _Sha256


class FieldSetBuildV1(FrozenModel):
    """How one set's build went: what it read, kept and dropped by rule."""

    examined: int = Field(ge=0)
    kept: int = Field(ge=0)
    quota: dict[str, int]
    dropped: dict[str, int]


class FieldExclusionsV1(FrozenModel):
    """What set A may not repeat, counted as the build gathered it."""

    seed_one_candidates: int = Field(ge=0)
    keys: int = Field(ge=0)
    train_rows: int = Field(ge=0)
    dev_test_cases: int = Field(ge=0)
    frame_sets: int = Field(ge=0)


class FieldManifestV1(FrozenModel):
    """What the build of the committed cases recorded about itself."""

    schema_version: Literal["field-cases/1.0"]
    cases_sha256: _Sha256
    probes: tuple[FieldProbeV1, ...]
    sets: dict[FieldSplit, FieldSetBuildV1]
    exclusions: FieldExclusionsV1
    tools: dict[str, str]


@dataclass(frozen=True)
class FieldCase:
    """One committed case in the shape the split writer reads.

    It offers what a ready dev or test case offers the split writer: two
    requests, a canonical target, a reference and a mutation filter, and
    labels per probe, here read from the build's tshark run.
    """

    case_id: str
    split: FieldSplit
    paraphrases: tuple[str, str]
    expression: Expression
    reference_filter: str
    mutation_filter: str
    frames: Mapping[str, tuple[int, ...]]

    @property
    def canonical_ir(self) -> IntentIrV1:
        """Returns the canonical typed target for this case."""
        return IntentIrV1(expression=self.expression)

    def labels(self, probe: BenchmarkProbe) -> tuple[int, ...]:
        """The frames the reference filter selected on one field probe."""
        return self.frames[probe.probe_id]


def load_manifest(path: Path = MANIFEST_PATH) -> FieldManifestV1:
    """Reads the committed build manifest.

    Raises:
        FieldCaseError: If the manifest is missing or does not validate.
    """
    try:
        return FieldManifestV1.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        raise FieldCaseError(
            "field_cases_invalid", f"{path.name} is not usable"
        ) from None


def load_cases(
    path: Path = CASES_PATH, manifest_path: Path = MANIFEST_PATH
) -> tuple[FieldCase, ...]:
    """Reads the committed cases, after checking them against the manifest.

    Returns:
        Every case, set A first, in file order.

    Raises:
        FieldCaseError: If the file is missing, over its bound, not the
            bytes the manifest records, or holds an invalid or repeated
            case.
    """
    manifest = load_manifest(manifest_path)
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_CASES_BYTES + 1)
    except OSError:
        raise FieldCaseError(
            "field_cases_invalid", f"{path.name} is not readable"
        ) from None
    if len(data) > _MAX_CASES_BYTES:
        raise FieldCaseError(
            "field_cases_invalid", f"{path.name} is over its size bound"
        )
    if hashlib.sha256(data).hexdigest() != manifest.cases_sha256:
        raise FieldCaseError(
            "field_cases_invalid",
            f"{path.name} is not the bytes its build wrote",
        )
    try:
        records = [
            FieldCaseRecordV1.model_validate_json(line)
            for line in data.decode("utf-8").splitlines()
        ]
    except ValueError:
        raise FieldCaseError(
            "field_cases_invalid", f"{path.name} holds an invalid case"
        ) from None
    if len({record.case_id for record in records}) != len(records):
        raise FieldCaseError(
            "field_cases_invalid", f"{path.name} repeats a case id"
        )
    return tuple(
        FieldCase(
            case_id=record.case_id,
            split=record.split,
            paraphrases=record.requests,
            expression=record.ir.expression,
            reference_filter=record.filter,
            mutation_filter=record.mutation.filter,
            frames=record.frames,
        )
        for record in records
    )
