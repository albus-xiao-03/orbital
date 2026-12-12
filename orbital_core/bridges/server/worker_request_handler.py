"""The worker socket's routes (R2 sections 6.4, 7.3).

Phase 4 serves two routes:

- ``GET /v2/worker/whoami``: the capability's task and time left (task id, Claude session,
  selection revision, effective deadline, seconds left, the window's state);
- ``POST /v2/worker/events``: one report, ``{"task_id", "event_id", "kind", "payload"}``
  (exact keys), answered ``202 {"event_id", "received": true, "executor_seq"}``, or ``200``
  with the stored receipt for an identical retry.

The reply routes are Phase 5's; until then they answer as any unknown path does.

Nothing is signed or verified at the HTTP layer (:attr:`JsonRequestHandler.authenticated` is
false). Who may speak is decided in three steps: the server closes connections of any other
user before reading a byte, each request carries the capability as its bearer token, and the
speaker is the record the accepting thread made of the connecting process (:class:`Speaker`).
That record is matched against the anchors later, on the handler's own thread.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

from orbital_core.bridges.auth.utils import header_value
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.task_event import WORKER_EVENTS_PATH, WORKER_WHOAMI_PATH
from orbital_core.bridges.reports.capability_registry import Admission, ReportRequest
from orbital_core.bridges.reports.peer_attribution import Ancestry, PeerCredentials
from orbital_core.bridges.reports.utils import read_bearer
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)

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


class WorkerServing(Protocol):
    api: WorkerApi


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
        raise self.unknown_route(request)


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
