"""The authoritative store's schema and its numbered migrations (D1).

Migration 1 is R1a's whole schema; R2 and R3 add numbered migrations after it. A store whose
version is newer than this code knows is refused, so older code never writes a newer store
(section 8.6, rollback). Each record is kept as the JSON of its model (``document``), beside
the columns that identify it, order it or enforce a rule the store must keep on its own: one
open engagement, one live credential, one open transition and one open request per
engagement, one live dispatch per task, gap-free command sequences.

Migration 2 is R2's, complete in its first phase (R2 section 10.2): skill registrations (one
active worker skill per engagement, one active path per agent), every task's events and their
stream (per-task sequences, unique event ids), questions and replies (one reply per question,
bound at its first acceptance, D19), the capacity ledger (one live reservation per task, D18),
refusal receipts (D14), the executor streams' cursors, and a task's follow-up and deferral.

Migration 3 is R3's, complete in its first phase (R3 section 11.2): the monitor's command
ledger (one row per request id, its state only moving forward, no payload bytes), a task's
binding to its terminal, task turns and your own turns, the operator dispatch while you hold
the writer role (one open per terminal), and usage readings with their counter segments.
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

MIGRATION_2: Sequence[str] = (
    # Skill registrations (R2 sections 7.1 and 8.1): models/skill_installation.py
    """CREATE TABLE skill_installations (
        registration_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL REFERENCES engagements (engagement_id),
        agent TEXT NOT NULL CHECK (agent IN ('codex', 'claude')),
        install_id TEXT NOT NULL,
        path TEXT NOT NULL,
        is_active INTEGER NOT NULL CHECK (is_active IN (0, 1)),
        registered_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX skill_installations_one_worker ON skill_installations (engagement_id)
        WHERE is_active = 1 AND agent = 'claude'""",
    """CREATE UNIQUE INDEX skill_installations_one_path ON skill_installations (agent, path)
        WHERE is_active = 1""",
    """CREATE UNIQUE INDEX skill_installations_one_install
        ON skill_installations (engagement_id, install_id) WHERE is_active = 1""",
    # A task's events (R2 sections 6.1 and 6.6): seq is the task's own, gap-free in commit
    # order, allocated from its stream's latest_seq; ingest_seq orders every event store-wide
    # (oldest first for reclamation); part is the control reserve's part an event is charged
    # to, none for progress and for late events; content_sha256 binds an event id to its first
    # content (event_id_conflict), across compaction.
    """CREATE TABLE events (
        ingest_seq INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT NOT NULL REFERENCES tasks (task_id),
        seq INTEGER NOT NULL CHECK (seq >= 1),
        event_id TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,
        class TEXT NOT NULL CHECK (class IN ('control', 'progress')),
        part TEXT CHECK (
            part IS NULL
            OR part IN ('questions', 'replies', 'blockers', 'handoffs', 'statements', 'system')
        ),
        executor_seq INTEGER CHECK (executor_seq >= 1),
        ingested_at TEXT NOT NULL,
        late INTEGER NOT NULL DEFAULT 0 CHECK (late IN (0, 1)),
        compacted INTEGER NOT NULL DEFAULT 0 CHECK (compacted IN (0, 1)),
        content_sha256 TEXT NOT NULL,
        logical_bytes INTEGER NOT NULL CHECK (logical_bytes >= 0),
        document TEXT NOT NULL,
        UNIQUE (task_id, seq)
    )""",
    "CREATE INDEX events_by_class ON events (task_id, class, seq)",
    "CREATE INDEX events_reclaimable ON events (class, compacted, ingest_seq)",
    # A task's event stream: its sequence, retention and reporting state; the document holds
    # the final report sequence, cut_off, refused_late, missing ranges, gaps, the incomplete
    # reason and the logical bytes used by part (section 6.2).
    """CREATE TABLE event_streams (
        task_id TEXT PRIMARY KEY REFERENCES tasks (task_id),
        engagement_id TEXT,
        latest_seq INTEGER NOT NULL DEFAULT 0 CHECK (latest_seq >= 0),
        earliest_retained_seq INTEGER NOT NULL DEFAULT 1 CHECK (earliest_retained_seq >= 1),
        reports_state TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    """CREATE INDEX event_streams_unfinished ON event_streams (engagement_id)
        WHERE reports_state = 'pending'""",
    # Questions (section 6.3): holds_share while it holds a question share of the control
    # reserve, from when it is asked until its reply is acknowledged or the task ends.
    """CREATE TABLE questions (
        event_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks (task_id),
        seq INTEGER NOT NULL CHECK (seq >= 1),
        state TEXT NOT NULL,
        holds_share INTEGER NOT NULL CHECK (holds_share IN (0, 1)),
        document TEXT NOT NULL
    )""",
    "CREATE INDEX questions_by_task ON questions (task_id, state)",
    # Replies (sections 6.3 and D19): bound at their first acceptance to the engagement, the
    # task, the question, the reply id and the body's digest and size, looked up by them first;
    # one per question (D9); level is the highest receipt level reached (levels only rise);
    # body is kept until compaction; the document holds the receipt.
    """CREATE TABLE replies (
        reply_id TEXT PRIMARY KEY,
        engagement_id TEXT NOT NULL,
        task_id TEXT NOT NULL REFERENCES tasks (task_id),
        question_event_id TEXT NOT NULL UNIQUE,
        event_id TEXT NOT NULL UNIQUE,
        body_sha256 TEXT NOT NULL,
        body_bytes INTEGER NOT NULL CHECK (body_bytes >= 0),
        level TEXT NOT NULL,
        accepted_at TEXT NOT NULL,
        body BLOB,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX replies_by_task ON replies (task_id, level)",
    # The capacity ledger (D18): a task's reservation is live from its intake until its stream
    # is final or it closes unused; bytes count toward the logical capacity while it is held.
    # grant_state is the executor's grant for it, reconciled by reservation id after a restart.
    # task_id references no record: an approved first task is taken in by its decision (R1a
    # event 1), and its reservation recorded then, before its record exists (event 2b).
    """CREATE TABLE capacity_reservations (
        reservation_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        engagement_id TEXT,
        is_live INTEGER NOT NULL CHECK (is_live IN (0, 1)),
        is_held INTEGER NOT NULL CHECK (is_held IN (0, 1)),
        bytes INTEGER NOT NULL CHECK (bytes >= 0),
        grant_state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        document TEXT NOT NULL,
        CHECK (is_live = 1 OR is_held = 0)
    )""",
    """CREATE UNIQUE INDEX capacity_reservations_one_live ON capacity_reservations (task_id)
        WHERE is_live = 1""",
    "CREATE INDEX capacity_reservations_held ON capacity_reservations (engagement_id, is_held)",
    "CREATE INDEX capacity_reservations_grants ON capacity_reservations (grant_state)",
    # Refusal receipts (D14): content-free, kept 24 hours.
    """CREATE TABLE refusal_receipts (
        task_id TEXT PRIMARY KEY,
        source TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL,
        code TEXT NOT NULL,
        refused_at TEXT NOT NULL
    )""",
    "CREATE INDEX refusal_receipts_by_time ON refusal_receipts (refused_at)",
    # The executor streams' cursors (section 6.6): the last executor_seq ingested from each,
    # with the executor instance and epoch it was read from.
    """CREATE TABLE stream_cursors (
        stream TEXT PRIMARY KEY CHECK (stream IN ('control', 'progress')),
        instance_id TEXT,
        epoch TEXT,
        last_executor_seq INTEGER NOT NULL DEFAULT 0 CHECK (last_executor_seq >= 0),
        updated_at TEXT NOT NULL
    )""",
    # A task's follow-up link and deferral (sections 6.3 and 6.6).
    "ALTER TABLE tasks ADD COLUMN follow_up_of TEXT",
    "ALTER TABLE tasks ADD COLUMN deferred_since TEXT",
    "CREATE INDEX tasks_follow_ups ON tasks (follow_up_of) WHERE follow_up_of IS NOT NULL",
    "CREATE INDEX tasks_deferred ON tasks (deferred_since) WHERE deferred_since IS NOT NULL",
)

MIGRATION_3: Sequence[str] = (
    # The monitor's command ledger (R3 sections 6.10 and 9.2): one row per request id, its
    # state only moving forward; rows are listed in the order recorded (their commitment
    # order), and a row reaching a final state takes the next final_seq, so the most recent
    # final rows are read through its index. The document holds the fence, the non-secret
    # parameters, the payload's size, the link command ids the request became, its history,
    # Stop's per-side stages and the endpoint's answer. Input, paste and composer text are
    # kept as a digest and a size, never as bytes.
    """CREATE TABLE monitor_commands (
        request_id TEXT PRIMARY KEY,
        action TEXT NOT NULL,
        payload_digest TEXT NOT NULL,
        endpoint TEXT NOT NULL CHECK (endpoint IN ('launcher', 'executor', 'relay', 'host')),
        state TEXT NOT NULL CHECK (
            state IN (
                'queued', 'denied', 'committed', 'applied', 'not_applied', 'application_unknown'
            )
        ),
        reason TEXT,
        task_id TEXT,
        transition_id TEXT,
        recorded_at TEXT NOT NULL,
        committed_at TEXT,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL,
        final_seq INTEGER UNIQUE,
        CHECK ((final_seq IS NOT NULL) = (state IN ('denied', 'applied', 'not_applied')))
    )""",
    "CREATE INDEX monitor_commands_by_state ON monitor_commands (state)",
    """CREATE INDEX monitor_commands_by_task ON monitor_commands (task_id)
        WHERE task_id IS NOT NULL""",
    # A task's binding to its terminal (R3 section 6.4): the document holds the process
    # incarnation, the session and selection revision, the worktree, Git directory and index,
    # the transcript offset and the writer generation; read by terminal for a pane's history.
    """CREATE TABLE terminal_bindings (
        task_id TEXT PRIMARY KEY REFERENCES tasks (task_id),
        terminal_id TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        document TEXT NOT NULL
    )""",
    "CREATE INDEX terminal_bindings_by_terminal ON terminal_bindings (terminal_id)",
    # Task turns and your own turns (R3 section 6.4): a task turn names its task, yours none;
    # dispatch_id is the task's dispatch or the operator dispatch, so it has no foreign key;
    # the result text is kept like a task's response, and pruned like it.
    """CREATE TABLE turns (
        turn_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('task', 'operator')),
        task_id TEXT REFERENCES tasks (task_id),
        dispatch_id TEXT NOT NULL,
        terminal_id TEXT NOT NULL,
        prompt_id TEXT,
        state TEXT NOT NULL CHECK (state IN ('open', 'ending', 'ended', 'unknown')),
        result_sha256 TEXT,
        result TEXT,
        opened_at TEXT NOT NULL,
        ended_at TEXT,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL,
        CHECK ((kind = 'task') = (task_id IS NOT NULL)),
        UNIQUE (dispatch_id, prompt_id)
    )""",
    "CREATE INDEX turns_by_terminal ON turns (terminal_id, opened_at)",
    # The operator dispatch while you hold the writer role (R3 section 6.3): no task and no
    # deadline of its own, so not a row of dispatches; one open per terminal.
    """CREATE TABLE operator_dispatches (
        dispatch_id TEXT PRIMARY KEY,
        terminal_id TEXT NOT NULL,
        writer_generation INTEGER NOT NULL CHECK (writer_generation >= 0),
        state TEXT NOT NULL CHECK (state IN ('open', 'closing', 'closed')),
        opened_at TEXT NOT NULL,
        closed_at TEXT,
        document TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX operator_dispatches_one_live ON operator_dispatches (terminal_id)
        WHERE state <> 'closed'""",
    # Usage readings (R3 section 8.1): each observation by provider, scope and kind (the plan's
    # three readings), deduped by its key; the document holds the unit, source, counts,
    # estimate and partial flags and the freshness deadline, so that per-session totals are
    # restored after a host restart.
    """CREATE TABLE usage_readings (
        reading_id TEXT PRIMARY KEY,
        provider TEXT NOT NULL CHECK (provider IN ('claude', 'codex')),
        scope_kind TEXT NOT NULL,
        scope_id TEXT,
        reading_kind TEXT NOT NULL CHECK (
            reading_kind IN ('session_tokens', 'allowance', 'context')
        ),
        observed_at TEXT NOT NULL,
        dedupe_key TEXT NOT NULL UNIQUE,
        document TEXT NOT NULL
    )""",
    """CREATE INDEX usage_readings_by_scope
        ON usage_readings (provider, scope_kind, scope_id, reading_kind)""",
    # A scope's counter segments (R3 section 8.1): a process restart starts a new segment, so
    # a session's total is its segments' sum; the document holds each segment's base counts.
    """CREATE TABLE usage_segments (
        provider TEXT NOT NULL CHECK (provider IN ('claude', 'codex')),
        scope_id TEXT NOT NULL,
        segment INTEGER NOT NULL CHECK (segment >= 1),
        process_instance TEXT NOT NULL,
        opened_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        document TEXT NOT NULL,
        PRIMARY KEY (provider, scope_id, segment),
        UNIQUE (provider, scope_id, process_instance)
    )""",
)

MIGRATIONS: dict[int, Sequence[str]] = {1: MIGRATION_1, 2: MIGRATION_2, 3: MIGRATION_3}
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
