"""The worker's capability, its reporting window, and the admission of each report on the
worker socket (R2 sections 6.2, 6.4, 6.6).

A capability is issued at ``open_tools`` for a dispatch whose task reports. Only its SHA-256
is stored; the token lives in this process's memory and in the environment of the task's
commands. Its window goes ``open`` → ``closing`` → ``closed``:

* **open:** reports are admitted, each taking a drain ticket;
* **closing:** the reporting cutoff has passed: the root ended (the launcher's
  ``root_ended``, or the host's ``close_tools``), the effective deadline was reached, or
  the time bound was lost. New reports are refused (``capability_expired``). Tickets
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
its watch.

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
   ``401 capability_expired``, counted late as well. It comes before the speaker, so a
   report from a process the root left behind (section 6.2, "Slot release"), which no
   anchor names once its command ended, is refused as late, not as another dispatch's;
6. the speaker: no anchor, or an anchor of another dispatch: ``403 wrong_turn``;
7. admitted, at the admission instant (the request complete, its speaker attributed): the
   cutoff hook again, then a drain ticket, which only an ``open`` window gives (else
   ``capability_expired``, counted late); then the report is validated: its kind and
   payload (``400``), its size (``413``), the rate, the quotas and the control reserve's
   part (``429``);
8. stored: one transaction writes the outbox row and the counters (``202``); the ticket
   is checked again before it commits.

From step 3 on, every refusal is counted in ``refused_reports``.

A report's counters (received, bytes by part, the last sequences, ``refused_reports``,
``refused_late``) are in its capability's ``document``. Each is written in the same
transaction as the report or refusal it counts, and a write that fails refuses its request
whole (``503``).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, StrEnum
from typing import Any, Self

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_kind import EventKind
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
    ReportConflictError,
    ReportOutbox,
    ReportStoreError,
    StoredReport,
)
from orbital_core.bridges.reports.utils import (
    DRAIN_SECONDS,
    OUTBOX_PROGRESS_SHARE,
    PROGRESS_EVENTS_PER_TASK,
    ReportBounds,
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
    {EventKind.SKILL_LOADED, EventKind.MILESTONE, EventKind.BLOCKER, EventKind.HANDOFF}
)
"""The worker kinds the socket stores. Questions and claims of use come with replies."""

_PART_CODES: Mapping[ReservePart, ErrorCode] = {
    ReservePart.QUESTIONS: ErrorCode.QUESTION_QUOTA_EXHAUSTED,
    ReservePart.BLOCKERS: ErrorCode.BLOCKER_QUOTA_EXHAUSTED,
    ReservePart.HANDOFFS: ErrorCode.HANDOFF_QUOTA_EXHAUSTED,
    ReservePart.STATEMENTS: ErrorCode.STATEMENT_QUOTA_EXHAUSTED,
}
"""The worker-writable parts of the control reserve and their refusals; the system-only
part is never refused (section 6.6)."""

REQUEST_KEYS = frozenset({"task_id", "event_id", "kind", "payload"})


class CapabilityState(StrEnum):
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"


class CloseReason(StrEnum):
    """Why a window closed; the final notice names it."""

    ROOT_ENDED = "root_ended"
    DEADLINE = "deadline"
    CLOSED = "closed"
    TIME_BOUND_LOST = "time_bound_lost"
    EXECUTOR_RESTARTED = "executor_restarted"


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


def _receipt(event_id: str, executor_seq: int) -> dict[str, Any]:
    return {"event_id": event_id, "received": True, "executor_seq": executor_seq}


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


class _CutOffError(Exception):
    """The drain expired the ticket before the report's transaction could commit."""


def _document(dispatch_id: str, task_id: str, opened_at: datetime) -> dict[str, Any]:
    return {
        "dispatch_id": dispatch_id,
        "task_id": task_id,
        "opened_at": format_time(opened_at),
        "received": {"control": 0, "progress": 0},
        "progress_bytes": 0,
        "part_bytes": {part.value: 0 for part in ReservePart},
        "last_seq": {"control": 0, "progress": 0},
        "refused_reports": 0,
        "refused_late": 0,
        "final": None,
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
    """Capabilities, windows and admission over a :class:`ReportOutbox`. Thread-safe; call
    :meth:`startup` once before serving, then :meth:`start` the drain thread."""

    def __init__(
        self,
        outbox: ReportOutbox,
        bounds: ReportBounds,
        *,
        drain_seconds: float = DRAIN_SECONDS,
        cutoff: Callable[[str], CloseReason | None] | None = None,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._outbox = outbox
        self._cutoff = cutoff
        self._store = outbox.store
        self._bounds = bounds
        self._drain_seconds = drain_seconds
        self._now = now
        self._monotonic = monotonic
        self._rate = RateLimiter(bounds.progress_rate, bounds.progress_burst, monotonic)
        self._lock = threading.Condition()
        self._issuing = threading.Lock()
        self._by_dispatch: dict[str, Capability] = {}
        self._by_digest: dict[str, Capability] = {}
        self._closing: dict[str, Capability] = {}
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

    def issue(self, dispatch_id: str, task_id: str) -> str | None:
        """The dispatch's capability, issued and persisted on first call (before
        ``open_tools`` is receipted). ``None`` when an earlier executor process issued it:
        that token is gone and its window was closed at startup."""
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
                        self._text(_document(dispatch_id, task_id, opened_at)),
                    ),
                )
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
            capability = None if token is None else self.lookup(token)
            if capability is None:
                return _refusal(ErrorCode.CAPABILITY_INVALID, "no capability matches the token")
            if request.task_id != capability.task_id:
                return self._refuse(
                    capability, ErrorCode.WRONG_TASK, "the capability is for another task"
                )
            stored = self._outbox.find(request.event_id)
            if stored is not None:
                return self._retry(capability, stored, request)
            self._judge_cutoff(capability)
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
            self._judge_cutoff(capability)
            received_at = self._now()
            ticket = self._admit(capability)
            if ticket is None:
                return self._refuse(
                    capability,
                    ErrorCode.CAPABILITY_EXPIRED,
                    "the reporting window closed before the report was admitted",
                    late=True,
                )
        except ReportStoreError as exc:
            return _unavailable(str(exc))
        try:
            return self._judge(ticket, request, received_at)
        finally:
            self._settle(ticket)

    def _judge_cutoff(self, capability: Capability) -> None:
        """Steps 5 and 7: the cutoff hook (the effective deadline reached, or the time
        bound lost, closes the window), before the window is judged and again at the
        admission instant. Called outside this registry's lock: the hook takes the
        supervisor's."""
        if self._cutoff is None or self.state(capability) is not CapabilityState.OPEN:
            return
        reason = self._cutoff(capability.dispatch_id)
        if reason is not None:
            self.close(capability.dispatch_id, reason)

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
        part = kind.part
        code = None if part is None else _PART_CODES.get(part)
        if part is None or code is None:
            return None
        limit = bounds.part_bytes(part)
        if document["part_bytes"][part.value] + size > limit:
            return _refusal(code, f"a task's {part.value} take at most {limit} bytes")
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

    def _refuse_admitted(self, ticket: Ticket, code: ErrorCode, message: str) -> Admission:
        """A refusal after admission. Once the drain has expired the ticket, the answer is
        the cutoff's, already counted."""
        if not self._settle(ticket):
            return _CUT_OFF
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

    def _lost(self, ticket: Ticket, detail: str) -> Admission:
        """The report's storage failed. In the drain, an admitted report lost counts as
        ``cut_off`` (section 6.2 step 3); while the window is open, the helper is told the
        storage was not confirmed and may send it again."""
        with self._lock:
            if ticket.state is _TicketState.EXPIRED:
                return _CUT_OFF
            capability = ticket.capability
            capability.tickets.discard(ticket)
            if capability.state is CapabilityState.CLOSING:
                ticket.state = _TicketState.EXPIRED
                capability.cut_off += 1
                self._lock.notify_all()
                return _CUT_OFF
            ticket.state = _TicketState.SETTLED
            self._lock.notify_all()
        return _unavailable(detail)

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
        """Write the window closed with its final notice (section 6.2 step 4)."""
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
