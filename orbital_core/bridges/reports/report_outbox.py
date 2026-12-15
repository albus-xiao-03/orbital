"""The executor's report outbox (R2 sections 6.2, 6.4, 6.6): the reports layer's own connection
to the executor's record, and the reports it holds until the host has ingested them.

The layer opens its own connection once :class:`TaskRegistry` has created and migrated the
record. The registry's connection stays private, ``reports`` imports nothing from ``server``
(section 9), and SQLite serializes the two writers. A write waits up to
:data:`BUSY_SECONDS` for the other writer, longer than the reporting drain, so the drain
decides when a blocked report is cut off, never the store.

Both streams read the outbox class by class, in ``executor_seq`` order. ``GET /x1/state``
serves control events after the host's control cursor, and ``GET /x1/progress`` serves
milestones after its progress cursor. Writers are serialized, and each takes its sequence
inside its own write transaction, so sequences become visible in order: a reader never
sees a later event of a class before an earlier one, and a cursor past a sequence has
every event of its class up to it. A waiting control read also answers once a window's
final notice is written (:meth:`ReportOutbox.notice`), whose release needs no new event.

Beside the outbox, :class:`ReplyStore` holds the replies the host delivered (``replies``,
R2 sections 6.3, 6.6, 7.2, 7.3): each bound at its first durable record to the engagement,
task, question, reply id, body digest and size, with the store's identity and epoch then
(D19), and its body until the helper acknowledged it. The executor's own events of a reply
(``reply_served``, ``reply_acknowledged``, ``reply_not_delivered``,
``reply_redelivery_refused``) are outbox rows of the system-only part, carried by the state
stream like the worker's control events; they are not worker reports.

:class:`ReservationStore` holds the capacity reservations the host asked for (``reservations``,
R2 sections 6.6 and 7.2, D18), each persisted before the answer that states it: ``granted``,
or ``cancelled`` before any grant (a tombstone); then ``bound`` by its dispatch's
``open_tools``, and ``released`` once its task's stream is delivered.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_page import MAX_PAGE_EVENTS
from orbital_core.bridges.models.executor_command import (
    CapacityReservation,
    ExecutorReservation,
    ReservationState,
)
from orbital_core.bridges.models.reply_receipt import ExecutorReplyReceipt, WorkerReply
from orbital_core.bridges.models.task_event import (
    check_event_id,
    content_sha256,
    validate_payload,
)
from orbital_core.bridges.models.utils import (
    canonical_json,
    decode_canonical_json,
    format_time,
    is_task_id,
    is_uuid,
    new_id,
    optional_time,
    parse_time,
    read_enum,
    read_int,
    read_object,
    read_sha256,
    read_str,
    read_time,
    require_exact_keys,
    require_object,
    utc_now,
)

BUSY_SECONDS = 15.0
"""How long a write waits for the record's other writer: beyond the 10 s drain."""

REQUIRED_SCHEMA = 2
"""Migration 2 (``server/executor_store_schema.py``) creates ``capabilities``, ``anchors``,
``outbox`` and ``replies``."""

RECHECK_SECONDS = 1.0
"""A waiting reader reads again at least this often, should a wake-up be missed."""


class ReportStoreError(Exception):
    """The record cannot be read or written for reports: the request that needed it is
    refused whole (``503``)."""


class ReportConflictError(ReportStoreError):
    """A write broke a uniqueness rule: for the outbox, an event id stored by a concurrent
    request."""


class ReportStore:
    """The reports layer's connection to the executor's record; open it with :meth:`open`.
    Thread-safe; one write transaction at a time, as the registry's."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self.path = path
        self._lock = threading.RLock()
        self._depth = 0
        self._owner: int | None = None
        self._committed: list[Callable[[], None]] = []
        # R1a section 8.6, disk pressure: the last failed write (when, why) until one commits.
        self._unwritable: tuple[datetime, str] | None = None

    @classmethod
    def open(cls, path: Path) -> Self:
        """Open the record the registry has created and migrated; never create one."""
        uri = path.absolute().as_uri() + "?mode=rw"
        try:
            connection = sqlite3.connect(
                uri, uri=True, isolation_level=None, check_same_thread=False, timeout=BUSY_SECONDS
            )
        except sqlite3.Error as exc:
            raise ReportStoreError(
                f"the executor's record {path} cannot be opened for reports ({exc})"
            ) from None
        try:
            mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0])
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error as exc:
            connection.close()
            raise ReportStoreError(
                f"the executor's record {path} cannot be prepared for reports ({exc})"
            ) from None
        if mode.lower() != "wal" or version < REQUIRED_SCHEMA:
            connection.close()
            raise ReportStoreError(
                f"the executor's record {path} is not ready for reports (journal mode {mode}, "
                f"schema version {version}; the registry migrates it first)"
            )
        return cls(connection, path)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """One ``BEGIN IMMEDIATE`` ... ``COMMIT``; nested calls join the outer transaction.
        Callbacks registered with :meth:`after_commit` run once the outer one commits."""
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
                raise ReportStoreError(
                    f"the executor's record cannot begin a write for reports ({exc})"
                ) from None
            self._depth = 1
            self._owner = threading.get_ident()
            try:
                yield
                self._connection.execute("COMMIT")
            except sqlite3.Error as exc:
                self._rollback()
                if not isinstance(exc, sqlite3.IntegrityError):
                    self._failed(exc)
                raise ReportStoreError(
                    f"the executor's record cannot be written for reports ({exc})"
                ) from None
            except BaseException:
                self._rollback()
                raise
            finally:
                self._depth = 0
                self._owner = None
                callbacks, self._committed = self._committed, []
            self._unwritable = None
            for callback in callbacks:
                callback()

    @property
    def in_transaction(self) -> bool:
        """Whether the calling thread has a write transaction open."""
        return self._depth > 0 and self._owner == threading.get_ident()

    def after_commit(self, callback: Callable[[], None]) -> None:
        """Run *callback* once the current transaction commits; dropped if it rolls back.
        Waking a reader before the commit would let it read before the row is visible."""
        with self._lock:
            if not self.in_transaction:
                raise RuntimeError("after_commit needs an open transaction")
            self._committed.append(callback)

    def _rollback(self) -> None:
        with suppress(sqlite3.Error):
            self._connection.execute("ROLLBACK")

    # --- disk pressure (R1a section 8.6) ------------------------------------------------

    def condition(self) -> dict[str, Any]:
        """Whether reports can be written, as the last write found it: ``writable``, and
        while they cannot be, ``since`` (the first failed write) and ``detail`` (the last)."""
        found = self._unwritable
        if found is None:
            return {"writable": True, "since": None, "detail": None}
        return {"writable": False, "since": format_time(found[0]), "detail": found[1]}

    def _failed(self, exc: sqlite3.Error) -> None:
        since = utc_now() if self._unwritable is None else self._unwritable[0]
        self._unwritable = (since, str(exc))

    # --- statements ---------------------------------------------------------------------

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        """A write; :class:`ReportConflictError` when it breaks a uniqueness rule."""
        with self._lock:
            try:
                return self._connection.execute(sql, parameters)
            except sqlite3.IntegrityError as exc:
                raise ReportConflictError(
                    f"the executor's record refused a report write ({exc})"
                ) from None
            except sqlite3.Error as exc:
                self._failed(exc)
                raise ReportStoreError(
                    f"the executor's record failed a report write ({exc})"
                ) from None

    def query(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            try:
                return list(self._connection.execute(sql, parameters).fetchall())
            except sqlite3.Error as exc:
                raise ReportStoreError(
                    f"the executor's record failed a report read ({exc})"
                ) from None

    def query_one(self, sql: str, parameters: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        rows = self.query(sql, parameters)
        return rows[0] if rows else None


# --- the outbox -----------------------------------------------------------------------------

OUTBOX_EVENT_KEYS = frozenset(
    {
        "executor_seq",
        "received_at",
        "task_id",
        "dispatch_id",
        "event_id",
        "origin",
        "kind",
        "class",
        "part",
        "payload",
        "content_sha256",
    }
)


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    """A report as the executor holds and delivers it (section 6.2): what its origin sent,
    with the executor's sequence and admission instant (``received_at``, on the executor's
    UTC clock). Origin, class and part follow from the kind."""

    executor_seq: int
    received_at: datetime
    task_id: str
    dispatch_id: str
    event_id: str
    kind: EventKind
    payload: Mapping[str, Any]
    content_sha256: str

    def __post_init__(self) -> None:
        if isinstance(self.executor_seq, bool) or not isinstance(self.executor_seq, int):
            raise ValueError("an outbox event's executor_seq must be an integer")
        if self.executor_seq < 1:
            raise ValueError("an outbox event's executor_seq starts at 1")
        if not self.kind.origin.relayed:
            raise ValueError(f"the executor does not relay {self.kind.value} events")
        if not is_task_id(self.task_id):
            raise ValueError("an outbox event's task_id must be a task id")
        if not is_uuid(self.dispatch_id):
            raise ValueError("an outbox event's dispatch_id must be a UUID")
        check_event_id(self.event_id, "an outbox event's event_id")

    @property
    def event_class(self) -> EventClass:
        return self.kind.event_class

    @property
    def part(self) -> ReservePart | None:
        return self.kind.part

    def to_dict(self) -> dict[str, Any]:
        part = self.part
        return {
            "executor_seq": self.executor_seq,
            "received_at": format_time(self.received_at),
            "task_id": self.task_id,
            "dispatch_id": self.dispatch_id,
            "event_id": self.event_id,
            "origin": self.kind.origin.value,
            "kind": self.kind.value,
            "class": self.event_class.value,
            "part": None if part is None else part.value,
            "payload": dict(self.payload),
            "content_sha256": self.content_sha256,
        }

    def logical_bytes(self) -> int:
        """Its size as delivered, canonical JSON in UTF-8: what the outbox counts against
        the bounds (section 6.6 sizes the reserve's parts with the envelope)."""
        return len(canonical_json(self.to_dict()))

    @classmethod
    def from_dict(cls, value: object, what: str = "outbox event") -> Self:
        """Parse the delivered form, as the host ingests it: every key required, origin,
        class and part matching the kind, and the payload and its digest checked again."""
        document = require_object(value, what)
        require_exact_keys(document, OUTBOX_EVENT_KEYS, what)
        kind = read_enum(document, "kind", EventKind, what)
        if read_str(document, "origin", what) != kind.origin.value:
            raise ValueError(f"{what}: origin does not match its kind")
        if read_str(document, "class", what) != kind.event_class.value:
            raise ValueError(f"{what}: class does not match its kind")
        part = kind.part
        if document["part"] != (None if part is None else part.value):
            raise ValueError(f"{what}: part does not match its kind")
        payload = validate_payload(kind, read_object(document, "payload", what))
        digest = read_sha256(document, "content_sha256", what)
        if digest != content_sha256(kind, payload):
            raise ValueError(f"{what}: content_sha256 does not match its payload")
        return cls(
            executor_seq=read_int(document, "executor_seq", what),
            received_at=read_time(document, "received_at", what),
            task_id=read_str(document, "task_id", what),
            dispatch_id=read_str(document, "dispatch_id", what),
            event_id=read_str(document, "event_id", what),
            kind=kind,
            payload=payload,
            content_sha256=digest,
        )


@dataclass(frozen=True, slots=True)
class StoredReport:
    """What an event id is stored as, for an identical retry's answer or a conflict."""

    executor_seq: int
    task_id: str
    dispatch_id: str
    kind: EventKind
    content_sha256: str


_COLUMNS = (
    "executor_seq, received_at, task_id, dispatch_id, event_id, kind, content_sha256, document"
)


def _event(row: tuple[Any, ...]) -> OutboxEvent:
    document = decode_canonical_json(str(row[7]).encode("utf-8"), "a stored report")
    return OutboxEvent(
        executor_seq=int(row[0]),
        received_at=parse_time(str(row[1]), "a stored report's received_at"),
        task_id=str(row[2]),
        dispatch_id=str(row[3]),
        event_id=str(row[4]),
        kind=EventKind(str(row[5])),
        payload=dict(read_object(document, "payload", "a stored report")),
        content_sha256=str(row[6]),
    )


class ReportOutbox:
    """The outbox's rows on a :class:`ReportStore`; readers wait on it for new events, or
    for a notice (:meth:`notice`)."""

    def __init__(self, store: ReportStore, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.store = store
        self._clock = clock
        self._changed = threading.Condition()
        self._generation = 0
        # How many notices were given: a wait given the count its read began with ends once
        # the count moves.
        self._notices = 0

    def find(self, event_id: str) -> StoredReport | None:
        row = self.store.query_one(
            "SELECT executor_seq, task_id, dispatch_id, kind, content_sha256 FROM outbox "
            "WHERE event_id = ?",
            (event_id,),
        )
        if row is None:
            return None
        return StoredReport(
            int(row[0]), str(row[1]), str(row[2]), EventKind(str(row[3])), str(row[4])
        )

    def append(
        self,
        *,
        task_id: str,
        dispatch_id: str,
        event_id: str,
        kind: EventKind,
        payload: Mapping[str, Any],
        received_at: datetime,
    ) -> OutboxEvent:
        """Store one report in a transaction of its own (or the caller's) and return it as
        it will be delivered. :class:`ReportConflictError` when the event id is stored."""
        with self.store.transaction():
            event = self.prepare(
                task_id=task_id,
                dispatch_id=dispatch_id,
                event_id=event_id,
                kind=kind,
                payload=payload,
                received_at=received_at,
            )
            self.insert(event)
        return event

    def prepare(
        self,
        *,
        task_id: str,
        dispatch_id: str,
        event_id: str,
        kind: EventKind,
        payload: Mapping[str, Any],
        received_at: datetime,
    ) -> OutboxEvent:
        """The report as it will be stored and delivered, with the next sequence. Call it
        inside a write transaction and :meth:`insert` it in the same one: the write lock
        keeps the sequence, so the bounds can count the delivered size before storing."""
        store = self.store
        if not store.in_transaction:
            raise RuntimeError("an outbox event is prepared inside a write transaction")
        row = store.query_one("SELECT seq FROM sqlite_sequence WHERE name = 'outbox'")
        return OutboxEvent(
            executor_seq=(0 if row is None else int(row[0])) + 1,
            received_at=received_at,
            task_id=task_id,
            dispatch_id=dispatch_id,
            event_id=event_id,
            kind=kind,
            payload=dict(payload),
            content_sha256=content_sha256(kind, payload),
        )

    def insert(self, event: OutboxEvent) -> None:
        """Store *event* from :meth:`prepare` in the same transaction; readers are woken
        once it commits. :class:`ReportConflictError` when its event id is stored."""
        store = self.store
        if not store.in_transaction:
            raise RuntimeError("an outbox event is inserted inside a write transaction")
        part = event.part
        store.execute(
            "INSERT INTO outbox (executor_seq, event_id, task_id, dispatch_id, kind, class, "
            "part, content_sha256, logical_bytes, received_at, document) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.executor_seq,
                event.event_id,
                event.task_id,
                event.dispatch_id,
                event.kind.value,
                event.event_class.value,
                None if part is None else part.value,
                event.content_sha256,
                event.logical_bytes(),
                format_time(event.received_at),
                canonical_json(
                    {
                        "task_id": event.task_id,
                        "event_id": event.event_id,
                        "kind": event.kind.value,
                        "payload": dict(event.payload),
                    }
                ).decode("utf-8"),
            ),
        )
        store.after_commit(self._wake)

    def page(self, event_class: EventClass, after: int, limit: int) -> list[OutboxEvent]:
        """Up to *limit* events of *event_class* after the cursor *after*, in order."""
        if after < 0 or not 1 <= limit <= MAX_PAGE_EVENTS:
            raise ValueError(
                f"a page starts at a cursor of 0 or more and holds 1 to {MAX_PAGE_EVENTS}"
            )
        rows = self.store.query(
            f"SELECT {_COLUMNS} FROM outbox WHERE class = ? AND executor_seq > ? "  # noqa: S608 - fixed columns
            "ORDER BY executor_seq LIMIT ?",
            (event_class.value, after, limit),
        )
        return [_event(row) for row in rows]

    def latest_seq(self) -> int:
        """The newest sequence the outbox has given, either class (0 before the first)."""
        row = self.store.query_one("SELECT seq FROM sqlite_sequence WHERE name = 'outbox'")
        return 0 if row is None else int(row[0])

    def mark_ingested(self, event_class: EventClass, upto: int) -> None:
        """The host asked for *event_class*'s events after *upto*, so it has committed every
        one up to it: they no longer count against the outbox's progress share."""
        with self.store.transaction():
            self.store.execute(
                "UPDATE outbox SET ingested = 1 WHERE ingested = 0 AND class = ? "
                "AND executor_seq <= ?",
                (event_class.value, upto),
            )

    def pending_progress_bytes(self) -> int:
        """Progress not yet ingested, every task together (the 4 MiB share, section 6.6)."""
        row = self.store.query_one(
            "SELECT COALESCE(SUM(logical_bytes), 0) FROM outbox WHERE ingested = 0 "
            "AND class = 'progress'"
        )
        return 0 if row is None else int(row[0])

    def wait(
        self, event_class: EventClass, after: int, timeout: float, notices: int | None = None
    ) -> bool:
        """Wait up to *timeout* seconds for an event of *event_class* after *after*; whether
        one is there. Given *notices*, the count :meth:`notices` gave as the read began, the
        wait also ends once a notice has been given since. No lock is held while reading, so
        a writer is never blocked."""
        deadline = self._clock() + max(timeout, 0.0)
        while True:
            with self._changed:
                seen = self._generation
                noticed = notices is not None and self._notices != notices
            if self._has_after(event_class, after):
                return True
            if noticed:
                return False
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False
            with self._changed:
                if self._generation == seen:
                    self._changed.wait(min(remaining, RECHECK_SECONDS))

    def _has_after(self, event_class: EventClass, after: int) -> bool:
        row = self.store.query_one(
            "SELECT 1 FROM outbox WHERE class = ? AND executor_seq > ? LIMIT 1",
            (event_class.value, after),
        )
        return row is not None

    def notices(self) -> int:
        """How many notices were given so far: a read takes it before it releases anything,
        and its wait ends once a notice is given since (:meth:`wait`)."""
        with self._changed:
            return self._notices

    def notice(self) -> None:
        """Something a waiting read answers for has changed with no event written: a
        window's final notice, whose reservation the host's next control read releases
        (section 6.6). Ends each wait given an earlier count."""
        with self._changed:
            self._notices += 1
            self._generation += 1
            self._changed.notify_all()

    def _wake(self) -> None:
        with self._changed:
            self._generation += 1
            self._changed.notify_all()


# --- replies (sections 6.3, 6.6, 7.2, 7.3) ---------------------------------------------------

_REPLY_COLUMNS = (
    "reply_id, engagement_id, task_id, question_event_id, body_sha256, body_bytes, "
    "store_incarnation, epoch, served_count, acknowledged, stored_at, body, document"
)

REDELIVERY_REASONS = ("stored", "served")
"""``reply_redelivery_refused``'s reason: what the executor had done with the reply."""


@dataclass(frozen=True, slots=True)
class StoredReply:
    """A reply as the executor holds it (``replies``, D19): bound at its first durable record
    to the engagement, task, question, reply id, body digest and size, with the store's
    identity (``instance_id``) and epoch then; the dispatch whose window admitted it and the
    ``deliver_reply`` command that stored it; how often it was served; its acknowledgement,
    with the sequence of its ``reply_acknowledged``; its body until then; and the later
    ``deliver_reply`` commands it refused (``redeliveries``)."""

    reply_id: str
    engagement_id: str
    task_id: str
    question_event_id: str
    body_sha256: str
    body_bytes: int
    instance_id: str
    epoch: str
    stored_at: datetime
    dispatch_id: str
    command_id: str
    body: str | None
    served_count: int = 0
    first_served_at: datetime | None = None
    acknowledged_at: datetime | None = None
    acknowledged_seq: int | None = None
    redeliveries: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.acknowledged_at is None) != (self.acknowledged_seq is None):
            raise ValueError("a stored reply's acknowledgement has its time and its sequence")
        if (self.body is None) != (self.acknowledged_at is not None):
            raise ValueError("a stored reply keeps its body exactly until its acknowledgement")

    @property
    def acknowledged(self) -> bool:
        """Whether the helper's acknowledgement is stored."""
        return self.acknowledged_at is not None

    @property
    def bound(self) -> tuple[str, str, str, str, str, int]:
        """The fields the reply is bound to (D19), as :attr:`ExecutorReplyReceipt.bound`."""
        return (
            self.engagement_id,
            self.task_id,
            self.question_event_id,
            self.reply_id,
            self.body_sha256,
            self.body_bytes,
        )

    def receipt(self) -> ExecutorReplyReceipt:
        """The executor's receipt (``GET /x1/replies/<reply_id>``); it never carries the body."""
        return ExecutorReplyReceipt(
            reply_id=self.reply_id,
            engagement_id=self.engagement_id,
            task_id=self.task_id,
            question_event_id=self.question_event_id,
            body_sha256=self.body_sha256,
            body_bytes=self.body_bytes,
            instance_id=self.instance_id,
            epoch=self.epoch,
            stored_at=self.stored_at,
            served_count=self.served_count,
            first_served_at=self.first_served_at,
            acknowledged_at=self.acknowledged_at,
            acknowledged_sha256=None if self.acknowledged_at is None else self.body_sha256,
        )

    def worker_reply(self) -> WorkerReply:
        """The reply as a fetch returns it (section 7.3): its original bytes until its
        acknowledgement; after it, the acknowledged form without the body, which the
        acknowledgement reduced to its digest (section 6.6)."""
        if self.body is None:
            return WorkerReply(
                reply_id=self.reply_id,
                sha256=self.body_sha256,
                bytes=self.body_bytes,
                acknowledged=True,
                body_available=False,
            )
        return WorkerReply(
            reply_id=self.reply_id,
            sha256=self.body_sha256,
            bytes=self.body_bytes,
            acknowledged=False,
            question_event_id=self.question_event_id,
            body=self.body,
        )

    def document(self) -> dict[str, Any]:
        """What the row's ``document`` keeps beside its columns."""
        return {
            "dispatch_id": self.dispatch_id,
            "command_id": self.command_id,
            "first_served_at": optional_time(self.first_served_at),
            "acknowledged": None
            if self.acknowledged_at is None
            else {
                "at": format_time(self.acknowledged_at),
                "executor_seq": self.acknowledged_seq,
            },
            "redeliveries": list(self.redeliveries),
        }


def _reply(row: tuple[Any, ...]) -> StoredReply:
    what = "a stored reply"
    document = decode_canonical_json(str(row[12]).encode("utf-8"), what)
    acknowledged = document["acknowledged"]
    first = document["first_served_at"]
    body = row[11]
    reply = StoredReply(
        reply_id=str(row[0]),
        engagement_id=str(row[1]),
        task_id=str(row[2]),
        question_event_id=str(row[3]),
        body_sha256=str(row[4]),
        body_bytes=int(row[5]),
        instance_id=str(row[6]),
        epoch=str(row[7]),
        served_count=int(row[8]),
        stored_at=parse_time(str(row[10]), f"{what}'s stored_at"),
        body=None if body is None else bytes(body).decode("utf-8"),
        dispatch_id=str(document["dispatch_id"]),
        command_id=str(document["command_id"]),
        first_served_at=None if first is None else parse_time(str(first), what),
        acknowledged_at=None if acknowledged is None else parse_time(str(acknowledged["at"]), what),
        acknowledged_seq=None if acknowledged is None else int(acknowledged["executor_seq"]),
        redeliveries=tuple(str(item) for item in document["redeliveries"]),
    )
    if bool(row[9]) != reply.acknowledged:
        raise ReportStoreError(f"the stored reply {reply.reply_id} disagrees with itself")
    return reply


def _blob(body: str | None) -> bytes | None:
    return None if body is None else body.encode("utf-8")


class ReplyStore:
    """The executor's replies on a :class:`ReportStore`, and the events it writes of them in the
    outbox's system part. Its writes join the caller's transaction, in which the caller has
    judged the task's window; a fetch waits on it for a reply."""

    def __init__(
        self, outbox: ReportOutbox, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.outbox = outbox
        self.store = outbox.store
        self._clock = clock
        self._changed = threading.Condition()
        self._generation = 0

    def find(self, reply_id: str) -> StoredReply | None:
        row = self.store.query_one(
            f"SELECT {_REPLY_COLUMNS} FROM replies WHERE reply_id = ?",  # noqa: S608 - fixed columns
            (reply_id,),
        )
        return None if row is None else _reply(row)

    def for_question(self, task_id: str, question_event_id: str) -> StoredReply | None:
        """The reply to the task's question, if one is stored: there is at most one (D9)."""
        row = self.store.query_one(
            f"SELECT {_REPLY_COLUMNS} FROM replies "  # noqa: S608 - fixed columns
            "WHERE task_id = ? AND question_event_id = ?",
            (task_id, question_event_id),
        )
        return None if row is None else _reply(row)

    def has_question(self, task_id: str, event_id: str) -> bool:
        """Whether the task asked the question *event_id* here: a ``question`` it stored."""
        row = self.store.query_one(
            "SELECT 1 FROM outbox WHERE event_id = ? AND task_id = ? AND kind = ?",
            (event_id, task_id, EventKind.QUESTION.value),
        )
        return row is not None

    def insert(self, reply: StoredReply) -> None:
        """Store *reply*, with its body and not yet served, in the caller's transaction; waiting
        fetches are woken once it commits. :class:`ReportConflictError` when its id, or a reply
        to its question, is stored."""
        self._require_transaction("stored")
        if reply.body is None or reply.served_count or reply.redeliveries:
            raise ValueError("a reply is stored with its body, before it is served")
        self.store.execute(
            f"INSERT INTO replies ({_REPLY_COLUMNS}) "  # noqa: S608 - fixed columns
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                reply.reply_id,
                reply.engagement_id,
                reply.task_id,
                reply.question_event_id,
                reply.body_sha256,
                reply.body_bytes,
                reply.instance_id,
                reply.epoch,
                reply.served_count,
                0,
                format_time(reply.stored_at),
                _blob(reply.body),
                _text(reply.document()),
            ),
        )
        self.store.after_commit(self.wake)

    def serve(self, reply_id: str, at: datetime) -> StoredReply | None:
        """In the caller's transaction: count one serve of the reply and return it. The first
        serve writes ``reply_served`` (count 1); later ones only raise the count (section 6.6:
        a served counter, never one event per serve). An acknowledged reply is returned as it
        is: it is not served again."""
        self._require_transaction("served")
        reply = self.find(reply_id)
        if reply is None or reply.acknowledged:
            return reply
        first = reply.served_count == 0
        served = replace(
            reply,
            served_count=reply.served_count + 1,
            first_served_at=at if first else reply.first_served_at,
        )
        self._update(served)
        if first:
            self._event(served, EventKind.REPLY_SERVED, {"reply_id": reply_id, "count": 1}, at)
        return served

    def acknowledge(self, reply_id: str, at: datetime) -> StoredReply:
        """In the caller's transaction: the helper's acknowledgement of a served reply, whose
        digest the caller has checked. ``reply_acknowledged`` is written, and the body reduced
        to its digest and receipt (section 6.6)."""
        self._require_transaction("acknowledged")
        reply = self.find(reply_id)
        if reply is None or reply.served_count == 0 or reply.acknowledged:
            raise ValueError("only a served reply not yet acknowledged is acknowledged")
        event = self._event(
            reply,
            EventKind.REPLY_ACKNOWLEDGED,
            {"reply_id": reply_id, "sha256": reply.body_sha256},
            at,
        )
        acknowledged = replace(
            reply, body=None, acknowledged_at=at, acknowledged_seq=event.executor_seq
        )
        self._update(acknowledged)
        return acknowledged

    def refuse_redelivery(self, reply_id: str, command_id: str, at: datetime) -> StoredReply:
        """In the caller's transaction: a later ``deliver_reply`` of a stored reply, refused.
        ``reply_redelivery_refused`` is written, its reason ``served`` or ``stored``, once for
        each such command, so the same command applied again writes nothing more."""
        self._require_transaction("refused")
        reply = self.find(reply_id)
        if reply is None:
            raise ValueError("only a stored reply's redelivery is refused")
        if command_id in reply.redeliveries:
            return reply
        reason = REDELIVERY_REASONS[1] if reply.served_count else REDELIVERY_REASONS[0]
        self._event(
            reply,
            EventKind.REPLY_REDELIVERY_REFUSED,
            {"reply_id": reply_id, "reason": reason},
            at,
        )
        refused = replace(reply, redeliveries=(*reply.redeliveries, command_id))
        self._update(refused)
        return refused

    def not_delivered(
        self, task_id: str, dispatch_id: str, reply_id: str, at: datetime
    ) -> OutboxEvent:
        """In the caller's transaction: ``reply_not_delivered`` for a reply the task's closed
        admission kept from ever being stored (reason ``admission_closed``); written once for
        a reply, and found again for any later delivery of it."""
        self._require_transaction("refused")
        rows = self.store.query(
            f"SELECT {_COLUMNS} FROM outbox WHERE task_id = ? AND kind = ? "  # noqa: S608 - fixed columns
            "ORDER BY executor_seq",
            (task_id, EventKind.REPLY_NOT_DELIVERED.value),
        )
        for row in rows:
            event = _event(row)
            if event.payload.get("reply_id") == reply_id:
                return event
        event = self.outbox.prepare(
            task_id=task_id,
            dispatch_id=dispatch_id,
            event_id=new_id(),
            kind=EventKind.REPLY_NOT_DELIVERED,
            payload={"reply_id": reply_id, "reason": "admission_closed"},
            received_at=at,
        )
        self.outbox.insert(event)
        return event

    def wait(
        self,
        task_id: str,
        question_event_id: str,
        timeout: float,
        still_open: Callable[[], bool],
    ) -> StoredReply | None:
        """Wait up to *timeout* seconds, while *still_open* holds, for the reply to the task's
        question; the reply, or ``None``. No lock is held while reading or while asking
        *still_open*."""
        deadline = self._clock() + max(timeout, 0.0)
        while True:
            with self._changed:
                seen = self._generation
            found = self.for_question(task_id, question_event_id)
            if found is not None or not still_open():
                return found
            remaining = deadline - self._clock()
            if remaining <= 0:
                return None
            with self._changed:
                if self._generation == seen:
                    self._changed.wait(min(remaining, RECHECK_SECONDS))

    def wake(self) -> None:
        """Wake the waiting fetches: a reply was stored, or a window closed."""
        with self._changed:
            self._generation += 1
            self._changed.notify_all()

    def _update(self, reply: StoredReply) -> None:
        self.store.execute(
            "UPDATE replies SET served_count = ?, acknowledged = ?, body = ?, document = ? "
            "WHERE reply_id = ?",
            (
                reply.served_count,
                int(reply.acknowledged),
                _blob(reply.body),
                _text(reply.document()),
                reply.reply_id,
            ),
        )

    def _event(
        self, reply: StoredReply, kind: EventKind, payload: Mapping[str, Any], at: datetime
    ) -> OutboxEvent:
        event = self.outbox.prepare(
            task_id=reply.task_id,
            dispatch_id=reply.dispatch_id,
            event_id=new_id(),
            kind=kind,
            payload=payload,
            received_at=at,
        )
        self.outbox.insert(event)
        return event

    def _require_transaction(self, what: str) -> None:
        if not self.store.in_transaction:
            raise RuntimeError(f"a reply is {what} inside a write transaction")


# --- capacity reservations (sections 6.6, 7.2; D18) ------------------------------------------

_RESERVATION_COLUMNS = (
    "reservation_id, engagement_id, task_id, dispatch_attempt, authority_epoch, bytes, state, "
    "created_at, updated_at, document"
)

LIVE_STATES = tuple(state.value for state in ReservationState if state.holds_capacity)
"""The states in which a reservation holds its reserve: ``granted`` and ``bound``."""

_NEXT_STATES: dict[ReservationState, frozenset[ReservationState]] = {
    ReservationState.GRANTED: frozenset({ReservationState.BOUND, ReservationState.CANCELLED}),
    ReservationState.BOUND: frozenset({ReservationState.RELEASED}),
}
"""The changes a stored reservation may take; ``released`` and ``cancelled`` are final."""


def _reservation(row: tuple[Any, ...]) -> ExecutorReservation:
    what = "a stored reservation"
    try:
        document = decode_canonical_json(str(row[9]).encode("utf-8"), what)
        dispatch_id = document["dispatch_id"]
        return ExecutorReservation(
            CapacityReservation(
                reservation_id=str(row[0]),
                engagement_id=str(row[1]),
                task_id=str(row[2]),
                dispatch_attempt=str(row[3]),
                authority_epoch=str(row[4]),
                size=int(row[5]),
            ),
            ReservationState(str(row[6])),
            None if dispatch_id is None else str(dispatch_id),
            parse_time(str(row[7]), f"{what}'s created_at"),
            parse_time(str(row[8]), f"{what}'s updated_at"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ReportStoreError(f"{what}, {row[0]}, cannot be read ({exc})") from None


def _step(state: ReservationState, at: datetime, command_id: str | None) -> dict[str, Any]:
    return {"state": state.value, "at": format_time(at), "command_id": command_id}


class ReservationStore:
    """The executor's capacity reservations (``reservations``, R2 sections 6.6 and 7.2, D18) on
    a :class:`ReportStore`. Each is persisted before the answer that states it: its writes join
    the caller's transaction. A row's ``document`` keeps the dispatch that bound it and its
    history: each state it took, when, and the command that set it (none for a release, which
    the host's state read makes)."""

    def __init__(self, store: ReportStore) -> None:
        self.store = store

    def find(self, reservation_id: str) -> ExecutorReservation | None:
        row = self.store.query_one(
            f"SELECT {_RESERVATION_COLUMNS} FROM reservations "  # noqa: S608 - fixed columns
            "WHERE reservation_id = ?",
            (reservation_id,),
        )
        return None if row is None else _reservation(row)

    def live_bytes(self, floor: int) -> int:
        """The reserve the live reservations hold (``granted``, ``bound``): each one's recorded
        ``bytes``, counted at least at *floor*."""
        row = self.store.query_one(
            "SELECT COALESCE(SUM(MAX(bytes, ?)), 0) FROM reservations WHERE state IN (?, ?)",
            (floor, *LIVE_STATES),
        )
        return 0 if row is None else int(row[0])

    def insert(self, reservation: ExecutorReservation, command_id: str) -> None:
        """Store *reservation* in the caller's transaction: granted by the command *command_id*,
        or cancelled by it before any grant (a tombstone). :class:`ReportConflictError` when its
        id is stored."""
        self._require_transaction("stored")
        if reservation.state not in (ReservationState.GRANTED, ReservationState.CANCELLED):
            raise ValueError("a reservation is stored granted, or cancelled as a tombstone")
        bound = reservation.reservation
        document = {
            "dispatch_id": None,
            "history": [_step(reservation.state, reservation.created_at, command_id)],
        }
        self.store.execute(
            f"INSERT INTO reservations ({_RESERVATION_COLUMNS}) "  # noqa: S608 - fixed columns
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                bound.reservation_id,
                bound.engagement_id,
                bound.task_id,
                bound.dispatch_attempt,
                bound.authority_epoch,
                bound.size,
                reservation.state.value,
                format_time(reservation.created_at),
                format_time(reservation.updated_at),
                _text(document),
            ),
        )

    def change(self, reservation: ExecutorReservation, command_id: str | None) -> None:
        """Write *reservation*'s new state, set by the command *command_id* (``None`` for a
        release), with the dispatch that bound it, in the caller's transaction; its history
        gains the step. Only a change :data:`_NEXT_STATES` allows is written."""
        self._require_transaction("changed")
        reservation_id = reservation.reservation.reservation_id
        row = self.store.query_one(
            "SELECT state, document FROM reservations WHERE reservation_id = ?",
            (reservation_id,),
        )
        if row is None:
            raise ValueError(f"reservation {reservation_id} is not stored")
        stored = ReservationState(str(row[0]))
        if reservation.state not in _NEXT_STATES.get(stored, frozenset()):
            raise ValueError(
                f"reservation {reservation_id} does not go from {stored.value} "
                f"to {reservation.state.value}"
            )
        document = decode_canonical_json(str(row[1]).encode("utf-8"), "a stored reservation")
        document["dispatch_id"] = reservation.dispatch_id
        document["history"] = [
            *document["history"],
            _step(reservation.state, reservation.updated_at, command_id),
        ]
        self.store.execute(
            "UPDATE reservations SET state = ?, updated_at = ?, document = ? "
            "WHERE reservation_id = ?",
            (
                reservation.state.value,
                format_time(reservation.updated_at),
                _text(document),
                reservation_id,
            ),
        )

    def _require_transaction(self, what: str) -> None:
        if not self.store.in_transaction:
            raise RuntimeError(f"a reservation is {what} inside a write transaction")


def _text(document: Mapping[str, Any]) -> str:
    return canonical_json(document).decode("utf-8")
