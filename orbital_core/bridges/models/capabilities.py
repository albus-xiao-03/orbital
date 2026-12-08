"""Discovery of the continuity-aware API (R1a section 7.1, R1a-08)."""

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


@dataclass(frozen=True, slots=True)
class Capabilities:
    """The body of ``GET /v2/capabilities``.

    A continuity-aware client reads it before submitting and stops (``capability_missing``)
    when ``sessions.v1`` is absent; an R1 server answers ``/v2/`` with a verified ``404``.
    Decoding follows D14: required keys are strict, unknown keys are ignored.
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
        """What this release's host service offers."""
        return cls(
            cls.SERVICE,
            cls.API,
            (TASKS_V1, SESSIONS_V1, ATTESTATION_V1),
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
