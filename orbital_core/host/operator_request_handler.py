"""The operator interface's routes on the host's Unix socket (R1a section 7.3).

Nothing here is signed with a shared key: the socket's mode and the peer's user id are the
access, and your decisions carry your own SSH signatures, which the authority verifies. R2 adds
the skill installations' read and the enrolment of an external worker installation, a task's
events (the gateway's read, for you) and, with the executor link, each task's reporting stream
(R2 section 7.1), and a reply's receipt, the gateway's read, which may wait up to 25 s (R2
sections 6.3 and 7.1).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import (
    DEFAULT_PAGE_EVENTS,
    MAX_PAGE_EVENTS,
    MAX_WAIT_SECONDS,
    TASK_EVENTS,
)
from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.reply_receipt import TASK_REPLIES
from orbital_core.bridges.models.utils import is_task_id, is_uuid, parse_time
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import (
    ABORT,
    CAPABILITIES_PATH,
    CREDENTIAL_ROTATE_PATH,
    DECISION_DOCUMENTS_PATH,
    DECISIONS_PATH,
    EXTENSION_DOCUMENT_PATH,
    HOLDS_PATH,
    MAX_SIGNATURE_BYTES,
    OPERATOR_EXECUTOR_PATH,
    OPERATOR_LAUNCHER_PATH,
    OPERATOR_RELAY_PATH,
    OPERATOR_REQUESTS_PATH,
    OPERATOR_TRANSITIONS_PATH,
    SELECTION_PATH,
    SESSIONS_PATH,
    SKILL_ENROLLMENTS_PATH,
    SKILL_INSTALLATIONS_PATH,
    TIMELINE_PATH,
    TRANSITIONS_PATH,
    V2_TASKS_PATH,
    decode_base64,
    path_segments,
)
from orbital_core.host.authority_store import StorageUnavailableError
from orbital_core.host.decision_verifier import MAX_DOCUMENT_BYTES
from orbital_core.host.session_authority import SessionAuthority
from orbital_core.host.utils import AuthorityError, storage_refusal, unix_peer_uid

if TYPE_CHECKING:
    from orbital_core.host.operator_server import OperatorServer

MAX_PAGE = 500
# The task routes this socket adds (section 6.6): the deadline as the host shows it, and an
# independent instrument's evidence of an effect after it.
TASK_DEADLINE = "deadline"
TASK_INSTRUMENT_EVIDENCE = "instrument-evidence"


class OperatorRequestHandler(JsonRequestHandler):
    """Routes of the operator socket."""

    authenticated = False
    failure_message = "The host service failed unexpectedly while handling the request."

    @property
    def authority(self) -> SessionAuthority:
        return cast("OperatorServer", self.server).authority

    def admit(self, request: Request) -> None:
        uid = unix_peer_uid(self.connection)
        if uid != os.geteuid():
            raise RequestError(
                403, ErrorCode.UNAUTHORIZED, "This socket answers only the user who runs the host."
            )

    def route(self, request: Request) -> Reply:
        try:
            return self._route(request)
        except AuthorityError as exc:
            raise RequestError.of(
                exc.code, exc.message, task_id=exc.task_id, extra=exc.extra()
            ) from None
        except StorageUnavailableError as exc:
            refused = storage_refusal(exc)
            raise RequestError.of(refused.code, refused.message) from None

    def _route(self, request: Request) -> Reply:
        path = request.path
        authority = self.authority
        reads: dict[str, Callable[[], dict[str, Any]]] = {
            CAPABILITIES_PATH: authority.capabilities,
            SELECTION_PATH: lambda: authority.snapshot().to_dict(),
            SESSIONS_PATH: authority.sessions_document,
            HOLDS_PATH: authority.holds_document,
            OPERATOR_EXECUTOR_PATH: lambda: authority.executor_document(),
            SKILL_INSTALLATIONS_PATH: authority.operator_skills_document,
        }
        if path in reads:
            self.require_method(request, "GET")
            return Reply(200, reads[path]())
        if path == OPERATOR_LAUNCHER_PATH:
            self.require_method(request, "GET")
            return Reply(200, self._launcher(request))
        if path == OPERATOR_RELAY_PATH:
            self.require_method(request, "GET")
            return Reply(200, self._relay(request))
        if path == TRANSITIONS_PATH:
            self.require_method(request, "GET")
            after = request.query_int("after", 0, minimum=0, maximum=2**53)
            limit = request.query_int("limit", 100, minimum=1, maximum=MAX_PAGE)
            return Reply(200, authority.transitions_document(after, limit))
        if path == TIMELINE_PATH:
            self.require_method(request, "GET")
            after = request.query_int("after", 0, minimum=0, maximum=2**53)
            limit = request.query_int("limit", 100, minimum=1, maximum=MAX_PAGE)
            return Reply(200, authority.timeline_document(after, limit))
        if path == OPERATOR_REQUESTS_PATH:
            self.require_method(request, "GET")
            limit = request.query_int("limit", 100, minimum=1, maximum=MAX_PAGE)
            return Reply(200, authority.requests_document(request.query_value("state"), limit))
        if path == EXTENSION_DOCUMENT_PATH:
            self.require_method(request, "GET")
            task = request.query_value("task")
            if not is_task_id(task) or task is None:
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "task must be a task id.")
            order = {
                name: request.query_value(name)
                for name in ("to", "decision_id", "decided_by", "approval_expires")
            }
            return Reply(200, authority.extension_document(task, order))
        if path == DECISION_DOCUMENTS_PATH:
            self.require_method(request, "POST")
            return Reply(200, authority.issue_document(request.json()))
        if path == DECISIONS_PATH:
            self.require_method(request, "POST")
            raw, signature = _signed(request)
            return Reply(200, authority.apply_decision(raw, signature))
        if path == SKILL_ENROLLMENTS_PATH:
            # 200 as every route of the operator socket; "created" tells a new registration
            # from an identical one.
            self.require_method(request, "POST")
            answer, created = authority.enroll_worker_skill(request.json())
            return Reply(200, {**answer, "created": created})
        if path == CREDENTIAL_ROTATE_PATH:
            self.require_method(request, "POST")
            raw, signature = _signed(request)
            return Reply(
                200,
                authority.apply_decision(raw, signature, only=DecisionOperation.CREDENTIAL_ROTATE),
            )
        return self._route_by_id(request)

    def _events(self, request: Request, task_id: str) -> dict[str, Any]:
        """R2 section 7.1: a page of the task's events after ``after``, waiting up to ``wait``
        seconds for an actionable event, a full page or the settled task's reports."""
        return self.authority.events_document(
            task_id,
            after=request.query_int("after", 0, minimum=0, maximum=2**53),
            limit=request.query_int(
                "limit", DEFAULT_PAGE_EVENTS, minimum=1, maximum=MAX_PAGE_EVENTS
            ),
            wait=request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS),
        )

    def _route_by_id(self, request: Request) -> Reply:
        path = request.path
        authority = self.authority
        task = path_segments(path, V2_TASKS_PATH + "/")
        if task is not None and len(task) == 1:
            self.require_method(request, "GET")
            return Reply(200, authority.task_document(_id(task[0], "task")))
        if task is not None and len(task) == 2 and task[1] == TASK_EVENTS:
            self.require_method(request, "GET")
            return Reply(200, self._events(request, _id(task[0], "task")))
        if task is not None and len(task) == 2 and task[1] == TASK_DEADLINE:
            self.require_method(request, "GET")
            return Reply(200, authority.deadline_document(_id(task[0], "task")))
        if task is not None and len(task) == 2 and task[1] == TASK_INSTRUMENT_EVIDENCE:
            self.require_method(request, "POST")
            return Reply(200, authority.instrument_evidence(_id(task[0], "task"), request.json()))
        if task is not None and len(task) == 3 and task[1] == TASK_REPLIES:
            self.require_method(request, "GET")
            wait = request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)
            return Reply(
                200,
                authority.reply_document(_id(task[0], "task"), _id(task[2], "reply"), wait=wait),
            )
        found = path_segments(path, OPERATOR_REQUESTS_PATH + "/")
        if found is not None and len(found) == 1:
            self.require_method(request, "GET")
            return Reply(200, authority.request_document(_id(found[0], "request")))
        found = path_segments(path, DECISION_DOCUMENTS_PATH + "/")
        if found is not None and len(found) == 1:
            self.require_method(request, "GET")
            request_id = _id(found[0], "request")
            return Reply(200, authority.answer_document(request_id, _answer_order(request)))
        found = path_segments(path, OPERATOR_TRANSITIONS_PATH + "/")
        if found is not None and len(found) == 1:
            self.require_method(request, "GET")
            return Reply(200, authority.transition_document(_id(found[0], "transition")))
        if found is not None and len(found) == 2 and found[1] == ABORT:
            self.require_method(request, "POST")
            return Reply(200, authority.abort_transition(_id(found[0], "transition")))
        raise self.unknown_route(request)

    def _launcher(self, request: Request) -> dict[str, Any]:
        """The launcher link and the launcher's record, filtered by ``dispatch``,
        ``transition``, ``since``, ``after`` and ``limit``."""
        since = request.query_value("since")
        if since is not None:
            try:
                parse_time(since, "since")
            except ValueError as exc:
                raise RequestError(400, ErrorCode.INVALID_REQUEST, f"{exc}.") from None
        after = request.query_int("after", 0, minimum=0, maximum=2**53)
        limit = request.query_int("limit", 100, minimum=1, maximum=MAX_PAGE)
        dispatch_id = _optional_id(request, "dispatch")
        transition_id = _optional_id(request, "transition")
        document = self.authority.link_document("launcher")
        try:
            document["record"] = self.authority.launcher_record(
                after=after,
                limit=limit,
                dispatch_id=dispatch_id,
                transition_id=transition_id,
                since=since,
            )
        except AuthorityError as exc:
            document["record"] = None
            document["record_error"] = exc.message
        return document

    def _relay(self, request: Request) -> dict[str, Any]:
        document = self.authority.link_document("relay")
        try:
            document["attestations"] = self.authority.relay_attestations(
                _optional_id(request, "thread")
            )
        except AuthorityError as exc:
            document["attestations"] = None
            document["attestations_error"] = exc.message
        return document


def _optional_id(request: Request, name: str) -> str | None:
    value = request.query_value(name)
    if value is not None and not is_uuid(value):
        raise RequestError(400, ErrorCode.INVALID_REQUEST, f"{name} must be an id.")
    return value


def _answer_order(request: Request) -> dict[str, Any]:
    """The query of ``GET /v2/operator/decision-documents/<request id>``: ``decision_id``,
    ``decided_by``, ``verdict`` (``approve`` by default, or ``deny``), ``cutoff`` or
    ``cutoff_in_seconds``, ``approval_expires``, and ``instructions``, repeated for each source
    you include (``all`` for every one)."""
    order: dict[str, Any] = {
        name: request.query_value(name)
        for name in ("decision_id", "decided_by", "verdict", "cutoff", "approval_expires")
    }
    if request.query_value("cutoff_in_seconds") is not None:
        order["cutoff_in_seconds"] = request.query_int(
            "cutoff_in_seconds", 0, minimum=0, maximum=2**31
        )
    instructions = request.query_values("instructions")
    if instructions == ("all",):
        order["instructions"] = "all"
    elif instructions:
        order["instructions"] = list(instructions)
    return order


def _id(value: str, what: str) -> str:
    if not is_uuid(value):
        raise RequestError(
            400, ErrorCode.INVALID_REQUEST, f"The {what} id in the path is not a canonical UUID."
        )
    return value


def _signed(request: Request) -> tuple[bytes, str]:
    """``{"document": "<base64>", "signature": "<armored SSH signature>"}``."""
    body = request.json()
    signature = body.get("signature")
    try:
        raw = decode_base64(body.get("document"), "document", limit=MAX_DOCUMENT_BYTES)
    except ValueError as exc:
        raise RequestError(400, ErrorCode.INVALID_REQUEST, f"{exc}.") from None
    if (
        not isinstance(signature, str)
        or not signature
        or len(signature.encode("utf-8")) > MAX_SIGNATURE_BYTES
    ):
        raise RequestError(
            400, ErrorCode.INVALID_REQUEST, "signature must be an armored SSH signature."
        )
    return raw, signature
