"""The rewording runner, against a fake provider on 127.0.0.1.

A private tree holds three pilot rows, two pool rows and a config for each
model with the note's settings and prices, whose endpoint is the fake. Waits
are recorded instead of slept, and nothing leaves the machine.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import sys
import threading
from types import ModuleType
from typing import Any, NoReturn

import pytest

from dfilterforge import reword
from dfilterforge.model_client import API_KEY_ENV

_ROOT = Path(__file__).resolve().parents[1]
_KEY = "fake-reword-key-for-a-local-server"
_NOWHERE = "http://127.0.0.1:9/v1/chat/completions"
# Each model's id, route and prices per million input and output tokens.
_MODELS = {
    "teacher": ("deepseek/deepseek-v4-pro-0813", "deepinfra", 1.3, 2.6),
    "checker": ("z-ai/glm-5.2", "alibaba/fp8", 0.966, 3.036),
}
# What a corrected version might hold.
_OTHER = reword.VERSIONS[reword.VERSION]._replace(prompt="another prompt")
_ANSWER: dict[str, object] = {
    "schema_version": "direct-filter/1.0",
    "status": "ready",
    "assumptions": [],
    "clarifying_question": None,
    "missing_slots": [],
    "display_filter": "tcp",
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "reword_pool", _ROOT / "scripts" / "reword_pool.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("reword_pool cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rp = _load()


class Bench:
    """The private tree, and the runner's waits in it."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.waits: list[float] = []
        rows = root / rp.ROWS
        rows.mkdir(parents=True)
        for run, count in (("pilot-1", 3), ("pilot-2", 3), ("pool", 2)):
            (rows / f"{run}.jsonl").write_text(
                "".join(
                    json.dumps(
                        {
                            "id": f"{run}-{number}",
                            "request": f"Show TCP packets, row {number}.",
                            "filter": "never sent",
                        }
                    )
                    + "\n"
                    for number in range(count)
                ),
                encoding="utf-8",
            )
        self.point(_NOWHERE)

    def point(self, url: str) -> None:
        """Writes both models' configs with this endpoint."""
        for role, (model, route, price_in, price_out) in _MODELS.items():
            document = {
                "endpoint_url": url,
                "settings": {
                    "model_id": model,
                    "openrouter": {
                        "reasoning": "enabled_false",
                        "provider_order": [route],
                        "allow_fallbacks": False,
                        "require_parameters": True,
                    },
                },
                "prices": {
                    "usd_per_million_input": price_in,
                    "usd_per_million_output": price_out,
                    "source": "the note",
                },
            }
            path = self.root / rp.MODELS[role]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(document), encoding="utf-8")

    def publish(self, run: str, passed: bool | None, version: str) -> None:
        """Publishes a pilot sent with today's configs, and its reading."""
        sides: dict[str, Any] = {
            role: {
                "endpoint_host": "127.0.0.1",
                "settings": config["settings"],
                "prices": config["prices"],
                "requests": 0,
                "completed": 0,
                "failed": 0,
                "pending": 0,
                "attempts_sha256": "0" * 64,
                "charged_usd_upper_bound": 0.0,
            }
            for role, config in (
                (role, json.loads((self.root / path).read_text("utf-8")))
                for role, path in rp.MODELS.items()
            )
        }
        manifest: dict[str, Any] = {
            "run": run,
            "rows_sha256": "0" * 64,
            "version": reword.VERSION,
            "version_sha256": version,
            "teacher_requests_sha256": "0" * 64,
            "cap_usd": 0.3,
            "created_at": "2026-12-24T00:00:00Z",
            "invocations": [],
            "status": "complete",
        }
        directory = self.root / rp.PUBLISHED / run
        directory.mkdir(parents=True)
        for name, document in (
            (rp.MANIFEST, manifest | sides),
            (rp.SUMMARY, {"passed": passed}),
        ):
            (directory / name).write_text(json.dumps(document), "utf-8")

    def attempts(self, run: str, role: str) -> list[dict[str, Any]]:
        """The attempts a run's log holds."""
        log = self.root / rp.RUNS / run / rp.log_name(role)
        return [json.loads(line) for line in log.read_text().splitlines()]


@pytest.fixture(name="bench")
def fixture_bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    made = Bench(tmp_path)
    monkeypatch.setattr(rp, "ROOT", tmp_path)
    monkeypatch.setattr(rp, "_sleep", made.waits.append)
    monkeypatch.setattr(rp, "FAULT_LIMIT", 3)
    monkeypatch.setenv(API_KEY_ENV, _KEY)
    return made


@contextmanager
def _provider(
    script: list[int], thinking: int = 0, refuses: str = ""
) -> Generator[tuple[str, list[dict[str, Any]]], None, None]:
    """Gives each request the next scripted status, then a good reply.

    Status 0 drops the connection unanswered. A request that holds the text
    ``refuses`` always gets HTTP 400.
    """
    received: list[dict[str, Any]] = []
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):

        def do_POST(self) -> None:  # pylint: disable=invalid-name
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length))
            with lock:
                received.append(body)
                status = script.pop(0) if script else 200
            if status == 0:
                self.close_connection = True
                return
            if refuses and refuses in json.dumps(body):
                status = 400
            content = _ANSWER
            if body["model"].startswith("deepseek/"):
                content = {"rewrites": ["a text", "b text", "c text"]}
            reply = {
                "id": "gen-1",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(content),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 300,
                    "completion_tokens": 30,
                    "completion_tokens_details": {"reasoning_tokens": thinking},
                    "cost": 0.0005,
                },
            }
            data = json.dumps(reply if status == 200 else {}).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        yield f"http://127.0.0.1:{port}/v1/chat/completions", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _no_socket(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise AssertionError("a socket was opened")


def _refusal(capsys: pytest.CaptureFixture[str]) -> str:
    return json.loads(capsys.readouterr().err)["error"]["code"]


def test_a_pilot_is_sent_resumed_and_published(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One pilot through every step, against scripted faults.

    One request at a time, so the script's order holds. A rate limit is
    waited out, a refusal stops the run and three server faults in a row end
    a call; the next resume finishes with a reply to every request.
    """
    monkeypatch.setattr(rp, "WORKERS", 1)
    call = ["call", "--run", "pilot-1"]
    with _provider([200, 429, 401]) as (url, received):
        bench.point(url)
        with monkeypatch.context() as patch:
            patch.delenv(API_KEY_ENV)
            patch.setattr(socket, "create_connection", _no_socket)
            assert rp.main(["dry-run", "--run", "pilot-1"]) == 0
            assert rp.main(call) == 2
        assert _refusal(capsys) == "api_key_missing"
        assert not received and not (bench.root / "artifacts").exists()

        assert rp.main(call) == 3
        told = capsys.readouterr()
        assert json.loads(told.out)["stop_reason"] == "refused"
        assert "pilot-1-1 met 401" in told.err
        assert bench.waits == [rp.LIMIT_WAIT_SECONDS]
        assert rp.main(call) == 2 and _refusal(capsys) == "run_exists"
        with monkeypatch.context() as patch:
            patch.setitem(reword.VERSIONS, reword.VERSION, _OTHER)
            assert rp.main([*call, "--resume"]) == 2
        assert _refusal(capsys) == "settings_changed"
    with _provider([503] * 3) as (url, _):
        bench.point(url)
        assert rp.main([*call, "--resume"]) == 1
        ended = json.loads(capsys.readouterr().out)
        assert ended["stop_reason"] == "unreachable"
        assert rp.main([*call, "--resume"]) == 0
    ended = json.loads(capsys.readouterr().out)
    assert ended["status"] == "complete"
    assert ended["teacher"]["completed"] == 3
    # Each row's own request and its three rewordings.
    assert ended["checker"]["completed"] == 12
    # Fifteen replies at the fake's cost, the first call's among them.
    assert ended["charged_usd"] == 0.0075
    assert rp.main(["publish", "--run", "pilot-1"]) == 0

    # The rate limit and the refusal answered nothing and are no attempts.
    statuses = {
        role: Counter(
            attempt["completion"]["http_status"]
            for attempt in bench.attempts("pilot-1", role)
        )
        for role in rp.MODELS
    }
    assert statuses == {"teacher": {503: 3, 200: 3}, "checker": {200: 12}}
    published = bench.root / rp.PUBLISHED / "pilot-1"
    manifest = json.loads((published / rp.MANIFEST).read_text("utf-8"))
    assert manifest["version_sha256"] == reword.version_sha256()
    assert manifest["teacher"]["endpoint_host"] == "127.0.0.1"
    for path in published.iterdir():
        data = path.read_bytes()
        assert _KEY.encode() not in data and b"/chat/completions" not in data
    (published / rp.log_name("teacher")).write_text("another run's", "utf-8")
    assert rp.main(["publish", "--run", "pilot-1"]) == 2
    assert _refusal(capsys) == "output_exists"


@pytest.mark.parametrize(
    ("key", "code"),
    [(_KEY, "unreachable"), ("copied\u200bkey", "api_key_invalid")],
)
def test_a_call_that_cannot_work_is_refused_before_it_is_charged(
    key: str,
    code: str,
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The configs point where nothing listens."""
    monkeypatch.setenv(API_KEY_ENV, key)

    assert rp.main(["call", "--run", "pilot-1"]) == 2
    assert _refusal(capsys) == code
    assert not (bench.root / "artifacts").exists()


def test_a_lost_reply_is_charged_at_its_worst_and_sent_again(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rp, "WORKERS", 1)
    with _provider([0]) as (url, _):
        bench.point(url)
        assert rp.main(["call", "--run", "pilot-1"]) == 0

    lost, *answered = bench.attempts("pilot-1", "teacher")
    assert lost["completion"]["error_code"] == "transport_error"
    # The output bound alone: 2,048 tokens at the teacher's price.
    assert lost["charged_micro_usd"] > 2048 * 2.6
    assert [attempt["charged_micro_usd"] for attempt in answered] == [500] * 3


def test_a_request_that_is_always_refused_is_dropped(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A content filter's refusal costs its request alone, not the run."""
    # As shipped, one request's refusals in a row are too few for an outage.
    monkeypatch.setattr(rp, "FAULT_LIMIT", rp.MAX_ATTEMPTS + 1)
    with _provider([], refuses="row 1.") as (url, _):
        bench.point(url)
        assert rp.main(["call", "--run", "pilot-1"]) == 0
    ended = json.loads(capsys.readouterr().out)

    assert (ended["status"], ended["stop_reason"]) == ("complete", None)
    assert ended["teacher"] == {
        "requests": 3,
        "completed": 2,
        "failed": 1,
        "pending": 0,
    }
    # The two rows' texts and requests, and the refused row's request.
    assert (ended["checker"]["completed"], ended["checker"]["failed"]) == (8, 1)
    refused = [
        attempt
        for attempt in bench.attempts("pilot-1", "teacher")
        if attempt["completion"]["http_status"] == 400
    ]
    assert len(refused) == rp.MAX_ATTEMPTS
    assert all(attempt["charged_micro_usd"] == 0 for attempt in refused)
    assert rp.main(["publish", "--run", "pilot-1"]) == 0


# Without a key a call whose turn it is stops at the check of the key.
_GO = "api_key_missing"


@pytest.mark.parametrize(
    ("pilots", "turns"),
    [
        ({}, (_GO, "not_its_turn", "not_its_turn")),
        ({"pilot-1": None}, ("not_its_turn",) * 3),
        ({"pilot-1": False}, ("not_its_turn", _GO, "not_its_turn")),
        ({"pilot-1": True}, ("not_its_turn", "not_its_turn", _GO)),
        (
            {"pilot-1": False, "pilot-2": False},
            ("not_its_turn",) * 3,
        ),
        (
            {"pilot-1": False, "pilot-2": True},
            ("not_its_turn", "not_its_turn", _GO),
        ),
    ],
)
def test_a_run_waits_for_the_pilots_before_it(
    pilots: dict[str, bool | None],
    turns: tuple[str, ...],
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A pilot that failed was sent with a version since corrected."""
    monkeypatch.delenv(API_KEY_ENV)
    for run, passed in pilots.items():
        version = "0" * 64 if passed is False else reword.version_sha256()
        bench.publish(run, passed, version)

    for run, code in zip(rp.CAPS, turns, strict=True):
        assert rp.main(["call", "--run", run]) == 2
        assert _refusal(capsys) == code


def test_the_pool_goes_once_as_the_pilot_that_passed_went(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Another prompt or another model is refused, and so is a second run."""
    call = ["call", "--run", "pool"]
    bench.publish("pilot-1", True, reword.version_sha256())
    with monkeypatch.context() as patch:
        patch.setitem(reword.VERSIONS, reword.VERSION, _OTHER)
        assert rp.main(call) == 2
    assert _refusal(capsys) == "settings_changed"
    with monkeypatch.context() as patch:
        patch.setitem(_MODELS, "checker", ("z-ai/other", "alibaba", 1.0, 3.0))
        bench.point(_NOWHERE)
        assert rp.main(call) == 2
    assert _refusal(capsys) == "settings_changed"

    with _provider([]) as (url, received):
        bench.point(url)
        assert rp.main(call) == 0
        # Two rows and their six rewordings, but not the rows' own requests.
        assert Counter(body["model"] for body in received) == {
            _MODELS["teacher"][0]: 2,
            _MODELS["checker"][0]: 6,
        }
        assert rp.main(["publish", "--run", "pool"]) == 0
        shutil.rmtree(bench.root / "artifacts")
        capsys.readouterr()
        assert rp.main(call) == 2
    assert _refusal(capsys) == "not_its_turn"


def test_a_second_pilot_needs_a_corrected_version(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    bench.publish("pilot-1", False, reword.version_sha256())

    assert rp.main(["call", "--run", "pilot-2"]) == 2
    assert _refusal(capsys) == "not_corrected"


def test_the_cap_ends_a_run_that_can_still_be_published(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The cap holds back a request it cannot fund at its worst, for good."""
    monkeypatch.setitem(rp.CAPS, "pilot-1", 0.010)
    with _provider([]) as (url, received):
        bench.point(url)
        assert rp.main(["call", "--run", "pilot-1"]) == 3
        ended = json.loads(capsys.readouterr().out)
        assert rp.main(["call", "--run", "pilot-1", "--resume"]) == 2
        assert _refusal(capsys) == "run_ended"

    assert (ended["stop_reason"], ended["status"]) == ("budget", "complete")
    assert 0 < len(received) < 15 and ended["charged_usd"] <= 0.010
    assert rp.main(["publish", "--run", "pilot-1"]) == 0


def test_a_first_reply_that_thinks_ends_the_run_unpublished(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    with _provider([], thinking=12) as (url, _):
        bench.point(url)
        assert rp.main(["call", "--run", "pilot-1"]) == 3
        ended = json.loads(capsys.readouterr().out)
        assert ended["stop_reason"] == "thinking_not_honoured"
        assert rp.main(["call", "--run", "pilot-1", "--resume"]) == 2
        assert _refusal(capsys) == "run_ended"
    assert rp.main(["publish", "--run", "pilot-1"]) == 2
    assert _refusal(capsys) == "run_incomplete"
