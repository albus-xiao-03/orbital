"""A hold that blocks conflicting work until its release evidence or your resolution."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.hold_kind import HoldKind
from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    optional_time,
    read_enum,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)


@dataclass(frozen=True, slots=True)
class RecoveryHold:
    """An open or released hold (R1a section 8.6; A's drain hold, D33).

    The subject ids name what the hold is about; ``drain_id`` is set only for
    ``drain_pending``. A hold is released by ``resolution`` (your ``recover_resolve``
    decision or, for a drain hold, the launcher's evidence in ``release_evidence``); a
    timeout, a missing acknowledgement or silence never releases one.
    """

    hold_id: str
    kind: HoldKind
    opened_at: datetime
    detail: str
    engagement_id: str | None = None
    task_id: str | None = None
    dispatch_id: str | None = None
    transition_id: str | None = None
    drain_id: str | None = None
    session_id: str | None = None
    released_at: datetime | None = None
    resolution: str | None = None
    release_evidence: str | None = None
    released_by_decision_id: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "hold_id",
            "kind",
            "opened_at",
            "detail",
            "engagement_id",
            "task_id",
            "dispatch_id",
            "transition_id",
            "drain_id",
            "session_id",
            "released_at",
            "resolution",
            "release_evidence",
            "released_by_decision_id",
        }
    )
    SUBJECTS: ClassVar[tuple[str, ...]] = (
        "engagement_id",
        "task_id",
        "dispatch_id",
        "transition_id",
        "drain_id",
        "session_id",
        "released_by_decision_id",
    )

    def __post_init__(self) -> None:
        check_uuid(self.hold_id, "hold_id")
        if not isinstance(self.kind, HoldKind):
            raise ValueError("kind must be a HoldKind")
        check_time(self.opened_at, "opened_at")
        if not isinstance(self.detail, str) or not self.detail.strip():
            raise ValueError("detail must be a non-blank string")
        for name in self.SUBJECTS:
            check_uuid(getattr(self, name), name, optional=True)
        if (self.kind is HoldKind.DRAIN_PENDING) != (self.drain_id is not None):
            raise ValueError("drain_id is set exactly for a drain_pending hold")
        check_time(self.released_at, "released_at", optional=True)
        if (self.released_at is None) != (self.resolution is None):
            raise ValueError("released_at and resolution are set together")
        for name in ("resolution", "release_evidence"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{name} must be a non-blank string or None")

    @property
    def is_open(self) -> bool:
        """``True`` until the hold is released."""
        return self.released_at is None

    def released(
        self,
        at: datetime,
        resolution: str,
        *,
        evidence: str | None = None,
        decision_id: str | None = None,
    ) -> Self:
        """This hold, released at *at*."""
        return replace(
            self,
            released_at=at,
            resolution=resolution,
            release_evidence=evidence,
            released_by_decision_id=decision_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire and store form."""
        return {
            "hold_id": self.hold_id,
            "kind": self.kind.value,
            "opened_at": format_time(self.opened_at),
            "detail": self.detail,
            "engagement_id": self.engagement_id,
            "task_id": self.task_id,
            "dispatch_id": self.dispatch_id,
            "transition_id": self.transition_id,
            "drain_id": self.drain_id,
            "session_id": self.session_id,
            "released_at": optional_time(self.released_at),
            "resolution": self.resolution,
            "release_evidence": self.release_evidence,
            "released_by_decision_id": self.released_by_decision_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "hold"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            hold_id=read_uuid(document, "hold_id", what),
            kind=read_enum(document, "kind", HoldKind, what),
            opened_at=read_time(document, "opened_at", what),
            detail=read_str(document, "detail", what),
            engagement_id=read_optional_uuid(document, "engagement_id", what),
            task_id=read_optional_uuid(document, "task_id", what),
            dispatch_id=read_optional_uuid(document, "dispatch_id", what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            drain_id=read_optional_uuid(document, "drain_id", what),
            session_id=read_optional_uuid(document, "session_id", what),
            released_at=read_optional_time(document, "released_at", what),
            resolution=read_optional_str(document, "resolution", what),
            release_evidence=read_optional_str(document, "release_evidence", what),
            released_by_decision_id=read_optional_uuid(document, "released_by_decision_id", what),
        )
