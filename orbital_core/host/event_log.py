"""A task's events at the host service (R2 sections 6.1, 6.2, 6.6; D7, D18, D20).

**Appending.** An event gets its task's next ``seq`` (1, 2, 3 ...) in the transaction that
stores it, from its stream's ``latest_seq``, so a task's sequence has no gaps and follows
commit order. Its ``content_sha256`` covers what its origin sent, ``kind`` and ``payload``, so
an identical retry matches whatever the host added: the same event id with the same task and
content is the stored event again (``created`` false); anything else is ``409
event_id_conflict``. A worker event ingested once its task has settled, or once its stream is
``incomplete``, is ``late`` and charged to no part of the control reserve.

**Lifecycle events.** :meth:`EventLog.install` makes the log the store's task observer, so a
task's ``task_accepted`` (its first write), ``skill_evidence`` (its worker skill labels
recorded or changed) and ``task_settled`` (its status final) are stored with the write that
implies them, whichever path writes it. ``session_verified`` follows the launcher's ``init``
record, once per task (:meth:`EventLog.append_once`).

**Ingestion.** :meth:`EventLog.ingest` takes one page of an executor stream (the control
events on ``/x1/state``, the milestones on ``/x1/progress``). Each event is appended with the
executor's ``received_at`` and ``executor_seq``, and the stream's cursor advances in the same
transaction. The cursor is the executor instance's and epoch's: a changed one restarts it at
0, and idempotent appends absorb the repeats. Each task stream an exchange delivered to keeps
its clock offset. A ``skill_loaded`` event that is not late becomes the task's worker
statement, beside the launcher's labels and changing none of them (section 6.4).

**reports_state** (section 6.2 step 5). A stream is ``pending`` from its first event.
:meth:`EventLog.judge` applies the step with what the executor states of the task's dispatch;
a task with nothing to report is ``complete`` when it settles. ``complete`` and
``incomplete`` are final.

**Reads.** :meth:`EventLog.page` reads a task's events after a cursor in one consistent read;
:meth:`EventLog.read` waits up to ``wait`` seconds (D7) on the log's condition, holding no read
across the wait (D20). It returns at once when an actionable event is among the events, when
the page is full, or when the task has settled and nothing more is pending. Readers are woken
once an append commits, and re-check once a second besides.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_state import DispatchState
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_origin import EventOrigin
from orbital_core.bridges.models.event_page import EventPage
from orbital_core.bridges.models.skill_installation import WORKER_SKILL
from orbital_core.bridges.models.task_event import TaskEvent, content_sha256
from orbital_core.bridges.models.task_record import (
    EventSummary,
    ReportsState,
    SkillLabel,
    TaskRecord,
    TerminationState,
    WorkerStatement,
)
from orbital_core.bridges.models.utils import format_time, new_id, parse_time, utc_now
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode
from orbital_core.bridges.reports.report_outbox import OutboxEvent
from orbital_core.host.authority_store import (
    AuthorityStore,
    EventRow,
    EventStreamRow,
    StreamCursor,
)

LOG = logging.getLogger(__name__)

RECHECK_SECONDS = 1.0
"""A waiting read looks again at least this often, besides being woken by each append."""

FINAL_NOTICE_SECONDS = 30.0
"""Section 6.2 step 5: how long after settlement a task's final report sequence may be missing,
while the executor's state stream is delivering, before its reports are ``incomplete``."""

NOTHING_REPORTED = {EventClass.CONTROL.value: 0, EventClass.PROGRESS.value: 0}
"""The final sequence of a task that had nothing to report: no event of either class."""

EXECUTOR_TABLE_FINISHED = 50
"""``GET /v2/operator/executor`` lists every unfinished stream, then this many finished ones."""

COUNTS_FINAL = "counts_final"
"""The stream document's mark that the executor's counts were read after the task's termination
was verified (:meth:`EventLog.judge`): they can no longer change, and no read follows."""

# The causes the host's own messages name in parentheses (``not_started (host_restarted)``,
# ``... (extension_not_propagated)``), which ``task_settled`` gives as its reason.
_NAMED_CAUSES = frozenset(
    {"host_restarted", "launcher_unreachable", "executor_unreachable", "extension_not_propagated"}
)
_CAUSE = re.compile(r"\(([a-z_]+)\)")
# A dispatch the executor acknowledged opening: from here on it must know the dispatch.
_OPENED_STATES = frozenset({DispatchState.OPENED, DispatchState.LAUNCHED, DispatchState.RUNNING})


class EventConflictError(Exception):
    """The event id already names another task's event, or another content
    (``409 event_id_conflict``)."""

    code = ErrorCode.EVENT_ID_CONFLICT


class EventCursorError(ValueError):
    """A read's cursor is past the task's latest event (``400 invalid_request``)."""


@dataclass(frozen=True, slots=True)
class Appended:
    """What an append stored, or found stored: the event, and whether this call stored it."""

    event: TaskEvent
    created: bool


@dataclass(frozen=True, slots=True)
class DispatchReports:
    """What the executor stated of a dispatch's reporting, as the host read it.

    * ``reachable``: false when the executor could not be asked (nothing is known);
    * ``known``: false when the executor holds no such dispatch;
    * ``reports``: the dispatch's ``reports`` document, ``None`` when it keeps none for it.
    """

    reachable: bool
    known: bool = False
    reports: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class StreamRead:
    """A dispatch the reports thread reads at the executor for its task's stream
    (:meth:`EventLog.streams_to_read`).

    ``after_termination``: the task's termination was ``verified`` when the read was chosen.
    The executor counts a refusal before the process that sent it can end, so such a read holds
    every refusal of the task's processes: once it reaches the executor, the counts are final.
    """

    task_id: str
    dispatch_id: str
    after_termination: bool = False


def reports_expected(task: TaskRecord) -> bool:
    """Whether *task* has a reporting stream (section 6.2): a dispatch whose prompt may have
    left, delegated with worker reports. A task delegated with ``--no-worker-reports``, or
    whose prompt never left (:func:`_prompt_never_left`), has nothing to report."""
    return task.worker_reports_enabled and not _prompt_never_left(task)


def _prompt_never_left(task: TaskRecord) -> bool:
    """Whether *task*'s prompt never left: no dispatch was recorded for it, it closed before
    any dispatch opened (``closed``, even holding the dispatch id a transition's first task is
    recorded with), or its delivery is a positive record that the prompt was never released."""
    return (
        task.dispatch_id is None
        or task.dispatch_state is DispatchState.CLOSED
        or task.delivery is DeliveryOutcome.NOT_RELEASED
    )


def settle_reason(task: TaskRecord) -> str | None:
    """``task_settled``'s ``reason`` (section 6.1), for which the record keeps no field.

    For a task whose prompt never left (:func:`_prompt_never_left`: no dispatch recorded,
    closed before any dispatch opened, or never released), the cause the host's
    ``not_started`` message names (``host_restarted``, ``launcher_unreachable``,
    ``executor_unreachable``), else its error code (``stale_selection``,
    ``authority_revoked``, ``selection_held``, ...). For a dispatched task,
    ``extension_not_propagated`` when the host's text on its timeout says so (R1a's IT-15),
    wherever that text follows the executor's own; otherwise ``None``: its error code and
    outcome class say the rest."""
    error = task.error
    if error is None:
        return None
    named = [cause for cause in _CAUSE.findall(error.message) if cause in _NAMED_CAUSES]
    if _prompt_never_left(task):
        return named[0] if named else error.code.value
    if error.code is ErrorCode.EXECUTION_TIMEOUT and "extension_not_propagated" in named:
        return "extension_not_propagated"
    return None


def accepted_payload(task: TaskRecord) -> dict[str, Any]:
    """``task_accepted``'s payload (section 6.1)."""
    return {
        "origin": task.origin.value,
        "follow_up_of": task.follow_up_of,
        "brief_sha256": task.brief_sha256,
        "worker_skill": task.worker_skill.mode.value,
    }


def evidence_payload(task: TaskRecord) -> dict[str, Any]:
    """``skill_evidence``'s payload (section 6.1) from the launcher's three labels. Each is
    ``verified``, ``failed`` or ``not_observed``; ``unverified`` (a name that proves nothing
    about the bytes, section 8.1) is stated as ``not_observed``: no evidence seen."""
    skill = task.worker_skill
    return {
        "skill": WORKER_SKILL,
        "install_id": skill.install_id,
        "installed": _evidence(skill.installed),
        "selected": _evidence(skill.selected),
        "invoked": _evidence(skill.invoked),
    }


def settled_payload(task: TaskRecord) -> dict[str, Any]:
    """``task_settled``'s payload (section 6.1); ``stop`` is ``null`` in R2."""
    return {
        "status": task.status.value,
        "error_code": None if task.error is None else task.error.code.value,
        "outcome_class": None if task.outcome_class is None else task.outcome_class.value,
        "reason": settle_reason(task),
        "stop": None,
    }


def _evidence(label: SkillLabel | None) -> str:
    if label is SkillLabel.VERIFIED:
        return "verified"
    if label is SkillLabel.FAILED:
        return "failed"
    return "not_observed"


def _labels(task: TaskRecord) -> tuple[SkillLabel | None, ...] | None:
    skill = task.worker_skill
    if not skill.labelled:
        return None
    return (skill.installed, skill.selected, skill.invoked)


def _new_document() -> dict[str, Any]:
    """A stream's own counts (section 6.2), kept in its row's document.

    * ``bytes``: the events' logical bytes by where they are charged: each part of the control
      reserve, ``progress``, and ``late`` (reclaimable, like progress);
    * ``progress_events``; ``ingested``: the events the executor delivered, by class;
    * ``late``: events ingested while ``reports_state`` was ``incomplete``;
    * the executor's counts as last read: ``received`` by class, ``refused_reports``,
      ``refused_late``; from its final notice, ``cut_off`` and ``final_sequence``;
    * ``reason``: why the reports are ``incomplete``;
    * ``clock``: the offset of the executor's clock measured at the last exchange that
      delivered an event of the task (section 7.2).
    """
    return {
        "bytes": {},
        "progress_events": 0,
        "ingested": {EventClass.CONTROL.value: 0, EventClass.PROGRESS.value: 0},
        "late": 0,
        "received": None,
        "refused_reports": 0,
        "refused_late": 0,
        "cut_off": 0,
        "final_sequence": None,
        "reason": None,
        "clock": None,
    }


def _counted(
    document: Mapping[str, Any], event: TaskEvent, part: ReservePart | None, size: int
) -> dict[str, Any]:
    """*document* with *event* counted: its logical bytes where they are charged, the
    progress count, and for an event the executor delivered, its class's ingested count."""
    counted = dict(document)
    where = "late" if event.late else (part.value if part is not None else "progress")
    charged = dict(counted.get("bytes") or {})
    charged[where] = int(charged.get(where, 0)) + size
    counted["bytes"] = charged
    if event.event_class is EventClass.PROGRESS:
        counted["progress_events"] = int(counted.get("progress_events", 0)) + 1
    if event.origin.relayed:
        ingested = dict(counted.get("ingested") or {})
        name = event.event_class.value
        ingested[name] = int(ingested.get(name, 0)) + 1
        counted["ingested"] = ingested
    return counted


def _clock(
    executor_time: object, sent_ns: int, received_ns: int, now: datetime
) -> dict[str, Any] | None:
    """The offset of the executor's clock against the host's, from one exchange: the
    executor's ``executor_time`` against the midpoint of the host's send and receive times,
    within half the round trip (section 7.2); ``None`` without a readable time."""
    if not isinstance(executor_time, str):
        return None
    try:
        stamp = parse_time(executor_time, "executor_time")
    except ValueError:
        return None
    midpoint_ns = (sent_ns + received_ns) / 2
    offset_ns = stamp.timestamp() * 1_000_000_000 - midpoint_ns
    return {
        "offset_ms": round(offset_ns / 1_000_000),
        "uncertainty_ms": math.ceil(max(0, received_ns - sent_ns) / 2 / 1_000_000),
        "measured_at": format_time(now),
    }


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


class EventLog:
    """Every task's events and streams on the authority store; see the module's text."""

    def __init__(
        self,
        store: AuthorityStore,
        *,
        host_instance_id: str,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._instance_id = host_instance_id
        self._clock = clock
        self._monotonic = monotonic
        self._condition = threading.Condition()
        self._version = 0
        self._closed = False

    @property
    def host_instance_id(self) -> str:
        return self._instance_id

    def install(self) -> None:
        """Become the store's task observer (the lifecycle events)."""
        self._store.set_task_observer(self.observe_task)

    def close(self) -> None:
        """Stop: every waiting read returns what it has, and later reads do not wait. The
        observer stays, so a task written while the service stops still gets its events."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    # --- appending ------------------------------------------------------------------------

    def append(
        self,
        task: TaskRecord,
        kind: EventKind,
        payload: Mapping[str, Any],
        *,
        event_id: str | None = None,
        received_at: datetime | None = None,
        executor_seq: int | None = None,
    ) -> Appended:
        """Store one event of *task*, in the caller's transaction or in one of its own.

        *event_id* is the origin's; a host event chooses its own here. *received_at* and
        *executor_seq* are the executor's receipt of a worker or executor event. Raises
        :class:`EventConflictError` when the id names another task's event or another
        content, and ``ValueError`` when the event is not valid for its kind."""
        chosen = new_id() if event_id is None else event_id
        digest = content_sha256(kind, payload)
        store = self._store
        with store.transaction():
            found = store.event(chosen)
            if found is not None:
                if found.task_id != task.task_id or found.content_sha256 != digest:
                    raise EventConflictError(
                        f"Event {chosen} is stored for another task or with another content."
                    )
                return Appended(TaskEvent.from_dict(found.document), created=False)
            stream = store.event_stream(task.task_id) or self._new_stream(task)
            incomplete = stream.reports_state == ReportsState.INCOMPLETE.value
            late = kind.origin is EventOrigin.WORKER and (task.is_settled or incomplete)
            now = self._clock()
            event = TaskEvent(
                task_id=task.task_id,
                event_id=chosen,
                kind=kind,
                seq=stream.latest_seq + 1,
                at=now,
                payload=dict(payload),
                received_at=received_at,
                executor_seq=executor_seq,
                claude_session_id=task.claude_session_id,
                selection_revision=task.selection_revision,
                late=late,
            )
            part = None if late else kind.part
            size = event.logical_bytes
            store.insert_event(
                EventRow(
                    task_id=task.task_id,
                    seq=event.seq,
                    event_id=chosen,
                    kind=kind.value,
                    event_class=kind.event_class.value,
                    part=None if part is None else part.value,
                    executor_seq=executor_seq,
                    ingested_at=now,
                    late=late,
                    compacted=False,
                    content_sha256=digest,
                    logical_bytes=size,
                    document=event.to_dict(),
                )
            )
            document = _counted(stream.document, event, part, size)
            if incomplete and kind.origin.relayed:
                document["late"] = _count(document.get("late")) + 1
            store.put_event_stream(
                replace(stream, latest_seq=event.seq, updated_at=now, document=document)
            )
            store.after_commit(self._wake)
        return Appended(event, created=True)

    def append_once(
        self, task: TaskRecord, kind: EventKind, payload: Mapping[str, Any]
    ) -> Appended | None:
        """Append a host event of *kind* unless *task* already has one (``session_verified``
        is published once per task); ``None`` when it had."""
        with self._store.transaction():
            if self._store.has_event(task.task_id, kind.value):
                return None
            return self.append(task, kind, payload)

    def observe_task(self, previous: TaskRecord | None, task: TaskRecord) -> None:
        """The store's task observer, inside the transaction that stores *task*: the lifecycle
        events the write implies (section 6.1), in this order."""
        if previous is None:
            self.append(task, EventKind.TASK_ACCEPTED, accepted_payload(task))
        labels = _labels(task)
        if labels is not None and (previous is None or _labels(previous) != labels):
            self.append(task, EventKind.SKILL_EVIDENCE, evidence_payload(task))
        if task.is_settled and (previous is None or not previous.is_settled):
            self.append(task, EventKind.TASK_SETTLED, settled_payload(task))
            if not reports_expected(task):
                self._finish(task.task_id, ReportsState.COMPLETE, None, NOTHING_REPORTED)

    def _new_stream(self, task: TaskRecord) -> EventStreamRow:
        return EventStreamRow(
            task_id=task.task_id,
            engagement_id=task.engagement_id,
            latest_seq=0,
            earliest_retained_seq=1,
            reports_state=ReportsState.PENDING.value,
            updated_at=self._clock(),
            document=_new_document(),
        )

    # --- ingestion ------------------------------------------------------------------------

    def cursor(self, stream: EventClass) -> int:
        """Where the next read of the executor's *stream* starts (its last ``executor_seq``)."""
        found = self._store.stream_cursor(stream.value)
        return 0 if found is None else found.last_executor_seq

    def ingest(
        self, stream: EventClass, page: Mapping[str, Any], *, sent_ns: int, received_ns: int
    ) -> int:
        """Ingest one page of the executor's *stream* (``/x1/state`` for the control class,
        ``/x1/progress`` for milestones) and return the cursor to read from next.

        *sent_ns* and *received_ns* are the host's clock when the request left and the answer
        arrived. Raises ``ValueError`` for a page that is not well formed; nothing of it is
        ingested then. An event naming a task the host does not hold, or reusing another
        event's id, is logged and passed over: the stream never stops behind it."""
        instance_id = page.get("instance_id")
        epoch = page.get("epoch")
        items = page.get("events")
        if not isinstance(instance_id, str) or not isinstance(epoch, str):
            raise ValueError("the executor's page names no instance and epoch")
        if not isinstance(items, list):
            raise ValueError("the executor's page has no events list")
        events = [
            OutboxEvent.from_dict(item, f"events[{index}]") for index, item in enumerate(items)
        ]
        previous = 0
        for event in events:
            if event.event_class is not stream:
                raise ValueError(f"a {event.kind.value} event is not on the {stream.value} stream")
            if event.executor_seq <= previous:
                raise ValueError("the executor's page is not in executor_seq order")
            previous = event.executor_seq
        now = self._clock()
        clock = _clock(page.get("executor_time"), sent_ns, received_ns, now)
        store = self._store
        with store.transaction():
            found = store.stream_cursor(stream.value)
            if found is not None and (found.instance_id, found.epoch) != (instance_id, epoch):
                # Another executor instance or epoch: read its stream from the start.
                store.put_stream_cursor(StreamCursor(stream.value, instance_id, epoch, 0, now))
                return 0
            after = 0 if found is None else found.last_executor_seq
            last = after
            delivered: set[str] = set()
            for event in events:
                if event.executor_seq <= after:
                    continue
                last = event.executor_seq
                if self._ingest_one(event):
                    delivered.add(event.task_id)
            if clock is not None:
                for task_id in sorted(delivered):
                    self._note_clock(task_id, clock)
            store.put_stream_cursor(StreamCursor(stream.value, instance_id, epoch, last, now))
        return last

    def _ingest_one(self, event: OutboxEvent) -> bool:
        store = self._store
        task = store.task(event.task_id)
        if task is None:
            LOG.warning(
                "event %s names task %s, which the host does not hold; passed over",
                event.event_id,
                event.task_id,
            )
            return False
        try:
            appended = self.append(
                task,
                event.kind,
                event.payload,
                event_id=event.event_id,
                received_at=event.received_at,
                executor_seq=event.executor_seq,
            )
        except EventConflictError:
            LOG.warning(
                "event %s of task %s reuses another event's id; passed over",
                event.event_id,
                event.task_id,
            )
            return False
        if appended.created and event.kind is EventKind.SKILL_LOADED and not appended.event.late:
            self._record_statement(task, appended.event)
        return True

    def _record_statement(self, task: TaskRecord, event: TaskEvent) -> None:
        """A ``skill_loaded`` statement that is not late becomes the task's worker statement;
        the latest wins, and a task without a worker skill keeps only the event (section
        6.4)."""
        if task.worker_skill.mode is WorkerSkillMode.DISABLED:
            return
        payload = event.payload
        statement = WorkerStatement(
            event.event_id, payload["skill"], payload["revision"], payload["install_id"]
        )
        current = self._store.task(task.task_id)
        if current is None:
            return
        self._store.put_task(
            current.with_changes(
                worker_skill=replace(current.worker_skill, worker_statement=statement)
            )
        )

    def _note_clock(self, task_id: str, clock: Mapping[str, Any]) -> None:
        stream = self._store.event_stream(task_id)
        if stream is not None:
            self._store.put_event_stream(
                replace(stream, document={**stream.document, "clock": dict(clock)})
            )

    # --- reports_state --------------------------------------------------------------------

    def streams_to_read(self) -> list[StreamRead]:
        """The dispatches the reports thread reads at the executor, of tasks with a reporting
        stream (:func:`reports_expected`): each unfinished stream (to judge it), and each of
        the most recently finished ones until a read chosen after the task's termination was
        ``verified`` has reached the executor (:class:`StreamRead`). While the termination is
        ``pending`` or ``unverified``, a process of the task may still run and be refused, so
        the counts may still grow."""
        store = self._store
        with store.reading():
            streams = store.pending_event_streams() + store.finished_event_streams(
                EXECUTOR_TABLE_FINISHED
            )
            tasks = [store.task(stream.task_id) for stream in streams]
        found: list[StreamRead] = []
        for stream, task in zip(streams, tasks, strict=True):
            if task is None or task.dispatch_id is None or not reports_expected(task):
                continue
            pending = stream.reports_state == ReportsState.PENDING.value
            verified = task.termination.state is TerminationState.VERIFIED
            if pending or not verified or not stream.document.get(COUNTS_FINAL):
                found.append(StreamRead(task.task_id, task.dispatch_id, verified))
        return found

    def judge(
        self,
        task_id: str,
        read: DispatchReports,
        *,
        delivering: bool,
        after_termination: bool = False,
    ) -> ReportsState:
        """Section 6.2 step 5 for *task_id*'s stream, from what the executor stated of its
        dispatch (*read*) and whether the executor's state stream has delivered anything in
        the last 30 s (*delivering*). The executor's counts are kept whenever it was read; a
        stream already ``complete`` or ``incomplete`` keeps its state, and the final sequence
        and cut-off that decided it. A read chosen after the task's termination was verified
        (*after_termination*, :class:`StreamRead`) that reached the executor makes the counts
        final: the stream is not read again."""
        store = self._store
        with store.transaction():
            stream = store.event_stream(task_id)
            task = store.task(task_id)
            if stream is None or task is None:
                return ReportsState.PENDING
            document = dict(stream.document)
            reports = read.reports if read.reachable and read.known else None
            state = ReportsState(stream.reports_state)
            if reports is not None:
                counts = _executor_counts(reports)
                if state is not ReportsState.PENDING:
                    # A finished stream keeps the final sequence and cut-off that decided it.
                    counts.pop("final_sequence", None)
                    counts.pop("cut_off", None)
                document.update(counts)
            if after_termination and read.reachable:
                # Every refusal was counted before the last process ended; a dispatch the
                # executor no longer holds has nothing more to count either.
                document[COUNTS_FINAL] = True
            reason: str | None = None
            if state is ReportsState.PENDING:
                state, reason = self._decide(task, read, reports, delivering)
                if state is ReportsState.COMPLETE and document.get("final_sequence") is None:
                    document["final_sequence"] = dict(NOTHING_REPORTED)
                document["reason"] = reason
            if state.value != stream.reports_state or document != stream.document:
                store.put_event_stream(
                    replace(
                        stream,
                        reports_state=state.value,
                        updated_at=self._clock()
                        if state.value != stream.reports_state
                        else stream.updated_at,
                        document=document,
                    )
                )
                store.after_commit(self._wake)
            return state

    def _decide(
        self,
        task: TaskRecord,
        read: DispatchReports,
        reports: Mapping[str, Any] | None,
        delivering: bool,
    ) -> tuple[ReportsState, str | None]:
        if read.reachable and not read.known:
            # The executor no longer holds a dispatch it acknowledged opening: what it held
            # is lost (a restored or replaced store).
            opened = task.dispatch_state in _OPENED_STATES or task.is_settled
            if opened:
                return ReportsState.INCOMPLETE, "executor_restarted"
            return ReportsState.PENDING, None
        if read.reachable and (reports is None or reports.get("capability") == "none"):
            # The executor holds no capability for the dispatch: no report was admitted.
            return (ReportsState.COMPLETE if task.is_settled else ReportsState.PENDING), None
        final = None if reports is None else reports.get("final")
        if isinstance(final, Mapping):
            if final.get("reason") == "executor_restarted":
                return ReportsState.INCOMPLETE, "executor_restarted"
            if _count(final.get("cut_off")) > 0:
                return ReportsState.INCOMPLETE, "cut_off"
            if self._caught_up(final):
                return ReportsState.COMPLETE, None
            return ReportsState.PENDING, None
        settled_at = task.settled_at
        if (
            settled_at is not None
            and delivering
            and self._clock() - settled_at >= timedelta(seconds=FINAL_NOTICE_SECONDS)
        ):
            return ReportsState.INCOMPLETE, "final_sequence_missing"
        return ReportsState.PENDING, None

    def _caught_up(self, final: Mapping[str, Any]) -> bool:
        """Whether both cursors are at or past the final notice's sequences: each class is
        served in ``executor_seq`` order without gaps, so every event of the class up to the
        cursor has been ingested."""
        for stream, key in (
            (EventClass.CONTROL, "control_seq"),
            (EventClass.PROGRESS, "progress_seq"),
        ):
            if self.cursor(stream) < _count(final.get(key)):
                return False
        return True

    def _finish(
        self,
        task_id: str,
        state: ReportsState,
        reason: str | None,
        final_sequence: Mapping[str, int] | None,
    ) -> None:
        store = self._store
        with store.transaction():
            stream = store.event_stream(task_id)
            if stream is None or stream.reports_state != ReportsState.PENDING.value:
                return
            document = dict(stream.document)
            if final_sequence is not None:
                document["final_sequence"] = dict(final_sequence)
            document["reason"] = reason
            store.put_event_stream(
                replace(
                    stream, reports_state=state.value, updated_at=self._clock(), document=document
                )
            )
            store.after_commit(self._wake)

    # --- reads ----------------------------------------------------------------------------

    def page(self, task_id: str, after: int, limit: int) -> EventPage | None:
        """*task_id*'s events after *after* (at most *limit*) and where its stream is, read
        together (section 7.1); ``None`` for a task the host does not hold. Raises
        :class:`EventCursorError` for a cursor past the task's latest event."""
        store = self._store
        with store.reading():
            task = store.task(task_id)
            if task is None:
                return None
            stream = store.event_stream(task_id)
            rows = store.events_after(task_id, after, limit)
        latest = 0 if stream is None else stream.latest_seq
        if after > latest:
            raise EventCursorError(
                f"The cursor {after} is past task {task_id}'s latest event ({latest})."
            )
        events = tuple(TaskEvent.from_dict(row.document) for row in rows)
        return EventPage(
            task_id=task_id,
            host_instance_id=self._instance_id,
            events=events,
            next_after=events[-1].seq if events else after,
            earliest_retained_seq=1 if stream is None else stream.earliest_retained_seq,
            latest_seq=latest,
            gaps=(),
            task_status=task.status,
            settled=task.is_settled,
            reports_state=_reports_state(task, stream),
            actionable=tuple(event.event_id for event in events if event.actionable),
        )

    def read(self, task_id: str, *, after: int, limit: int, wait: float) -> EventPage | None:
        """:meth:`page`, waiting up to *wait* seconds until an actionable event is among the
        events, the page is full, or the task has settled with nothing more pending (D7)."""
        deadline = self._monotonic() + max(0.0, wait)
        while True:
            with self._condition:
                version = self._version
            page = self.page(task_id, after, limit)
            if page is None or wait <= 0 or _ends_wait(page, limit):
                return page
            with self._condition:
                remaining = deadline - self._monotonic()
                if remaining <= 0 or self._closed:
                    return page
                if self._version == version:
                    self._condition.wait(min(remaining, RECHECK_SECONDS))

    def _wake(self) -> None:
        with self._condition:
            self._version += 1
            self._condition.notify_all()

    def summary(self, task_id: str) -> EventSummary | None:
        """The record's ``events`` (section 6.5), from its stream; ``None`` without one."""
        stream = self._store.event_stream(task_id)
        return None if stream is None else _summary(stream)

    def with_events(self, task: TaskRecord) -> TaskRecord:
        """*task* as it is read: its ``events`` summary and its ``refused_reports``, from its
        stream, which keeps them (``put_task`` is not called once per event)."""
        stream = self._store.event_stream(task.task_id)
        if stream is None:
            return task
        return task.with_changes(
            events=_summary(stream),
            refused_reports=_count(stream.document.get("refused_reports")),
        )

    def executor_tasks(self) -> list[dict[str, Any]]:
        """``GET /v2/operator/executor``'s ``tasks``: every unfinished stream, then the
        :data:`EXECUTOR_TABLE_FINISHED` most recently finished, each with the executor's
        counts as last read beside the host's."""
        store = self._store
        with store.reading():
            streams = store.pending_event_streams() + store.finished_event_streams(
                EXECUTOR_TABLE_FINISHED
            )
        return [_table_entry(stream) for stream in streams]


def _executor_counts(reports: Mapping[str, Any]) -> dict[str, Any]:
    """What the host keeps of a dispatch's ``reports`` (section 6.2): the counts, and from
    the final notice once written, ``cut_off`` and the final sequence by class."""
    counts: dict[str, Any] = {
        "refused_reports": _count(reports.get("refused_reports")),
        "refused_late": _count(reports.get("refused_late")),
    }
    received = reports.get("received")
    if isinstance(received, Mapping):
        counts["received"] = {
            name: _count(received.get(name))
            for name in (EventClass.CONTROL.value, EventClass.PROGRESS.value)
        }
    final = reports.get("final")
    if isinstance(final, Mapping):
        counts["cut_off"] = _count(final.get("cut_off"))
        counts["final_sequence"] = {
            EventClass.CONTROL.value: _count(final.get("control_seq")),
            EventClass.PROGRESS.value: _count(final.get("progress_seq")),
        }
    return counts


def _reports_state(task: TaskRecord, stream: EventStreamRow | None) -> ReportsState:
    if stream is not None:
        return ReportsState(stream.reports_state)
    # No stream: nothing was ever recorded for the task (it predates R2's events).
    return ReportsState.COMPLETE if task.is_settled else ReportsState.PENDING


def _summary(stream: EventStreamRow) -> EventSummary:
    document = stream.document
    final = document.get("final_sequence")
    state = ReportsState(stream.reports_state)
    return EventSummary(
        latest_seq=stream.latest_seq,
        earliest_retained_seq=stream.earliest_retained_seq,
        late=_count(document.get("late")),
        reports_state=state,
        final_sequence=dict(final) if isinstance(final, Mapping) else None,
        cut_off=_count(document.get("cut_off")),
        refused_late=_count(document.get("refused_late")),
    )


def _table_entry(stream: EventStreamRow) -> dict[str, Any]:
    document = stream.document
    return {
        "task_id": stream.task_id,
        "received": document.get("received"),
        "ingested": document.get("ingested"),
        "reports_state": stream.reports_state,
        "reason": document.get("reason"),
        "final_sequence": document.get("final_sequence"),
        "cut_off": _count(document.get("cut_off")),
        "refused_reports": _count(document.get("refused_reports")),
        "refused_late": _count(document.get("refused_late")),
    }


def _ends_wait(page: EventPage, limit: int) -> bool:
    return (
        bool(page.actionable)
        or len(page.events) >= limit
        or (page.settled and page.reports_state is not ReportsState.PENDING)
    )
