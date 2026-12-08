"""The authoritative store's schema and its numbered migrations (D1).

Migration 1 is R1a's whole schema; R2 and R3 add numbered migrations after it. A store whose
version is newer than this code knows is refused, so older code never writes a newer store
(section 8.6, rollback). Each record is kept as the JSON of its model (``document``), beside
the columns that identify it, order it or enforce a rule the store must keep on its own: one
open engagement, one live credential, one open transition and one open request per
engagement, one live dispatch per task, gap-free command sequences.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence

from orbital_core.bridges.models.utils import format_time, utc_now


class StoreVersionError(Exception):
    """The store was written by a newer release; this code refuses to open it."""


MIGRATION_1: Sequence[str] = (
    """CREATE TABLE store_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL,
        release TEXT NOT NULL
    )""",
    """CREATE TABLE epochs (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        epoch TEXT NOT NULL UNIQUE,
        host_instance_id TEXT NOT NULL UNIQUE,
        started_at TEXT NOT NULL,
        stopped_at TEXT
    )""",
    """CREATE TABLE engagements (
        engagement_id TEXT PRIMARY KEY,
        is_open INTEGER NOT NULL CHECK (is_open IN (0, 1)),
        created_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    "CREATE UNIQUE INDEX engagements_one_open ON engagements (is_open) WHERE is_open = 1",
    """CREATE TABLE credentials (
        credential_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL REFERENCES engagements (engagement_id),
        generation INTEGER NOT NULL CHECK (generation >= 1),
        secret TEXT NOT NULL,
        decision_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        revoked_at TEXT,
        UNIQUE (engagement_id, generation)
    )""",
    """CREATE UNIQUE INDEX credentials_one_live ON credentials (engagement_id)
        WHERE revoked_at IS NULL""",
    """CREATE TABLE sessions (
        session_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL REFERENCES engagements (engagement_id),
        state TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE TABLE transitions (
        transition_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL REFERENCES engagements (engagement_id),
        decision_id TEXT NOT NULL,
        request_id TEXT,
        is_open INTEGER NOT NULL CHECK (is_open IN (0, 1)),
        event TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    "CREATE UNIQUE INDEX transitions_one_open ON transitions (engagement_id) WHERE is_open = 1",
    """CREATE TABLE transition_events (
        transition_id TEXT NOT NULL REFERENCES transitions (transition_id),
        seq INTEGER NOT NULL CHECK (seq >= 1),
        event TEXT NOT NULL,
        at TEXT NOT NULL,
        detail TEXT NOT NULL,
        PRIMARY KEY (transition_id, seq)
    )""",
    """CREATE TABLE selections (
        engagement_id TEXT NOT NULL REFERENCES engagements (engagement_id),
        revision INTEGER NOT NULL CHECK (revision >= 1),
        session_id TEXT NOT NULL REFERENCES sessions (session_id),
        transition_id TEXT NOT NULL UNIQUE REFERENCES transitions (transition_id),
        committed_at TEXT NOT NULL,
        PRIMARY KEY (engagement_id, revision)
    )""",
    """CREATE TABLE requests (
        request_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL REFERENCES engagements (engagement_id),
        content_digest TEXT NOT NULL,
        state TEXT NOT NULL,
        is_open INTEGER NOT NULL CHECK (is_open IN (0, 1)),
        created_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    "CREATE UNIQUE INDEX requests_one_open ON requests (engagement_id) WHERE is_open = 1",
    """CREATE TABLE issued_documents (
        decision_id TEXT PRIMARY KEY,
        operation TEXT NOT NULL,
        epoch TEXT NOT NULL,
        request_id TEXT,
        transition_id TEXT UNIQUE,
        issued_at TEXT NOT NULL,
        document BLOB NOT NULL
    )""",
    """CREATE TABLE decisions (
        decision_id TEXT PRIMARY KEY,
        operation TEXT NOT NULL,
        verdict TEXT NOT NULL,
        engagement_id TEXT,
        request_id TEXT,
        transition_id TEXT,
        epoch TEXT NOT NULL,
        decided_by TEXT NOT NULL,
        decided_at TEXT NOT NULL,
        key_fingerprint TEXT NOT NULL,
        received_at TEXT NOT NULL,
        state TEXT NOT NULL,
        document BLOB NOT NULL,
        signature TEXT NOT NULL,
        response TEXT NOT NULL
    )""",
    "CREATE INDEX decisions_request ON decisions (request_id)",
    """CREATE TABLE tasks (
        task_id TEXT PRIMARY KEY,
        engagement_id TEXT,
        origin TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL,
        status TEXT NOT NULL,
        dispatch_state TEXT NOT NULL,
        accepted_at TEXT NOT NULL,
        settled_at TEXT,
        response_pruned INTEGER NOT NULL DEFAULT 0 CHECK (response_pruned IN (0, 1)),
        prompt TEXT,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX tasks_settled ON tasks (settled_at)",
    """CREATE TABLE attestation_uses (
        attestation_id TEXT PRIMARY KEY,
        codex_thread_id TEXT NOT NULL,
        content_digest TEXT NOT NULL,
        bound_kind TEXT NOT NULL,
        bound_id TEXT NOT NULL,
        session_id TEXT,
        selection_revision INTEGER,
        consumed_at TEXT NOT NULL,
        reported_at TEXT,
        UNIQUE (bound_kind, bound_id)
    )""",
    """CREATE TABLE dispatches (
        dispatch_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks (task_id),
        transition_id TEXT,
        session_id TEXT NOT NULL,
        deadline_at TEXT NOT NULL,
        state TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        closed_at TEXT,
        document TEXT NOT NULL
    )""",
    "CREATE UNIQUE INDEX dispatches_one_live ON dispatches (task_id) WHERE closed_at IS NULL",
    """CREATE TABLE holds (
        hold_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        is_open INTEGER NOT NULL CHECK (is_open IN (0, 1)),
        opened_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE TABLE drains (
        drain_id TEXT PRIMARY KEY,
        transition_id TEXT NOT NULL REFERENCES transitions (transition_id),
        session_id TEXT NOT NULL,
        state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE TABLE extensions (
        decision_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks (task_id),
        dispatch_id TEXT NOT NULL,
        outcome TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE TABLE links (
        link TEXT PRIMARY KEY CHECK (link IN ('launcher', 'executor', 'relay')),
        instance_id TEXT,
        epoch TEXT,
        last_sequence_sent INTEGER NOT NULL DEFAULT 0 CHECK (last_sequence_sent >= 0),
        last_record_sequence INTEGER NOT NULL DEFAULT 0 CHECK (last_record_sequence >= 0),
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE TABLE commands (
        command_id TEXT PRIMARY KEY,
        link TEXT NOT NULL REFERENCES links (link),
        sequence INTEGER NOT NULL CHECK (sequence >= 1),
        receiver_epoch TEXT NOT NULL,
        kind TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        answered_at TEXT,
        document TEXT NOT NULL,
        receipt TEXT,
        UNIQUE (link, sequence)
    )""",
    """CREATE TABLE notices (
        link TEXT NOT NULL REFERENCES links (link),
        record_instance TEXT NOT NULL,
        record_sequence INTEGER NOT NULL CHECK (record_sequence >= 1),
        kind TEXT NOT NULL,
        dispatch_id TEXT,
        transition_id TEXT,
        received_at TEXT NOT NULL,
        document TEXT NOT NULL,
        PRIMARY KEY (link, record_instance, record_sequence)
    )""",
    """CREATE TABLE retired_ids (
        retired_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        reason TEXT NOT NULL,
        retired_at TEXT NOT NULL
    )""",
    """CREATE TABLE timeline (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        kind TEXT NOT NULL,
        epoch TEXT,
        subject TEXT,
        detail TEXT NOT NULL
    )""",
)

MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1}
LATEST_VERSION = max(MIGRATIONS)


def schema_version(connection: sqlite3.Connection) -> int:
    """The store's schema version (``PRAGMA user_version``; 0 for a new, empty store)."""
    row = connection.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def migrate(
    connection: sqlite3.Connection,
    release: str,
    *,
    on_applied: Callable[[int], None] | None = None,
) -> int:
    """Bring the store to :data:`LATEST_VERSION`, one migration per transaction.

    *connection* must be in autocommit mode (``isolation_level=None``). Returns the version
    found before migrating; raises :class:`StoreVersionError` for a newer store, before any
    write.
    """
    found = schema_version(connection)
    if found > LATEST_VERSION:
        raise StoreVersionError(
            f"the store has schema version {found}, newer than this release knows "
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
        if on_applied is not None:
            on_applied(version)
    return found
