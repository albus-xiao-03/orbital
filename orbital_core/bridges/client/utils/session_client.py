"""Helpers of SessionClient: the outcomes of tasks and requests, the mapping of verified ``/v2/``
replies, the capability check, the here-document delimiter and the brief's bytes with their
newline mode (plan R1a sections 7.2, 7.5; plan R2 section 6.7)."""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from orbital_core.bridges.client.retry_record import NewlineMode
from orbital_core.bridges.models.attestation import apply_heredoc_rule
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.task_record import TaskRecord
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.utils import SERVICE_NAME, decode_json_object

API_VERSION = 2
REQUIRED_CAPABILITIES = ("tasks.v1", "sessions.v1", "attestation.v1")
DELIMITER_PREFIX = "ORBITAL_BRIEF_"
UNVERIFIED_TEXT_MARKER = "Unverified response text: "
DELIMITER_HEX_DIGITS = 32
POST_RECORD_STATUSES = frozenset({200, 202})
GET_RECORD_STATUSES = frozenset({200})


@dataclass(frozen=True, slots=True)
class TaskOutcome:
    """What one ``delegate`` or ``task`` call established: the host's record of the task, or an
    error that never came from a record (a refusal, a transport failure, a reply that did not
    verify); *reason* refines a refusal where the host gave one."""

    task_id: str
    record: TaskRecord | None = None
    error: ErrorDetail | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if (self.record is None) == (self.error is None):
            raise ValueError("an outcome has a record or an error")

    @property
    def status(self) -> TaskStatus:
        if self.record is not None:
            return self.record.status
        return self._detail().code.category

    @property
    def settled(self) -> bool:
        """``True`` unless the task is (or may still be) running."""
        return self.status is not TaskStatus.RUNNING

    def to_dict(self) -> dict[str, Any]:
        """One NDJSON line: the record as the host sent it, or ``task_id``, ``status`` and
        ``error`` (and ``reason``)."""
        if self.record is not None:
            return self.record.to_dict()
        detail = self._detail()
        document: dict[str, Any] = {
            "task_id": self.task_id,
            "status": detail.code.category.value,
            "error": detail.to_dict(),
        }
        if self.reason is not None:
            document["reason"] = self.reason
        return document

    def _detail(self) -> ErrorDetail:
        if self.error is None:
            raise RuntimeError("an outcome without a record carries an error")
        return self.error

    @classmethod
    def failure(
        cls, task_id: str, code: ErrorCode, message: str, reason: str | None = None
    ) -> TaskOutcome:
        return cls(task_id, error=ErrorDetail(code, message), reason=reason)


@dataclass(frozen=True, slots=True)
class RequestOutcome:
    """What one ``propose`` call established: the host's account of the request (``{"request":
    ..., "decision": ...}``, the request without its brief), or an error that never came from
    one (a refusal, a transport failure, a reply that did not verify); *reason* refines a
    refusal where the host gave one."""

    request_id: str
    document: Mapping[str, Any] | None = None
    error: ErrorDetail | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if (self.document is None) == (self.error is None):
            raise ValueError("an outcome has a document or an error")

    @property
    def state(self) -> RequestState | None:
        """The request's state as the host reported it; ``None`` for an error."""
        if self.document is None:
            return None
        return RequestState(self.document["request"]["state"])

    @property
    def final(self) -> bool:
        """``True`` once nothing changes the request any more, or when no account of it was
        had."""
        state = self.state
        return state is None or state.is_final

    def to_dict(self) -> dict[str, Any]:
        """One NDJSON line: the host's account as it sent it, or ``request_id``, ``status`` and
        ``error`` (and ``reason``)."""
        if self.document is not None:
            return dict(self.document)
        if self.error is None:
            raise RuntimeError("an outcome without a document carries an error")
        document: dict[str, Any] = {
            "request_id": self.request_id,
            "status": self.error.code.category.value,
            "error": self.error.to_dict(),
        }
        if self.reason is not None:
            document["reason"] = self.reason
        return document

    @classmethod
    def failure(
        cls, request_id: str, code: ErrorCode, message: str, reason: str | None = None
    ) -> RequestOutcome:
        return cls(request_id, error=ErrorDetail(code, message), reason=reason)


def credential_rejection(detail: ErrorDetail, key_source: str) -> ErrorDetail:
    """R1's ``unverified_auth_rejection``, its key named as this client's: the coordinator
    credential, which may have been rotated or its engagement closed. The quoted reply stays
    as R1's transport labelled it, unverified."""
    _, marker, quoted = detail.message.partition(UNVERIFIED_TEXT_MARKER)
    text = quoted if marker else "(not quoted)"
    return ErrorDetail(
        detail.code,
        "Received HTTP 401 whose signature could not be verified with the local key, "
        f"{key_source}. The most likely cause is that the credential was rotated or its "
        "engagement closed; an intermediary may also have answered. The task's state is not "
        f"confirmed (it was most likely not accepted). {UNVERIFIED_TEXT_MARKER}{text}",
    )


def v2_error(status: int, body: bytes, task_id: str | None) -> tuple[ErrorDetail, str | None] | str:
    """The error of a **verified** 4xx/5xx ``/v2/`` reply with its ``reason``, or why the reply
    is not a valid error: its code must be one a server answers with, and a task id it names
    must be the one asked about."""
    if not 400 <= status <= 599:
        return f"The bridge answered with an unexpected HTTP status {status}."
    try:
        document = decode_json_object(body)
        if "error" not in document or "task_id" not in document:
            raise ValueError("the error body must have the keys error and task_id")
        detail = ErrorDetail.from_dict(document["error"])
    except ValueError as exc:
        return f"The bridge's HTTP {status} reply is not a valid error body ({exc})."
    named = document["task_id"]
    if named is not None and (not isinstance(named, str) or (task_id and named != task_id)):
        return f"The bridge's HTTP {status} reply names another task ({named!r})."
    if detail.code.http_status is None:
        return f"The bridge's HTTP {status} reply carries the client-only code {detail.code.value}."
    reason = document.get("reason")
    return detail, reason if isinstance(reason, str) else None


def record_outcome(
    task_id: str, status: int, body: bytes, record_statuses: frozenset[int]
) -> TaskOutcome:
    """Map a **verified** reply to the outcome for *task_id*."""
    if status in record_statuses:
        try:
            record = TaskRecord.from_dict(decode_json_object(body), strict=False)
        except ValueError as exc:
            return TaskOutcome.failure(
                task_id,
                ErrorCode.INVALID_RESPONSE,
                f"The bridge's HTTP {status} reply is not a valid task record ({exc}).",
            )
        if record.task_id != task_id:
            return TaskOutcome.failure(
                task_id,
                ErrorCode.INVALID_RESPONSE,
                f"The bridge's reply carries task id {record.task_id} instead of {task_id}.",
            )
        return TaskOutcome(task_id, record=record)
    found = v2_error(status, body, task_id)
    if isinstance(found, str):
        return TaskOutcome.failure(task_id, ErrorCode.INVALID_RESPONSE, found)
    detail, reason = found
    return TaskOutcome(task_id, error=detail, reason=reason)


def request_outcome(
    request_id: str, status: int, body: bytes, record_statuses: frozenset[int]
) -> RequestOutcome:
    """Map a **verified** reply to the outcome for *request_id*."""
    if status in record_statuses:
        try:
            document = decode_json_object(body)
            request = document.get("request")
            if not isinstance(request, Mapping):
                raise ValueError("it has no request")
            state = request.get("state")
            if not isinstance(state, str):
                raise ValueError("its request has no state")
            RequestState(state)
            decision = document.get("decision")
            if decision is not None and not isinstance(decision, Mapping):
                raise ValueError("its decision is not an object")
        except ValueError as exc:
            return RequestOutcome.failure(
                request_id,
                ErrorCode.INVALID_RESPONSE,
                f"The bridge's HTTP {status} reply is not a valid request document ({exc}).",
            )
        if request.get("request_id") != request_id:
            return RequestOutcome.failure(
                request_id,
                ErrorCode.INVALID_RESPONSE,
                f"The bridge's reply carries request id {request.get('request_id')} instead of "
                f"{request_id}.",
            )
        return RequestOutcome(request_id, document=document)
    found = v2_error(status, body, None)
    if isinstance(found, str):
        return RequestOutcome.failure(request_id, ErrorCode.INVALID_RESPONSE, found)
    detail, reason = found
    return RequestOutcome(request_id, error=detail, reason=reason)


def read_document(status: int, body: bytes) -> dict[str, Any] | ErrorDetail:
    """A **verified** read's JSON object, or its error."""
    if status == 200:
        try:
            return decode_json_object(body)
        except ValueError as exc:
            return ErrorDetail(ErrorCode.INVALID_RESPONSE, f"Invalid reply ({exc}).")
    found = v2_error(status, body, None)
    if isinstance(found, str):
        return ErrorDetail(ErrorCode.INVALID_RESPONSE, found)
    return found[0]


def capability_problem(status: int, body: bytes, url: str) -> ErrorDetail | None:
    """``None`` when the bridge offers the continuity-aware API this client needs; otherwise
    ``capability_missing`` (an R1 server answers ``/v2/`` with a verified 404) or the error."""
    if status == 404:
        return ErrorDetail(
            ErrorCode.CAPABILITY_MISSING,
            f"The bridge at {url} does not offer the continuity-aware API (/v2/); it is an R1 "
            "server. Nothing was sent.",
        )
    document = read_document(status, body)
    if isinstance(document, ErrorDetail):
        return document
    capabilities = document.get("capabilities")
    if (
        document.get("service") != SERVICE_NAME
        or document.get("api") != API_VERSION
        or not isinstance(capabilities, list)
    ):
        return ErrorDetail(
            ErrorCode.CAPABILITY_MISSING,
            f"The bridge at {url} does not describe API {API_VERSION}. Nothing was sent.",
        )
    missing = [name for name in REQUIRED_CAPABILITIES if name not in capabilities]
    if missing:
        return ErrorDetail(
            ErrorCode.CAPABILITY_MISSING,
            f"The bridge at {url} lacks {', '.join(missing)}. Nothing was sent.",
        )
    return None


def new_delimiter() -> str:
    """A fresh here-document delimiter: ``ORBITAL_BRIEF_`` and 32 random hex digits."""
    return DELIMITER_PREFIX + secrets.token_hex(DELIMITER_HEX_DIGITS // 2)


def brief_bytes(data: bytes, *, heredoc: bool) -> bytes:
    """The brief's bytes as read, after the ``--heredoc`` rule when it is given."""
    return brief_ending(data, heredoc=heredoc)[0]


def brief_ending(data: bytes, *, heredoc: bool) -> tuple[bytes, NewlineMode]:
    """The brief's bytes as :func:`brief_bytes` gives them, and how their ending was treated:
    ``exact`` without ``--heredoc``; with it, ``heredoc_removed`` when the rule removed the one
    newline a here-document adds, else ``heredoc_none`` (a brief with no final newline is sent
    with none). The mode is what the rule did, so the two cannot disagree."""
    if not heredoc:
        return data, NewlineMode.EXACT
    body = apply_heredoc_rule(data)
    if len(body) == len(data):
        return body, NewlineMode.HEREDOC_NONE
    return body, NewlineMode.HEREDOC_REMOVED


def selection_fields(snapshot: Mapping[str, Any]) -> tuple[str | None, int | None]:
    """The selected session and its revision from a ``/v2/selection`` document."""
    selection = snapshot.get("selection")
    if not isinstance(selection, Mapping):
        return None, None
    session = selection.get("claude_session_id")
    revision = selection.get("revision")
    return (
        session if isinstance(session, str) else None,
        revision if isinstance(revision, int) and not isinstance(revision, bool) else None,
    )
