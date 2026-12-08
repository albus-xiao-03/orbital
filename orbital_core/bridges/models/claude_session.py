"""A Claude conversation the engagement knows, resumable by its id (R1a section 6.2)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.session_state import SessionState
from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    optional_time,
    read_enum,
    read_optional_str,
    read_optional_time,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)


class SessionOrigin(StrEnum):
    """``created``: a fresh session ORBITAL started under your decision. ``adopted``: a
    conversation ORBITAL did not run, enrolled by your ``select_existing`` decision, whose
    history is pinned at enrollment."""

    CREATED = "created"
    ADOPTED = "adopted"


@dataclass(frozen=True, slots=True)
class ClaudeSession:
    """One Claude session of an engagement. Retained sessions consume no execution slot."""

    session_id: str
    engagement_id: str
    origin: SessionOrigin
    purpose: str | None
    state: SessionState
    created_at: datetime
    last_used_at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "session_id",
            "engagement_id",
            "origin",
            "purpose",
            "state",
            "created_at",
            "last_used_at",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.session_id, "session_id")
        check_uuid(self.engagement_id, "engagement_id")
        if not isinstance(self.origin, SessionOrigin):
            raise ValueError("origin must be a SessionOrigin")
        if self.purpose is not None and (
            not isinstance(self.purpose, str) or not self.purpose.strip()
        ):
            raise ValueError("purpose must be a non-blank string or None")
        if not isinstance(self.state, SessionState):
            raise ValueError("state must be a SessionState")
        check_time(self.created_at, "created_at")
        check_time(self.last_used_at, "last_used_at", optional=True)

    def with_state(self, state: SessionState) -> Self:
        """This session in *state*."""
        return replace(self, state=state)

    def used(self, at: datetime) -> Self:
        """This session, last used at *at*."""
        return replace(self, last_used_at=at)

    def to_dict(self) -> dict[str, Any]:
        """Wire and store form."""
        return {
            "session_id": self.session_id,
            "engagement_id": self.engagement_id,
            "origin": self.origin.value,
            "purpose": self.purpose,
            "state": self.state.value,
            "created_at": format_time(self.created_at),
            "last_used_at": optional_time(self.last_used_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse :meth:`to_dict`'s form."""
        what = "session"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            session_id=read_uuid(document, "session_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            origin=read_enum(document, "origin", SessionOrigin, what),
            purpose=read_optional_str(document, "purpose", what),
            state=read_enum(document, "state", SessionState, what),
            created_at=read_time(document, "created_at", what),
            last_used_at=read_optional_time(document, "last_used_at", what),
        )
