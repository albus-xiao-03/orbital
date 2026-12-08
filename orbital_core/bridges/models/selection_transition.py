"""A transition X: one approved creation, switch, return or adoption (R1a sections 6.1, 8.4)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.transition_kind import TransitionKind
from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_optional_enum,
    read_optional_int,
    read_optional_time,
    read_optional_uuid,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)


class TargetProcess(StrEnum):
    """The transition's target process, kept apart from the selection and the delivery."""

    NOT_STARTED = "not_started"
    RUNNING = "running"
    FROZEN = "frozen"
    EXIT_CONFIRMED = "exit_confirmed"
    EXIT_UNKNOWN = "exit_unknown"


class SourceProcess(StrEnum):
    """A's process as the authority to end it left it (section 8.4 step 3)."""

    UNTOUCHED = "untouched"
    NONE_LIVE = "none_live"
    ENDING = "ending"
    EXIT_CONFIRMED = "exit_confirmed"
    EXIT_UNKNOWN = "exit_unknown"


@dataclass(frozen=True, slots=True)
class SelectionTransition:
    """The record of X: its events, its closure and its three outcomes.

    ``revision`` and ``committed_at`` are set only when X committed: the selection moved from
    ``from_session_id`` to ``to_session_id`` at that revision. ``fresh`` says whether the
    target is an id allocated for X (retired with X if it never commits) or an existing
    conversation, which keeps its id (D31). ``drain_id`` names A's drain hold once the
    authority to end A is recorded.
    """

    transition_id: str
    engagement_id: str
    kind: TransitionKind
    decision_id: str
    request_id: str | None
    from_session_id: str | None
    from_revision: int
    to_session_id: str
    fresh: bool
    first_task_id: str
    event: TransitionEvent
    created_at: datetime
    updated_at: datetime
    closure: TransitionClosure | None = None
    drain_id: str | None = None
    dispatch_id: str | None = None
    source_process: SourceProcess = SourceProcess.UNTOUCHED
    target_process: TargetProcess = TargetProcess.NOT_STARTED
    delivery: DeliveryOutcome | None = None
    revision: int | None = None
    committed_at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "transition_id",
            "engagement_id",
            "kind",
            "decision_id",
            "request_id",
            "from_session_id",
            "from_revision",
            "to_session_id",
            "fresh",
            "first_task_id",
            "event",
            "created_at",
            "updated_at",
            "closure",
            "drain_id",
            "dispatch_id",
            "source_process",
            "target_process",
            "delivery",
            "revision",
            "committed_at",
        }
    )

    def __post_init__(self) -> None:
        for name in ("transition_id", "engagement_id", "decision_id", "to_session_id"):
            check_uuid(getattr(self, name), name)
        check_uuid(self.first_task_id, "first_task_id")
        for name in ("request_id", "from_session_id", "drain_id", "dispatch_id"):
            check_uuid(getattr(self, name), name, optional=True)
        if not isinstance(self.kind, TransitionKind):
            raise ValueError("kind must be a TransitionKind")
        if self.fresh is not self.kind.fresh_target:
            raise ValueError(f"a {self.kind} transition has fresh={self.kind.fresh_target}")
        rev = self.from_revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise ValueError("from_revision must be an integer of at least 0")
        if (self.from_session_id is None) != (rev == 0):
            raise ValueError("only the first selection (revision 0) has no source session")
        if not isinstance(self.event, TransitionEvent):
            raise ValueError("event must be a TransitionEvent")
        check_time(self.created_at, "created_at")
        check_time(self.updated_at, "updated_at")
        if (self.event is TransitionEvent.CLOSED) != (self.closure is not None):
            raise ValueError("closure is set exactly when the transition is closed")
        committed = self.event is TransitionEvent.COMMITTED
        if committed != (self.revision is not None) or committed != (self.committed_at is not None):
            raise ValueError("revision and committed_at are set exactly when X committed")
        if self.revision is not None and self.revision != rev + 1:
            raise ValueError("a committed transition's revision is its source revision + 1")
        check_time(self.committed_at, "committed_at", optional=True)

    @property
    def is_open(self) -> bool:
        """``True`` until X committed or closed."""
        return not self.event.is_final

    def advanced(self, event: TransitionEvent, at: datetime, **changes: Any) -> Self:
        """X at *event*; events never move backwards."""
        if self.event.is_final:
            raise ValueError(f"transition {self.transition_id} is already {self.event}")
        if event.order < self.event.order:
            raise ValueError(f"{event} cannot follow {self.event}")
        return replace(self, event=event, updated_at=at, **changes)

    def history_entry(self) -> dict[str, Any]:
        """The committed transition as ``/v2/transitions`` lists it (R1a-07)."""
        return {
            "revision": self.revision,
            "transition_id": self.transition_id,
            "from_session_id": self.from_session_id,
            "to_session_id": self.to_session_id,
            "kind": self.kind.value,
            "decision_id": self.decision_id,
            "committed_at": optional_time(self.committed_at),
        }

    def to_dict(self) -> dict[str, Any]:
        """Wire and store form."""
        return {
            "transition_id": self.transition_id,
            "engagement_id": self.engagement_id,
            "kind": self.kind.value,
            "decision_id": self.decision_id,
            "request_id": self.request_id,
            "from_session_id": self.from_session_id,
            "from_revision": self.from_revision,
            "to_session_id": self.to_session_id,
            "fresh": self.fresh,
            "first_task_id": self.first_task_id,
            "event": self.event.value,
            "created_at": format_time(self.created_at),
            "updated_at": format_time(self.updated_at),
            "closure": None if self.closure is None else self.closure.value,
            "drain_id": self.drain_id,
            "dispatch_id": self.dispatch_id,
            "source_process": self.source_process.value,
            "target_process": self.target_process.value,
            "delivery": None if self.delivery is None else self.delivery.value,
            "revision": self.revision,
            "committed_at": optional_time(self.committed_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "transition"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            transition_id=read_uuid(document, "transition_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            kind=read_enum(document, "kind", TransitionKind, what),
            decision_id=read_uuid(document, "decision_id", what),
            request_id=read_optional_uuid(document, "request_id", what),
            from_session_id=read_optional_uuid(document, "from_session_id", what),
            from_revision=read_int(document, "from_revision", what),
            to_session_id=read_uuid(document, "to_session_id", what),
            fresh=read_bool(document, "fresh", what),
            first_task_id=read_uuid(document, "first_task_id", what),
            event=read_enum(document, "event", TransitionEvent, what),
            created_at=read_time(document, "created_at", what),
            updated_at=read_time(document, "updated_at", what),
            closure=read_optional_enum(document, "closure", TransitionClosure, what),
            drain_id=read_optional_uuid(document, "drain_id", what),
            dispatch_id=read_optional_uuid(document, "dispatch_id", what),
            source_process=read_enum(document, "source_process", SourceProcess, what),
            target_process=read_enum(document, "target_process", TargetProcess, what),
            delivery=read_optional_enum(document, "delivery", DeliveryOutcome, what),
            revision=read_optional_int(document, "revision", what),
            committed_at=read_optional_time(document, "committed_at", what),
        )
