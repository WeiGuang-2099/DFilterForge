"""Build the field generalization sets from the training grammar and tshark.

Set A (``seenfield``) draws compositions of the training atoms, set B
(``newfield``) compositions of :mod:`dfilterforge.field_atoms`, both with
:func:`dfilterforge.field_cases.sample_pair`. Each set reads its candidates
in index order until it holds ``QUOTA`` cases of two predicates and as many
of three. A candidate is dropped by the first rule it hits, in
``DROP_RULES`` order:

- ``quota``: one predicate, or a predicate count whose quota is full;
- ``compile``: it does not compile against the frozen catalog;
- ``shortcut``: either request lets the target break a shortcut rule;
- ``seen_key`` (A only): its canonical key is a ready dev or test gold's,
  or that of one of the first ``SEED_ONE_CANDIDATES`` candidates of the
  training sampler's seed, which holds the training set, the preference
  pool and every candidate either dropped;
- ``duplicate_key``: an earlier candidate of the set had its key;
- ``degenerate``: it selects no frame on any field probe, or every frame
  on all three;
- ``seen_frames`` (A only): on the train probes it selects the frames a
  training row or a ready dev or test gold selects there;
- ``no_mutant``: no single-site mutant that compiles selects other frames
  on the field probes.

A kept case's labels are the frames its reference filter selects on each
field probe, and its near-wrong filter is the first mutant, in
:func:`dfilterforge.mutants.single_site_mutants` order, that selects other
frames there. Writes ``field_cases.jsonl`` and ``field_cases.manifest.json``
into ``src/dfilterforge``; ``--check`` rebuilds both and compares them byte
for byte. ``--quota`` builds or checks a smaller quota. Predicate counts
never share a canonical key, so each set's cases are then the first cases
of each count in the full build, in the same order: the tests rebuild such
a prefix rather than the whole build. Exit 0 on success, 1 on a mismatch,
2 on an execution failure.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType

from dfilterforge import __version__
from dfilterforge.benchmark import BenchmarkProbe
from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.catalog_runtime import bind_catalog
from dfilterforge.catalog_runtime import tshark_types
from dfilterforge.compiler import compile_intent
from dfilterforge.compiler import CompileError
from dfilterforge.errors import DFilterForgeError
from dfilterforge.field_atoms import FIELD_ATOMS
from dfilterforge.field_cases import FIELD_SPLITS
from dfilterforge.field_cases import FieldCandidate
from dfilterforge.field_cases import FieldSplit
from dfilterforge.field_cases import PROBES
from dfilterforge.field_cases import sample_pair
from dfilterforge.field_cases import SEEN
from dfilterforge.field_cases import write_probes
from dfilterforge.field_catalog import CatalogError
from dfilterforge.field_catalog import FieldCatalogV1
from dfilterforge.intent_ir import IntentIrV1
from dfilterforge.intent_ir import walk_predicates
from dfilterforge.model_split import model_semantic_cases
from dfilterforge.mutants import single_site_mutants
from dfilterforge.runner import RunnerError
from dfilterforge.runner import TsharkRunner
from dfilterforge.shortcuts import find_shortcuts
from dfilterforge.shortcuts import references
from dfilterforge.train_atoms import ATOMS
from dfilterforge.train_combos import canonical_key
from dfilterforge.train_combos import depth
from dfilterforge.train_combos import sample_combo

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "src" / "dfilterforge"
TRAIN_ROWS = ROOT / "data" / "train" / "v1" / "train.jsonl"
CASES_NAME = "field_cases.jsonl"
MANIFEST_NAME = "field_cases.manifest.json"
QUOTA = 64
PREDICATE_COUNTS = (2, 3)
# The training sampler's seed and how many of its candidates set A may not
# repeat: 0 to 2,399 built the training set, 2,400 to 8,399 the preference
# pool (docs/decisions/preference-stage.md).
SAMPLER_SEED = 1
SEED_ONE_CANDIDATES = 8400
# A set that cannot fill its quotas within this many candidates fails.
MAX_CANDIDATES = 20000
DROP_RULES = tuple(
    "quota compile shortcut seen_key duplicate_key degenerate seen_frames"
    " no_mutant".split()
)
# The runner codes of a filter tshark refuses; a mutant with one is passed
# over, while every other runner failure stops the build.
_REFUSED = frozenset({"filter_rejected", "filter_unknown_field"})
_MISMATCH = 1
_FAILURE = 2

Signature = tuple[tuple[int, ...], ...]
Record = dict[str, object]


def _load_train_data() -> ModuleType:
    """Loads scripts/train_data.py by path, for its train probes."""
    spec = importlib.util.spec_from_file_location(
        "field_data_train_data", Path(__file__).with_name("train_data.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/train_data.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


train_data = _load_train_data()


class Labeller:
    """Runs filters on probes with the pinned runner."""

    def __init__(self, runner: TsharkRunner) -> None:
        self.runner = runner

    def frames(
        self, probes: Sequence[BenchmarkProbe], display_filter: str
    ) -> Signature:
        """Returns the frames one filter selects on each probe."""
        return tuple(
            self.runner.run(probe.capture_path, display_filter).frames
            for probe in probes
        )


class Seen:
    """What set A may not repeat, gathered once per build."""

    def __init__(
        self,
        labeller: Labeller,
        train_probes: Sequence[BenchmarkProbe],
        catalog: FieldCatalogV1,
    ) -> None:
        cases = model_semantic_cases()
        rows = [
            json.loads(line)
            for line in TRAIN_ROWS.read_text("utf-8").splitlines()
        ]
        self.keys = frozenset(
            {
                canonical_key(sample_combo(SAMPLER_SEED, index).expression)
                for index in range(SEED_ONE_CANDIDATES)
            }
            | {canonical_key(case.expression) for case in cases}
        )
        self.frames = frozenset(
            {
                tuple(tuple(selected) for selected in row["frames"])
                for row in rows
            }
            | {
                labeller.frames(
                    train_probes, compile_intent(case.canonical_ir, catalog)
                )
                for case in cases
            }
        )
        self.counts = {
            "seed_one_candidates": SEED_ONE_CANDIDATES,
            "keys": len(self.keys),
            "train_rows": len(rows),
            "dev_test_cases": len(cases),
            "frame_sets": len(self.frames),
        }


@dataclass(frozen=True)
class Context:
    """What every set's build shares.

    Attributes:
        labeller: The pinned runner.
        probes: The field probes, which label the cases.
        train_probes: The train probes, where set A's frames are compared.
        catalog: The bound catalog every candidate compiles against.
        types: The bound fields' tshark types, for the shortcut rules.
        seen: What set A may not repeat.
    """

    labeller: Labeller
    probes: tuple[BenchmarkProbe, ...]
    train_probes: tuple[BenchmarkProbe, ...]
    catalog: FieldCatalogV1
    types: Mapping[str, str]
    seen: Seen


class SetBuild:
    """Reads one set's candidates in order and keeps the admitted ones."""

    def __init__(
        self, split: FieldSplit, context: Context, quota: int = QUOTA
    ) -> None:
        self.split = split
        self.context = context
        self.limit = quota
        self.keys: set[str] = set()
        self.quota: Counter[int] = Counter()
        self.dropped: dict[str, int] = dict.fromkeys(DROP_RULES, 0)
        self.records: list[Record] = []

    @property
    def full(self) -> bool:
        """Whether every predicate count has its quota."""
        return all(
            self.quota[count] >= self.limit for count in PREDICATE_COUNTS
        )

    def _degenerate(self, frames: Signature) -> bool:
        return not any(frames) or all(
            len(selected) == len(probe.recipes)
            for selected, probe in zip(frames, self.context.probes)
        )

    def _mutation(
        self, intent: IntentIrV1, frames: Signature
    ) -> tuple[str, str] | None:
        """The first single-site mutant that selects other frames.

        A mutant that does not compile, or whose filter tshark refuses, has
        no frames and is passed over. Any other failure, a timeout among
        them, stops the build, so a loaded host cannot pick another mutant.
        """
        labeller = self.context.labeller
        mutants = single_site_mutants(intent)
        catalog = bind_catalog(
            labeller.runner, (intent, *(mutant.intent for mutant in mutants))
        )
        for mutant in mutants:
            try:
                mutant_filter = compile_intent(mutant.intent, catalog)
            except (CompileError, CatalogError):
                continue
            try:
                selected = labeller.frames(self.context.probes, mutant_filter)
            except RunnerError as error:
                if error.code not in _REFUSED:
                    raise
                continue
            if selected != frames:
                return mutant.edit, mutant_filter
        return None

    def _static_rule(self, candidate: FieldCandidate) -> str | None:
        """The first rule that needs no tshark run, if any is hit."""
        intent = IntentIrV1(expression=candidate.expression)
        key = canonical_key(candidate.expression)
        hits = any(
            find_shortcuts(references(intent), request, self.context.types)
            for request in candidate.requests
        )
        rule = None
        if hits:
            rule = "shortcut"
        elif self.split == SEEN and key in self.context.seen.keys:
            rule = "seen_key"
        elif key in self.keys:
            rule = "duplicate_key"
        self.keys.add(key)
        return rule

    def admit(self, candidate: FieldCandidate) -> None:
        """Keeps the candidate as the next case, or counts its drop rule."""
        count = len(walk_predicates(candidate.expression))
        if count not in PREDICATE_COUNTS or self.quota[count] >= self.limit:
            self.dropped["quota"] += 1
            return
        context = self.context
        intent = IntentIrV1(expression=candidate.expression)
        try:
            display_filter = compile_intent(intent, context.catalog)
        except (CompileError, CatalogError):
            self.dropped["compile"] += 1
            return
        rule = self._static_rule(candidate)
        if rule is not None:
            self.dropped[rule] += 1
            return
        frames = context.labeller.frames(context.probes, display_filter)
        mutation = None
        if self._degenerate(frames):
            rule = "degenerate"
        elif self.split == SEEN and (
            context.labeller.frames(context.train_probes, display_filter)
            in context.seen.frames
        ):
            rule = "seen_frames"
        else:
            mutation = self._mutation(intent, frames)
        if mutation is None:
            self.dropped[rule or "no_mutant"] += 1
            return
        self.quota[count] += 1
        self.records.append(
            {
                "case_id": f"{self.split}-{len(self.records) + 1:03d}",
                "split": self.split,
                "candidate": candidate.index,
                "requests": list(candidate.requests),
                "ir": intent.model_dump(mode="json"),
                "canonical_key": canonical_key(candidate.expression),
                "filter": display_filter,
                "mutation": {"edit": mutation[0], "filter": mutation[1]},
                "frames": {
                    probe.probe_id: list(selected)
                    for probe, selected in zip(context.probes, frames)
                },
                "depth": depth(candidate.expression),
                "predicates": count,
            }
        )

    def summary(self) -> dict[str, object]:
        """What the manifest records about this set's build."""
        # Every candidate read is either kept or dropped by one rule.
        return {
            "examined": len(self.records) + sum(self.dropped.values()),
            "kept": len(self.records),
            "quota": {str(count): self.limit for count in PREDICATE_COUNTS},
            "dropped": self.dropped,
        }


def _catalog(runner: TsharkRunner) -> FieldCatalogV1:
    """Binds every atom's field and every dev and test gold's."""
    return bind_catalog(
        runner,
        tuple(
            IntentIrV1(expression=atom.predicate)
            for atom in (*ATOMS, *FIELD_ATOMS)
        )
        + tuple(case.canonical_ir for case in model_semantic_cases()),
    )


def _fill(split: FieldSplit, context: Context, quota: int) -> SetBuild:
    """Reads a set's candidates in order until its quotas are full.

    Raises:
        DFilterForgeError: With ``set_unfilled`` when the quotas are not
            full within ``MAX_CANDIDATES`` candidates.
    """
    set_build = SetBuild(split, context, quota)
    for index in range(MAX_CANDIDATES):
        if set_build.full:
            break
        set_build.admit(sample_pair(split, index))
    if not set_build.full:
        raise DFilterForgeError(
            "set_unfilled", f"{split} did not fill its quotas"
        )
    return set_build


def build(directory: Path, runner: TsharkRunner, quota: int = QUOTA) -> None:
    """Builds both sets and writes the cases and the manifest.

    Args:
        directory: Where the two files are written.
        runner: The pinned runner that labels every candidate.
        quota: Cases of each predicate count each set keeps.

    Raises:
        DFilterForgeError: With ``set_unfilled`` when a set cannot fill its
            quotas within ``MAX_CANDIDATES`` candidates.
    """
    labeller = Labeller(runner)
    catalog = _catalog(runner)
    types = tshark_types(field.abbreviation for field in catalog.fields)
    with TemporaryDirectory(prefix="dfilterforge-field-") as staging:
        probes = write_probes(Path(staging) / "field")
        train_probes = train_data.write_probes(Path(staging) / "train")
        seen = Seen(labeller, train_probes, catalog)
        context = Context(
            labeller, probes, tuple(train_probes), catalog, types, seen
        )
        builds = [_fill(split, context, quota) for split in FIELD_SPLITS]
        probe_rows = [
            {
                "probe_id": probe.probe_id,
                "seed": seed,
                "recipes": list(probe.recipes),
                "capture_sha256": file_sha256(probe.capture_path),
            }
            for probe, (seed, *_) in zip(probes, PROBES)
        ]
    encoded = "".join(
        canonical_json(record) + "\n"
        for set_build in builds
        for record in set_build.records
    ).encode("utf-8")
    manifest = {
        "schema_version": "field-cases/1.0",
        "cases_sha256": hashlib.sha256(encoded).hexdigest(),
        "probes": probe_rows,
        "sets": {set_build.split: set_build.summary() for set_build in builds},
        "exclusions": seen.counts,
        "tools": {
            "tshark": runner.version(),
            "catalog": catalog.source_catalog_hash,
            "dfilterforge": __version__,
        },
    }
    directory.mkdir(parents=True, exist_ok=True)
    # Bytes, so a Windows checkout writes what the test image does.
    (directory / CASES_NAME).write_bytes(encoded)
    (directory / MANIFEST_NAME).write_bytes(
        (canonical_json(manifest) + "\n").encode("utf-8")
    )


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def check(directory: Path, runner: TsharkRunner, quota: int = QUOTA) -> bool:
    """Rebuilds the sets and compares both files byte for byte.

    A missing committed file is a mismatch.
    """
    with TemporaryDirectory(prefix="dfilterforge-field-check-") as rebuilt:
        build(Path(rebuilt), runner, quota)
        return all(
            (Path(rebuilt) / name).read_bytes() == _read(directory / name)
            for name in (CASES_NAME, MANIFEST_NAME)
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Builds or checks the field sets; returns the exit status."""
    parser = argparse.ArgumentParser(description="Build the field sets.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--quota", type=int, default=QUOTA)
    args = parser.parse_args(argv)
    if not 1 <= args.quota <= QUOTA:
        parser.error(f"--quota must be between 1 and {QUOTA}")
    try:
        if args.check:
            if check(args.output_dir, TsharkRunner(), args.quota):
                return 0
            print("the field sets differ from their rebuild", file=sys.stderr)
            return _MISMATCH
        build(args.output_dir, TsharkRunner(), args.quota)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    except OSError as error:
        print(f"io_error: {error.strerror}", file=sys.stderr)
        return _FAILURE
    print(f"{CASES_NAME} sha256 {file_sha256(args.output_dir / CASES_NAME)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
