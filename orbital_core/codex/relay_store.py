"""The relay's store, ``<state>/relay.sqlite3`` (D1): SQLite, WAL, ``synchronous=FULL``, numbered
migrations (R1a = 1, R3 = 2).

It keeps the relay's instance id, the thread it is bound to (a store bound to thread C never
serves another thread: a new thread needs a new state directory), the app-server connection
incarnations, and the attestation ledger. Attestation ids are never pruned. No command text,
brief or output is ever stored: an attestation keeps only ids, the operation, the content
digest and times.

Migration 2 (R3 7.1, 6.10) adds, with the same rule (ids, digests, states and
times, never text):
- each connection's kind: the relay's own link (``relay``) or a TUI upstream the proxy holds
  (``tui``);
- the TUI processes the relay started: pid, start time and boot, start and end;
- every server request the relay saw, as an *occurrence*: its connection incarnation and its
  position in that connection's messages, with its request id, method, thread, turn, item,
  approval id and the digest of its parameters, and what became of it;
- every command's request id with its outcome (``applied``, ``not_applied`` and why, or
  ``application_unknown``), so a retry is answered from the store and never applied twice;
- the answer ledger: an answer's occurrence, controller and digest, recorded before it is
  sent (intent first); at most one answer per occurrence, so the first answer wins.

Times are ordered and compared by value, ``julianday(column)``, never as text: :func:`format_time`
omits a zero fraction, so ``10:30:28Z`` would sort after ``10:30:28.002Z``.
"""

from __future__ import annotations

import json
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


class RecordExistsError(RelayStoreError):
    """The row exists already: a command's request id, or an answer to the occurrence (the
    first answer wins)."""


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
MIGRATION_2: Sequence[str] = (
    "ALTER TABLE incarnations ADD COLUMN connection_kind TEXT NOT NULL DEFAULT 'relay'",
    """CREATE TABLE tui_processes (
        tui_process_id TEXT PRIMARY KEY,
        relay_epoch TEXT NOT NULL,
        pid INTEGER NOT NULL,
        start_time INTEGER NOT NULL,
        boot_id TEXT NOT NULL,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        exit_status INTEGER,
        end_reason TEXT
    )""",
    """CREATE TABLE server_requests (
        occurrence_id TEXT PRIMARY KEY,
        connection_incarnation TEXT NOT NULL REFERENCES incarnations (connection_incarnation),
        sequence INTEGER NOT NULL,
        request_id TEXT NOT NULL,
        method TEXT NOT NULL,
        codex_thread_id TEXT,
        turn_id TEXT,
        item_id TEXT,
        approval_id TEXT,
        params_digest TEXT NOT NULL,
        answerable INTEGER NOT NULL,
        seen_at TEXT NOT NULL,
        state TEXT NOT NULL,
        resolved_at TEXT,
        resolution TEXT,
        UNIQUE (connection_incarnation, sequence)
    )""",
    "CREATE INDEX server_requests_by_state ON server_requests (state, connection_incarnation)",
    """CREATE TABLE commands (
        request_id TEXT PRIMARY KEY,
        action TEXT NOT NULL,
        payload_digest TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        state TEXT NOT NULL,
        reason TEXT,
        result TEXT,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE answers (
        request_id TEXT PRIMARY KEY REFERENCES commands (request_id),
        occurrence_id TEXT NOT NULL UNIQUE REFERENCES server_requests (occurrence_id),
        controller TEXT NOT NULL,
        answer_digest TEXT NOT NULL,
        decision TEXT,
        recorded_at TEXT NOT NULL,
        sent_at TEXT
    )""",
)
MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1, 2: MIGRATION_2}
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


@dataclass(frozen=True, slots=True)
class TuiProcessRecord:
    """A TUI process the relay started, and how it ended (``end_reason``: ``exited``,
    ``stopped`` or ``relay_restarted``)."""

    tui_process_id: str
    relay_epoch: str
    pid: int
    start_time: int
    boot_id: str
    started_at: datetime
    ended_at: datetime | None
    exit_status: int | None
    end_reason: str | None


@dataclass(frozen=True, slots=True)
class OccurrenceRecord:
    """One server request as the relay saw it on one connection (R3 7.2).

    ``state`` is ``pending``, ``resolved``, ``superseded`` (its request id appeared again on its
    connection) or ``ended``; ``resolution`` says how a resolved one was answered:
    ``answered`` (by the relay, on this occurrence), ``answered_elsewhere`` (the relay
    answered its twin on another connection), ``answered_by_unknown_client`` (the relay did
    not answer it, K10), ``declined`` (``attestation/generate``, which the relay declines
    itself) or ``interrupted``; and why a superseded or ended one stopped being pending:
    ``successor``, ``connection_ended``, ``turn_completed`` or ``relay_restarted``
    (``server_request_board.py``). ``request_id`` is the JSON-RPC id as canonical JSON.
    """

    occurrence_id: str
    connection_incarnation: str
    sequence: int
    request_id: str
    method: str
    codex_thread_id: str | None
    turn_id: str | None
    item_id: str | None
    approval_id: str | None
    params_digest: str
    answerable: bool
    seen_at: datetime
    state: str
    resolved_at: datetime | None
    resolution: str | None


@dataclass(frozen=True, slots=True)
class CommandRecord:
    """A command's request id and its outcome at the relay (R3 6.10): ``intended`` until
    its effect is known, then ``applied``, ``not_applied`` (``reason``) or
    ``application_unknown``; ``result`` holds ids only."""

    request_id: str
    action: str
    payload_digest: str
    recorded_at: datetime
    state: str
    reason: str | None
    result: dict[str, Any] | None
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "action": self.action,
            "payload_digest": self.payload_digest,
            "recorded_at": format_time(self.recorded_at),
            "state": self.state,
            "reason": self.reason,
            "result": self.result,
            "updated_at": format_time(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class AnswerRecord:
    """An answer in the ledger: recorded before it is sent (``sent_at`` once it was).
    ``decision`` is the kind of an approval's decision (``accept``, ``decline``, …), which a
    restart reconciles against ``thread/read``; never typed input, which may be secret."""

    request_id: str
    occurrence_id: str
    controller: str
    answer_digest: str
    decision: str | None
    recorded_at: datetime
    sent_at: datetime | None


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
    def open(cls, path: Path, *, release: str, codex_thread_id: str | None) -> RelayStore:
        """Open (creating if needed), migrate and bind the store to *codex_thread_id*.

        Without a thread (probe mode, R3 12.5) the store keeps the binding it has
        (:attr:`codex_thread_id`, ``None`` on a fresh store); :meth:`bind_thread` binds it.
        """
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
                if codex_thread_id is not None:
                    store._bind(codex_thread_id)
        except BaseException:
            connection.close()
            raise
        return store

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @property
    def codex_thread_id(self) -> str | None:
        """The thread the store is bound to, for good; ``None`` before the first binding."""
        return self._meta("codex_thread_id")

    def bind_thread(self, codex_thread_id: str) -> None:
        """Bind the store to *codex_thread_id* (raises :class:`ThreadBindingError` if it is
        bound to another thread)."""
        with self.transaction():
            self._bind(codex_thread_id)

    def _bind(self, codex_thread_id: str) -> None:
        bound = self._meta("codex_thread_id")
        if bound is None:
            self._set_meta("codex_thread_id", codex_thread_id)
        elif bound != codex_thread_id:
            raise ThreadBindingError(
                f"the relay's store {self.path} is bound to thread {bound}, not "
                f"{codex_thread_id}; another thread needs its own state directory"
            )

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
        self,
        incarnation: str,
        relay_epoch: str,
        pid: int | None,
        at: datetime,
        kind: str = "relay",
    ) -> None:
        """Record a connection to the app-server: the relay's own (``relay``) or a TUI
        upstream the proxy opened (``tui``)."""
        self._execute(
            "INSERT INTO incarnations (connection_incarnation, relay_epoch, app_server_pid, "
            "started_at, connection_kind) VALUES (?, ?, ?, ?, ?)",
            (incarnation, relay_epoch, pid, format_time(at), kind),
        )

    def end_incarnation(self, incarnation: str, at: datetime) -> None:
        self._execute(
            "UPDATE incarnations SET ended_at = ? WHERE connection_incarnation = ? "
            "AND ended_at IS NULL",
            (format_time(at), incarnation),
        )

    def unended_incarnations(self) -> list[str]:
        """Connections recorded as begun and never as ended (a crash cut them)."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT connection_incarnation FROM incarnations WHERE ended_at IS NULL"
            ).fetchall()
        return [str(row[0]) for row in rows]

    # --- the TUI's processes ----------------------------------------------------------------

    def record_tui_start(self, record: TuiProcessRecord) -> None:
        self._execute(
            "INSERT INTO tui_processes (tui_process_id, relay_epoch, pid, start_time, boot_id, "
            "started_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                record.tui_process_id,
                record.relay_epoch,
                record.pid,
                record.start_time,
                record.boot_id,
                format_time(record.started_at),
            ),
        )

    def record_tui_end(
        self, tui_process_id: str, at: datetime, exit_status: int | None, reason: str
    ) -> None:
        self._execute(
            "UPDATE tui_processes SET ended_at = ?, exit_status = ?, end_reason = ? "
            "WHERE tui_process_id = ? AND ended_at IS NULL",
            (format_time(at), exit_status, reason, tui_process_id),
        )

    def tui_processes(self, *, unended: bool = False, limit: int = 100) -> list[TuiProcessRecord]:
        """The newest TUI processes first (only those never recorded as ended, if asked)."""
        clause = "WHERE ended_at IS NULL " if unended else ""
        with self._lock:
            rows = self._connection.execute(
                f"SELECT {_TUI_COLUMNS} FROM tui_processes {clause}"  # noqa: S608 - constants
                "ORDER BY julianday(started_at) DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_tui_process(row) for row in rows]

    # --- server-request occurrences --------------------------------------------------------

    def insert_occurrence(self, record: OccurrenceRecord) -> None:
        self._insert(
            f"INSERT INTO server_requests ({_OCCURRENCE_COLUMNS}) "  # noqa: S608 - constants
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.occurrence_id,
                record.connection_incarnation,
                record.sequence,
                record.request_id,
                record.method,
                record.codex_thread_id,
                record.turn_id,
                record.item_id,
                record.approval_id,
                record.params_digest,
                int(record.answerable),
                format_time(record.seen_at),
                record.state,
                _time_or_none(record.resolved_at),
                record.resolution,
            ),
        )

    def occurrence(self, occurrence_id: str) -> OccurrenceRecord | None:
        rows = self._occurrences("WHERE occurrence_id = ?", (occurrence_id,))
        return rows[0] if rows else None

    def occurrences(
        self, *, state: str | None = None, incarnation: str | None = None, limit: int = 1000
    ) -> list[OccurrenceRecord]:
        """Occurrences in the order the relay saw them (of one state or connection, if asked);
        the newest *limit*."""
        conditions: list[str] = []
        parameters: list[Any] = []
        if state is not None:
            conditions.append("state = ?")
            parameters.append(state)
        if incarnation is not None:
            conditions.append("connection_incarnation = ?")
            parameters.append(incarnation)
        where = f"WHERE {' AND '.join(conditions)} " if conditions else ""
        rows = self._occurrences(f"{where}ORDER BY rowid DESC LIMIT ?", (*parameters, limit))
        return rows[::-1]

    def resolve_occurrence(
        self, occurrence_id: str, state: str, resolution: str | None, at: datetime
    ) -> bool:
        """Move a pending occurrence to *state*; ``False`` if it was no longer pending."""
        cursor = self._execute(
            "UPDATE server_requests SET state = ?, resolution = ?, resolved_at = ? "
            "WHERE occurrence_id = ? AND state = 'pending'",
            (state, resolution, format_time(at), occurrence_id),
        )
        return cursor.rowcount == 1

    # --- commands and answers ---------------------------------------------------------------

    def command(self, request_id: str) -> CommandRecord | None:
        with self._lock:
            row = self._connection.execute(
                f"SELECT {_COMMAND_COLUMNS} FROM commands WHERE request_id = ?",  # noqa: S608
                (request_id,),
            ).fetchone()
        return None if row is None else _command(row)

    def insert_command(
        self, request_id: str, action: str, payload_digest: str, at: datetime
    ) -> None:
        """Record a command as ``intended`` before its effect (raises
        :class:`RecordExistsError` for a request id seen before)."""
        self._insert(
            "INSERT INTO commands (request_id, action, payload_digest, recorded_at, state, "
            "updated_at) VALUES (?, ?, ?, ?, 'intended', ?)",
            (request_id, action, payload_digest, format_time(at), format_time(at)),
        )

    def settle_command(
        self,
        request_id: str,
        state: str,
        at: datetime,
        *,
        reason: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> bool:
        """Record an ``intended`` command's outcome; ``False`` (and nothing changes) if it
        has one already: an outcome is final, so states only move forward."""
        cursor = self._execute(
            "UPDATE commands SET state = ?, reason = ?, result = ?, updated_at = ? "
            "WHERE request_id = ? AND state = 'intended'",
            (
                state,
                reason,
                None if result is None else json.dumps(result, sort_keys=True),
                format_time(at),
                request_id,
            ),
        )
        return cursor.rowcount == 1

    def commands(
        self, *, state: str | None = None, limit: int | None = 1000
    ) -> list[CommandRecord]:
        """Commands, oldest first: the newest *limit* (every one with ``None``), of one
        state if asked."""
        where = "WHERE state = ? " if state is not None else ""
        bound = -1 if limit is None else limit  # SQLite reads a negative LIMIT as none
        parameters: tuple[Any, ...] = (state, bound) if state is not None else (bound,)
        with self._lock:
            rows = self._connection.execute(
                f"SELECT {_COMMAND_COLUMNS} FROM commands {where}"  # noqa: S608 - constants
                "ORDER BY rowid DESC LIMIT ?",
                parameters,
            ).fetchall()
        return [_command(row) for row in rows[::-1]]

    def insert_answer(self, record: AnswerRecord) -> None:
        """Record an answer before it is sent (raises :class:`RecordExistsError` if its
        occurrence has an answer: the first answer wins)."""
        self._insert(
            f"INSERT INTO answers ({_ANSWER_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",  # noqa: S608
            (
                record.request_id,
                record.occurrence_id,
                record.controller,
                record.answer_digest,
                record.decision,
                format_time(record.recorded_at),
                _time_or_none(record.sent_at),
            ),
        )

    def answer(
        self, *, request_id: str | None = None, occurrence_id: str | None = None
    ) -> AnswerRecord | None:
        """The answer with *request_id*, or the one to *occurrence_id*."""
        column, value = (
            ("request_id", request_id)
            if request_id is not None
            else ("occurrence_id", occurrence_id)
        )
        with self._lock:
            row = self._connection.execute(
                f"SELECT {_ANSWER_COLUMNS} FROM answers WHERE {column} = ?",  # noqa: S608
                (value,),
            ).fetchone()
        return None if row is None else _answer(row)

    def mark_answer_sent(self, request_id: str, at: datetime) -> None:
        self._execute(
            "UPDATE answers SET sent_at = ? WHERE request_id = ?", (format_time(at), request_id)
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

    def _insert(self, sql: str, parameters: tuple[Any, ...]) -> None:
        with self._lock:
            try:
                self._connection.execute(sql, parameters)
            except sqlite3.IntegrityError as exc:
                raise RecordExistsError(f"the relay's store refused a duplicate ({exc})") from None
            except sqlite3.Error as exc:
                raise RelayStoreError(f"the relay's store failed ({exc})") from None

    def _occurrences(self, clause: str, parameters: tuple[Any, ...]) -> list[OccurrenceRecord]:
        with self._lock:
            try:
                rows = self._connection.execute(
                    f"SELECT {_OCCURRENCE_COLUMNS} FROM server_requests {clause}",  # noqa: S608
                    parameters,
                ).fetchall()
            except sqlite3.Error as exc:
                raise RelayStoreError(f"the relay's store failed ({exc})") from None
        return [_occurrence(row) for row in rows]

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


_TUI_COLUMNS = (
    "tui_process_id, relay_epoch, pid, start_time, boot_id, started_at, ended_at, exit_status, "
    "end_reason"
)
_OCCURRENCE_COLUMNS = (
    "occurrence_id, connection_incarnation, sequence, request_id, method, codex_thread_id, "
    "turn_id, item_id, approval_id, params_digest, answerable, seen_at, state, resolved_at, "
    "resolution"
)
_COMMAND_COLUMNS = (
    "request_id, action, payload_digest, recorded_at, state, reason, result, updated_at"
)
_ANSWER_COLUMNS = (
    "request_id, occurrence_id, controller, answer_digest, decision, recorded_at, sent_at"
)


def _tui_process(row: Sequence[Any]) -> TuiProcessRecord:
    return TuiProcessRecord(
        tui_process_id=row[0],
        relay_epoch=row[1],
        pid=int(row[2]),
        start_time=int(row[3]),
        boot_id=row[4],
        started_at=parse_time(row[5]),
        ended_at=_parse_optional(row[6]),
        exit_status=None if row[7] is None else int(row[7]),
        end_reason=row[8],
    )


def _occurrence(row: Sequence[Any]) -> OccurrenceRecord:
    return OccurrenceRecord(
        occurrence_id=row[0],
        connection_incarnation=row[1],
        sequence=int(row[2]),
        request_id=row[3],
        method=row[4],
        codex_thread_id=row[5],
        turn_id=row[6],
        item_id=row[7],
        approval_id=row[8],
        params_digest=row[9],
        answerable=bool(row[10]),
        seen_at=parse_time(row[11]),
        state=row[12],
        resolved_at=_parse_optional(row[13]),
        resolution=row[14],
    )


def _command(row: Sequence[Any]) -> CommandRecord:
    result = None if row[6] is None else json.loads(row[6])
    return CommandRecord(
        request_id=row[0],
        action=row[1],
        payload_digest=row[2],
        recorded_at=parse_time(row[3]),
        state=row[4],
        reason=row[5],
        result=result if isinstance(result, dict) else None,
        updated_at=parse_time(row[7]),
    )


def _answer(row: Sequence[Any]) -> AnswerRecord:
    return AnswerRecord(
        request_id=row[0],
        occurrence_id=row[1],
        controller=row[2],
        answer_digest=row[3],
        decision=row[4],
        recorded_at=parse_time(row[5]),
        sent_at=_parse_optional(row[6]),
    )


def _parse_optional(value: str | None) -> datetime | None:
    return None if value is None else parse_time(value)


def _time_or_none(value: datetime | None) -> str | None:
    return None if value is None else format_time(value)
