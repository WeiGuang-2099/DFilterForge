"""Apply the rewording rules to a published run, and build pool-v2 from it.

``docs/decisions/preference-stage.md`` (Reworded requests) registers the
rules, the readings and what they decide; where this file and that note
differ, the note holds.

From a run's committed replies in docs/results/reword/<run>/ it writes
``outcomes.jsonl``, each rewording with the first rule it breaks, and
``summary.json``, the counts and what the reading decides; from the pool's
run also data/train/pool-v2/. The one file made by hand is
``reading.json``: a verdict on each rewording ``--sheet`` prints beside its
row's filter. Until it exists the summary decides nothing.

``--check`` rebuilds a run's files and compares them byte for byte. Exit 0
on success, 1 on a mismatch, 2 on an execution failure.
"""

# The builders load a sibling script and report errors in the same lines.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
import hashlib
import importlib.util
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
from typing import Any, Literal

from pydantic import ValidationError

from dfilterforge import reword
from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.catalog_runtime import tshark_types
from dfilterforge.completions import CompletionV1
from dfilterforge.errors import DFilterForgeError
from dfilterforge.generation import DirectFilterResultV1
from dfilterforge.generation import GenerationError
from dfilterforge.generation import parse_display_filter_response
from dfilterforge.intent_ir import FrozenModel
from dfilterforge.model_cases import model_non_ready_cases
from dfilterforge.runner import RunnerError
from dfilterforge.runner import TsharkRunner
from dfilterforge.scoring import CANDIDATE_ERROR_CODES
from dfilterforge.scoring import CANDIDATE_RESOURCE_CODES
from dfilterforge.shortcuts import find_shortcuts
from dfilterforge.shortcuts import references

ROOT = Path(__file__).resolve().parents[1]
POOL_V1 = ROOT / "data" / "train" / "pool-v1"
POOL_V2 = ROOT / "data" / "train" / "pool-v2"
RESULTS = ROOT / "docs" / "results" / "reword"
OUTCOMES = "outcomes.jsonl"
READING = "reading.json"
_MISMATCH = 1
_FAILURE = 2
# The style of a pilot row's own request, which the checker answers too.
GRAMMAR = "grammar"
# A pilot passes with this many rewordings kept and at most one in this many
# of them wrong; the pool is read on a draw, with a limit of its own.
PILOT_KEPT = 45
PILOT_WRONG = 20
POOL_READ = 50
POOL_WRONG = 5
# What tshark says of a filter it refuses, not of a limit it ran into.
_REFUSED = CANDIDATE_ERROR_CODES - CANDIDATE_RESOURCE_CODES

Row = dict[str, Any]
Frames = tuple[tuple[int, ...], ...]


def _load(name: str) -> ModuleType:
    """Loads a sibling script by path."""
    spec = importlib.util.spec_from_file_location(
        f"reword_data_{name}", Path(__file__).with_name(f"{name}.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"scripts/{name}.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pool_data = _load("pool_data")
reword_pool = _load("reword_pool")


class RewordingError(DFilterForgeError):
    """A run or a reading that the note's rules cannot be applied to."""


class ReadingV1(FrozenModel):
    """What kind of reader read a run, when, and the verdict on each."""

    reader: Literal["person", "AI agent"]
    read_on: date
    verdicts: dict[str, Literal["right", "wrong", "ambiguous"]]
    notes: dict[str, str] = {}


@dataclass(frozen=True)
class Run:
    """A published run, with the rows it reworded by id in file order."""

    name: str
    manifest: Any
    rows: dict[str, Row]
    teacher: dict[str, CompletionV1]
    checker: dict[str, CompletionV1]
    reading: ReadingV1 | None

    @classmethod
    def read(cls, name: str) -> Run:
        """Reads one run from docs/results/reword/.

        Raises:
            RewordingError: If it answers another prompt or other rows, or is
                not the complete run its manifest records.
        """
        directory = RESULTS / name
        path = POOL_V1 / f"{name}.jsonl"
        manifest = reword_pool.RewordRunV1.model_validate_json(
            (directory / reword_pool.MANIFEST).read_bytes()
        )
        version = manifest.version
        logs = [
            directory / reword_pool.log_name(role)
            for role in reword_pool.MODELS
        ]
        recorded = (
            manifest.status,
            manifest.rows_sha256,
            manifest.teacher.attempts_sha256,
            manifest.checker.attempts_sha256,
        )
        if (
            version not in reword.VERSIONS
            or manifest.version_sha256 != reword.version_sha256(version)
            or recorded != ("complete", *map(file_sha256, (path, *logs)))
        ):
            raise RewordingError(
                "run_mismatch",
                "The run answers other requests, or its manifest records "
                "another run",
            )
        teacher, checker = (
            reword_pool.replies(reword_pool.attempt_records(log.read_bytes()))
            for log in logs
        )
        reading = directory / READING
        return cls(
            name=name,
            manifest=manifest,
            rows={row["id"]: row for row in pool_data.read_rows(path)},
            teacher=teacher,
            checker=checker,
            reading=(
                ReadingV1.model_validate_json(reading.read_bytes())
                if reading.is_file()
                else None
            ),
        )

    def entries(self) -> Iterator[tuple[Row, int, str, str | None]]:
        """Yields (row, number, style, text) for every rewording.

        A pilot row's own request comes first, as number 0: the checker
        answers it too, which tells its mistakes from the teacher's.
        """
        styles = reword.draw_styles(len(self.rows), self.manifest.version)
        for row, drawn in zip(self.rows.values(), styles, strict=True):
            if self.name in reword_pool.PILOTS:
                yield row, 0, GRAMMAR, row["request"]
            texts = reword.parse_rewordings(self.teacher.get(row["id"]))
            for number, style in enumerate(drawn, 1):
                yield row, number, style, texts[number - 1] if texts else None


def _text_rules(rows: Iterable[Row]) -> tuple[reword.TextRules, set[str]]:
    """Returns the word-run rules and every request known before a run."""
    known: list[str] = [
        row["request"]
        for path in (pool_data.V1, POOL_V1 / pool_data.POOL)
        for row in pool_data.read_rows(path)
    ]
    rules = reword.TextRules.over(
        dev_test=pool_data.train_data.dev_test_requests(),
        dev_test_open=[
            text
            for case in model_non_ready_cases()
            for text in case.paraphrases
        ],
        template=known,
    )
    known += [row["request"] for row in rows]
    return rules, set(map(reword.same_text, known))


def _hits_shortcut(display_filter: str, request: str) -> bool:
    found = references(display_filter)
    return bool(find_shortcuts(found, request, tshark_types(found.fields)))


def _answer(completion: CompletionV1) -> DirectFilterResultV1 | None:
    """Parses the checker's reply as scoring parses a C1 answer."""
    try:
        return parse_display_filter_response(completion.response_text or "")
    except GenerationError:
        return None


def _frames(
    runner: TsharkRunner, filters: Iterable[str]
) -> dict[str, Frames | None]:
    """Returns the frames each filter selects, None for a refused one."""
    ordered = sorted(set(filters))
    runner.version()
    with TemporaryDirectory(prefix="dfilterforge-reword-") as staging:
        probes = pool_data.train_data.write_probes(Path(staging))

        def select(text: str) -> Frames | None:
            try:
                return tuple(
                    runner.run(probe.capture_path, text).frames
                    for probe in probes
                )
            except RunnerError as error:
                if error.code in _REFUSED:
                    return None
                raise

        with ThreadPoolExecutor(pool_data.WORKERS) as pool:
            return dict(zip(ordered, pool.map(select, ordered)))


def _text_rule(
    row: Row, text: str | None, rules: reword.TextRules, seen: set[str]
) -> str | None:
    """Names the first rule a rewording's text breaks, or None."""
    if text is None:
        return "no_rewording"
    if not reword.well_formed(text):
        return "form"
    if reword.same_text(text) in seen:
        return "duplicate"
    return rules.broken(text, row["request"], pool_data.is_ready(row))


def _check_rule(
    row: Row,
    text: str,
    answer: DirectFilterResultV1 | None,
    written: str | None,
    frames: dict[str, Frames | None],
) -> str | None:
    """Names the first rule the checker's answer breaks, or None."""
    if answer is None:
        return "no_check"
    target = row["target"]
    slots = {slot.value for slot in answer.missing_slots}
    if (answer.status.value, slots) != (
        target["status"],
        set(target["missing_slots"]),
    ):
        return "check_status"
    if written is not None and (
        _hits_shortcut(written, text)
        or frames[written] != pool_data.frames_of(row)
    ):
        return "check_frames"
    return None


def apply_rules(run: Run, runner: TsharkRunner) -> list[Row]:
    """Lists every rewording of a run with the first rule it breaks.

    A row's own request, in a pilot, meets the checker's rules alone.
    """
    answers = {name: _answer(reply) for name, reply in run.checker.items()}
    filters = {
        name: reword.renamed(answer.display_filter, run.manifest.version)
        for name, answer in answers.items()
        if answer is not None and answer.display_filter is not None
    }
    frames = _frames(runner, filters.values())
    rules, seen = _text_rules(run.rows.values())
    found: list[Row] = []
    for row, number, style, text in run.entries():
        name = reword.rewording_id(row["id"], number)
        answer = answers.get(name)
        rule = _text_rule(row, text, rules, seen) if number else None
        if text is not None:
            rule = rule or _check_rule(
                row, text, answer, filters.get(name), frames
            )
            seen.add(reword.same_text(text))
        found.append(
            {
                "id": name,
                "source": row["id"],
                "style": style,
                "request": text,
                "checker": answer and answer.model_dump(mode="json"),
                "dropped_by": rule,
            }
        )
    return found


def used(run: Run, found: Sequence[Row]) -> list[Row]:
    """Returns the kept rewordings, in the pool's run under the cap."""
    kept = [
        row
        for row in found
        if row["dropped_by"] is None and row["style"] != GRAMMAR
    ]
    if run.name in reword_pool.PILOTS:
        return kept
    capped = pool_data.cap(
        [row | {"target": run.rows[row["source"]]["target"]} for row in kept]
    )
    names = {row["id"] for row in capped}
    return [row for row in kept if row["id"] in names]


def to_read(name: str, rows: Sequence[Row]) -> list[Row]:
    """Returns the rewordings a run's reading covers.

    That is every kept one of a pilot, and a draw of the pool's.
    """
    if name in reword_pool.PILOTS or len(rows) <= POOL_READ:
        return list(rows)
    return random.Random(reword.SEED).sample(list(rows), POOL_READ)


def decide(name: str, kept: int, wrong: int) -> bool:
    """Whether a run's counts let the note's next step follow."""
    if name in reword_pool.PILOTS:
        return kept >= PILOT_KEPT and PILOT_WRONG * wrong <= kept
    return wrong <= POOL_WRONG


def _census(rows: Sequence[Row]) -> Row:
    """Counts rewordings kept and dropped, the dropped ones by rule."""
    dropped = Counter(str(r["dropped_by"]) for r in rows if r["dropped_by"])
    return {
        "rewordings": len(rows),
        "kept": len(rows) - dropped.total(),
        "dropped": dict(sorted(dropped.items())),
    }


def _summary(run: Run, found: Sequence[Row], kept: Sequence[Row]) -> Row:
    """Counts a run's outcomes and applies its reading.

    Raises:
        RewordingError: If the reading does not cover what it must.
    """
    reworded = [row for row in found if row["style"] != GRAMMAR]
    own = [row for row in found if row["style"] == GRAMMAR]
    groups: dict[str, Callable[[Row], str]] = {
        "style": lambda row: row["style"],
        "status": lambda row: run.rows[row["source"]]["target"]["status"],
        "predicates": lambda row: str(run.rows[row["source"]]["predicates"]),
    }
    census = _census(reworded)
    fields = {
        name: references(row["filter"]).fields for name, row in run.rows.items()
    }
    by_field = {
        field: _census([r for r in reworded if field in fields[r["source"]]])
        for field in sorted({f for found in fields.values() for f in found})
    }
    summary: Row = {
        "schema_version": "reword-summary/1.0",
        "run": run.name,
        "version": run.manifest.version,
        "version_sha256": run.manifest.version_sha256,
        **census,
        "by": {
            name: {
                value: _census([row for row in reworded if key(row) == value])
                for value in sorted(set(map(key, reworded)))
            }
            for name, key in groups.items()
        }
        | {"field": by_field},
        "used": len(kept),
        "checker_on_own_requests": _census(own) if own else None,
        "reading": None,
        "passed": None,
    }
    if run.reading is None:
        return summary
    if run.reading.verdicts.keys() != {
        r["id"] for r in to_read(run.name, kept)
    }:
        raise RewordingError(
            "reading_incomplete", "The reading covers other rewordings"
        )
    verdicts = Counter(run.reading.verdicts.values())
    return summary | {
        "reading": {
            "reader": run.reading.reader,
            "read_on": run.reading.read_on.isoformat(),
            "read": verdicts.total(),
            "right": verdicts["right"],
            "wrong": verdicts["wrong"],
            "ambiguous": verdicts["ambiguous"],
        },
        "passed": decide(run.name, census["kept"], verdicts["wrong"]),
    }


def _pool_v2(run: Run, kept: Sequence[Row]) -> dict[Path, bytes]:
    """Encodes pool-v2: each rewording with its row's id, and the counts."""
    fields = ("id", "source", "style", "request")
    rows = "".join(
        canonical_json({name: row[name] for name in fields}) + "\n"
        for row in kept
    ).encode("utf-8")
    golds = [run.rows[row["source"]] for row in kept]
    sides = {
        side: [row for row in golds if row["side"] == side]
        for side in ("paired", "held_out")
    }
    manifest = {
        "schema_version": "pool-set/1.0",
        "source_sha256": run.manifest.rows_sha256,
        "pool": pool_data.tally(golds),
        "style": dict(sorted(Counter(row["style"] for row in kept).items())),
        "sides": {
            side: pool_data.tally(members)
            | {"compositions": len({row["id"] for row in members})}
            for side, members in sides.items()
        },
        "files": {pool_data.POOL: hashlib.sha256(rows).hexdigest()},
    }
    return {
        POOL_V2 / pool_data.POOL: rows,
        POOL_V2 / pool_data.MANIFEST: _line(manifest),
    }


def _line(document: Row) -> bytes:
    """Encodes one JSON line; half an emoji in a reply stays an escape."""
    text = canonical_json(document) + "\n"
    return text.encode("utf-8", "backslashreplace")


def _sheet(run: Run, kept: Sequence[Row]) -> str:
    """Sets each rewording to be read beside its row's request and gold."""
    lines: list[str] = []
    for row in to_read(run.name, kept):
        source = run.rows[row["source"]]
        slots = source["target"]["missing_slots"]
        lines += [
            f"{row['id']} ({row['style']})",
            f"  row:   {source['request']}",
            f"  asks:  {row['request']}",
            f"  gold:  {source['filter']}"
            + (f"  open: {slots[0]}" if slots else ""),
        ]
    return "\n".join(lines)


def rebuild(name: str, runner: TsharkRunner) -> tuple[dict[Path, bytes], str]:
    """Rebuilds every file a run's committed replies and reading decide.

    Returns:
        Each file's bytes by path, and the sheet for the run's reader.
    """
    run = Run.read(name)
    found = apply_rules(run, runner)
    kept = used(run, found)
    files = {
        RESULTS / name / OUTCOMES: b"".join(map(_line, found)),
        RESULTS / name / reword_pool.SUMMARY: _line(_summary(run, found, kept)),
    }
    if name not in reword_pool.PILOTS:
        files |= _pool_v2(run, kept)
    return files, _sheet(run, kept)


def main(argv: Sequence[str] | None = None) -> int:
    """Writes, checks or prints for reading one run; returns the status."""
    parser = argparse.ArgumentParser(description="Apply the rewording rules.")
    parser.add_argument("--run", choices=tuple(reword_pool.CAPS), required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--sheet", action="store_true")
    args = parser.parse_args(argv)
    try:
        files, sheet = rebuild(args.run, TsharkRunner())
        if args.sheet:
            print(sheet)
            return 0
        for path, data in files.items():
            if not args.check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            elif not path.is_file() or path.read_bytes() != data:
                print(f"{path.name} differs from its rebuild", file=sys.stderr)
                return _MISMATCH
    except DFilterForgeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return _FAILURE
    except ValidationError:
        print("schema_invalid: a file has another schema", file=sys.stderr)
        return _FAILURE
    except OSError as error:
        print(f"io_error: {error.strerror}", file=sys.stderr)
        return _FAILURE
    return 0


if __name__ == "__main__":
    sys.exit(main())
