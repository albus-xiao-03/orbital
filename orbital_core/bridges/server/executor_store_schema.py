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

Nothing here holds a command line, an environment, output or a token: only ids, digests,
sizes, process facts, states and times.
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
MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1}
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
