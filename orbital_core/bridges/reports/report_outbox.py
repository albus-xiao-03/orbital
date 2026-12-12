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
every event of its class up to it.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Self

from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_page import MAX_PAGE_EVENTS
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
"""Migration 2 (``server/executor_store_schema.py``) creates ``capabilities``, ``anchors``
and ``outbox``."""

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
    """The outbox's rows on a :class:`ReportStore`; readers wait on it for new events."""

    def __init__(self, store: ReportStore, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.store = store
        self._clock = clock
        self._changed = threading.Condition()
        self._generation = 0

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

    def wait(self, event_class: EventClass, after: int, timeout: float) -> bool:
        """Wait up to *timeout* seconds for an event of *event_class* after *after*; whether
        one is there. No lock is held while reading, so a writer is never blocked."""
        deadline = self._clock() + max(timeout, 0.0)
        while True:
            with self._changed:
                seen = self._generation
            if self._has_after(event_class, after):
                return True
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

    def _wake(self) -> None:
        with self._changed:
            self._generation += 1
            self._changed.notify_all()
