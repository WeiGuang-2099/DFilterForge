"""Label the preference stage's samples with pinned tshark.

``docs/decisions/preference-stage.md`` (Labels and the verifier) registers
the rules. ``--source`` names one seed's sampler output, copied from the
volume into the ignored ``artifacts/`` tree. Every answer in it is labelled
on the train probes and written to
``docs/results/preference/sampling-<n>/s<seed>/``. A seed that its self-check
stopped has no answer to label; its self-check answers are published there.
``--check`` labels a drawn subsample of the committed samples again, which is
what CI has time for, runs the audit probes again and compares both.

``scripts/preference_readings.py`` makes the pairs and the tables from these
files, without tshark.

Exit 0 on success, 1 on a mismatch, 2 on an execution failure.
"""

# The builders load a sibling script and report errors in the same lines.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import gzip
import hashlib
import importlib.util
from itertools import islice
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
from typing import Any

from dfilterforge.canonical import canonical_json
from dfilterforge.errors import DFilterForgeError
from dfilterforge.intent_ir import MissingSlot
from dfilterforge.preference_pairs import pair
from dfilterforge.preference_pairs import Sample
from dfilterforge.runner import TsharkRunner
from dfilterforge.score_summary import OutcomeV1
from dfilterforge.train_labels import Gold
from dfilterforge.train_labels import Label
from dfilterforge.train_labels import label_answers
from dfilterforge.train_labels import select
from dfilterforge.train_labels import tail_free_accepts
from dfilterforge.witness_replay import tail_free

ROOT = Path(__file__).resolve().parents[1]
TRAIN = ROOT / "data" / "train"
RESULTS = ROOT / "docs" / "results" / "preference"
SAMPLES = "samples.jsonl"
GREEDY = "greedy.jsonl"
SELF_CHECK = "self_check.jsonl"
MANIFEST = "manifest.json"
# A row's side of the pool, or its set if SFT trained on it.
PAIRED = "paired"
# How many samples of each seed --check labels again. The note has it fixed
# here before the first sampling request, from the time a label takes: 0.16 s
# in the test image on two CPUs, so about three minutes for a sampling.
RELABELLED = 400

Row = dict[str, Any]


def _load_train_data() -> ModuleType:
    path = Path(__file__).resolve().parent / "train_data.py"
    spec = importlib.util.spec_from_file_location("train_data", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("train_data.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


train_data = _load_train_data()


class LabelsError(DFilterForgeError):
    """Sampler output or committed labels that are not what they should be."""


@dataclass(frozen=True, slots=True)
class Member:
    """One sampled row: where it is counted and what answers it.

    Attributes:
        group: ``v1``, ``paired`` or ``held_out``.
        predicates: How many predicates its gold holds.
        gold: What a right answer to its prompt is.
    """

    group: str
    predicates: int
    gold: Gold

    @property
    def ready(self) -> bool:
        """Whether a filter answers it."""
        return not self.gold.slots


def members() -> dict[str, Member]:
    """Every sampled row by id, in the order the sampler answers them."""
    found: dict[str, Member] = {}
    for path in (
        TRAIN / "v1" / "train.jsonl",
        TRAIN / "pool-v1" / "pool.jsonl",
    ):
        for row in map(json.loads, path.read_text("utf-8").splitlines()):
            found[row["id"]] = Member(
                row.get("side", "v1"),
                row["predicates"],
                Gold(
                    row["request"],
                    row["filter"],
                    tuple(tuple(frames) for frames in row["frames"]),
                    frozenset(map(MissingSlot, row["target"]["missing_slots"])),
                ),
            )
    return found


def lines(rows: Iterable[Row]) -> bytes:
    """Encodes one JSON object per line, in ASCII as the sampler writes it.

    An answer may hold a character that splits lines or has no UTF-8 form.
    """
    return "".join(
        json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n"
        for row in rows
    ).encode("ascii")


def pack(data: bytes) -> bytes:
    """Compresses without a timestamp, so equal lines pack alike."""
    return gzip.compress(data, compresslevel=9, mtime=0)


def _rows(data: bytes, digest: str, name: str) -> list[Row]:
    """Parses lines that must have the digest their manifest records."""
    if hashlib.sha256(data).hexdigest() != digest:
        raise LabelsError("digest_mismatch", f"{name} is not its manifest's")
    return [json.loads(line) for line in data.splitlines()]


def _folder(run: Row) -> Path:
    """Where the labels of the run with this sampler manifest are committed."""
    return RESULTS / f"sampling-{run['sampling']}" / f"s{run['seed']}"


def _name(folder: Path) -> str:
    """A seed's folder as a report names it: its sampling, then the seed.

    Every sampling has a folder for each seed, so the seed alone would not
    say which one a line is about.
    """
    return f"{folder.parent.name}/{folder.name}"


def published(folder: Path) -> Row:
    """Reads one seed's committed manifest.

    Raises:
        LabelsError: If there is none, or the folder or the self-check answers
            in it are not the ones it records.
    """
    if not (folder / MANIFEST).is_file():
        raise LabelsError("not_labelled", f"{_name(folder)} has no labels")
    manifest = json.loads((folder / MANIFEST).read_text("utf-8"))
    if folder != _folder(manifest["run"]):
        raise LabelsError("misplaced", f"{_name(folder)} holds another run")
    digest = manifest["run"]["files"][SELF_CHECK]
    _rows((folder / SELF_CHECK).read_bytes(), digest, SELF_CHECK)
    return manifest


def was_sampled(folder: Path) -> bool:
    """Whether a committed seed passed its self-check, and so has samples."""
    return published(folder)["run"]["self_check"]["passed"]


def committed(folder: Path, name: str) -> list[Row]:
    """Reads one committed file of labelled answers.

    Raises:
        LabelsError: As :func:`published`, or if the file's lines are not the
            ones the manifest records.
    """
    digest = published(folder)["files"][name]
    data = gzip.decompress((folder / f"{name}.gz").read_bytes())
    return _rows(data, digest, name)


def samples_by_row(rows: Iterable[Row]) -> dict[str, list[Sample]]:
    """Groups labelled samples by their row's id."""
    groups: dict[str, list[Sample]] = {}
    for row in rows:
        groups.setdefault(row["id"], []).append(
            Sample(
                row["number"],
                row["text"],
                row["finish_reason"],
                OutcomeV1(row["outcome"]),
                row["passed"],
            )
        )
    return groups


class Probes:
    """The captures one labelling reads, written once.

    Attributes:
        labels: The three train probes, whose frames the rows' gold lists.
        bare: The same three cut before the witness tail, for verifier v1.
        lengths: How many frames each of ``bare`` holds.
        audit: Three more, which label nothing.
    """

    def __init__(self, directory: Path) -> None:
        probes = train_data.write_probes(directory / "train")
        audit = train_data.write_probes(
            directory / "audit", train_data.AUDIT_PROBES
        )
        (directory / "bare").mkdir()
        cut = tail_free(probes, directory / "bare")
        self.labels = [probe.capture_path for probe in probes]
        self.bare = [found.path for found in cut]
        self.lengths = [found.frames for found in cut]
        self.audit = [probe.capture_path for probe in audit]


def _labelled(row: Row, label: Label) -> Row:
    """One answer's line with its label."""
    return row | {
        "outcome": label.outcome.value,
        "passed": label.passed,
        "error_code": label.error_code,
        "filter": label.display_filter,
    }


def _label(
    rows: Sequence[Row],
    sampled: Mapping[str, Member],
    probes: Probes,
    runner: TsharkRunner,
) -> list[Row]:
    """Labels answers, with what verifier v1 says of the silent-wrong ones."""
    golds = {name: member.gold for name, member in sampled.items()}
    labels = label_answers(
        golds, ((row["id"], row["text"]) for row in rows), probes.labels, runner
    )
    v1 = tail_free_accepts(golds, labels, probes.bare, probes.lengths, runner)
    return [
        _labelled(row, labels[row["id"], row["text"]])
        | {"v1_accepts": v1.get((row["id"], row["text"]))}
        for row in rows
    ]


def _audit(
    rows: Sequence[Row],
    sampled: Mapping[str, Member],
    captures: Sequence[Path],
    runner: TsharkRunner,
) -> dict[tuple[str, int], bool]:
    """Runs the chosen answer of each ready pair on the audit probes.

    Returns:
        By (row id, sample number): whether they tell the chosen filter from
        the row's own.
    """
    filters = {(row["id"], row["number"]): row["filter"] for row in rows}
    chosen = {
        (name, found.chosen.number): sampled[name].gold.display_filter
        for name, group in samples_by_row(rows).items()
        if sampled[name].group == PAIRED
        and sampled[name].ready
        and (found := pair(group)) is not None
    }
    ran = select(
        runner, captures, [*(filters[key] for key in chosen), *chosen.values()]
    )
    return {key: ran[filters[key]] != ran[gold] for key, gold in chosen.items()}


def label_run(source: Path, runner: TsharkRunner) -> dict[Path, bytes]:
    """Labels one seed's sampler output.

    Args:
        source: The directory the sampler wrote, copied from the volume.
        runner: The pinned bounded runner.

    Returns:
        The files to commit, by path: of a run that its self-check stopped,
        the answers that check read and no label.

    Raises:
        LabelsError: If a file is not the one the sampler's manifest records.
    """
    run = json.loads((source / "run_manifest.json").read_text("utf-8"))
    answers = {
        name: _rows((source / name).read_bytes(), digest, name)
        for name, digest in run["files"].items()
    }
    data = (
        {name: lines(rows) for name, rows in _labels(answers, runner).items()}
        if run["self_check"]["passed"]
        else {}
    )
    manifest = {
        "schema_version": "preference-samples/1.0",
        "run": run,
        "files": {
            name: hashlib.sha256(text).hexdigest()
            for name, text in data.items()
        },
    }
    folder = _folder(run)
    return {
        **{folder / f"{name}.gz": pack(text) for name, text in data.items()},
        folder / SELF_CHECK: (source / SELF_CHECK).read_bytes(),
        folder / MANIFEST: (canonical_json(manifest) + "\n").encode("utf-8"),
    }


def _labels(
    answers: Mapping[str, Sequence[Row]], runner: TsharkRunner
) -> dict[str, list[Row]]:
    """Labels a run's greedy answers and samples, and audits its pairs."""
    names = [name for name in (GREEDY, SAMPLES) if name in answers]
    sampled = members()
    with TemporaryDirectory(prefix="dfilterforge-labels-") as staging:
        probes = Probes(Path(staging))
        # Together, since most greedy answers are some sample's too.
        labelled = iter(
            _label(
                [row for name in names for row in answers[name]],
                sampled,
                probes,
                runner,
            )
        )
        found = {
            name: list(islice(labelled, len(answers[name]))) for name in names
        }
        audited = _audit(found[SAMPLES], sampled, probes.audit, runner)
    for row in found[SAMPLES]:
        row["audit_rejects"] = audited.get((row["id"], row["number"]))
    return found


def relabel(folders: Iterable[Path], runner: TsharkRunner) -> list[str]:
    """Labels a drawn subsample again and names what differs.

    One ``random.Random(17)`` goes through the seeds' folders and draws
    ``RELABELLED`` samples of each. The audit probes run again on every pair's
    chosen answer, so a count over answers that no pair holds is found too.
    """
    sampled = members()
    draw = random.Random(17)
    stale: list[str] = []
    with TemporaryDirectory(prefix="dfilterforge-relabel-") as staging:
        probes = Probes(Path(staging))
        for folder in folders:
            rows = committed(folder, SAMPLES)
            drawn = draw.sample(rows, min(RELABELLED, len(rows)))
            stale += [
                f"{_name(folder)} {row['id']} sample {row['number']}"
                for row, again in zip(
                    drawn, _label(drawn, sampled, probes, runner), strict=True
                )
                if again != row
            ]
            audited = _audit(rows, sampled, probes.audit, runner)
            stale += [
                f"{_name(folder)} {row['id']} sample {row['number']} audit"
                for row in rows
                if row["audit_rejects"]
                != audited.get((row["id"], row["number"]))
            ]
    return stale


def main(argv: Sequence[str] | None = None) -> int:
    """Labels one run or checks the committed ones; returns the status."""
    parser = argparse.ArgumentParser(description="Label the samples.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source", type=Path)
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    runner = TsharkRunner()
    try:
        if args.check:
            folders = sorted(path.parent for path in RESULTS.rglob(MANIFEST))
            if not folders:
                raise LabelsError("not_labelled", "no seed has labels")
            stale = relabel(filter(was_sampled, folders), runner)
            print("\n".join(stale) or f"{len(folders)} runs unchanged")
            return 1 if stale else 0
        files = label_run(args.source, runner)
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    for path, data in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        print(path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
