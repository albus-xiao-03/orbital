"""The relay's store, ``<state>/relay.sqlite3`` (D1): SQLite, WAL, ``synchronous=FULL``, numbered
migrations (R1a = 1), so R3 can extend it.

It keeps the relay's instance id, the thread it is bound to (a store bound to thread C never
serves another thread: a new thread needs a new state directory), the app-server connection
incarnations, and the attestation ledger. Attestation ids are never pruned. No command text,
brief or output is ever stored: an attestation keeps only ids, the operation, the content
digest and times.

Times are ordered and compared by value, ``julianday(column)``, never as text: :func:`format_time`
omits a zero fraction, so ``10:30:28Z`` would sort after ``10:30:28.002Z``.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.attestation import Attestation, AttestationState
from orbital_core.bridges.models.utils import format_time, new_id, parse_time, utc_now


class RelayStoreError(Exception):
    """The store cannot be opened or written; the relay cannot attest."""


class RelayStoreVersionError(RelayStoreError):
    """The store was written by a newer release."""


class ThreadBindingError(RelayStoreError):
    """The store is bound to another thread."""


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
    """CREATE TABLE incarnations (
        connection_incarnation TEXT PRIMARY KEY,
        relay_epoch TEXT NOT NULL,
        app_server_pid INTEGER,
        started_at TEXT NOT NULL,
        ended_at TEXT
    )""",
    """CREATE TABLE attestations (
        attestation_id TEXT PRIMARY KEY,
        codex_thread_id TEXT NOT NULL,
        turn_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        connection_incarnation TEXT NOT NULL REFERENCES incarnations (connection_incarnation),
        operation TEXT NOT NULL,
        content_digest TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        valid_until TEXT NOT NULL,
        state TEXT NOT NULL,
        completed_at TEXT,
        consumed_by TEXT,
        consumed_at TEXT,
        bound_kind TEXT,
        UNIQUE (codex_thread_id, item_id)
    )""",
    "CREATE INDEX attestations_by_digest ON attestations (codex_thread_id, content_digest, state)",
)
MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1}
LATEST_VERSION = max(MIGRATIONS)
_COLUMNS = (
    "attestation_id, codex_thread_id, turn_id, item_id, connection_incarnation, operation, "
    "content_digest, observed_at, valid_until, state, completed_at, consumed_by, consumed_at, "
    "bound_kind"
)


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """An attestation and what consumed it (``bound_kind`` is ``task``, ``request``,
    ``withdrawal`` or, from R2 on, ``reply``)."""

    attestation: Attestation
    bound_kind: str | None

    def to_dict(self) -> dict[str, Any]:
        """The operator's view: ids, digests and times; the ledger holds no text."""
        return {**self.attestation.to_dict(), "bound_kind": self.bound_kind}


def migrate(connection: sqlite3.Connection, release: str) -> int:
    """Bring the store to :data:`LATEST_VERSION`; refuse a newer store before any write."""
    found = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if found > LATEST_VERSION:
        raise RelayStoreVersionError(
            f"the relay's store has schema version {found}, newer than this release knows "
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


class RelayStore:
    """Typed access to ``relay.sqlite3``; open it with :meth:`open`. Thread-safe."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self.path = path
        self._lock = threading.RLock()
        self._depth = 0

    @classmethod
    def open(cls, path: Path, *, release: str, codex_thread_id: str) -> RelayStore:
        """Open (creating if needed), migrate and bind the store to *codex_thread_id*."""
        try:
            connection = sqlite3.connect(
                path, isolation_level=None, check_same_thread=False, timeout=5.0
            )
        except sqlite3.Error as exc:
            raise RelayStoreError(f"the relay's store {path} cannot be opened ({exc})") from None
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            migrate(connection, release)
        except sqlite3.Error as exc:
            connection.close()
            raise RelayStoreError(f"the relay's store {path} cannot be prepared ({exc})") from None
        except BaseException:
            connection.close()
            raise
        store = cls(connection, path)
        try:
            with store.transaction():
                if store._meta("instance_id") is None:
                    store._set_meta("instance_id", new_id())
                bound = store._meta("codex_thread_id")
                if bound is None:
                    store._set_meta("codex_thread_id", codex_thread_id)
                elif bound != codex_thread_id:
                    raise ThreadBindingError(
                        f"the relay's store {path} is bound to thread {bound}, not "
                        f"{codex_thread_id}; another thread needs its own state directory"
                    )
        except BaseException:
            connection.close()
            raise
        return store

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @property
    def instance_id(self) -> str:
        """The relay installation's id, kept across restarts."""
        value = self._meta("instance_id")
        if value is None:  # pragma: no cover - set when the store opens
            raise RelayStoreError("the relay's store has no instance id")
        return value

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
                raise RelayStoreError(f"the relay's store cannot begin a write ({exc})") from None
            self._depth = 1
            try:
                yield
                self._connection.execute("COMMIT")
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            finally:
                self._depth = 0

    # --- incarnations ----------------------------------------------------------------------

    def begin_incarnation(
        self, incarnation: str, relay_epoch: str, pid: int | None, at: datetime
    ) -> None:
        self._execute(
            "INSERT INTO incarnations (connection_incarnation, relay_epoch, app_server_pid, "
            "started_at) VALUES (?, ?, ?, ?)",
            (incarnation, relay_epoch, pid, format_time(at)),
        )

    def end_incarnation(self, incarnation: str, at: datetime) -> None:
        self._execute(
            "UPDATE incarnations SET ended_at = ? WHERE connection_incarnation = ? "
            "AND ended_at IS NULL",
            (format_time(at), incarnation),
        )

    # --- attestations ----------------------------------------------------------------------

    def insert_attestation(self, attestation: Attestation) -> bool:
        """Record *attestation*; ``False`` if its item was already attested (kept as it was)."""
        cursor = self._execute(
            f"INSERT OR IGNORE INTO attestations ({_COLUMNS}) "  # noqa: S608 - constant columns
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*_row(attestation), None),
        )
        return cursor.rowcount == 1

    def update_attestation(self, attestation: Attestation, bound_kind: str | None = None) -> None:
        self._execute(
            "UPDATE attestations SET valid_until = ?, state = ?, completed_at = ?, "
            "consumed_by = ?, consumed_at = ?, bound_kind = COALESCE(?, bound_kind) "
            "WHERE attestation_id = ?",
            (
                format_time(attestation.valid_until),
                attestation.state.value,
                _time_or_none(attestation.completed_at),
                attestation.consumed_by,
                _time_or_none(attestation.consumed_at),
                bound_kind,
                attestation.attestation_id,
            ),
        )

    def entry(self, attestation_id: str) -> LedgerEntry | None:
        rows = self._entries("WHERE attestation_id = ?", (attestation_id,))
        return rows[0] if rows else None

    def entry_by_item(self, codex_thread_id: str, item_id: str) -> LedgerEntry | None:
        rows = self._entries(
            "WHERE codex_thread_id = ? AND item_id = ?", (codex_thread_id, item_id)
        )
        return rows[0] if rows else None

    def unconsumed(self, codex_thread_id: str, digest: str) -> list[Attestation]:
        """Unconsumed attestations of *digest* on the thread, oldest first."""
        rows = self._entries(
            "WHERE codex_thread_id = ? AND content_digest = ? AND state = ? "
            "ORDER BY julianday(observed_at), rowid",
            (codex_thread_id, digest, AttestationState.UNCONSUMED.value),
        )
        return [row.attestation for row in rows]

    def entries(self, codex_thread_id: str | None, limit: int) -> list[LedgerEntry]:
        """The newest *limit* entries (of one thread, if given), newest first."""
        if codex_thread_id is None:
            return self._entries(
                "ORDER BY julianday(observed_at) DESC, rowid DESC LIMIT ?", (limit,)
            )
        return self._entries(
            "WHERE codex_thread_id = ? ORDER BY julianday(observed_at) DESC, rowid DESC LIMIT ?",
            (codex_thread_id, limit),
        )

    def expire(self, now: datetime) -> int:
        """Mark every unconsumed attestation past its validity ``expired``; how many."""
        cursor = self._execute(
            "UPDATE attestations SET state = ? WHERE state = ? "
            "AND julianday(valid_until) < julianday(?)",
            (AttestationState.EXPIRED.value, AttestationState.UNCONSUMED.value, format_time(now)),
        )
        return cursor.rowcount

    # --- internals -------------------------------------------------------------------------

    def _meta(self, key: str) -> str | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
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
                raise RelayStoreError(f"the relay's store failed ({exc})") from None

    def _entries(self, clause: str, parameters: tuple[Any, ...]) -> list[LedgerEntry]:
        with self._lock:
            try:
                rows = self._connection.execute(
                    f"SELECT {_COLUMNS} FROM attestations {clause}",  # noqa: S608 - constant columns and clauses
                    parameters,
                ).fetchall()
            except sqlite3.Error as exc:
                raise RelayStoreError(f"the relay's store failed ({exc})") from None
        return [_entry(row) for row in rows]


def _row(attestation: Attestation) -> tuple[Any, ...]:
    return (
        attestation.attestation_id,
        attestation.codex_thread_id,
        attestation.turn_id,
        attestation.item_id,
        attestation.connection_incarnation,
        attestation.operation,
        attestation.content_digest,
        format_time(attestation.observed_at),
        format_time(attestation.valid_until),
        attestation.state.value,
        _time_or_none(attestation.completed_at),
        attestation.consumed_by,
        _time_or_none(attestation.consumed_at),
    )


def _entry(row: Sequence[Any]) -> LedgerEntry:
    attestation = Attestation(
        attestation_id=row[0],
        codex_thread_id=row[1],
        turn_id=row[2],
        item_id=row[3],
        connection_incarnation=row[4],
        operation=row[5],
        content_digest=row[6],
        observed_at=parse_time(row[7]),
        valid_until=parse_time(row[8]),
        state=AttestationState(row[9]),
        completed_at=_parse_optional(row[10]),
        consumed_by=row[11],
        consumed_at=_parse_optional(row[12]),
    )
    return LedgerEntry(attestation, row[13])


def _parse_optional(value: str | None) -> datetime | None:
    return None if value is None else parse_time(value)


def _time_or_none(value: datetime | None) -> str | None:
    return None if value is None else format_time(value)
