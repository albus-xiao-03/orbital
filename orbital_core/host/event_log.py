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
recorded or changed), ``task_deferred`` (its record's deferral for capacity begun, or its
reason changed), ``task_settled`` (its status final) and ``termination`` (its termination
established, ``verified`` or ``unverified``, as the record states it) are stored with the write
that implies them, whichever path writes it. ``session_verified`` follows the launcher's
``init`` record, once per task (:meth:`EventLog.append_once`); ``deadline_reached`` is stored
once per deadline, by whichever observer sees it first (:meth:`EventLog.append_unless`).

**Ingestion.** :meth:`EventLog.ingest` takes one page of an executor stream (the control
events on ``/x1/state``, the milestones on ``/x1/progress``). Each event is appended with the
executor's ``received_at`` and ``executor_seq``, and the stream's cursor advances in the same
transaction. The cursor is the executor store's (its ``instance_id``): another store's stream
is read from 0, while a new epoch of the same store (the executor restarted) keeps it, unless
the epoch began (``epoch_start_seq``) below the cursor: the store was restored from a copy, and
is read on from where the epoch began. Every event it wrote since is above that, and none the
host has deleted comes back as new (its outbox keeps every row). No stream is judged from the
cursor alone: each task's is judged on its own (section 6.2). Each task stream an exchange
delivered to keeps its clock offset. A ``skill_loaded`` event that is not late becomes the
task's worker statement, beside the launcher's labels and changing none of them (section 6.4).

**Questions and replies** (section 6.3). A ``question`` stored for the first time becomes its
row: ``open``, holding one of its task's question shares unless it is late. It is ``answered``
once a reply to it is accepted, and holds no share once its reply's ``reply_acknowledged`` is
ingested or its task settles. :meth:`EventLog.accept_reply` stores a reply with its ``reply``
event (at most 65 KiB as stored) and its receipt at ``accepted``. The receipt events the
executor relays (``reply_served``, ``reply_acknowledged``, ``reply_not_delivered``,
``reply_redelivery_refused``) and the worker's ``reply_used`` raise the receipt's levels, or
record a refusal beside them, in the transaction that appends them.
:meth:`EventLog.forward_answered` records what the executor answered the reply's
``deliver_reply``; :meth:`EventLog.import_reply` and :meth:`EventLog.merge_receipt` take what
the executor's own receipt states (section 7.2). Levels only rise: each is recorded once, a
level the executor established at the executor's time of it.

**Claims** (section 6.5, R2-07). Each worker report is counted in its stream's ``claims`` in
the transaction that takes it in, whether it is stored or pruned on its arrival: in
``reports``, a question also in ``questions``, and a hand-off as the latest ``handoff`` (its
event, sequence, objective and reason) and, when it states the objective met, as the latest
``claimed``. A question of the task that becomes ``answered`` (its reply accepted or imported,
or the question stored with its reply already held) is counted in ``answered``. Nothing is
counted once the stream is ``complete``: its claims are then final. Only reports the executor
admitted before its cutoff reach the host, and retention changes none of the counts, so
:meth:`EventLog.with_events` shows the task's ``worker_claims`` and ``discrepancy`` from them
on every read, provisional while its ``reports_state`` is ``pending`` or ``incomplete``. A
claim never changes the task's outcome.

**reports_state** (section 6.2 step 5). A stream is ``pending`` from its first event.
:meth:`EventLog.judge` applies the step with what the executor states of the task's dispatch;
a task with nothing to report is ``complete`` when it settles. ``complete`` and
``incomplete`` are final, and the transaction that makes a stream final releases its task's
reservation in the capacity ledger (section 6.6, D18; :mod:`orbital_core.host.report_capacity`).

**Retention** (section 6.6, D16). An event is stored only when it fits the task events'
logical capacity (:meth:`CapacityLedger.shortfall <orbital_core.host.report_capacity.
CapacityLedger.shortfall>`). When it does not, reclamation frees room in the transaction that
would store it, in order and until it fits: the progress events of settled tasks and the late
events are deleted, oldest first, and their sequences kept as gaps of their streams; the
control events of settled tasks whose stream is final are reduced to summaries in their
records, which count nothing; the acknowledged question and reply pairs of the tasks holding a
reservation are compacted, their summaries charged to it and the reply's body cleared (its row
keeps the receipt and what binds it). A progress or late event that still does not fit is
pruned on its arrival: its ``seq`` is assigned and kept as a gap. A control event that still
does not fit is refused ``storage_unavailable`` and recorded as ``event_store_full`` in the
timeline. From 90 % of the payload budget, each commit that ingests events is followed by the
first step, until the usage is below 90 %. A compacted event is stored as its summary and served
rebuilt from its row: its sequence, ids and kind unchanged, each text field ``null``, a
compacted reply with its receipt. When R1a D15's pruning reduces a task's record to its
tombstone, its events go too once its stream is final: they are deleted, its replies' bodies
cleared (their rows keep the receipts and what binds them), and its stream's
``earliest_retained_seq`` passes its ``latest_seq``; an event the executor relays for it later
is passed over.

**Reads.** :meth:`EventLog.page` reads a task's events after a cursor in one consistent read.
A page lists as ``gaps`` the sequences within its span that the host no longer holds, and an
empty page moves its cursor past those that follow it; a cursor below the task's retained
events is ``410 cursor_expired`` (:class:`EventCursorExpiredError`), naming where to resume.
:meth:`EventLog.read` waits up to ``wait`` seconds (D7) on the log's condition, holding no read
across the wait (D20). It returns at once when an actionable event is among the events, when
the page is full, or when the task has settled and nothing more is pending. Readers are woken
once an append commits, and re-check once a second besides. :meth:`EventLog.read_receipt`
waits the same way for a reply's receipt to change.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_state import DispatchState
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_origin import EventOrigin
from orbital_core.bridges.models.event_page import EventPage
from orbital_core.bridges.models.executor_command import DeliveryRefusal
from orbital_core.bridges.models.launcher_command import CommandReceipt, ReceiptState
from orbital_core.bridges.models.objective_statement import ObjectiveStatement
from orbital_core.bridges.models.receipt_level import ReceiptLevel
from orbital_core.bridges.models.reply_receipt import (
    REPLY_EVENT_LIMIT,
    ExecutorReplyReceipt,
    Forwarding,
    ForwardingState,
    ReplyReceipt,
    ReplyRequest,
)
from orbital_core.bridges.models.skill_installation import WORKER_SKILL
from orbital_core.bridges.models.task_event import (
    PAYLOAD_FIELDS,
    PayloadTooLargeError,
    TaskEvent,
    content_sha256,
)
from orbital_core.bridges.models.task_record import (
    EventSummary,
    ReportsState,
    SkillLabel,
    TaskRecord,
    TerminationState,
    WorkerStatement,
)
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import (
    canonical_json,
    format_time,
    new_id,
    optional_time,
    parse_time,
    sha256_hex,
    utc_now,
)
from orbital_core.bridges.models.worker_claims import WorkerClaims
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode
from orbital_core.bridges.reports.report_outbox import OutboxEvent
from orbital_core.host.authority_store import (
    AuthorityStore,
    EventRow,
    EventSize,
    EventStreamRow,
    QuestionRow,
    ReplyRow,
    StorageUnavailableError,
    StreamCursor,
)
from orbital_core.host.report_capacity import SUMMARIES, CapacityLedger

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

RECLAIM_BATCH = 64
"""Reclamation reads its candidates this many at a time (section 6.6)."""

PRUNE_MARK_PERCENT = 90
"""Section 6.6: from this share of the payload budget, each commit that ingests events is
followed by reclamation's first step, until the logical usage is below it."""

TOMBSTONED = "tombstoned_at"
"""The stream document's mark that its task's events were deleted with its record's tombstone
(R1a D15, R2 section 6.6), and when."""

EXECUTOR_STREAM_RESTORED = "executor_stream_restored"
"""The timeline record of an executor store restored from a copy (R2 L427): a new epoch of the
same store began below what the host had ingested from it. The stream, the store, the epoch,
the host's cursor and the epoch's start, where the reading resumes."""

EVENT_STORE_FULL = "event_store_full"
"""The timeline record of a control event refused because it did not fit even after
reclamation (section 6.6): ids and sizes, for the operator; never shown to a client."""

QUESTION_OPEN = "open"
QUESTION_ANSWERED = "answered"
"""A question's row is ``open`` until a reply to it is accepted or imported, then ``answered``
(section 6.3)."""

CLAIMS = "claims"
"""The stream document's count of the worker's claims (section 6.5): ``reports``,
``questions``, ``answered``, the latest ``handoff`` (``event_id``, ``seq``, ``objective``,
``reason``) and the latest hand-off that stated the objective met (``claimed``: ``event_id``,
``seq``)."""

DISCREPANT_STATUSES = frozenset({TaskStatus.FAILED, TaskStatus.TIMED_OUT})
"""The verified outcomes that contradict a claim that the objective is met (section 6.5). An
unknown outcome (``communication_error``) contradicts nothing, and a ``rejected`` task never
ran."""

RECEIPT_EVENT_KINDS = (
    EventKind.REPLY_SERVED,
    EventKind.REPLY_ACKNOWLEDGED,
    EventKind.REPLY_NOT_DELIVERED,
    EventKind.REPLY_REDELIVERY_REFUSED,
    EventKind.REPLY_USED,
)
"""The events that change a reply's receipt once stored: the executor's receipts and the
worker's statement of use (section 6.3)."""

_CONFLICT = "the executor holds this reply id bound to other fields"

# The causes the host's own messages name in parentheses (``not_started (host_restarted)``,
# ``... (extension_not_propagated)``), which ``task_settled`` gives as its reason.
_NAMED_CAUSES = frozenset(
    {
        "host_restarted",
        "launcher_unreachable",
        "executor_unreachable",
        "extension_not_propagated",
        "report_capacity",
    }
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


class EventCursorExpiredError(Exception):
    """A read's cursor is below the events the host retains for the task: they were deleted
    with its record's tombstone (R2 section 6.6, R1a D15; ``410 cursor_expired``). The read
    resumes from *earliest_retained_seq* - 1, at the host *host_instance_id*."""

    code = ErrorCode.CURSOR_EXPIRED

    def __init__(self, message: str, *, earliest_retained_seq: int, host_instance_id: str) -> None:
        super().__init__(message)
        self.earliest_retained_seq = earliest_retained_seq
        self.host_instance_id = host_instance_id


class ReplyConflictError(Exception):
    """The reply id is bound to another engagement, task, question or body: by an event of that
    id, or by the executor's receipt (``409 reply_id_conflict``, D19)."""

    code = ErrorCode.REPLY_ID_CONFLICT


@dataclass(frozen=True, slots=True)
class Appended:
    """What an append stored, or found stored: the event, and whether this call stored it. A
    *pruned* event was given its ``seq`` and pruned on its arrival (section 6.6): a progress or
    late event without room, kept only as a gap of its stream, so nothing follows from it."""

    event: TaskEvent
    created: bool
    pruned: bool = False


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


def termination_payload(task: TaskRecord, now: datetime) -> dict[str, Any]:
    """``termination``'s payload (section 6.1), as *task*'s record states it: the state, when
    it was established (*now* where the record keeps no time, as for ``unverified``), the
    leftovers ended, and ``sides`` (R3's, ``null`` in R2)."""
    termination = task.termination
    return {
        "state": termination.state.value,
        "at": format_time(termination.at or now),
        "leftovers_ended": termination.leftovers_ended,
        "sides": None if termination.sides is None else dict(termination.sides),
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
      reserve, ``summaries`` (compacted pairs, section 6.6), ``progress``, and ``late``
      (reclaimable, like progress);
    * once retention has acted on the stream (section 6.6): ``gaps``, the sequences no longer
      stored, as ascending, disjoint ``[first, last]`` ranges; the counts ``pruned`` (deleted by
      reclamation), ``pruned_on_arrival``, ``reduced`` and ``compacted_pairs``;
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


def _never() -> bool:
    return False


def _pruned_on_arrival(document: Mapping[str, Any], event: TaskEvent) -> dict[str, Any]:
    """*document* with *event* pruned on its arrival (section 6.6): counted as it arrived,
    none of its bytes stored, its ``seq`` a gap, and counted in ``pruned_on_arrival``."""
    counted = _with_gaps(_counted(document, event, None, 0), (event.seq,))
    counted["pruned_on_arrival"] = _count(counted.get("pruned_on_arrival")) + 1
    return counted


def _with_gaps(document: Mapping[str, Any], seqs: Iterable[int]) -> dict[str, Any]:
    """*document* with *seqs* among its stream's ``gaps``: ascending, disjoint, merged
    ``[first, last]`` ranges (section 6.6)."""
    added = [(seq, seq) for seq in seqs]
    copied = dict(document)
    if not added:
        return copied
    ranges = [(int(first), int(last)) for first, last in document.get("gaps") or ()]
    merged: list[list[int]] = []
    for first, last in sorted(ranges + added):
        if merged and first <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], last)
        else:
            merged.append([first, last])
    copied["gaps"] = merged
    return copied


def _ranges(value: object) -> list[tuple[int, int]]:
    """A stream document's ``gaps`` as ``(first, last)`` pairs, ascending."""
    if not isinstance(value, list):
        return []
    found: list[tuple[int, int]] = []
    for item in value:
        if isinstance(item, list) and len(item) == 2:
            first, last = item
            if isinstance(first, int) and isinstance(last, int):
                found.append((first, last))
    return sorted(found)


def _past_gaps(after: int, ranges: Sequence[tuple[int, int]]) -> int:
    """Where an empty page's cursor moves (section 6.6): past the gaps that follow *after*."""
    cursor = after
    for first, last in ranges:
        if first <= cursor + 1 <= last:
            cursor = last
    return cursor


def _gaps_within(
    ranges: Sequence[tuple[int, int]], after: int, next_after: int
) -> tuple[tuple[int, int], ...]:
    """The gaps a page shows: *ranges* within (*after*, *next_after*], clipped to them."""
    return tuple(
        (max(first, after + 1), min(last, next_after))
        for first, last in ranges
        if last > after and first <= next_after
    )


def _bucket(row: EventRow) -> str:
    """Where *row*'s logical bytes are counted in its stream's document (``bytes``)."""
    if row.late:
        return "late"
    if row.compacted:
        return SUMMARIES
    return row.part if row.part is not None else EventClass.PROGRESS.value


def _document_bytes(document: Mapping[str, Any]) -> int:
    return len(canonical_json(document))


def _summary_document(event: TaskEvent, body_bytes: int | None) -> dict[str, Any]:
    """A compacted event's stored document (sections 6.1, 6.6): what its envelope holds that
    its row's columns do not, and its payload's summary: each text field ``null``, the kind's
    other fields kept, and the digest and size of what it said. A reply keeps its own body's
    digest, its size from its row (*body_bytes*); any other kind, its payload's canonical
    JSON's."""
    fields = PAYLOAD_FIELDS[event.kind]
    payload: dict[str, Any] = {
        name: None if spec.text else event.payload[name] for name, spec in fields.items()
    }
    if event.kind is EventKind.REPLY:
        body = event.payload.get("body")
        if body_bytes is None:
            body_bytes = len(body.encode("utf-8")) if isinstance(body, str) else 0
        payload["body_bytes"] = body_bytes
    else:
        canonical = canonical_json(dict(event.payload))
        payload["body_sha256"] = sha256_hex(canonical)
        payload["body_bytes"] = len(canonical)
    return {
        "at": format_time(event.at),
        "received_at": optional_time(event.received_at),
        "claude_session_id": event.claude_session_id,
        "selection_revision": event.selection_revision,
        "payload": payload,
    }


def _stored_event(row: EventRow, reply: ReplyRow | None = None) -> TaskEvent:
    """*row*'s event as it is served: its envelope as stored, or for a compacted event (section
    6.6), rebuilt from its row's columns and its summary; a compacted reply shows its receipt
    from *reply*, its row, when given."""
    if not row.compacted:
        return TaskEvent.from_dict(row.document)
    document = row.document
    payload = dict(document["payload"])
    if reply is not None:
        payload["receipt"] = _compact_receipt(reply)
    received = document.get("received_at")
    return TaskEvent(
        task_id=row.task_id,
        event_id=row.event_id,
        kind=EventKind(row.kind),
        seq=row.seq,
        at=parse_time(document["at"], "summary.at"),
        payload=payload,
        received_at=None if received is None else parse_time(received, "summary.received_at"),
        executor_seq=row.executor_seq,
        claude_session_id=document.get("claude_session_id"),
        selection_revision=document.get("selection_revision"),
        late=row.late,
        compacted=True,
    )


def _compact_receipt(reply: ReplyRow) -> dict[str, Any]:
    """What a compacted reply's summary shows of its receipt (section 6.6): its level, when
    each level was reached, and its served count."""
    receipt = ReplyReceipt.from_dict(reply.document)
    return {
        "level": receipt.level.value,
        "levels": {level.value: record.get("at") for level, record in receipt.levels.items()},
        "served_count": receipt.served_count,
    }


class EventLog:
    """Every task's events and streams on the authority store; see the module's text."""

    def __init__(
        self,
        store: AuthorityStore,
        *,
        host_instance_id: str,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        capacity: CapacityLedger | None = None,
        floor: Callable[[], bool] | None = None,
    ) -> None:
        """*capacity* bounds what the events hold (section 6.6); without it, nothing is
        reclaimed. *floor* tells whether the host store's volume is below its free-space floor:
        progress and late events are then pruned on arrival, and nothing is reduced or
        compacted."""
        self._store = store
        self._capacity = capacity
        self._floor = floor or _never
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
        max_bytes: int | None = None,
    ) -> Appended:
        """Store one event of *task*, in the caller's transaction or in one of its own.

        *event_id* is the origin's; a host event chooses its own here. *received_at* and
        *executor_seq* are the executor's receipt of a worker or executor event. *max_bytes*
        bounds the event as stored, envelope included (a reply's 65 KiB, section 6.6). Raises
        :class:`EventConflictError` when the id names another task's event or another
        content, :class:`PayloadTooLargeError` past *max_bytes*, and ``ValueError`` when the
        event is not valid for its kind; nothing is stored then."""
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
                return Appended(self._stored(found), created=False)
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
            if max_bytes is not None and size > max_bytes:
                raise PayloadTooLargeError(
                    f"a {kind.value} event is at most {max_bytes} bytes as stored, envelope "
                    f"included; this one would be {size}"
                )
            fits = self._make_room(task.task_id, event, part, size)
            # Reclamation may have rewritten this task's stream (its gaps and counts).
            stream = store.event_stream(task.task_id) or stream
            if fits:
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
            else:
                document = _pruned_on_arrival(stream.document, event)
            if incomplete and kind.origin.relayed:
                document["late"] = _count(document.get("late")) + 1
            if stream.reports_state != ReportsState.COMPLETE.value:
                # Section 6.5: each report counted once, as it arrives, whatever retention
                # does to it later; a complete stream's claims are final.
                document = _claimed(document, event)
            store.put_event_stream(
                replace(stream, latest_seq=event.seq, updated_at=now, document=document)
            )
            store.after_commit(self._wake)
        return Appended(event, created=True, pruned=not fits)

    # --- retention (section 6.6, D16) -----------------------------------------------------

    def _make_room(
        self, task_id: str, event: TaskEvent, part: ReservePart | None, size: int
    ) -> bool:
        """Whether *event* (*size* logical bytes, drawing on *part*) fits, once reclamation has
        freed what it needs in this transaction (see the module's text). ``False`` for a
        progress or late event still without room, or arriving while the store's volume is
        below its free-space floor, which is pruned on its arrival; a control event still
        without room is refused with :class:`StorageUnavailableError`, and
        ``event_store_full`` is recorded once the transaction has rolled back. Below the floor
        only deletion makes room: reduction and compaction pause."""
        floor = self._floor()
        prunable = part is None
        if prunable and floor:
            return False
        ledger = self._capacity
        if ledger is None:
            return True
        missing = ledger.shortfall(task_id, size, part)
        if missing == 0:
            return True
        missing -= self._delete_reclaimable(missing)
        if missing > 0 and not floor:
            missing -= self._reduce_settled(missing)
        if missing > 0 and not floor:
            missing = self._compact_pairs(ledger, task_id, size, part)
        if missing <= 0:
            return True
        if prunable:
            return False
        store = self._store
        stored = store.event_bytes()
        store.after_rollback(partial(self._record_full, task_id, event.kind, size, missing, stored))
        raise StorageUnavailableError(
            f"the task events have no room for a {event.kind.value} event of task {task_id} "
            f"({size} bytes, {missing} more needed)"
        )

    def _delete_reclaimable(self, wanted: int) -> int:
        """Reclamation's first step: delete the progress events of settled tasks and the late
        events, oldest first, until *wanted* bytes are freed or none is left; each task's
        deleted sequences become gaps of its stream. The bytes freed."""
        store = self._store
        freed = 0
        while freed < wanted:
            batch = store.prunable_events(RECLAIM_BATCH)
            if not batch:
                break
            chosen: list[EventSize] = []
            planned = freed
            for item in batch:
                chosen.append(item)
                planned += item.logical_bytes
                if planned >= wanted:
                    break
            freed += store.delete_events([item.ingest_seq for item in chosen])
            by_task: dict[str, list[EventSize]] = {}
            for item in chosen:
                by_task.setdefault(item.task_id, []).append(item)
            for task_id, items in by_task.items():
                removed: dict[str, int] = {}
                for item in items:
                    bucket = "late" if item.late else "progress"
                    removed[bucket] = removed.get(bucket, 0) + item.logical_bytes
                self._note_stream(
                    task_id,
                    removed=removed,
                    gaps=[item.seq for item in items],
                    counts={"pruned": len(items)},
                )
        if freed:
            store.after_commit(self._wake)
        return freed

    def _reduce_settled(self, wanted: int) -> int:
        """Reclamation's second step: reduce the control events of settled tasks whose stream
        is final to summaries in their records, which count 0 bytes, oldest first, until
        *wanted* bytes are freed or none is left; a reply's body is cleared with its event. The
        bytes freed."""
        store = self._store
        freed = 0
        while freed < wanted:
            rows = store.reducible_events(RECLAIM_BATCH)
            if not rows:
                break
            chosen: list[EventRow] = []
            for row in rows:
                chosen.append(row)
                freed += row.logical_bytes
                if freed >= wanted:
                    break
            replies = store.replies_of(
                [row.event_id for row in chosen if row.kind == EventKind.REPLY.value]
            )
            removed: dict[str, dict[str, int]] = {}
            for row in chosen:
                if row.compacted:
                    document = row.document
                else:
                    reply = replies.get(row.event_id)
                    body_bytes = None if reply is None else reply.body_bytes
                    document = _summary_document(_stored_event(row), body_bytes)
                store.compact_event(row, document, 0)
                if row.kind == EventKind.REPLY.value:
                    store.clear_reply_body(row.event_id)
                buckets = removed.setdefault(row.task_id, {})
                buckets[_bucket(row)] = buckets.get(_bucket(row), 0) + row.logical_bytes
            for task_id, buckets in removed.items():
                count = sum(1 for row in chosen if row.task_id == task_id)
                self._note_stream(task_id, removed=buckets, counts={"reduced": count})
        if freed:
            store.after_commit(self._wake)
        return freed

    def _compact_pairs(
        self, ledger: CapacityLedger, task_id: str, size: int, part: ReservePart | None
    ) -> int:
        """Reclamation's third step: compact acknowledged question and reply pairs, oldest
        first, of the tasks holding a reservation whose charged events pass R (the event's own
        task counted with the event), until the event fits or none is left (section 6.6, D16).
        Never an unanswered question, a pair not acknowledged, ``reply_used``, blockers,
        hand-offs, receipts or lifecycle events. What is still missing."""
        after = 0
        while True:
            missing = ledger.shortfall(task_id, size, part)
            if missing == 0:
                return 0
            limit = ledger.sizes.reservation
            charged = size if part is not None else 0
            over = [
                held
                for held, used in ledger.held_use().items()
                if used + (charged if held == task_id else 0) > limit
            ]
            found = self._next_pair(over, after) if over else None
            if found is None:
                return missing
            after, reply = found
            self._compact_pair(reply)

    def _next_pair(self, task_ids: Sequence[str], after: int) -> tuple[int, ReplyRow] | None:
        """The oldest reply of *task_ids* after the key *after* whose receipt has
        ``acknowledged`` and whose pair is not compacted yet, with its key; ``None`` when none
        is left. A reply ``used`` without ``acknowledged`` is passed over."""
        store = self._store
        while True:
            rows = store.acknowledged_replies(task_ids, after, RECLAIM_BATCH)
            if not rows:
                return None
            for key, reply in rows:
                if ReplyReceipt.from_dict(reply.document).has(ReceiptLevel.ACKNOWLEDGED):
                    return key, reply
            after = rows[-1][0]

    def _compact_pair(self, reply: ReplyRow) -> None:
        """Compact *reply*'s question and reply events, whichever the host holds uncompacted,
        to their summaries, charged to the task's ``summaries``; clear the reply's body. Its
        row keeps its receipt and what binds it (D19)."""
        store = self._store
        removed: dict[str, int] = {}
        added: dict[str, int] = {}
        for event_id, body_bytes in (
            (reply.question_event_id, None),
            (reply.event_id, reply.body_bytes),
        ):
            row = store.event(event_id)
            if row is None or row.compacted or row.task_id != reply.task_id:
                continue
            document = _summary_document(_stored_event(row), body_bytes)
            summary = _document_bytes(document)
            store.compact_event(row, document, summary)
            removed[_bucket(row)] = removed.get(_bucket(row), 0) + row.logical_bytes
            target = "late" if row.late else SUMMARIES
            added[target] = added.get(target, 0) + summary
        store.clear_reply_body(reply.reply_id)
        self._note_stream(
            reply.task_id, removed=removed, added=added, counts={"compacted_pairs": 1}
        )
        store.after_commit(self._wake)

    def _note_stream(
        self,
        task_id: str,
        *,
        removed: Mapping[str, int],
        added: Mapping[str, int] | None = None,
        gaps: Iterable[int] = (),
        counts: Mapping[str, int] | None = None,
    ) -> None:
        """Keep *task_id*'s stream document in step with what retention did to its events: the
        bytes *removed* from and *added* to its buckets, new *gaps*, and its *counts*."""
        store = self._store
        stream = store.event_stream(task_id)
        if stream is None:
            return
        document = _with_gaps(stream.document, gaps)
        charged = dict(document.get("bytes") or {})
        for bucket, size in removed.items():
            charged[bucket] = max(0, _count(charged.get(bucket)) - size)
        for bucket, size in (added or {}).items():
            charged[bucket] = _count(charged.get(bucket)) + size
        document["bytes"] = charged
        for name, number in (counts or {}).items():
            document[name] = _count(document.get(name)) + number
        store.put_event_stream(replace(stream, document=document))

    def _prune_above_mark(self) -> None:
        """Section 6.6: from :data:`PRUNE_MARK_PERCENT` of the payload budget, after a commit
        that ingested events, reclamation's first step runs until the logical usage is below
        it; not at the floor, where nothing is written that can wait."""
        ledger = self._capacity
        if ledger is None or self._floor():
            return
        mark = ledger.sizes.budget * PRUNE_MARK_PERCENT // 100
        store = self._store
        try:
            with store.transaction():
                stored = store.event_bytes()
                if stored >= mark:
                    self._delete_reclaimable(stored - mark + 1)
        except StorageUnavailableError as exc:
            LOG.warning("settled progress above the pruning mark was not pruned: %s", exc)

    def _record_full(
        self, task_id: str, kind: EventKind, size: int, missing: int, stored: int
    ) -> None:
        """Record ``event_store_full`` for a control event refused for want of room, once its
        transaction has rolled back (section 6.6): ids and sizes only."""
        store = self._store
        with store.transaction():
            store.record(
                EVENT_STORE_FULL,
                self._clock(),
                epoch=store.current_epoch(),
                subject=task_id,
                detail={"kind": kind.value, "bytes": size, "missing": missing, "stored": stored},
            )

    def _stored(self, row: EventRow) -> TaskEvent:
        """*row*'s event as it is served (:func:`_stored_event`), a compacted reply's with its
        receipt."""
        reply = None
        if row.compacted and row.kind == EventKind.REPLY.value:
            reply = self._store.reply(row.event_id)
        return _stored_event(row, reply)

    def append_once(
        self, task: TaskRecord, kind: EventKind, payload: Mapping[str, Any]
    ) -> Appended | None:
        """Append a host event of *kind* unless *task* already has one (``session_verified``
        is published once per task); ``None`` when it had."""
        with self._store.transaction():
            if self._store.has_event(task.task_id, kind.value):
                return None
            return self.append(task, kind, payload)

    def append_unless(
        self,
        task: TaskRecord,
        kind: EventKind,
        payload: Mapping[str, Any],
        *,
        same: tuple[str, ...],
    ) -> Appended | None:
        """Append a host event of *kind* unless *task* already has one whose payload agrees
        with *payload* on the fields *same* (section 6.1: one ``deadline_reached`` per
        deadline, one ``termination`` per state). ``None`` when it had, or when the task's
        events went with its record (its tombstone, R1a D15). A summary keeps every field
        that is not text, so a reduced event still counts."""
        store = self._store
        with store.transaction():
            stream = store.event_stream(task.task_id)
            if stream is not None and stream.document.get(TOMBSTONED) is not None:
                return None
            for row in store.events_of(task.task_id, (kind.value,)):
                found = row.document.get("payload")
                if isinstance(found, Mapping) and all(
                    found.get(name) == payload.get(name) for name in same
                ):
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
        deferred = task.deferred
        if deferred is not None and (
            previous is None
            or previous.deferred is None
            or previous.deferred.reason is not deferred.reason
        ):
            # Section 6.6: a deferral for capacity begun, or its reason changed.
            self.append(task, EventKind.TASK_DEFERRED, deferred.to_dict())
        if task.is_settled and (previous is None or not previous.is_settled):
            self.append(task, EventKind.TASK_SETTLED, settled_payload(task))
            for question in self._store.questions_holding(task.task_id):
                # A question holds its share until its reply is acknowledged or its task ends.
                self._store.update_question(replace(question, holds_share=False))
            if not reports_expected(task):
                self._finish(task.task_id, ReportsState.COMPLETE, None, NOTHING_REPORTED)
        termination = task.termination
        if termination.state is not TerminationState.PENDING and (
            previous is None or previous.termination.state is not termination.state
        ):
            # Section 6.1: whether every process of the task ended, as its record states it;
            # never implied by the settlement or by the reporting cutoff.
            self.append_unless(
                task,
                EventKind.TERMINATION,
                termination_payload(task, self._clock()),
                same=("state",),
            )
        if task.response_pruned and (previous is None or not previous.response_pruned):
            # R1a D15's tombstone: the events go too, once the stream is final.
            self._tombstone(task.task_id)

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
        start = page.get("epoch_start_seq")
        with store.transaction():
            found = store.stream_cursor(stream.value)
            if found is not None and found.instance_id != instance_id:
                # Another executor store: its stream is read from the start. Each task stream
                # the earlier store left unfinished is judged on its own (section 6.2).
                store.put_stream_cursor(StreamCursor(stream.value, instance_id, epoch, 0, now))
                return 0
            # The same store, its epoch new after a restart or not: the cursor holds, unless
            # the new epoch began below it.
            after = 0 if found is None else found.last_executor_seq
            if (
                found is not None
                and found.epoch != epoch
                and isinstance(start, int)
                and not isinstance(start, bool)
                and 0 <= start < after
            ):
                # The store restored from a copy: read on from where its epoch began, below
                # every event it wrote since; this page, read above the cursor, is read again.
                store.put_stream_cursor(StreamCursor(stream.value, instance_id, epoch, start, now))
                store.record(
                    EXECUTOR_STREAM_RESTORED,
                    now,
                    epoch=store.current_epoch(),
                    detail={
                        "stream": stream.value,
                        "instance_id": instance_id,
                        "executor_epoch": epoch,
                        "ingested": after,
                        "epoch_start_seq": start,
                    },
                )
                LOG.warning(
                    "the executor's %s stream began its epoch at sequence %d, below the %d the "
                    "host ingested from the same store (restored from a copy): read on from %d",
                    stream.value,
                    start,
                    after,
                    start,
                )
                return start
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
        if last > after:
            self._prune_above_mark()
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
        stream = store.event_stream(event.task_id)
        if stream is not None and stream.document.get(TOMBSTONED) is not None:
            LOG.info(
                "event %s of task %s arrived after the task's events were pruned with its "
                "record; passed over",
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
        if appended.pruned:
            # Pruned on its arrival (section 6.6): a gap of its stream, nothing more.
            return True
        if appended.created and event.kind is EventKind.SKILL_LOADED and not appended.event.late:
            self._record_statement(task, appended.event)
        if appended.created and event.kind is EventKind.QUESTION:
            self._store_question(appended.event)
        if appended.created and event.kind in RECEIPT_EVENT_KINDS:
            self._receipt_event(appended.event)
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

    # --- questions and replies ------------------------------------------------------------

    def _store_question(self, event: TaskEvent) -> None:
        """A ``question`` stored for the first time becomes its row (section 6.3): ``open``,
        holding one of its task's question shares unless it is late. A reply the host already
        holds for it (imported after a restore, before the question was ingested again) makes
        it ``answered``, holding no share once that reply was acknowledged."""
        store = self._store
        reply = store.reply_to(event.event_id)
        acknowledged = reply is not None and ReplyReceipt.from_dict(reply.document).has(
            ReceiptLevel.ACKNOWLEDGED
        )
        store.insert_question(
            QuestionRow(
                event_id=event.event_id,
                task_id=event.task_id,
                seq=event.seq,
                state=QUESTION_OPEN if reply is None else QUESTION_ANSWERED,
                holds_share=not event.late and not acknowledged,
                document={},
            )
        )
        if reply is not None:
            self._count_answered(event.task_id)

    def _count_answered(self, task_id: str) -> None:
        """A question of *task_id* has just become ``answered``: counted in its stream's
        claims (section 6.5), in the caller's transaction, unless the stream is ``complete``,
        whose claims are final."""
        store = self._store
        stream = store.event_stream(task_id)
        if stream is None or stream.reports_state == ReportsState.COMPLETE.value:
            return
        claims = dict(stream.document.get(CLAIMS) or {})
        claims["answered"] = _count(claims.get("answered")) + 1
        store.put_event_stream(replace(stream, document={**stream.document, CLAIMS: claims}))

    def _receipt_event(self, event: TaskEvent) -> None:
        """A receipt event just stored (:data:`RECEIPT_EVENT_KINDS`), applied to its reply's
        receipt in the same transaction; once the receipt has ``acknowledged``, the question's
        share is released (an acknowledgement of another digest is a refusal and releases
        nothing). One naming a reply the host does not hold for its task stays an event only,
        which an import of that reply applies (:meth:`import_reply`)."""
        store = self._store
        reply_id = event.payload["reply_id"]
        row = store.reply(reply_id)
        if row is None or row.task_id != event.task_id:
            LOG.info(
                "event %s names reply %s, which the host does not hold for task %s",
                event.event_id,
                reply_id,
                event.task_id,
            )
            return
        receipt = _with_event(ReplyReceipt.from_dict(row.document), event, self._clock())
        self._put_receipt(row, receipt)
        if receipt.has(ReceiptLevel.ACKNOWLEDGED):
            self._release_share(row.question_event_id)

    def _release_share(self, question_event_id: str) -> None:
        question = self._store.question(question_event_id)
        if question is not None and question.holds_share:
            self._store.update_question(replace(question, holds_share=False))

    def accept_reply(
        self, task: TaskRecord, request: ReplyRequest, engagement_id: str, command_id: str
    ) -> tuple[TaskEvent, ReplyReceipt]:
        """Accept *request* for *task* (section 6.3), in the caller's transaction: its ``reply``
        event, whose id is the reply id, at most :data:`REPLY_EVENT_LIMIT` bytes as stored; its
        row with its body and its receipt at ``accepted``, the forward carried by *command_id*
        not yet confirmed; its question ``answered``. The caller has applied the closure rules
        and recorded the ``deliver_reply``. Raises :class:`PayloadTooLargeError` for an event
        over its bound and :class:`ReplyConflictError` when the reply id names another event;
        nothing is stored then."""
        store = self._store
        payload = {
            "question_event_id": request.question_event_id,
            "reply_id": request.reply_id,
            "body": request.body,
            "body_sha256": request.body_sha256,
        }
        with store.transaction():
            try:
                appended = self.append(
                    task,
                    EventKind.REPLY,
                    payload,
                    event_id=request.reply_id,
                    max_bytes=REPLY_EVENT_LIMIT,
                )
            except EventConflictError:
                raise ReplyConflictError(
                    f"The reply id {request.reply_id} already names another event."
                ) from None
            event = appended.event
            receipt = ReplyReceipt(
                reply_id=request.reply_id,
                task_id=task.task_id,
                engagement_id=engagement_id,
                question_event_id=request.question_event_id,
                body_sha256=request.body_sha256,
                body_bytes=request.body_bytes,
                levels={ReceiptLevel.ACCEPTED: {"at": format_time(event.at)}},
                forwarding=Forwarding(ForwardingState.UNCONFIRMED, command_id),
            )
            store.insert_reply(
                ReplyRow(
                    reply_id=request.reply_id,
                    engagement_id=engagement_id,
                    task_id=task.task_id,
                    question_event_id=request.question_event_id,
                    event_id=event.event_id,
                    body_sha256=request.body_sha256,
                    body_bytes=request.body_bytes,
                    level=receipt.level.value,
                    accepted_at=event.at,
                    body=request.body,
                    document=receipt.to_dict(),
                )
            )
            question = store.question(request.question_event_id)
            if question is not None:
                if question.state != QUESTION_ANSWERED:
                    self._count_answered(task.task_id)
                store.update_question(replace(question, state=QUESTION_ANSWERED))
            store.after_commit(self._wake)
        return event, receipt

    def forward_answered(self, reply_id: str, answer: CommandReceipt) -> ReplyReceipt | None:
        """Record what the executor answered the reply's ``deliver_reply`` (sections 6.2, 6.3),
        once, in one transaction with what it implies. ``applied``: the forward confirmed,
        ``reply_forwarded`` appended and ``forwarded`` recorded at the executor's
        ``stored_at``, with the served count its receipt states. ``history_unknown``: the
        reply's outcome is unknown. Any other answer, or a receipt bound to other fields (a
        conflict, never a match): the forward refused with its reason; a
        ``reply_redelivery_refused`` imports the stronger facts of the executor's receipt, and
        a ``reply_id_conflict`` is recorded beside the levels. An answer ``applying``, or one
        to a forward already decided, changes nothing; ``None`` for a reply the host does not
        hold."""
        store = self._store
        with store.transaction():
            row = store.reply(reply_id)
            if row is None:
                return None
            receipt = ReplyReceipt.from_dict(row.document)
            if (
                receipt.forwarding.state is not ForwardingState.UNCONFIRMED
                or answer.state is ReceiptState.APPLYING
            ):
                return receipt
            now = self._clock()
            executor = _carried_receipt(answer.detail)
            conflict = executor is not None and executor.bound != _bound(receipt)
            if answer.state is ReceiptState.APPLIED and not conflict:
                task = store.task(row.task_id)
                if task is not None:
                    self.append(task, EventKind.REPLY_FORWARDED, {"reply_id": reply_id})
                stored_at = now if executor is None else executor.stored_at
                confirmed = Forwarding(ForwardingState.CONFIRMED, answer.command_id, None, now)
                receipt = replace(receipt, forwarding=confirmed).with_level(
                    ReceiptLevel.FORWARDED, {"at": format_time(stored_at)}
                )
                if executor is not None:
                    receipt = receipt.with_served_count(executor.served_count, now)
            else:
                reason = (
                    DeliveryRefusal.REPLY_ID_CONFLICT.value
                    if conflict
                    else answer.reason or answer.state.value
                )
                state = (
                    ForwardingState.UNKNOWN
                    if reason == DeliveryRefusal.HISTORY_UNKNOWN.value
                    else ForwardingState.REFUSED
                )
                forwarding = Forwarding(state, answer.command_id, reason, now)
                receipt = replace(receipt, forwarding=forwarding)
                if reason == DeliveryRefusal.REPLY_ID_CONFLICT.value:
                    receipt = receipt.with_refusal("reply_id_conflict", _CONFLICT, now)
                elif reason == DeliveryRefusal.REDELIVERY_REFUSED.value and executor is not None:
                    receipt = _with_executor_receipt(receipt, executor, now)
                    if receipt.has(ReceiptLevel.ACKNOWLEDGED):
                        self._release_share(row.question_event_id)
            self._put_receipt(row, receipt)
            return receipt

    def forward_unknown(self, reply_id: str, command_id: str, reason: str) -> ReplyReceipt | None:
        """Record that the reply's forward can no longer be learned (sections 6.2, 6.3): the
        executor has no record of its command and is not the incarnation and epoch it was
        recorded under, so the absence proves nothing; the reply's outcome is unknown and the
        forward is never sent again. A forward already decided is left as it is; ``None`` for
        a reply the host does not hold."""
        store = self._store
        with store.transaction():
            row = store.reply(reply_id)
            if row is None:
                return None
            receipt = ReplyReceipt.from_dict(row.document)
            if receipt.forwarding.state is not ForwardingState.UNCONFIRMED:
                return receipt
            unknown = Forwarding(ForwardingState.UNKNOWN, command_id, reason, self._clock())
            receipt = replace(receipt, forwarding=unknown)
            self._put_receipt(row, receipt)
            return receipt

    def import_reply(
        self,
        task: TaskRecord,
        request: ReplyRequest,
        engagement_id: str,
        executor: ExecutorReplyReceipt,
    ) -> ReplyReceipt:
        """Import the executor's receipt for *request*, a reply the host does not hold
        (sections 6.3, 7.2): the reply's row, bound to the request's fields, with its body;
        ``accepted`` at the import's time and what the receipt states (``forwarded`` at its
        ``stored_at``, ``served``, ``acknowledged``), the receipt kept in ``imported``, the
        forward ``confirmed`` with no command of this host's (``forwards`` 0). The task's
        receipt events already stored for the reply apply as they would have; its question,
        when the host holds it, becomes ``answered``. No event is appended: this is evidence
        about a reply whose events the host's store lost. The caller has found no other reply
        to the question. Raises :class:`ReplyConflictError` when the receipt is bound to other
        fields or the host holds the reply id."""
        bound = (
            engagement_id,
            task.task_id,
            request.question_event_id,
            request.reply_id,
            request.body_sha256,
            request.body_bytes,
        )
        if executor.bound != bound:
            raise ReplyConflictError(
                f"The executor holds reply {request.reply_id} bound to another engagement, "
                "task, question or body."
            )
        store = self._store
        with store.transaction():
            if store.reply(request.reply_id) is not None:
                raise ReplyConflictError(f"The host already holds reply {request.reply_id}.")
            now = self._clock()
            receipt = ReplyReceipt(
                reply_id=request.reply_id,
                task_id=task.task_id,
                engagement_id=engagement_id,
                question_event_id=request.question_event_id,
                body_sha256=request.body_sha256,
                body_bytes=request.body_bytes,
                levels={ReceiptLevel.ACCEPTED: {"at": format_time(now)}},
                forwarding=Forwarding(ForwardingState.CONFIRMED, None, None, now),
                forwards=0,
            )
            receipt = _with_executor_receipt(receipt, executor, now)
            kinds = tuple(kind.value for kind in RECEIPT_EVENT_KINDS)
            for stored in store.events_of(task.task_id, kinds):
                event = self._stored(stored)
                if event.payload.get("reply_id") == request.reply_id:
                    receipt = _with_event(receipt, event, now)
            store.insert_reply(
                ReplyRow(
                    reply_id=request.reply_id,
                    engagement_id=engagement_id,
                    task_id=task.task_id,
                    question_event_id=request.question_event_id,
                    event_id=request.reply_id,
                    body_sha256=request.body_sha256,
                    body_bytes=request.body_bytes,
                    level=receipt.level.value,
                    accepted_at=now,
                    body=request.body,
                    document=receipt.to_dict(),
                )
            )
            question = store.question(request.question_event_id)
            if question is not None:
                if question.state != QUESTION_ANSWERED:
                    self._count_answered(task.task_id)
                held = question.holds_share and not receipt.has(ReceiptLevel.ACKNOWLEDGED)
                store.update_question(replace(question, state=QUESTION_ANSWERED, holds_share=held))
            store.after_commit(self._wake)
        return receipt

    def merge_receipt(self, reply_id: str, executor: ExecutorReplyReceipt) -> ReplyReceipt | None:
        """The host's receipt for *reply_id* with the stronger facts the executor's receipt
        states (section 6.3: a duplicate returns the strongest durable facts about the
        original), kept in ``imported`` when it adds any. A receipt bound to other fields is a
        conflict, never a match: it is recorded once beside the levels and adds nothing. The
        forward's state is the forwarder's to learn, by the command's id. ``None`` for a reply
        the host does not hold."""
        store = self._store
        with store.transaction():
            row = store.reply(reply_id)
            if row is None:
                return None
            receipt = ReplyReceipt.from_dict(row.document)
            now = self._clock()
            if executor.bound != _bound(receipt):
                kinds = {refusal["kind"] for refusal in receipt.refusals}
                if "reply_id_conflict" not in kinds:
                    receipt = receipt.with_refusal("reply_id_conflict", _CONFLICT, now)
            else:
                receipt = _with_executor_receipt(receipt, executor, now)
                if receipt.has(ReceiptLevel.ACKNOWLEDGED):
                    self._release_share(row.question_event_id)
            self._put_receipt(row, receipt)
            return receipt

    def _put_receipt(self, row: ReplyRow, receipt: ReplyReceipt) -> None:
        """Store *receipt* as *row*'s, with its level, waking the receipt's readers once the
        write commits; an unchanged receipt is not written."""
        document = receipt.to_dict()
        if document == row.document:
            return
        self._store.update_reply(replace(row, level=receipt.level.value, document=document))
        self._store.after_commit(self._wake)

    def reply_receipt(self, task_id: str, reply_id: str) -> ReplyReceipt | None:
        """*task_id*'s receipt for *reply_id*; ``None`` when the host holds no such reply for
        that task (section 7.1)."""
        row = self._store.reply(reply_id)
        if row is None or row.task_id != task_id:
            return None
        return ReplyReceipt.from_dict(row.document)

    def read_receipt(self, task_id: str, reply_id: str, *, wait: float) -> ReplyReceipt | None:
        """:meth:`reply_receipt`, waiting up to *wait* seconds for the receipt to change from
        what it was when the read began (section 7.1); like :meth:`read`, no read is held
        across the wait."""
        deadline = self._monotonic() + max(0.0, wait)
        first: dict[str, Any] | None = None
        while True:
            with self._condition:
                version = self._version
            receipt = self.reply_receipt(task_id, reply_id)
            if receipt is None or wait <= 0:
                return receipt
            current = receipt.to_dict()
            if first is None:
                first = current
            elif current != first:
                return receipt
            with self._condition:
                remaining = deadline - self._monotonic()
                if remaining <= 0 or self._closed:
                    return receipt
                if self._version == version:
                    self._condition.wait(min(remaining, RECHECK_SECONDS))

    def note_served(self, page: EventPage) -> None:
        """Record when the coordinator was first served each question on *page*
        (``served_to_coordinator_at``, section 6.3), in a transaction of its own: the agent
        gateway's reads call this, the operator's do not. A store that cannot be written loses
        the note, never the read."""
        questions = [event for event in page.events if event.kind is EventKind.QUESTION]
        if not questions:
            return
        store = self._store
        now = format_time(self._clock())
        try:
            with store.transaction():
                for event in questions:
                    row = store.question(event.event_id)
                    if row is not None and "served_to_coordinator_at" not in row.document:
                        document = {**row.document, "served_to_coordinator_at": now}
                        store.update_question(replace(row, document=document))
        except StorageUnavailableError as exc:
            LOG.warning("a question's first serve to the coordinator was not recorded: %s", exc)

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
                if state.value != stream.reports_state:
                    self._release(task_id, state)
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
        cursor has been ingested. A store restored from a copy moves the cursor down to where
        its new epoch began (:meth:`ingest`), below every event it has written since; the
        windows it closed at its start state ``executor_restarted`` in their final notices,
        judged before this is asked."""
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
            self._release(task_id, state)

    def _release(self, task_id: str, state: ReportsState) -> None:
        """*task_id*'s stream became final (*state*) in this transaction: its reservation in
        the capacity ledger is released with it (section 6.6, D18), and a record pruned while
        the stream was pending has its tombstone completed (:meth:`_tombstone`)."""
        if state is ReportsState.PENDING:
            return
        if self._capacity is not None:
            self._capacity.release(task_id, self._clock(), state.value)
        task = self._store.task(task_id)
        if task is not None and task.response_pruned:
            self._tombstone(task_id)

    def _tombstone(self, task_id: str) -> None:
        """R1a D15's tombstone for *task_id*'s events (R2 section 6.6), in the transaction that
        prunes its record or makes its stream final, whichever is later: its events are
        deleted and its replies' bodies cleared (their rows keep their receipts and what binds
        them), and its stream's ``earliest_retained_seq`` passes its ``latest_seq``, so that a
        read from before it is ``410 cursor_expired``. A stream still pending keeps its
        events; one already tombstoned is left as it is."""
        store = self._store
        stream = store.event_stream(task_id)
        if stream is None or stream.reports_state == ReportsState.PENDING.value:
            return
        if stream.document.get(TOMBSTONED) is not None:
            return
        store.delete_task_events(task_id)
        document = {key: value for key, value in stream.document.items() if key != "gaps"}
        document["bytes"] = {}
        document[TOMBSTONED] = format_time(self._clock())
        store.put_event_stream(
            replace(stream, earliest_retained_seq=stream.latest_seq + 1, document=document)
        )
        store.after_commit(self._wake)

    # --- reads ----------------------------------------------------------------------------

    def page(self, task_id: str, after: int, limit: int) -> EventPage | None:
        """*task_id*'s events after *after* (at most *limit*) and where its stream is, read
        together (section 7.1); ``None`` for a task the host does not hold. Its ``gaps`` are
        the sequences within (*after*, ``next_after``] the host no longer holds, and an empty
        page's ``next_after`` is past those that follow *after* (section 6.6). Raises
        :class:`EventCursorError` for a cursor past the task's latest event, and
        :class:`EventCursorExpiredError` for one below ``earliest_retained_seq`` - 1."""
        store = self._store
        with store.reading():
            task = store.task(task_id)
            if task is None:
                return None
            stream = store.event_stream(task_id)
            rows = store.events_after(task_id, after, limit)
            replies = store.replies_of(
                [
                    row.event_id
                    for row in rows
                    if row.compacted and row.kind == EventKind.REPLY.value
                ]
            )
        latest = 0 if stream is None else stream.latest_seq
        if after > latest:
            raise EventCursorError(
                f"The cursor {after} is past task {task_id}'s latest event ({latest})."
            )
        earliest = 1 if stream is None else stream.earliest_retained_seq
        if after < earliest - 1:
            raise EventCursorExpiredError(
                f"Task {task_id}'s events before {earliest} were pruned with its record; read "
                f"on from {earliest - 1}.",
                earliest_retained_seq=earliest,
                host_instance_id=self._instance_id,
            )
        events = tuple(_stored_event(row, replies.get(row.event_id)) for row in rows)
        ranges = _ranges(None if stream is None else stream.document.get("gaps"))
        next_after = events[-1].seq if events else _past_gaps(after, ranges)
        return EventPage(
            task_id=task_id,
            host_instance_id=self._instance_id,
            events=events,
            next_after=next_after,
            earliest_retained_seq=earliest,
            latest_seq=latest,
            gaps=_gaps_within(ranges, after, next_after),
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
        """*task* as it is read: its ``events`` summary, its ``refused_reports`` and, once it
        was dispatched, the worker's claims with any discrepancy (section 6.5), from its
        stream, which keeps them (``put_task`` is not called once per event). The claims are
        provisional while the stream's ``reports_state`` is ``pending`` or ``incomplete``, and
        final once it is ``complete``; the outcome they stand beside is the record's own,
        frozen at its settlement, which no claim changes."""
        stream = self._store.event_stream(task.task_id)
        if stream is None:
            return task
        claims = None if task.dispatch_id is None else _worker_claims(stream.document)
        return task.with_changes(
            events=_summary(stream),
            refused_reports=_count(stream.document.get("refused_reports")),
            worker_claims=claims,
            discrepancy=None if claims is None else _discrepancy(task, stream.document),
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


def _with_event(receipt: ReplyReceipt, event: TaskEvent, now: datetime) -> ReplyReceipt:
    """*receipt* with what *event* establishes (section 6.3), at the executor's time of it:
    ``served`` and its count, ``acknowledged`` (a digest other than the reply's is recorded as
    a refusal, never as the level), ``not_delivered``, ``used``; a redelivery refusal is
    recorded beside the levels."""
    payload = event.payload
    at = event.received_at or event.at
    stamp = format_time(at)
    kind = event.kind
    if kind is EventKind.REPLY_SERVED:
        count = int(payload["count"])
        served = receipt.with_level(ReceiptLevel.SERVED, {"at": stamp, "count": count})
        return served.with_served_count(count, now)
    if kind is EventKind.REPLY_ACKNOWLEDGED:
        sha256 = str(payload["sha256"])
        if sha256 != receipt.body_sha256:
            return receipt.with_refusal("digest_mismatch", f"acknowledged with {sha256}", at)
        return receipt.with_level(ReceiptLevel.ACKNOWLEDGED, {"at": stamp, "sha256": sha256})
    if kind is EventKind.REPLY_NOT_DELIVERED:
        record = {"at": stamp, "reason": payload["reason"]}
        return receipt.with_level(ReceiptLevel.NOT_DELIVERED, record)
    if kind is EventKind.REPLY_REDELIVERY_REFUSED:
        return receipt.with_refusal("reply_redelivery_refused", str(payload["reason"]), at)
    if kind is EventKind.REPLY_USED:
        record = {"at": stamp, "event_id": event.event_id, "summary": payload["summary"]}
        return receipt.with_level(ReceiptLevel.USED, record)
    return receipt


def _with_executor_receipt(
    receipt: ReplyReceipt, executor: ExecutorReplyReceipt, now: datetime
) -> ReplyReceipt:
    """*receipt* with what the executor's receipt states (sections 6.3, 7.2): ``forwarded`` at
    its ``stored_at``, ``served`` at its first serve, ``acknowledged`` with its digest, and its
    served count, learned *now*; kept in ``imported`` when it adds anything. A level already
    recorded keeps its own record: levels only rise."""
    merged = receipt.with_level(ReceiptLevel.FORWARDED, {"at": format_time(executor.stored_at)})
    if executor.first_served_at is not None:
        served = {"at": format_time(executor.first_served_at), "count": executor.served_count}
        merged = merged.with_level(ReceiptLevel.SERVED, served)
    if executor.acknowledged_at is not None and executor.acknowledged_sha256 is not None:
        acknowledged = {
            "at": format_time(executor.acknowledged_at),
            "sha256": executor.acknowledged_sha256,
        }
        merged = merged.with_level(ReceiptLevel.ACKNOWLEDGED, acknowledged)
    merged = merged.with_served_count(executor.served_count, now)
    if merged == receipt:
        return receipt
    return replace(merged, imported={"at": format_time(now), "receipt": executor.to_dict()})


def _carried_receipt(detail: Mapping[str, Any]) -> ExecutorReplyReceipt | None:
    """The executor's reply receipt a command's answer carries (section 7.2), when valid."""
    document = detail.get("receipt")
    if document is None:
        return None
    try:
        return ExecutorReplyReceipt.from_dict(document)
    except ValueError as exc:
        LOG.warning("the executor's answer carries an invalid reply receipt (%s); ignored", exc)
        return None


def _bound(receipt: ReplyReceipt) -> tuple[str, str, str, str, str, int]:
    """What a reply is bound to (D19), in :attr:`ExecutorReplyReceipt.bound`'s order."""
    return (
        receipt.engagement_id,
        receipt.task_id,
        receipt.question_event_id,
        receipt.reply_id,
        receipt.body_sha256,
        receipt.body_bytes,
    )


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


def _claimed(document: Mapping[str, Any], event: TaskEvent) -> dict[str, Any]:
    """*document* with *event* counted in its stream's claims (section 6.5): a worker report in
    ``reports``, a question also in ``questions``, and a hand-off as the latest ``handoff`` and,
    when it states the objective met, as the latest ``claimed``. An event of another origin
    counts nothing."""
    copied = dict(document)
    if event.origin is not EventOrigin.WORKER:
        return copied
    claims = dict(copied.get(CLAIMS) or {})
    claims["reports"] = _count(claims.get("reports")) + 1
    if event.kind is EventKind.QUESTION:
        claims["questions"] = _count(claims.get("questions")) + 1
    elif event.kind is EventKind.HANDOFF:
        objective = event.payload.get("objective")
        claims["handoff"] = {
            "event_id": event.event_id,
            "seq": event.seq,
            "objective": objective,
            "reason": event.payload.get("reason"),
        }
        if objective == ObjectiveStatement.MET.value:
            claims["claimed"] = {"event_id": event.event_id, "seq": event.seq}
    copied[CLAIMS] = claims
    return copied


def _worker_claims(document: Mapping[str, Any]) -> WorkerClaims:
    """A task's ``worker_claims`` from its stream's claims (section 6.5). The latest hand-off
    states the objective (``not_stated`` without one); a question is open until it is
    answered; ``completion_claimed`` keeps a hand-off that stated the objective met, even when
    a later one did not."""
    found = document.get(CLAIMS)
    claims: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    latest = claims.get("handoff")
    handoff: Mapping[str, Any] = latest if isinstance(latest, Mapping) else {}
    event_id = handoff.get("event_id")
    stated = handoff.get("objective")
    reason = handoff.get("reason")
    # A statement and its reason come from a hand-off: without its id, nothing is stated.
    identified = isinstance(event_id, str)
    objective = ObjectiveStatement.NOT_STATED
    if identified and isinstance(stated, str):
        objective = {item.value: item for item in ObjectiveStatement}.get(stated, objective)
    questions = _count(claims.get("questions"))
    return WorkerClaims(
        reports=_count(claims.get("reports")),
        questions=questions,
        open_questions=max(0, questions - _count(claims.get("answered"))),
        handoff_event_id=event_id if identified else None,
        completion_claimed=isinstance(claims.get("claimed"), Mapping),
        objective=objective,
        reason=reason if identified and isinstance(reason, str) else None,
    )


def _discrepancy(task: TaskRecord, document: Mapping[str, Any]) -> str | None:
    """Section 6.5's discrepancy: a sentence when a hand-off stated the objective met and the
    task settled ``failed`` or ``timed_out``, naming the claim's event, the outcome and its
    code, and a later hand-off that did not state the objective met; ``None`` otherwise."""
    if task.status not in DISCREPANT_STATUSES:
        return None
    found = document.get(CLAIMS)
    claims: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    claimed = claims.get("claimed")
    if not isinstance(claimed, Mapping):
        return None
    code = "" if task.error is None else f" ({task.error.code.value})"
    sentence = (
        f"The worker claimed the objective met (event {claimed.get('seq')}) but the executor "
        f"reported {task.status.value}{code}."
    )
    latest = claims.get("handoff")
    if isinstance(latest, Mapping) and latest.get("seq") != claimed.get("seq"):
        stated = (
            "states the objective unmet"
            if latest.get("objective") == ObjectiveStatement.UNMET.value
            else "does not state the objective"
        )
        sentence += f" Its later hand-off (event {latest.get('seq')}) {stated}."
    return sentence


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
