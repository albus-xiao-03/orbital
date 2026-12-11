"""The Codex-side API of the continuity-aware bridge: ``/v2/`` (plan R1a sections 7.2, 7.5).

``delegate`` submits a task to the selected session; ``task`` reads (and waits for) its record;
``selection`` reads the selection, its transitions and the sessions; ``propose``, ``request``,
``follow`` and ``withdraw`` make, read and withdraw a request for a new session or a switch.
``skill_installations`` and ``register_skill`` read and make the engagement's skill
registrations (plan R2 section 7.1).
Every call is signed with the coordinator credential under R1's scheme, and only a reply whose
signature verifies is believed. Before the first submission the client asks for the bridge's
capabilities: an R1 server answers ``/v2/`` with a verified 404, which the client reports as
``capability_missing``, sending nothing.

The methods never raise for task, request or communication outcomes; they raise ``ValueError``
only for invalid arguments. A transient failure is retried with R1's backoff; a submission is
resent unchanged, which is safe: the host answers an identical resubmission with the record it
holds (``200``), whatever happened to the first copy.

With a retry store (plan R2 section 6.7), a read that shows a task settled deletes the task's
retry record ("settled and read"); ``delegate``'s own wait reads through :meth:`task` too.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Mapping
from typing import Any

from orbital_core.bridges.client.client_config import ClientConfig
from orbital_core.bridges.client.http_transport import HttpTransport
from orbital_core.bridges.client.retry_record import RetryStore, RetryStoreError
from orbital_core.bridges.client.utils.bridge_client import (
    RETRYABLE_CODES,
    backoff_seconds,
    utc_now_text,
)
from orbital_core.bridges.client.utils.session_client import (
    GET_RECORD_STATUSES,
    POST_RECORD_STATUSES,
    RequestOutcome,
    TaskOutcome,
    capability_problem,
    credential_rejection,
    read_document,
    record_outcome,
    request_outcome,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.utils import (
    CAPABILITIES_PATH,
    SELECTION_PATH,
    SESSION_REQUESTS_PATH,
    SESSIONS_PATH,
    SKILL_INSTALLATIONS_PATH,
    TRANSITIONS_PATH,
    V2_TASKS_PATH,
    WITHDRAW,
    decode_json_object,
    encode_json,
    join_path,
)

MAX_TRANSITIONS_PAGE = 500

_LOG = logging.getLogger(__name__)


class SessionClient:
    """Submits tasks to the selected session and reads the host's records of them."""

    def __init__(
        self,
        config: ClientConfig,
        *,
        transport: HttpTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        retries: RetryStore | None = None,
    ) -> None:
        self._config = config
        self._transport = transport if transport is not None else HttpTransport(config)
        self._clock = clock
        self._sleep = sleep
        self._retries = retries
        self._capable = False

    @property
    def config(self) -> ClientConfig:
        return self._config

    @property
    def retries(self) -> RetryStore | None:
        """The retry store ``delegate`` writes its records in (plan R2 section 6.7)."""
        return self._retries

    def capabilities(self) -> ErrorDetail | None:
        """``None`` once the bridge has shown it offers what this client needs (asked once)."""
        if self._capable:
            return None
        reply = self._exchange("GET", CAPABILITIES_PATH, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        problem = capability_problem(*reply, self._config.url)
        self._capable = problem is None
        return problem

    def delegate(self, submission: Mapping[str, Any]) -> TaskOutcome:
        """``POST /v2/tasks`` with *submission* (the request body, ``task_id`` included)."""
        task_id = submission.get("task_id")
        if not isinstance(task_id, str) or not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        problem = self.capabilities()
        if problem is not None:
            return TaskOutcome(task_id, error=problem)
        body = encode_json(dict(submission))
        if len(body) > self._config.max_request_bytes:
            return TaskOutcome.failure(
                task_id,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The request is {len(body)} bytes, over the {self._config.max_request_bytes}-"
                "byte limit; it was not sent.",
            )
        reply = self._exchange("POST", V2_TASKS_PATH, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return TaskOutcome.failure(
                task_id,
                reply.code,
                f"{reply.message} The submission was not confirmed: the task may or may not have "
                f"been accepted. Check with: orbital-bridge task {task_id}",
            )
        return record_outcome(task_id, *reply, POST_RECORD_STATUSES)

    def task(self, task_id: str, *, max_wait_seconds: float = 0.0) -> TaskOutcome:
        """``GET /v2/tasks/<id>``, waiting up to *max_wait_seconds* for it to settle (``0``
        reads once). Stopping waiting never cancels the task."""
        if not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        if (
            isinstance(max_wait_seconds, bool)
            or not isinstance(max_wait_seconds, int | float)
            or not math.isfinite(max_wait_seconds)
            or max_wait_seconds < 0
        ):
            raise ValueError("max_wait_seconds must be a non-negative number")
        budget = float(max_wait_seconds)
        deadline = self._clock() + budget
        last_running: str | None = None
        path = join_path(V2_TASKS_PATH, task_id)
        while True:
            reply = self._exchange("GET", path, deadline=deadline)
            if isinstance(reply, ErrorDetail):
                note = (
                    f" The task was last confirmed running at {last_running}"
                    if last_running
                    else " The task's state is not confirmed"
                )
                return TaskOutcome.failure(
                    task_id,
                    reply.code,
                    f"{reply.message}{note}; it may still be running. Read it again with: "
                    f"orbital-bridge task {task_id}",
                )
            if reply[0] == 404:
                problem = self.capabilities()
                if problem is not None:
                    return TaskOutcome(task_id, error=problem)
            outcome = record_outcome(task_id, *reply, GET_RECORD_STATUSES)
            if outcome.record is not None and outcome.settled:
                self._forget(task_id)
            if outcome.settled or budget == 0:
                return outcome
            last_running = utc_now_text()
            remaining = deadline - self._clock()
            if remaining <= 0:
                return TaskOutcome.failure(
                    task_id,
                    ErrorCode.WAIT_DEADLINE_REACHED,
                    f"Stopped waiting after {budget:g} s; the task was still running at "
                    f"{last_running}. Read it again with: orbital-bridge task {task_id}",
                )
            self._sleep(min(self._config.poll_interval_seconds, remaining))

    def selection(self) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/selection``: the engagement, the selection, the working state."""
        return self._read(SELECTION_PATH)

    def transitions(self, *, after: int = 0, limit: int = 100) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/transitions``: the transitions after sequence *after*."""
        if not 0 < limit <= MAX_TRANSITIONS_PAGE or after < 0:
            raise ValueError(f"limit is 1 to {MAX_TRANSITIONS_PAGE}, after at least 0")
        return self._read(f"{TRANSITIONS_PATH}?after={after}&limit={limit}")

    def sessions(self) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/sessions``: the engagement's sessions."""
        return self._read(SESSIONS_PATH)

    def skill_installations(self) -> dict[str, Any] | ErrorDetail:
        """``GET /v2/skills/installations`` (plan R2 section 7.1): the open engagement's skill
        registrations, its worker skill's included, and the launcher's scope."""
        reply = self._exchange("GET", SKILL_INSTALLATIONS_PATH, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        status, body = reply
        if status == 404:
            return self.capabilities() or _no_skill_installations(self._config.url)
        return read_document(status, body)

    def register_skill(
        self, submission: Mapping[str, Any]
    ) -> tuple[dict[str, Any], bool] | ErrorDetail:
        """``POST /v2/skills/installations`` with *submission* (plan R2 section 7.1): the
        answer and whether the registration is new (``201``) or an identical one (``200``).
        A transient failure is retried: the same installation registered again changes
        nothing."""
        problem = self.capabilities()
        if problem is not None:
            return problem
        body = encode_json(dict(submission))
        if len(body) > self._config.max_request_bytes:
            return ErrorDetail(
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The registration is {len(body)} bytes, over the "
                f"{self._config.max_request_bytes}-byte limit; it was not sent.",
            )
        reply = self._exchange("POST", SKILL_INSTALLATIONS_PATH, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        status, raw = reply
        if status in (200, 201):
            try:
                return decode_json_object(raw), status == 201
            except ValueError as exc:
                return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Invalid reply ({exc}).")
        if status == 404:
            return _no_skill_installations(self._config.url)
        found = read_document(status, raw)
        if isinstance(found, ErrorDetail):
            return found
        return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Unexpected status {status}.")

    def propose(self, submission: Mapping[str, Any]) -> RequestOutcome:
        """``POST /v2/session-requests`` with *submission* (the request body, ``request_id``
        included)."""
        request_id = _request_id(submission.get("request_id"))
        problem = self.capabilities()
        if problem is not None:
            return RequestOutcome(request_id, error=problem)
        body = encode_json(dict(submission))
        if len(body) > self._config.max_request_bytes:
            return RequestOutcome.failure(
                request_id,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The request is {len(body)} bytes, over the {self._config.max_request_bytes}-"
                "byte limit; it was not sent.",
            )
        reply = self._exchange("POST", SESSION_REQUESTS_PATH, body, deadline=None)
        if isinstance(reply, ErrorDetail):
            return RequestOutcome.failure(
                request_id,
                reply.code,
                f"{reply.message} The request was not confirmed: it may or may not have been "
                f"recorded. Check with: orbital-bridge propose status {request_id}",
            )
        return request_outcome(request_id, *reply, POST_RECORD_STATUSES)

    def request(self, request_id: str) -> RequestOutcome:
        """``GET /v2/session-requests/<id>``: the request's state and, once it is decided, the
        decision (an approval's signed cutoff and approval expiry)."""
        path = join_path(SESSION_REQUESTS_PATH, _request_id(request_id))
        reply = self._exchange("GET", path, deadline=None)
        if isinstance(reply, ErrorDetail):
            return RequestOutcome.failure(
                request_id,
                reply.code,
                f"{reply.message} The request's state is not confirmed. Read it again with: "
                f"orbital-bridge propose status {request_id}",
            )
        if reply[0] == 404:
            problem = self.capabilities()
            if problem is not None:
                return RequestOutcome(request_id, error=problem)
        return request_outcome(request_id, *reply, GET_RECORD_STATUSES)

    def follow(
        self,
        request_id: str,
        report: Callable[[RequestOutcome], None],
        *,
        last: RequestState | None = None,
    ) -> RequestOutcome:
        """Read the request until it is final, calling *report* with every read whose state
        differs from the one before (*last*: the state already reported), and with a read that
        fails, which ends it; returns the last read."""
        while True:
            outcome = self.request(request_id)
            state = outcome.state
            if state is None or state is not last:
                report(outcome)
                last = state
            if outcome.final:
                return outcome
            self._sleep(self._config.poll_interval_seconds)

    def withdraw(self, request_id: str, body: Mapping[str, Any]) -> RequestOutcome:
        """``POST /v2/session-requests/<id>/withdraw`` with *body* (on a thread-bound
        engagement, the attested command line)."""
        path = join_path(SESSION_REQUESTS_PATH, _request_id(request_id), WITHDRAW)
        problem = self.capabilities()
        if problem is not None:
            return RequestOutcome(request_id, error=problem)
        reply = self._exchange("POST", path, encode_json(dict(body)), deadline=None)
        if isinstance(reply, ErrorDetail):
            return RequestOutcome.failure(
                request_id,
                reply.code,
                f"{reply.message} The withdrawal was not confirmed. Read the request with: "
                f"orbital-bridge propose status {request_id}",
            )
        return request_outcome(request_id, *reply, GET_RECORD_STATUSES)

    def _forget(self, task_id: str) -> None:
        """Delete the retry record of a task read settled. The read stands whatever happens:
        a store that cannot be used is logged, and the record stays until it expires."""
        if self._retries is None:
            return
        try:
            self._retries.forget(task_id)
        except RetryStoreError as exc:
            _LOG.warning("the retry record of task %s was kept: %s", task_id, exc)

    def _read(self, path: str) -> dict[str, Any] | ErrorDetail:
        reply = self._exchange("GET", path, deadline=None)
        if isinstance(reply, ErrorDetail):
            return reply
        status, body = reply
        if status == 404:
            problem = self.capabilities()
            if problem is not None:
                return problem
        return read_document(status, body)

    def _exchange(
        self, method: str, path: str, body: bytes = b"", *, deadline: float | None
    ) -> tuple[int, bytes] | ErrorDetail:
        """One exchange, retrying transient failures with R1's exponential backoff."""
        failures = 0
        while True:
            reply = self._transport.exchange(method, path, body)
            if isinstance(reply, ErrorDetail) and reply.code is ErrorCode.UNVERIFIED_AUTH_REJECTION:
                return credential_rejection(reply, self._config.key_source)
            if not isinstance(reply, ErrorDetail) or reply.code not in RETRYABLE_CODES:
                return reply
            failures += 1
            delay = backoff_seconds(failures)
            if failures > self._config.max_retries or (
                deadline is not None and self._clock() + delay > deadline
            ):
                return reply
            self._sleep(delay)


def _no_skill_installations(url: str) -> ErrorDetail:
    """An R1a host service answers the skill routes 404: it keeps no skill registrations."""
    return ErrorDetail(
        ErrorCode.CAPABILITY_MISSING,
        f"The host service at {url} keeps no skill registrations (/v2/skills/installations); "
        "it runs a release before R2. Nothing was registered.",
    )


def _request_id(value: object) -> str:
    if not isinstance(value, str) or not is_task_id(value):
        raise ValueError("request_id must be a canonical, lowercase UUID version 4")
    return value
