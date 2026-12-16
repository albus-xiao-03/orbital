"""``delegate``'s retry records (plan R2 section 6.7, D15).

Before ``delegate`` sends a task, it writes a retry record ``<task id>.json`` in the retry
directory, ``$ORBITAL_RETRY_RECORD_DIR`` (default ``~/.local/state/orbital/retries``, under
``$XDG_STATE_HOME`` when that is set). The record holds what a resend must repeat: the task id;
the engagement, once the host names it; the destination (the host's URL and the coordinator
credential's fingerprint); the expected session and selection revision; the brief's byte count,
SHA-256 and newline mode, after the ``--heredoc`` rule; and the normalized non-secret options.
It never holds the brief, a part of it, or a credential. A resend, the same attested command
again with ``--resend`` and the same brief re-supplied, is compared with it before anything is
sent.

The resend checks are all local, so the destination's identity is one the client holds without
asking the host: the coordinator credential, which authenticates every host reply. The record
keeps it as HMAC-SHA256 of a fixed label keyed by the credential (32 hex digits), which binds
the record to one credential, and so to one engagement, without holding it. The label has no
newline, so the fingerprint can never equal a signature over R1's signed strings, which join
five fields with newlines.

The directory must be ``0700`` and each record ``0600``, both owned by this user and neither a
symbolic link. A directory that is not is refused, and a record that is not cannot be used;
neither is ever changed. A record is written to a temporary name beside it, synced, then
renamed, so a reader sees the old record or the new one; every operation holds the directory's
lock.

Every use of the store first deletes the expired records: a ``pending`` one (its outcome
unknown) 24 hours after it was written, any other 7 days after its outcome was learned. A read
showing the task settled deletes its record. At the limit, 1,000 records, the oldest records
with a known outcome make room, ``admitted`` ones first, then ``refused`` and
``stale_selection`` ones. A ``pending`` record is never evicted, so a store full of unknown
outcomes refuses a new record.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import hmac
import os
import re
import secrets
import stat
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Self

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.skill_installation import COORDINATOR_SKILL, revision_skill
from orbital_core.bridges.models.utils import (
    canonical_json,
    check_non_negative_int,
    check_time,
    check_uuid,
    decode_canonical_json,
    format_time,
    is_sha256,
    is_task_id,
    is_uuid,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_object,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    utc_now,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode
from orbital_core.bridges.utils import env_int, env_path, state_home

DIR_VARIABLE = "ORBITAL_RETRY_RECORD_DIR"
MAX_ENTRIES_VARIABLE = "ORBITAL_RETRY_RECORD_MAX_ENTRIES"
MAX_AGE_VARIABLE = "ORBITAL_RETRY_RECORD_MAX_AGE"
UNKNOWN_MAX_AGE_VARIABLE = "ORBITAL_RETRY_RECORD_UNKNOWN_MAX_AGE"
DEFAULT_MAX_ENTRIES = 1000
DEFAULT_MAX_AGE_SECONDS = 7 * 24 * 3600
DEFAULT_UNKNOWN_MAX_AGE_SECONDS = 24 * 3600
MAX_MAX_ENTRIES = 1_000_000
MAX_AGE_LIMIT_SECONDS = 3650 * 24 * 3600
RECORD_FORMAT = 1
RECORD_SUFFIX = ".json"
MAX_RECORD_BYTES = 16384
MAX_URL_TEXT = 2048
DIRECTORY_MODE = 0o700
RECORD_MODE = 0o600
LOCK_TIMEOUT_SECONDS = 10.0
LOCK_POLL_SECONDS = 0.05
FINGERPRINT_LABEL = b"orbital retry record destination 1"
FINGERPRINT_HEX_DIGITS = 32
TRANSITION_KEYS = (
    "transition_id",
    "kind",
    "event",
    "closure",
    "from_session_id",
    "to_session_id",
    "revision",
    "committed_at",
    "updated_at",
)
MAX_TRANSITION_TEXT = 200
TEMPORARY_PATTERN = re.compile(r"\.(?P<task>[0-9a-f-]{36})\.[0-9a-f]{16}\.tmp")
HEX_DIGITS = frozenset("0123456789abcdef")


class NewlineMode(StrEnum):
    """How the brief's ending was treated: ``exact`` without ``--heredoc``; with it,
    ``heredoc_removed`` (the one newline a here-document adds was removed) or ``heredoc_none``
    (the input did not end with a newline, so nothing was removed)."""

    EXACT = "exact"
    HEREDOC_REMOVED = "heredoc_removed"
    HEREDOC_NONE = "heredoc_none"


class RetryState(StrEnum):
    """``pending``: written before sending, the outcome unknown; ``admitted``: a record of the
    task came back; ``refused``: a refusal came back (its code is kept); ``stale_selection``:
    the selection had changed, so every later resend is refused locally (``resend_stale``)."""

    PENDING = "pending"
    ADMITTED = "admitted"
    REFUSED = "refused"
    STALE_SELECTION = "stale_selection"


def credential_fingerprint(key: SharedKey) -> str:
    """The destination's identity: HMAC-SHA256 of a fixed label keyed by the coordinator
    credential, its first 32 hex digits (see the module's description)."""
    digest = hmac.new(key.secret, FINGERPRINT_LABEL, hashlib.sha256).hexdigest()
    return digest[:FINGERPRINT_HEX_DIGITS]


def transition_view(value: object) -> dict[str, str | int | None] | None:
    """The selection's ``last_transition`` as a record keeps it: the keys the host documents,
    each a string of at most 200 characters, an integer or null (anything else is null); keys
    it does not know are dropped. ``None`` when *value* is not an object."""
    if not isinstance(value, Mapping):
        return None
    view: dict[str, str | int | None] = {}
    for key in TRANSITION_KEYS:
        item = value.get(key)
        text = isinstance(item, str) and len(item) <= MAX_TRANSITION_TEXT
        integer = isinstance(item, int) and not isinstance(item, bool)
        view[key] = item if text or integer else None
    return view


@dataclass(frozen=True, slots=True)
class Destination:
    """Where the task was sent: the host's URL and the coordinator credential's
    fingerprint."""

    url: str
    credential: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"url", "credential"})

    def __post_init__(self) -> None:
        if not isinstance(self.url, str) or not 0 < len(self.url) <= MAX_URL_TEXT:
            raise ValueError(f"destination.url must be 1 to {MAX_URL_TEXT} characters")
        if (
            not isinstance(self.credential, str)
            or len(self.credential) != FINGERPRINT_HEX_DIGITS
            or not set(self.credential) <= HEX_DIGITS
        ):
            raise ValueError(
                f"destination.credential must be {FINGERPRINT_HEX_DIGITS} lowercase hex digits"
            )

    @classmethod
    def of(cls, url: str, key: SharedKey) -> Self:
        return cls(url, credential_fingerprint(key))

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "credential": self.credential}

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> Self:
        what = "destination"
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_str(document, "url", what), read_str(document, "credential", what))


@dataclass(frozen=True, slots=True)
class RetryOptions:
    """The normalized non-secret options a resend must repeat: the execution timeout, the
    task it follows up (from R2's Phase 5), worker reports, the worker-skill mode, and the
    coordinator skill's revision and install id."""

    execution_timeout_seconds: int
    follow_up_of: str | None = None
    worker_reports: bool = True
    worker_skill: WorkerSkillMode = WorkerSkillMode.LOADED
    skill_revision: str | None = None
    skill_install_id: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "execution_timeout_seconds",
            "follow_up_of",
            "worker_reports",
            "worker_skill",
            "skill_revision",
            "skill_install_id",
        }
    )

    def __post_init__(self) -> None:
        timeout = self.execution_timeout_seconds
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
            raise ValueError("options.execution_timeout_seconds must be a positive integer")
        if self.follow_up_of is not None and not is_task_id(self.follow_up_of):
            raise ValueError("options.follow_up_of must be a task id or null")
        if not isinstance(self.worker_reports, bool):
            raise ValueError("options.worker_reports must be true or false")
        if not isinstance(self.worker_skill, WorkerSkillMode) or self.worker_skill not in (
            WorkerSkillMode.LOADED,
            WorkerSkillMode.QUOTED,
        ):
            raise ValueError("options.worker_skill must be loaded or quoted")
        if (self.skill_revision is None) != (self.skill_install_id is None):
            raise ValueError("options.skill_revision and options.skill_install_id go together")
        if self.skill_revision is not None and revision_skill(self.skill_revision) != (
            COORDINATOR_SKILL
        ):
            raise ValueError(f"options.skill_revision must be a revision of {COORDINATOR_SKILL}")
        if self.skill_install_id is not None and not is_uuid(self.skill_install_id):
            raise ValueError("options.skill_install_id must be a canonical UUID")

    def differences(self, other: RetryOptions) -> list[str]:
        """The options that differ from *other*'s, as ``options.<name>``."""
        return [
            f"options.{item.name}"
            for item in fields(self)
            if getattr(self, item.name) != getattr(other, item.name)
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_timeout_seconds": self.execution_timeout_seconds,
            "follow_up_of": self.follow_up_of,
            "worker_reports": self.worker_reports,
            "worker_skill": self.worker_skill.value,
            "skill_revision": self.skill_revision,
            "skill_install_id": self.skill_install_id,
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> Self:
        what = "options"
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            execution_timeout_seconds=read_int(document, "execution_timeout_seconds", what),
            follow_up_of=read_optional_uuid(document, "follow_up_of", what),
            worker_reports=read_bool(document, "worker_reports", what),
            worker_skill=read_enum(document, "worker_skill", WorkerSkillMode, what),
            skill_revision=read_optional_str(document, "skill_revision", what),
            skill_install_id=read_optional_uuid(document, "skill_install_id", what),
        )


@dataclass(frozen=True, slots=True)
class Refusal:
    """A refusal the CLI learned of: its code and when."""

    code: ErrorCode
    at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"code", "at"})

    def __post_init__(self) -> None:
        if not isinstance(self.code, ErrorCode):
            raise ValueError("refusal.code must be an error code")
        check_time(self.at, "refusal.at")

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code.value, "at": format_time(self.at)}

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> Self:
        what = "refusal"
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_enum(document, "code", ErrorCode, what), read_time(document, "at", what))


@dataclass(frozen=True, slots=True)
class StaleSelection:
    """What a ``stale_selection`` refusal found: the selection current when the task was
    refused (its session and revision, null when the selection could not be read), the
    transition that moved it (the selection's ``last_transition``, see
    :func:`transition_view`), and when."""

    claude_session_id: str | None
    selection_revision: int | None
    transition: Mapping[str, str | int | None] | None
    at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"current", "at"})
    CURRENT_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"claude_session_id", "selection_revision", "transition"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.claude_session_id, "stale.current.claude_session_id", optional=True)
        if self.selection_revision is not None:
            check_non_negative_int(self.selection_revision, "stale.current.selection_revision")
        if self.transition is not None:
            view = transition_view(self.transition)
            if view != dict(self.transition):
                raise ValueError("stale.current.transition must hold the documented keys only")
            object.__setattr__(self, "transition", view)
        check_time(self.at, "stale.at")

    @classmethod
    def found(cls, session: object, revision: object, transition: object, at: datetime) -> Self:
        """From what a ``/v2/selection`` read gave (``None`` for each when the read failed); a
        malformed value is kept as null."""
        return cls(
            session if isinstance(session, str) and is_uuid(session) else None,
            revision
            if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0
            else None,
            transition_view(transition),
            at,
        )

    def current(self) -> dict[str, Any]:
        """The ``stopped`` line's ``current``."""
        return {
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "transition": None if self.transition is None else dict(self.transition),
        }

    def to_dict(self) -> dict[str, Any]:
        return {"current": self.current(), "at": format_time(self.at)}

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> Self:
        what = "stale"
        require_exact_keys(document, cls.KEYS, what)
        current = read_object(document, "current", what)
        inner = "stale.current"
        require_exact_keys(current, cls.CURRENT_KEYS, inner)
        transition = read_optional_object(current, "transition", inner)
        return cls(
            claude_session_id=read_optional_uuid(current, "claude_session_id", inner),
            selection_revision=read_optional_int(current, "selection_revision", inner),
            transition=None if transition is None else dict(transition),
            at=read_time(document, "at", what),
        )


def stopped_line_for(
    reason: str,
    task_id: str,
    authorized: tuple[str | None, int | None],
    stale: StaleSelection,
) -> dict[str, Any]:
    """The final ``stopped`` line (plan R2 sections 6.6, 6.7; D13): *reason* (``stale_selection``
    or ``resend_stale``), the task, the selection it was *authorized* for (session and revision)
    and the current one, as *stale* found it."""
    session_id, revision = authorized
    return {
        "type": "stopped",
        "reason": reason,
        "task_id": task_id,
        "authorized": {"claude_session_id": session_id, "selection_revision": revision},
        "current": stale.current(),
    }


@dataclass(frozen=True, slots=True)
class RetryLimits:
    """How many records the store keeps and for how long (``ORBITAL_RETRY_RECORD_*``)."""

    max_entries: int = DEFAULT_MAX_ENTRIES
    max_age: timedelta = timedelta(seconds=DEFAULT_MAX_AGE_SECONDS)
    unknown_max_age: timedelta = timedelta(seconds=DEFAULT_UNKNOWN_MAX_AGE_SECONDS)

    def __post_init__(self) -> None:
        entries = self.max_entries
        if isinstance(entries, bool) or not isinstance(entries, int):
            raise ValueError("max_entries must be an integer")
        if not 1 <= entries <= MAX_MAX_ENTRIES:
            raise ValueError(f"max_entries must be 1 to {MAX_MAX_ENTRIES}")
        for name in ("max_age", "unknown_max_age"):
            value = getattr(self, name)
            if not isinstance(value, timedelta) or not (
                timedelta(seconds=1) <= value <= timedelta(seconds=MAX_AGE_LIMIT_SECONDS)
            ):
                raise ValueError(f"{name} must be 1 s to {MAX_AGE_LIMIT_SECONDS} s")

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """From ``ORBITAL_RETRY_RECORD_MAX_ENTRIES`` and ``ORBITAL_RETRY_RECORD_MAX_AGE`` /
        ``ORBITAL_RETRY_RECORD_UNKNOWN_MAX_AGE`` (seconds). Raises ``ValueError`` naming the
        variable."""
        entries = env_int(env, MAX_ENTRIES_VARIABLE, DEFAULT_MAX_ENTRIES)
        if not 1 <= entries <= MAX_MAX_ENTRIES:
            raise ValueError(f"{MAX_ENTRIES_VARIABLE} must be 1 to {MAX_MAX_ENTRIES}")
        ages = []
        for name, default in (
            (MAX_AGE_VARIABLE, DEFAULT_MAX_AGE_SECONDS),
            (UNKNOWN_MAX_AGE_VARIABLE, DEFAULT_UNKNOWN_MAX_AGE_SECONDS),
        ):
            seconds = env_int(env, name, default)
            if not 1 <= seconds <= MAX_AGE_LIMIT_SECONDS:
                raise ValueError(f"{name} must be 1 to {MAX_AGE_LIMIT_SECONDS} seconds")
            ages.append(timedelta(seconds=seconds))
        return cls(entries, ages[0], ages[1])


@dataclass(frozen=True, slots=True)
class RetryRecord:
    """One task's retry record (see the module's description). ``updated_at`` defaults to
    ``created_at``; ``outcome_at`` is set once the outcome is known."""

    task_id: str
    destination: Destination
    brief_bytes: int
    brief_sha256: str
    newline_mode: NewlineMode
    options: RetryOptions
    created_at: datetime
    engagement_id: str | None = None
    expected_session_id: str | None = None
    expected_selection_revision: int | None = None
    state: RetryState = RetryState.PENDING
    updated_at: datetime | None = None
    outcome_at: datetime | None = None
    refusal: Refusal | None = None
    stale: StaleSelection | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "format",
            "task_id",
            "engagement_id",
            "destination",
            "expected_session_id",
            "expected_selection_revision",
            "brief_bytes",
            "brief_sha256",
            "newline_mode",
            "options",
            "state",
            "created_at",
            "updated_at",
            "outcome_at",
            "refusal",
            "stale",
        }
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        if not isinstance(self.destination, Destination):
            raise ValueError("destination must be a Destination")
        check_uuid(self.engagement_id, "engagement_id", optional=True)
        check_uuid(self.expected_session_id, "expected_session_id", optional=True)
        if self.expected_selection_revision is not None:
            check_non_negative_int(self.expected_selection_revision, "expected_selection_revision")
        if (self.expected_session_id is None) != (self.expected_selection_revision is None):
            raise ValueError("expected_session_id and expected_selection_revision go together")
        check_non_negative_int(self.brief_bytes, "brief_bytes")
        if not is_sha256(self.brief_sha256):
            raise ValueError("brief_sha256 must be 64 lowercase hex digits")
        if not isinstance(self.newline_mode, NewlineMode):
            raise ValueError("newline_mode must be a NewlineMode")
        if not isinstance(self.options, RetryOptions):
            raise ValueError("options must be RetryOptions")
        if not isinstance(self.state, RetryState):
            raise ValueError("state must be a RetryState")
        check_time(self.created_at, "created_at")
        if self.updated_at is None:
            object.__setattr__(self, "updated_at", self.created_at)
        check_time(self.updated_at, "updated_at")
        check_time(self.outcome_at, "outcome_at", optional=True)
        if (self.state is RetryState.PENDING) != (self.outcome_at is None):
            raise ValueError("a pending record has no outcome_at, and every other has one")
        if (self.state is RetryState.REFUSED) != (self.refusal is not None):
            raise ValueError("a refused record has a refusal, and no other has one")
        if (self.state is RetryState.STALE_SELECTION) != (self.stale is not None):
            raise ValueError("a stale_selection record has stale, and no other has it")
        if self.refusal is not None and not isinstance(self.refusal, Refusal):
            raise ValueError("refusal must be a Refusal")
        if self.stale is not None and not isinstance(self.stale, StaleSelection):
            raise ValueError("stale must be a StaleSelection")

    @property
    def name(self) -> str:
        """The record's file name."""
        return self.task_id + RECORD_SUFFIX

    def expires_at(self, limits: RetryLimits) -> datetime:
        """When the record expires: 24 hours (``unknown_max_age``) after it was written while
        its outcome is unknown, else 7 days (``max_age``) after its outcome was learned."""
        if self.outcome_at is None:
            return self.created_at + limits.unknown_max_age
        return self.outcome_at + limits.max_age

    def differences(self, other: RetryRecord) -> list[str]:
        """What a resend must repeat that differs from *other*: the byte count, digest,
        newline mode, every option, the session, the revision, the URL and the credential."""
        names = [
            name
            for name in ("brief_bytes", "brief_sha256", "newline_mode")
            if getattr(self, name) != getattr(other, name)
        ]
        names.extend(self.options.differences(other.options))
        names.extend(
            name
            for name in ("expected_session_id", "expected_selection_revision")
            if getattr(self, name) != getattr(other, name)
        )
        if self.destination.url != other.destination.url:
            names.append("destination.url")
        if self.destination.credential != other.destination.credential:
            names.append("destination.credential")
        return names

    def admitted(self, engagement_id: str | None, at: datetime) -> RetryRecord:
        """The record once a record of its task came back."""
        return replace(
            self,
            engagement_id=engagement_id if engagement_id is not None else self.engagement_id,
            state=RetryState.ADMITTED,
            updated_at=at,
            outcome_at=at,
            refusal=None,
            stale=None,
        )

    def refused(self, code: ErrorCode, at: datetime) -> RetryRecord:
        """The record once a refusal came back."""
        return replace(
            self,
            state=RetryState.REFUSED,
            updated_at=at,
            outcome_at=at,
            refusal=Refusal(code, at),
            stale=None,
        )

    def stale_selection(self, stale: StaleSelection) -> RetryRecord:
        """The record once its task was refused ``stale_selection``."""
        return replace(
            self,
            state=RetryState.STALE_SELECTION,
            updated_at=stale.at,
            outcome_at=stale.at,
            refusal=None,
            stale=stale,
        )

    def stopped_line(self, reason: str) -> dict[str, Any]:
        """The final ``stopped`` line (plan R2 section 6.7) of a record marked
        ``stale_selection``: *reason* is ``stale_selection`` or ``resend_stale``; the selection
        the command was authorized for, and the current one as found when it was marked."""
        if self.stale is None:
            raise ValueError("only a stale_selection record has a stopped line")
        return stopped_line_for(
            reason,
            self.task_id,
            (self.expected_session_id, self.expected_selection_revision),
            self.stale,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": RECORD_FORMAT,
            "task_id": self.task_id,
            "engagement_id": self.engagement_id,
            "destination": self.destination.to_dict(),
            "expected_session_id": self.expected_session_id,
            "expected_selection_revision": self.expected_selection_revision,
            "brief_bytes": self.brief_bytes,
            "brief_sha256": self.brief_sha256,
            "newline_mode": self.newline_mode.value,
            "options": self.options.to_dict(),
            "state": self.state.value,
            "created_at": format_time(self.created_at),
            "updated_at": optional_time(self.updated_at),
            "outcome_at": optional_time(self.outcome_at),
            "refusal": None if self.refusal is None else self.refusal.to_dict(),
            "stale": None if self.stale is None else self.stale.to_dict(),
        }

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> Self:
        what = "retry record"
        require_object(document, what)
        require_exact_keys(document, cls.KEYS, what)
        if read_int(document, "format", what) != RECORD_FORMAT:
            raise ValueError(f"{what}.format must be {RECORD_FORMAT}")
        refusal = read_optional_object(document, "refusal", what)
        stale = read_optional_object(document, "stale", what)
        return cls(
            task_id=read_uuid(document, "task_id", what),
            destination=Destination.from_dict(read_object(document, "destination", what)),
            brief_bytes=read_int(document, "brief_bytes", what),
            brief_sha256=read_sha256(document, "brief_sha256", what),
            newline_mode=read_enum(document, "newline_mode", NewlineMode, what),
            options=RetryOptions.from_dict(read_object(document, "options", what)),
            created_at=read_time(document, "created_at", what),
            engagement_id=read_optional_uuid(document, "engagement_id", what),
            expected_session_id=read_optional_uuid(document, "expected_session_id", what),
            expected_selection_revision=read_optional_int(
                document, "expected_selection_revision", what
            ),
            state=read_enum(document, "state", RetryState, what),
            updated_at=read_time(document, "updated_at", what),
            outcome_at=read_optional_time(document, "outcome_at", what),
            refusal=None if refusal is None else Refusal.from_dict(refusal),
            stale=None if stale is None else StaleSelection.from_dict(stale),
        )


class RetryStoreError(ValueError):
    """The retry directory, or one of its records, cannot be used; it was left as it is."""


class RetryStoreFullError(RetryStoreError):
    """The store is at its limit and every record it may delete holds an unknown outcome."""


@dataclass(frozen=True, slots=True)
class Unreadable:
    """A record file the store cannot use, named by its task id, and why."""

    task_id: str
    problem: str

    def to_dict(self) -> dict[str, Any]:
        return {"type": "unreadable", "task_id": self.task_id, "problem": self.problem}


class RetryStore:
    """The retry records in one directory (see the module's description). The directory is
    created ``0700`` on first use; nothing else is read or written before then."""

    def __init__(
        self,
        directory: Path,
        *,
        limits: RetryLimits | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._directory = directory
        self._limits = limits if limits is not None else RetryLimits()
        self._clock = clock

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, clock: Callable[[], datetime] = utc_now) -> Self:
        """The store ``ORBITAL_RETRY_RECORD_*`` name. Raises ``ValueError`` for an invalid
        setting; reads and writes nothing."""
        directory = env_path(env, DIR_VARIABLE, None) or state_home(env) / "orbital" / "retries"
        return cls(directory, limits=RetryLimits.from_env(env), clock=clock)

    @property
    def directory(self) -> Path:
        return self._directory

    @property
    def limits(self) -> RetryLimits:
        return self._limits

    def now(self) -> datetime:
        """The store's clock."""
        return self._clock()

    def get(self, task_id: str) -> RetryRecord | None:
        """The live record of *task_id*, or ``None``; raises :class:`RetryStoreError` when its
        file cannot be used."""
        with self._locked() as directory:
            self._sweep(directory)
            return self._read(directory, task_id)

    def create(self, record: RetryRecord) -> None:
        """Write *record*, a new ``pending`` record, first making room by the limit's rule.
        Raises :class:`RetryStoreFullError` when no room can be made, :class:`RetryStoreError` when
        a record of its task exists."""
        if record.state is not RetryState.PENDING:
            raise ValueError("a new retry record is pending")
        with self._locked() as directory:
            records, unreadable = self._sweep(directory)
            taken = {item.task_id for item in records} | {item.task_id for item in unreadable}
            if record.task_id in taken:
                raise RetryStoreError(
                    f"a retry record of task {record.task_id} already exists in {self._directory}"
                )
            self._make_room(directory, records, len(unreadable))
            self._write(directory, record)

    def mark_admitted(self, task_id: str, engagement_id: str | None) -> RetryRecord | None:
        """Mark the record ``admitted``; ``None`` when there is no record any more."""
        return self._change(task_id, lambda record, at: record.admitted(engagement_id, at))

    def mark_refused(self, task_id: str, code: ErrorCode) -> RetryRecord | None:
        """Mark the record ``refused`` with *code*; ``None`` when there is no record any
        more."""
        return self._change(task_id, lambda record, at: record.refused(code, at))

    def learn_refusal(self, task_id: str, code: ErrorCode) -> RetryRecord | None:
        """Mark the record ``refused`` with *code*, as a read learned it (a ``task`` read
        answered with the host's refusal receipt, plan R2 section 6.7), unless a refusal or
        a changed selection is marked already: the first marking stands; ``None`` when there
        is no record any more."""
        return self._change(task_id, lambda record, at: _marked_refused(record, code, at))

    def mark_stale(self, task_id: str, stale: StaleSelection) -> RetryRecord | None:
        """Mark the record ``stale_selection``, unless it already is: its first marking, and
        the selection that found, stand (``resend_stale`` repeats them); ``None`` when there is
        no record any more."""
        return self._change(task_id, lambda record, _at: _marked_stale(record, stale))

    def forget(self, task_id: str) -> bool:
        """Delete the record of *task_id*, whose task was settled and read; ``True`` if there
        was one. A file that cannot be used is left for ``retries purge``."""
        with self._locked() as directory:
            record = self._read(directory, task_id, tolerate=True)
            deleted = record is not None and self._unlink(directory, record.name)
            self._sweep(directory)
            return deleted

    def listing(self) -> tuple[list[RetryRecord], list[Unreadable]]:
        """The live records, oldest first, and the files that cannot be used."""
        with self._locked() as directory:
            return self._sweep(directory)

    def purge(self, task_id: str | None = None) -> int:
        """Delete the record of *task_id*, or every record (files that cannot be used
        included); the number of files deleted."""
        with self._locked() as directory:
            if task_id is not None:
                if not is_task_id(task_id):
                    raise ValueError("task_id must be a canonical, lowercase UUID version 4")
                deleted = int(self._unlink(directory, task_id + RECORD_SUFFIX))
                self._sweep(directory)
                return deleted
            names, _ = self._names(directory)
            return sum(1 for name in names if self._unlink(directory, name))

    def _change(
        self, task_id: str, change: Callable[[RetryRecord, datetime], RetryRecord]
    ) -> RetryRecord | None:
        with self._locked() as directory:
            self._sweep(directory)
            record = self._read(directory, task_id)
            if record is None:
                return None
            changed = change(record, self._clock())
            self._write(directory, changed)
            return changed

    @contextmanager
    def _locked(self) -> Iterator[int]:
        """The directory, open and locked for one operation."""
        descriptor = self._open_directory()
        try:
            deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RetryStoreError(
                            f"the retry directory {self._directory} stayed locked by another "
                            f"process for {LOCK_TIMEOUT_SECONDS:g} s"
                        ) from None
                    time.sleep(LOCK_POLL_SECONDS)
                except OSError as exc:
                    raise self._directory_error(f"cannot be locked ({exc.strerror})") from None
            yield descriptor
        finally:
            os.close(descriptor)

    def _open_directory(self) -> int:
        path = self._directory
        created = False
        try:
            path.mkdir(mode=DIRECTORY_MODE)
            created = True
        except FileExistsError:
            pass
        except FileNotFoundError:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.mkdir(mode=DIRECTORY_MODE)
                created = True
            except FileExistsError:
                pass
            except OSError as exc:
                raise self._directory_error(f"cannot be created ({exc.strerror})") from None
        except OSError as exc:
            raise self._directory_error(f"cannot be created ({exc.strerror})") from None
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            descriptor = os.open(path, flags)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise self._directory_error("is a symbolic link or not a directory") from None
            raise self._directory_error(f"cannot be opened ({exc.strerror})") from None
        try:
            if created:
                os.fchmod(descriptor, DIRECTORY_MODE)
            info = os.fstat(descriptor)
            if info.st_uid != os.geteuid():
                raise self._directory_error("is owned by another user")
            mode = stat.S_IMODE(info.st_mode)
            if mode != DIRECTORY_MODE:
                raise self._directory_error(f"has mode {mode:04o}, not {DIRECTORY_MODE:04o}")
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def _directory_error(self, problem: str) -> RetryStoreError:
        return RetryStoreError(
            f"the retry directory {self._directory} {problem}; it was left as it is. Fix it, or "
            f"set {DIR_VARIABLE} to another directory."
        )

    def _names(self, directory: int) -> tuple[list[str], list[str]]:
        """The record files' names, sorted, and the temporary files'."""
        records: list[str] = []
        temporaries: list[str] = []
        try:
            names = os.listdir(directory)
        except OSError as exc:
            raise self._directory_error(f"cannot be listed ({exc.strerror})") from None
        for name in names:
            if name.endswith(RECORD_SUFFIX) and is_task_id(name.removesuffix(RECORD_SUFFIX)):
                records.append(name)
            elif TEMPORARY_PATTERN.fullmatch(name):
                temporaries.append(name)
        return sorted(records), temporaries

    def _sweep(self, directory: int) -> tuple[list[RetryRecord], list[Unreadable]]:
        """Delete the expired records and the temporary files left by an interrupted write
        (older than ``unknown_max_age``); return the live records, oldest first, and the
        files that cannot be used."""
        now = self._clock()
        names, temporaries = self._names(directory)
        records: list[RetryRecord] = []
        unreadable: list[Unreadable] = []
        for name in names:
            found = self._load(directory, name)
            if found is None:
                continue
            if isinstance(found, Unreadable):
                unreadable.append(found)
            elif now >= found.expires_at(self._limits):
                self._unlink(directory, name)
            else:
                records.append(found)
        cutoff = now.timestamp() - self._limits.unknown_max_age.total_seconds()
        for name in temporaries:
            with suppress(OSError):
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if info.st_mtime <= cutoff:
                    os.unlink(name, dir_fd=directory)
        records.sort(key=lambda record: (record.created_at, record.task_id))
        return records, unreadable

    def _make_room(self, directory: int, records: list[RetryRecord], unreadable: int) -> None:
        """Delete the oldest records with a known outcome (``admitted`` first) until one more
        fits; raise :class:`RetryStoreFullError` when not enough of them are left."""
        excess = len(records) + unreadable + 1 - self._limits.max_entries
        if excess <= 0:
            return
        known = sorted(
            (record for record in records if record.state is not RetryState.PENDING),
            key=lambda record: (
                record.state is not RetryState.ADMITTED,
                record.created_at,
                record.task_id,
            ),
        )
        if len(known) < excess:
            raise RetryStoreFullError(
                f"the retry directory {self._directory} holds {len(records) + unreadable} "
                f"records, its limit ({self._limits.max_entries}), and the ones it may delete "
                "to make room are not enough: the others hold unknown outcomes or cannot be "
                "read. Nothing was sent. Read them with: orbital-bridge retries list; delete "
                "the ones you no longer need with: orbital-bridge retries purge TASK_ID"
            )
        for record in known[:excess]:
            self._unlink(directory, record.name)

    def _read(self, directory: int, task_id: str, *, tolerate: bool = False) -> RetryRecord | None:
        """The record of *task_id*, or ``None``; a file that cannot be used raises
        :class:`RetryStoreError` (or counts as no record when *tolerate*)."""
        if not is_task_id(task_id):
            raise ValueError("task_id must be a canonical, lowercase UUID version 4")
        found = self._load(directory, task_id + RECORD_SUFFIX)
        if isinstance(found, Unreadable):
            if tolerate:
                return None
            raise RetryStoreError(
                f"the retry record {self._directory / (task_id + RECORD_SUFFIX)} "
                f"{found.problem}; it was left as it is. Inspect it, or delete it with: "
                f"orbital-bridge retries purge {task_id}"
            )
        return found

    def _load(self, directory: int, name: str) -> RetryRecord | Unreadable | None:
        task_id = name.removesuffix(RECORD_SUFFIX)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        try:
            descriptor = os.open(name, flags, dir_fd=directory)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return Unreadable(task_id, "is a symbolic link")
            return Unreadable(task_id, f"cannot be opened ({exc.strerror})")
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                return Unreadable(task_id, "is not a regular file")
            if info.st_uid != os.geteuid():
                return Unreadable(task_id, "is owned by another user")
            mode = stat.S_IMODE(info.st_mode)
            if mode != RECORD_MODE:
                return Unreadable(task_id, f"has mode {mode:04o}, not {RECORD_MODE:04o}")
            data = _read_at_most(descriptor, MAX_RECORD_BYTES + 1)
        except OSError as exc:
            return Unreadable(task_id, f"cannot be read ({exc.strerror})")
        finally:
            os.close(descriptor)
        if len(data) > MAX_RECORD_BYTES:
            return Unreadable(task_id, f"is larger than {MAX_RECORD_BYTES} bytes")
        try:
            record = RetryRecord.from_dict(decode_canonical_json(data, "retry record"))
        except ValueError as exc:
            return Unreadable(task_id, f"is not a valid retry record ({exc})")
        if record.task_id != task_id:
            return Unreadable(task_id, f"names another task ({record.task_id})")
        return record

    def _write(self, directory: int, record: RetryRecord) -> None:
        data = canonical_json(record.to_dict())
        temporary = f".{record.task_id}.{secrets.token_hex(8)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            descriptor = os.open(temporary, flags, RECORD_MODE, dir_fd=directory)
        except OSError as exc:
            raise RetryStoreError(
                f"cannot write a retry record in {self._directory} ({exc.strerror})"
            ) from None
        try:
            try:
                os.fchmod(descriptor, RECORD_MODE)
                view = memoryview(data)
                while view:
                    view = view[os.write(descriptor, view) :]
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.rename(temporary, record.name, src_dir_fd=directory, dst_dir_fd=directory)
        except OSError as exc:
            with suppress(OSError):
                os.unlink(temporary, dir_fd=directory)
            raise RetryStoreError(
                f"cannot write the retry record of task {record.task_id} in "
                f"{self._directory} ({exc.strerror})"
            ) from None
        with suppress(OSError):
            os.fsync(directory)

    def _unlink(self, directory: int, name: str) -> bool:
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise RetryStoreError(
                f"cannot delete {self._directory / name} ({exc.strerror})"
            ) from None
        return True


def _marked_refused(record: RetryRecord, code: ErrorCode, at: datetime) -> RetryRecord:
    """*record* marked ``refused`` with *code*, or as it is if a refusal or a changed
    selection is marked already."""
    if record.state in (RetryState.REFUSED, RetryState.STALE_SELECTION):
        return record
    return record.refused(code, at)


def _marked_stale(record: RetryRecord, stale: StaleSelection) -> RetryRecord:
    """*record* marked ``stale_selection`` with *stale*, or as it is if it already was."""
    if record.state is RetryState.STALE_SELECTION:
        return record
    return record.stale_selection(stale)


def _read_at_most(descriptor: int, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while size < limit:
        chunk = os.read(descriptor, limit - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)
