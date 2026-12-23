"""Owner runner that has the pool's requests reworded, then checked.

``docs/decisions/preference-stage.md`` (Reworded requests) registers the two
models, the runs, their caps and their order; where this file and that note
differ, the note holds. :mod:`dfilterforge.reword` builds the requests.

``dry-run`` prints how many requests a run sends and what they may cost. It
needs no key, opens no socket and writes nothing.

``call`` sends the teacher one request per row and then the checker one per
rewording, ``WORKERS`` at a time, with scripts/model_run.py's client, cost
bound and charge. A timeout, a transport error or an HTTP error is sent again
in a later sweep, three attempts in all; any other reply is final. But HTTP
429 is waited out, and 401, 402 and 404, which refuse the key, the credit or
the route, stop the run; none of them counts as an attempt. The run also
stops at its cap, and when a model's first reply shows thinking.
``FAULT_LIMIT`` faults in a row end the call with its requests pending.

Every attempt is fsynced to artifacts/reword/<run>/, beside a manifest that
names each endpoint's host, never its URL or the key. ``--resume`` continues
a run whose rows, prompt and settings have not changed. ``publish`` copies a
complete run to docs/results/reword/<run>/.

Exit codes: 0 done; 1 requests left pending (``--resume`` sends them); 2
refused before any request, or a file could not be written; 3 stopped by a
refusal, the cap or the thinking gate.
"""

# The call and its exits follow scripts/judge_study.py on purpose: that study
# is published, and its runner stays as it ran.
# pylint: disable=duplicate-code

from __future__ import annotations

import argparse
from collections.abc import Sequence
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait
from datetime import datetime
from datetime import timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
from types import ModuleType
from typing import Any, Literal, NamedTuple, TextIO

from pydantic import Field
from pydantic import ValidationError

from dfilterforge import reword
from dfilterforge.canonical import canonical_json
from dfilterforge.canonical import content_sha256
from dfilterforge.canonical import file_sha256
from dfilterforge.completions import CompletionStatusV1
from dfilterforge.completions import CompletionV1
from dfilterforge.completions import RequestSettingsV1
from dfilterforge.completions import thinking_state
from dfilterforge.completions import TokenPricesV1
from dfilterforge.errors import DFilterForgeError
from dfilterforge.generation import PreparedBatchV1
from dfilterforge.generation import PreparedPromptV1
from dfilterforge.intent_ir import FrozenModel
from dfilterforge.model_client import API_KEY_ENV

ROOT = Path(__file__).resolve().parents[1]
ROWS = Path("data", "train", "pool-v1")
RUNS = Path("artifacts", "reword")
PUBLISHED = Path("docs", "results", "reword")
_CONFIGS = Path("docs", "decisions", "evidence", "bakeoff", "configs")
# The two models in the order they are called, each with its config.
MODELS = {
    "teacher": _CONFIGS / "deepseek-v4-pro-0813_deepinfra_enabled-false.json",
    "checker": _CONFIGS / "glm-5.2_alibaba-fp8_enabled-false.json",
}
# Each run's cap in USD. A run's rows are the file of its name.
CAPS = {"pilot-1": 0.30, "pilot-2": 0.30, "pool": 3.40}
PILOTS = ("pilot-1", "pilot-2")
MANIFEST = "manifest.json"
SUMMARY = "summary.json"
WORKERS = 4
MAX_ATTEMPTS = 3
SWEEP_WAIT_SECONDS = 60.0
# Twenty minutes of rate limits on one request end the call.
LIMIT_WAIT_SECONDS = 30.0
LIMIT_WAITS = 40
FAULT_LIMIT = 8
# HTTP statuses that refuse the key, the credit or the route, whatever is
# asked.
REFUSALS = frozenset({401, 402, 404})
MICRO = 1_000_000
# For the dry run's estimate alone: a teacher request of about 520 prompt and
# 130 reply tokens, and the mean cost of the checker's dev C1 answers.
EXPECTED_MICRO = {"teacher": 1010, "checker": 555}
PROGRESS_EVERY = 100
EXIT_PENDING = 1
EXIT_REFUSED = 2
EXIT_STOPPED = 3
Role = Literal["teacher", "checker"]
StopReason = Literal[
    "budget",
    "refused",
    "thinking_not_honoured",
    "interrupted",
    "unreachable",
    "io_error",
]
# What ends a run for good, and what else a call exits 3 for.
ENDS = frozenset({"budget", "thinking_not_honoured"})
STOPS = ENDS | {"refused"}


def _load_model_run() -> ModuleType:
    """Loads scripts/model_run.py by path, for the call rules it defines."""
    spec = importlib.util.spec_from_file_location(
        "reword_pool_model_run", ROOT / "scripts" / "model_run.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/model_run.py cannot be loaded")
    loaded = importlib.util.module_from_spec(spec)
    # The dataclass decorator resolves string annotations through here.
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


model_run = _load_model_run()
# The call step's own records and rules, private to that file by name only.
# It is hashed into every prepared prompt set, so it is read here, not edited.
# pylint: disable=protected-access
AttemptV1 = model_run.AttemptV1
_read_config = model_run._read_config
_client = model_run._backend
_worst_case = model_run._worst_case_micro_usd
_charge = model_run._charge_micro_usd
_retry_class = model_run._retry_class
_append_attempt = model_run._append_attempt
attempt_records = model_run._attempt_records
_endpoint_host = model_run._endpoint_host
_prompt_bytes = model_run._prompt_bytes
_recorded_usd = model_run._recorded_usd
regular_file = model_run._regular_file
_scan_for_secrets = model_run._scan_for_secrets
_print_error = model_run._print_error
MAX_RUN_FILE_BYTES: int = model_run._MAX_PUBLISHED_BYTES
# pylint: enable=protected-access


class InvocationV1(FrozenModel):
    """One call: when it ran, what it sent and why it ended."""

    started_at: datetime
    finished_at: datetime | None = None
    attempts_sent: int = Field(ge=0)
    rate_limited: int = Field(ge=0)
    stop_reason: StopReason | None = None


class ModelRunV1(FrozenModel):
    """One model's side of a run: how it was called and what it answered."""

    endpoint_host: str
    settings: RequestSettingsV1
    prices: TokenPricesV1
    requests: int
    completed: int
    failed: int
    pending: int
    attempts_sha256: str
    charged_usd_upper_bound: float
    provider_reported_usd: float | None = None


class RewordRunV1(FrozenModel):
    """A run's inputs, invocations and both models' census and spend."""

    schema_version: Literal["reword-run/1.0"] = "reword-run/1.0"
    run: str
    rows_sha256: str
    version: str
    version_sha256: str
    teacher_requests_sha256: str
    cap_usd: float
    created_at: datetime
    invocations: tuple[InvocationV1, ...]
    status: Literal["complete", "incomplete"]
    teacher: ModelRunV1
    checker: ModelRunV1


class _Plan(NamedTuple):
    """One run's rows, models and directory, read before anything is sent."""

    run: str
    rows: tuple[tuple[str, str], ...]
    rows_sha256: str
    configs: dict[str, Any]
    directory: Path


def _sleep(seconds: float) -> None:
    """Waits through a seam the tests replace."""
    time.sleep(seconds)


def log_name(role: str) -> str:
    """Names a model's attempt log."""
    return f"{role}.jsonl"


def read_rows(path: Path) -> tuple[tuple[str, str], ...]:
    """Reads each row's id and request, and nothing else of the row."""
    rows = map(json.loads, path.read_text("utf-8").splitlines())
    return tuple((row["id"], row["request"]) for row in rows)


def _plan(run: str) -> _Plan:
    """Reads a run's rows and both models' committed configs."""
    path = ROOT / ROWS / f"{run}.jsonl"
    return _Plan(
        run=run,
        rows=read_rows(path),
        rows_sha256=file_sha256(path),
        configs={
            role: _read_config(ROOT / config) for role, config in MODELS.items()
        },
        directory=ROOT / RUNS / run,
    )


def replies(attempts: Sequence[Any]) -> dict[str, CompletionV1]:
    """Returns each request's completed reply, if it has one."""
    return {
        attempt.completion.item_id: attempt.completion
        for attempt in attempts
        if attempt.completion.status is CompletionStatusV1.COMPLETED
    }


def _is_fault(reply: CompletionV1) -> bool:
    """Whether an attempt failed without an answer and may be sent again."""
    return _retry_class(reply) == "retry" or (reply.http_status or 0) >= 400


class _Phase:
    """One model's requests in a run, with every attempt at them."""

    def __init__(self, plan: _Plan, role: Role) -> None:
        self.role: Role = role
        self.config = plan.configs[role]
        self.path = plan.directory / log_name(role)
        self.prompts: tuple[PreparedPromptV1, ...] = ()
        self.history: dict[str, list[Any]] = {}

    def load(self, batch: PreparedBatchV1 | None) -> None:
        """Takes the phase's requests and the attempts already logged.

        Raises:
            DFilterForgeError: The log is torn or names an unknown request.
        """
        self.prompts = batch.prompts if batch else ()
        self.history = {prompt.item_id: [] for prompt in self.prompts}
        for attempt in attempt_records(self.path.read_bytes()):
            entries = self.history.get(attempt.completion.item_id)
            if entries is None:
                raise DFilterForgeError(
                    "attempt_log_invalid", "The log names an unknown request"
                )
            entries.append(attempt)

    def attempts(self) -> list[Any]:
        """Every attempt at the phase's requests."""
        return [a for entries in self.history.values() for a in entries]

    def _state(self, prompt: PreparedPromptV1) -> str:
        """Whether a request is completed, failed or still owed."""
        entries = self.history[prompt.item_id]
        if not entries:
            return "pending"
        last = entries[-1].completion
        if last.status is CompletionStatusV1.COMPLETED:
            return "completed"
        final = not _is_fault(last) or len(entries) >= MAX_ATTEMPTS
        return "failed" if final else "pending"

    def owed(self) -> list[PreparedPromptV1]:
        """The requests to send, the least tried first.

        Calls that an outage ends then spread its faults over requests
        rather than spend one request's three attempts.
        """
        return sorted(
            (p for p in self.prompts if self._state(p) == "pending"),
            key=lambda prompt: len(self.history[prompt.item_id]),
        )

    def charged(self) -> int:
        """What every logged attempt was charged, in micro-USD."""
        return sum(attempt.charged_micro_usd for attempt in self.attempts())

    def census(self) -> ModelRunV1:
        """Counts the phase for the manifest."""
        states = [self._state(prompt) for prompt in self.prompts]
        costs = [
            attempt.completion.cost_usd
            for attempt in self.attempts()
            if attempt.completion.cost_usd is not None
        ]
        return ModelRunV1(
            endpoint_host=_endpoint_host(self.config),
            settings=self.config.settings,
            prices=self.config.prices,
            requests=len(states),
            completed=states.count("completed"),
            failed=states.count("failed"),
            pending=states.count("pending"),
            attempts_sha256=file_sha256(self.path),
            charged_usd_upper_bound=_recorded_usd(self.charged() / MICRO),
            provider_reported_usd=(
                _recorded_usd(math.fsum(costs)) if costs else None
            ),
        )


# One lock guards all of its state, so the state stays in one place.
# pylint: disable-next=too-many-instance-attributes
class _Sender:
    """Sends a run's owed requests, ``WORKERS`` at a time, within its cap.

    The lock guards every attribute, the histories and the open log.
    """

    def __init__(self, cap: int) -> None:
        self.cap = cap
        self.spent = 0
        self.sent = 0
        self.rate_limited = 0
        self.stop: StopReason | None = None
        self._reserved = 0
        self._faults = 0
        self._gated: set[str] = set()
        self._lock = threading.Lock()

    def sweeps(self, phase: _Phase, client: Any) -> None:
        """Sends until the phase owes nothing or the run stops."""
        self.spent += phase.charged()
        waiting = False
        with phase.path.open("a", encoding="utf-8", newline="\n") as log:
            while self.stop is None and (owed := phase.owed()):
                if waiting:
                    _sleep(SWEEP_WAIT_SECONDS)
                waiting = True
                self._sweep(phase, client, log, owed)

    def _sweep(
        self,
        phase: _Phase,
        client: Any,
        log: TextIO,
        owed: Sequence[PreparedPromptV1],
    ) -> None:
        """Sends each owed request once, unless the run stops first."""
        with ThreadPoolExecutor(WORKERS) as pool:
            running: set[Future[None]] = {
                pool.submit(self._send, phase, client, log, prompt)
                for prompt in owed
            }
            try:
                while running:
                    # A bounded wait, or Windows would hold Ctrl-C back.
                    done, running = wait(running, timeout=1.0)
                    for sent in done:
                        sent.result()
            except BaseException:
                # What is in flight is kept; what is queued is not sent.
                self.stop = self.stop or "interrupted"
                raise

    def _send(
        self, phase: _Phase, client: Any, log: TextIO, prompt: PreparedPromptV1
    ) -> None:
        """Sends one attempt, unless the run has stopped or cannot pay."""
        settings, prices = phase.config.settings, phase.config.prices
        worst = _worst_case(prompt, prices, settings)
        with self._lock:
            if self.spent + self._reserved + worst > self.cap:
                self.stop = self.stop or "budget"
            if self.stop is not None:
                return
            self._reserved += worst
        sent_at, reply = self._reply(client, prompt)
        with self._lock:
            self._reserved -= worst
            status = reply.http_status
            if status == 429 or status in REFUSALS:
                if self.stop is None:
                    self.stop = "unreachable" if status == 429 else "refused"
                    self._tell(phase.role, reply)
                return
            entries = phase.history[prompt.item_id]
            attempt = AttemptV1(
                attempt=len(entries) + 1,
                sent_at=sent_at,
                charged_micro_usd=_charge(reply, prompt, phase.config, worst),
                completion=reply,
            )
            _append_attempt(log, attempt)
            entries.append(attempt)
            self.spent += attempt.charged_micro_usd
            self.sent += 1
            self._watch(phase.role, reply)

    def _reply(
        self, client: Any, prompt: PreparedPromptV1
    ) -> tuple[datetime, CompletionV1]:
        """Sends a request until its reply is no rate limit, within reason."""
        batch = PreparedBatchV1(
            output_contract=prompt.output_contract,
            retrieval=prompt.retrieval,
            prompts=(prompt,),
        )
        waits = 0
        while True:
            sent_at = datetime.now(timezone.utc)
            reply = client.complete(batch).completions[0]
            if reply.http_status != 429:
                return sent_at, reply
            with self._lock:
                self.rate_limited += 1
            if waits < LIMIT_WAITS:
                waits += 1
                _sleep(LIMIT_WAIT_SECONDS)
                # A stop reaches the requests that wait, too.
                if self.stop is None:
                    continue
            return sent_at, reply

    @staticmethod
    def _tell(role: Role, reply: CompletionV1) -> None:
        """Tells the owner which request met which error."""
        what = reply.http_status or reply.error_code
        print(f"{role}: {reply.item_id} met {what}", file=sys.stderr)

    def _watch(self, role: Role, reply: CompletionV1) -> None:
        """Stops the run on faults in a row or a first reply that thinks."""
        if self.sent % PROGRESS_EVERY == 0:
            print(
                f"{role}: {self.sent} sent, USD {self.spent / MICRO:.2f}, "
                f"{self.rate_limited} rate limits",
                file=sys.stderr,
            )
        if _is_fault(reply):
            self._tell(role, reply)
            self._faults += 1
            if self._faults >= FAULT_LIMIT:
                self.stop = self.stop or "unreachable"
            return
        self._faults = 0
        if reply.status is CompletionStatusV1.COMPLETED and (
            role not in self._gated
        ):
            self._gated.add(role)
            if thinking_state((reply,))[0] == "not_honoured":
                self.stop = "thinking_not_honoured"


def _fixed(plan: _Plan) -> dict[str, Any]:
    """The manifest fields every invocation of one run must share."""
    return {
        "run": plan.run,
        "rows_sha256": plan.rows_sha256,
        "version": reword.VERSION,
        "version_sha256": reword.version_sha256(),
        "teacher_requests_sha256": content_sha256(
            reword.teacher_batch(plan.rows)
        ),
        "cap_usd": CAPS[plan.run],
    }


def _record(
    plan: _Plan,
    phases: Sequence[_Phase],
    previous: RewordRunV1 | None,
    invocation: InvocationV1,
) -> RewordRunV1:
    """Replaces the run's manifest whole, by one rename, and returns it.

    A run is complete once a call ends with nothing owed, or at the cap,
    which leaves the rest unanswered for good.
    """
    ended = invocation.finished_at is not None
    teacher, checker = (phase.census() for phase in phases)
    manifest = RewordRunV1(
        **_fixed(plan),
        created_at=previous.created_at if previous else invocation.started_at,
        invocations=(*(previous.invocations if previous else ()), invocation),
        status=(
            "complete"
            if ended and invocation.stop_reason in (None, "budget")
            else "incomplete"
        ),
        teacher=teacher,
        checker=checker,
    )
    staging = plan.directory / f".{MANIFEST}.partial"
    staging.write_bytes((canonical_json(manifest) + "\n").encode("utf-8"))
    os.replace(staging, plan.directory / MANIFEST)
    return manifest


def _same_models(sent: RewordRunV1, plan: _Plan) -> bool:
    """Whether a run asked the two models as this one will."""
    return all(
        (side.endpoint_host, side.settings, side.prices)
        == (_endpoint_host(config), config.settings, config.prices)
        for side, config in (
            (sent.teacher, plan.configs["teacher"]),
            (sent.checker, plan.configs["checker"]),
        )
    )


def _previous(plan: _Plan, resume: bool) -> RewordRunV1 | None:
    """Reads the run a resume continues, or checks a fresh call has none.

    Raises:
        DFilterForgeError: A fresh call finds a run, a resume finds none, or
            the run was sent otherwise or has ended.
    """
    if not resume:
        if plan.directory.exists():
            raise DFilterForgeError("run_exists", "Resume the existing run")
        return None
    path = plan.directory / MANIFEST
    if not path.is_file():
        raise DFilterForgeError("run_missing", "There is no run to resume")
    previous = RewordRunV1.model_validate_json(path.read_bytes())
    sent = {name: getattr(previous, name) for name in _fixed(plan)}
    if sent != _fixed(plan) or not _same_models(previous, plan):
        raise DFilterForgeError(
            "settings_changed", "The run was sent otherwise"
        )
    if previous.invocations[-1].stop_reason in ENDS:
        raise DFilterForgeError(
            "run_ended", "The cap or the thinking gate ended this run"
        )
    return previous


def _require_turn(plan: _Plan) -> None:
    """Refuses a run that the published ones do not call for.

    Each run goes once: pilot 1 first, pilot 2 only after pilot 1 failed and
    the version was corrected, and the pool only after a pilot passed with
    the version, models and settings the pool would be sent with.

    Raises:
        DFilterForgeError: It is not this run's turn.
    """
    # None is a run that is published and not yet read.
    passed: dict[str, bool | None] = {}
    last: RewordRunV1 | None = None
    for name in CAPS:
        directory = ROOT / PUBLISHED / name
        if not (directory / MANIFEST).is_file():
            continue
        last = RewordRunV1.model_validate_json(
            (directory / MANIFEST).read_bytes()
        )
        summary = directory / SUMMARY
        passed[name] = (
            json.loads(summary.read_bytes())["passed"]
            if summary.is_file()
            else None
        )
    turn = {
        "pilot-1": not passed,
        "pilot-2": passed == {"pilot-1": False},
        "pool": "pool" not in passed and any(passed.values()),
    }
    if not turn[plan.run]:
        raise DFilterForgeError(
            "not_its_turn", f"The published runs do not call for {plan.run}"
        )
    if last is None:
        return
    same = last.version_sha256 == reword.version_sha256()
    if plan.run in PILOTS and same:
        raise DFilterForgeError(
            "not_corrected", "Pilot 1 failed with this version"
        )
    if plan.run not in PILOTS and not (same and _same_models(last, plan)):
        raise DFilterForgeError(
            "settings_changed", "The pilot that passed was sent otherwise"
        )


def _require_network(client: Any) -> None:
    """Opens one connection to the models' host and sends nothing on it.

    A request lost on its way is charged at its worst, since it may have been
    billed. Without this check a few calls from a machine that is offline
    would use up a pilot's cap.

    Raises:
        DFilterForgeError: The host cannot be reached.
    """
    connection = client._connection()  # pylint: disable=protected-access
    try:
        connection.connect()
    except OSError:
        raise DFilterForgeError(
            "unreachable", "The models' host cannot be reached"
        ) from None
    finally:
        connection.close()


def _dry_run(arguments: argparse.Namespace) -> int:
    """Prints a run's request counts and cost; sends and writes nothing."""
    plan = _plan(arguments.run)
    prompts = reword.teacher_batch(plan.rows).prompts
    texts = reword.REWORDINGS + (plan.run in PILOTS)
    requests = {"teacher": len(prompts), "checker": texts * len(plan.rows)}
    sizes = [_prompt_bytes(prompt) for prompt in prompts]
    config = plan.configs["teacher"]
    report = {
        "run": plan.run,
        "models": {
            role: {
                "model": config.settings.model_id,
                "route": config.settings.openrouter.provider_order,
                "endpoint_host": _endpoint_host(config),
                "requests_at_most": requests[role],
            }
            for role, config in plan.configs.items()
        },
        "version": reword.VERSION,
        "version_sha256": reword.version_sha256(),
        "mean_teacher_prompt_bytes": round(sum(sizes) / len(sizes), 1),
        "max_teacher_prompt_bytes": max(sizes),
        "worst_teacher_request_usd": max(
            _worst_case(prompt, config.prices, config.settings)
            for prompt in prompts
        )
        / MICRO,
        "expected_usd": round(
            sum(
                EXPECTED_MICRO[role] * count for role, count in requests.items()
            )
            / MICRO,
            2,
        ),
        "cap_usd": CAPS[plan.run],
        "run_dir": plan.directory.relative_to(ROOT).as_posix(),
        "run_dir_exists": plan.directory.exists(),
    }
    print(json.dumps(report, indent=2))
    return 0


def _call(arguments: argparse.Namespace) -> int:
    """Sends every owed request of one run within its cap.

    Raises:
        DFilterForgeError: A check before the first request refuses.
    """
    plan = _plan(arguments.run)
    _require_turn(plan)
    previous = _previous(plan, arguments.resume)
    key = os.environ.get(API_KEY_ENV)
    if not key:
        raise DFilterForgeError(
            "api_key_missing", "The model API credential is not set"
        )
    if not key.isascii():
        raise DFilterForgeError(
            "api_key_invalid", "The model API credential is not plain text"
        )
    clients = {role: _client(config) for role, config in plan.configs.items()}
    _require_network(clients["teacher"])
    teacher, checker = _Phase(plan, "teacher"), _Phase(plan, "checker")
    plan.directory.mkdir(parents=True, exist_ok=arguments.resume)
    teacher.path.touch()
    checker.path.touch()
    teacher.load(reword.teacher_batch(plan.rows))
    started_at = datetime.now(timezone.utc)
    sender = _Sender(round(CAPS[plan.run] * MICRO))

    def record(finished_at: datetime | None) -> RewordRunV1:
        return _record(
            plan,
            (teacher, checker),
            previous,
            InvocationV1(
                started_at=started_at,
                finished_at=finished_at,
                attempts_sent=sender.sent,
                rate_limited=sender.rate_limited,
                stop_reason=sender.stop,
            ),
        )

    record(None)
    try:
        sender.sweeps(teacher, clients["teacher"])
        if sender.stop is None:
            asked = reword.checker_requests(
                plan.rows, replies(teacher.attempts()), plan.run in PILOTS
            )
            checker.load(reword.checker_batch(asked) if asked else None)
            sender.sweeps(checker, clients["checker"])
    except KeyboardInterrupt:
        sender.stop = "interrupted"
    except OSError:
        # Requests may already be billed: keep the run for a resume.
        sender.stop = "io_error"
    manifest = record(datetime.now(timezone.utc))
    print(
        canonical_json(
            {
                "run": plan.directory.relative_to(ROOT).as_posix(),
                "status": manifest.status,
                **manifest.invocations[-1].model_dump(mode="json"),
                **{
                    role: side.model_dump(
                        include={"requests", "completed", "failed", "pending"}
                    )
                    for role, side in (
                        ("teacher", manifest.teacher),
                        ("checker", manifest.checker),
                    )
                },
                "charged_usd": _recorded_usd(sender.spent / MICRO),
            }
        )
    )
    if sender.stop in STOPS:
        return EXIT_STOPPED
    return 0 if manifest.status == "complete" else EXIT_PENDING


def _publish(arguments: argparse.Namespace) -> int:
    """Copies one complete run to docs/results/reword/<run>/.

    Raises:
        DFilterForgeError: The run is not complete, a log is not the one its
            manifest records or holds a credential, or another run is
            published there.
    """
    source = ROOT / RUNS / arguments.run
    files = {
        name: regular_file(source / name, MAX_RUN_FILE_BYTES)
        for name in (*map(log_name, MODELS), MANIFEST)
    }
    manifest = RewordRunV1.model_validate_json(files[MANIFEST])
    digests = [
        hashlib.sha256(files[log_name(role)]).hexdigest() for role in MODELS
    ]
    if (manifest.run, manifest.status) != (arguments.run, "complete") or (
        digests
        != [manifest.teacher.attempts_sha256, manifest.checker.attempts_sha256]
    ):
        raise DFilterForgeError(
            "run_incomplete", "That run is not complete as its manifest says"
        )
    _scan_for_secrets(files)
    target = ROOT / PUBLISHED / arguments.run
    for name, data in files.items():
        if (target / name).is_file() and (target / name).read_bytes() != data:
            raise DFilterForgeError(
                "output_exists", "Another run is published there; remove it"
            )
    target.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (target / name).write_bytes(data)
    print(target.relative_to(ROOT).as_posix())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Runs one step and returns its exit code."""
    parser = argparse.ArgumentParser(description="Reword the prompt pool.")
    steps = parser.add_subparsers(dest="name", required=True)
    for name, step in (
        ("dry-run", _dry_run),
        ("call", _call),
        ("publish", _publish),
    ):
        command = steps.add_parser(name)
        command.add_argument("--run", choices=tuple(CAPS), required=True)
        if step is _call:
            command.add_argument("--resume", action="store_true")
        command.set_defaults(step=step)
    arguments = parser.parse_args(argv)
    try:
        return int(arguments.step(arguments))
    except DFilterForgeError as error:
        refusal = (error.code, str(error))
    except ValidationError:
        refusal = ("schema_invalid", "An input does not match its schema")
    except OSError:
        refusal = ("io_error", "A file operation failed")
    _print_error(*refusal)
    return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
