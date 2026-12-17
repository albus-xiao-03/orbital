"""Answers to Codex server requests, through the structured path only (plan R3 6.10, 7.2).

An answer reaches the relay from the composer or the Codex pane's overlay (through the host
from Phase 1 on; from ``orbital-codex probe`` in F-C), bound to one occurrence on the board.
Under the board's lock, so that no arrival can change the board meanwhile, the guard takes it
once per request id: a retry with the same id and payload returns the recorded outcome, and one
with another payload is refused (``request_id_conflict``). Then it:

1. refuses, recording nothing, an answer to an occurrence the relay never saw
   (``request_not_found``);
2. records as ``not_applied`` (``stale_request``) an answer to an occurrence no longer
   pending, whatever its form;
3. refuses, recording nothing, what cannot answer the pending occurrence: a request the relay
   does not answer (``decision_unsupported``), an answer not of the form its method takes
   (``decision_invalid``), or an occurrence the store could not record, since its answer could
   not be recorded first either (``storage_unavailable``);
4. records as ``not_applied`` an answer that names something else or comes too late: an
   occurrence that is not the request id, thread, turn, item and digest the answer names
   (``stale_request``); for an overlay answer, a pending set no longer the version it was shown
   with (``stale_pending``); a request answered already, on a twin too, since the first answer
   wins (``stale_request``);
5. records the command and the answer, with its controller, in one transaction (intent first);
6. sends it on the connection its occurrence was seen on, on that incarnation only, and
   records the outcome: ``applied`` once sent; ``not_applied`` (``stale_request``) if that
   connection had ended, nothing sent; ``application_unknown`` if sending failed part-way.

After a restart, :meth:`ApprovalGuard.reconcile` settles the answers a crash left
``intended``: ``applied`` if the ledger shows it sent; otherwise from ``thread/read`` where an
approval's item tells the decision (declined, or run), and ``application_unknown`` ("delivery
unknown") where it cannot.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import is_uuid, utc_now
from orbital_core.codex.app_server_link import (
    AppServerLinkError,
    RequestId,
    StaleConnectionError,
    canonical_digest,
    is_request_id,
    request_id_text,
)
from orbital_core.codex.relay_store import (
    AnswerRecord,
    CommandRecord,
    OccurrenceRecord,
    RecordExistsError,
    RelayStore,
    RelayStoreError,
)
from orbital_core.codex.server_request_board import PendingRequest, ServerRequestBoard

LOG = logging.getLogger(__name__)

ANSWER_ACTION = "answer"
# A command's states at the relay (relay_store.CommandRecord)
INTENDED = "intended"
APPLIED = "applied"
NOT_APPLIED = "not_applied"
APPLICATION_UNKNOWN = "application_unknown"

MAX_TEXT = 256
DIGEST = re.compile(r"[0-9a-f]{64}")

_APPROVAL_DECISIONS = frozenset({"accept", "acceptForSession", "decline", "cancel"})
_REVIEW_DECISIONS = frozenset(
    {"approved", "approved_for_session", "approved_mcp_policy_amendment", "timed_out", "abort"}
)
_REVIEW_OBJECTS = frozenset({"approved_execpolicy_amendment", "network_policy_amendment", "denied"})
# Methods answered {"decision": ...}: the strings, and the one-key objects, Codex 0.172.0 takes
_DECISIONS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "item/commandExecution/requestApproval": (
        _APPROVAL_DECISIONS,
        frozenset({"acceptWithExecpolicyAmendment", "applyNetworkPolicyAmendment"}),
    ),
    "item/fileChange/requestApproval": (_APPROVAL_DECISIONS, frozenset()),
    "applyPatchApproval": (_REVIEW_DECISIONS, _REVIEW_OBJECTS),
    "execCommandApproval": (_REVIEW_DECISIONS, _REVIEW_OBJECTS),
}
# What thread/read's item shows after each decision (reconciliation, v2 approvals only)
_RAN = frozenset({"accept", "acceptForSession", "acceptWithExecpolicyAmendment"})
_NOT_RUN = frozenset({"decline", "cancel"})
_RECONCILABLE = frozenset(
    {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}
)


class AnswerChannel(Protocol):
    """A connection an answer can go out on: the relay's link, or the TUI proxy's upstream."""

    def respond(
        self,
        incarnation: str,
        request_id: RequestId,
        *,
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> None: ...


class AnswerRefusedError(Exception):
    """The answer was refused before anything was recorded (*code*)."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def check_result(method: str, result: object) -> str | None:
    """Why *result* is not an answer of the form *method* takes (Codex 0.172.0's schema), or
    ``None`` when it is."""
    if not isinstance(result, dict):
        return "an answer is a JSON object"
    if method in _DECISIONS:
        strings, objects = _DECISIONS[method]
        decision = result.get("decision")
        if set(result) != {"decision"}:
            return 'an answer to this request is {"decision": ...}'
        if isinstance(decision, str) and decision in strings:
            return None
        if isinstance(decision, dict) and len(decision) == 1:
            ((name, value),) = decision.items()
            if name in objects and isinstance(value, dict):
                return None
        return f"not a decision {method} takes"
    if method == "item/permissions/requestApproval":
        if not isinstance(result.get("permissions"), dict):
            return "permissions must be an object"
        if set(result) - {"permissions", "scope", "strictAutoReview"}:
            return "an answer to a permissions request has permissions, scope, strictAutoReview"
        if result.get("scope", "turn") not in ("turn", "session"):
            return "scope is turn or session"
        if result.get("strictAutoReview") not in (None, True, False):
            return "strictAutoReview is true, false or null"
        return None
    if method == "item/tool/requestUserInput":
        answers = result.get("answers")
        if set(result) != {"answers"} or not isinstance(answers, dict):
            return 'an answer to an input request is {"answers": {...}}'
        for value in answers.values():
            given = value.get("answers") if isinstance(value, dict) else None
            if (
                not isinstance(value, dict)
                or set(value) != {"answers"}
                or not isinstance(given, list)
                or not all(isinstance(item, str) for item in given)
            ):
                return 'each answer is {"answers": [text, ...]}'
        return None
    if method == "mcpServer/elicitation/request":
        if result.get("action") not in ("accept", "decline", "cancel"):
            return "action is accept, decline or cancel"
        if set(result) - {"action", "content", "_meta"}:
            return "an answer to an elicitation has action, content, _meta"
        return None
    return f"the relay does not answer {method}"


def decision_of(method: str, result: Mapping[str, Any]) -> str | None:
    """The kind of decision an answer carries (``accept``, ``decline``, … or an object's key),
    which the ledger keeps; ``None`` for answers that are input, which may be secret."""
    if method in _DECISIONS:
        decision = result.get("decision")
        if isinstance(decision, str):
            return decision
        if isinstance(decision, dict) and len(decision) == 1:
            return str(next(iter(decision)))
        return None
    if method == "mcpServer/elicitation/request":
        action = result.get("action")
        return action if isinstance(action, str) else None
    return None


def _optional_text(body: Mapping[str, Any], name: str) -> str | None:
    value = body.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
        raise AnswerRefusedError(ErrorCode.INVALID_REQUEST, f"{name} must be text or null")
    return value


@dataclass(frozen=True, slots=True)
class Answer:
    """An answer bound to one occurrence (R3 7.2): *request_id* is the command's, chosen by the
    app; *rpc_request_id* the server request's id as the app was shown it; *pending_version*
    the pending set's version an overlay answer was shown with."""

    request_id: str
    occurrence_id: str
    rpc_request_id: RequestId
    codex_thread_id: str | None
    turn_id: str | None
    item_id: str | None
    params_digest: str
    result: Mapping[str, Any]
    controller: str
    pending_version: int | None = None

    @property
    def payload_digest(self) -> str:
        """What a retry of the command must repeat: everything but its request id."""
        return canonical_digest(
            {
                "occurrence_id": self.occurrence_id,
                "rpc_request_id": self.rpc_request_id,
                "codex_thread_id": self.codex_thread_id,
                "turn_id": self.turn_id,
                "item_id": self.item_id,
                "params_digest": self.params_digest,
                "result": dict(self.result),
                "controller": self.controller,
                "pending_version": self.pending_version,
            }
        )

    @classmethod
    def from_body(cls, body: Mapping[str, Any]) -> Answer:
        """An answer from its JSON body; raises :class:`AnswerRefusedError`
        (``invalid_request``)."""
        request_id = body.get("request_id")
        if not is_uuid(request_id):
            raise AnswerRefusedError(
                ErrorCode.INVALID_REQUEST, "request_id must be a canonical UUID"
            )
        occurrence_id = body.get("occurrence_id")
        if not isinstance(occurrence_id, str) or not occurrence_id or len(occurrence_id) > MAX_TEXT:
            raise AnswerRefusedError(
                ErrorCode.INVALID_REQUEST, "occurrence_id must name an occurrence"
            )
        rpc_request_id = body.get("rpc_request_id")
        if not is_request_id(rpc_request_id):
            raise AnswerRefusedError(ErrorCode.INVALID_REQUEST, "rpc_request_id must be an id")
        params_digest = body.get("params_digest")
        if not isinstance(params_digest, str) or not DIGEST.fullmatch(params_digest):
            raise AnswerRefusedError(ErrorCode.INVALID_REQUEST, "params_digest must be a SHA-256")
        result = body.get("result")
        if not isinstance(result, dict):
            raise AnswerRefusedError(ErrorCode.INVALID_REQUEST, "result must be a JSON object")
        controller = body.get("controller")
        if not isinstance(controller, str) or not controller.strip() or len(controller) > MAX_TEXT:
            raise AnswerRefusedError(ErrorCode.INVALID_REQUEST, "controller must name who answered")
        version = body.get("pending_version")
        if version is not None and (
            not isinstance(version, int) or isinstance(version, bool) or version < 0
        ):
            raise AnswerRefusedError(ErrorCode.INVALID_REQUEST, "pending_version must be a version")
        return cls(
            request_id=str(request_id),
            occurrence_id=occurrence_id,
            rpc_request_id=rpc_request_id,
            codex_thread_id=_optional_text(body, "codex_thread_id"),
            turn_id=_optional_text(body, "turn_id"),
            item_id=_optional_text(body, "item_id"),
            params_digest=params_digest,
            result=result,
            controller=controller,
            pending_version=version,
        )


class ApprovalGuard:
    """Applies answers once, bound at acceptance; *channels* maps a connection kind
    (``relay``, ``tui``) to where its answers go out."""

    def __init__(
        self,
        store: RelayStore,
        board: ServerRequestBoard,
        channels: Mapping[str, AnswerChannel],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._board = board
        self._channels = channels
        self._clock = clock

    def answer(self, answer: Answer) -> CommandRecord:
        """Apply *answer* once; the command's record (raises :class:`AnswerRefusedError`)."""
        with self._board.lock:
            existing = self._command(answer.request_id)
            if existing is not None:
                if (
                    existing.action != ANSWER_ACTION
                    or existing.payload_digest != answer.payload_digest
                ):
                    raise AnswerRefusedError(
                        ErrorCode.REQUEST_ID_CONFLICT,
                        "this request id was used before for another command",
                    )
                return existing
            pending = self._board.pending(answer.occurrence_id)
            if pending is None:
                record = self._occurrence(answer.occurrence_id)
                if record is None:
                    raise AnswerRefusedError(
                        ErrorCode.REQUEST_NOT_FOUND, "the relay has seen no such server request"
                    )
                return self._not_applied(answer, ErrorCode.STALE_REQUEST, f"it is {record.state}")
            method = pending.request.method
            if not pending.answerable:
                raise AnswerRefusedError(
                    ErrorCode.DECISION_UNSUPPORTED, f"the relay does not answer {method}"
                )
            problem = check_result(method, answer.result)
            if problem is not None:
                raise AnswerRefusedError(ErrorCode.DECISION_INVALID, problem)
            if not pending.recorded:
                raise AnswerRefusedError(
                    ErrorCode.STORAGE_UNAVAILABLE,
                    "the relay could not record this request, so it takes no answer to it",
                )
            if not _bound(answer, pending):
                return self._not_applied(answer, ErrorCode.STALE_REQUEST, "another request")
            if answer.pending_version is not None and answer.pending_version != self._board.version:
                return self._not_applied(answer, ErrorCode.STALE_PENDING, "the set changed")
            if pending.answered_elsewhere_by is not None or self._answered(pending):
                return self._not_applied(answer, ErrorCode.STALE_REQUEST, "answered first")
            now = self._clock()
            ledger = AnswerRecord(
                request_id=answer.request_id,
                occurrence_id=answer.occurrence_id,
                controller=answer.controller,
                answer_digest=canonical_digest(dict(answer.result)),
                decision=decision_of(method, answer.result),
                recorded_at=now,
                sent_at=None,
            )
            try:
                with self._store.transaction():
                    self._store.insert_command(
                        answer.request_id, ANSWER_ACTION, answer.payload_digest, now
                    )
                    self._store.insert_answer(ledger)
            except RecordExistsError:
                return self._not_applied(answer, ErrorCode.STALE_REQUEST, "answered first")
            except RelayStoreError as exc:
                raise AnswerRefusedError(
                    ErrorCode.STORAGE_UNAVAILABLE, f"the relay cannot record the answer ({exc})"
                ) from None
            return self._send(answer, pending)

    def reconcile(
        self, thread_document: Mapping[str, Any] | None, request_ids: Iterable[str]
    ) -> list[CommandRecord]:
        """Settle the answers among *request_ids* still ``intended`` (R3 6.10), from the
        ledger and from *thread_document* (``thread/read`` with its turns); the settled
        commands. *request_ids* are what an earlier life left, read at the relay's start
        before ``/r1/`` serves."""
        settled: list[CommandRecord] = []
        with self._board.lock:
            for request_id in request_ids:
                command = self._store.command(request_id)
                if command is None or command.state != INTENDED or command.action != ANSWER_ACTION:
                    continue
                ledger = self._store.answer(request_id=command.request_id)
                occurrence = None if ledger is None else self._occurrence(ledger.occurrence_id)
                state, reason = _reconciled(ledger, occurrence, thread_document)
                result = None if occurrence is None else {"occurrence_id": occurrence.occurrence_id}
                self._store.settle_command(
                    command.request_id, state, self._clock(), reason=reason, result=result
                )
                found = self._command(command.request_id)
                if found is not None:
                    settled.append(found)
                LOG.info("answer %s reconciled: %s", command.request_id, state)
        return settled

    def command(self, request_id: str) -> CommandRecord | None:
        """The outcome recorded for *request_id* (an outcome query)."""
        return self._command(request_id)

    # --- internals -------------------------------------------------------------------------

    def _send(self, answer: Answer, pending: PendingRequest) -> CommandRecord:
        r = pending.request
        channel = self._channels.get(r.connection)
        try:
            if channel is None:
                raise StaleConnectionError(f"the relay holds no {r.connection} connection")
            channel.respond(r.incarnation, r.request_id, result=answer.result)
        except StaleConnectionError:
            return self._settle(answer.request_id, NOT_APPLIED, ErrorCode.STALE_REQUEST.value)
        except (AppServerLinkError, OSError) as exc:
            LOG.warning("answer %s may or may not have left: %s", answer.request_id, exc)
            return self._settle(answer.request_id, APPLICATION_UNKNOWN, None)
        try:
            self._store.mark_answer_sent(answer.request_id, self._clock())
        except RelayStoreError:
            LOG.exception("answer %s was sent; recording that failed", answer.request_id)
        self._board.answered(pending)
        LOG.info("answer %s sent on %s", answer.request_id, r.occurrence_id)
        return self._settle(
            answer.request_id,
            APPLIED,
            None,
            {
                "occurrence_id": r.occurrence_id,
                "connection": r.connection,
                "connection_incarnation": r.incarnation,
            },
        )

    def _not_applied(self, answer: Answer, code: ErrorCode, why: str) -> CommandRecord:
        now = self._clock()
        try:
            with self._store.transaction():
                self._store.insert_command(
                    answer.request_id, ANSWER_ACTION, answer.payload_digest, now
                )
                self._store.settle_command(
                    answer.request_id,
                    NOT_APPLIED,
                    now,
                    reason=code.value,
                    result={"occurrence_id": answer.occurrence_id},
                )
        except RecordExistsError:
            pass  # recorded meanwhile: return what is recorded
        except RelayStoreError as exc:
            raise AnswerRefusedError(
                ErrorCode.STORAGE_UNAVAILABLE, f"the relay cannot record the outcome ({exc})"
            ) from None
        LOG.info("answer %s not applied: %s (%s)", answer.request_id, code.value, why)
        return self._recorded(answer.request_id)

    def _settle(
        self,
        request_id: str,
        state: str,
        reason: str | None,
        result: dict[str, Any] | None = None,
    ) -> CommandRecord:
        try:
            self._store.settle_command(
                request_id, state, self._clock(), reason=reason, result=result
            )
        except RelayStoreError:
            LOG.exception("cannot record the outcome of answer %s (%s)", request_id, state)
        return self._recorded(request_id)

    def _recorded(self, request_id: str) -> CommandRecord:
        found = self._command(request_id)
        if found is None:
            raise AnswerRefusedError(
                ErrorCode.STORAGE_UNAVAILABLE, "the relay cannot read the command it recorded"
            )
        return found

    def _answered(self, pending: PendingRequest) -> bool:
        try:
            return self._store.answer(occurrence_id=pending.occurrence_id) is not None
        except RelayStoreError:
            return True  # unknown: never risk a second answer

    def _command(self, request_id: str) -> CommandRecord | None:
        try:
            return self._store.command(request_id)
        except RelayStoreError as exc:
            raise AnswerRefusedError(
                ErrorCode.STORAGE_UNAVAILABLE, f"the relay cannot read its store ({exc})"
            ) from None

    def _occurrence(self, occurrence_id: str) -> OccurrenceRecord | None:
        try:
            return self._store.occurrence(occurrence_id)
        except RelayStoreError as exc:
            raise AnswerRefusedError(
                ErrorCode.STORAGE_UNAVAILABLE, f"the relay cannot read its store ({exc})"
            ) from None


def _bound(answer: Answer, pending: PendingRequest) -> bool:
    r = pending.request
    return (
        request_id_text(answer.rpc_request_id) == r.request_key
        and answer.codex_thread_id == r.thread_id
        and answer.turn_id == r.turn_id
        and answer.item_id == r.item_id
        and answer.params_digest == r.params_digest
    )


def _reconciled(
    ledger: AnswerRecord | None,
    occurrence: OccurrenceRecord | None,
    thread_document: Mapping[str, Any] | None,
) -> tuple[str, str | None]:
    if ledger is None or occurrence is None:
        return APPLICATION_UNKNOWN, None
    if ledger.sent_at is not None:
        return APPLIED, None
    if occurrence.method not in _RECONCILABLE or thread_document is None:
        return APPLICATION_UNKNOWN, None
    status = _item_status(thread_document, occurrence.turn_id, occurrence.item_id)
    decision = ledger.decision
    if status in ("completed", "failed"):
        ran = True
    elif status == "declined":
        ran = False
    else:
        return APPLICATION_UNKNOWN, None
    if decision in _RAN:
        return (APPLIED, None) if ran else (NOT_APPLIED, ErrorCode.STALE_REQUEST.value)
    if decision in _NOT_RUN:
        return (APPLIED, None) if not ran else (NOT_APPLIED, ErrorCode.STALE_REQUEST.value)
    return APPLICATION_UNKNOWN, None


def _item_status(
    thread_document: Mapping[str, Any], turn_id: str | None, item_id: str | None
) -> str | None:
    turns = thread_document.get("turns")
    if turn_id is None or item_id is None or not isinstance(turns, list):
        return None
    for turn in turns:
        if not isinstance(turn, dict) or turn.get("id") != turn_id:
            continue
        for item in turn.get("items") or []:
            if isinstance(item, dict) and item.get("id") == item_id:
                status = item.get("status")
                return status if isinstance(status, str) else None
    return None
