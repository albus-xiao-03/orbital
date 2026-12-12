"""Shared pieces of worker reporting: the bounds, capability tokens, bearer parsing and the
payload check the worker socket applies (R2 sections 6.4, 6.6)."""

from __future__ import annotations

import base64
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Self

from orbital_core.bridges.models.event_class import DEFAULT_CONTROL_RESERVE, ReservePart
from orbital_core.bridges.models.event_kind import WORKER_KINDS, EventKind
from orbital_core.bridges.models.task_event import (
    DEFAULT_MAX_PAYLOAD,
    KIND_PAYLOAD_LIMITS,
    PayloadTooLargeError,
    payload_bytes,
    validate_payload,
)
from orbital_core.bridges.models.utils import sha256_hex
from orbital_core.bridges.utils import env_int

KIB = 1024
MIB = 1024 * KIB

TOKEN_BYTES = 32
"""A capability's random bytes (section 6.4), base64url without padding: 43 characters."""

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")

PROGRESS_EVENTS_PER_TASK = 500
"""Milestones per task (section 6.6)."""

OUTBOX_PROGRESS_SHARE = 4 * MIB
"""Progress not yet ingested, every task together (section 6.6): refused first."""

DRAIN_SECONDS = 10.0
"""How long requests admitted before the reporting cutoff have to finish (section 6.2)."""

ENVELOPE_BYTES = 512
"""Room for a stored event's envelope beside its payload: sequence, times, ids, names and
digest measure at most 403 bytes. A bound that must hold one event holds its payload bound
plus this."""

WORKER_REQUEST_BYTES = 256 * KIB
"""The worker socket's request limit: four times the largest payload bound accepted, so a
payload at its bound is framed even when sent in a longer JSON form."""

WORKER_CONNECTIONS = 8
"""The worker socket's connections (section 6.6); enforced from Phase 9."""

OUTBOX_VARIABLE = "ORBITAL_EXECUTOR_OUTBOX_LIMIT"
DEFAULT_OUTBOX_LIMIT = 16 * MIB
DEFAULT_PROGRESS_RATE = 30
DEFAULT_PROGRESS_BURST = 10
DEFAULT_PROGRESS_PER_TASK = 2 * MIB
DEFAULT_MAX_WAITERS = 4

_EVENT_VARIABLES: tuple[tuple[str, str, int, int, int | None], ...] = (
    # field, variable, default, lowest, highest (None: no upper bound)
    (
        "max_payload",
        "ORBITAL_EVENT_MAX_PAYLOAD",
        DEFAULT_MAX_PAYLOAD,
        KIND_PAYLOAD_LIMITS[EventKind.SKILL_LOADED],
        WORKER_REQUEST_BYTES // 4,
    ),
    ("progress_rate", "ORBITAL_EVENT_PROGRESS_RATE", DEFAULT_PROGRESS_RATE, 1, None),
    (
        "progress_burst",
        "ORBITAL_EVENT_PROGRESS_BURST",
        DEFAULT_PROGRESS_BURST,
        1,
        PROGRESS_EVENTS_PER_TASK,
    ),
    ("progress_per_task", "ORBITAL_EVENT_PROGRESS_PER_TASK", DEFAULT_PROGRESS_PER_TASK, 1, None),
    ("control_reserve", "ORBITAL_EVENT_CONTROL_RESERVE", DEFAULT_CONTROL_RESERVE, 1, None),
    ("max_waiters", "ORBITAL_EVENT_MAX_WAITERS", DEFAULT_MAX_WAITERS, 1, WORKER_CONNECTIONS),
)


@dataclass(frozen=True, slots=True)
class EventBounds:
    """The ``ORBITAL_EVENT_*`` bounds host and executor share (section 6.6), so both accept
    the same values.

    * ``max_payload``: a worker event's payload, canonical JSON bytes.
    * ``progress_rate``, ``progress_burst``: milestones per minute per task, and at once.
    * ``progress_per_task``: milestone bytes per task.
    * ``control_reserve``: one task's control reserve; its parts scale in proportion.
    * ``max_waiters``: waiting reads per credential or anchor (enforced from Phase 9).

    Each value has a range (``_EVENT_VARIABLES``), and two cross-checks make every bound
    reachable: the per-task progress bytes hold one milestone at the payload bound, and each
    part a worker kind draws on holds one event of that kind at its bound, both sized as
    delivered (:meth:`event_bytes`). Errors name the variable.
    """

    max_payload: int = DEFAULT_MAX_PAYLOAD
    progress_rate: int = DEFAULT_PROGRESS_RATE
    progress_burst: int = DEFAULT_PROGRESS_BURST
    progress_per_task: int = DEFAULT_PROGRESS_PER_TASK
    control_reserve: int = DEFAULT_CONTROL_RESERVE
    max_waiters: int = DEFAULT_MAX_WAITERS

    def __post_init__(self) -> None:
        for name, variable, _default, lowest, highest in _EVENT_VARIABLES:
            _check_range(getattr(self, name), variable, lowest, highest)
        milestone = self.event_bytes(EventKind.MILESTONE)
        if self.progress_per_task < milestone:
            raise ValueError(
                "ORBITAL_EVENT_PROGRESS_PER_TASK must hold one milestone at the payload bound: "
                f"at least {milestone} bytes, not {self.progress_per_task}"
            )
        for kind in sorted(WORKER_KINDS, key=lambda each: each.value):
            part = kind.part
            if part is None:
                continue
            needed = self.event_bytes(kind)
            if self.part_bytes(part) < needed:
                raise ValueError(
                    f"ORBITAL_EVENT_CONTROL_RESERVE is too small: its {part.value} part "
                    f"({self.part_bytes(part)} bytes) must hold one {kind.value} event "
                    f"at its bound ({needed} bytes)"
                )

    def part_bytes(self, part: ReservePart) -> int:
        """*part*'s size in this reserve: its default, scaled with the reserve."""
        return part.default_bytes * self.control_reserve // DEFAULT_CONTROL_RESERVE

    def event_bytes(self, kind: EventKind) -> int:
        """The largest *kind* event as delivered: its payload bound (its own, when below the
        general one) and the envelope's allowance."""
        own = KIND_PAYLOAD_LIMITS.get(kind, self.max_payload)
        return min(own, self.max_payload) + ENVELOPE_BYTES

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """The bounds the environment sets; raises ``ValueError`` naming the variable."""
        return cls(**_event_values(env))


@dataclass(frozen=True, slots=True)
class ReportBounds(EventBounds):
    """The executor's reporting bounds: the shared ones, and ``outbox_limit`` (the outbox,
    every unfinished stream's reserve included; ``ORBITAL_EXECUTOR_OUTBOX_LIMIT``), at least
    the progress share and one control reserve (section 6.6)."""

    outbox_limit: int = DEFAULT_OUTBOX_LIMIT

    def __post_init__(self) -> None:
        EventBounds.__post_init__(self)
        _check_range(self.outbox_limit, OUTBOX_VARIABLE, 1, None)
        smallest = OUTBOX_PROGRESS_SHARE + self.control_reserve
        if self.outbox_limit < smallest:
            raise ValueError(
                f"{OUTBOX_VARIABLE} must hold the progress share and one control reserve: "
                f"at least {smallest} bytes, not {self.outbox_limit}"
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """The bounds the environment sets; raises ``ValueError`` naming the variable."""
        outbox_limit = env_int(env, OUTBOX_VARIABLE, DEFAULT_OUTBOX_LIMIT)
        return cls(**_event_values(env), outbox_limit=outbox_limit)


def _event_values(env: Mapping[str, str]) -> dict[str, int]:
    return {
        name: env_int(env, variable, default)
        for name, variable, default, _lowest, _highest in _EVENT_VARIABLES
    }


def _check_range(value: object, variable: str, lowest: int, highest: int | None) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{variable} must be an integer")
    if value < lowest or (highest is not None and value > highest):
        span = f"between {lowest} and {highest}" if highest is not None else f"at least {lowest}"
        raise ValueError(f"{variable} must be {span}, not {value}")


def new_capability() -> tuple[str, str]:
    """A fresh capability and its SHA-256: only the digest is ever stored (section 6.4)."""
    token = base64.urlsafe_b64encode(secrets.token_bytes(TOKEN_BYTES)).rstrip(b"=").decode()
    return token, token_digest(token)


def token_digest(token: str) -> str:
    return sha256_hex(token.encode("ascii"))


def read_bearer(header: str | None) -> str | None:
    """The capability an ``Authorization: Bearer`` header carries, or ``None`` when the header
    is absent or not a well-formed capability."""
    if header is None:
        return None
    scheme, _, token = header.partition(" ")
    if scheme != "Bearer" or not TOKEN_PATTERN.fullmatch(token):
        return None
    return token


def check_worker_payload(kind: EventKind, payload: object, bounds: EventBounds) -> dict[str, Any]:
    """*payload* checked as the worker socket takes it: a worker kind, its schema, its own
    bound and the configured general bound. Raises :class:`PayloadTooLargeError` (413) or
    ``ValueError`` (400)."""
    if kind not in WORKER_KINDS:
        raise ValueError(f"the worker socket does not take {kind.value} events")
    document = validate_payload(kind, payload)
    if payload_bytes(document) > bounds.max_payload:
        raise PayloadTooLargeError(
            f"a worker event's payload is at most {bounds.max_payload} bytes"
        )
    return document


def stored_document(
    task_id: str, event_id: str, kind: EventKind, payload: dict[str, Any]
) -> dict[str, Any]:
    """What the outbox keeps of a worker event: exactly what the worker sent."""
    return {"task_id": task_id, "event_id": event_id, "kind": kind.value, "payload": payload}
