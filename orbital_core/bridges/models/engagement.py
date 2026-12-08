"""Your ongoing work, bound to one Codex thread or opened for v1 compatibility (R1a-01)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    optional_time,
    read_enum,
    read_int,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)


class EngagementMode(StrEnum):
    """``bound``: one Codex thread, proven per mutating request by the relay's attestation;
    v1 submissions are refused (OD-2). ``compatibility``: no thread; the strict v1 wire
    contract is served, routed only to the existing selection."""

    BOUND = "bound"
    COMPATIBILITY = "compatibility"


@dataclass(frozen=True, slots=True)
class Engagement:
    """An engagement: created and closed only by your signed decisions; one open at a time.

    ``coordinator_credential_id`` names the current coordinator credential and
    ``credential_generation`` counts its rotations (1 for the credential issued at creation),
    so admission can record the authority a task was taken in under (section 8.1).
    """

    engagement_id: str
    mode: EngagementMode
    codex_thread_id: str | None
    workdir: str
    label: str | None
    coordinator_credential_id: str
    credential_generation: int
    created_at: datetime
    created_by_decision_id: str
    closed_at: datetime | None = None
    closed_by_decision_id: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "engagement_id",
            "mode",
            "codex_thread_id",
            "workdir",
            "label",
            "coordinator_credential_id",
            "credential_generation",
            "created_at",
            "created_by_decision_id",
            "closed_at",
            "closed_by_decision_id",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.engagement_id, "engagement_id")
        if not isinstance(self.mode, EngagementMode):
            raise ValueError("mode must be an EngagementMode")
        if self.mode is EngagementMode.BOUND:
            check_uuid(self.codex_thread_id, "a bound engagement's codex_thread_id")
        elif self.codex_thread_id is not None:
            raise ValueError("a compatibility engagement has no Codex thread")
        if not isinstance(self.workdir, str) or not self.workdir.startswith("/"):
            raise ValueError("workdir must be an absolute path")
        if self.label is not None and (not isinstance(self.label, str) or not self.label.strip()):
            raise ValueError("label must be a non-blank string or None")
        check_uuid(self.coordinator_credential_id, "coordinator_credential_id")
        generation = self.credential_generation
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise ValueError("credential_generation must be an integer of at least 1")
        check_time(self.created_at, "created_at")
        check_uuid(self.created_by_decision_id, "created_by_decision_id")
        check_time(self.closed_at, "closed_at", optional=True)
        check_uuid(self.closed_by_decision_id, "closed_by_decision_id", optional=True)
        if (self.closed_at is None) != (self.closed_by_decision_id is None):
            raise ValueError("closed_at and closed_by_decision_id are set together")

    @property
    def is_open(self) -> bool:
        """``True`` until a signed ``engagement_close`` was applied."""
        return self.closed_at is None

    def closed(self, at: datetime, decision_id: str) -> Self:
        """This engagement, closed at *at* by *decision_id*."""
        return replace(self, closed_at=at, closed_by_decision_id=decision_id)

    def rotated(self, credential_id: str) -> Self:
        """This engagement with a new coordinator credential."""
        return replace(
            self,
            coordinator_credential_id=credential_id,
            credential_generation=self.credential_generation + 1,
        )

    def summary(self) -> dict[str, Any]:
        """The engagement as the selection snapshot publishes it (section 7.6)."""
        return {
            "engagement_id": self.engagement_id,
            "mode": self.mode.value,
            "codex_thread_id": self.codex_thread_id,
            "workdir": self.workdir,
            "label": self.label,
            "created_at": format_time(self.created_at),
            "closed_at": optional_time(self.closed_at),
        }

    def to_dict(self) -> dict[str, Any]:
        """The full record, as the host store and the operator socket keep it."""
        return {
            "engagement_id": self.engagement_id,
            "mode": self.mode.value,
            "codex_thread_id": self.codex_thread_id,
            "workdir": self.workdir,
            "label": self.label,
            "coordinator_credential_id": self.coordinator_credential_id,
            "credential_generation": self.credential_generation,
            "created_at": format_time(self.created_at),
            "created_by_decision_id": self.created_by_decision_id,
            "closed_at": optional_time(self.closed_at),
            "closed_by_decision_id": self.closed_by_decision_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse :meth:`to_dict`'s form."""
        what = "engagement"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            engagement_id=read_uuid(document, "engagement_id", what),
            mode=read_enum(document, "mode", EngagementMode, what),
            codex_thread_id=read_optional_uuid(document, "codex_thread_id", what),
            workdir=read_str(document, "workdir", what),
            label=read_optional_str(document, "label", what),
            coordinator_credential_id=read_uuid(document, "coordinator_credential_id", what),
            credential_generation=read_int(document, "credential_generation", what),
            created_at=read_time(document, "created_at", what),
            created_by_decision_id=read_uuid(document, "created_by_decision_id", what),
            closed_at=read_optional_time(document, "closed_at", what),
            closed_by_decision_id=read_optional_uuid(document, "closed_by_decision_id", what),
        )
