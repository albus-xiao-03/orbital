"""The versioned record of the active selection (R1a-07, section 7.6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    is_epoch,
    optional_time,
    read_enum,
    read_int,
    read_int_list,
    read_list,
    read_object,
    read_optional_object,
    read_optional_str,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)
from orbital_core.bridges.models.working_state import WorkingState

SNAPSHOT_VERSION = 1


@dataclass(frozen=True, slots=True)
class SelectionPointer:
    """The selected session, its revision and when that revision committed."""

    claude_session_id: str
    revision: int
    committed_at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = ("claude_session_id", "revision", "committed_at")

    def __post_init__(self) -> None:
        check_uuid(self.claude_session_id, "selection.claude_session_id")
        rev = self.revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 1:
            raise ValueError("selection.revision must be a positive integer")
        check_time(self.committed_at, "selection.committed_at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "claude_session_id": self.claude_session_id,
            "revision": self.revision,
            "committed_at": format_time(self.committed_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse: required keys strict, unknown keys ignored (D14)."""
        what = "selection"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            read_uuid(document, "claude_session_id", what),
            read_int(document, "revision", what),
            read_time(document, "committed_at", what),
        )


@dataclass(frozen=True, slots=True)
class WorkingSummary:
    """The working state, the task it concerns and since when (section 6.2)."""

    state: WorkingState
    since: datetime
    task_id: str | None = None
    reason: str | None = None
    leftover_pids: tuple[int, ...] = ()

    REQUIRED: ClassVar[tuple[str, ...]] = ("state", "since", "task_id", "reason", "leftover_pids")

    def __post_init__(self) -> None:
        if not isinstance(self.state, WorkingState):
            raise ValueError("working.state must be a WorkingState")
        check_time(self.since, "working.since")
        check_uuid(self.task_id, "working.task_id", optional=True)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "state": self.state.value,
            "since": format_time(self.since),
            "task_id": self.task_id,
            "reason": self.reason,
            "leftover_pids": list(self.leftover_pids),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse: required keys strict, unknown keys ignored (D14)."""
        what = "working"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            read_enum(document, "state", WorkingState, what),
            read_time(document, "since", what),
            read_optional_uuid(document, "task_id", what),
            read_optional_str(document, "reason", what),
            tuple(read_int_list(document, "leftover_pids", what)),
        )


@dataclass(frozen=True, slots=True)
class SelectionSnapshot:
    """``GET /v2/selection``: the active Codex and Claude ids, the working state, revision,
    pending request, holds, the last committed transition and the link states.

    Version 1. ``engagement``, ``pending_request``, ``holds``, ``last_transition``,
    ``transition``, ``last_activation_failure``, ``executor`` and ``enforcement`` are
    published as JSON objects in the forms the host documents; a client reads the typed
    parts and ignores keys it does not know (D14). R3 and R4 follow the active terminal
    from this record.
    """

    host_instance_id: str
    as_of: datetime
    authorization_epoch: str
    working: WorkingSummary
    engagement: dict[str, Any] | None = None
    selection: SelectionPointer | None = None
    pending_request: dict[str, Any] | None = None
    holds: tuple[dict[str, Any], ...] = ()
    last_transition: dict[str, Any] | None = None
    transition: dict[str, Any] | None = None
    last_activation_failure: dict[str, Any] | None = None
    executor: dict[str, Any] = field(default_factory=dict)
    enforcement: dict[str, Any] = field(default_factory=dict)

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "snapshot_version",
        "host_instance_id",
        "as_of",
        "authorization_epoch",
        "engagement",
        "selection",
        "working",
        "pending_request",
        "holds",
        "last_transition",
        "transition",
        "last_activation_failure",
        "executor",
        "enforcement",
    )

    def __post_init__(self) -> None:
        check_uuid(self.host_instance_id, "host_instance_id")
        check_time(self.as_of, "as_of")
        if not is_epoch(self.authorization_epoch):
            raise ValueError("authorization_epoch must be an authorization epoch")
        if not isinstance(self.working, WorkingSummary):
            raise ValueError("working must be a WorkingSummary")
        unbound = self.working.state is WorkingState.UNBOUND
        if unbound and self.selection is not None:
            raise ValueError("an unbound snapshot has no selection")
        if self.selection is None and not (unbound or self.working.state is WorkingState.HELD):
            raise ValueError("only an unbound or held snapshot lacks a selection")

    @property
    def revision(self) -> int:
        """The selection revision: 0 while unbound."""
        return 0 if self.selection is None else self.selection.revision

    @property
    def session_id(self) -> str | None:
        """The selected Claude session, or ``None``."""
        return None if self.selection is None else self.selection.claude_session_id

    @property
    def codex_thread_id(self) -> str | None:
        """The engagement's bound Codex thread, or ``None``."""
        if self.engagement is None:
            return None
        value = self.engagement.get("codex_thread_id")
        return value if isinstance(value, str) else None

    @property
    def engagement_id(self) -> str | None:
        """The open engagement's id, or ``None``."""
        if self.engagement is None:
            return None
        value = self.engagement.get("engagement_id")
        return value if isinstance(value, str) else None

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "snapshot_version": SNAPSHOT_VERSION,
            "host_instance_id": self.host_instance_id,
            "as_of": format_time(self.as_of),
            "authorization_epoch": self.authorization_epoch,
            "engagement": self.engagement,
            "selection": None if self.selection is None else self.selection.to_dict(),
            "working": self.working.to_dict(),
            "pending_request": self.pending_request,
            "holds": list(self.holds),
            "last_transition": self.last_transition,
            "transition": self.transition,
            "last_activation_failure": self.last_activation_failure,
            "executor": self.executor,
            "enforcement": self.enforcement,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse: required keys strict, unknown keys ignored (D14)."""
        what = "snapshot"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        version = read_int(document, "snapshot_version", what)
        if version != SNAPSHOT_VERSION:
            raise ValueError(f"snapshot version {version} is not supported")
        selection = read_optional_object(document, "selection", what)
        holds = read_list(document, "holds", what)
        return cls(
            host_instance_id=read_uuid(document, "host_instance_id", what),
            as_of=read_time(document, "as_of", what),
            authorization_epoch=read_str(document, "authorization_epoch", what),
            working=WorkingSummary.from_dict(read_object(document, "working", what)),
            engagement=_optional_dict(document, "engagement", what),
            selection=None if selection is None else SelectionPointer.from_dict(selection),
            pending_request=_optional_dict(document, "pending_request", what),
            holds=tuple(dict(require_object(item, "snapshot.holds[]")) for item in holds),
            last_transition=_optional_dict(document, "last_transition", what),
            transition=_optional_dict(document, "transition", what),
            last_activation_failure=_optional_dict(document, "last_activation_failure", what),
            executor=dict(read_object(document, "executor", what)),
            enforcement=dict(read_object(document, "enforcement", what)),
        )


def _optional_dict(document: dict[str, Any] | Any, key: str, what: str) -> dict[str, Any] | None:
    value = read_optional_object(document, key, what)
    return None if value is None else dict(value)


def transition_marker(transition_id: str, event: str, at: datetime | None) -> dict[str, Any]:
    """The snapshot's ``transition`` field: the open transition and the event it reached."""
    return {"transition_id": transition_id, "event": event, "updated_at": optional_time(at)}
