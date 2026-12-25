"""The rewording rules on scripted replies, with the pinned tshark.

The rows are the committed pilot's and pool's. The replies are written here,
so that each rewording meets one rule.
"""

from __future__ import annotations

from collections import Counter
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

import pytest

from dfilterforge import reword
from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import file_sha256
from dfilterforge.completions import CompletionStatusV1
from dfilterforge.completions import CompletionV1
from dfilterforge.runner import RunnerError

_ROOT = Path(__file__).resolve().parents[1]
_LINUX = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Runner requires a Linux container",
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "reword_data", _ROOT / "scripts" / "reword_data.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("reword_data cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rd = _load()


def _answer(status: str, **fields: object) -> str:
    return json.dumps({"status": status} | fields)


def _ready(display_filter: str) -> str:
    return _answer("ready", display_filter=display_filter)


def _asks(*slots: str) -> str:
    return _answer(
        "needs_clarification",
        clarifying_question="Which one?",
        missing_slots=slots,
    )


# By row id: each rewording, the checker's reply and the rule that drops it.
_Cases = dict[str, list[tuple[str, str | None, str | None]]]
_DEV_REQUEST = rd.pool_data.train_data.dev_test_requests()[0]
_V1_REQUEST, _POOL_REQUEST = (
    rd.pool_data.read_rows(path)[0]["request"]
    for path in (rd.pool_data.V1, rd.POOL_V1 / rd.pool_data.POOL)
)
_NO_ACK = "tcp.port == 443 && tcp.flags.ack == false"
_NO_CODE = "udp.dstport != 53 && !(dns.flags.rcode == 0)"
_TO_TEN = "udp.dstport != 53 && (ip.dst == 10.0.0.0/8 || ip.ttl >= 64)"
_WITH_ACK = "tcp.flags.ack == true || !(udp.dstport > 5353)"
# The golds of rows 1, 5, 14 and 19 are the filters above; rows 3 and 18
# leave a direction and a port open. The checker's filters for rows 11, 19 and
# 26 name three fields as it does, not as tshark does.
_CASES: _Cases = {
    "pilot-0001": [
        ("UDP off port 53, for 10/8", _ready("udp"), "check_frames"),
        ("UDP off port 53, for 10/8 or TTL 64 up", _ready(_TO_TEN), None),
        ("udp OFF port 53,  for 10/8 or TTL 64 up", None, "duplicate"),
    ],
    "pilot-0002": [
        (_DEV_REQUEST, None, "dev_test_text"),
        (_V1_REQUEST, None, "duplicate"),
        (_POOL_REQUEST, None, "duplicate"),
    ],
    "pilot-0003": [
        ("One end off TEST-NET-1, or no reply", _asks("direction"), None),
        ("Off TEST-NET-1 or no DNS reply", _asks("port"), "check_status"),
        ("TEST-NET-1 absent, or a query", _ready("tcp"), "check_status"),
    ],
    "pilot-0005": [
        (
            "HTTPS both ways, no acknowledgement",
            _ready("tcp && tcp.port==443 && !(tcp.flags.ack == 1)"),
            None,
        ),
        ("Any HTTPS at all", _ready("tcp.port == 443"), "check_frames"),
        ("HTTPS minus ACK", _ready("tcp.port =="), "check_frames"),
    ],
    "pilot-0011": [
        (
            "An A question, or TCP minus ECE",
            _ready("dns.qry.type == 1 || (tcp && tcp.flags.ecn == 0)"),
            None,
        ),
        (
            "An A question, or TCP plus ECE",
            _ready("dns.qry.type == 1 || tcp.flags.ecn == 1"),
            "check_frames",
        ),
        ("Just A questions", _ready("dns.qry.type == 1"), "check_frames"),
    ],
    # 192.0.2.4 is the third train probe's client; no probe holds .77.
    "pilot-0014": [
        (
            "ACKs, or no UDP over 5353, minus 192.0.2.4",
            _ready(f"({_WITH_ACK}) && ip.src != 192.0.2.4"),
            "check_frames",
        ),
        (
            "ACKs, or no UDP over 5353, minus 192.0.2.77",
            _ready(f"({_WITH_ACK}) && ip.src != 192.0.2.77"),
            None,
        ),
        # Row 18 may not share this run of words, since it leaves a slot open.
        ("Can you pull all ACKs or no UDP over 5353", _ready(_WITH_ACK), None),
    ],
    "pilot-0017": [
        ("segments or use TCP", None, "template_text"),
        ("A lookups, non-TCP or 443", None, "no_check"),
        ("A lookups, or 443, or no TCP", None, "no_check"),
    ],
    "pilot-0018": [
        ("Can you pull all UDP off 53", None, "dev_test_text"),
        ("UDP off 53 or low TTL", _asks("port", "address"), "check_status"),
        ("UDP off 53, low TTL or TCP astray", _asks("port"), None),
    ],
    "pilot-0026": [
        (
            "UDP from odd ports, or no DNS answer",
            _ready(
                "(udp && udp.srcport != 53) || "
                "!(dns.flags.response == 1 || mdns.flags.response == 1)"
            ),
            None,
        ),
        (
            "Whatever is no mDNS answer",
            _ready("!(mdns.flags.response == 1)"),
            "check_frames",
        ),
        ("UDP and nothing more", _ready("udp"), "check_frames"),
    ],
    "pilot-0019": [
        (
            "UDP off port 53, bar a DNS reply with code 0",
            _ready("udp.dstport != 53 && !(dns.rcode == 0)"),
            None,
        ),
        ("UDP elsewhere, reply code unlike 0", "not JSON", "no_check"),
        (
            "UDP elsewhere without a clean reply",
            _ready(f"{_NO_CODE} && frame.number > 0"),
            "check_frames",
        ),
    ],
    "pilot-0021": [
        ("half \ud83d an emoji", None, "form"),
        ("Everything with udp.length set", None, "filter_syntax"),
        (
            "Show packets that either are UDP datagrams, have the TCP ECE flag",
            None,
            "template_text",
        ),
    ],
}


def _replies(cases: _Cases) -> tuple[dict[str, str], dict[str, str]]:
    """The two models' reply texts that give these cases."""
    teacher = {
        row: json.dumps({"rewrites": [text for text, _, _ in entries]})
        for row, entries in cases.items()
    }
    checker = {
        reword.rewording_id(row, number): reply
        for row, entries in cases.items()
        for number, (_, reply, _) in enumerate(entries, 1)
        if reply is not None
    }
    return teacher, checker


def _publish(
    results: Path,
    run: str,
    teacher: dict[str, str],
    checker: dict[str, str],
    version: str = reword.VERSION,
) -> Path:
    """Writes a complete run with these replies; returns its directory."""
    directory = results / run
    directory.mkdir(parents=True)
    script = rd.reword_pool
    sides: dict[str, Any] = {}
    for role, texts in (("teacher", teacher), ("checker", checker)):
        attempts = [
            {
                "attempt": 1,
                "sent_at": "2026-12-24T00:00:00Z",
                "charged_micro_usd": 1,
                "completion": CompletionV1(
                    item_id=name,
                    status=CompletionStatusV1.COMPLETED,
                    response_text=text,
                    latency_ms=1.0,
                ).model_dump(mode="json"),
            }
            for name, text in texts.items()
        ]
        log = directory / script.log_name(role)
        log.write_text(
            "".join(canonical_json(attempt) + "\n" for attempt in attempts),
            encoding="utf-8",
        )
        sides[role] = {
            "endpoint_host": "127.0.0.1",
            "settings": {"model_id": role},
            "prices": {
                "usd_per_million_input": 1.0,
                "usd_per_million_output": 1.0,
                "source": "a test",
            },
            "requests": len(texts),
            "completed": len(texts),
            "failed": 0,
            "pending": 0,
            "attempts_sha256": file_sha256(log),
            "charged_usd_upper_bound": 0.0,
        }
    manifest = script.RewordRunV1.model_validate(
        {
            "run": run,
            "rows_sha256": file_sha256(rd.POOL_V1 / f"{run}.jsonl"),
            "version": version,
            "version_sha256": reword.version_sha256(version),
            "teacher_requests_sha256": "0" * 64,
            "cap_usd": 1.0,
            "created_at": "2026-12-24T00:00:00Z",
            "invocations": [],
            "status": "complete",
        }
        | sides
    )
    (directory / script.MANIFEST).write_text(
        canonical_json(manifest) + "\n", encoding="utf-8"
    )
    return directory


def _write_reading(directory: Path, verdicts: dict[str, str]) -> None:
    document = {
        "reader": "AI agent",
        "read_on": "2026-12-24",
        "verdicts": verdicts,
    }
    (directory / rd.READING).write_text(json.dumps(document), "utf-8")


@_LINUX
def test_a_pilots_rewordings_meet_the_rules_and_its_reading_decides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(rd, "RESULTS", tmp_path)
    teacher, checker = _replies(_CASES)
    teacher["pilot-0010"] = "no rewording here"
    # The checker answers two of the rows' own requests.
    checker |= {"pilot-0005-0": _ready(_NO_ACK), "pilot-0019-0": _ready("udp")}
    directory = _publish(tmp_path, "pilot-1", teacher, checker)

    assert rd.main(["--run", "pilot-1"]) == 0
    outcomes = {
        row["id"]: row["dropped_by"]
        for row in map(
            json.loads,
            (directory / rd.OUTCOMES).read_text("utf-8").splitlines(),
        )
    }
    expected = {
        reword.rewording_id(row, number): rule
        for row, entries in _CASES.items()
        for number, (_, _, rule) in enumerate(entries, 1)
    }
    assert {name: outcomes[name] for name in expected} == expected
    assert outcomes["pilot-0010-1"] == "no_rewording"
    assert (outcomes["pilot-0005-0"], outcomes["pilot-0019-0"]) == (
        None,
        "check_frames",
    )
    summary = json.loads((directory / "summary.json").read_text("utf-8"))
    kept = [name for name, rule in expected.items() if rule is None]
    assert (summary["rewordings"], summary["kept"]) == (90, len(kept))
    assert summary["dropped"]["no_rewording"] == 3 * (30 - len(_CASES))
    # Six of the pilot's rows test the ECE flag.
    assert summary["by"]["field"]["tcp.flags.ece"]["rewordings"] == 18
    assert summary["checker_on_own_requests"]["kept"] == 1
    assert summary["passed"] is None

    capsys.readouterr()
    assert rd.main(["--run", "pilot-1", "--sheet"]) == 0
    sheet = capsys.readouterr().out
    assert all(f"{name} (" in sheet for name in kept)
    assert sheet.count("  asks:  ") == len(kept)

    _write_reading(directory, dict.fromkeys(kept[1:], "right"))
    assert rd.main(["--run", "pilot-1"]) == 2
    _write_reading(directory, dict.fromkeys(kept, "right"))
    assert rd.main(["--run", "pilot-1", "--check"]) == 1
    assert rd.main(["--run", "pilot-1"]) == 0
    summary = json.loads((directory / "summary.json").read_text("utf-8"))
    # Every kept rewording is right, but too few are kept.
    assert summary["reading"]["right"] == len(kept)
    assert summary["passed"] is False
    assert rd.main(["--run", "pilot-1", "--check"]) == 0


@_LINUX
def test_the_pool_run_builds_pool_v2_from_what_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four ready rows and one with an open slot, every rewording right.

    Twelve ready rewordings allow two needs_clarification ones of three.
    """
    monkeypatch.setattr(rd, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(rd, "POOL_V2", tmp_path / "pool-v2")
    rows = rd.pool_data.read_rows(rd.POOL_V1 / rd.pool_data.POOL)
    # A gold that tests an address needs a request that states it.
    plain = [row for row in rows if "ip." not in row["filter"]]
    ready = [row for row in plain if rd.pool_data.is_ready(row)][:4]
    clarify = [row for row in plain if not rd.pool_data.is_ready(row)][:1]
    cases: _Cases = {
        row["id"]: [
            (
                f"Wanted {word} item {row['id'][-4:]}",
                _asks(*row["target"]["missing_slots"])
                if row in clarify
                else _ready(row["filter"]),
                None,
            )
            for word in ("first", "second", "third")
        ]
        for row in (*ready, *clarify)
    }
    directory = _publish(tmp_path / "results", "pool", *_replies(cases))

    assert rd.main(["--run", "pool"]) == 0
    built = rd.pool_data.read_rows(tmp_path / "pool-v2" / "pool.jsonl")
    manifest = json.loads((tmp_path / "pool-v2" / "manifest.json").read_text())
    sources = Counter(row["source"] for row in built)
    assert sources == {row["id"]: 3 for row in ready} | {clarify[0]["id"]: 2}
    assert set(built[0]) == {"id", "source", "style", "request"}
    assert manifest["pool"]["rows"] == 14
    sides = [manifest["sides"][side]["rows"] for side in ("paired", "held_out")]
    assert sum(sides) == 14

    # Ambiguous ones are counted apart and decide nothing.
    verdicts = {
        row["id"]: "ambiguous" if number < 6 else "right"
        for number, row in enumerate(built)
    }
    _write_reading(directory, verdicts)
    assert rd.main(["--run", "pool"]) == 0
    summary = json.loads((directory / "summary.json").read_text("utf-8"))
    assert (summary["kept"], summary["used"], summary["passed"]) == (
        15,
        14,
        True,
    )


@pytest.mark.parametrize(
    ("run", "kept", "wrong", "passes"),
    [
        ("pilot-1", 45, 2, True),
        ("pilot-1", 44, 0, False),
        ("pilot-1", 60, 3, True),
        ("pilot-1", 59, 3, False),
        ("pool", 2000, 5, True),
        ("pool", 2000, 6, False),
    ],
)
def test_the_limits_a_reading_must_meet(
    run: str, kept: int, wrong: int, passes: bool
) -> None:
    assert rd.decide(run, kept, wrong) is passes


def test_the_pools_reading_covers_a_fixed_draw_of_fifty() -> None:
    rows = [{"id": str(number)} for number in range(200)]
    drawn = rd.to_read("pool", rows)

    assert [row["id"] for row in drawn[:3]] == ["133", "106", "77"]
    assert len({row["id"] for row in drawn}) == 50
    assert rd.to_read("pilot-1", rows) == rows


@_LINUX
def test_a_run_is_read_with_the_version_it_was_sent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A correction adds a version; an edited one is refused."""
    monkeypatch.setattr(rd, "RESULTS", tmp_path)
    cases = {"pilot-0019": _CASES["pilot-0019"]}
    directory = _publish(tmp_path, "pilot-1", *_replies(cases), "reword-v1")

    assert rd.main(["--run", "pilot-1"]) == 0
    first = next(
        row
        for row in map(
            json.loads,
            (directory / rd.OUTCOMES).read_text("utf-8").splitlines(),
        )
        if row["id"] == "pilot-0019-1"
    )
    # reword-v1 does not read dns.rcode as the field tshark has.
    assert first["dropped_by"] == "check_frames"
    edited = reword.VERSIONS["reword-v1"]._replace(prompt="another prompt")
    monkeypatch.setitem(reword.VERSIONS, "reword-v1", edited)
    assert rd.main(["--run", "pilot-1"]) == 2
    assert "run_mismatch" in capsys.readouterr().err


@pytest.mark.parametrize(
    "change",
    [
        {"rows_sha256": "0" * 64},
        {"status": "incomplete"},
        {"checker.jsonl": "{}"},
    ],
)
def test_a_run_its_manifest_does_not_record_is_refused(
    change: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rd, "RESULTS", tmp_path)
    directory = _publish(tmp_path, "pilot-1", {}, {})
    manifest = directory / rd.reword_pool.MANIFEST
    sent = json.loads(manifest.read_text("utf-8"))

    assert not rd.Run.read("pilot-1").checker
    for name, value in change.items():
        if name in sent:
            manifest.write_text(json.dumps(sent | {name: value}), "utf-8")
        else:
            (directory / name).write_text(value, "utf-8")
    with pytest.raises(rd.RewordingError, match="another run"):
        rd.Run.read("pilot-1")


@_LINUX
def test_a_limit_tshark_runs_into_is_no_answer_of_the_checkers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The build stops, so that a slow moment drops no rewording."""
    monkeypatch.setattr(rd, "RESULTS", tmp_path)
    directory = _publish(tmp_path, "pilot-1", *_replies(_CASES))

    def slow(*_args: object) -> None:
        raise RunnerError("timeout", "tshark took too long")

    monkeypatch.setattr(rd.TsharkRunner, "run", slow)
    assert rd.main(["--run", "pilot-1"]) == 2
    assert "timeout" in capsys.readouterr().err
    assert not (directory / rd.OUTCOMES).exists()
