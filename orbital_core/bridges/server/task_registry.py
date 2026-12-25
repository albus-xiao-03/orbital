"""The executor's registry of host commands, dispatches and tool commands: typed access to its
record, ``<state>/executor.sqlite3`` (plan R1a 7.4, 7.7, 8.6; schema in
:mod:`orbital_core.bridges.server.executor_store_schema`).

R1's in-memory registry of tasks moved to the host with ``/v1/`` (section 2.2): here each
dispatch's tools are registered before they run, so the record shows every command the
executor started, whatever happens to the process afterwards.

R3 (section 6.2) records an interactive Claude Code process's dispatch in the same table,
under states of its own (:data:`PROCESS_STATES`). The task accessors never return such a
dispatch, so no R1a or R2 path sees one: :meth:`TaskRegistry.process_dispatch` and
:meth:`TaskRegistry.process_dispatches` read them, and :meth:`TaskRegistry.token_in_use` counts
every dispatch, so a task and a process never share a token. R3 also gives typed access to the
executor's tables of migration 3: each turn of an interactive process, the turn of each tool
command and anchor, each Stop of a turn's tools, and each server a turn enrolled. Its
``process_capabilities`` are the capability registry's.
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

from orbital_core.bridges.models.executor_command import (
    ExecutorProcess,
    ExecutorProcessState,
    OpenProcess,
)
from orbital_core.bridges.models.time_bound import BoundedInstant
from orbital_core.bridges.models.utils import format_time, new_id, parse_time, utc_now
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
    from_text,
    migrate,
    to_text,
)

# Section 8.6, disk pressure: how often a store's ``probe`` writes at most.
PROBE_SECONDS = 5.0

# R3 (section 6.2): an interactive process's dispatch, in the dispatches table under states no
# task path reads.
PROCESS_OPEN = "process_open"
PROCESS_CLOSED = "process_closed"
PROCESS_LOST = "process_lost"
PROCESS_STATES: dict[str, ExecutorProcessState] = {
    PROCESS_OPEN: ExecutorProcessState.OPEN,
    PROCESS_CLOSED: ExecutorProcessState.CLOSED,
    PROCESS_LOST: ExecutorProcessState.LOST,
}
"""Each stored state of a process dispatch, with the state its record states."""

_PROCESS_NAMES = tuple(PROCESS_STATES)

# Migration 3's executor tables (R3 sections 6.2, 6.4 and 6.7), as their rows are read.
TURN_COLUMNS = (
    "turn_id, dispatch_id, kind, task_id, host_dispatch_id, state, window_state, started_at, "
    "ended_at, acknowledged_at, document"
)
TOOL_STOP_COLUMNS = (
    "stop_id, command_id, dispatch_id, turn_id, state, intent_at, signal_at, exit_at, document"
)
ENROLLED_SERVER_COLUMNS = "server_id, dispatch_id, turn_id, state, started_at, ended_at, document"
ANCHOR_COLUMNS = "boot_id, pid, start_time, task_id, dispatch_id, tool_id, recorded_at, turn_id"


def process_record(row: DispatchRow) -> ExecutorProcess:
    """The executor's record of a process dispatch's row (R3 section 6.2), as
    ``GET /x1/processes`` and a process command's receipt state it: the dispatch and its
    session, its state and its times, and no digest."""
    return ExecutorProcess(
        row.dispatch_id,
        str(row.document["session_id"]),
        PROCESS_STATES[row.state],
        row.created_at,
        row.updated_at,
    )


def process_fields(row: DispatchRow) -> OpenProcess:
    """The ``open_process`` payload a process dispatch's row was opened with, to compare a
    copy with."""
    return OpenProcess(
        dispatch_id=row.dispatch_id,
        session_id=str(row.document["session_id"]),
        exec_token_sha256=row.exec_token_sha256,
        control_token_sha256=row.control_token_sha256,
    )


def _placeholders(values: Sequence[Any]) -> str:
    return ", ".join("?" for _ in values)


def _time_or_none(value: object) -> datetime | None:
    return None if value is None else parse_time(str(value))


def _text_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def _format_or_none(moment: datetime | None) -> str | None:
    return None if moment is None else format_time(moment)


@dataclass(frozen=True, slots=True)
class TurnRow:
    """A turn of an interactive process's dispatch (migration 3): a task's (``kind``
    ``task``, with its task and its capability window's state) or your own (``operator``,
    with neither), with the host's dispatch of the turn."""

    turn_id: str
    dispatch_id: str
    kind: str
    task_id: str | None
    host_dispatch_id: str
    state: str
    window_state: str | None
    started_at: datetime
    ended_at: datetime | None
    acknowledged_at: datetime | None
    document: dict[str, Any]

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> TurnRow:
        return cls(
            turn_id=str(row[0]),
            dispatch_id=str(row[1]),
            kind=str(row[2]),
            task_id=_text_or_none(row[3]),
            host_dispatch_id=str(row[4]),
            state=str(row[5]),
            window_state=_text_or_none(row[6]),
            started_at=parse_time(str(row[7])),
            ended_at=_time_or_none(row[8]),
            acknowledged_at=_time_or_none(row[9]),
            document=from_text(str(row[10])),
        )


@dataclass(frozen=True, slots=True)
class ToolStopRow:
    """One Stop of a turn's tools, or of the process's whole tool group (no turn), by the
    link command that ordered it (migration 3). Its intent is recorded before the signal, so
    a Stop a crash interrupted is resumed."""

    stop_id: str
    command_id: str
    dispatch_id: str
    turn_id: str | None
    state: str
    intent_at: datetime
    signal_at: datetime | None
    exit_at: datetime | None
    document: dict[str, Any]

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> ToolStopRow:
        return cls(
            stop_id=str(row[0]),
            command_id=str(row[1]),
            dispatch_id=str(row[2]),
            turn_id=_text_or_none(row[3]),
            state=str(row[4]),
            intent_at=parse_time(str(row[5])),
            signal_at=_time_or_none(row[6]),
            exit_at=_time_or_none(row[7]),
            document=from_text(str(row[8])),
        )


@dataclass(frozen=True, slots=True)
class EnrolledServerRow:
    """A server a turn started (migration 3), ended with the delegated turn that used it."""

    server_id: str
    dispatch_id: str
    turn_id: str
    state: str
    started_at: datetime
    ended_at: datetime | None
    document: dict[str, Any]

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> EnrolledServerRow:
        return cls(
            server_id=str(row[0]),
            dispatch_id=str(row[1]),
            turn_id=str(row[2]),
            state=str(row[3]),
            started_at=parse_time(str(row[4])),
            ended_at=_time_or_none(row[5]),
            document=from_text(str(row[6])),
        )


@dataclass(frozen=True, slots=True)
class AnchorRow:
    """A command's process as R2's speaker attribution anchored it (``anchors``), with the
    turn migration 3 adds: ``None`` for R1a's and R2's dispatches, and until it is set."""

    boot_id: str
    pid: int
    start_time: int
    task_id: str
    dispatch_id: str
    tool_id: str | None
    recorded_at: datetime
    turn_id: str | None

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> AnchorRow:
        return cls(
            boot_id=str(row[0]),
            pid=int(row[1]),
            start_time=int(row[2]),
            task_id=str(row[3]),
            dispatch_id=str(row[4]),
            tool_id=_text_or_none(row[5]),
            recorded_at=parse_time(str(row[6])),
            turn_id=_text_or_none(row[7]),
        )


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
    # A task's only: an interactive process's dispatch (R3) has the process accessors.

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
        """Task dispatches, most recently changed first; only those in *states* when given."""
        return self._dispatch_rows(states, limit, process=False)

    # --- interactive processes' dispatches (R3 section 6.2) ------------------------------------

    def process_dispatch(self, dispatch_id: str) -> DispatchRow | None:
        """An interactive process's dispatch by its id; never a task's."""
        return self._dispatch_where("dispatch_id = ?", dispatch_id, process=True)

    def process_dispatches(
        self, *, states: Sequence[str] = (), limit: int = 500
    ) -> list[DispatchRow]:
        """Interactive processes' dispatches, most recently changed first; only those in
        *states* (of :data:`PROCESS_STATES`) when given."""
        return self._dispatch_rows(states, limit, process=True)

    def insert_process_dispatch(
        self, opened: OpenProcess, *, command_id: str, at: datetime
    ) -> None:
        """``open_process``'s row, :data:`PROCESS_OPEN`: the two tokens' digests in their
        columns, where :meth:`token_in_use` counts them, and in its document the dispatch,
        the session and the command that opened it."""
        self.insert_dispatch(
            opened.dispatch_id,
            PROCESS_OPEN,
            exec_token_sha256=opened.exec_token_sha256,
            control_token_sha256=opened.control_token_sha256,
            document={
                "dispatch_id": opened.dispatch_id,
                "session_id": opened.session_id,
                "opened_by": command_id,
            },
            at=at,
        )

    def set_process_state(self, row: DispatchRow, state: str, at: datetime, **facts: str) -> None:
        """Move a process dispatch's row to *state*, one of :data:`PROCESS_STATES`; its
        document keeps what it had and gains *facts*. A task's row is refused, and so is a fact
        the document already holds."""
        if row.state not in PROCESS_STATES or state not in PROCESS_STATES:
            raise ValueError(f"dispatch {row.dispatch_id} is not an interactive process's")
        held = sorted(facts.keys() & row.document.keys())
        if held:
            raise ValueError(f"dispatch {row.dispatch_id}'s document already holds {held}")
        self.update_dispatch(row.dispatch_id, state, {**row.document, **facts}, at)

    # --- tools -----------------------------------------------------------------------------------

    def insert_tool(
        self,
        tool_id: str,
        dispatch_id: str,
        state: str,
        document: Mapping[str, Any],
        at: datetime,
        *,
        turn_id: str | None = None,
    ) -> int:
        """Register a tool command before it runs; returns its ordinal in the dispatch. An
        interactive process's command names the turn it serves (R3, *turn_id*); R1a's and
        R2's name none."""
        with self.transaction():
            row = self._query_one(
                "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM tools WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            ordinal = 1 if row is None else int(row[0])
            self._execute(
                "INSERT INTO tools (tool_id, dispatch_id, ordinal, state, document, created_at, "
                "updated_at, turn_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    tool_id,
                    dispatch_id,
                    ordinal,
                    state,
                    to_text(document),
                    format_time(at),
                    format_time(at),
                    turn_id,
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

    def turn_tools(self, turn_id: str) -> list[ToolRow]:
        """A turn's tool commands (migration 3), in the order they were registered."""
        sql = f"SELECT {TOOL_COLUMNS} FROM tools WHERE turn_id = ?"  # noqa: S608 - fixed columns
        rows = self._query(sql + " ORDER BY ordinal", (turn_id,))
        return [ToolRow.from_row(row) for row in rows]

    # --- turns (R3 section 6.2, migration 3) ---------------------------------------------------

    def insert_turn(self, turn: TurnRow) -> None:
        """Record a turn as it starts. A task's names its task and its window's state, your own
        neither; the table's checks refuse anything else."""
        self._execute(
            "INSERT INTO turns (turn_id, dispatch_id, kind, task_id, host_dispatch_id, state, "
            "window_state, started_at, ended_at, acknowledged_at, document) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                turn.turn_id,
                turn.dispatch_id,
                turn.kind,
                turn.task_id,
                turn.host_dispatch_id,
                turn.state,
                turn.window_state,
                format_time(turn.started_at),
                _format_or_none(turn.ended_at),
                _format_or_none(turn.acknowledged_at),
                to_text(turn.document),
            ),
        )

    def update_turn(self, turn: TurnRow) -> None:
        """Write a turn's state, its window's state, its end, its acknowledgement and its
        document."""
        self._execute(
            "UPDATE turns SET state = ?, window_state = ?, ended_at = ?, acknowledged_at = ?, "
            "document = ? WHERE turn_id = ?",
            (
                turn.state,
                turn.window_state,
                _format_or_none(turn.ended_at),
                _format_or_none(turn.acknowledged_at),
                to_text(turn.document),
                turn.turn_id,
            ),
        )

    def turn(self, turn_id: str) -> TurnRow | None:
        found = self._turns(["turn_id = ?"], [turn_id])
        return found[0] if found else None

    def turns(self, dispatch_id: str, *, states: Sequence[str] = ()) -> list[TurnRow]:
        """A dispatch's turns, in the order they were recorded; only those in *states* when
        given."""
        clauses, parameters = ["dispatch_id = ?"], [dispatch_id]
        if states:
            clauses.append("state IN (" + _placeholders(states) + ")")
            parameters.extend(states)
        return self._turns(clauses, parameters)

    def turns_in(self, states: Sequence[str]) -> list[TurnRow]:
        """Every turn in one of *states*, in the order they were recorded (at start: those an
        earlier incarnation left open)."""
        if not states:
            return []
        return self._turns(["state IN (" + _placeholders(states) + ")"], list(states))

    def _turns(self, clauses: Sequence[str], parameters: Sequence[Any]) -> list[TurnRow]:
        sql = f"SELECT {TURN_COLUMNS} FROM turns WHERE "  # noqa: S608 - fixed clauses
        rows = self._query(sql + " AND ".join(clauses) + " ORDER BY rowid", tuple(parameters))
        return [TurnRow.from_row(row) for row in rows]

    # --- tool stops (R3 section 6.7, migration 3) ----------------------------------------------

    def insert_tool_stop(self, stop: ToolStopRow) -> None:
        """Record a Stop's intent, before its signal is sent."""
        self._execute(
            "INSERT INTO tool_stops (stop_id, command_id, dispatch_id, turn_id, state, "
            "intent_at, signal_at, exit_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stop.stop_id,
                stop.command_id,
                stop.dispatch_id,
                stop.turn_id,
                stop.state,
                format_time(stop.intent_at),
                _format_or_none(stop.signal_at),
                _format_or_none(stop.exit_at),
                to_text(stop.document),
            ),
        )

    def update_tool_stop(self, stop: ToolStopRow) -> None:
        """Write a Stop's state, its signal's and its exit's times and its document."""
        self._execute(
            "UPDATE tool_stops SET state = ?, signal_at = ?, exit_at = ?, document = ? "
            "WHERE stop_id = ?",
            (
                stop.state,
                _format_or_none(stop.signal_at),
                _format_or_none(stop.exit_at),
                to_text(stop.document),
                stop.stop_id,
            ),
        )

    def tool_stop(self, stop_id: str) -> ToolStopRow | None:
        found = self._tool_stops(["stop_id = ?"], [stop_id])
        return found[0] if found else None

    def tool_stop_by_command(self, command_id: str) -> ToolStopRow | None:
        """The Stop a link command ordered (each orders at most one)."""
        found = self._tool_stops(["command_id = ?"], [command_id])
        return found[0] if found else None

    def tool_stops_in(self, states: Sequence[str]) -> list[ToolStopRow]:
        """Every Stop in one of *states*, in the order they were recorded (at start: those a
        crash interrupted)."""
        if not states:
            return []
        return self._tool_stops(["state IN (" + _placeholders(states) + ")"], list(states))

    def _tool_stops(self, clauses: Sequence[str], parameters: Sequence[Any]) -> list[ToolStopRow]:
        sql = f"SELECT {TOOL_STOP_COLUMNS} FROM tool_stops WHERE "  # noqa: S608 - fixed clauses
        rows = self._query(sql + " AND ".join(clauses) + " ORDER BY rowid", tuple(parameters))
        return [ToolStopRow.from_row(row) for row in rows]

    # --- enrolled servers (R3 section 6.4, migration 3) ----------------------------------------

    def insert_enrolled_server(self, server: EnrolledServerRow) -> None:
        """Record a server a turn started."""
        self._execute(
            "INSERT INTO enrolled_servers (server_id, dispatch_id, turn_id, state, started_at, "
            "ended_at, document) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                server.server_id,
                server.dispatch_id,
                server.turn_id,
                server.state,
                format_time(server.started_at),
                _format_or_none(server.ended_at),
                to_text(server.document),
            ),
        )

    def update_enrolled_server(self, server: EnrolledServerRow) -> None:
        """Write a server's state, its end and its document."""
        self._execute(
            "UPDATE enrolled_servers SET state = ?, ended_at = ?, document = ? WHERE server_id = ?",
            (
                server.state,
                _format_or_none(server.ended_at),
                to_text(server.document),
                server.server_id,
            ),
        )

    def enrolled_server(self, server_id: str) -> EnrolledServerRow | None:
        found = self._enrolled_servers(["server_id = ?"], [server_id])
        return found[0] if found else None

    def enrolled_servers(
        self, dispatch_id: str, *, states: Sequence[str] = ()
    ) -> list[EnrolledServerRow]:
        """A dispatch's servers, in the order they were recorded; only those in *states* when
        given."""
        clauses, parameters = ["dispatch_id = ?"], [dispatch_id]
        if states:
            clauses.append("state IN (" + _placeholders(states) + ")")
            parameters.extend(states)
        return self._enrolled_servers(clauses, parameters)

    def _enrolled_servers(
        self, clauses: Sequence[str], parameters: Sequence[Any]
    ) -> list[EnrolledServerRow]:
        sql = f"SELECT {ENROLLED_SERVER_COLUMNS} FROM enrolled_servers WHERE "  # noqa: S608
        rows = self._query(sql + " AND ".join(clauses) + " ORDER BY rowid", tuple(parameters))
        return [EnrolledServerRow.from_row(row) for row in rows]

    # --- anchors' turns (R3 section 6.2, migration 3) ------------------------------------------

    def set_anchor_turn(self, boot_id: str, pid: int, start_time: int, turn_id: str) -> bool:
        """Name the turn an anchored process serves; ``False`` when no anchor has that key
        (its write may have failed: attribution never depends on it)."""
        cursor = self._execute(
            "UPDATE anchors SET turn_id = ? WHERE boot_id = ? AND pid = ? AND start_time = ?",
            (turn_id, boot_id, pid, start_time),
        )
        return cursor.rowcount == 1

    def turn_anchors(self, turn_id: str) -> list[AnchorRow]:
        """A turn's anchored processes, in the order they were anchored."""
        sql = f"SELECT {ANCHOR_COLUMNS} FROM anchors WHERE turn_id = ?"  # noqa: S608 - fixed
        rows = self._query(sql + " ORDER BY rowid", (turn_id,))
        return [AnchorRow.from_row(row) for row in rows]

    # --- internals -------------------------------------------------------------------------

    def _dispatch_where(
        self, clause: str, value: str, *, process: bool = False
    ) -> DispatchRow | None:
        """The dispatch *clause* names: a task's, or with *process* an interactive
        process's."""
        membership = "IN" if process else "NOT IN"
        row = self._query_one(
            f"SELECT {DISPATCH_COLUMNS} FROM dispatches WHERE {clause} "  # noqa: S608 - fixed
            f"AND state {membership} (" + _placeholders(_PROCESS_NAMES) + ")",
            (value, *_PROCESS_NAMES),
        )
        return None if row is None else DispatchRow.from_row(row)

    def _dispatch_rows(
        self, states: Sequence[str], limit: int, *, process: bool
    ) -> list[DispatchRow]:
        """Dispatches, most recently changed first: tasks', or with *process* interactive
        processes'; only those in *states* when given."""
        membership = "IN" if process else "NOT IN"
        sql = f"SELECT {DISPATCH_COLUMNS} FROM dispatches WHERE state {membership} ("  # noqa: S608
        sql += _placeholders(_PROCESS_NAMES) + ")"
        parameters: list[Any] = list(_PROCESS_NAMES)
        if states:
            sql += " AND state IN (" + _placeholders(states) + ")"
            parameters.extend(states)
        sql += " ORDER BY changed DESC LIMIT ?"
        parameters.append(limit)
        return [DispatchRow.from_row(row) for row in self._query(sql, tuple(parameters))]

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
