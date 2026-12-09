"""The executor's registry of host commands, dispatches and tool commands: typed access to its
record, ``<state>/executor.sqlite3`` (plan R1a 7.4, 7.7, 8.6; schema in
:mod:`orbital_core.bridges.server.executor_store_schema`).

R1's in-memory registry of tasks moved to the host with ``/v1/`` (section 2.2): here each
dispatch's tools are registered before they run, so the record shows every command the
executor started, whatever happens to the process afterwards.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.time_bound import BoundedInstant
from orbital_core.bridges.models.utils import format_time, new_id, utc_now
from orbital_core.bridges.server.executor_store_schema import (
    COMMAND_COLUMNS,
    DISPATCH_COLUMNS,
    RECORD_COLUMNS,
    TOOL_COLUMNS,
    CommandRow,
    DispatchRow,
    ExecutorStoreError,
    RecordRow,
    ToolRow,
    migrate,
    to_text,
)

# Section 8.6, disk pressure: how often a store's ``probe`` writes at most.
PROBE_SECONDS = 5.0


class TaskRegistry:
    """The executor's record; open it with :meth:`open`. Thread-safe."""

    def __init__(self, connection: sqlite3.Connection, path: Path) -> None:
        self._connection = connection
        self.path = path
        self._lock = threading.RLock()
        self._depth = 0
        # Section 8.6, disk pressure: the last failed write (when, why) until one commits.
        self._unwritable: tuple[datetime, str] | None = None
        self._probed: float | None = None

    @classmethod
    def open(cls, path: Path, *, release: str) -> TaskRegistry:
        """Open (creating if needed) and migrate the record."""
        try:
            connection = sqlite3.connect(
                path, isolation_level=None, check_same_thread=False, timeout=5.0
            )
        except sqlite3.Error as exc:
            raise ExecutorStoreError(
                f"the executor's record {path} cannot be opened ({exc})"
            ) from None
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            migrate(connection, release)
        except sqlite3.Error as exc:
            connection.close()
            raise ExecutorStoreError(
                f"the executor's record {path} cannot be prepared ({exc})"
            ) from None
        except BaseException:
            connection.close()
            raise
        registry = cls(connection, path)
        try:
            with registry.transaction():
                if registry._meta("instance_id") is None:
                    registry._set_meta("instance_id", new_id())
        except BaseException:
            connection.close()
            raise
        return registry

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @property
    def instance_id(self) -> str:
        """The executor installation's id, kept across restarts."""
        value = self._meta("instance_id")
        if value is None:  # pragma: no cover - set when the record opens
            raise ExecutorStoreError("the executor's record has no instance id")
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
                raise ExecutorStoreError(
                    f"the executor's record cannot begin a write ({exc})"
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
                raise ExecutorStoreError(
                    f"the executor's record cannot be written ({exc})"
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
        """Whether the executor's record can be written, as its last write found it: ``writable``,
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
                with suppress(ExecutorStoreError), self.transaction():
                    self._set_meta("probed_at", format_time(utc_now()))
        return self.condition()

    def _failed(self, exc: sqlite3.Error) -> None:
        """A write failed: the store cannot be written until a write commits."""
        since = utc_now() if self._unwritable is None else self._unwritable[0]
        self._unwritable = (since, str(exc))

    # --- commands ----------------------------------------------------------------------------

    def command(self, command_id: str) -> CommandRow | None:
        row = self._query_one(
            f"SELECT {COMMAND_COLUMNS} FROM commands WHERE command_id = ?",  # noqa: S608 - fixed columns
            (command_id,),
        )
        return None if row is None else CommandRow.from_row(row)

    def insert_command(
        self, envelope: Mapping[str, Any], receipt: Mapping[str, Any], at: datetime
    ) -> None:
        """Record a command with its receipt; the envelope is the command as received."""
        self._execute(
            "INSERT INTO commands (command_id, sequence, epoch, kind, received_at, envelope, "
            "state, receipt, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(envelope["command_id"]),
                int(envelope["sequence"]),
                str(envelope["epoch"]),
                str(envelope["kind"]),
                format_time(at),
                to_text(envelope),
                str(receipt["state"]),
                to_text(receipt),
                format_time(at),
            ),
        )

    def last_sequence(self) -> int:
        """The highest command sequence received, in any epoch (0 for none)."""
        row = self._query_one("SELECT MAX(sequence) FROM commands", ())
        return 0 if row is None or row[0] is None else int(row[0])

    # --- the evidence stream -------------------------------------------------------------------

    def append(
        self,
        kind: str,
        *,
        executor_epoch: str,
        at: datetime,
        boot_ns: int,
        bound: BoundedInstant | None = None,
        dispatch_id: str | None = None,
        tool_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> int:
        """Append one entry; returns its sequence."""
        with self._lock:
            cursor = self._execute(
                "INSERT INTO records (kind, dispatch_id, tool_id, executor_epoch, at, boot_ns, "
                "lower_ns, upper_ns, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    dispatch_id,
                    tool_id,
                    executor_epoch,
                    format_time(at),
                    boot_ns,
                    None if bound is None else bound.lower_ns,
                    None if bound is None else bound.upper_ns,
                    to_text(dict(detail or {})),
                ),
            )
            sequence = cursor.lastrowid
        if sequence is None:  # pragma: no cover - sqlite always sets it for an INSERT
            raise ExecutorStoreError("the executor's record gave no sequence")
        return int(sequence)

    def records(
        self,
        *,
        after: int = 0,
        limit: int = 100,
        dispatch_id: str | None = None,
        kinds: Sequence[str] = (),
    ) -> list[RecordRow]:
        """Entries after sequence *after*, oldest first, filtered as given."""
        clauses = ["sequence > ?"]
        parameters: list[Any] = [after]
        if dispatch_id is not None:
            clauses.append("dispatch_id = ?")
            parameters.append(dispatch_id)
        if kinds:
            clauses.append("kind IN (" + ", ".join("?" for _ in kinds) + ")")
            parameters.extend(kinds)
        sql = (
            f"SELECT {RECORD_COLUMNS} FROM records WHERE "  # noqa: S608 - fixed clauses, values bound
            + " AND ".join(clauses)
            + " ORDER BY sequence LIMIT ?"
        )
        parameters.append(limit)
        return [RecordRow.from_row(row) for row in self._query(sql, tuple(parameters))]

    def last_record_sequence(self) -> int:
        row = self._query_one("SELECT MAX(sequence) FROM records", ())
        return 0 if row is None or row[0] is None else int(row[0])

    # --- dispatches ----------------------------------------------------------------------------

    def dispatch(self, dispatch_id: str) -> DispatchRow | None:
        return self._dispatch_where("dispatch_id = ?", dispatch_id)

    def dispatch_by_exec_token(self, digest: str) -> DispatchRow | None:
        return self._dispatch_where("exec_token_sha256 = ?", digest)

    def dispatch_by_control_token(self, digest: str) -> DispatchRow | None:
        return self._dispatch_where("control_token_sha256 = ?", digest)

    def token_in_use(self, exec_digest: str, control_digest: str) -> bool:
        """Whether either digest already names a dispatch (in either role)."""
        row = self._query_one(
            "SELECT COUNT(*) FROM dispatches WHERE exec_token_sha256 IN (?, ?) "
            "OR control_token_sha256 IN (?, ?)",
            (exec_digest, control_digest, exec_digest, control_digest),
        )
        return row is not None and int(row[0]) > 0

    def insert_dispatch(
        self,
        dispatch_id: str,
        state: str,
        *,
        exec_token_sha256: str,
        control_token_sha256: str,
        document: Mapping[str, Any],
        at: datetime,
    ) -> None:
        self._execute(
            "INSERT INTO dispatches (dispatch_id, state, exec_token_sha256, "
            "control_token_sha256, document, created_at, updated_at, changed) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                dispatch_id,
                state,
                exec_token_sha256,
                control_token_sha256,
                to_text(document),
                format_time(at),
                format_time(at),
                self._next_change(),
            ),
        )

    def update_dispatch(
        self, dispatch_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> None:
        self._execute(
            "UPDATE dispatches SET state = ?, document = ?, updated_at = ?, changed = ? "
            "WHERE dispatch_id = ?",
            (state, to_text(document), format_time(at), self._next_change(), dispatch_id),
        )

    def dispatches(self, *, states: Sequence[str] = (), limit: int = 500) -> list[DispatchRow]:
        """Dispatches, most recently changed first; only those in *states* when given."""
        sql = f"SELECT {DISPATCH_COLUMNS} FROM dispatches"  # noqa: S608 - fixed columns
        parameters: list[Any] = []
        if states:
            sql += " WHERE state IN (" + ", ".join("?" for _ in states) + ")"
            parameters.extend(states)
        sql += " ORDER BY changed DESC LIMIT ?"
        parameters.append(limit)
        return [DispatchRow.from_row(row) for row in self._query(sql, tuple(parameters))]

    # --- tools -----------------------------------------------------------------------------------

    def insert_tool(
        self, tool_id: str, dispatch_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> int:
        """Register a tool command before it runs; returns its ordinal in the dispatch."""
        with self.transaction():
            row = self._query_one(
                "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM tools WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            ordinal = 1 if row is None else int(row[0])
            self._execute(
                "INSERT INTO tools (tool_id, dispatch_id, ordinal, state, document, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    tool_id,
                    dispatch_id,
                    ordinal,
                    state,
                    to_text(document),
                    format_time(at),
                    format_time(at),
                ),
            )
        return ordinal

    def update_tool(
        self, tool_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> None:
        self._execute(
            "UPDATE tools SET state = ?, document = ?, updated_at = ? WHERE tool_id = ?",
            (state, to_text(document), format_time(at), tool_id),
        )

    def tool(self, tool_id: str) -> ToolRow | None:
        row = self._query_one(
            f"SELECT {TOOL_COLUMNS} FROM tools WHERE tool_id = ?",  # noqa: S608 - fixed columns
            (tool_id,),
        )
        return None if row is None else ToolRow.from_row(row)

    def tools(self, dispatch_id: str) -> list[ToolRow]:
        """A dispatch's tool commands, in the order they were registered."""
        rows = self._query(
            f"SELECT {TOOL_COLUMNS} FROM tools WHERE dispatch_id = ? ORDER BY ordinal",  # noqa: S608 - fixed columns
            (dispatch_id,),
        )
        return [ToolRow.from_row(row) for row in rows]

    def tools_in(self, states: Sequence[str]) -> list[ToolRow]:
        """Every tool command in one of *states* (at start: those an earlier incarnation left)."""
        if not states:
            return []
        rows = self._query(
            f"SELECT {TOOL_COLUMNS} FROM tools WHERE state IN ("  # noqa: S608 - placeholders only
            + ", ".join("?" for _ in states)
            + ") ORDER BY dispatch_id, ordinal",
            tuple(states),
        )
        return [ToolRow.from_row(row) for row in rows]

    # --- internals -------------------------------------------------------------------------

    def _dispatch_where(self, clause: str, value: str) -> DispatchRow | None:
        row = self._query_one(
            f"SELECT {DISPATCH_COLUMNS} FROM dispatches WHERE {clause}",  # noqa: S608 - fixed clause
            (value,),
        )
        return None if row is None else DispatchRow.from_row(row)

    def _next_change(self) -> int:
        row = self._query_one("SELECT COALESCE(MAX(changed), 0) + 1 FROM dispatches", ())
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
                raise ExecutorStoreError(f"the executor's record failed a write ({exc})") from None

    def _query(self, sql: str, parameters: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        with self._lock:
            try:
                return list(self._connection.execute(sql, parameters).fetchall())
            except sqlite3.Error as exc:
                raise ExecutorStoreError(f"the executor's record failed a read ({exc})") from None

    def _query_one(self, sql: str, parameters: tuple[Any, ...]) -> tuple[Any, ...] | None:
        rows = self._query(sql, parameters)
        return rows[0] if rows else None
