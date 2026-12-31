"""How an unknown field name becomes a listed one, and what is left alone."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
import importlib.util
import json
from pathlib import Path
import sys
from typing import Any, cast, Protocol

import pytest


class _Snap(Protocol):
    """Typed view of the standalone script."""

    def nearest(self, name: str, listed: Sequence[str], rule: str) -> str:
        """Returns the listed name an unknown one becomes."""
        raise NotImplementedError

    def snap(
        self,
        answer: Mapping[str, Any],
        listed: Sequence[str],
        unknown: Collection[str],
        rule: str,
    ) -> tuple[dict[str, str], str]:
        """Returns the names one answer changes, and its new text."""
        raise NotImplementedError


def _load() -> _Snap:
    path = Path(__file__).resolve().parents[1] / "scripts" / "name_snap.py"
    spec = importlib.util.spec_from_file_location("name_snap", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("name_snap cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return cast(_Snap, module)


name_snap = _load()


@pytest.mark.parametrize(
    ("name", "listed", "protocol", "distance"),
    [
        # The nearest name may belong to another protocol.
        ("udp.len", ("tcp.len", "udp.length"), "udp.length", "tcp.len"),
        # Without a listed name of its protocol, every name counts.
        ("ipx.ttl", ("udp.port", "ip.ttl"), "ip.ttl", "ip.ttl"),
        # The better-ranked name wins a tie.
        ("ip.x", ("ip.b", "ip.a"), "ip.b", "ip.b"),
        # Letter case counts.
        ("DNS", ("udp", "dns"), "udp", "udp"),
    ],
    ids=["protocol", "none of it", "tie", "case"],
)
def test_an_unknown_name_becomes_the_nearest_listed_one(
    name: str, listed: tuple[str, ...], protocol: str, distance: str
) -> None:
    assert name_snap.nearest(name, listed, "protocol") == protocol
    assert name_snap.nearest(name, listed, "distance") == distance


def test_a_snap_changes_unknown_names_alone() -> None:
    """A known name stays, listed or not, and so do operators and values."""
    known = {"kind": "predicate", "field": "tcp.port", "operator": "eq"}
    wrong = {"kind": "predicate", "field": "udp.len", "operator": "gt"}
    answer = {
        "status": "ready",
        "intent_ir": {
            "expression": {
                "kind": "all",
                "children": [
                    {**known, "value": 80},
                    {"kind": "not", "child": {**wrong, "value": 40}},
                ],
            }
        },
    }

    names, text = name_snap.snap(
        answer, ("udp.length", "udp.port"), {"udp.len"}, "protocol"
    )

    assert names == {"udp.len": "udp.length"}
    assert json.loads(text) == json.loads(
        json.dumps(answer).replace("udp.len", "udp.length")
    )
