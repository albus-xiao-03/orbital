"""The worker's capability, its reporting window, and the admission of each report on the
worker socket (R2 sections 6.2, 6.4, 6.6).

A capability is issued at ``open_tools`` for a dispatch whose task reports. Only its SHA-256
is stored; the token lives in this process's memory and in the environment of the task's
commands. Its window goes ``open`` → ``closing`` → ``closed``:

* **open:** reports are admitted, each taking a drain ticket;
* **closing:** the reporting cutoff has passed: the root ended (the launcher's
  ``root_ended``, or the host's ``close_tools``), the effective deadline was reached, or
  the time bound was lost (the dispatch's tools frozen for it, or no bound for longer
  than m: R1a section 6.6). New reports are refused (``capability_expired``). Tickets
  already taken have :data:`DRAIN_SECONDS` to be stored;
* **closed:** the drain has ended. The final notice is written: each class's last
  ``executor_seq`` and the ``cut_off`` count (section 6.2 step 4).

Tickets are guarded by the registry's own lock, never by the store's. A report blocked on
the database therefore cannot hold the drain open: when the drain expires its ticket, the
report's transaction finds the ticket expired before it commits and rolls back, so nothing
commits after the final notice.

The executor's supervisor closes windows (:meth:`CapabilityRegistry.close`) and judges
the deadline. Its cutoff hook is also asked at each admission instant, outside this
registry's lock, so a report is never admitted past the deadline between two rounds of
its watch, nor while the deadline cannot be judged: a time bound that is gone but not
yet lost (:class:`TimeBoundUnavailableError`) closes nothing, since the host's next
exchange may restore it, and what needed the judgment is refused for now or waits.

Each report on the worker socket is judged in this order; the methods name the steps:

1. framing and parsing (the worker socket's handler and :class:`ReportRequest`):
   ``400``, ``411`` or ``413``, not counted;
2. the capability: no bearer token, or none with its digest: ``401 capability_invalid``,
   not counted, since nothing ties the request to a task;
3. the task: the named task is not the capability's: ``403 wrong_task``;
4. the event id: stored for the task with the same content, the stored receipt (``200``)
   whatever the window and the speaker, since a retry creates nothing; stored with other
   content or for another task, ``409 event_id_conflict``;
5. the window: the cutoff hook first, then the window must be ``open``, else
   ``401 capability_expired``, counted late as well; while the hook cannot judge the
   deadline, ``503 time_bound_unavailable``, the window left open, and the same request
   may be sent again. It comes before the speaker, so a
   report from a process the root left behind (section 6.2, "Slot release"), which no
   anchor names once its command ended, is refused as late, not as another dispatch's;
6. the speaker: no anchor, or an anchor of another dispatch: ``403 wrong_turn``;
7. admitted, at the admission instant (the request complete, its speaker attributed): the
   cutoff hook again (``503 time_bound_unavailable`` as at step 5), then a drain ticket,
   which only an ``open`` window gives (else
   ``capability_expired``, counted late); then the report is validated: its kind and
   payload (``400``), its size (``413``), the credentials it may not carry (``400
   payload_contains_credential``: the executor key, a capability not yet closed, an
   interactive process's credential while held, a live dispatch's exec or exec control
   token; R2 section 6.6, R3 section 6.2), the rate, the quotas and the control reserve's
   part (``429``);
8. stored: one transaction writes the outbox row and the counters (``202``); the ticket
   is checked again before it commits.

From step 3 on, every refusal is counted in ``refused_reports``. The worker socket's limits
(section 6.6) judge no request, so their refusals, ``429 too_many_waiters`` at once, are
counted nowhere: at most 8 requests in progress on the socket (before step 2), at most
``max_waiters`` of one anchor's (once step 6 attributes the speaker), and at most
:data:`REPLY_WAITS_PER_QUESTION` fetches waiting for one question's reply
(:meth:`CapabilityRegistry.fetch`).

A report's counters (received, bytes by part, the last sequences, ``refused_reports``,
``refused_late``) are in its capability's ``document``. Each is written in the same
transaction as the report or refusal it counts, and a write that fails refuses its request
whole (``503``).

Questions and replies (sections 6.3, 6.6, 7.2, 7.3):

* a ``question`` holds one of its task's question shares from its admission until its
  reply is acknowledged; at most :func:`question_capacity` are held at once and
  :data:`QUESTIONS_PER_TASK` are asked in all (``429 question_quota_exhausted``). A
  ``reply_used`` must name a reply delivered to the task (``404 reply_not_found``);
* the helper's reply fetch and acknowledgement are judged as a report is, steps 2, 3 and 5
  to 7, with a drain ticket from their admission; a fetch waiting for its reply holds none,
  and at most :data:`REPLY_WAITS_PER_QUESTION` wait for one question's reply at once;
* the host's ``deliver_reply`` stores a reply only while its task's window is open, under a
  drain ticket, and never one that carries a credential the executor holds
  (``payload_contains_credential``; :meth:`CapabilityRegistry.deliver`).

The document also keeps the store identity (``instance_id``) and the executor's epoch at
issue, which make the store's history since the task's ``open_tools`` continuous, the
questions asked, and the questions and replies holding a share.

Capacity reservations (sections 6.6, 7.2; D18): before a reporting task's dispatch, the host
reserves its control reserve in the outbox (``reserve_capacity``), and it cancels a
reservation its task will not use (``cancel_reservation``). Each is judged and stored in one
transaction before its answer; a refusal stores nothing. The outbox's free capacity is its
limit less the progress share and each live reservation's reserve
(:meth:`CapabilityRegistry.outbox_free`). ``open_tools`` binds the reservation to its dispatch
in the transaction that issues the capability, so a bound reservation always has a window
whose final notice ends its stream; once the host's control cursor has passed that notice's
sequence, the reservation is released (:meth:`CapabilityRegistry.release_delivered`).

Interactive processes (R3 section 6.2): each process dispatch has one worker credential,
issued at ``open_process`` (:meth:`CapabilityRegistry.issue_process`) and closed at
``close_process`` (:meth:`CapabilityRegistry.close_process`), or at the next startup when an
earlier executor process left it open (:meth:`CapabilityRegistry.startup_processes`): its
token died with that process. Like a capability, it is stored as its SHA-256 only
(``process_capabilities``); its token lives in this process's memory while the credential is
held, and no report or reply may carry it. It opens no reporting window: a report bearing it
names no capability (``401 capability_invalid``).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum, StrEnum
from typing import Any, Self

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.executor_command import (
    CapacityReservation,
    DeliverReply,
    DeliveryRefusal,
    ExecutorReservation,
    ReservationRefusal,
    ReservationState,
)
from orbital_core.bridges.models.launcher_command import ReceiptState
from orbital_core.bridges.models.reply_receipt import REPLY_EVENT_LIMIT, ReplyAck, ReplyFetch
from orbital_core.bridges.models.task_event import (
    PayloadTooLargeError,
    check_event_id,
    content_sha256,
)
from orbital_core.bridges.models.utils import (
    canonical_json,
    decode_canonical_json,
    format_time,
    is_task_id,
    require_exact_keys,
    require_object,
    utc_now,
)
from orbital_core.bridges.reports.rate_limiter import RateLimiter
from orbital_core.bridges.reports.report_outbox import (
    ReplyStore,
    ReportConflictError,
    ReportOutbox,
    ReportStoreError,
    ReservationStore,
    StoredReply,
    StoredReport,
)
from orbital_core.bridges.reports.utils import (
    DRAIN_SECONDS,
    OUTBOX_PROGRESS_SHARE,
    PROGRESS_EVENTS_PER_TASK,
    REPLY_WAITS_PER_QUESTION,
    CredentialGuard,
    EventBounds,
    ReportBounds,
    Slots,
    check_worker_payload,
    new_capability,
    token_digest,
)

LOG = logging.getLogger(__name__)

DRAIN_POLL_SECONDS = 0.1
"""How often the drain thread looks at closing windows."""

FINAL_RETRY_SECONDS = 1.0
"""How long the drain thread waits before writing a final notice again after a failure."""

ADMITTED_KINDS = frozenset(
    {
        EventKind.SKILL_LOADED,
        EventKind.MILESTONE,
        EventKind.BLOCKER,
        EventKind.QUESTION,
        EventKind.REPLY_USED,
        EventKind.HANDOFF,
    }
)
"""The worker kinds the socket stores: every worker kind."""

QUESTIONS_PER_TASK = 100
"""A task asks at most this many questions in all (section 6.6)."""

_PART_CODES: Mapping[ReservePart, ErrorCode] = {
    ReservePart.QUESTIONS: ErrorCode.QUESTION_QUOTA_EXHAUSTED,
    ReservePart.BLOCKERS: ErrorCode.BLOCKER_QUOTA_EXHAUSTED,
    ReservePart.HANDOFFS: ErrorCode.HANDOFF_QUOTA_EXHAUSTED,
    ReservePart.STATEMENTS: ErrorCode.STATEMENT_QUOTA_EXHAUSTED,
}
"""The worker-writable parts of the control reserve and their refusals; the system-only
part is never refused (section 6.6)."""

REQUEST_KEYS = frozenset({"task_id", "event_id", "kind", "payload"})


def question_capacity(bounds: EventBounds) -> int:
    """How many questions hold a share at once (section 6.6): one share of the questions part
    each, the payload bound (16 KiB of 320 KiB), and no more than the replies part holds
    replies at their bound (65 KiB of 1,300 KiB), so a reply always has room. 20 by
    default."""
    return min(
        bounds.part_bytes(ReservePart.QUESTIONS) // bounds.max_payload,
        bounds.part_bytes(ReservePart.REPLIES) // REPLY_EVENT_LIMIT,
    )


class CapabilityState(StrEnum):
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"


class CloseReason(StrEnum):
    """Why a window closed; the final notice names it. An interactive process's credential
    closes ``closed`` (at ``close_process``) or ``executor_restarted``."""

    ROOT_ENDED = "root_ended"
    DEADLINE = "deadline"
    CLOSED = "closed"
    TIME_BOUND_LOST = "time_bound_lost"
    EXECUTOR_RESTARTED = "executor_restarted"


class TimeBoundUnavailableError(Exception):
    """The cutoff hook cannot judge the deadline now: the executor's time bound is gone but
    not yet lost, so the host's next measured exchange may still restore it (R1a section
    6.6). The window stays as it is; what needed the judgment is refused for now
    (``time_bound_unavailable``), or waits."""


class _TicketState(Enum):
    LIVE = "live"
    COMMITTING = "committing"
    SETTLED = "settled"
    EXPIRED = "expired"


@dataclass(eq=False)
class Capability:
    """One dispatch's capability in this process. ``token`` is known only while open, and
    only to the process that issued it."""

    dispatch_id: str
    task_id: str
    digest: str
    state: CapabilityState
    token: str | None = None
    reason: CloseReason | None = None
    drain_until: float | None = None
    cut_off: int = 0
    tickets: set[Ticket] = field(default_factory=set)


@dataclass(eq=False)
class Ticket:
    """An admitted report's claim on the drain."""

    capability: Capability
    state: _TicketState = _TicketState.LIVE


@dataclass(frozen=True, slots=True)
class ProcessCredential:
    """An interactive process dispatch's worker credential in this process (R3 section 6.2),
    held from its issue to its close, and only by the process that issued it. The record
    keeps its SHA-256 alone, and the token is left out of the representation."""

    dispatch_id: str
    digest: str
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ReportRequest:
    """``POST /v2/worker/events`` as framed and parsed (admission step 1): exact keys, the
    task id and event id well formed. The kind and payload are judged once admitted."""

    task_id: str
    event_id: str
    kind: str
    payload: object

    @classmethod
    def from_dict(cls, value: object, what: str = "report") -> Self:
        document = require_object(value, what)
        require_exact_keys(document, REQUEST_KEYS, what)
        task_id, event_id, kind = document["task_id"], document["event_id"], document["kind"]
        if not is_task_id(task_id):
            raise ValueError(f"{what}.task_id must be a task id")
        check_event_id(event_id, f"{what}.event_id")
        if not isinstance(kind, str):
            raise ValueError(f"{what}.kind must be a string")
        return cls(str(task_id), str(event_id), kind, document["payload"])


@dataclass(frozen=True, slots=True)
class Admission:
    """The answer to one report: ``status`` with ``receipt`` (200, 202), or with ``code``."""

    status: int
    code: ErrorCode | None = None
    message: str = ""
    receipt: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class Delivery:
    """The executor's answer to a new ``deliver_reply`` (section 7.2): ``applied`` with its
    receipt, or ``refused`` with its :class:`DeliveryRefusal` and what it found."""

    state: ReceiptState
    reason: DeliveryRefusal | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def applied(cls, reply: StoredReply) -> Self:
        return cls(ReceiptState.APPLIED, None, {"receipt": reply.receipt().to_dict()})

    @classmethod
    def refused(cls, reason: DeliveryRefusal, detail: Mapping[str, Any] | None = None) -> Self:
        return cls(ReceiptState.REFUSED, reason, dict(detail or {}))


@dataclass(frozen=True, slots=True)
class ReservationOutcome:
    """The executor's answer to ``reserve_capacity`` or ``cancel_reservation`` (sections 6.6,
    7.2): ``applied`` with the reservation as stored, or ``refused`` with its
    :class:`ReservationRefusal` and what it found."""

    state: ReceiptState
    reason: ReservationRefusal | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def applied(cls, reservation: ExecutorReservation) -> Self:
        return cls(ReceiptState.APPLIED, None, {"reservation": reservation.to_dict()})

    @classmethod
    def refused(cls, reason: ReservationRefusal, detail: Mapping[str, Any]) -> Self:
        return cls(ReceiptState.REFUSED, reason, dict(detail))


def _bindable(stored: ExecutorReservation | None, task_id: str, dispatch_id: str) -> bool:
    """Whether ``open_tools`` of *dispatch_id* for *task_id* may bind *stored*: granted to the
    task, for this very dispatch attempt."""
    return (
        stored is not None
        and stored.state is ReservationState.GRANTED
        and stored.reservation.task_id == task_id
        and stored.reservation.dispatch_attempt == dispatch_id
    )


def _receipt(event_id: str, executor_seq: int) -> dict[str, Any]:
    return {"event_id": event_id, "received": True, "executor_seq": executor_seq}


def _acknowledgement(reply: StoredReply) -> dict[str, Any]:
    return {
        "reply_id": reply.reply_id,
        "acknowledged": True,
        "executor_seq": reply.acknowledged_seq,
    }


def _refusal(code: ErrorCode, message: str) -> Admission:
    status = code.http_status
    if status is None:  # pragma: no cover - every code used here has a status
        raise ValueError(f"{code.value} has no HTTP status")
    return Admission(status, code, message)


def _unavailable(detail: str) -> Admission:
    return _refusal(
        ErrorCode.STORAGE_UNAVAILABLE, f"the report was not stored ({detail}); send it again"
    )


_CUT_OFF = _refusal(
    ErrorCode.STORAGE_UNAVAILABLE,
    "the report was admitted before the reporting cutoff but not stored within the drain "
    "(counted as cut_off)",
)


_REQUEST_CUT_OFF = _refusal(
    ErrorCode.STORAGE_UNAVAILABLE,
    "the request was admitted before the reporting cutoff but not completed within the drain "
    "(counted as cut_off)",
)


class _CutOffError(Exception):
    """The drain expired the ticket before the request's transaction could commit."""


def _document(
    dispatch_id: str, task_id: str, opened_at: datetime, instance_id: str, epoch: str
) -> dict[str, Any]:
    return {
        "dispatch_id": dispatch_id,
        "task_id": task_id,
        "opened_at": format_time(opened_at),
        "instance_id": instance_id,
        "epoch": epoch,
        "received": {"control": 0, "progress": 0},
        "progress_bytes": 0,
        "part_bytes": {part.value: 0 for part in ReservePart},
        "last_seq": {"control": 0, "progress": 0},
        "refused_reports": 0,
        "refused_late": 0,
        "questions_asked": 0,
        "question_shares": [],
        "reply_shares": [],
        "final": None,
    }


def _process_document(
    dispatch_id: str, opened_at: datetime, instance_id: str, epoch: str
) -> dict[str, Any]:
    """An interactive process's credential's document (R3 section 6.2): its dispatch, the time
    of its issue, and the executor's store identity and epoch then; ``closed`` says when and
    why it closed. No token."""
    return {
        "dispatch_id": dispatch_id,
        "opened_at": format_time(opened_at),
        "instance_id": instance_id,
        "epoch": epoch,
        "closed": None,
    }


def _same_content(stored: StoredReport, request: ReportRequest) -> bool:
    """Whether *request* is an identical retry of what is stored (section 6.1's digest)."""
    try:
        kind = EventKind(request.kind)
        if not isinstance(request.payload, Mapping) or stored.kind is not kind:
            return False
        return content_sha256(kind, request.payload) == stored.content_sha256
    except (TypeError, ValueError):
        return False


class CapabilityRegistry:
    """Capabilities, windows and admission over a :class:`ReportOutbox`, and the replies and
    capacity reservations beside it, and the interactive processes' credentials (R3 section
    6.2). *instance_id* and *epoch* are the executor's store identity and epoch, which each
    capability and credential records at issue. *key_texts* (the executor key's) and
    *token_digests* (the live dispatches' exec and exec control token digests) are, with the
    capabilities not yet closed and the process credentials held, the credentials no report
    may carry (:meth:`_credential_guard`). Thread-safe; call :meth:`startup` and then
    :meth:`startup_processes` once before serving, then :meth:`start` the drain thread."""

    def __init__(
        self,
        outbox: ReportOutbox,
        bounds: ReportBounds,
        *,
        instance_id: str,
        epoch: str,
        drain_seconds: float = DRAIN_SECONDS,
        cutoff: Callable[[str], CloseReason | None] | None = None,
        key_texts: Sequence[str] = (),
        token_digests: Callable[[], Iterable[str]] | None = None,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._outbox = outbox
        self._replies = ReplyStore(outbox, clock=monotonic)
        self._reservations = ReservationStore(outbox.store)
        self._instance_id = instance_id
        self._epoch = epoch
        self._cutoff = cutoff
        self._key_texts = tuple(key_texts)
        CredentialGuard(texts=self._key_texts)  # a text too short to guard fails here
        self._token_digests = token_digests
        self._store = outbox.store
        self._bounds = bounds
        self._drain_seconds = drain_seconds
        self._now = now
        self._monotonic = monotonic
        self._rate = RateLimiter(bounds.progress_rate, bounds.progress_burst, monotonic)
        self._reply_waits = Slots(REPLY_WAITS_PER_QUESTION)
        self._lock = threading.Condition()
        self._issuing = threading.Lock()
        self._by_dispatch: dict[str, Capability] = {}
        self._by_digest: dict[str, Capability] = {}
        self._closing: dict[str, Capability] = {}
        self._processes: dict[str, ProcessCredential] = {}
        self._thread: threading.Thread | None = None
        self._stopping = False

    # --- lifecycle --------------------------------------------------------------------

    def startup(self) -> int:
        """Close every window an earlier executor process left open: its token died with
        that process. Each final notice says ``executor_restarted``. Returns how many."""
        rows = self._store.query(
            "SELECT dispatch_id, document FROM capabilities WHERE state != 'closed'"
        )
        closed_at = self._now()
        for dispatch_id, text in rows:
            document = decode_canonical_json(str(text).encode("utf-8"), "a capability")
            self._finalize(str(dispatch_id), document, 0, CloseReason.EXECUTOR_RESTARTED, closed_at)
        return len(rows)

    def startup_processes(self) -> list[str]:
        """Close every interactive process's credential an earlier executor process left open
        (R3 section 6.2): its token died with that process. Call it right after
        :meth:`startup`. Returns the dispatches whose credential it closed, in the order they
        were issued."""
        with self._issuing:
            rows = self._store.query(
                "SELECT dispatch_id, document FROM process_capabilities WHERE state = 'open' "
                "ORDER BY rowid"
            )
            closed_at = self._now()
            for dispatch_id, text in rows:
                self._close_process(
                    str(dispatch_id), text, CloseReason.EXECUTOR_RESTARTED, closed_at
                )
            return [str(dispatch_id) for dispatch_id, _ in rows]

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._stopping = False
            self._thread = threading.Thread(
                target=self._drain_loop, name="report-drain", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the drain thread; windows still closing are closed at the next startup."""
        with self._lock:
            self._stopping = True
            thread, self._thread = self._thread, None
            self._lock.notify_all()
        if thread is not None:
            thread.join(timeout)

    # --- capabilities -----------------------------------------------------------------

    def issue(
        self,
        dispatch_id: str,
        task_id: str,
        *,
        reservation_id: str | None = None,
        command_id: str | None = None,
    ) -> str | None:
        """The dispatch's capability, issued and persisted on first call (before
        ``open_tools`` is receipted), with the capacity reservation *reservation_id* bound to
        the dispatch in the same transaction, by the ``open_tools`` command *command_id*
        (section 6.6). ``None`` when an earlier executor process issued it: that token is
        gone and its window was closed at startup. :class:`ReportConflictError` when the
        reservation is not granted to the task for this dispatch: then nothing is issued."""
        with self._issuing:
            with self._lock:
                existing = self._by_dispatch.get(dispatch_id)
            if existing is not None:
                if existing.task_id != task_id:
                    raise ValueError(f"dispatch {dispatch_id} has a capability for another task")
                return existing.token if existing.state is CapabilityState.OPEN else None
            if self._store.query_one(
                "SELECT 1 FROM capabilities WHERE dispatch_id = ?", (dispatch_id,)
            ):
                return None
            token, digest = new_capability()
            opened_at = self._now()
            at = format_time(opened_at)
            with self._store.transaction():
                self._store.execute(
                    "INSERT INTO capabilities (dispatch_id, task_id, token_sha256, state, "
                    "created_at, updated_at, document) VALUES (?, ?, ?, 'open', ?, ?, ?)",
                    (
                        dispatch_id,
                        task_id,
                        digest,
                        at,
                        at,
                        self._text(
                            _document(
                                dispatch_id, task_id, opened_at, self._instance_id, self._epoch
                            )
                        ),
                    ),
                )
                if reservation_id is not None:
                    self._bind(reservation_id, dispatch_id, task_id, command_id, opened_at)
            capability = Capability(dispatch_id, task_id, digest, CapabilityState.OPEN, token)
            with self._lock:
                self._by_dispatch[dispatch_id] = capability
                self._by_digest[digest] = capability
            return token

    def token(self, dispatch_id: str) -> str | None:
        """The capability for the dispatch's next command; ``None`` once its window closes."""
        with self._lock:
            capability = self._by_dispatch.get(dispatch_id)
            if capability is None or capability.state is not CapabilityState.OPEN:
                return None
            return capability.token

    def lookup(self, token: str) -> Capability | None:
        """The capability a bearer token names, open or not; ``None`` when none does."""
        digest = token_digest(token)
        with self._lock:
            found = self._by_digest.get(digest)
        if found is not None:
            return found
        row = self._store.query_one(
            "SELECT dispatch_id, task_id FROM capabilities WHERE token_sha256 = ?", (digest,)
        )
        if row is None:
            return None
        # Issued by an earlier executor process: closed at startup, kept for its refusals.
        capability = Capability(str(row[0]), str(row[1]), digest, CapabilityState.CLOSED)
        with self._lock:
            return self._by_digest.setdefault(digest, capability)

    def state(self, capability: Capability) -> CapabilityState:
        with self._lock:
            return capability.state

    def open_dispatches(self) -> list[str]:
        """The dispatches whose window is open in this process, for the watch."""
        with self._lock:
            return [
                dispatch_id
                for dispatch_id, capability in self._by_dispatch.items()
                if capability.state is CapabilityState.OPEN
            ]

    def close(self, dispatch_id: str, reason: CloseReason) -> None:
        """The reporting cutoff: the window starts closing, new reports are refused, and the
        drain begins. Later calls change nothing, so the first reason stays."""
        with self._lock:
            capability = self._by_dispatch.get(dispatch_id)
            if capability is None or capability.state is not CapabilityState.OPEN:
                return
            capability.state = CapabilityState.CLOSING
            capability.reason = reason
            capability.drain_until = self._monotonic() + self._drain_seconds
            self._closing[dispatch_id] = capability
            self._lock.notify_all()
        # A fetch waiting for a reply ends with the window.
        self._replies.wake()

    def wait_closed(self, dispatch_id: str, timeout: float) -> bool:
        """Wait until the dispatch's window is closed and its final notice written (or it
        has no capability in this process)."""
        deadline = self._monotonic() + timeout
        with self._lock:
            while True:
                capability = self._by_dispatch.get(dispatch_id)
                if capability is None or capability.state is CapabilityState.CLOSED:
                    return True
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    return False
                self._lock.wait(min(remaining, DRAIN_POLL_SECONDS))

    def reports_document(self, dispatch_id: str) -> dict[str, Any]:
        """The dispatch's ``reports`` in ``GET /x1/state`` (section 6.2): the window, the
        counts, and the final notice once written."""
        row = self._store.query_one(
            "SELECT state, document FROM capabilities WHERE dispatch_id = ?", (dispatch_id,)
        )
        if row is None:
            return {
                "capability": "none",
                "received": {"control": 0, "progress": 0},
                "refused_reports": 0,
                "refused_late": 0,
                "final": None,
            }
        document = decode_canonical_json(str(row[1]).encode("utf-8"), "a capability")
        with self._lock:
            capability = self._by_dispatch.get(dispatch_id)
            state = str(row[0]) if capability is None else capability.state.value
        if document["final"] is not None:
            state = CapabilityState.CLOSED.value
        return {
            "capability": state,
            "received": dict(document["received"]),
            "refused_reports": document["refused_reports"],
            "refused_late": document["refused_late"],
            "final": document["final"],
        }

    # --- interactive processes (R3 section 6.2) ---------------------------------------

    def issue_process(self, dispatch_id: str) -> bool:
        """The interactive process dispatch's worker credential, issued and its SHA-256
        persisted on first call, before ``open_process`` is receipted; the token is kept in
        this process's memory alone. Returns whether this process holds it after the call:
        ``False`` when the record has one this process does not hold (closed at
        ``close_process`` or at startup), since a dispatch's credential is never issued twice.
        :class:`ReportStoreError` when it cannot be stored: then nothing is held, and the
        command's copy issues it."""
        with self._issuing:
            with self._lock:
                if dispatch_id in self._processes:
                    return True
            if self._store.query_one(
                "SELECT 1 FROM process_capabilities WHERE dispatch_id = ?", (dispatch_id,)
            ):
                return False
            token, digest = new_capability()
            opened_at = self._now()
            at = format_time(opened_at)
            with self._store.transaction():
                self._store.execute(
                    "INSERT INTO process_capabilities (dispatch_id, token_sha256, state, "
                    "created_at, updated_at, document) VALUES (?, ?, 'open', ?, ?, ?)",
                    (
                        dispatch_id,
                        digest,
                        at,
                        at,
                        self._text(
                            _process_document(
                                dispatch_id, opened_at, self._instance_id, self._epoch
                            )
                        ),
                    ),
                )
            with self._lock:
                self._processes[dispatch_id] = ProcessCredential(dispatch_id, digest, token)
            return True

    def close_process(self, dispatch_id: str) -> bool:
        """Close the interactive process dispatch's credential: its row ``closed``, then its
        token forgotten. Returns whether this call closed it: ``False`` when it is closed
        already or was never issued. :class:`ReportStoreError` when the row cannot be
        written: then the credential is kept as it was, and the command's copy closes it."""
        with self._issuing:
            row = self._store.query_one(
                "SELECT state, document FROM process_capabilities WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            if row is None or row[0] != "open":
                return False
            self._close_process(dispatch_id, row[1], CloseReason.CLOSED, self._now())
            return True

    def _close_process(
        self, dispatch_id: str, text: object, reason: CloseReason, closed_at: datetime
    ) -> None:
        """Write the credential's row closed, when and why in its document, then forget its
        token (this process holds none for a row an earlier process left open)."""
        document = decode_canonical_json(str(text).encode("utf-8"), "a process credential")
        document["closed"] = {"closed_at": format_time(closed_at), "reason": reason.value}
        with self._store.transaction():
            self._store.execute(
                "UPDATE process_capabilities SET state = 'closed', updated_at = ?, document = ? "
                "WHERE dispatch_id = ?",
                (format_time(closed_at), self._text(document), dispatch_id),
            )
        with self._lock:
            self._processes.pop(dispatch_id, None)

    # --- admission (steps 2 to 8 of the module's order) -------------------------------

    def submit(
        self,
        token: str | None,
        speaker: Callable[[], str | None],
        request: ReportRequest,
    ) -> Admission:
        """Judge one complete report. *speaker* names the dispatch the connecting process is
        attributed to (``None``: no anchor). It is called only once the capability, the
        task, the event id and the window have passed (steps 2 to 5), because attribution
        may wait for a pending start."""
        try:
            capability = self._capability(token, request.task_id)
            if isinstance(capability, Admission):
                return capability
            stored = self._outbox.find(request.event_id)
            if stored is not None:
                return self._retry(capability, stored, request)
            admitted = self._admit_request(capability, speaker, "report")
        except ReportStoreError as exc:
            return _unavailable(str(exc))
        if isinstance(admitted, Admission):
            return admitted
        ticket, received_at = admitted
        try:
            return self._judge(ticket, request, received_at)
        finally:
            self._settle(ticket)

    def _capability(self, token: str | None, task_id: str) -> Capability | Admission:
        """Steps 2 and 3: the capability the token names, for the task the request names."""
        capability = None if token is None else self.lookup(token)
        if capability is None:
            return _refusal(ErrorCode.CAPABILITY_INVALID, "no capability matches the token")
        if task_id != capability.task_id:
            return self._refuse(
                capability, ErrorCode.WRONG_TASK, "the capability is for another task"
            )
        return capability

    def _admit_request(
        self, capability: Capability, speaker: Callable[[], str | None], what: str
    ) -> tuple[Ticket, datetime] | Admission:
        """Steps 5 to 7: the window (the cutoff hook first), the speaker, then, at the
        admission instant, the cutoff hook again and a drain ticket, which only an open
        window gives. The ticket and the admission instant, or the refusal: while the hook
        cannot judge the deadline, ``time_bound_unavailable`` (:meth:`_unjudged`). *speaker*
        may raise to refuse the request outright (the worker socket's limit per anchor,
        section 6.6), before any ticket is taken."""
        try:
            self._judge_cutoff(capability)
        except TimeBoundUnavailableError:
            return self._unjudged(capability)
        if self.state(capability) is not CapabilityState.OPEN:
            return self._refuse(
                capability,
                ErrorCode.CAPABILITY_EXPIRED,
                "the reporting window is closed",
                late=True,
            )
        if speaker() != capability.dispatch_id:
            return self._refuse(
                capability,
                ErrorCode.WRONG_TURN,
                "the speaker is not a command of the capability's dispatch",
            )
        try:
            self._judge_cutoff(capability)
        except TimeBoundUnavailableError:
            return self._unjudged(capability)
        admitted_at = self._now()
        ticket = self._admit(capability)
        if ticket is None:
            return self._refuse(
                capability,
                ErrorCode.CAPABILITY_EXPIRED,
                f"the reporting window closed before the {what} was admitted",
                late=True,
            )
        return ticket, admitted_at

    def _judge_cutoff(self, capability: Capability) -> None:
        """Steps 5 and 7: the cutoff hook (the effective deadline reached, or the time
        bound lost, closes the window), before the window is judged and again at the
        admission instant. Called outside this registry's lock: the hook takes the
        supervisor's. The hook's :class:`TimeBoundUnavailableError` passes through, nothing
        closed."""
        if self._cutoff is None or self.state(capability) is not CapabilityState.OPEN:
            return
        reason = self._cutoff(capability.dispatch_id)
        if reason is not None:
            self.close(capability.dispatch_id, reason)

    def _unjudged(self, capability: Capability) -> Admission:
        """A request whose window the cutoff hook cannot judge now (the time bound gone,
        not yet lost): refused and counted, not late, the window left open; the same request
        may be sent again."""
        return self._refuse(
            capability,
            ErrorCode.TIME_BOUND_UNAVAILABLE,
            "the executor has no time bound now, so the reporting cutoff cannot be judged; "
            "send it again",
        )

    def _retry(
        self, capability: Capability, stored: StoredReport, request: ReportRequest
    ) -> Admission:
        """Step 4: an identical retry is answered as stored, whatever the window and the
        speaker; anything else under a stored event id is a conflict."""
        if stored.task_id == capability.task_id and _same_content(stored, request):
            return Admission(200, receipt=_receipt(request.event_id, stored.executor_seq))
        return self._refuse(
            capability, ErrorCode.EVENT_ID_CONFLICT, "the event id is stored with other content"
        )

    def _judge(self, ticket: Ticket, request: ReportRequest, received_at: datetime) -> Admission:
        """Steps 7 and 8, for an admitted report holding *ticket*."""
        capability = ticket.capability
        try:
            kind = EventKind(request.kind)
        except ValueError:
            return self._refuse_admitted(ticket, ErrorCode.INVALID_REQUEST, "unknown event kind")
        if kind not in ADMITTED_KINDS:
            return self._refuse_admitted(
                ticket, ErrorCode.INVALID_REQUEST, f"the worker socket does not take {kind.value}"
            )
        try:
            payload = check_worker_payload(kind, request.payload, self._bounds)
        except PayloadTooLargeError as exc:
            return self._refuse_admitted(ticket, ErrorCode.PAYLOAD_TOO_LARGE, str(exc))
        except ValueError as exc:
            return self._refuse_admitted(ticket, ErrorCode.INVALID_REQUEST, str(exc))
        try:
            guard = self._credential_guard()
        except ReportStoreError as exc:
            return self._lost(ticket, str(exc))
        if guard.found_in_value(payload):
            # K4: logged without the payload.
            LOG.info(
                "a report of task %s refused: %s",
                capability.task_id,
                ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL.value,
            )
            return self._refuse_admitted(
                ticket,
                ErrorCode.PAYLOAD_CONTAINS_CREDENTIAL,
                "the report carries a credential the executor holds; nothing was stored",
            )
        if kind is EventKind.REPLY_USED:
            try:
                used = self._replies.find(str(payload["reply_id"]))
            except ReportStoreError as exc:
                return self._lost(ticket, str(exc))
            if used is None or used.task_id != capability.task_id:
                return self._refuse_admitted(
                    ticket,
                    ErrorCode.REPLY_NOT_FOUND,
                    "no reply with that id was delivered to the task",
                )
        if kind.event_class is EventClass.PROGRESS and not self._rate.take(capability.task_id):
            return self._refuse_admitted(
                ticket, ErrorCode.RATE_LIMITED, "milestones are sent faster than the rate"
            )
        try:
            return self._write(ticket, request.event_id, kind, payload, received_at)
        except _CutOffError:
            return _CUT_OFF
        except ReportConflictError:
            # A concurrent request stored the same event id first.
            return self._settled_retry(ticket, request)
        except ReportStoreError as exc:
            return self._lost(ticket, str(exc))

    def _credential_guard(self) -> CredentialGuard:
        """The credentials this executor holds, which no report may carry (R2 sections 6.6
        and 13, K4): the executor key's text, every capability not yet closed (the reporting
        task's own included), every interactive process's credential this process holds (R3
        section 6.2) and the live dispatches' exec and exec control tokens, the last two by
        the digests the record keeps. Raises :class:`ReportStoreError` when the live tokens
        cannot be read."""
        with self._lock:
            digests = [
                capability.digest
                for capability in self._by_dispatch.values()
                if capability.state is not CapabilityState.CLOSED
            ]
            digests.extend(credential.digest for credential in self._processes.values())
        if self._token_digests is not None:
            digests.extend(self._token_digests())
        return CredentialGuard(texts=self._key_texts, digests=digests)

    def _write(
        self,
        ticket: Ticket,
        event_id: str,
        kind: EventKind,
        payload: dict[str, Any],
        received_at: datetime,
    ) -> Admission:
        """Step 8: the quotas, then the report and its counters, in one transaction that
        commits only if the drain has not expired the ticket."""
        capability = ticket.capability
        with self._store.transaction():
            document = self._read(capability.dispatch_id)
            event = self._outbox.prepare(
                task_id=capability.task_id,
                dispatch_id=capability.dispatch_id,
                event_id=event_id,
                kind=kind,
                payload=payload,
                received_at=received_at,
            )
            size = event.logical_bytes()
            refusal = self._quota(document, kind, size)
            if refusal is None:
                self._outbox.insert(event)
                event_class = event.event_class.value
                document["received"][event_class] += 1
                document["last_seq"][event_class] = event.executor_seq
                part = event.part
                if part is None:
                    document["progress_bytes"] += size
                else:
                    document["part_bytes"][part.value] += size
                if kind is EventKind.QUESTION:
                    # It holds its share until its reply is acknowledged.
                    document["questions_asked"] = document.get("questions_asked", 0) + 1
                    document["question_shares"] = [*document.get("question_shares", []), event_id]
            else:
                document["refused_reports"] += 1
            self._put(capability.dispatch_id, document)
            if not self._claim(ticket):
                raise _CutOffError
        if refusal is not None:
            return refusal
        return Admission(202, receipt=_receipt(event_id, event.executor_seq))

    def _quota(self, document: Mapping[str, Any], kind: EventKind, size: int) -> Admission | None:
        bounds = self._bounds
        if kind.event_class is EventClass.PROGRESS:
            if document["received"]["progress"] >= PROGRESS_EVENTS_PER_TASK:
                return _refusal(
                    ErrorCode.PROGRESS_QUOTA_EXHAUSTED,
                    f"a task sends at most {PROGRESS_EVENTS_PER_TASK} milestones",
                )
            if document["progress_bytes"] + size > bounds.progress_per_task:
                return _refusal(
                    ErrorCode.PROGRESS_QUOTA_EXHAUSTED,
                    f"a task's milestones take at most {bounds.progress_per_task} bytes",
                )
            if self._outbox.pending_progress_bytes() + size > OUTBOX_PROGRESS_SHARE:
                return _refusal(
                    ErrorCode.PROGRESS_QUOTA_EXHAUSTED,
                    "the executor holds as much progress as it may until the host takes it",
                )
            return None
        if kind is EventKind.QUESTION:
            return self._question_quota(document)
        part = kind.part
        code = None if part is None else _PART_CODES.get(part)
        if part is None or code is None:
            return None
        limit = bounds.part_bytes(part)
        if document["part_bytes"][part.value] + size > limit:
            return _refusal(code, f"a task's {part.value} take at most {limit} bytes")
        return None

    def _question_quota(self, document: Mapping[str, Any]) -> Admission | None:
        """A question is counted in shares, not bytes (section 6.6): one is held from its
        admission until its reply is acknowledged, and a task asks a bounded number."""
        if document.get("questions_asked", 0) >= QUESTIONS_PER_TASK:
            return _refusal(
                ErrorCode.QUESTION_QUOTA_EXHAUSTED,
                f"a task asks at most {QUESTIONS_PER_TASK} questions",
            )
        capacity = question_capacity(self._bounds)
        if len(document.get("question_shares", ())) >= capacity:
            return _refusal(
                ErrorCode.QUESTION_QUOTA_EXHAUSTED,
                f"at most {capacity} questions are open or awaiting the acknowledgement of "
                "their replies at once",
            )
        return None

    def _refuse(
        self, capability: Capability, code: ErrorCode, message: str, *, late: bool = False
    ) -> Admission:
        """A refusal counted on the capability's task (``refused_reports``; a late one also
        ``refused_late``). If the count cannot be written, the request is refused whole."""
        try:
            with self._store.transaction():
                document = self._read(capability.dispatch_id)
                document["refused_reports"] += 1
                if late:
                    document["refused_late"] += 1
                self._put(capability.dispatch_id, document)
        except ReportStoreError as exc:
            return _unavailable(str(exc))
        return _refusal(code, message)

    def _refuse_admitted(
        self, ticket: Ticket, code: ErrorCode, message: str, *, cut_off: Admission = _CUT_OFF
    ) -> Admission:
        """A refusal after admission. Once the drain has expired the ticket, the answer is
        the cutoff's (*cut_off*), already counted."""
        if not self._settle(ticket):
            return cut_off
        return self._refuse(ticket.capability, code, message)

    def _settled_retry(self, ticket: Ticket, request: ReportRequest) -> Admission:
        if not self._settle(ticket):
            return _CUT_OFF
        try:
            stored = self._outbox.find(request.event_id)
        except ReportStoreError as exc:
            return _unavailable(str(exc))
        if stored is None:  # pragma: no cover - the conflict means it is stored
            return _unavailable("the stored report could not be read back")
        return self._retry(ticket.capability, stored, request)

    def _lost(self, ticket: Ticket, detail: str, *, cut_off: Admission = _CUT_OFF) -> Admission:
        """The request's storage failed. In the drain, an admitted request lost counts as
        ``cut_off`` (section 6.2 step 3; the answer *cut_off*); while the window is open,
        the helper is told the storage was not confirmed and may send it again."""
        with self._lock:
            if ticket.state is _TicketState.EXPIRED:
                return cut_off
            capability = ticket.capability
            capability.tickets.discard(ticket)
            if capability.state is CapabilityState.CLOSING:
                ticket.state = _TicketState.EXPIRED
                capability.cut_off += 1
                self._lock.notify_all()
                return cut_off
            ticket.state = _TicketState.SETTLED
            self._lock.notify_all()
        return _unavailable(detail)

    # --- replies (sections 6.3, 6.6, 7.2, 7.3) ---------------------------------------

    @property
    def replies(self) -> ReplyStore:
        """The executor's replies, for their receipts (``GET /x1/replies/<reply_id>``)."""
        return self._replies

    def deliver(self, command_id: str, reply: DeliverReply) -> Delivery:
        """A new ``deliver_reply`` (sections 6.2, 7.2); a repeated command id is answered from
        the executor's record before this is asked. In order:

        1. the reply id stored: bound to other fields, ``reply_id_conflict``; stored by this
           very command, whose record was then not written, ``applied`` again; otherwise a
           later delivery, ``reply_redelivery_refused``, the event of that name written;
        2. another reply to the question stored: ``question_answered`` (one per question, D9);
        3. the body carrying a credential this executor holds (its key, a capability not yet
           closed, an interactive process's credential while held, a live dispatch's exec or
           exec control token; R2 section 6.6, R3 section 6.2): ``payload_contains_credential``,
           and nothing is written;
        4. the task's newest capability not issued by this executor process: the store's
           history since the task's ``open_tools`` is not continuous (another store identity
           or epoch, or no capability), so its absence of a record proves nothing:
           ``history_unknown``, and nothing is written;
        5. the window open: the reply is stored under a drain ticket, holding one share of
           the task's replies part until its acknowledgement: ``applied``, with the
           executor's receipt;
        6. otherwise admission has closed: ``admission_closed``, and ``reply_not_delivered``
           written: the reply was never stored and never can be.

        Raises :class:`ReportStoreError` when the record fails, and
        :class:`TimeBoundUnavailableError` while the window is open but its cutoff cannot be
        judged (the time bound gone, not yet lost): then nothing was applied."""
        sha256, size = reply.digest
        bound = (
            reply.engagement_id,
            reply.task_id,
            reply.question_event_id,
            reply.reply_id,
            sha256,
            size,
        )
        known = self._known_delivery(command_id, reply, bound)
        if known is not None:
            return known
        if self._credential_guard().found_in(reply.body):
            # K4: logged without the body.
            LOG.info(
                "a reply to task %s refused: %s",
                reply.task_id,
                DeliveryRefusal.PAYLOAD_CONTAINS_CREDENTIAL.value,
            )
            return Delivery.refused(DeliveryRefusal.PAYLOAD_CONTAINS_CREDENTIAL)
        capability = self._continuous(reply.task_id)
        if capability is None:
            return Delivery.refused(DeliveryRefusal.HISTORY_UNKNOWN)
        self._judge_cutoff(capability)
        ticket = self._admit(capability)
        if ticket is not None:
            try:
                return Delivery.applied(self._store_reply(ticket, command_id, reply, bound))
            except _CutOffError:
                pass  # the drain ended before it was stored: admission has closed
            except ReportConflictError:
                # Stored meanwhile; commands are applied one at a time, so never in practice.
                known = self._known_delivery(command_id, reply, bound)
                if known is None:
                    raise
                return known
            finally:
                self._settle(ticket)
        with self._store.transaction():
            event = self._replies.not_delivered(
                capability.task_id, capability.dispatch_id, reply.reply_id, self._now()
            )
        return Delivery.refused(
            DeliveryRefusal.ADMISSION_CLOSED,
            {"event_id": event.event_id, "executor_seq": event.executor_seq},
        )

    def _known_delivery(
        self, command_id: str, reply: DeliverReply, bound: tuple[str, str, str, str, str, int]
    ) -> Delivery | None:
        """Steps 1 and 2 of :meth:`deliver`: what the store holds of the reply id, or of the
        question, decides whatever the window."""
        stored = self._replies.find(reply.reply_id)
        if stored is not None:
            if stored.bound != bound:
                return Delivery.refused(
                    DeliveryRefusal.REPLY_ID_CONFLICT, {"receipt": stored.receipt().to_dict()}
                )
            if stored.command_id == command_id:
                return Delivery.applied(stored)
            with self._store.transaction():
                refused = self._replies.refuse_redelivery(stored.reply_id, command_id, self._now())
            return Delivery.refused(
                DeliveryRefusal.REDELIVERY_REFUSED, {"receipt": refused.receipt().to_dict()}
            )
        answered = self._replies.for_question(reply.task_id, reply.question_event_id)
        if answered is not None:
            return Delivery.refused(
                DeliveryRefusal.QUESTION_ANSWERED, {"reply_id": answered.reply_id}
            )
        return None

    def _continuous(self, task_id: str) -> Capability | None:
        """The task's newest capability when this executor process issued it: only then is
        the store's history since the task's ``open_tools`` continuous (the same store
        identity and epoch, section 7.2)."""
        row = self._store.query_one(
            "SELECT dispatch_id, document FROM capabilities WHERE task_id = ? "
            "ORDER BY rowid DESC LIMIT 1",
            (task_id,),
        )
        if row is None:
            return None
        document = decode_canonical_json(str(row[1]).encode("utf-8"), "a capability")
        if (document.get("instance_id"), document.get("epoch")) != (
            self._instance_id,
            self._epoch,
        ):
            return None
        with self._lock:
            return self._by_dispatch.get(str(row[0]))

    def _store_reply(
        self,
        ticket: Ticket,
        command_id: str,
        reply: DeliverReply,
        bound: tuple[str, str, str, str, str, int],
    ) -> StoredReply:
        """Step 4 of :meth:`deliver`, committed only if the drain has not expired *ticket*."""
        capability = ticket.capability
        stored = StoredReply(
            reply_id=reply.reply_id,
            engagement_id=reply.engagement_id,
            task_id=reply.task_id,
            question_event_id=reply.question_event_id,
            body_sha256=bound[4],
            body_bytes=bound[5],
            instance_id=self._instance_id,
            epoch=self._epoch,
            stored_at=self._now(),
            dispatch_id=capability.dispatch_id,
            command_id=command_id,
            body=reply.body,
        )
        with self._store.transaction():
            document = self._read(capability.dispatch_id)
            self._replies.insert(stored)
            document["reply_shares"] = [*document.get("reply_shares", []), stored.reply_id]
            self._put(capability.dispatch_id, document)
            if not self._claim(ticket):
                raise _CutOffError
        return stored

    def fetch(
        self,
        token: str | None,
        speaker: Callable[[], str | None],
        request: ReplyFetch,
        remaining: Callable[[str], int | None],
    ) -> Admission:
        """A helper's fetch of the reply to a question (section 7.3), judged as a report is
        to its admission (steps 2, 3 and 5 to 7). Then the question must be one the task
        asked here (``404 question_not_found``). A reply not yet acknowledged is served, its
        bytes as delivered, and counted (the first serve writes ``reply_served``); an
        acknowledged one returns its acknowledged form, uncounted. None is waited for up to
        the request's ``wait``, or until the window closes, without holding the drain;
        then the answer is ``{"reply": null, "remaining_execution_seconds"}``, from
        *remaining*, the seconds a dispatch has left. At most
        :data:`REPLY_WAITS_PER_QUESTION` fetches wait for one question at once (section
        6.6): one more that would wait is refused at once, ``429 too_many_waiters``, and not
        counted."""
        try:
            capability = self._capability(token, request.task_id)
            if isinstance(capability, Admission):
                return capability
            admitted = self._admit_request(capability, speaker, "fetch")
        except ReportStoreError as exc:
            return _unavailable(str(exc))
        if isinstance(admitted, Admission):
            return admitted
        holding: Ticket | None = admitted[0]
        deadline = self._monotonic() + request.wait
        task_id, question = capability.task_id, request.question_event_id
        waiting: tuple[str, str] | None = None
        try:
            if not self._replies.has_question(task_id, question):
                ticket, holding = admitted[0], None
                return self._refuse_admitted(
                    ticket,
                    ErrorCode.QUESTION_NOT_FOUND,
                    "the task asked no question with that event id",
                    cut_off=_REQUEST_CUT_OFF,
                )
            reply = self._replies.for_question(task_id, question)
            if reply is None and request.wait > 0:
                if not self._reply_waits.take((task_id, question)):
                    ticket, holding = admitted[0], None
                    return self._limited(ticket)
                waiting = (task_id, question)
            while reply is None and holding is not None:
                left = deadline - self._monotonic()
                if left <= 0:
                    break
                # A waiting fetch never holds the drain open: its reply is served under a new
                # ticket, which only an open window gives.
                self._settle(holding)
                holding = None
                reply = self._replies.wait(task_id, question, left, lambda: self._open(capability))
                holding = self._admit(capability)
            if reply is None or holding is None:
                return Admission(
                    200,
                    receipt={
                        "reply": None,
                        "remaining_execution_seconds": remaining(capability.dispatch_id),
                    },
                )
            if not reply.acknowledged:
                reply = self._serve(holding, reply.reply_id)
            return Admission(200, receipt={"reply": reply.worker_reply().to_dict()})
        except _CutOffError:
            return _REQUEST_CUT_OFF
        except ReportStoreError as exc:
            if holding is None:
                return _unavailable(str(exc))
            return self._lost(holding, str(exc), cut_off=_REQUEST_CUT_OFF)
        finally:
            if holding is not None:
                self._settle(holding)
            if waiting is not None:
                self._reply_waits.give(waiting)

    def _limited(self, ticket: Ticket) -> Admission:
        """A fetch that would be one more waiting for its question's reply than
        :data:`REPLY_WAITS_PER_QUESTION` (section 6.6): ``429 too_many_waiters`` at once, not
        counted, since a limit judges no request; once the drain has expired its ticket, the
        cutoff's answer."""
        if not self._settle(ticket):
            return _REQUEST_CUT_OFF
        return _refusal(
            ErrorCode.TOO_MANY_WAITERS,
            f"{REPLY_WAITS_PER_QUESTION} fetches already wait for this question's reply, the "
            "limit; send this one again when one of them has ended",
        )

    def _open(self, capability: Capability) -> bool:
        """Whether the window is still open, the cutoff hook asked first (outside the lock).
        While the hook cannot judge the deadline, the window is as it was: a waiting fetch
        goes on waiting, and the hook is asked again at its next check."""
        with suppress(TimeBoundUnavailableError):
            self._judge_cutoff(capability)
        return self.state(capability) is CapabilityState.OPEN

    def _serve(self, ticket: Ticket, reply_id: str) -> StoredReply:
        with self._store.transaction():
            served = self._replies.serve(reply_id, self._now())
            if served is None:  # pragma: no cover - a stored reply is never removed
                raise ReportStoreError(f"the reply {reply_id} could not be read back")
            if not self._claim(ticket):
                raise _CutOffError
        return served

    def acknowledge(
        self,
        token: str | None,
        speaker: Callable[[], str | None],
        reply_id: str,
        request: ReplyAck,
    ) -> Admission:
        """A helper's acknowledgement of a reply (section 7.3), judged as a report is. An
        acknowledgement already stored for the task's reply, with this digest, is answered
        ``200`` as stored whatever the window and the speaker, since a retry creates
        nothing. Then the window, the speaker and a drain ticket; the reply must be the
        task's and served (``404 reply_not_found``), and the digest its own (``400``). The
        first is stored in one transaction: ``reply_acknowledged`` written, the body reduced
        to its digest, and the question's and the reply's shares released;
        ``202 {"reply_id", "acknowledged": true, "executor_seq"}``."""
        try:
            capability = self._capability(token, request.task_id)
            if isinstance(capability, Admission):
                return capability
            stored = self._replies.find(reply_id)
            if (
                stored is not None
                and stored.task_id == capability.task_id
                and stored.acknowledged
                and stored.body_sha256 == request.sha256
            ):
                return Admission(200, receipt=_acknowledgement(stored))
            admitted = self._admit_request(capability, speaker, "acknowledgement")
        except ReportStoreError as exc:
            return _unavailable(str(exc))
        if isinstance(admitted, Admission):
            return admitted
        ticket, at = admitted
        try:
            return self._store_acknowledgement(ticket, reply_id, request.sha256, at)
        except _CutOffError:
            return _REQUEST_CUT_OFF
        except ReportStoreError as exc:
            return self._lost(ticket, str(exc), cut_off=_REQUEST_CUT_OFF)
        finally:
            self._settle(ticket)

    def _store_acknowledgement(
        self, ticket: Ticket, reply_id: str, sha256: str, at: datetime
    ) -> Admission:
        capability = ticket.capability
        with self._store.transaction():
            stored = self._replies.find(reply_id)
            if stored is None or stored.task_id != capability.task_id or not stored.served_count:
                refusal = (
                    ErrorCode.REPLY_NOT_FOUND,
                    "no reply with that id was served to the task",
                )
            elif sha256 != stored.body_sha256:
                refusal = (
                    ErrorCode.INVALID_REQUEST,
                    "the digest is not the reply's: acknowledge the bytes the reply carried",
                )
            elif stored.acknowledged:
                return Admission(200, receipt=_acknowledgement(stored))
            else:
                acknowledged = self._replies.acknowledge(reply_id, at)
                document = self._read(capability.dispatch_id)
                document["question_shares"] = [
                    event_id
                    for event_id in document.get("question_shares", [])
                    if event_id != stored.question_event_id
                ]
                document["reply_shares"] = [
                    held for held in document.get("reply_shares", []) if held != reply_id
                ]
                self._put(capability.dispatch_id, document)
                if not self._claim(ticket):
                    raise _CutOffError
                return Admission(202, receipt=_acknowledgement(acknowledged))
        return self._refuse_admitted(ticket, *refusal, cut_off=_REQUEST_CUT_OFF)

    # --- capacity reservations (sections 6.6, 7.2; D18) ------------------------------

    @property
    def reservations(self) -> ReservationStore:
        """The executor's reservations, for their reads (``GET /x1/reservations/<id>``)."""
        return self._reservations

    def outbox_free(self) -> int:
        """The outbox's free capacity (section 6.6): its limit less the progress share and the
        reserve of each live reservation (``granted``, ``bound``). Each is counted at its
        recorded ``bytes``, and at least at this executor's own control reserve, which its
        task's part quotas let it write; never below zero."""
        held = self._reservations.live_bytes(self._bounds.control_reserve)
        return max(0, self._bounds.outbox_limit - OUTBOX_PROGRESS_SHARE - held)

    def reserve(self, command_id: str, reservation: CapacityReservation) -> ReservationOutcome:
        """``reserve_capacity`` (sections 6.6, 7.2), judged and stored in one transaction, in
        order:

        1. the reservation id stored with other bound fields: ``reservation_conflict``;
        2. stored ``cancelled``: ``reservation_cancelled``, since a cancelled reservation is
           never granted;
        3. stored otherwise: ``applied`` with the reservation as stored, the same grant (a
           ``bound`` or ``released`` one says how far its dispatch went);
        4. its reserve (its ``bytes``, at least this executor's control reserve) fits the free
           capacity: stored ``granted`` by *command_id*, and ``applied``;
        5. otherwise ``outbox_capacity``, with the free capacity and the reserve needed;
           nothing is stored, so the same reservation may be asked for again.

        Raises :class:`ReportStoreError` when the record fails: then nothing was stored."""
        needed = max(reservation.size, self._bounds.control_reserve)
        now = self._now()
        with self._store.transaction():
            stored = self._reservations.find(reservation.reservation_id)
            if stored is not None:
                if stored.reservation != reservation:
                    return ReservationOutcome.refused(
                        ReservationRefusal.RESERVATION_CONFLICT, {"reservation": stored.to_dict()}
                    )
                if stored.state is ReservationState.CANCELLED:
                    return ReservationOutcome.refused(
                        ReservationRefusal.RESERVATION_CANCELLED,
                        {"reservation": stored.to_dict()},
                    )
                return ReservationOutcome.applied(stored)
            free = self.outbox_free()
            if needed > free:
                return ReservationOutcome.refused(
                    ReservationRefusal.OUTBOX_CAPACITY, {"outbox_free": free, "needed": needed}
                )
            granted = ExecutorReservation(reservation, ReservationState.GRANTED, None, now, now)
            self._reservations.insert(granted, command_id)
        return ReservationOutcome.applied(granted)

    def cancel_reservation(
        self, command_id: str, reservation: CapacityReservation
    ) -> ReservationOutcome:
        """``cancel_reservation`` (sections 6.6, 7.2), judged and stored in one transaction, in
        order:

        1. not stored: stored ``cancelled`` by *command_id* (a tombstone), so a
           ``reserve_capacity`` arriving later is refused; ``applied``;
        2. stored with other bound fields: ``reservation_conflict``;
        3. stored ``bound``: ``reservation_bound``, since its dispatch opened: it stays held
           until its task's stream is delivered;
        4. stored ``granted``: now ``cancelled`` by *command_id*, its reserve free again;
           ``applied``;
        5. stored ``cancelled`` or ``released``: ``applied``, as it is.

        Raises :class:`ReportStoreError` when the record fails: then nothing was stored."""
        now = self._now()
        with self._store.transaction():
            stored = self._reservations.find(reservation.reservation_id)
            if stored is None:
                tombstone = ExecutorReservation(
                    reservation, ReservationState.CANCELLED, None, now, now
                )
                self._reservations.insert(tombstone, command_id)
                return ReservationOutcome.applied(tombstone)
            if stored.reservation != reservation:
                return ReservationOutcome.refused(
                    ReservationRefusal.RESERVATION_CONFLICT, {"reservation": stored.to_dict()}
                )
            if stored.state is ReservationState.BOUND:
                return ReservationOutcome.refused(
                    ReservationRefusal.RESERVATION_BOUND, {"reservation": stored.to_dict()}
                )
            if stored.state is not ReservationState.GRANTED:
                return ReservationOutcome.applied(stored)
            cancelled = replace(
                stored, state=ReservationState.CANCELLED, updated_at=max(now, stored.updated_at)
            )
            self._reservations.change(cancelled, command_id)
        return ReservationOutcome.applied(cancelled)

    def bindable(
        self, reservation_id: str, task_id: str, dispatch_id: str
    ) -> tuple[bool, ExecutorReservation | None]:
        """Whether ``open_tools`` of *dispatch_id* for *task_id* may bind the reservation
        (section 7.2): granted to the task, its dispatch attempt this very dispatch; and the
        reservation as stored, ``None`` when unknown."""
        stored = self._reservations.find(reservation_id)
        return _bindable(stored, task_id, dispatch_id), stored

    def _bind(
        self,
        reservation_id: str,
        dispatch_id: str,
        task_id: str,
        command_id: str | None,
        at: datetime,
    ) -> None:
        """In the capability's transaction: the reservation bound to its dispatch."""
        stored = self._reservations.find(reservation_id)
        if stored is None or not _bindable(stored, task_id, dispatch_id):
            raise ReportConflictError(
                f"reservation {reservation_id} is not granted to dispatch {dispatch_id}"
            )
        self._reservations.change(
            replace(
                stored,
                state=ReservationState.BOUND,
                dispatch_id=dispatch_id,
                updated_at=max(at, stored.updated_at),
            ),
            command_id,
        )

    def release_delivered(self, after: int) -> list[str]:
        """Release each bound reservation whose stream the host has read (section 6.6): its
        dispatch's window closed with its final notice, and the host's control cursor
        *after* at or past the notice's control sequence, so every control event of the
        task is ingested and the notice is served with this read. Persisted before the read
        answers; returns the reservation ids released."""
        rows = self._store.query(
            "SELECT r.reservation_id, c.document FROM reservations r "
            "JOIN capabilities c ON c.dispatch_id = r.dispatch_attempt "
            "WHERE r.state = ? AND c.state = 'closed'",
            (ReservationState.BOUND.value,),
        )
        due: list[str] = []
        for reservation_id, text in rows:
            try:
                document = decode_canonical_json(str(text).encode("utf-8"), "a capability")
                control_seq = int(document["final"]["control_seq"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ReportStoreError(f"a closed capability cannot be read ({exc})") from None
            if control_seq <= after:
                due.append(str(reservation_id))
        if not due:
            return []
        released: list[str] = []
        now = self._now()
        with self._store.transaction():
            for reservation_id in due:
                stored = self._reservations.find(reservation_id)
                if stored is None or stored.state is not ReservationState.BOUND:
                    continue  # released meanwhile by another read
                self._reservations.change(
                    replace(
                        stored,
                        state=ReservationState.RELEASED,
                        updated_at=max(now, stored.updated_at),
                    ),
                    None,
                )
                released.append(reservation_id)
        return released

    # --- tickets ----------------------------------------------------------------------

    def _admit(self, capability: Capability) -> Ticket | None:
        with self._lock:
            if capability.state is not CapabilityState.OPEN:
                return None
            ticket = Ticket(capability)
            capability.tickets.add(ticket)
            return ticket

    def _claim(self, ticket: Ticket) -> bool:
        """Right before the commit: ``False`` when the drain expired the ticket."""
        with self._lock:
            if ticket.state is not _TicketState.LIVE:
                return False
            ticket.state = _TicketState.COMMITTING
            return True

    def _settle(self, ticket: Ticket) -> bool:
        """The ticket's request is answered; ``False`` when the drain had expired it."""
        with self._lock:
            if ticket.state is _TicketState.EXPIRED:
                return False
            if ticket.state is not _TicketState.SETTLED:
                ticket.state = _TicketState.SETTLED
                ticket.capability.tickets.discard(ticket)
                self._lock.notify_all()
            return True

    # --- the drain --------------------------------------------------------------------

    def _drain_loop(self) -> None:
        while True:
            with self._lock:
                if self._stopping:
                    return
                ready = self._drained()
                if not ready:
                    self._lock.wait(DRAIN_POLL_SECONDS)
                    continue
            for capability in ready:
                if not self._close_drained(capability):
                    with self._lock:
                        if not self._stopping:
                            self._lock.wait(FINAL_RETRY_SECONDS)

    def _drained(self) -> list[Capability]:
        """Under the lock: expire the tickets of drains past their time, and return the
        closing windows with no ticket left."""
        now = self._monotonic()
        ready = []
        for capability in self._closing.values():
            if capability.drain_until is not None and now >= capability.drain_until:
                for ticket in list(capability.tickets):
                    if ticket.state is _TicketState.LIVE:
                        ticket.state = _TicketState.EXPIRED
                        capability.tickets.discard(ticket)
                        capability.cut_off += 1
            if not capability.tickets:
                ready.append(capability)
        return ready

    def _close_drained(self, capability: Capability) -> bool:
        reason = capability.reason or CloseReason.CLOSED
        try:
            with self._store.transaction():
                document = self._read(capability.dispatch_id)
                self._finalize(
                    capability.dispatch_id, document, capability.cut_off, reason, self._now()
                )
        except ReportStoreError as exc:
            LOG.warning(
                "the final report notice of dispatch %s could not be written (%s); retrying",
                capability.dispatch_id,
                exc,
            )
            return False
        with self._lock:
            capability.state = CapabilityState.CLOSED
            capability.token = None
            self._closing.pop(capability.dispatch_id, None)
            self._lock.notify_all()
        return True

    def _finalize(
        self,
        dispatch_id: str,
        document: dict[str, Any],
        cut_off: int,
        reason: CloseReason,
        closed_at: datetime,
    ) -> None:
        """Write the window closed with its final notice (section 6.2 step 4). Once the write
        commits, a control read waiting meanwhile answers (:meth:`ReportOutbox.notice`): the
        host's cursor may be past the notice's control sequence already, and its next read
        then releases the window's reservation (section 6.6) without waiting for an event."""
        document["final"] = {
            "control_seq": document["last_seq"]["control"],
            "progress_seq": document["last_seq"]["progress"],
            "cut_off": cut_off,
            "closed_at": format_time(closed_at),
            "reason": reason.value,
        }
        with self._store.transaction():
            self._store.execute(
                "UPDATE capabilities SET state = 'closed', updated_at = ?, document = ? "
                "WHERE dispatch_id = ?",
                (format_time(closed_at), self._text(document), dispatch_id),
            )
            self._store.after_commit(self._outbox.notice)

    # --- the capability document ------------------------------------------------------

    def _read(self, dispatch_id: str) -> dict[str, Any]:
        row = self._store.query_one(
            "SELECT document FROM capabilities WHERE dispatch_id = ?", (dispatch_id,)
        )
        if row is None:
            raise ReportStoreError(f"dispatch {dispatch_id} has no stored capability")
        return decode_canonical_json(str(row[0]).encode("utf-8"), "a capability")

    def _put(self, dispatch_id: str, document: Mapping[str, Any]) -> None:
        self._store.execute(
            "UPDATE capabilities SET updated_at = ?, document = ? WHERE dispatch_id = ?",
            (format_time(self._now()), self._text(document), dispatch_id),
        )

    @staticmethod
    def _text(document: Mapping[str, Any]) -> str:
        return canonical_json(document).decode("utf-8")
