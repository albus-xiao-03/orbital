"""One connection or provider in the health board (plan R3 8.3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_time,
    optional_time,
    read_enum,
    read_optional_str,
    read_optional_time,
    read_str,
    require_keys,
    require_object,
)


class HealthComponent(StrEnum):
    """What one health entry measures. A healthy link never implies a signed-in provider, so
    the links and the providers are separate entries.

    * ``app_host``: the app's connection to the host; the app measures it itself, and the
      host never sends it.
    * ``host_launcher``, ``host_executor``, ``host_relay``: the host's component links.
    * ``codex_gateway_route``: the route from Codex to the agent gateway, as the relay checks
      it.
    * ``claude_availability``: Claude's observed availability (hooks, status line, metrics,
      authentication or API errors).
    * ``codex_availability``: Codex's (``account/read``, turn errors, rate-limit reads).
    """

    APP_HOST = "app_host"
    HOST_LAUNCHER = "host_launcher"
    HOST_EXECUTOR = "host_executor"
    HOST_RELAY = "host_relay"
    CODEX_GATEWAY_ROUTE = "codex_gateway_route"
    CLAUDE_AVAILABILITY = "claude_availability"
    CODEX_AVAILABILITY = "codex_availability"


class HealthState(StrEnum):
    """An entry's state: ``ok``; ``failing`` (the latest measurement failed); ``stale`` (past
    its freshness deadline); ``unknown`` (never measured)."""

    OK = "ok"
    FAILING = "failing"
    STALE = "stale"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class HealthItem:
    """A health entry: what was measured, the last success, the latest failure and its
    reason, the freshness deadline and how to reconnect (plan R3 8.3)."""

    component: HealthComponent
    state: HealthState
    measured: str
    last_success_at: datetime | None
    latest_failure_at: datetime | None
    latest_failure_reason: str | None
    fresh_until: datetime | None
    reconnect: str

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "component",
        "state",
        "measured",
        "last_success_at",
        "latest_failure_at",
        "latest_failure_reason",
        "fresh_until",
        "reconnect",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.component, HealthComponent):
            raise ValueError("health.component must be a HealthComponent")
        if not isinstance(self.state, HealthState):
            raise ValueError("health.state must be a HealthState")
        for name in ("measured", "reconnect"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"health.{name} must be a non-blank string")
        for name in ("last_success_at", "latest_failure_at", "fresh_until"):
            check_time(getattr(self, name), f"health.{name}", optional=True)
        reason = self.latest_failure_reason
        if reason is not None and not isinstance(reason, str):
            raise ValueError("health.latest_failure_reason must be a string or None")
        if (self.latest_failure_at is None) != (reason is None):
            raise ValueError("a failure is recorded with its time and its reason")
        if self.state is HealthState.FAILING and self.latest_failure_at is None:
            raise ValueError("a failing entry names its latest failure")
        if self.state is HealthState.OK and self.last_success_at is None:
            raise ValueError("an ok entry names its last success")
        if self.state is HealthState.UNKNOWN and (
            self.last_success_at is not None or self.latest_failure_at is not None
        ):
            raise ValueError("an unknown entry names no success and no failure")
        if self.state is HealthState.STALE and self.fresh_until is None:
            raise ValueError("a stale entry names the freshness deadline it passed")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "component": self.component.value,
            "state": self.state.value,
            "measured": self.measured,
            "last_success_at": optional_time(self.last_success_at),
            "latest_failure_at": optional_time(self.latest_failure_at),
            "latest_failure_reason": self.latest_failure_reason,
            "fresh_until": optional_time(self.fresh_until),
            "reconnect": self.reconnect,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "health"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            component=read_enum(document, "component", HealthComponent, what),
            state=read_enum(document, "state", HealthState, what),
            measured=read_str(document, "measured", what),
            last_success_at=read_optional_time(document, "last_success_at", what),
            latest_failure_at=read_optional_time(document, "latest_failure_at", what),
            latest_failure_reason=read_optional_str(document, "latest_failure_reason", what),
            fresh_until=read_optional_time(document, "fresh_until", what),
            reconnect=read_str(document, "reconnect", what),
        )
