"""The worker socket's routes (R2 sections 6.4, 7.3).

Its routes:

- ``GET /v2/worker/whoami``: the capability's task and time left (task id, Claude session,
  selection revision, effective deadline, seconds left, the window's state);
- ``POST /v2/worker/events``: one report, ``{"task_id", "event_id", "kind", "payload"}``
  (exact keys), answered ``202 {"event_id", "received": true, "executor_seq"}``, or ``200``
  with the stored receipt for an identical retry;
- ``GET /v2/worker/replies?task_id=&question_event_id=&wait=``: the reply to one of the
  task's questions, ``200 {"reply": {...}}``, or ``{"reply": null,
  "remaining_execution_seconds"}`` when none came within ``wait`` seconds (at most 25);
- ``POST /v2/worker/replies/<reply_id>/ack``: ``{"task_id", "sha256"}`` (exact keys), the
  digest of the body the helper wrote, answered ``202 {"reply_id", "acknowledged": true,
  "executor_seq"}``, or ``200`` with the same for an acknowledgement already stored.

Nothing is signed or verified at the HTTP layer (:attr:`JsonRequestHandler.authenticated` is
false). Who may speak is decided in three steps: the server closes connections of any other
user before reading a byte, each request carries the capability as its bearer token, and the
speaker is the record the accepting thread made of the connecting process (:class:`Speaker`).
That record is matched against the anchors later, on the handler's own thread.

At most 8 requests are in progress at once (R2 section 6.6), whoever speaks: one more is
refused at once with ``429 too_many_waiters``, and the helper exits 1. The executor's
service holds the limits per anchor and per question.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

from orbital_core.bridges.auth.utils import header_value
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.reply_receipt import (
    WORKER_ACK,
    WORKER_REPLIES_PATH,
    ReplyAck,
    ReplyFetch,
)
from orbital_core.bridges.models.task_event import WORKER_EVENTS_PATH, WORKER_WHOAMI_PATH
from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.reports.capability_registry import Admission, ReportRequest
from orbital_core.bridges.reports.peer_attribution import Ancestry, PeerCredentials
from orbital_core.bridges.reports.utils import Slots, read_bearer
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import path_segments

BEARER_CHALLENGE = ("WWW-Authenticate", "Bearer")
"""Sent with every ``401``: the worker socket's credential is a bearer capability."""


@dataclass(frozen=True, slots=True)
class Speaker:
    """The connecting process, as the accepting thread recorded it right after ``accept()``:
    the kernel's credentials and the chain of processes from it, taken while that process
    tree still existed (section 6.2 step 3). The server passes it as the client address."""

    credentials: PeerCredentials
    ancestry: Ancestry


class WorkerApi(Protocol):
    """What the worker socket needs from the executor."""

    def whoami(self, token: str | None, speaker: Speaker) -> Mapping[str, Any]:
        """The ``whoami`` document; raises :class:`RequestError` to refuse."""
        ...

    def report(self, token: str | None, speaker: Speaker, request: ReportRequest) -> Admission:
        """One report judged and, when admitted, stored (the capability registry's admission)."""
        ...

    def fetch(self, token: str | None, speaker: Speaker, request: ReplyFetch) -> Admission:
        """A fetch of the reply to a question, judged as a report is, then served or waited
        for."""
        ...

    def acknowledge(
        self, token: str | None, speaker: Speaker, reply_id: str, request: ReplyAck
    ) -> Admission:
        """An acknowledgement of a reply, judged as a report is, then stored."""
        ...


class WorkerServing(Protocol):
    api: WorkerApi
    requests: Slots


class WorkerRequestHandler(JsonRequestHandler):
    """``/v2/worker/`` on the executor's worker socket."""

    authenticated = False
    failure_message = "The executor failed unexpectedly while handling the request."

    @property
    def api(self) -> WorkerApi:
        return cast(WorkerServing, self.server).api

    @property
    def speaker(self) -> Speaker:
        address = self.client_address
        if not isinstance(address, Speaker):
            raise RuntimeError("the worker server passes the speaker as the client address")
        return address

    def peer_text(self) -> str:
        address = self.client_address
        if isinstance(address, Speaker):
            credentials = address.credentials
            return f"pid {credentials.pid} uid {credentials.uid}"
        return super().peer_text()

    def route(self, request: Request) -> Reply:
        # R2 section 6.6: every request holds one of the socket's slots while it is in
        # progress, given back however it ends; one more than the limit is refused at once.
        slots = cast(WorkerServing, self.server).requests
        if not slots.take():
            raise refusal(
                ErrorCode.TOO_MANY_WAITERS,
                f"the worker socket is answering {slots.limit} requests, its limit; send "
                "this one again when one of them has ended",
            )
        try:
            return self._route(request)
        finally:
            slots.give()

    def _route(self, request: Request) -> Reply:
        if request.path == WORKER_WHOAMI_PATH:
            self.require_method(request, "GET")
            token = read_bearer(header_value(request.headers, "Authorization"))
            return Reply(200, dict(self.api.whoami(token, self.speaker)))
        if request.path == WORKER_EVENTS_PATH:
            self.require_method(request, "POST")
            try:
                report = ReportRequest.from_dict(request.json())
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"The report is invalid: {exc}."
                ) from None
            token = read_bearer(header_value(request.headers, "Authorization"))
            return answer(self.api.report(token, self.speaker, report), report.task_id)
        if request.path == WORKER_REPLIES_PATH:
            self.require_method(request, "GET")
            fetch = _fetch(request)
            token = read_bearer(header_value(request.headers, "Authorization"))
            return answer(self.api.fetch(token, self.speaker, fetch), fetch.task_id)
        segments = path_segments(request.path, WORKER_REPLIES_PATH + "/")
        if segments is not None and len(segments) == 2 and segments[1] == WORKER_ACK:
            self.require_method(request, "POST")
            reply_id = segments[0]
            if not is_task_id(reply_id):
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "The path needs a reply id.")
            try:
                ack = ReplyAck.from_dict(request.json())
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"The acknowledgement is invalid: {exc}."
                ) from None
            token = read_bearer(header_value(request.headers, "Authorization"))
            return answer(self.api.acknowledge(token, self.speaker, reply_id, ack), ack.task_id)
        raise self.unknown_route(request)


def _fetch(request: Request) -> ReplyFetch:
    """A fetch's query: ``task_id`` and ``question_event_id`` required, ``wait`` 0 to 25."""
    task_id = request.query_value("task_id")
    question = request.query_value("question_event_id")
    wait = request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)
    if task_id is None or question is None:
        raise RequestError(
            400, ErrorCode.INVALID_REQUEST, "A fetch names task_id and question_event_id."
        )
    try:
        return ReplyFetch(task_id, question, wait)
    except ValueError as exc:
        raise RequestError(
            400, ErrorCode.INVALID_REQUEST, f"The fetch is invalid: {exc}."
        ) from None


def answer(admission: Admission, task_id: str) -> Reply:
    """The reply for *admission*: its receipt, or its refusal as an error document."""
    if admission.receipt is not None:
        return Reply(admission.status, admission.receipt)
    if admission.code is None:
        raise RuntimeError("an admission without a receipt names no error code")
    headers = (BEARER_CHALLENGE,) if admission.status == 401 else ()
    raise RequestError(
        admission.status, admission.code, admission.message, task_id=task_id, headers=headers
    )


def refusal(code: ErrorCode, message: str) -> RequestError:
    """A ``whoami`` refusal with *code*'s own status (and the bearer challenge on ``401``)."""
    status = code.http_status
    if status is None:
        raise ValueError(f"{code} is not a code a server answers with")
    headers = (BEARER_CHALLENGE,) if status == 401 else ()
    return RequestError(status, code, message, headers=headers)


__all__ = [
    "BEARER_CHALLENGE",
    "Speaker",
    "WorkerApi",
    "WorkerRequestHandler",
    "WorkerServing",
    "answer",
    "refusal",
]
