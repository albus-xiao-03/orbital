"""The host service's authoritative store, ``authority.sqlite3`` (D1).

SQLite in WAL mode with ``synchronous=FULL``, so a committed transaction survives a crash;
intent is persisted before any effect (section 8.6). One connection serves the process under
a re-entrant lock: :meth:`AuthorityStore.transaction` holds it for the whole transaction, and
every write happens inside one. A store that cannot be read or written raises
:class:`StorageUnavailableError`, and the operation it was part of is refused whole
(``storage_unavailable``).

Times are ordered and compared by value, ``julianday(column)``, never as text: :func:`format_time`
omits a zero fraction, so ``10:30:28Z`` would sort after ``10:30:28.002Z``. ``julianday`` keeps
whole milliseconds, the precision of records (:func:`utc_now`).

R2 adds each task's events and their streams (R2 sections 6.1 and 6.2), whose rules are
``host/event_log.py``'s. Two hooks serve it: :meth:`AuthorityStore.put_task` calls one optional
task observer in the same transaction, with the task's previous record and the new one, so every
path that stores a task stores the lifecycle events it implies with it; and
:meth:`AuthorityStore.after_commit` runs a callback once the transaction has committed, since a
reader woken earlier could not yet see what it waits for. A task's questions and the replies to
them (R2 section 6.3) are rows of their own beside its events, keyed by the question's event id
and by the reply id; a reply's receipt is its row's document. A settled task's outcome is frozen
(R2 section 6.5): :meth:`AuthorityStore.put_task` refuses a record that would change it
(:data:`FROZEN_AT_SETTLEMENT`), except R1a D15's tombstone.

R2 section 6.6 (D16, D20). The store keeps the total of its events' logical bytes in
``store_meta`` (``event_bytes``): every accessor that stores, deletes, compacts or reduces an
event adjusts it in the same transaction, and each open counts it again. Reclamation reads its
candidates oldest first by ``ingest_seq`` and never their documents when it only deletes them.
A compacted event keeps a summary as its document (``host/event_log.py`` says what it holds).
:meth:`AuthorityStore.after_rollback` runs a callback once a transaction rolled back, in a
transaction of its own. The physical store: every open sets ``journal_size_limit`` (1 MiB) and
``wal_autocheckpoint`` (256 pages); :meth:`AuthorityStore.measure` reads the database's pages in
use, the write-ahead log's size and the volume's free space; :meth:`AuthorityStore.checkpoint`
runs a passive checkpoint, outside any transaction; :meth:`AuthorityStore.holders` names the
other processes that hold the store's files open.

R2 section 6.7 (D14) and section 13 (K11): a refusal the host keeps is a content-free row of
``refusal_receipts``, one per refused id (a later refusal of the id replaces it), deleted 24
hours after its refusal when a receipt is written. A credential refusal's row holds the
refused payload's digest; a ``stale_selection`` row holds the brief's own (the prompt
digest), which a later delegation of the same brief repeats.

R3 sections 6.10 and 9.2: the monitor's command ledger is one ``monitor_commands`` row per
request id, which ``host/command_ledger.py`` writes and moves forward, each update guarded by
the states the row may leave. Rows are listed in the order they were recorded, which is their
commitment order, and a row reaching a final state takes the next ``final_seq``, so the most
recently final ones are read through an index however long the history. R3 section 9.1: the
monitor's ``events`` channel reads every task's events in ``ingest_seq`` order; a reclaimed
event shows as a hole in that order, or, past the last event held, as a sequence SQLite
allocated (``sqlite_sequence``) and no row holds. R3 sections 6.3, 6.4 and 8.1: a task's
binding to its terminal, task turns and your own turns, the operator dispatch while you hold a
writer role, and usage readings with their counter segments. R3 D9: the engagement's execution
mode is a ``store_meta`` key that names the engagement it was set for (:data:`EXECUTION_MODE`),
since the engagement's own record is read with exact keys; each change appends a timeline entry.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.claude_session import ClaudeSession
from orbital_core.bridges.models.engagement import Engagement
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.recovery_hold import RecoveryHold
from orbital_core.bridges.models.selection_transition import SelectionTransition
from orbital_core.bridges.models.session_request import SessionRequest
from orbital_core.bridges.models.skill_installation import SkillAgent, SkillInstallation
from orbital_core.bridges.models.task_record import TaskRecord, TerminationState
from orbital_core.bridges.models.utils import (
    encode_text,
    format_time,
    new_id,
    parse_time,
    utc_now,
)
from orbital_core.host.store_schema import migrate

LINKS = ("launcher", "executor", "relay")
# Section 8.6, disk pressure: how often a store's ``probe`` writes at most.
PROBE_SECONDS = 5.0

JOURNAL_SIZE_LIMIT = 1024 * 1024
"""``PRAGMA journal_size_limit`` (R2 section 6.6, D20): the size a write-ahead log is cut back to
once a checkpoint let it start again. A target, not a bound: a reader that holds an older
snapshot stops the checkpoint, and only the measured sizes show what the files hold."""

WAL_AUTOCHECKPOINT_PAGES = 256
"""``PRAGMA wal_autocheckpoint`` (R2 section 6.6): a commit that leaves the log at least this many
pages long runs a passive checkpoint."""

EVENT_BYTES = "event_bytes"
"""The ``store_meta`` key of the total of ``events.logical_bytes`` (R2 section 6.6)."""

MONITOR_KEY_SHA256 = "monitor_key_sha256"
"""The ``store_meta`` key of the SHA-256 of the monitor key the host last started with (R3
D15), so that a replaced key file is noticed and recorded."""

EXECUTION_MODE = "execution_mode"
"""The ``store_meta`` key of the engagement's execution mode (R3 D9), and the kind of the
timeline entry each change of it appends. Its value, ``{engagement_id, mode, request_id,
set_at}`` as JSON, names the engagement it was set for, so a new engagement starts headless."""

MONITOR_FINAL_STATES = ("denied", "applied", "not_applied")
"""The states a monitor command never leaves (R3 section 9.2): reaching one takes the next
``final_seq``, as the table's CHECK requires."""

_CHUNK = 500
"""How many ids one statement names at most."""

LOG = logging.getLogger(__name__)

TaskObserver = Callable[[TaskRecord | None, TaskRecord], None]
"""Called inside :meth:`AuthorityStore.put_task` with the task's previous record (``None`` for a
new task) and the one being stored."""


class StorageUnavailableError(Exception):
    """The store cannot be read or written; the operation was not done."""


class StoreIntegrityError(Exception):
    """A write would break one of the store's own rules (a second open engagement, a reused
    sequence number, a settled task's outcome changed, ...); the transaction was rolled back."""


FROZEN_AT_SETTLEMENT = (
    "status",
    "response",
    "error",
    "outcome_class",
    "executor_report",
    "settled_at",
    "response_pruned",
)
"""What a settled task's record keeps as it settled (R2 section 6.5; R1's meanings): only R1a
D15's tombstone drops its response, once."""


def _check_settled(previous: TaskRecord, task: TaskRecord) -> None:
    """Refuse *task* when it changes what *previous* settled with (:data:`FROZEN_AT_SETTLEMENT`).
    The tombstone of R1a D15 (``response_pruned`` set, the response dropped) is the one change
    allowed; nothing ever sets ``response_pruned`` back."""
    pruning = task.response_pruned and not previous.response_pruned
    expected = previous.tombstone() if pruning else previous
    changed = [
        name for name in FROZEN_AT_SETTLEMENT if getattr(task, name) != getattr(expected, name)
    ]
    if changed:
        raise StoreIntegrityError(
            f"task {task.task_id} settled {previous.status.value}: its outcome is frozen at "
            f"settlement (R2 section 6.5), and this write would change {', '.join(changed)}"
        )


@dataclass(frozen=True, slots=True)
class CredentialRow:
    credential_id: str
    engagement_id: str
    generation: int
    secret: str
    decision_id: str
    created_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True)
class RefusalReceiptRow:
    """A refusal the host keeps for 24 hours, content-free (R2 section 6.7, D14; section 13,
    K11): the refused task's or proposal's id, ``task`` or ``request``, a digest, the code and
    the time; never a prompt, a length, a session or an engagement. A
    ``payload_contains_credential`` row's digest is the refused submission's payload digest,
    the one a stored task or request carries; a ``stale_selection`` row's is the brief's own
    SHA-256 (the prompt digest), which a later delegation of the same brief repeats."""

    task_id: str
    source: str
    payload_sha256: str
    code: str
    refused_at: datetime


@dataclass(frozen=True, slots=True)
class SelectionRow:
    engagement_id: str
    revision: int
    session_id: str
    transition_id: str
    committed_at: datetime


@dataclass(frozen=True, slots=True)
class IssuedDocument:
    decision_id: str
    operation: str
    epoch: str
    request_id: str | None
    transition_id: str | None
    issued_at: datetime
    document: bytes


@dataclass(frozen=True, slots=True)
class DecisionRow:
    decision_id: str
    operation: str
    verdict: str
    engagement_id: str | None
    request_id: str | None
    transition_id: str | None
    epoch: str
    decided_by: str
    decided_at: datetime
    key_fingerprint: str
    received_at: datetime
    state: str
    document: bytes
    signature: str
    response: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AttestationUse:
    attestation_id: str
    codex_thread_id: str
    content_digest: str
    bound_kind: str
    bound_id: str
    session_id: str | None
    selection_revision: int | None
    consumed_at: datetime
    reported_at: datetime | None


@dataclass(frozen=True, slots=True)
class LinkState:
    link: str
    instance_id: str | None
    epoch: str | None
    last_sequence_sent: int
    last_record_sequence: int
    updated_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CommandRow:
    command_id: str
    link: str
    sequence: int
    receiver_epoch: str
    kind: str
    recorded_at: datetime
    answered_at: datetime | None
    document: dict[str, Any]
    receipt: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class DrainRow:
    """A's drain (D33): the authority to end A bound to a transition, as the host recorded it
    and as the launcher's evidence settles it. *document* keeps the incarnation and writer
    generation it is bound to, the commands sent for it, the launcher's outcome and the
    evidence that released its hold."""

    drain_id: str
    transition_id: str
    session_id: str
    state: str
    created_at: datetime
    updated_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ExtensionRow:
    """An extension (section 6.6, D30) as the host recorded and followed it. *outcome* is the
    task's ``ExtensionOutcome``; *document* keeps both deadlines, the epoch it was recorded
    under, whether it was sent, the commands sent for it, the launcher's record, the exec
    service's answers to the relay and each side's facts."""

    decision_id: str
    task_id: str
    dispatch_id: str
    outcome: str
    recorded_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class TimelineEntry:
    seq: int
    at: datetime
    kind: str
    epoch: str | None
    subject: str | None
    detail: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "at": format_time(self.at),
            "kind": self.kind,
            "epoch": self.epoch,
            "subject": self.subject,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class EventRow:
    """A task's event as stored (R2 section 6.1): *document* is its envelope, and the columns key
    and bound it. *part* is the control reserve's part the event is charged to (``None`` for
    progress and for a late event), *logical_bytes* the document's size, and *content_sha256*
    the digest of what its origin sent, which an identical retry matches. A *compacted* event's
    document is its summary (section 6.6): the envelope's fields the columns do not keep, and
    the summary's payload. A summary that reclamation reduced into its task's record counts 0
    logical bytes."""

    task_id: str
    seq: int
    event_id: str
    kind: str
    event_class: str
    part: str | None
    executor_seq: int | None
    ingested_at: datetime
    late: bool
    compacted: bool
    content_sha256: str
    logical_bytes: int
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class EventStreamRow:
    """A task's event stream (R2 section 6.2): its sequence range and its ``reports_state``;
    *document* keeps what the event log counts beside them."""

    task_id: str
    engagement_id: str | None
    latest_seq: int
    earliest_retained_seq: int
    reports_state: str
    updated_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class EventSize:
    """What reclamation reads of an event it may delete (R2 section 6.6): where it was stored
    (*ingest_seq*), whose it is, its class, whether it is late, and its logical bytes. Its
    document is not read."""

    ingest_seq: int
    task_id: str
    seq: int
    event_class: str
    late: bool
    logical_bytes: int


@dataclass(frozen=True, slots=True)
class StoreMeasure:
    """The host store's files as measured at *at* (R2 section 6.6, D20): the database's size
    in pages and the part of it in its free list, the write-ahead log's size, and the free
    space of the volume that holds them (``None`` when it cannot be read).

    :attr:`used` is what the physical limit is held against: the pages in use and the log.
    SQLite reuses free pages but shrinks the file only with ``VACUUM``, so the file's own size,
    a high-water mark, would hold admissions back for good once it was reached."""

    at: datetime
    database_bytes: int
    free_page_bytes: int
    wal_bytes: int
    volume_free_bytes: int | None

    @property
    def used(self) -> int:
        """The database's pages in use and the write-ahead log, in bytes."""
        return max(0, self.database_bytes - self.free_page_bytes) + self.wal_bytes

    def to_dict(self) -> dict[str, Any]:
        return {
            "at": format_time(self.at),
            "used_bytes": self.used,
            "database_bytes": self.database_bytes,
            "free_page_bytes": self.free_page_bytes,
            "wal_bytes": self.wal_bytes,
            "volume_free_bytes": self.volume_free_bytes,
        }


@dataclass(frozen=True, slots=True)
class CheckpointResult:
    """One passive checkpoint (R2 section 6.6): whether it was kept from finishing (*busy*), the
    log's frames, and how many of them it wrote back to the database. It is :attr:`complete`
    when every frame was; otherwise a reader still holds an older snapshot."""

    busy: bool
    log_frames: int
    checkpointed_frames: int

    @property
    def complete(self) -> bool:
        return not self.busy and self.checkpointed_frames >= self.log_frames


@dataclass(frozen=True, slots=True)
class StreamCursor:
    """How far the host has ingested one of the executor's streams (``control`` or ``progress``):
    the last ``executor_seq`` read, and the executor's instance and epoch that sequence is of."""

    stream: str
    instance_id: str | None
    epoch: str | None
    last_executor_seq: int
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class QuestionRow:
    """A worker's question (R2 sections 6.3 and 6.6), stored with its ``question`` event:
    ``open`` until a reply to it is accepted, then ``answered``. It holds one of its task's
    question shares (*holds_share*) until its reply's acknowledgement is ingested or the task
    settles. *document* keeps what the host learns of it (``served_to_coordinator_at``)."""

    event_id: str
    task_id: str
    seq: int
    state: str
    holds_share: bool
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ReplyRow:
    """A reply (R2 sections 6.3, D9, D19), bound at its acceptance to the engagement, the
    task, the question, its id and its body's digest and size. *level* is the highest level
    its receipt reached; *body* is kept until compaction; *document* is the receipt."""

    reply_id: str
    engagement_id: str
    task_id: str
    question_event_id: str
    event_id: str
    body_sha256: str
    body_bytes: int
    level: str
    accepted_at: datetime
    body: str | None
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ReservationRow:
    """A task's reservation in the capacity ledger (R2 section 6.6, D18). It is live from the
    task's intake until its stream is final or the task closes unused, one live per task, and
    held while its *size* counts toward the logical capacity. *grant_state* is the executor's
    grant for it as the host knows it, reconciled by *reservation_id* after a restart;
    *document* keeps the rest: the dispatch attempt and authority epoch its grant is bound to,
    and when and why it was held, released or closed."""

    reservation_id: str
    task_id: str
    engagement_id: str | None
    is_live: bool
    is_held: bool
    size: int
    grant_state: str
    created_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class MonitorCommandRow:
    """A monitor command as the ledger recorded it (R3 sections 6.10 and 9.2): its request id,
    action and payload digest, the endpoint that applies it, its state and the reason of a
    ``denied`` or ``not_applied`` one, the task and transition it concerns, and when it was
    recorded, committed and last changed. *document* keeps the rest: the fence, the non-secret
    parameters, the link command ids the request became, its history and the endpoint's
    answer; never input, paste or composer text."""

    request_id: str
    action: str
    payload_digest: str
    endpoint: str
    state: str
    reason: str | None
    task_id: str | None
    transition_id: str | None
    recorded_at: datetime
    committed_at: datetime | None
    updated_at: datetime
    document: dict[str, Any]
    final_seq: int | None = None


@dataclass(frozen=True, slots=True)
class TerminalBindingRow:
    """A task's binding to its terminal (R3 section 6.4), every task action's fence. *document*
    holds the process incarnation, the session and selection revision, the worktree, Git
    directory and index, the transcript offset and the writer generation."""

    task_id: str
    terminal_id: str
    recorded_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class TurnRow:
    """A task turn or one of your own (R3 section 6.4): its kind, its task (a task turn's
    only), its dispatch (the task's, or the operator dispatch), terminal and prompt, its state,
    its result text (prunable) and the text's digest, and when it opened, ended and last
    changed. *document* holds the turn's evidence."""

    turn_id: str
    kind: str
    task_id: str | None
    dispatch_id: str
    terminal_id: str
    prompt_id: str | None
    state: str
    result_sha256: str | None
    result: str | None
    opened_at: datetime
    ended_at: datetime | None
    updated_at: datetime
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class OperatorDispatchRow:
    """The operator dispatch while you hold a terminal's writer role (R3 section 6.3): no task
    and no deadline of its own, at most one not closed per terminal."""

    dispatch_id: str
    terminal_id: str
    writer_generation: int
    state: str
    opened_at: datetime
    closed_at: datetime | None
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class UsageReadingRow:
    """One usage observation (R3 section 8.1): its provider, scope and kind, when it was
    observed, and the key that deduplicates it. *document* holds its unit, source, counts,
    estimate and partial flags and its freshness deadline."""

    reading_id: str
    provider: str
    scope_kind: str
    scope_id: str | None
    reading_kind: str
    observed_at: datetime
    dedupe_key: str
    document: dict[str, Any]


@dataclass(frozen=True, slots=True)
class UsageSegmentRow:
    """One counter segment of a usage scope (R3 section 8.1): a process restart starts a new
    segment, so a session's total is its segments' sum. *document* holds the segment's base
    counts."""

    provider: str
    scope_id: str
    segment: int
    process_instance: str
    opened_at: datetime
    updated_at: datetime
    document: dict[str, Any]


_QUESTION_COLUMNS = "event_id, task_id, seq, state, holds_share, document"
_REPLY_COLUMNS = (
    "reply_id, engagement_id, task_id, question_event_id, event_id, body_sha256, body_bytes, "
    "level, accepted_at, body, document"
)
_EVENT_COLUMNS = (
    "task_id, seq, event_id, kind, class, part, executor_seq, ingested_at, late, compacted, "
    "content_sha256, logical_bytes, document"
)
_STREAM_COLUMNS = (
    "task_id, engagement_id, latest_seq, earliest_retained_seq, reports_state, updated_at, document"
)
_RESERVATION_COLUMNS = (
    "reservation_id, task_id, engagement_id, is_live, is_held, bytes, grant_state, created_at, "
    "document"
)
_MONITOR_COMMAND_COLUMNS = (
    "request_id, action, payload_digest, endpoint, state, reason, task_id, transition_id, "
    "recorded_at, committed_at, updated_at, document, final_seq"
)
_TERMINAL_BINDING_COLUMNS = "task_id, terminal_id, recorded_at, document"
_TURN_COLUMNS = (
    "turn_id, kind, task_id, dispatch_id, terminal_id, prompt_id, state, result_sha256, "
    "result, opened_at, ended_at, updated_at, document"
)
_OPERATOR_DISPATCH_COLUMNS = (
    "dispatch_id, terminal_id, writer_generation, state, opened_at, closed_at, document"
)
_USAGE_READING_COLUMNS = (
    "reading_id, provider, scope_kind, scope_id, reading_kind, observed_at, dedupe_key, document"
)
_USAGE_SEGMENT_COLUMNS = (
    "provider, scope_id, segment, process_instance, opened_at, updated_at, document"
)


def _dump(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load(text: str) -> dict[str, Any]:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise StorageUnavailableError("a stored document is not a JSON object")
    return value


_MODE_KEYS = frozenset({"engagement_id", "mode", "request_id", "set_at"})


def _stored_mode(text: str) -> dict[str, Any]:
    """The value :meth:`AuthorityStore.set_execution_mode` stored, every key checked; one it
    could not have written raises :class:`StorageUnavailableError` (R3 D9)."""
    try:
        value = json.loads(text)
        if (
            not isinstance(value, dict)
            or set(value) != _MODE_KEYS
            or not all(isinstance(part, str) for part in value.values())
        ):
            raise ValueError("not the stored form")
        ExecutionMode(value["mode"])
        _required_time(value["set_at"])
    except ValueError:
        raise StorageUnavailableError("the stored execution mode is unreadable") from None
    return value


def _time(text: str | None) -> datetime | None:
    return None if text is None else parse_time(text, "a stored time")


def _required_time(text: str) -> datetime:
    return parse_time(text, "a stored time")


def _drain_row(row: Any) -> DrainRow:
    return DrainRow(
        drain_id=row[0],
        transition_id=row[1],
        session_id=row[2],
        state=row[3],
        created_at=_required_time(row[4]),
        updated_at=_required_time(row[5]),
        document=_load(row[6]),
    )


def _extension_row(row: Any) -> ExtensionRow:
    return ExtensionRow(
        decision_id=row[0],
        task_id=row[1],
        dispatch_id=row[2],
        outcome=row[3],
        recorded_at=_required_time(row[4]),
        document=_load(row[5]),
    )


def _event_row(row: Any) -> EventRow:
    return EventRow(
        task_id=row[0],
        seq=int(row[1]),
        event_id=row[2],
        kind=row[3],
        event_class=row[4],
        part=row[5],
        executor_seq=None if row[6] is None else int(row[6]),
        ingested_at=_required_time(row[7]),
        late=bool(row[8]),
        compacted=bool(row[9]),
        content_sha256=row[10],
        logical_bytes=int(row[11]),
        document=_load(row[12]),
    )


def _question_row(row: Any) -> QuestionRow:
    return QuestionRow(
        event_id=row[0],
        task_id=row[1],
        seq=int(row[2]),
        state=row[3],
        holds_share=bool(row[4]),
        document=_load(row[5]),
    )


def _reply_row(row: Any) -> ReplyRow:
    return ReplyRow(
        reply_id=row[0],
        engagement_id=row[1],
        task_id=row[2],
        question_event_id=row[3],
        event_id=row[4],
        body_sha256=row[5],
        body_bytes=int(row[6]),
        level=row[7],
        accepted_at=_required_time(row[8]),
        body=_body(row[9]),
        document=_load(row[10]),
    )


def _receipt_row(row: Any) -> RefusalReceiptRow:
    return RefusalReceiptRow(
        task_id=row[0],
        source=row[1],
        payload_sha256=row[2],
        code=row[3],
        refused_at=_required_time(row[4]),
    )


def _monitor_command_row(row: Any) -> MonitorCommandRow:
    return MonitorCommandRow(
        request_id=row[0],
        action=row[1],
        payload_digest=row[2],
        endpoint=row[3],
        state=row[4],
        reason=row[5],
        task_id=row[6],
        transition_id=row[7],
        recorded_at=_required_time(row[8]),
        committed_at=_time(row[9]),
        updated_at=_required_time(row[10]),
        document=_load(row[11]),
        final_seq=row[12],
    )


def _terminal_binding_row(row: Any) -> TerminalBindingRow:
    return TerminalBindingRow(
        task_id=row[0],
        terminal_id=row[1],
        recorded_at=_required_time(row[2]),
        document=_load(row[3]),
    )


def _turn_row(row: Any) -> TurnRow:
    return TurnRow(
        turn_id=row[0],
        kind=row[1],
        task_id=row[2],
        dispatch_id=row[3],
        terminal_id=row[4],
        prompt_id=row[5],
        state=row[6],
        result_sha256=row[7],
        result=row[8],
        opened_at=_required_time(row[9]),
        ended_at=_time(row[10]),
        updated_at=_required_time(row[11]),
        document=_load(row[12]),
    )


def _operator_dispatch_row(row: Any) -> OperatorDispatchRow:
    return OperatorDispatchRow(
        dispatch_id=row[0],
        terminal_id=row[1],
        writer_generation=int(row[2]),
        state=row[3],
        opened_at=_required_time(row[4]),
        closed_at=_time(row[5]),
        document=_load(row[6]),
    )


def _usage_reading_row(row: Any) -> UsageReadingRow:
    return UsageReadingRow(
        reading_id=row[0],
        provider=row[1],
        scope_kind=row[2],
        scope_id=row[3],
        reading_kind=row[4],
        observed_at=_required_time(row[5]),
        dedupe_key=row[6],
        document=_load(row[7]),
    )


def _usage_segment_row(row: Any) -> UsageSegmentRow:
    return UsageSegmentRow(
        provider=row[0],
        scope_id=row[1],
        segment=int(row[2]),
        process_instance=row[3],
        opened_at=_required_time(row[4]),
        updated_at=_required_time(row[5]),
        document=_load(row[6]),
    )


def _reservation_row(row: Any) -> ReservationRow:
    return ReservationRow(
        reservation_id=row[0],
        task_id=row[1],
        engagement_id=row[2],
        is_live=bool(row[3]),
        is_held=bool(row[4]),
        size=int(row[5]),
        grant_state=row[6],
        created_at=_required_time(row[7]),
        document=_load(row[8]),
    )


def _body(value: object) -> str | None:
    """A reply's body as stored: its UTF-8 bytes, or none once compacted."""
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _file_size(path: Path) -> int:
    """*path*'s size in bytes; 0 when it does not exist."""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _volume_free(directory: Path) -> int | None:
    """The space an unprivileged writer may still use on *directory*'s volume, in bytes;
    ``None`` when it cannot be read."""
    try:
        stats = os.statvfs(directory)
    except OSError:
        return None
    return stats.f_bavail * stats.f_frsize


def _command_name(process: Path) -> str | None:
    """A process's command name, from its ``/proc`` directory; ``None`` when unreadable."""
    try:
        return (process / "comm").read_text(encoding="utf-8", errors="replace").strip() or None
    except OSError:
        return None


def _blob(body: str | None) -> bytes | None:
    return None if body is None else encode_text(body)


def _stream_row(row: Any) -> EventStreamRow:
    return EventStreamRow(
        task_id=row[0],
        engagement_id=row[1],
        latest_seq=int(row[2]),
        earliest_retained_seq=int(row[3]),
        reports_state=row[4],
        updated_at=_required_time(row[5]),
        document=_load(row[6]),
    )


class AuthorityStore:
    """Typed access to ``authority.sqlite3``; open it with :meth:`open`."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self.path = path
        self._lock = threading.RLock()
        self._depth = 0
        # Section 8.6, disk pressure: the last failed write (when, why) until one commits.
        self._unwritable: tuple[datetime, str] | None = None
        self._probed: float | None = None
        # R2: the observer put_task calls, and what runs once the transaction commits.
        self._task_observer: TaskObserver | None = None
        self._committed: list[Callable[[], None]] = []
        self._rolled_back: list[Callable[[], None]] = []

    @classmethod
    def open(cls, path: Path, *, release: str) -> AuthorityStore:
        """Open (creating if needed) and migrate the store; refuse a newer one."""
        try:
            connection = sqlite3.connect(
                path, isolation_level=None, check_same_thread=False, timeout=5.0
            )
        except sqlite3.Error as exc:
            raise StorageUnavailableError(f"the store {path} cannot be opened ({exc})") from None
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA journal_size_limit = {JOURNAL_SIZE_LIMIT}")
            connection.execute(f"PRAGMA wal_autocheckpoint = {WAL_AUTOCHECKPOINT_PAGES}")
            migrate(connection, release)
        except sqlite3.Error as exc:
            connection.close()
            raise StorageUnavailableError(f"the store {path} cannot be prepared ({exc})") from None
        except BaseException:
            connection.close()
            raise
        store = cls(connection, path)
        with store.transaction():
            if store._meta("store_id") is None:
                store._set_meta("store_id", new_id())
            counted = store._one("SELECT COALESCE(SUM(logical_bytes), 0) FROM events")
            store._set_meta(EVENT_BYTES, str(0 if counted is None else int(counted[0])))
            for link in LINKS:
                store._execute(
                    "INSERT OR IGNORE INTO links (link, updated_at, document) VALUES (?, ?, '{}')",
                    (link, format_time(utc_now())),
                )
        return store

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @property
    def store_id(self) -> str:
        """The id this store was given when it was created."""
        value = self._meta("store_id")
        if value is None:
            raise StorageUnavailableError("the store has no id")
        return value

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """One ``BEGIN IMMEDIATE`` ... ``COMMIT``; nested calls join the outer transaction.
        The callbacks :meth:`after_commit` registered run once the outermost one commits."""
        committed: list[Callable[[], None]] = []
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            try:
                self._connection.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                self._failed(exc)
                raise StorageUnavailableError(f"the store cannot begin a write ({exc})") from None
            self._depth = 1
            rolled_back: list[Callable[[], None]] = []
            try:
                yield
                self._connection.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                self._rollback()
                rolled_back = self._rolled_back
                raise StoreIntegrityError(str(exc)) from None
            except sqlite3.Error as exc:
                self._rollback()
                rolled_back = self._rolled_back
                self._failed(exc)
                raise StorageUnavailableError(f"the store cannot be written ({exc})") from None
            except BaseException:
                self._rollback()
                rolled_back = self._rolled_back
                raise
            else:
                self._unwritable = None
                committed = self._committed
            finally:
                self._depth = 0
                self._committed = []
                self._rolled_back = []
                for callback in rolled_back:
                    try:
                        callback()
                    except Exception:  # the rollback stands; a failed callback is only logged
                        LOG.exception("a callback after a store rollback failed")
        for callback in committed:
            try:
                callback()
            except Exception:  # the write has committed; a failed callback cannot undo it
                LOG.exception("a callback after a store commit failed")

    def _rollback(self) -> None:
        with suppress(sqlite3.Error):
            self._connection.execute("ROLLBACK")

    def after_commit(self, callback: Callable[[], None]) -> None:
        """Run *callback* once the current transaction has committed, outside the store's lock,
        and never if it rolls back; a callback already registered in it is not added again. A
        callback that raises is logged: the write before it has committed (R2 section 6.1's
        readers are woken this way)."""
        with self._lock:
            if not self._depth:
                raise RuntimeError("after_commit outside a transaction")
            if callback not in self._committed:
                self._committed.append(callback)

    def after_rollback(self, callback: Callable[[], None]) -> None:
        """Run *callback* once the current transaction has rolled back, never if it commits; it
        runs under the store's lock, outside the rolled-back transaction, and may write in one of
        its own. A callback that raises is logged: the rollback stands (R2 section 6.6's
        ``event_store_full`` diagnostic is recorded this way)."""
        with self._lock:
            if not self._depth:
                raise RuntimeError("after_rollback outside a transaction")
            if callback not in self._rolled_back:
                self._rolled_back.append(callback)

    @contextmanager
    def reading(self) -> Iterator[None]:
        """Several reads that see one state: every write goes through this connection under the
        lock held here, so none lands between them. Held for the reads only, never across a wait
        (R2 D20)."""
        with self._lock:
            yield

    # --- disk pressure (section 8.6) ------------------------------------------------

    def condition(self) -> dict[str, Any]:
        """Whether the store can be written, as its last write found it: ``writable``,
        and while it cannot be, ``since`` (its first failed write) and ``detail`` (the
        last one)."""
        found = self._unwritable
        if found is None:
            return {"writable": True, "since": None, "detail": None}
        return {"writable": False, "since": format_time(found[0]), "detail": found[1]}

    def probe(self) -> dict[str, Any]:
        """At most every :data:`PROBE_SECONDS`, a write of the probe's time and nothing
        else, so a store that can no longer be written is found while nothing else
        writes, and one that can again is found so; then :meth:`condition`."""
        now = time.monotonic()
        with self._lock:
            if self._probed is None or now - self._probed >= PROBE_SECONDS:
                self._probed = now
                with suppress(StorageUnavailableError), self.transaction():
                    self._set_meta("probed_at", format_time(utc_now()))
        return self.condition()

    def _failed(self, exc: sqlite3.Error) -> None:
        """A write failed: the store cannot be written until a write commits."""
        since = utc_now() if self._unwritable is None else self._unwritable[0]
        self._unwritable = (since, str(exc))

    def _execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            if not self._depth and not sql.lstrip().upper().startswith("SELECT"):
                raise RuntimeError("a store write outside a transaction")
            try:
                return self._connection.execute(sql, parameters)
            except sqlite3.IntegrityError:
                raise
            except sqlite3.Error as exc:
                if self._depth:
                    self._failed(exc)
                raise StorageUnavailableError(f"the store failed ({exc})") from None

    def _one(self, sql: str, parameters: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        with self._lock:
            row: tuple[Any, ...] | None = self._execute(sql, parameters).fetchone()
            return row

    def _all(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            rows: list[tuple[Any, ...]] = self._execute(sql, parameters).fetchall()
            return rows

    # --- metadata and epochs -------------------------------------------------------------

    def _meta(self, key: str) -> str | None:
        row = self._one("SELECT value FROM store_meta WHERE key = ?", (key,))
        return None if row is None else str(row[0])

    def _set_meta(self, key: str, value: str) -> None:
        self._execute(
            "INSERT INTO store_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def begin_epoch(self, epoch: str, host_instance_id: str, at: datetime) -> None:
        """Record a new authorization epoch; the previous one, if any, is marked stopped."""
        stamp = format_time(at)
        self._execute("UPDATE epochs SET stopped_at = ? WHERE stopped_at IS NULL", (stamp,))
        self._execute(
            "INSERT INTO epochs (epoch, host_instance_id, started_at) VALUES (?, ?, ?)",
            (epoch, host_instance_id, stamp),
        )

    def stop_epoch(self, epoch: str, at: datetime) -> None:
        self._execute(
            "UPDATE epochs SET stopped_at = ? WHERE epoch = ? AND stopped_at IS NULL",
            (format_time(at), epoch),
        )

    def current_epoch(self) -> str | None:
        row = self._one("SELECT epoch FROM epochs ORDER BY seq DESC LIMIT 1")
        return None if row is None else str(row[0])

    def epoch_count(self) -> int:
        row = self._one("SELECT COUNT(*) FROM epochs")
        return 0 if row is None else int(row[0])

    # --- engagements and credentials -----------------------------------------------------

    def insert_engagement(self, engagement: Engagement) -> None:
        self._execute(
            "INSERT INTO engagements (engagement_id, is_open, created_at, document) "
            "VALUES (?, ?, ?, ?)",
            (
                engagement.engagement_id,
                int(engagement.is_open),
                format_time(engagement.created_at),
                _dump(engagement.to_dict()),
            ),
        )

    def update_engagement(self, engagement: Engagement) -> None:
        cursor = self._execute(
            "UPDATE engagements SET is_open = ?, document = ? WHERE engagement_id = ?",
            (int(engagement.is_open), _dump(engagement.to_dict()), engagement.engagement_id),
        )
        if cursor.rowcount != 1:
            raise StoreIntegrityError(f"no engagement {engagement.engagement_id}")

    def engagement(self, engagement_id: str) -> Engagement | None:
        row = self._one(
            "SELECT document FROM engagements WHERE engagement_id = ?", (engagement_id,)
        )
        return None if row is None else Engagement.from_dict(_load(row[0]))

    def open_engagement(self) -> Engagement | None:
        row = self._one("SELECT document FROM engagements WHERE is_open = 1")
        return None if row is None else Engagement.from_dict(_load(row[0]))

    def insert_credential(
        self,
        credential_id: str,
        engagement_id: str,
        generation: int,
        secret: str,
        decision_id: str,
        at: datetime,
    ) -> None:
        self._execute(
            "INSERT INTO credentials (credential_id, engagement_id, generation, secret, "
            "decision_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (credential_id, engagement_id, generation, secret, decision_id, format_time(at)),
        )

    def revoke_credentials(self, engagement_id: str, at: datetime) -> None:
        self._execute(
            "UPDATE credentials SET revoked_at = ? WHERE engagement_id = ? AND revoked_at IS NULL",
            (format_time(at), engagement_id),
        )

    def live_credential(self, engagement_id: str) -> CredentialRow | None:
        row = self._one(
            "SELECT credential_id, engagement_id, generation, secret, decision_id, created_at, "
            "revoked_at FROM credentials WHERE engagement_id = ? AND revoked_at IS NULL",
            (engagement_id,),
        )
        if row is None:
            return None
        return CredentialRow(
            row[0], row[1], int(row[2]), row[3], row[4], _required_time(row[5]), _time(row[6])
        )

    def live_secrets(self) -> list[str]:
        """The text of every coordinator credential not revoked: at most one, the open
        engagement's, since closing an engagement revokes its credentials (R2 section 6.7's
        credential guard checks submissions for it)."""
        rows = self._all("SELECT secret FROM credentials WHERE revoked_at IS NULL")
        return [str(row[0]) for row in rows]

    # --- sessions and selections ---------------------------------------------------------

    def put_session(self, session: ClaudeSession) -> None:
        self._execute(
            "INSERT INTO sessions (session_id, engagement_id, state, document) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (session_id) DO UPDATE SET state = excluded.state, "
            "document = excluded.document",
            (
                session.session_id,
                session.engagement_id,
                session.state.value,
                _dump(session.to_dict()),
            ),
        )

    def session(self, session_id: str) -> ClaudeSession | None:
        row = self._one("SELECT document FROM sessions WHERE session_id = ?", (session_id,))
        return None if row is None else ClaudeSession.from_dict(_load(row[0]))

    def sessions(self, engagement_id: str) -> list[ClaudeSession]:
        rows = self._all(
            "SELECT document FROM sessions WHERE engagement_id = ? ORDER BY rowid", (engagement_id,)
        )
        return [ClaudeSession.from_dict(_load(row[0])) for row in rows]

    def insert_selection(self, selection: SelectionRow) -> None:
        self._execute(
            "INSERT INTO selections (engagement_id, revision, session_id, transition_id, "
            "committed_at) VALUES (?, ?, ?, ?, ?)",
            (
                selection.engagement_id,
                selection.revision,
                selection.session_id,
                selection.transition_id,
                format_time(selection.committed_at),
            ),
        )

    def current_selection(self, engagement_id: str) -> SelectionRow | None:
        row = self._one(
            "SELECT engagement_id, revision, session_id, transition_id, committed_at "
            "FROM selections WHERE engagement_id = ? ORDER BY revision DESC LIMIT 1",
            (engagement_id,),
        )
        return None if row is None else self._selection(row)

    def selections(self, engagement_id: str, after: int, limit: int) -> list[SelectionRow]:
        rows = self._all(
            "SELECT engagement_id, revision, session_id, transition_id, committed_at "
            "FROM selections WHERE engagement_id = ? AND revision > ? ORDER BY revision LIMIT ?",
            (engagement_id, after, limit),
        )
        return [self._selection(row) for row in rows]

    @staticmethod
    def _selection(row: tuple[Any, ...]) -> SelectionRow:
        return SelectionRow(row[0], int(row[1]), row[2], row[3], _required_time(row[4]))

    # --- transitions ---------------------------------------------------------------------

    def insert_transition(self, transition: SelectionTransition, detail: Mapping[str, Any]) -> None:
        self._execute(
            "INSERT INTO transitions (transition_id, engagement_id, decision_id, request_id, "
            "is_open, event, created_at, updated_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                transition.transition_id,
                transition.engagement_id,
                transition.decision_id,
                transition.request_id,
                int(transition.is_open),
                transition.event.value,
                format_time(transition.created_at),
                format_time(transition.updated_at),
                _dump(transition.to_dict()),
            ),
        )
        self._append_event(transition, detail)

    def update_transition(self, transition: SelectionTransition, detail: Mapping[str, Any]) -> None:
        cursor = self._execute(
            "UPDATE transitions SET is_open = ?, event = ?, updated_at = ?, document = ? "
            "WHERE transition_id = ?",
            (
                int(transition.is_open),
                transition.event.value,
                format_time(transition.updated_at),
                _dump(transition.to_dict()),
                transition.transition_id,
            ),
        )
        if cursor.rowcount != 1:
            raise StoreIntegrityError(f"no transition {transition.transition_id}")
        self._append_event(transition, detail)

    def _append_event(self, transition: SelectionTransition, detail: Mapping[str, Any]) -> None:
        row = self._one(
            "SELECT COALESCE(MAX(seq), 0) FROM transition_events WHERE transition_id = ?",
            (transition.transition_id,),
        )
        seq = (0 if row is None else int(row[0])) + 1
        self._execute(
            "INSERT INTO transition_events (transition_id, seq, event, at, detail) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                transition.transition_id,
                seq,
                transition.event.value,
                format_time(transition.updated_at),
                _dump(detail),
            ),
        )

    def transition(self, transition_id: str) -> SelectionTransition | None:
        row = self._one(
            "SELECT document FROM transitions WHERE transition_id = ?", (transition_id,)
        )
        return None if row is None else SelectionTransition.from_dict(_load(row[0]))

    def open_transition(self, engagement_id: str) -> SelectionTransition | None:
        row = self._one(
            "SELECT document FROM transitions WHERE engagement_id = ? AND is_open = 1",
            (engagement_id,),
        )
        return None if row is None else SelectionTransition.from_dict(_load(row[0]))

    def open_transitions(self) -> list[SelectionTransition]:
        """Every open transition, of every engagement, oldest first."""
        rows = self._all(
            "SELECT document FROM transitions WHERE is_open = 1 "
            "ORDER BY julianday(created_at), rowid"
        )
        return [SelectionTransition.from_dict(_load(row[0])) for row in rows]

    def last_closed_transition(self, engagement_id: str) -> SelectionTransition | None:
        row = self._one(
            "SELECT document FROM transitions WHERE engagement_id = ? AND is_open = 0 "
            "ORDER BY julianday(updated_at) DESC, rowid DESC LIMIT 1",
            (engagement_id,),
        )
        return None if row is None else SelectionTransition.from_dict(_load(row[0]))

    def transition_events(self, transition_id: str) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT seq, event, at, detail FROM transition_events WHERE transition_id = ? "
            "ORDER BY seq",
            (transition_id,),
        )
        return [
            {"seq": int(row[0]), "event": row[1], "at": row[2], "detail": _load(row[3])}
            for row in rows
        ]

    # --- requests, issued documents and decisions ----------------------------------------

    def put_request(self, request: SessionRequest) -> None:
        self._execute(
            "INSERT INTO requests (request_id, engagement_id, content_digest, state, is_open, "
            "created_at, document) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (request_id) DO "
            "UPDATE SET state = excluded.state, is_open = excluded.is_open, "
            "document = excluded.document",
            (
                request.request_id,
                request.engagement_id,
                request.content_digest or "",
                request.state.value,
                int(request.state.is_open),
                format_time(request.created_at),
                _dump(request.to_dict()),
            ),
        )

    def request(self, request_id: str) -> SessionRequest | None:
        row = self._one("SELECT document FROM requests WHERE request_id = ?", (request_id,))
        return None if row is None else SessionRequest.from_dict(_load(row[0]))

    def open_request(self, engagement_id: str) -> SessionRequest | None:
        row = self._one(
            "SELECT document FROM requests WHERE engagement_id = ? AND is_open = 1",
            (engagement_id,),
        )
        return None if row is None else SessionRequest.from_dict(_load(row[0]))

    def requests(self, state: str | None = None, limit: int = 100) -> list[SessionRequest]:
        if state is None:
            rows = self._all(
                "SELECT document FROM requests "
                "ORDER BY julianday(created_at) DESC, rowid DESC LIMIT ?",
                (limit,),
            )
        else:
            rows = self._all(
                "SELECT document FROM requests WHERE state = ? "
                "ORDER BY julianday(created_at) DESC, rowid DESC LIMIT ?",
                (state, limit),
            )
        return [SessionRequest.from_dict(_load(row[0])) for row in rows]

    def insert_issued(self, issued: IssuedDocument) -> None:
        self._execute(
            "INSERT INTO issued_documents (decision_id, operation, epoch, request_id, "
            "transition_id, issued_at, document) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                issued.decision_id,
                issued.operation,
                issued.epoch,
                issued.request_id,
                issued.transition_id,
                format_time(issued.issued_at),
                issued.document,
            ),
        )

    def issued(self, decision_id: str) -> IssuedDocument | None:
        row = self._one(
            "SELECT decision_id, operation, epoch, request_id, transition_id, issued_at, document "
            "FROM issued_documents WHERE decision_id = ?",
            (decision_id,),
        )
        if row is None:
            return None
        return IssuedDocument(
            row[0], row[1], row[2], row[3], row[4], _required_time(row[5]), bytes(row[6])
        )

    def transition_id_used(self, transition_id: str) -> bool:
        """Whether *transition_id* was ever issued, recorded or retired (never reused)."""
        for sql in (
            "SELECT 1 FROM issued_documents WHERE transition_id = ?",
            "SELECT 1 FROM transitions WHERE transition_id = ?",
            "SELECT 1 FROM retired_ids WHERE retired_id = ?",
        ):
            if self._one(sql, (transition_id,)) is not None:
                return True
        return False

    def insert_decision(self, decision: DecisionRow) -> None:
        self._execute(
            "INSERT INTO decisions (decision_id, operation, verdict, engagement_id, request_id, "
            "transition_id, epoch, decided_by, decided_at, key_fingerprint, received_at, state, "
            "document, signature, response) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                decision.decision_id,
                decision.operation,
                decision.verdict,
                decision.engagement_id,
                decision.request_id,
                decision.transition_id,
                decision.epoch,
                decision.decided_by,
                format_time(decision.decided_at),
                decision.key_fingerprint,
                format_time(decision.received_at),
                decision.state,
                decision.document,
                decision.signature,
                _dump(decision.response),
            ),
        )

    def set_decision_state(self, decision_id: str, state: str) -> None:
        self._execute("UPDATE decisions SET state = ? WHERE decision_id = ?", (state, decision_id))

    def decision(self, decision_id: str) -> DecisionRow | None:
        rows = self._decisions("WHERE decision_id = ?", (decision_id,))
        return rows[0] if rows else None

    def decisions(self) -> list[DecisionRow]:
        """Every recorded decision, oldest first (verified again at every start)."""
        return self._decisions("ORDER BY julianday(received_at), rowid", ())

    def _decisions(self, clause: str, parameters: tuple[Any, ...]) -> list[DecisionRow]:
        rows = self._all(
            "SELECT decision_id, operation, verdict, engagement_id, request_id, transition_id, "  # noqa: S608 - the clause is a constant of this module
            "epoch, decided_by, decided_at, key_fingerprint, received_at, state, document, "
            f"signature, response FROM decisions {clause}",
            parameters,
        )
        return [
            DecisionRow(
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                row[6],
                row[7],
                _required_time(row[8]),
                row[9],
                _required_time(row[10]),
                row[11],
                bytes(row[12]),
                row[13],
                _load(row[14]),
            )
            for row in rows
        ]

    # --- tasks and attestations ----------------------------------------------------------

    def set_task_observer(self, observer: TaskObserver | None) -> None:
        """Install the one observer :meth:`put_task` calls (``None`` removes it)."""
        with self._lock:
            self._task_observer = observer

    def put_task(self, task: TaskRecord, *, prompt: str | None = None) -> None:
        """Insert or update a task. *prompt* is stored with a new task only: the host keeps
        the text until the dispatch has it (:meth:`clear_task_prompt`), never in a log. The task
        observer, when one is installed, is then called in the same transaction with the task's
        previous record (``None`` for a new task) and this one. A follow-up's ``follow_up_of``
        is written with the new task and never changed (R2 section 6.3); ``deferred_since`` is
        the start of the task's deferral for capacity while it lasts (R2 section 6.6). A
        settled task's outcome is frozen (R2 section 6.5): a record that changes its
        ``status``, ``response``, ``error``, ``outcome_class``, ``executor_report`` or
        ``settled_at`` is refused with :class:`StoreIntegrityError` before anything is written,
        whatever the worker reported; the one change allowed is R1a D15's tombstone, which
        drops the response (:meth:`TaskRecord.tombstone`)."""
        observer = self._task_observer
        previous = self.task(task.task_id)
        if previous is not None and previous.is_settled:
            _check_settled(previous, task)
        self._execute(
            "INSERT INTO tasks (task_id, engagement_id, origin, payload_sha256, status, "
            "dispatch_state, accepted_at, settled_at, response_pruned, prompt, follow_up_of, "
            "deferred_since, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (task_id) DO UPDATE SET "
            "status = excluded.status, dispatch_state = excluded.dispatch_state, "
            "settled_at = excluded.settled_at, response_pruned = excluded.response_pruned, "
            "deferred_since = excluded.deferred_since, document = excluded.document",
            (
                task.task_id,
                task.engagement_id,
                task.origin.value,
                task.payload_sha256,
                task.status.value,
                task.dispatch_state.value,
                format_time(task.accepted_at),
                None if task.settled_at is None else format_time(task.settled_at),
                int(task.response_pruned),
                prompt,
                task.follow_up_of,
                None if task.deferred is None else format_time(task.deferred.since),
                _dump(task.to_dict()),
            ),
        )
        if observer is not None:
            observer(previous, task)

    def task(self, task_id: str) -> TaskRecord | None:
        row = self._one("SELECT document FROM tasks WHERE task_id = ?", (task_id,))
        return None if row is None else TaskRecord.from_dict(_load(row[0]))

    def task_prompt(self, task_id: str) -> str | None:
        """The prompt a task was taken in with, until it was cleared."""
        row = self._one("SELECT prompt FROM tasks WHERE task_id = ?", (task_id,))
        return None if row is None or row[0] is None else str(row[0])

    def clear_task_prompt(self, task_id: str) -> None:
        self._execute("UPDATE tasks SET prompt = NULL WHERE task_id = ?", (task_id,))

    def open_tasks(self, engagement_id: str) -> list[TaskRecord]:
        """The engagement's tasks not yet settled, in any dispatch state, oldest first."""
        rows = self._all(
            "SELECT document FROM tasks WHERE engagement_id = ? AND settled_at IS NULL "
            "ORDER BY julianday(accepted_at), rowid",
            (engagement_id,),
        )
        return [TaskRecord.from_dict(_load(row[0])) for row in rows]

    def tasks_waiting(self, engagement_id: str) -> list[TaskRecord]:
        """Tasks taken in but not dispatched or closed (accepted or deferred)."""
        rows = self._all(
            "SELECT document FROM tasks WHERE engagement_id = ? AND settled_at IS NULL "
            "AND dispatch_state IN ('accepted', 'deferred') "
            "ORDER BY julianday(accepted_at), rowid",
            (engagement_id,),
        )
        return [TaskRecord.from_dict(_load(row[0])) for row in rows]

    def deferred_tasks(self) -> list[TaskRecord]:
        """Every task deferred for capacity and not settled, oldest intake first: those the
        sweep closes once they have waited too long (R2 section 6.6)."""
        rows = self._all(
            "SELECT document FROM tasks WHERE deferred_since IS NOT NULL AND settled_at IS NULL "
            "ORDER BY julianday(accepted_at), rowid"
        )
        return [TaskRecord.from_dict(_load(row[0])) for row in rows]

    def dispatched_tasks(self) -> list[TaskRecord]:
        """The tasks dispatched and not settled (committed, opened, launched or running),
        oldest first: those whose deadline the host watches by its own clock while a link is
        down (R2 section 6.2)."""
        rows = self._all(
            "SELECT document FROM tasks WHERE settled_at IS NULL AND dispatch_state IN "
            "('committed', 'opened', 'launched', 'running') "
            "ORDER BY julianday(accepted_at), rowid"
        )
        return [TaskRecord.from_dict(_load(row[0])) for row in rows]

    def tasks_to_reconcile(self) -> list[TaskRecord]:
        """Section 8.6 at a host start: the tasks an earlier epoch left dispatched and not
        settled, and the settled ones whose termination is still pending, oldest first.

        The ``LIKE`` only narrows the rows read: it matches a pending ``termination`` in both
        stored forms, R1a's (``{"leftovers_ended", "state", "verified_at"}``) and R2's
        (``{"at", "leftovers_ended", "sides", "state"}``), keys sorted; the parsed records
        decide."""
        rows = self._all(
            "SELECT document FROM tasks WHERE (settled_at IS NULL AND dispatch_state IN "
            "('committed', 'opened', 'launched', 'running')) OR (dispatch_state = 'settled' "
            "AND document LIKE ?) ORDER BY julianday(accepted_at), rowid",
            ('%"termination":{%"state":"pending"%',),
        )
        found = [TaskRecord.from_dict(_load(row[0])) for row in rows]
        return [
            task
            for task in found
            if task.dispatch_id is not None
            and (not task.is_settled or task.termination.state is TerminationState.PENDING)
        ]

    def settled_tasks_beyond(self, retained: int) -> list[TaskRecord]:
        """Settled, unpruned tasks older than the *retained* most recent ones (D15)."""
        rows = self._all(
            "SELECT document FROM tasks WHERE settled_at IS NOT NULL AND response_pruned = 0 "
            "ORDER BY julianday(settled_at) DESC, rowid DESC LIMIT -1 OFFSET ?",
            (retained,),
        )
        return [TaskRecord.from_dict(_load(row[0])) for row in rows]

    def insert_attestation_use(self, use: AttestationUse) -> None:
        self._execute(
            "INSERT INTO attestation_uses (attestation_id, codex_thread_id, content_digest, "
            "bound_kind, bound_id, session_id, selection_revision, consumed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                use.attestation_id,
                use.codex_thread_id,
                use.content_digest,
                use.bound_kind,
                use.bound_id,
                use.session_id,
                use.selection_revision,
                format_time(use.consumed_at),
            ),
        )

    def attestation_use(self, attestation_id: str) -> AttestationUse | None:
        rows = self._attestation_uses("WHERE attestation_id = ?", (attestation_id,))
        return rows[0] if rows else None

    def unreported_attestation_uses(self) -> list[AttestationUse]:
        return self._attestation_uses(
            "WHERE reported_at IS NULL ORDER BY julianday(consumed_at), rowid", ()
        )

    def mark_attestation_reported(self, attestation_id: str, at: datetime) -> None:
        self._execute(
            "UPDATE attestation_uses SET reported_at = ? WHERE attestation_id = ? "
            "AND reported_at IS NULL",
            (format_time(at), attestation_id),
        )

    def _attestation_uses(self, clause: str, parameters: tuple[Any, ...]) -> list[AttestationUse]:
        rows = self._all(
            "SELECT attestation_id, codex_thread_id, content_digest, bound_kind, bound_id, "  # noqa: S608 - the clause is a constant of this module
            "session_id, selection_revision, consumed_at, reported_at FROM attestation_uses "
            f"{clause}",
            parameters,
        )
        return [
            AttestationUse(
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                None if row[6] is None else int(row[6]),
                _required_time(row[7]),
                _time(row[8]),
            )
            for row in rows
        ]

    # --- holds ---------------------------------------------------------------------------

    def put_hold(self, hold: RecoveryHold) -> None:
        self._execute(
            "INSERT INTO holds (hold_id, kind, is_open, opened_at, document) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (hold_id) DO UPDATE SET "
            "is_open = excluded.is_open, document = excluded.document",
            (
                hold.hold_id,
                hold.kind.value,
                int(hold.is_open),
                format_time(hold.opened_at),
                _dump(hold.to_dict()),
            ),
        )

    def hold(self, hold_id: str) -> RecoveryHold | None:
        row = self._one("SELECT document FROM holds WHERE hold_id = ?", (hold_id,))
        return None if row is None else RecoveryHold.from_dict(_load(row[0]))

    def open_holds(self) -> list[RecoveryHold]:
        rows = self._all(
            "SELECT document FROM holds WHERE is_open = 1 ORDER BY julianday(opened_at), rowid"
        )
        return [RecoveryHold.from_dict(_load(row[0])) for row in rows]

    def holds_of(self, transition_id: str) -> list[RecoveryHold]:
        """Every hold naming *transition_id*, open or released, oldest first."""
        rows = self._all(
            "SELECT document FROM holds WHERE document LIKE ? ORDER BY julianday(opened_at), rowid",
            (f'%"transition_id":"{transition_id}"%',),
        )
        found = [RecoveryHold.from_dict(_load(row[0])) for row in rows]
        return [hold for hold in found if hold.transition_id == transition_id]

    def holds_of_task(self, task_id: str) -> list[RecoveryHold]:
        """Every hold naming *task_id*, open or released, oldest first."""
        rows = self._all(
            "SELECT document FROM holds WHERE document LIKE ? ORDER BY julianday(opened_at), rowid",
            (f'%"task_id":"{task_id}"%',),
        )
        found = [RecoveryHold.from_dict(_load(row[0])) for row in rows]
        return [hold for hold in found if hold.task_id == task_id]

    # --- drains (D33) ----------------------------------------------------------------------

    def put_drain(self, drain: DrainRow) -> None:
        self._execute(
            "INSERT INTO drains (drain_id, transition_id, session_id, state, created_at, "
            "updated_at, document) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (drain_id) DO "
            "UPDATE SET state = excluded.state, updated_at = excluded.updated_at, "
            "document = excluded.document",
            (
                drain.drain_id,
                drain.transition_id,
                drain.session_id,
                drain.state,
                format_time(drain.created_at),
                format_time(drain.updated_at),
                _dump(drain.document),
            ),
        )

    def drain(self, drain_id: str) -> DrainRow | None:
        row = self._one(
            "SELECT drain_id, transition_id, session_id, state, created_at, updated_at, "
            "document FROM drains WHERE drain_id = ?",
            (drain_id,),
        )
        return None if row is None else _drain_row(row)

    def drains_of(self, transition_id: str) -> list[DrainRow]:
        """Every drain recorded for *transition_id*, oldest first."""
        rows = self._all(
            "SELECT drain_id, transition_id, session_id, state, created_at, updated_at, "
            "document FROM drains WHERE transition_id = ? ORDER BY julianday(created_at), rowid",
            (transition_id,),
        )
        return [_drain_row(row) for row in rows]

    # --- extensions (section 6.6, D30) ---------------------------------------------------

    def put_extension(self, extension: ExtensionRow) -> None:
        """Insert or update an extension's row; its task, dispatch and time recorded stay."""
        self._execute(
            "INSERT INTO extensions (decision_id, task_id, dispatch_id, outcome, recorded_at, "
            "document) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (decision_id) DO UPDATE SET outcome = excluded.outcome, "
            "document = excluded.document",
            (
                extension.decision_id,
                extension.task_id,
                extension.dispatch_id,
                extension.outcome,
                format_time(extension.recorded_at),
                _dump(extension.document),
            ),
        )

    def extension(self, decision_id: str) -> ExtensionRow | None:
        row = self._one(
            "SELECT decision_id, task_id, dispatch_id, outcome, recorded_at, document "
            "FROM extensions WHERE decision_id = ?",
            (decision_id,),
        )
        return None if row is None else _extension_row(row)

    def extensions_of(self, task_id: str) -> list[ExtensionRow]:
        """Every extension recorded for *task_id*, oldest first."""
        rows = self._all(
            "SELECT decision_id, task_id, dispatch_id, outcome, recorded_at, document "
            "FROM extensions WHERE task_id = ? "
            "ORDER BY julianday(recorded_at), rowid",
            (task_id,),
        )
        return [_extension_row(row) for row in rows]

    def extensions_in(self, outcome: str) -> list[ExtensionRow]:
        """Every extension whose outcome is *outcome*, oldest first."""
        rows = self._all(
            "SELECT decision_id, task_id, dispatch_id, outcome, recorded_at, document "
            "FROM extensions WHERE outcome = ? "
            "ORDER BY julianday(recorded_at), rowid",
            (outcome,),
        )
        return [_extension_row(row) for row in rows]

    # --- skill installations (R2 sections 7.1 and 8.1) -----------------------------------

    def put_skill_installation(self, installation: SkillInstallation) -> None:
        """Record a registration, or its later state; the store keeps one active worker
        registration per engagement, one active path per agent and one active install id per
        engagement (``StoreIntegrityError`` at the commit otherwise)."""
        self._execute(
            "INSERT INTO skill_installations (registration_id, engagement_id, agent, install_id, "
            "path, is_active, registered_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (registration_id) DO UPDATE SET is_active = excluded.is_active, "
            "document = excluded.document",
            (
                installation.registration_id,
                installation.engagement_id,
                installation.agent.value,
                installation.install_id,
                installation.path,
                int(installation.is_active),
                format_time(installation.registered_at),
                _dump(installation.to_dict()),
            ),
        )

    def skill_installation(self, registration_id: str) -> SkillInstallation | None:
        row = self._one(
            "SELECT document FROM skill_installations WHERE registration_id = ?",
            (registration_id,),
        )
        return None if row is None else SkillInstallation.from_dict(_load(row[0]))

    def skill_installations(
        self, engagement_id: str, *, active_only: bool = False
    ) -> list[SkillInstallation]:
        """*engagement_id*'s registrations, oldest first; only the active ones if asked."""
        clause = " AND is_active = 1" if active_only else ""
        rows = self._all(
            "SELECT document FROM skill_installations WHERE engagement_id = ?"  # noqa: S608 - the clause is a constant of this method
            f"{clause} ORDER BY julianday(registered_at), rowid",
            (engagement_id,),
        )
        return [SkillInstallation.from_dict(_load(row[0])) for row in rows]

    def active_worker_installation(self, engagement_id: str) -> SkillInstallation | None:
        """*engagement_id*'s one active worker skill registration, if any."""
        return self._active_installation(
            "engagement_id = ? AND agent = ?", (engagement_id, SkillAgent.CLAUDE.value)
        )

    def active_installation_at(self, agent: SkillAgent, path: str) -> SkillInstallation | None:
        """The active registration of *agent*'s skill at *path*, of any engagement."""
        return self._active_installation("agent = ? AND path = ?", (agent.value, path))

    def active_installation_of(
        self, engagement_id: str, install_id: str
    ) -> SkillInstallation | None:
        """*engagement_id*'s active registration of *install_id*, if any."""
        return self._active_installation(
            "engagement_id = ? AND install_id = ?", (engagement_id, install_id)
        )

    def _active_installation(
        self, clause: str, parameters: tuple[Any, ...]
    ) -> SkillInstallation | None:
        row = self._one(
            "SELECT document FROM skill_installations WHERE is_active = 1 AND "  # noqa: S608 - the clause is a constant of this module
            f"{clause}",
            parameters,
        )
        return None if row is None else SkillInstallation.from_dict(_load(row[0]))

    # --- task events and their streams (R2 sections 6.1 and 6.2) -------------------------

    def insert_event(self, event: EventRow) -> None:
        """Store one event; its event id, and its task's ``seq``, are each unique."""
        self._execute(
            f"INSERT INTO events ({_EVENT_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.task_id,
                event.seq,
                event.event_id,
                event.kind,
                event.event_class,
                event.part,
                event.executor_seq,
                format_time(event.ingested_at),
                int(event.late),
                int(event.compacted),
                event.content_sha256,
                event.logical_bytes,
                _dump(event.document),
            ),
        )
        self._add_event_bytes(event.logical_bytes)

    def event(self, event_id: str) -> EventRow | None:
        """The event stored under *event_id*, of whichever task."""
        rows = self._events("WHERE event_id = ?", (event_id,))
        return rows[0] if rows else None

    def events_after(self, task_id: str, after: int, limit: int) -> list[EventRow]:
        """*task_id*'s events with ``seq`` above *after*, in order, at most *limit*."""
        return self._events(
            "WHERE task_id = ? AND seq > ? ORDER BY seq LIMIT ?", (task_id, after, limit)
        )

    def has_event(self, task_id: str, kind: str) -> bool:
        """Whether *task_id* has an event of *kind*."""
        row = self._one(
            "SELECT 1 FROM events WHERE task_id = ? AND kind = ? LIMIT 1", (task_id, kind)
        )
        return row is not None

    def events_of(self, task_id: str, kinds: tuple[str, ...]) -> list[EventRow]:
        """*task_id*'s events of *kinds*, in ``seq`` order."""
        if not kinds:
            return []
        marks = ", ".join("?" for _ in kinds)
        return self._events(
            f"WHERE task_id = ? AND kind IN ({marks}) ORDER BY seq", (task_id, *kinds)
        )

    def _events(self, clause: str, parameters: tuple[Any, ...]) -> list[EventRow]:
        rows = self._all(
            f"SELECT {_EVENT_COLUMNS} FROM events {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_event_row(row) for row in rows]

    # --- reclamation, compaction and the event tombstone (R2 section 6.6) ----------------

    def event_bytes(self) -> int:
        """The logical bytes of every stored event: the total of ``events.logical_bytes``,
        kept with every write that changes it."""
        value = self._meta(EVENT_BYTES)
        return 0 if value is None else int(value)

    def _add_event_bytes(self, delta: int) -> None:
        if delta:
            self._execute(
                "INSERT INTO store_meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE "
                "SET value = CAST(CAST(store_meta.value AS INTEGER) + ? AS TEXT)",
                (EVENT_BYTES, str(max(0, delta)), delta),
            )

    def prunable_events(self, limit: int) -> list[EventSize]:
        """Reclamation's first step, oldest first (``ingest_seq``), at most *limit*: the
        progress events of settled tasks, and every late event, of either class (late events
        are reclaimable like progress, R2 section 6.2)."""
        settled = (
            "EXISTS (SELECT 1 FROM tasks t WHERE t.task_id = e.task_id "
            "AND t.settled_at IS NOT NULL)"
        )
        columns = "e.ingest_seq, e.task_id, e.seq, e.class, e.late, e.logical_bytes"
        progress = self._all(
            f"SELECT {columns} FROM events e WHERE e.class = 'progress' AND e.compacted = 0 "  # noqa: S608 - constants of this module
            f"AND (e.late = 1 OR {settled}) ORDER BY e.ingest_seq LIMIT ?",
            (limit,),
        )
        late = self._all(
            f"SELECT {columns} FROM events e WHERE e.class = 'control' AND e.compacted = 0 "  # noqa: S608 - constants of this module
            "AND e.late = 1 ORDER BY e.ingest_seq LIMIT ?",
            (limit,),
        )
        rows = sorted([*progress, *late], key=lambda row: int(row[0]))[:limit]
        return [
            EventSize(
                ingest_seq=int(row[0]),
                task_id=row[1],
                seq=int(row[2]),
                event_class=row[3],
                late=bool(row[4]),
                logical_bytes=int(row[5]),
            )
            for row in rows
        ]

    def reducible_events(self, limit: int) -> list[EventRow]:
        """Reclamation's second step, oldest first, at most *limit*: the control events of
        settled tasks whose stream is final that still count logical bytes (never reduced; a
        compacted pair's summaries count theirs until then). Late events are the first step's."""
        return self._events(
            "WHERE part IS NOT NULL AND logical_bytes > 0 "
            "AND EXISTS (SELECT 1 FROM tasks t WHERE t.task_id = events.task_id "
            "AND t.settled_at IS NOT NULL) "
            "AND EXISTS (SELECT 1 FROM event_streams s WHERE s.task_id = events.task_id "
            "AND s.reports_state != 'pending') "
            "ORDER BY ingest_seq LIMIT ?",
            (limit,),
        )

    def acknowledged_replies(
        self, task_ids: Sequence[str], after: int, limit: int
    ) -> list[tuple[int, ReplyRow]]:
        """Reclamation's third step: the replies of *task_ids* whose receipt reached
        ``acknowledged`` or ``used`` (the caller checks ``acknowledged`` itself) while their
        question's event or their own is not compacted yet, each with its key, the
        ``ingest_seq`` of the first of the two stored: oldest first, keys above *after*, at
        most *limit*. A caller that passes over a reply reads on after its key. An imported
        reply has no event of its own, and its question may not have been ingested."""
        if not task_ids:
            return []
        marks = ", ".join("?" for _ in task_ids)
        rows = self._all(
            "SELECT COALESCE(q.ingest_seq, e.ingest_seq) AS pair_key, "  # noqa: S608 - constants of this module
            f"{', '.join('r.' + name for name in _REPLY_COLUMNS.split(', '))} "
            "FROM replies r "
            "LEFT JOIN events q ON q.event_id = r.question_event_id "
            "LEFT JOIN events e ON e.event_id = r.event_id "
            f"WHERE r.task_id IN ({marks}) AND r.level IN ('acknowledged', 'used') "
            "AND ((q.ingest_seq IS NOT NULL AND q.compacted = 0) "
            "OR (e.ingest_seq IS NOT NULL AND e.compacted = 0)) "
            "AND COALESCE(q.ingest_seq, e.ingest_seq) > ? "
            "ORDER BY pair_key LIMIT ?",
            (*task_ids, after, limit),
        )
        return [(int(row[0]), _reply_row(row[1:])) for row in rows]

    def delete_events(self, ingest_seqs: Sequence[int]) -> int:
        """Delete the events stored under *ingest_seqs*; the logical bytes freed."""
        freed = 0
        for start in range(0, len(ingest_seqs), _CHUNK):
            chunk = tuple(ingest_seqs[start : start + _CHUNK])
            marks = ", ".join("?" for _ in chunk)
            row = self._one(
                f"SELECT COALESCE(SUM(logical_bytes), 0) FROM events WHERE ingest_seq IN ({marks})",  # noqa: S608 - placeholders only
                chunk,
            )
            freed += 0 if row is None else int(row[0])
            self._execute(f"DELETE FROM events WHERE ingest_seq IN ({marks})", chunk)  # noqa: S608 - placeholders only
        self._add_event_bytes(-freed)
        return freed

    def compact_event(self, row: EventRow, document: Mapping[str, Any], logical_bytes: int) -> None:
        """Store *row*'s summary: *document* in place of its envelope, ``compacted``, counting
        *logical_bytes* (0 once reduced into its task's record). Its id, sequence, kind and
        content digest stay."""
        self._execute(
            "UPDATE events SET compacted = 1, logical_bytes = ?, document = ? WHERE event_id = ?",
            (logical_bytes, _dump(document), row.event_id),
        )
        self._add_event_bytes(logical_bytes - row.logical_bytes)

    def delete_task_events(self, task_id: str) -> int:
        """The event tombstone (R2 section 6.6, R1a D15): delete every event of *task_id* and
        clear its replies' bodies, whose rows keep their receipts and what binds them; the
        logical bytes freed."""
        row = self._one(
            "SELECT COALESCE(SUM(logical_bytes), 0) FROM events WHERE task_id = ?", (task_id,)
        )
        freed = 0 if row is None else int(row[0])
        self._execute("DELETE FROM events WHERE task_id = ?", (task_id,))
        self._execute(
            "UPDATE replies SET body = NULL WHERE task_id = ? AND body IS NOT NULL", (task_id,)
        )
        self._add_event_bytes(-freed)
        return freed

    def clear_reply_body(self, reply_id: str) -> None:
        """A compacted reply keeps its receipt and what binds it, not its body."""
        self._execute("UPDATE replies SET body = NULL WHERE reply_id = ?", (reply_id,))

    def replies_of(self, reply_ids: Sequence[str]) -> dict[str, ReplyRow]:
        """The replies stored under *reply_ids*, by id (a compacted reply's summary shows its
        receipt from its row)."""
        found: dict[str, ReplyRow] = {}
        for start in range(0, len(reply_ids), _CHUNK):
            chunk = tuple(reply_ids[start : start + _CHUNK])
            marks = ", ".join("?" for _ in chunk)
            for row in self._replies(f"WHERE reply_id IN ({marks})", chunk):
                found[row.reply_id] = row
        return found

    # --- the physical store (R2 section 6.6, D20) ------------------------------------------

    def measure(self) -> StoreMeasure:
        """The store's files as they are now: its pages, those in its free list, the
        write-ahead log's size, and the volume's free space."""
        with self._lock:
            page_size = self._pragma("page_size")
            pages = self._pragma("page_count")
            free = self._pragma("freelist_count")
        return StoreMeasure(
            at=utc_now(),
            database_bytes=pages * page_size,
            free_page_bytes=free * page_size,
            wal_bytes=_file_size(Path(f"{self.path}-wal")),
            volume_free_bytes=_volume_free(self.path.parent),
        )

    def _pragma(self, name: str) -> int:
        row = self._one(f"SELECT * FROM pragma_{name}()")  # noqa: S608 - names of this module
        return 0 if row is None else int(row[0])

    def checkpoint(self) -> CheckpointResult:
        """One passive checkpoint: the log's frames written back as far as no reader's snapshot
        holds them; it never waits for a reader. Outside any transaction."""
        with self._lock:
            if self._depth:
                raise RuntimeError("a checkpoint inside a transaction")
            try:
                row = self._connection.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            except sqlite3.Error as exc:
                raise StorageUnavailableError(f"the store cannot be checkpointed ({exc})") from None
        if row is None:
            return CheckpointResult(False, 0, 0)
        return CheckpointResult(bool(row[0]), int(row[1]), int(row[2]))

    def holders(self) -> list[dict[str, Any]]:
        """The other processes that hold the store's files open (R2 section 6.6,
        ``store_reader_pinned``), read from ``/proc/*/fd``: each one's ``pid`` and ``command``
        (its name, ``None`` where it cannot be read), by pid. A process whose descriptors
        cannot be read, another user's, is not listed; the list is empty where ``/proc``
        cannot be read."""
        base = str(self.path.resolve())
        targets = {base, f"{base}-wal", f"{base}-shm"}
        own = os.getpid()
        try:
            entries = list(Path("/proc").iterdir())
        except OSError:
            return []
        found: list[dict[str, Any]] = []
        for entry in entries:
            if not entry.name.isdigit() or int(entry.name) == own:
                continue
            try:
                descriptors = list((entry / "fd").iterdir())
            except OSError:
                continue
            for descriptor in descriptors:
                try:
                    target = str(descriptor.readlink())
                except OSError:
                    continue
                if target in targets:
                    found.append({"pid": int(entry.name), "command": _command_name(entry)})
                    break
        return sorted(found, key=lambda item: int(item["pid"]))

    def event_stream(self, task_id: str) -> EventStreamRow | None:
        rows = self._event_streams("WHERE task_id = ?", (task_id,))
        return rows[0] if rows else None

    def put_event_stream(self, stream: EventStreamRow) -> None:
        """Insert or update a task's stream."""
        self._execute(
            f"INSERT INTO event_streams ({_STREAM_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) "  # noqa: S608 - the columns are a constant of this module
            "ON CONFLICT (task_id) DO UPDATE SET engagement_id = excluded.engagement_id, "
            "latest_seq = excluded.latest_seq, "
            "earliest_retained_seq = excluded.earliest_retained_seq, "
            "reports_state = excluded.reports_state, updated_at = excluded.updated_at, "
            "document = excluded.document",
            (
                stream.task_id,
                stream.engagement_id,
                stream.latest_seq,
                stream.earliest_retained_seq,
                stream.reports_state,
                format_time(stream.updated_at),
                _dump(stream.document),
            ),
        )

    def pending_event_streams(self) -> list[EventStreamRow]:
        """The streams whose ``reports_state`` is still ``pending``, in the order they began."""
        return self._event_streams("WHERE reports_state = 'pending' ORDER BY rowid", ())

    def finished_event_streams(self, limit: int) -> list[EventStreamRow]:
        """The streams whose ``reports_state`` is final, most recently changed first."""
        return self._event_streams(
            "WHERE reports_state != 'pending' "
            "ORDER BY julianday(updated_at) DESC, rowid DESC LIMIT ?",
            (limit,),
        )

    def _event_streams(self, clause: str, parameters: tuple[Any, ...]) -> list[EventStreamRow]:
        rows = self._all(
            f"SELECT {_STREAM_COLUMNS} FROM event_streams {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_stream_row(row) for row in rows]

    def stream_cursor(self, stream: str) -> StreamCursor | None:
        """How far the host has read the executor's *stream* (``control`` or ``progress``)."""
        row = self._one(
            "SELECT stream, instance_id, epoch, last_executor_seq, updated_at "
            "FROM stream_cursors WHERE stream = ?",
            (stream,),
        )
        if row is None:
            return None
        return StreamCursor(row[0], row[1], row[2], int(row[3]), _required_time(row[4]))

    def put_stream_cursor(self, cursor: StreamCursor) -> None:
        self._execute(
            "INSERT INTO stream_cursors (stream, instance_id, epoch, last_executor_seq, "
            "updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (stream) DO UPDATE SET "
            "instance_id = excluded.instance_id, epoch = excluded.epoch, "
            "last_executor_seq = excluded.last_executor_seq, updated_at = excluded.updated_at",
            (
                cursor.stream,
                cursor.instance_id,
                cursor.epoch,
                cursor.last_executor_seq,
                format_time(cursor.updated_at),
            ),
        )

    # --- questions and replies (R2 sections 6.3 and 6.6) ---------------------------------

    def insert_question(self, question: QuestionRow) -> None:
        """Store a question with its event; one already stored is kept as it is."""
        self._execute(
            f"INSERT INTO questions ({_QUESTION_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?) "  # noqa: S608 - the columns are a constant of this module
            "ON CONFLICT (event_id) DO NOTHING",
            (
                question.event_id,
                question.task_id,
                question.seq,
                question.state,
                int(question.holds_share),
                _dump(question.document),
            ),
        )

    def update_question(self, question: QuestionRow) -> None:
        """Store a question's state, its share and its document."""
        self._execute(
            "UPDATE questions SET state = ?, holds_share = ?, document = ? WHERE event_id = ?",
            (
                question.state,
                int(question.holds_share),
                _dump(question.document),
                question.event_id,
            ),
        )

    def question(self, event_id: str) -> QuestionRow | None:
        rows = self._questions("WHERE event_id = ?", (event_id,))
        return rows[0] if rows else None

    def questions_holding(self, task_id: str) -> list[QuestionRow]:
        """*task_id*'s questions that still hold a share, in the order they were asked."""
        return self._questions("WHERE task_id = ? AND holds_share = 1 ORDER BY seq", (task_id,))

    def _questions(self, clause: str, parameters: tuple[Any, ...]) -> list[QuestionRow]:
        rows = self._all(
            f"SELECT {_QUESTION_COLUMNS} FROM questions {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_question_row(row) for row in rows]

    def insert_reply(self, reply: ReplyRow) -> None:
        """Store a reply: its id, its question and its event id are each unique (one reply per
        question, D9)."""
        self._execute(
            f"INSERT INTO replies ({_REPLY_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                reply.reply_id,
                reply.engagement_id,
                reply.task_id,
                reply.question_event_id,
                reply.event_id,
                reply.body_sha256,
                reply.body_bytes,
                reply.level,
                format_time(reply.accepted_at),
                _blob(reply.body),
                _dump(reply.document),
            ),
        )

    def update_reply(self, reply: ReplyRow) -> None:
        """Store a reply's level, body and receipt; what binds it never changes."""
        self._execute(
            "UPDATE replies SET level = ?, body = ?, document = ? WHERE reply_id = ?",
            (reply.level, _blob(reply.body), _dump(reply.document), reply.reply_id),
        )

    def reply(self, reply_id: str) -> ReplyRow | None:
        rows = self._replies("WHERE reply_id = ?", (reply_id,))
        return rows[0] if rows else None

    def reply_to(self, question_event_id: str) -> ReplyRow | None:
        """The reply accepted for a question, if any (one per question, D9)."""
        rows = self._replies("WHERE question_event_id = ?", (question_event_id,))
        return rows[0] if rows else None

    def _replies(self, clause: str, parameters: tuple[Any, ...]) -> list[ReplyRow]:
        rows = self._all(
            f"SELECT {_REPLY_COLUMNS} FROM replies {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_reply_row(row) for row in rows]

    # --- the capacity ledger (R2 section 6.6, D18) -----------------------------------------

    def insert_reservation(self, reservation: ReservationRow) -> None:
        """Store a task's new reservation; the store refuses a second live one for a task."""
        self._execute(
            f"INSERT INTO capacity_reservations ({_RESERVATION_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                reservation.reservation_id,
                reservation.task_id,
                reservation.engagement_id,
                int(reservation.is_live),
                int(reservation.is_held),
                reservation.size,
                reservation.grant_state,
                format_time(reservation.created_at),
                _dump(reservation.document),
            ),
        )

    def update_reservation(self, reservation: ReservationRow) -> None:
        """Store whether a reservation is live and held, its grant and its document; what binds
        it (its id, task, engagement, size and creation) never changes."""
        self._execute(
            "UPDATE capacity_reservations SET is_live = ?, is_held = ?, grant_state = ?, "
            "document = ? WHERE reservation_id = ?",
            (
                int(reservation.is_live),
                int(reservation.is_held),
                reservation.grant_state,
                _dump(reservation.document),
                reservation.reservation_id,
            ),
        )

    def reservation(self, reservation_id: str) -> ReservationRow | None:
        rows = self._reservations("WHERE reservation_id = ?", (reservation_id,))
        return rows[0] if rows else None

    def live_reservation(self, task_id: str) -> ReservationRow | None:
        """The task's live reservation, if it has one (at most one)."""
        rows = self._reservations("WHERE task_id = ? AND is_live = 1", (task_id,))
        return rows[0] if rows else None

    def held_reservations(self) -> list[ReservationRow]:
        """Every held reservation, of any engagement, oldest first: what the admission check
        counts, since every engagement's events share the store."""
        return self._reservations("WHERE is_held = 1 ORDER BY julianday(created_at), rowid", ())

    def reservations_in(
        self, grant_states: tuple[str, ...], *, live: bool = False
    ) -> list[ReservationRow]:
        """The reservations whose grant is in one of *grant_states*, oldest first; with *live*,
        only the live ones, asked for in the query: a row keeps its last grant state once
        released (a bound grant's stays ``bound``), and rows are never deleted. What the
        reconciliation after a restart asks the executor about, and the tasks a deferral for
        the outbox's capacity waits on."""
        if not grant_states:
            return []
        marks = ", ".join("?" for _ in grant_states)
        live_only = " AND is_live = 1" if live else ""
        return self._reservations(
            f"WHERE grant_state IN ({marks}){live_only} ORDER BY julianday(created_at), rowid",
            grant_states,
        )

    def _reservations(self, clause: str, parameters: tuple[Any, ...]) -> list[ReservationRow]:
        rows = self._all(
            f"SELECT {_RESERVATION_COLUMNS} FROM capacity_reservations {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_reservation_row(row) for row in rows]

    # --- links and commands --------------------------------------------------------------

    def link_state(self, link: str) -> LinkState:
        row = self._one(
            "SELECT link, instance_id, epoch, last_sequence_sent, last_record_sequence, "
            "updated_at, document FROM links WHERE link = ?",
            (link,),
        )
        if row is None:
            raise StorageUnavailableError(f"the store has no link {link}")
        return LinkState(
            row[0], row[1], row[2], int(row[3]), int(row[4]), _required_time(row[5]), _load(row[6])
        )

    def update_link(
        self,
        link: str,
        *,
        instance_id: str | None,
        epoch: str | None,
        at: datetime,
        document: Mapping[str, Any],
    ) -> None:
        self._execute(
            "UPDATE links SET instance_id = ?, epoch = ?, updated_at = ?, document = ? "
            "WHERE link = ?",
            (instance_id, epoch, format_time(at), _dump(document), link),
        )

    def set_record_sequence(self, link: str, sequence: int) -> None:
        self._execute("UPDATE links SET last_record_sequence = ? WHERE link = ?", (sequence, link))

    def rebase_link(
        self,
        link: str,
        *,
        instance_id: str,
        epoch: str,
        record_sequence: int,
        command_sequence: int,
        at: datetime,
        document: Mapping[str, Any],
    ) -> None:
        """Your resolution of a link's integrity failure: the component's record as it now
        is becomes the baseline, and the next command is numbered after its last."""
        self._execute(
            "UPDATE links SET instance_id = ?, epoch = ?, last_record_sequence = ?, "
            "last_sequence_sent = MAX(last_sequence_sent, ?), updated_at = ?, document = ? "
            "WHERE link = ?",
            (
                instance_id,
                epoch,
                record_sequence,
                command_sequence,
                format_time(at),
                _dump(document),
                link,
            ),
        )

    # --- notices (section 8.6, record integrity) -------------------------------------------

    def insert_notice(
        self,
        *,
        link: str,
        record_instance: str,
        record_sequence: int,
        kind: str,
        dispatch_id: str | None,
        transition_id: str | None,
        at: datetime,
        document: Mapping[str, Any],
    ) -> bool:
        """Keep one of a component's records as a notice (once: a record read again is the
        same notice); ``True`` when it is new."""
        cursor = self._execute(
            "INSERT OR IGNORE INTO notices (link, record_instance, record_sequence, kind, "
            "dispatch_id, transition_id, received_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                link,
                record_instance,
                record_sequence,
                kind,
                dispatch_id,
                transition_id,
                format_time(at),
                _dump(document),
            ),
        )
        return cursor.rowcount == 1

    def admission_notice(self, dispatch_id: str) -> dict[str, Any] | None:
        """The first admission notice kept for *dispatch_id*, if any."""
        row = self._one(
            "SELECT document FROM notices WHERE dispatch_id = ? AND kind = 'admission' "
            "ORDER BY julianday(received_at), rowid LIMIT 1",
            (dispatch_id,),
        )
        return None if row is None else _load(row[0])

    def notice_count(self, kind: str, *, since: datetime | None = None) -> int:
        """How many notices of *kind* were kept (since *since*, when given)."""
        if since is None:
            row = self._one("SELECT COUNT(*) FROM notices WHERE kind = ?", (kind,))
        else:
            row = self._one(
                "SELECT COUNT(*) FROM notices WHERE kind = ? "
                "AND julianday(received_at) >= julianday(?)",
                (kind, format_time(since)),
            )
        return 0 if row is None else int(row[0])

    def insert_command(
        self,
        command_id: str,
        link: str,
        receiver_epoch: str,
        kind: str,
        document_for: Callable[[int], Mapping[str, Any]],
        at: datetime,
    ) -> int:
        """Allocate the link's next sequence number and record the command before it is sent.

        *document_for* is called with the sequence and returns the command's document.
        """
        state = self.link_state(link)
        sequence = state.last_sequence_sent + 1
        document = document_for(sequence)
        self._execute("UPDATE links SET last_sequence_sent = ? WHERE link = ?", (sequence, link))
        self._execute(
            "INSERT INTO commands (command_id, link, sequence, receiver_epoch, kind, recorded_at, "
            "document) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (command_id, link, sequence, receiver_epoch, kind, format_time(at), _dump(document)),
        )
        return sequence

    def record_receipt(self, command_id: str, receipt: Mapping[str, Any], at: datetime) -> None:
        self._execute(
            "UPDATE commands SET receipt = ?, answered_at = ? WHERE command_id = ?",
            (_dump(receipt), format_time(at), command_id),
        )

    def command(self, command_id: str) -> CommandRow | None:
        rows = self._commands("WHERE command_id = ?", (command_id,))
        return rows[0] if rows else None

    def commands_for(self, dispatch_id: str) -> list[CommandRow]:
        """Every command recorded for *dispatch_id*, on any link, oldest first."""
        rows = self._commands(
            "WHERE document LIKE ? ORDER BY julianday(recorded_at), sequence",
            (f'%"dispatch_id":"{dispatch_id}"%',),
        )
        return [
            row
            for row in rows
            if isinstance(row.document.get("payload"), dict)
            and row.document["payload"].get("dispatch_id") == dispatch_id
        ]

    def unanswered_commands(self, link: str) -> list[CommandRow]:
        return self._commands("WHERE link = ? AND receipt IS NULL ORDER BY sequence", (link,))

    def _commands(self, clause: str, parameters: tuple[Any, ...]) -> list[CommandRow]:
        rows = self._all(
            "SELECT command_id, link, sequence, receiver_epoch, kind, recorded_at, answered_at, "  # noqa: S608 - the clause is a constant of this module
            f"document, receipt FROM commands {clause}",
            parameters,
        )
        return [
            CommandRow(
                row[0],
                row[1],
                int(row[2]),
                row[3],
                row[4],
                _required_time(row[5]),
                _time(row[6]),
                _load(row[7]),
                None if row[8] is None else _load(row[8]),
            )
            for row in rows
        ]

    # --- refusal receipts (R2 section 6.7, D14; section 13, K11) -------------------------

    def put_refusal_receipt(self, receipt: RefusalReceiptRow, *, expired_before: datetime) -> None:
        """Keep *receipt* in place of any kept for its id (a repeated refusal's digest and
        time), once every receipt refused before *expired_before* is deleted."""
        self._execute(
            "DELETE FROM refusal_receipts WHERE julianday(refused_at) < julianday(?)",
            (format_time(expired_before),),
        )
        self._execute(
            "INSERT INTO refusal_receipts (task_id, source, payload_sha256, code, refused_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (task_id) DO UPDATE SET source = excluded.source, "
            "payload_sha256 = excluded.payload_sha256, code = excluded.code, "
            "refused_at = excluded.refused_at",
            (
                receipt.task_id,
                receipt.source,
                receipt.payload_sha256,
                receipt.code,
                format_time(receipt.refused_at),
            ),
        )

    def refusal_receipt(self, task_id: str) -> RefusalReceiptRow | None:
        """The receipt kept for *task_id*, of whatever code and age: its reader judges both."""
        row = self._one(
            "SELECT task_id, source, payload_sha256, code, refused_at FROM refusal_receipts "
            "WHERE task_id = ?",
            (task_id,),
        )
        return None if row is None else _receipt_row(row)

    def refusals_of(
        self, code: str, payload_sha256: str, since: datetime
    ) -> list[RefusalReceiptRow]:
        """The receipts of *code* holding the digest *payload_sha256*, refused at or after
        *since*, the latest first."""
        rows = self._all(
            "SELECT task_id, source, payload_sha256, code, refused_at FROM refusal_receipts "
            "WHERE code = ? AND payload_sha256 = ? AND julianday(refused_at) >= julianday(?) "
            "ORDER BY julianday(refused_at) DESC, rowid DESC",
            (code, payload_sha256, format_time(since)),
        )
        return [_receipt_row(row) for row in rows]

    # --- the monitor's command ledger and events channel (R3 sections 6.10, 9.1, 9.2) ---

    def insert_monitor_command(self, row: MonitorCommandRow) -> None:
        """Record one monitor command; a second row for its request id is refused
        (:class:`sqlite3.IntegrityError`)."""
        self._execute(
            f"INSERT INTO monitor_commands ({_MONITOR_COMMAND_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row.request_id,
                row.action,
                row.payload_digest,
                row.endpoint,
                row.state,
                row.reason,
                row.task_id,
                row.transition_id,
                format_time(row.recorded_at),
                None if row.committed_at is None else format_time(row.committed_at),
                format_time(row.updated_at),
                _dump(row.document),
                row.final_seq,
            ),
        )

    def advance_monitor_command(
        self,
        request_id: str,
        leaving: Sequence[str],
        *,
        state: str,
        reason: str | None,
        at: datetime,
        document: Mapping[str, Any],
        committed_at: datetime | None = None,
        transition_id: str | None = None,
    ) -> bool:
        """Move *request_id*'s row to *state* if it is in one of *leaving*, and say whether it
        moved: a row another writer moved on first is left as it is (R3 section 6.10, states
        only move forward). *committed_at* and *transition_id* are recorded once, and a row
        reaching a final state takes the next ``final_seq``."""
        if not leaving:
            raise ValueError("an update of a monitor command names the states it may leave")
        marks = ", ".join("?" for _ in leaving)
        cursor = self._execute(
            "UPDATE monitor_commands SET state = ?, reason = ?, updated_at = ?, document = ?, "  # noqa: S608 - placeholders only
            "committed_at = COALESCE(committed_at, ?), "
            "transition_id = COALESCE(transition_id, ?), "
            "final_seq = CASE WHEN final_seq IS NULL AND ? "
            "THEN (SELECT COALESCE(MAX(final_seq), 0) + 1 FROM monitor_commands) "
            "ELSE final_seq END "
            f"WHERE request_id = ? AND state IN ({marks})",
            (
                state,
                reason,
                format_time(at),
                _dump(document),
                None if committed_at is None else format_time(committed_at),
                transition_id,
                state in MONITOR_FINAL_STATES,
                request_id,
                *leaving,
            ),
        )
        return cursor.rowcount == 1

    def monitor_command(self, request_id: str) -> MonitorCommandRow | None:
        rows = self._monitor_commands("WHERE request_id = ?", (request_id,))
        return rows[0] if rows else None

    def monitor_commands_in(
        self, states: Sequence[str], *, endpoint: str | None = None
    ) -> list[MonitorCommandRow]:
        """The rows in one of *states*, of *endpoint* when given, in the order they were
        recorded. That is their commitment order: a row is recorded and committed in one
        transaction, and no row is ever deleted; the wall clock orders nothing."""
        if not states:
            return []
        marks = ", ".join("?" for _ in states)
        clause = f"WHERE state IN ({marks})"
        parameters: tuple[Any, ...] = tuple(states)
        if endpoint is not None:
            clause += " AND endpoint = ?"
            parameters += (endpoint,)
        return self._monitor_commands(f"{clause} ORDER BY rowid", parameters)

    def recent_final_monitor_commands(self, limit: int) -> list[MonitorCommandRow]:
        """At most *limit* rows in a final state, the most recently final first, read through
        ``final_seq``'s index however long the history."""
        if limit <= 0:
            return []
        return self._monitor_commands(
            "WHERE final_seq IS NOT NULL ORDER BY final_seq DESC LIMIT ?", (limit,)
        )

    def _monitor_commands(
        self, clause: str, parameters: tuple[Any, ...]
    ) -> list[MonitorCommandRow]:
        rows = self._all(
            f"SELECT {_MONITOR_COMMAND_COLUMNS} FROM monitor_commands {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_monitor_command_row(row) for row in rows]

    def events_from(self, after: int, limit: int) -> list[tuple[int, EventRow]]:
        """Every task's events with ``ingest_seq`` above *after*, in that order, at most
        *limit*, each with its ``ingest_seq`` (R3 section 9.1, the ``events`` channel)."""
        rows = self._all(
            f"SELECT ingest_seq, {_EVENT_COLUMNS} FROM events WHERE ingest_seq > ? "  # noqa: S608 - the columns are a constant of this module
            "ORDER BY ingest_seq LIMIT ?",
            (after, limit),
        )
        return [(int(row[0]), _event_row(row[1:])) for row in rows]

    def last_ingest_seq(self) -> int:
        """The highest ``ingest_seq`` SQLite ever allocated, a deleted event's included; 0
        before the first event. A value a rolled-back write took is allocated again."""
        row = self._one("SELECT seq FROM sqlite_sequence WHERE name = 'events'")
        return 0 if row is None else int(row[0])

    def monitor_key_digest(self) -> str | None:
        """The SHA-256 of the monitor key the host last started with (R3 D15)."""
        return self._meta(MONITOR_KEY_SHA256)

    def set_monitor_key_digest(self, digest: str) -> None:
        self._set_meta(MONITOR_KEY_SHA256, digest)

    def execution_mode(self, engagement_id: str) -> ExecutionMode:
        """The execution mode of the engagement *engagement_id* (R3 D9): ``interactive`` only
        when the stored mode names that engagement with it, else ``headless``, so a new
        engagement starts headless. A stored value :meth:`set_execution_mode` could not have
        written raises :class:`StorageUnavailableError`."""
        value = self._meta(EXECUTION_MODE)
        if value is None:
            return ExecutionMode.HEADLESS
        stored = _stored_mode(value)
        if stored["engagement_id"] != engagement_id:
            return ExecutionMode.HEADLESS
        return ExecutionMode(stored["mode"])

    def set_execution_mode(
        self, engagement_id: str, mode: ExecutionMode, request_id: str, at: datetime
    ) -> None:
        """Set the engagement's execution mode for the monitor command *request_id*, at *at*
        (R3 D9), and append a timeline entry of kind ``execution_mode`` with the engagement as
        its subject and ``{mode, request_id}`` as its detail. Both are written in the caller's
        transaction; an unknown mode raises ``ValueError`` before anything is written."""
        chosen = ExecutionMode(mode)
        self._set_meta(
            EXECUTION_MODE,
            _dump(
                {
                    "engagement_id": engagement_id,
                    "mode": chosen.value,
                    "request_id": request_id,
                    "set_at": format_time(at),
                }
            ),
        )
        self.record(
            EXECUTION_MODE,
            at,
            subject=engagement_id,
            detail={"mode": chosen.value, "request_id": request_id},
        )

    # --- terminal bindings, turns and operator dispatches (R3 sections 6.3 and 6.4) ------

    def record_terminal_binding(self, row: TerminalBindingRow) -> None:
        """Record *row* as its task's binding, replacing an earlier one whole (R3 section 6.4:
        the binding is every task action's fence)."""
        self._execute(
            f"INSERT INTO terminal_bindings ({_TERMINAL_BINDING_COLUMNS}) VALUES (?, ?, ?, ?) "  # noqa: S608 - the columns are a constant of this module
            "ON CONFLICT (task_id) DO UPDATE SET terminal_id = excluded.terminal_id, "
            "recorded_at = excluded.recorded_at, document = excluded.document",
            (row.task_id, row.terminal_id, format_time(row.recorded_at), _dump(row.document)),
        )

    def terminal_binding(self, task_id: str) -> TerminalBindingRow | None:
        rows = self._terminal_bindings("WHERE task_id = ?", (task_id,))
        return rows[0] if rows else None

    def terminal_bindings_of(self, terminal_id: str) -> list[TerminalBindingRow]:
        """Every task bound to *terminal_id*, in the order first bound (a pane's history)."""
        return self._terminal_bindings("WHERE terminal_id = ? ORDER BY rowid", (terminal_id,))

    def _terminal_bindings(
        self, clause: str, parameters: tuple[Any, ...]
    ) -> list[TerminalBindingRow]:
        rows = self._all(
            f"SELECT {_TERMINAL_BINDING_COLUMNS} FROM terminal_bindings {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_terminal_binding_row(row) for row in rows]

    def insert_turn(self, row: TurnRow) -> None:
        """Record a turn as it opens; a second turn of the same dispatch and prompt is refused
        (:class:`sqlite3.IntegrityError`)."""
        self._execute(
            f"INSERT INTO turns ({_TURN_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row.turn_id,
                row.kind,
                row.task_id,
                row.dispatch_id,
                row.terminal_id,
                row.prompt_id,
                row.state,
                row.result_sha256,
                row.result,
                format_time(row.opened_at),
                None if row.ended_at is None else format_time(row.ended_at),
                format_time(row.updated_at),
                _dump(row.document),
            ),
        )

    def advance_turn(
        self,
        turn_id: str,
        leaving: Sequence[str],
        *,
        state: str,
        at: datetime,
        document: Mapping[str, Any],
        ended_at: datetime | None = None,
        result: str | None = None,
        result_sha256: str | None = None,
    ) -> bool:
        """Move *turn_id* to *state* if it is in one of *leaving*, and say whether it moved;
        *ended_at*, *result* and *result_sha256* are recorded once."""
        if not leaving:
            raise ValueError("an update of a turn names the states it may leave")
        marks = ", ".join("?" for _ in leaving)
        cursor = self._execute(
            "UPDATE turns SET state = ?, updated_at = ?, document = ?, "  # noqa: S608 - placeholders only
            "ended_at = COALESCE(ended_at, ?), result = COALESCE(result, ?), "
            "result_sha256 = COALESCE(result_sha256, ?) "
            f"WHERE turn_id = ? AND state IN ({marks})",
            (
                state,
                format_time(at),
                _dump(document),
                None if ended_at is None else format_time(ended_at),
                result,
                result_sha256,
                turn_id,
                *leaving,
            ),
        )
        return cursor.rowcount == 1

    def update_turn(self, turn_id: str, *, at: datetime, document: Mapping[str, Any]) -> bool:
        """Replace *turn_id*'s document (the turn's evidence so far) without moving its state;
        whether the turn exists."""
        cursor = self._execute(
            "UPDATE turns SET updated_at = ?, document = ? WHERE turn_id = ?",
            (format_time(at), _dump(document), turn_id),
        )
        return cursor.rowcount == 1

    def prune_turn_result(self, turn_id: str) -> bool:
        """Drop *turn_id*'s result text and keep its digest, as a task's response is pruned
        (R3 section 6.4); whether there was a text to drop."""
        cursor = self._execute(
            "UPDATE turns SET result = NULL WHERE turn_id = ? AND result IS NOT NULL", (turn_id,)
        )
        return cursor.rowcount == 1

    def turn(self, turn_id: str) -> TurnRow | None:
        rows = self._turns("WHERE turn_id = ?", (turn_id,))
        return rows[0] if rows else None

    def turn_of_prompt(self, dispatch_id: str, prompt_id: str) -> TurnRow | None:
        """The turn a dispatch's prompt opened (one at most)."""
        rows = self._turns("WHERE dispatch_id = ? AND prompt_id = ?", (dispatch_id, prompt_id))
        return rows[0] if rows else None

    def turns_of_terminal(self, terminal_id: str, limit: int) -> list[TurnRow]:
        """At most *limit* of *terminal_id*'s turns, the most recently opened first."""
        if limit <= 0:
            return []
        return self._turns(
            "WHERE terminal_id = ? ORDER BY rowid DESC LIMIT ?", (terminal_id, limit)
        )

    def turns_in(self, states: Sequence[str]) -> list[TurnRow]:
        """Every turn in one of *states*, in the order opened: what a start settles. No index
        serves it, so it is read at the start only."""
        if not states:
            return []
        marks = ", ".join("?" for _ in states)
        return self._turns(f"WHERE state IN ({marks}) ORDER BY rowid", tuple(states))

    def _turns(self, clause: str, parameters: tuple[Any, ...]) -> list[TurnRow]:
        rows = self._all(
            f"SELECT {_TURN_COLUMNS} FROM turns {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_turn_row(row) for row in rows]

    def insert_operator_dispatch(self, row: OperatorDispatchRow) -> None:
        """Record an operator dispatch; a second one not closed on the same terminal is refused
        (:class:`sqlite3.IntegrityError`)."""
        self._execute(
            f"INSERT INTO operator_dispatches ({_OPERATOR_DISPATCH_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row.dispatch_id,
                row.terminal_id,
                row.writer_generation,
                row.state,
                format_time(row.opened_at),
                None if row.closed_at is None else format_time(row.closed_at),
                _dump(row.document),
            ),
        )

    def advance_operator_dispatch(
        self,
        dispatch_id: str,
        leaving: Sequence[str],
        *,
        state: str,
        at: datetime,
        document: Mapping[str, Any],
    ) -> bool:
        """Move *dispatch_id* to *state* if it is in one of *leaving*, and say whether it moved;
        reaching ``closed`` records *at* as its ``closed_at``."""
        if not leaving:
            raise ValueError("an update of an operator dispatch names the states it may leave")
        marks = ", ".join("?" for _ in leaving)
        cursor = self._execute(
            "UPDATE operator_dispatches SET state = ?, document = ?, "  # noqa: S608 - placeholders only
            "closed_at = CASE WHEN ? THEN COALESCE(closed_at, ?) ELSE closed_at END "
            f"WHERE dispatch_id = ? AND state IN ({marks})",
            (state, _dump(document), state == "closed", format_time(at), dispatch_id, *leaving),
        )
        return cursor.rowcount == 1

    def operator_dispatch(self, dispatch_id: str) -> OperatorDispatchRow | None:
        rows = self._operator_dispatches("WHERE dispatch_id = ?", (dispatch_id,))
        return rows[0] if rows else None

    def live_operator_dispatches(self) -> list[OperatorDispatchRow]:
        """Every operator dispatch not closed, at most one per terminal, in the order opened."""
        return self._operator_dispatches("WHERE state <> 'closed' ORDER BY rowid", ())

    def _operator_dispatches(
        self, clause: str, parameters: tuple[Any, ...]
    ) -> list[OperatorDispatchRow]:
        rows = self._all(
            f"SELECT {_OPERATOR_DISPATCH_COLUMNS} FROM operator_dispatches {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_operator_dispatch_row(row) for row in rows]

    # --- usage readings and their segments (R3 section 8.1) -------------------------------

    def insert_usage_reading(self, row: UsageReadingRow) -> bool:
        """Record a usage reading, and say whether it was new: one whose dedupe key is
        recorded already (a replay, a repeated snapshot) is not recorded again."""
        cursor = self._execute(
            f"INSERT INTO usage_readings ({_USAGE_READING_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (dedupe_key) DO NOTHING",
            (
                row.reading_id,
                row.provider,
                row.scope_kind,
                row.scope_id,
                row.reading_kind,
                format_time(row.observed_at),
                row.dedupe_key,
                _dump(row.document),
            ),
        )
        return cursor.rowcount == 1

    def usage_readings_of(
        self, provider: str, scope_kind: str, scope_id: str | None, reading_kind: str, limit: int
    ) -> list[UsageReadingRow]:
        """At most *limit* readings of one provider, scope and kind, the latest observed
        first."""
        if limit <= 0:
            return []
        rows = self._all(
            f"SELECT {_USAGE_READING_COLUMNS} FROM usage_readings "  # noqa: S608 - the columns are a constant of this module
            "WHERE provider = ? AND scope_kind = ? AND scope_id IS ? AND reading_kind = ? "
            "ORDER BY julianday(observed_at) DESC, rowid DESC LIMIT ?",
            (provider, scope_kind, scope_id, reading_kind, limit),
        )
        return [_usage_reading_row(row) for row in rows]

    def open_usage_segment(
        self,
        provider: str,
        scope_id: str,
        process_instance: str,
        *,
        at: datetime,
        document: Mapping[str, Any],
    ) -> UsageSegmentRow:
        """The segment *process_instance* counts in: its own, if it has one, else a new one
        numbered after the scope's last (a process restart starts a new segment)."""
        clause = "WHERE provider = ? AND scope_id = ? AND process_instance = ?"
        parameters = (provider, scope_id, process_instance)
        found = self._usage_segments(clause, parameters)
        if found:
            return found[0]
        self._execute(
            f"INSERT INTO usage_segments ({_USAGE_SEGMENT_COLUMNS}) "  # noqa: S608 - the columns are a constant of this module
            "SELECT ?, ?, COALESCE(MAX(segment), 0) + 1, ?, ?, ?, ? FROM usage_segments "
            "WHERE provider = ? AND scope_id = ?",
            (
                provider,
                scope_id,
                process_instance,
                format_time(at),
                format_time(at),
                _dump(document),
                provider,
                scope_id,
            ),
        )
        return self._usage_segments(clause, parameters)[0]

    def update_usage_segment(
        self,
        provider: str,
        scope_id: str,
        segment: int,
        *,
        at: datetime,
        document: Mapping[str, Any],
    ) -> bool:
        """Replace a segment's document (its base counts); whether the segment exists."""
        cursor = self._execute(
            "UPDATE usage_segments SET updated_at = ?, document = ? "
            "WHERE provider = ? AND scope_id = ? AND segment = ?",
            (format_time(at), _dump(document), provider, scope_id, segment),
        )
        return cursor.rowcount == 1

    def usage_segments_of(self, provider: str, scope_id: str) -> list[UsageSegmentRow]:
        """A scope's segments, in their order."""
        return self._usage_segments(
            "WHERE provider = ? AND scope_id = ? ORDER BY segment", (provider, scope_id)
        )

    def _usage_segments(self, clause: str, parameters: tuple[Any, ...]) -> list[UsageSegmentRow]:
        rows = self._all(
            f"SELECT {_USAGE_SEGMENT_COLUMNS} FROM usage_segments {clause}",  # noqa: S608 - the columns and the clause are constants of this module
            parameters,
        )
        return [_usage_segment_row(row) for row in rows]

    # --- retired ids and the timeline ----------------------------------------------------

    def retire(self, retired_id: str, kind: str, reason: str, at: datetime) -> None:
        self._execute(
            "INSERT OR IGNORE INTO retired_ids (retired_id, kind, reason, retired_at) "
            "VALUES (?, ?, ?, ?)",
            (retired_id, kind, reason, format_time(at)),
        )

    def is_retired(self, retired_id: str) -> bool:
        return (
            self._one("SELECT 1 FROM retired_ids WHERE retired_id = ?", (retired_id,)) is not None
        )

    def record(
        self,
        kind: str,
        at: datetime,
        *,
        epoch: str | None = None,
        subject: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> int:
        """Append a timeline entry (section 8.7): ids, sizes, states, never text or secrets."""
        cursor = self._execute(
            "INSERT INTO timeline (at, kind, epoch, subject, detail) VALUES (?, ?, ?, ?, ?)",
            (format_time(at), kind, epoch, subject, _dump(detail or {})),
        )
        return int(cursor.lastrowid or 0)

    def timeline(self, after: int, limit: int) -> list[TimelineEntry]:
        rows = self._all(
            "SELECT seq, at, kind, epoch, subject, detail FROM timeline WHERE seq > ? "
            "ORDER BY seq LIMIT ?",
            (after, limit),
        )
        return [
            TimelineEntry(
                int(row[0]), _required_time(row[1]), row[2], row[3], row[4], _load(row[5])
            )
            for row in rows
        ]

    def timeline_of(self, kind: str, epoch: str) -> list[TimelineEntry]:
        """Every timeline entry of *kind* recorded in *epoch*, oldest first."""
        rows = self._all(
            "SELECT seq, at, kind, epoch, subject, detail FROM timeline "
            "WHERE kind = ? AND epoch = ? ORDER BY seq",
            (kind, epoch),
        )
        return [
            TimelineEntry(
                int(row[0]), _required_time(row[1]), row[2], row[3], row[4], _load(row[5])
            )
            for row in rows
        ]
