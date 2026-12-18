"""The executor's record, ``<state>/executor.sqlite3``: its schema, migrations and rows (plan
R1a 5.3, 6.7, 7.4, 7.7, 8.6; D1, D8, D17).

SQLite in WAL mode with ``synchronous=FULL`` and numbered migrations (R1a = 1); a record
written by a newer release is refused before any write. Its tables:

- ``meta``: the executor installation's instance id, kept across restarts;
- ``commands``: every host command by its id, with the envelope as received and the receipt it
  was answered with, so a copy of a command is answered from its record and acts on nothing;
- ``records``: the append-only evidence stream ``GET /x1/state`` serves (commands, dispatches,
  tools, freezes, terminations, time-bound events), each with the executor's epoch, its
  wall-clock and boot-clock times and, where a bound existed, [L, U] on the host's clock (D29);
- ``dispatches``: each dispatch the host opened tools for, with its state and document, its
  tokens as digests only, written before the executor acts on it (intent before effect);
- ``tools``: the persistent evidence record of every tool command, written before it runs,
  then completed with its process facts, its end and its reaping (section 7.7).

Migration 2 is R2's, complete in its first phase (plan R2 sections 6.2 to 6.6, 7.2, 7.3; D18,
D19):

- ``capabilities``: each dispatch's worker capability, as its SHA-256 only (none for a task
  delegated with ``--no-worker-reports``), its state (``open``, ``closing``, ``closed``) and,
  in its document, its counters and final report sequences;
- ``anchors``: each command process the exec service started, by boot id, pid and start time,
  with the task and dispatch it serves (speaker attribution, section 6.4);
- ``outbox``: every worker event received, in one global ``executor_seq`` never reused, with
  its class and reserve part, until the host service has ingested it;
- ``replies``: each reply delivered, bound at its first durable record to the engagement, task,
  question, reply id and body digest and size, with the store incarnation and epoch then; its
  body is kept until the helper acknowledged it;
- ``reservations``: the control reserves granted to the host service (D18), by reservation id.

Migration 3 is R3's, complete in its first phase (plan R3 sections 6.2, 6.4, 6.7 and 11.2):

- ``turns``: each turn of an interactive process, task turns and your own, by the launcher's
  turn id, with its capability window's state (every task turn has a window, and your turns
  none) and, in its document, the window's counters and final report sequences and the turn's
  cgroup;
- ``tools.turn_id`` and ``anchors.turn_id``: the turn a tool command or a process served, none
  for R1a's and R2's rows, each indexed for a turn's lookups (its Stop);
- ``process_capabilities``: an interactive process's worker credential, as its SHA-256 only,
  beside R2's per-dispatch ``capabilities``; one executor dispatch serves one process;
- ``tool_stops``: each Stop of a turn's tools or of the process's whole tool group, by the link
  command that ordered it, its intent recorded before the signal so that it is resumed after a
  crash;
- ``enrolled_servers``: each server a turn started, ended with the delegated turn that used it.

Nothing here holds a command line, an environment, output or a token: only ids, digests,
sizes, process facts, states and times, and the worker events and reply bodies R2 relays.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from orbital_core.bridges.models.time_bound import BoundedInstant
from orbital_core.bridges.models.utils import (
    canonical_json,
    decode_canonical_json,
    format_time,
    parse_time,
    utc_now,
)


class ExecutorStoreError(Exception):
    """The record cannot be opened or written; the executor acts on nothing."""


class ExecutorStoreVersionError(ExecutorStoreError):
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
        tool_id TEXT,
        executor_epoch TEXT NOT NULL,
        at TEXT NOT NULL,
        boot_ns INTEGER NOT NULL,
        lower_ns INTEGER,
        upper_ns INTEGER,
        detail TEXT NOT NULL
    )""",
    "CREATE INDEX records_by_dispatch ON records (dispatch_id, sequence)",
    """CREATE TABLE dispatches (
        dispatch_id TEXT PRIMARY KEY,
        state TEXT NOT NULL,
        exec_token_sha256 TEXT NOT NULL UNIQUE,
        control_token_sha256 TEXT NOT NULL UNIQUE,
        document TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        changed INTEGER NOT NULL
    )""",
    "CREATE INDEX dispatches_by_state ON dispatches (state, changed)",
    """CREATE TABLE tools (
        tool_id TEXT PRIMARY KEY,
        dispatch_id TEXT NOT NULL REFERENCES dispatches (dispatch_id),
        ordinal INTEGER NOT NULL,
        state TEXT NOT NULL,
        document TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (dispatch_id, ordinal)
    )""",
    "CREATE INDEX tools_by_state ON tools (state)",
)
MIGRATION_2: Sequence[str] = (
    """CREATE TABLE capabilities (
        dispatch_id TEXT PRIMARY KEY REFERENCES dispatches (dispatch_id),
        task_id TEXT NOT NULL,
        token_sha256 TEXT UNIQUE,
        state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX capabilities_by_task ON capabilities (task_id)",
    """CREATE TABLE anchors (
        boot_id TEXT NOT NULL,
        pid INTEGER NOT NULL CHECK (pid >= 1),
        start_time INTEGER NOT NULL CHECK (start_time >= 0),
        task_id TEXT NOT NULL,
        dispatch_id TEXT NOT NULL REFERENCES dispatches (dispatch_id),
        tool_id TEXT REFERENCES tools (tool_id),
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (boot_id, pid, start_time)
    )""",
    "CREATE INDEX anchors_by_dispatch ON anchors (dispatch_id)",
    """CREATE TABLE outbox (
        executor_seq INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT NOT NULL UNIQUE,
        task_id TEXT NOT NULL,
        dispatch_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        class TEXT NOT NULL CHECK (class IN ('control', 'progress')),
        part TEXT CHECK (
            part IS NULL
            OR part IN ('questions', 'replies', 'blockers', 'handoffs', 'statements', 'system')
        ),
        content_sha256 TEXT NOT NULL,
        logical_bytes INTEGER NOT NULL CHECK (logical_bytes >= 0),
        received_at TEXT NOT NULL,
        ingested INTEGER NOT NULL DEFAULT 0 CHECK (ingested IN (0, 1)),
        document TEXT NOT NULL
    )""",
    "CREATE INDEX outbox_by_class ON outbox (class, executor_seq)",
    "CREATE INDEX outbox_by_task ON outbox (task_id, class, executor_seq)",
    "CREATE INDEX outbox_pending ON outbox (ingested, class)",
    """CREATE TABLE replies (
        reply_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        question_event_id TEXT NOT NULL,
        body_sha256 TEXT NOT NULL,
        body_bytes INTEGER NOT NULL CHECK (body_bytes >= 0),
        store_incarnation TEXT NOT NULL,
        epoch TEXT NOT NULL,
        served_count INTEGER NOT NULL DEFAULT 0 CHECK (served_count >= 0),
        acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1)),
        stored_at TEXT NOT NULL,
        body BLOB,
        document TEXT NOT NULL,
        UNIQUE (task_id, question_event_id)
    )""",
    """CREATE TABLE reservations (
        reservation_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        dispatch_attempt TEXT NOT NULL,
        authority_epoch TEXT NOT NULL,
        bytes INTEGER NOT NULL CHECK (bytes >= 0),
        state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX reservations_by_state ON reservations (state)",
)
MIGRATION_3: Sequence[str] = (
    """CREATE TABLE turns (
        turn_id TEXT PRIMARY KEY,
        dispatch_id TEXT NOT NULL REFERENCES dispatches (dispatch_id),
        kind TEXT NOT NULL CHECK (kind IN ('task', 'operator')),
        task_id TEXT,
        host_dispatch_id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('open', 'ended')),
        window_state TEXT CHECK (window_state IN ('open', 'closing', 'closed')),
        started_at TEXT NOT NULL,
        ended_at TEXT,
        acknowledged_at TEXT,
        document TEXT NOT NULL,
        CHECK ((kind = 'task') = (task_id IS NOT NULL)),
        CHECK ((kind = 'task') = (window_state IS NOT NULL))
    )""",
    "CREATE INDEX turns_by_dispatch ON turns (dispatch_id, state)",
    "ALTER TABLE tools ADD COLUMN turn_id TEXT REFERENCES turns (turn_id)",
    "ALTER TABLE anchors ADD COLUMN turn_id TEXT REFERENCES turns (turn_id)",
    "CREATE INDEX tools_by_turn ON tools (turn_id) WHERE turn_id IS NOT NULL",
    "CREATE INDEX anchors_by_turn ON anchors (turn_id) WHERE turn_id IS NOT NULL",
    """CREATE TABLE process_capabilities (
        dispatch_id TEXT PRIMARY KEY REFERENCES dispatches (dispatch_id),
        token_sha256 TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL CHECK (state IN ('open', 'closed')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE TABLE tool_stops (
        stop_id TEXT PRIMARY KEY,
        command_id TEXT NOT NULL UNIQUE,
        dispatch_id TEXT NOT NULL REFERENCES dispatches (dispatch_id),
        turn_id TEXT REFERENCES turns (turn_id),
        state TEXT NOT NULL CHECK (
            state IN (
                'accepted', 'signal_delivered', 'exit_confirmed', 'exit_unknown',
                'application_unknown'
            )
        ),
        intent_at TEXT NOT NULL,
        signal_at TEXT,
        exit_at TEXT,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX tool_stops_by_state ON tool_stops (state)",
    """CREATE TABLE enrolled_servers (
        server_id TEXT PRIMARY KEY,
        dispatch_id TEXT NOT NULL REFERENCES dispatches (dispatch_id),
        turn_id TEXT NOT NULL REFERENCES turns (turn_id),
        state TEXT NOT NULL CHECK (state IN ('running', 'ending', 'exited', 'exit_unknown')),
        started_at TEXT NOT NULL,
        ended_at TEXT,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX enrolled_servers_by_dispatch ON enrolled_servers (dispatch_id, state)",
)
MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1, 2: MIGRATION_2, 3: MIGRATION_3}
LATEST_VERSION = max(MIGRATIONS)


def migrate(connection: sqlite3.Connection, release: str) -> int:
    """Bring the record to :data:`LATEST_VERSION`; refuse a newer one before any write.
    Returns the version found."""
    found = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if found > LATEST_VERSION:
        raise ExecutorStoreVersionError(
            f"the executor's record has schema version {found}, newer than this release knows "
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


def to_text(document: Mapping[str, Any]) -> str:
    """A stored document's text (canonical JSON)."""
    return canonical_json(document).decode("utf-8")


def from_text(text: str) -> dict[str, Any]:
    """A stored document."""
    return decode_canonical_json(text.encode("utf-8"), "a stored document")


@dataclass(frozen=True, slots=True)
class CommandRow:
    """A host command as the executor recorded it, with its receipt."""

    command_id: str
    sequence: int
    epoch: str
    kind: str
    received_at: datetime
    envelope: dict[str, Any]
    state: str
    receipt: dict[str, Any]
    updated_at: datetime

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> CommandRow:
        return cls(
            command_id=str(row[0]),
            sequence=int(row[1]),
            epoch=str(row[2]),
            kind=str(row[3]),
            received_at=parse_time(str(row[4])),
            envelope=from_text(str(row[5])),
            state=str(row[6]),
            receipt=from_text(str(row[7])),
            updated_at=parse_time(str(row[8])),
        )


@dataclass(frozen=True, slots=True)
class RecordRow:
    """One entry of the executor's evidence stream."""

    sequence: int
    kind: str
    dispatch_id: str | None
    tool_id: str | None
    executor_epoch: str
    at: datetime
    boot_ns: int
    bound: BoundedInstant | None
    detail: dict[str, Any]

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> RecordRow:
        bound = (
            None if row[7] is None or row[8] is None else BoundedInstant(int(row[7]), int(row[8]))
        )
        return cls(
            sequence=int(row[0]),
            kind=str(row[1]),
            dispatch_id=None if row[2] is None else str(row[2]),
            tool_id=None if row[3] is None else str(row[3]),
            executor_epoch=str(row[4]),
            at=parse_time(str(row[5])),
            boot_ns=int(row[6]),
            bound=bound,
            detail=from_text(str(row[9])),
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form for ``GET /x1/state``."""
        return {
            "sequence": self.sequence,
            "kind": self.kind,
            "dispatch_id": self.dispatch_id,
            "tool_id": self.tool_id,
            "executor_epoch": self.executor_epoch,
            "at": format_time(self.at),
            "boot_ns": self.boot_ns,
            "bound": None if self.bound is None else self.bound.to_dict(),
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class DispatchRow:
    """A dispatch the host opened tools for, as the executor recorded it."""

    dispatch_id: str
    state: str
    exec_token_sha256: str
    control_token_sha256: str
    document: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> DispatchRow:
        return cls(
            dispatch_id=str(row[0]),
            state=str(row[1]),
            exec_token_sha256=str(row[2]),
            control_token_sha256=str(row[3]),
            document=from_text(str(row[4])),
            created_at=parse_time(str(row[5])),
            updated_at=parse_time(str(row[6])),
        )


@dataclass(frozen=True, slots=True)
class ToolRow:
    """One tool command's evidence record."""

    tool_id: str
    dispatch_id: str
    ordinal: int
    state: str
    document: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: tuple[Any, ...]) -> ToolRow:
        return cls(
            tool_id=str(row[0]),
            dispatch_id=str(row[1]),
            ordinal=int(row[2]),
            state=str(row[3]),
            document=from_text(str(row[4])),
            created_at=parse_time(str(row[5])),
            updated_at=parse_time(str(row[6])),
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "tool_id": self.tool_id,
            "ordinal": self.ordinal,
            "state": self.state,
            **self.document,
            "created_at": format_time(self.created_at),
            "updated_at": format_time(self.updated_at),
        }


COMMAND_COLUMNS = (
    "command_id, sequence, epoch, kind, received_at, envelope, state, receipt, updated_at"
)
RECORD_COLUMNS = (
    "sequence, kind, dispatch_id, tool_id, executor_epoch, at, boot_ns, lower_ns, upper_ns, detail"
)
DISPATCH_COLUMNS = (
    "dispatch_id, state, exec_token_sha256, control_token_sha256, document, created_at, updated_at"
)
TOOL_COLUMNS = "tool_id, dispatch_id, ordinal, state, document, created_at, updated_at"
