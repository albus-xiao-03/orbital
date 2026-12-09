"""The launcher's record, ``<state>/launcher.sqlite3`` (plan R1a 5.7, 7.4, 8.6; D1, D8, D31).

SQLite in WAL mode with ``synchronous=FULL`` and numbered migrations (R1a = 1); a store written
by a newer release is refused before any write. It keeps:

- ``meta``: the launcher installation's instance id, kept across restarts;
- ``commands``: every host command by its id, with the envelope as received and the receipt
  it was answered with, so a copy of a command is answered from its record and acts on
  nothing (section 7.4);
- ``records``: the append-only stream ``GET /l1/state`` serves, in order: process facts, gate
  events, freezes, admission records, start-up findings. Each carries its kind, the dispatch,
  transition and session it concerns, the launcher's epoch, its wall-clock and boot-clock
  times and, where a bound existed, the host-clock bound [L, U] (D29);
- ``objects``: the launcher's current documents by kind and id (a dispatch, a transition and
  its drain, an extension by decision id, a session and its history head, a process
  incarnation, a quarantine, a tombstone), each with its state. A document is written before
  the launcher acts on it (intent before effect, section 8.6). A tombstone is what the
  reconciliation read leaves for an id it found never used: nothing may create that object
  afterwards, and no tombstone is ever pruned.

Nothing here holds a prompt, a brief, a response or a credential: only ids, digests, sizes,
states and times.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.time_bound import BoundedInstant, to_unix_ns
from orbital_core.bridges.models.utils import (
    canonical_json,
    decode_canonical_json,
    format_time,
    new_id,
    parse_time,
    utc_now,
)

# Section 8.6, disk pressure: how often a store's ``probe`` writes at most.
PROBE_SECONDS = 5.0


class LauncherStoreError(Exception):
    """The record cannot be opened or written; the launcher acts on nothing."""


class LauncherStoreVersionError(LauncherStoreError):
    """The record was written by a newer release."""


MIGRATION_1: Sequence[str] = (
    """CREATE TABLE migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL,
        release TEXT NOT NULL
    )""",
    """CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE commands (
        command_id TEXT PRIMARY KEY,
        sequence INTEGER NOT NULL,
        epoch TEXT NOT NULL,
        kind TEXT NOT NULL,
        received_at TEXT NOT NULL,
        envelope TEXT NOT NULL,
        state TEXT NOT NULL,
        receipt TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX commands_by_sequence ON commands (epoch, sequence)",
    """CREATE TABLE records (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        dispatch_id TEXT,
        transition_id TEXT,
        session_id TEXT,
        launcher_epoch TEXT NOT NULL,
        at TEXT NOT NULL,
        at_ns INTEGER NOT NULL,
        boot_ns INTEGER NOT NULL,
        lower_ns INTEGER,
        upper_ns INTEGER,
        detail TEXT NOT NULL
    )""",
    "CREATE INDEX records_by_dispatch ON records (dispatch_id, sequence)",
    "CREATE INDEX records_by_transition ON records (transition_id, sequence)",
    """CREATE TABLE objects (
        kind TEXT NOT NULL,
        object_id TEXT NOT NULL,
        state TEXT NOT NULL,
        document TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        changed INTEGER NOT NULL,
        PRIMARY KEY (kind, object_id)
    )""",
    "CREATE INDEX objects_by_state ON objects (kind, state)",
    "CREATE INDEX objects_by_change ON objects (kind, changed)",
)
MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1}
LATEST_VERSION = max(MIGRATIONS)


@dataclass(frozen=True, slots=True)
class CommandRow:
    """A host command as the launcher recorded it, with its receipt."""

    command_id: str
    sequence: int
    epoch: str
    kind: str
    received_at: datetime
    envelope: dict[str, Any]
    state: str
    receipt: dict[str, Any]
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RecordRow:
    """One entry of the launcher's record stream."""

    sequence: int
    kind: str
    dispatch_id: str | None
    transition_id: str | None
    session_id: str | None
    launcher_epoch: str
    at: datetime
    boot_ns: int
    bound: BoundedInstant | None
    detail: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Wire form for ``GET /l1/state``."""
        return {
            "sequence": self.sequence,
            "kind": self.kind,
            "dispatch_id": self.dispatch_id,
            "transition_id": self.transition_id,
            "session_id": self.session_id,
            "launcher_epoch": self.launcher_epoch,
            "at": format_time(self.at),
            "boot_ns": self.boot_ns,
            "bound": None if self.bound is None else self.bound.to_dict(),
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class ObjectRow:
    """One of the launcher's current documents."""

    kind: str
    object_id: str
    state: str
    document: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "kind": self.kind,
            "id": self.object_id,
            "state": self.state,
            "document": self.document,
            "created_at": format_time(self.created_at),
            "updated_at": format_time(self.updated_at),
        }


def migrate(connection: sqlite3.Connection, release: str) -> int:
    """Bring the record to :data:`LATEST_VERSION`; refuse a newer one before any write."""
    found = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if found > LATEST_VERSION:
        raise LauncherStoreVersionError(
            f"the launcher's record has schema version {found}, newer than this release knows "
            f"({LATEST_VERSION}); run the release that wrote it"
        )
    for version in range(found + 1, LATEST_VERSION + 1):
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in MIGRATIONS[version]:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO migrations (version, applied_at, release) VALUES (?, ?, ?)",
                (version, format_time(utc_now()), release),
            )
            connection.execute(f"PRAGMA user_version = {int(version)}")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    return found


def _json(document: Mapping[str, Any]) -> str:
    return canonical_json(document).decode("utf-8")


def _document(text: str) -> dict[str, Any]:
    return decode_canonical_json(text.encode("utf-8"), "a stored document")


class LauncherStore:
    """Typed access to ``launcher.sqlite3``; open it with :meth:`open`. Thread-safe."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self.path = path
        self._lock = threading.RLock()
        self._depth = 0
        # Section 8.6, disk pressure: the last failed write (when, why) until one commits.
        self._unwritable: tuple[datetime, str] | None = None
        self._probed: float | None = None

    @classmethod
    def open(cls, path: Path, *, release: str) -> LauncherStore:
        """Open (creating if needed) and migrate the record."""
        try:
            connection = sqlite3.connect(
                path, isolation_level=None, check_same_thread=False, timeout=5.0
            )
        except sqlite3.Error as exc:
            raise LauncherStoreError(
                f"the launcher's record {path} cannot be opened ({exc})"
            ) from None
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            migrate(connection, release)
        except sqlite3.Error as exc:
            connection.close()
            raise LauncherStoreError(
                f"the launcher's record {path} cannot be prepared ({exc})"
            ) from None
        except BaseException:
            connection.close()
            raise
        store = cls(connection, path)
        try:
            with store.transaction():
                if store._meta("instance_id") is None:
                    store._set_meta("instance_id", new_id())
        except BaseException:
            connection.close()
            raise
        return store

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @property
    def instance_id(self) -> str:
        """The launcher installation's id, kept across restarts."""
        value = self._meta("instance_id")
        if value is None:  # pragma: no cover - set when the record opens
            raise LauncherStoreError("the launcher's record has no instance id")
        return value

    @property
    def schema_version(self) -> int:
        row = self._query_one("PRAGMA user_version", ())
        return 0 if row is None else int(row[0])

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """One ``BEGIN IMMEDIATE`` ... ``COMMIT``; nested calls join the outer transaction."""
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
                raise LauncherStoreError(
                    f"the launcher's record cannot begin a write ({exc})"
                ) from None
            self._depth = 1
            try:
                yield
                self._connection.execute("COMMIT")
            except sqlite3.Error as exc:
                # The commit (or a statement run directly) failed: the store's own
                # error, never a bare sqlite3 one, and the rollback never hides it.
                self._rollback()
                if not isinstance(exc, sqlite3.IntegrityError):
                    self._failed(exc)
                raise LauncherStoreError(
                    f"the launcher's record cannot be written ({exc})"
                ) from None
            except BaseException:
                self._rollback()
                raise
            else:
                self._unwritable = None
            finally:
                self._depth = 0

    def _rollback(self) -> None:
        with suppress(sqlite3.Error):
            self._connection.execute("ROLLBACK")

    # --- disk pressure (section 8.6) ------------------------------------------------

    def condition(self) -> dict[str, Any]:
        """Whether the launcher's record can be written, as its last write found it: ``writable``,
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
                with suppress(LauncherStoreError), self.transaction():
                    self._set_meta("probed_at", format_time(utc_now()))
        return self.condition()

    def _failed(self, exc: sqlite3.Error) -> None:
        """A write failed: the store cannot be written until a write commits."""
        since = utc_now() if self._unwritable is None else self._unwritable[0]
        self._unwritable = (since, str(exc))

    # --- commands --------------------------------------------------------------------------

    def command(self, command_id: str) -> CommandRow | None:
        row = self._query_one(
            "SELECT command_id, sequence, epoch, kind, received_at, envelope, state, receipt, "
            "updated_at FROM commands WHERE command_id = ?",
            (command_id,),
        )
        return None if row is None else _command_row(row)

    def insert_command(
        self,
        envelope: Mapping[str, Any],
        receipt: Mapping[str, Any],
        at: datetime,
    ) -> None:
        """Record a command with its first receipt; the envelope is the command as received."""
        self._execute(
            "INSERT INTO commands (command_id, sequence, epoch, kind, received_at, envelope, "
            "state, receipt, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(envelope["command_id"]),
                int(envelope["sequence"]),
                str(envelope["epoch"]),
                str(envelope["kind"]),
                format_time(at),
                _json(envelope),
                str(receipt["state"]),
                _json(receipt),
                format_time(at),
            ),
        )

    def update_receipt(self, command_id: str, receipt: Mapping[str, Any], at: datetime) -> None:
        """Replace a command's receipt (``applying`` becoming final)."""
        self._execute(
            "UPDATE commands SET state = ?, receipt = ?, updated_at = ? WHERE command_id = ?",
            (str(receipt["state"]), _json(receipt), format_time(at), command_id),
        )

    def last_sequence(self) -> int:
        """The highest command sequence received, in any epoch (0 for none)."""
        row = self._query_one("SELECT MAX(sequence) FROM commands", ())
        return 0 if row is None or row[0] is None else int(row[0])

    def commands(self, *, state: str | None = None, limit: int = 100) -> list[CommandRow]:
        """Commands, newest first; only those in *state* when given."""
        sql = (
            "SELECT command_id, sequence, epoch, kind, received_at, envelope, state, receipt, "
            "updated_at FROM commands"
        )
        parameters: tuple[Any, ...] = ()
        if state is not None:
            sql += " WHERE state = ?"
            parameters = (state,)
        sql += " ORDER BY rowid DESC LIMIT ?"
        return [_command_row(row) for row in self._query(sql, (*parameters, limit))]

    # --- the record stream -----------------------------------------------------------------

    def append(
        self,
        kind: str,
        *,
        launcher_epoch: str,
        at: datetime,
        boot_ns: int,
        bound: BoundedInstant | None = None,
        dispatch_id: str | None = None,
        transition_id: str | None = None,
        session_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> int:
        """Append one entry; returns its sequence."""
        with self._lock:
            cursor = self._execute(
                "INSERT INTO records (kind, dispatch_id, transition_id, session_id, "
                "launcher_epoch, at, at_ns, boot_ns, lower_ns, upper_ns, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    dispatch_id,
                    transition_id,
                    session_id,
                    launcher_epoch,
                    format_time(at),
                    to_unix_ns(at),
                    boot_ns,
                    None if bound is None else bound.lower_ns,
                    None if bound is None else bound.upper_ns,
                    _json(dict(detail or {})),
                ),
            )
            sequence = cursor.lastrowid
        if sequence is None:  # pragma: no cover - sqlite always sets it for an INSERT
            raise LauncherStoreError("the launcher's record gave no sequence")
        return int(sequence)

    def records(
        self,
        *,
        after: int = 0,
        limit: int = 100,
        dispatch_id: str | None = None,
        transition_id: str | None = None,
        kinds: Sequence[str] = (),
        since: datetime | None = None,
    ) -> list[RecordRow]:
        """Entries after sequence *after*, oldest first, filtered as given."""
        clauses = ["sequence > ?"]
        parameters: list[Any] = [after]
        if dispatch_id is not None:
            clauses.append("dispatch_id = ?")
            parameters.append(dispatch_id)
        if transition_id is not None:
            clauses.append("transition_id = ?")
            parameters.append(transition_id)
        if kinds:
            clauses.append("kind IN (" + ", ".join("?" for _ in kinds) + ")")
            parameters.extend(kinds)
        if since is not None:
            clauses.append("at_ns >= ?")
            parameters.append(to_unix_ns(since))
        sql = (
            "SELECT sequence, kind, dispatch_id, transition_id, session_id, launcher_epoch, at, "  # noqa: S608 - fixed clauses, values bound
            "boot_ns, lower_ns, upper_ns, detail FROM records WHERE "
            + " AND ".join(clauses)
            + " ORDER BY sequence LIMIT ?"
        )
        parameters.append(limit)
        return [_record_row(row) for row in self._query(sql, tuple(parameters))]

    def last_record_sequence(self) -> int:
        row = self._query_one("SELECT MAX(sequence) FROM records", ())
        return 0 if row is None or row[0] is None else int(row[0])

    def count_records(self, kinds: Sequence[str], *, launcher_epoch: str | None = None) -> int:
        """How many entries of *kinds* (in one epoch of the launcher when given)."""
        if not kinds:
            return 0
        sql = (
            "SELECT COUNT(*) FROM records WHERE kind IN ("  # noqa: S608 - placeholders only
            + ", ".join("?" for _ in kinds)
            + ")"
        )
        parameters: list[Any] = list(kinds)
        if launcher_epoch is not None:
            sql += " AND launcher_epoch = ?"
            parameters.append(launcher_epoch)
        row = self._query_one(sql, tuple(parameters))
        return 0 if row is None else int(row[0])

    # --- objects ---------------------------------------------------------------------------

    def get(self, kind: str, object_id: str) -> ObjectRow | None:
        row = self._query_one(
            "SELECT kind, object_id, state, document, created_at, updated_at FROM objects "
            "WHERE kind = ? AND object_id = ?",
            (kind, object_id),
        )
        return None if row is None else _object_row(row)

    def put(
        self, kind: str, object_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> ObjectRow:
        """Create or replace a document; its creation time is kept."""
        with self.transaction():
            existing = self.get(kind, object_id)
            created = at if existing is None else existing.created_at
            self._execute(
                "INSERT INTO objects (kind, object_id, state, document, created_at, updated_at, "
                "changed) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (kind, object_id) DO UPDATE "
                "SET state = excluded.state, document = excluded.document, "
                "updated_at = excluded.updated_at, changed = excluded.changed",
                (
                    kind,
                    object_id,
                    state,
                    _json(document),
                    format_time(created),
                    format_time(at),
                    self._next_change(),
                ),
            )
        return ObjectRow(kind, object_id, state, dict(document), created, at)

    def insert(
        self, kind: str, object_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> bool:
        """Create a document unless one exists; returns whether it was created."""
        with self.transaction():
            cursor = self._execute(
                "INSERT OR IGNORE INTO objects (kind, object_id, state, document, created_at, "
                "updated_at, changed) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    object_id,
                    state,
                    _json(document),
                    format_time(at),
                    format_time(at),
                    self._next_change(),
                ),
            )
            return cursor.rowcount == 1

    def read_or_tombstone(
        self,
        kind: str,
        object_id: str,
        *,
        tombstone_kind: str,
        state: str,
        document: Mapping[str, Any],
        at: datetime,
    ) -> tuple[ObjectRow, bool]:
        """The reconciliation read (section 8.6): the object of *kind* if it exists;
        otherwise, in the same transaction, its id's tombstone of *tombstone_kind* (in
        *state*, with *document*, written once), after which nothing may create the object.
        The row read or written, and whether this read wrote the tombstone."""
        with self.transaction():
            row = self.get(kind, object_id)
            if row is not None:
                return row, False
            created = self.insert(tombstone_kind, object_id, state, document, at)
            tombstone = self.get(tombstone_kind, object_id)
            if tombstone is None:
                raise LauncherStoreError(f"the tombstone of {object_id} was not recorded")
            return tombstone, created

    def objects(
        self, kind: str, *, states: Sequence[str] = (), limit: int = 500
    ) -> list[ObjectRow]:
        """Documents of *kind*, most recently changed first; only those in *states* if given."""
        sql = (
            "SELECT kind, object_id, state, document, created_at, updated_at FROM objects "
            "WHERE kind = ?"
        )
        parameters: list[Any] = [kind]
        if states:
            sql += " AND state IN (" + ", ".join("?" for _ in states) + ")"
            parameters.extend(states)
        sql += " ORDER BY changed DESC LIMIT ?"
        parameters.append(limit)
        return [_object_row(row) for row in self._query(sql, tuple(parameters))]

    # --- internals -------------------------------------------------------------------------

    def _next_change(self) -> int:
        row = self._query_one("SELECT COALESCE(MAX(changed), 0) + 1 FROM objects", ())
        return 1 if row is None else int(row[0])

    def _meta(self, key: str) -> str | None:
        row = self._query_one("SELECT value FROM meta WHERE key = ?", (key,))
        return None if row is None else str(row[0])

    def _set_meta(self, key: str, value: str) -> None:
        self._execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _execute(self, sql: str, parameters: tuple[Any, ...]) -> sqlite3.Cursor:
        with self._lock:
            try:
                return self._connection.execute(sql, parameters)
            except sqlite3.Error as exc:
                if not isinstance(exc, sqlite3.IntegrityError):
                    self._failed(exc)
                raise LauncherStoreError(f"the launcher's record failed a write ({exc})") from None

    def _query(self, sql: str, parameters: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        with self._lock:
            try:
                return list(self._connection.execute(sql, parameters).fetchall())
            except sqlite3.Error as exc:
                raise LauncherStoreError(f"the launcher's record failed a read ({exc})") from None

    def _query_one(self, sql: str, parameters: tuple[Any, ...]) -> tuple[Any, ...] | None:
        rows = self._query(sql, parameters)
        return rows[0] if rows else None


def _command_row(row: tuple[Any, ...]) -> CommandRow:
    return CommandRow(
        command_id=str(row[0]),
        sequence=int(row[1]),
        epoch=str(row[2]),
        kind=str(row[3]),
        received_at=parse_time(str(row[4])),
        envelope=_document(str(row[5])),
        state=str(row[6]),
        receipt=_document(str(row[7])),
        updated_at=parse_time(str(row[8])),
    )


def _record_row(row: tuple[Any, ...]) -> RecordRow:
    bound = None if row[8] is None or row[9] is None else BoundedInstant(int(row[8]), int(row[9]))
    return RecordRow(
        sequence=int(row[0]),
        kind=str(row[1]),
        dispatch_id=None if row[2] is None else str(row[2]),
        transition_id=None if row[3] is None else str(row[3]),
        session_id=None if row[4] is None else str(row[4]),
        launcher_epoch=str(row[5]),
        at=parse_time(str(row[6])),
        boot_ns=int(row[7]),
        bound=bound,
        detail=_document(str(row[10])),
    )


def _object_row(row: tuple[Any, ...]) -> ObjectRow:
    return ObjectRow(
        kind=str(row[0]),
        object_id=str(row[1]),
        state=str(row[2]),
        document=_document(str(row[3])),
        created_at=parse_time(str(row[4])),
        updated_at=parse_time(str(row[5])),
    )
