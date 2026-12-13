"""Discovery of the continuity-aware API (R1a section 7.1, R1a-08) and of what R2 adds to it
(R2 section 7.1, R2-05)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    read_int,
    read_str,
    read_str_list,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)

TASKS_V1 = "tasks.v1"
SESSIONS_V1 = "sessions.v1"
ATTESTATION_V1 = "attestation.v1"
EVENTS_V1 = "events.v1"
"""A task's events: ``GET /v2/tasks/<id>/events`` and the events summary of a task read."""
REPLIES_V1 = "replies.v1"
"""Replies to a worker's questions and their receipts (``/v2/tasks/<id>/replies``), and a
submission's ``follow_up_of``."""
WORKER_REPORTS_V1 = "worker_reports.v1"
"""A submission's ``worker_reports`` and ``worker_skill``, the capsule's report fields, and the
worker's reports among the task's events."""
SKILLS_V1 = "skills.v1"
"""The engagement's skill installations (``/v2/skills/installations``) and a submission's
``codex_skill``."""

R1A_CAPABILITIES = (TASKS_V1, SESSIONS_V1, ATTESTATION_V1)
"""R1a's continuity-aware API: tasks, the selection and its sessions, requests, attestation."""
R2_CAPABILITIES = (EVENTS_V1, REPLIES_V1, WORKER_REPORTS_V1, SKILLS_V1)
"""What R2 adds to it."""


@dataclass(frozen=True, slots=True)
class Capabilities:
    """The body of ``GET /v2/capabilities``: the service, its API version and the names of
    what it offers.

    A client stops (``capability_missing``) when a name its call needs is absent: R1a's for
    every call, and R2's for the calls that use what they name; an R1 server answers ``/v2/``
    with a verified ``404``. Decoding follows D14: required keys are strict, unknown keys are
    ignored.
    """

    service: str
    api: int
    capabilities: tuple[str, ...]
    host_instance_id: str
    started_at: datetime

    SERVICE: ClassVar[str] = "orbital-bridge"
    API: ClassVar[int] = 2
    REQUIRED: ClassVar[tuple[str, ...]] = (
        "service",
        "api",
        "capabilities",
        "host_instance_id",
        "started_at",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.service, str) or not self.service:
            raise ValueError("service must be a non-empty string")
        if isinstance(self.api, bool) or not isinstance(self.api, int) or self.api < 1:
            raise ValueError("api must be a positive integer")
        if not isinstance(self.capabilities, tuple) or not all(
            isinstance(item, str) for item in self.capabilities
        ):
            raise ValueError("capabilities must be a tuple of strings")
        check_uuid(self.host_instance_id, "host_instance_id")
        check_time(self.started_at, "started_at")

    @classmethod
    def current(cls, host_instance_id: str, started_at: datetime) -> Self:
        """What this release's host service offers: R1a's names, then R2's."""
        return cls(
            cls.SERVICE,
            cls.API,
            (*R1A_CAPABILITIES, *R2_CAPABILITIES),
            host_instance_id,
            started_at,
        )

    def supports(self, capability: str) -> bool:
        """``True`` if *capability* is offered."""
        return capability in self.capabilities

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "service": self.service,
            "api": self.api,
            "capabilities": list(self.capabilities),
            "host_instance_id": self.host_instance_id,
            "started_at": format_time(self.started_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (D14)."""
        what = "capabilities"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            service=read_str(document, "service", what),
            api=read_int(document, "api", what),
            capabilities=tuple(read_str_list(document, "capabilities", what)),
            host_instance_id=read_uuid(document, "host_instance_id", what),
            started_at=read_time(document, "started_at", what),
        )
