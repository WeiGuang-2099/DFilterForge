"""Describe where the preference rows' test C4 answers went.

``docs/results/preference/ladder.json`` holds the registered reading and
names the rows. This file was written on 2026-12-27, after that reading was
known: every number here is post hoc, describes and decides nothing.

An ask is an answer whose status is needs_clarification. The status is read
from the answer's text, not from its score, so that an ask the scorer calls
malformed is counted too. For each row, the asks by gold status, and the
answers whose ``intent_ir`` key lost its closing quote, so that the key runs on
as a string. For each seed, how the outcomes of the 80 ready items moved
between arms, and the strong exact answers of the control and of DPO on the
items DPO asked about and on the others. Beside them, the seed's training
pairs by the status of the two answers, since a pair moves DPO toward the
status its chosen answer has and its rejected one lacks.

``--check`` rebuilds ``docs/results/preference/analysis.json`` and compares
it byte for byte. Exit 0 on success, 1 on a mismatch, 2 when an input is
missing.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import gzip
import json
from pathlib import Path
import re
import sys
from typing import Any

from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.score_summary import ItemOutcomeV1
from dfilterforge.score_summary import OutcomeV1

SCHEMA_VERSION = "preference-analysis/1.0"
RESULTS = Path(__file__).resolve().parents[1] / "docs" / "results"
LADDER = Path("preference") / "ladder.json"
OUTPUT = Path("preference") / "analysis.json"
CONDITION = "C4"
READY = "ready"
ASK = "needs_clarification"
GOLD = (READY, ASK, "not_expressible")
# The arms whose outcomes are set side by side, item by item.
STEPS = (("sft", "dpo"), ("sft", "control"), ("control", "dpo"))
_STATUS = re.compile(r'"status"\s*:\s*"(\w+)"')
_UNCLOSED = re.compile(r'"intent_ir(?!")')
_EXACT = OutcomeV1.STRONG_EXACT
_MISMATCH = 1
_FAILURE = 2

Document = dict[str, Any]


def status(text: str) -> str:
    """The first status an answer's text gives, or ``unreadable``."""
    found = _STATUS.search(text)
    return found.group(1) if found else "unreadable"


@dataclass(frozen=True)
class Row:
    """One row's test C4 answers.

    Attributes:
        items: The scored outcomes by item id, ready gold or not.
        texts: The answers as they were sent, by item id.
        cut: The items whose answer ran to the token cap.
    """

    items: Mapping[str, ItemOutcomeV1]
    texts: Mapping[str, str]
    cut: frozenset[str]

    def outcomes(self) -> dict[str, OutcomeV1]:
        """The ready items' outcomes by item id."""
        return {
            key: item.outcome
            for key, item in self.items.items()
            if item.gold_status == READY
        }

    def asks(self) -> set[str]:
        """The items whose answer asks for clarification."""
        return {key for key, text in self.texts.items() if status(text) == ASK}


def _files(run: str) -> tuple[Path, Path]:
    """The scored outcomes and the answers a row is read from."""
    return (
        Path(run, "scored", "outcomes.jsonl"),
        Path(run, "completions", f"{CONDITION}.json"),
    )


def _pairs_file(seed: int) -> Path:
    """The pairs both of a seed's arms trained on."""
    return Path("preference", "sampling-2", f"s{seed}", "pairs.jsonl.gz")


def _read(results: Path, run: str) -> Row:
    scored, answers = (results / name for name in _files(run))
    items = map(
        ItemOutcomeV1.model_validate_json,
        scored.read_text("utf-8").splitlines(),
    )
    replies = json.loads(answers.read_bytes())["completions"]
    return Row(
        items={i.item_id: i for i in items if i.condition == CONDITION},
        texts={r["item_id"]: r["response_text"] or "" for r in replies},
        cut=frozenset(
            r["item_id"] for r in replies if r["finish_reason"] == "length"
        ),
    )


def _flows(moves: Iterable[tuple[str, str]]) -> dict[str, dict[str, int]]:
    """Counts first-to-second moves, nested by the first."""
    flows: dict[str, dict[str, int]] = {}
    for (first, second), number in sorted(Counter(moves).items()):
        flows.setdefault(first, {})[second] = number
    return flows


def _describe(row: Row) -> Document:
    """A row's asks by gold status and its answers with an unclosed key."""
    asks = row.asks()
    gold = Counter(row.items[key].gold_status for key in asks)
    unclosed = {
        key for key, text in row.texts.items() if _UNCLOSED.search(text)
    }
    return {
        "asks": {name: gold[name] for name in GOLD},
        "ready_asks_malformed": sum(
            row.items[key].gold_status == READY
            and row.items[key].outcome is OutcomeV1.MALFORMED
            for key in asks
        ),
        "unclosed_intent_ir": {
            "answers": len(unclosed),
            "asks": len(unclosed & asks),
            "cut_at_token_cap": len(unclosed & row.cut),
        },
    }


def _split(control: Row, dpo: Row) -> Document:
    """Both arms' strong exact answers, by whether DPO asked on the item."""
    asks = dpo.asks()
    theirs, ours = control.outcomes(), dpo.outcomes()
    sides = {
        "dpo_asked": [key for key in ours if key in asks],
        "dpo_answered": [key for key in ours if key not in asks],
    }
    return {
        side: {
            "items": len(keys),
            "control_exact": sum(theirs[key] is _EXACT for key in keys),
            "dpo_exact": sum(ours[key] is _EXACT for key in keys),
        }
        for side, keys in sides.items()
    }


def _seed(results: Path, seed: int, arms: Mapping[str, Row]) -> Document:
    """One seed's moves between arms, its split and its training pairs."""
    lines = gzip.decompress((results / _pairs_file(seed)).read_bytes())
    pairs = [
        (status(pair["chosen"]), status(pair["rejected"]))
        for pair in map(json.loads, lines.splitlines())
    ]
    outcomes = {arm: row.outcomes() for arm, row in arms.items()}
    return {
        "seed": seed,
        "moves": [
            {
                "first": first,
                "second": second,
                "outcomes": _flows(
                    (outcomes[first][key].value, outcomes[second][key].value)
                    for key in outcomes[first]
                ),
            }
            for first, second in STEPS
        ],
        "split": _split(arms["control"], arms["dpo"]),
        "pairs": {
            "by_status": _flows(pairs),
            "toward_asking": sum(
                chosen == ASK and rejected != ASK for chosen, rejected in pairs
            ),
            "away_from_asking": sum(
                rejected == ASK and chosen != ASK for chosen, rejected in pairs
            ),
        },
    }


def build(results: Path) -> Document:
    """Computes the counts from the committed answers, scores and pairs."""
    named = json.loads((results / LADDER).read_bytes())["rows"]
    rows = {(row["arm"], row["seed"]): row["run"] for row in named}
    read = {key: _read(results, run) for key, run in rows.items()}
    seeds = [seed for arm, seed in rows if arm == "dpo"]
    described = [
        _seed(
            results,
            seed,
            {arm: read[arm, seed] for arm in ("sft", "control", "dpo")},
        )
        for seed in seeds
    ]
    totals: Document = {
        side: {
            name: sum(seed["split"][side][name] for seed in described)
            for name in counts
        }
        for side, counts in described[0]["split"].items()
    }
    for name in ("toward_asking", "away_from_asking"):
        totals[name] = sum(seed["pairs"][name] for seed in described)
    files = [LADDER, *map(_pairs_file, seeds)]
    files += [name for run in rows.values() for name in _files(run)]
    return {
        "schema_version": SCHEMA_VERSION,
        "post_hoc": True,
        "split": "test",
        "condition": CONDITION,
        "ready_items": len(read["dpo", seeds[0]].outcomes()),
        "rows": [
            {"arm": arm, "seed": seed, "run": run, **_describe(read[arm, seed])}
            for (arm, seed), run in rows.items()
        ],
        "seeds": described,
        "over_seeds": totals,
        "sources": {
            f"docs/results/{path.as_posix()}": file_sha256(results / path)
            for path in files
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Writes or checks the counts; returns the exit status."""
    parser = argparse.ArgumentParser(
        description="Describe the preference rows."
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args(argv)
    try:
        document = build(args.results)
    except FileNotFoundError as error:
        print(f"input_missing: {error.filename}", file=sys.stderr)
        return _FAILURE
    # Bytes, so a Windows checkout writes and compares what CI does.
    data = (canonical_json(document) + "\n").encode("utf-8")
    output = args.results / OUTPUT
    if not args.check:
        output.write_bytes(data)
    stale = not output.is_file() or output.read_bytes() != data
    if stale:
        print(f"{output} differs from its rebuild", file=sys.stderr)
    return _MISMATCH if stale else 0


if __name__ == "__main__":
    sys.exit(main())
