"""One provider's usage display: its readings kept apart, each with its scope, unit, source and
freshness (plan R3 8.1). Percentages travel in basis points (hundredths of a percent)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    optional_time,
    read_bool,
    read_enum,
    read_list,
    read_object,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    require_keys,
    require_object,
)
from orbital_core.host.messages.hello import Agent

FULL_BP = 10_000
"""100 percent in basis points."""


class ReadingKind(StrEnum):
    """The three readings, never mixed: tokens consumed, the account's remaining allowance,
    and the context window's occupancy (capacity, never shown as allowance)."""

    SESSION_TOKENS = "session_tokens"
    ALLOWANCE = "allowance"
    CONTEXT = "context"


class UsageScope(StrEnum):
    """What a reading covers."""

    ACCOUNT_WINDOW = "account_window"
    SESSION = "session"
    THREAD = "thread"
    TURN = "turn"
    TASK = "task"
    SUBAGENT = "subagent"


class UsageUnit(StrEnum):
    """A reading's unit: tokens, or a percentage in basis points."""

    TOKENS = "tokens"
    PERCENT_BP = "percent_bp"


class UsageSource(StrEnum):
    """Where a reading comes from (plan R3 8.1's source columns).

    * ``transcript_usage``: the provider's ``usage`` on each response, from the transcript.
    * ``result_usage``: ``result.usage`` in print mode (subagents excluded).
    * ``otel``: OpenTelemetry counters, a cross-check, always estimated.
    * ``statusline``: the status line's ``rate_limits`` or ``context_window``.
    * ``thread_token_usage``: Codex's ``thread/tokenUsage/updated``.
    * ``account_rate_limits``: Codex's ``account/rateLimits/read`` and ``/updated``.
    """

    TRANSCRIPT_USAGE = "transcript_usage"
    RESULT_USAGE = "result_usage"
    OTEL = "otel"
    STATUSLINE = "statusline"
    THREAD_TOKEN_USAGE = "thread_token_usage"  # noqa: S105 - a source's name, not a token
    ACCOUNT_RATE_LIMITS = "account_rate_limits"


def _check_count(value: object, what: str) -> None:
    if value is not None:
        check_non_negative_int(value, what)


def _check_bp(value: object, what: str) -> None:
    if value is not None:
        check_non_negative_int(value, what)
        if isinstance(value, int) and value > FULL_BP:
            raise ValueError(f"{what} must be at most {FULL_BP} basis points")


@dataclass(frozen=True, slots=True)
class Freshness:
    """When a value was observed and until when it is fresh.

    Past ``fresh_until`` the value stays with its time and ``stale`` is true, with the reason
    (``reset_passed``, for instance). ``unavailable_reason`` says why there is no value at all
    (the plan's "unavailable for this plan"); a missing value is never shown as zero.
    """

    observed_at: datetime | None
    fresh_until: datetime | None
    stale: bool
    stale_reason: str | None
    unavailable_reason: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "observed_at",
        "fresh_until",
        "stale",
        "stale_reason",
        "unavailable_reason",
    )

    def __post_init__(self) -> None:
        check_time(self.observed_at, "freshness.observed_at", optional=True)
        check_time(self.fresh_until, "freshness.fresh_until", optional=True)
        if not isinstance(self.stale, bool):
            raise ValueError("freshness.stale must be a boolean")
        for name in ("stale_reason", "unavailable_reason"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"freshness.{name} must be a string or None")
        if self.stale_reason is not None and not self.stale:
            raise ValueError("freshness.stale_reason is given only for a stale value")
        if (self.observed_at is None) != (self.unavailable_reason is not None):
            raise ValueError("a value is either observed or unavailable with a reason")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "observed_at": optional_time(self.observed_at),
            "fresh_until": optional_time(self.fresh_until),
            "stale": self.stale,
            "stale_reason": self.stale_reason,
            "unavailable_reason": self.unavailable_reason,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "freshness"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            observed_at=read_optional_time(document, "observed_at", what),
            fresh_until=read_optional_time(document, "fresh_until", what),
            stale=read_bool(document, "stale", what),
            stale_reason=read_optional_str(document, "stale_reason", what),
            unavailable_reason=read_optional_str(document, "unavailable_reason", what),
        )


@dataclass(frozen=True, slots=True)
class TokenCounts:
    """Tokens consumed in a reading's scope; each count is ``None`` when the source has none."""

    total: int | None
    latest: int | None
    input: int | None
    output: int | None
    cache_read: int | None
    cache_creation: int | None
    reasoning: int | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "total",
        "latest",
        "input",
        "output",
        "cache_read",
        "cache_creation",
        "reasoning",
    )

    def __post_init__(self) -> None:
        for name in self.REQUIRED:
            _check_count(getattr(self, name), f"tokens.{name}")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {name: getattr(self, name) for name in self.REQUIRED}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "tokens"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(*(read_optional_int(document, name, what) for name in cls.REQUIRED))


@dataclass(frozen=True, slots=True)
class Allowance:
    """One account window's remaining allowance: the window (its provider label, such as
    ``five_hour``, and its length in minutes), the share used and remaining (``remaining_bp``
    is 10000 - ``used_bp``), and when it resets. A passed reset time never shows as
    replenished: the reading goes stale instead."""

    window: str | None
    window_minutes: int | None
    used_bp: int | None
    remaining_bp: int | None
    resets_at: datetime | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "window",
        "window_minutes",
        "used_bp",
        "remaining_bp",
        "resets_at",
    )

    def __post_init__(self) -> None:
        if self.window is not None and (not isinstance(self.window, str) or not self.window):
            raise ValueError("allowance.window must be a non-empty string or None")
        _check_count(self.window_minutes, "allowance.window_minutes")
        _check_bp(self.used_bp, "allowance.used_bp")
        _check_bp(self.remaining_bp, "allowance.remaining_bp")
        if (self.used_bp is None) != (self.remaining_bp is None):
            raise ValueError("allowance.remaining_bp is shown exactly with used_bp")
        if (
            self.used_bp is not None
            and self.remaining_bp is not None
            and self.used_bp + self.remaining_bp != FULL_BP
        ):
            raise ValueError("allowance.remaining_bp must be 10000 - used_bp")
        check_time(self.resets_at, "allowance.resets_at", optional=True)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "window": self.window,
            "window_minutes": self.window_minutes,
            "used_bp": self.used_bp,
            "remaining_bp": self.remaining_bp,
            "resets_at": optional_time(self.resets_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "allowance"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            window=read_optional_str(document, "window", what),
            window_minutes=read_optional_int(document, "window_minutes", what),
            used_bp=read_optional_int(document, "used_bp", what),
            remaining_bp=read_optional_int(document, "remaining_bp", what),
            resets_at=read_optional_time(document, "resets_at", what),
        )


@dataclass(frozen=True, slots=True)
class ContextOccupancy:
    """The context window's occupancy for a session and its model: the share used, the
    window's size and the last turn's input tokens."""

    used_bp: int | None
    window_tokens: int | None
    last_input_tokens: int | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("used_bp", "window_tokens", "last_input_tokens")

    def __post_init__(self) -> None:
        _check_bp(self.used_bp, "context.used_bp")
        _check_count(self.window_tokens, "context.window_tokens")
        _check_count(self.last_input_tokens, "context.last_input_tokens")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "used_bp": self.used_bp,
            "window_tokens": self.window_tokens,
            "last_input_tokens": self.last_input_tokens,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "context"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(*(read_optional_int(document, name, what) for name in cls.REQUIRED))


@dataclass(frozen=True, slots=True)
class UsageReading:
    """One reading, with exactly one of ``tokens``, ``allowance`` or ``context``, by its kind.

    ``scope_id`` names the scope (a session, thread, turn, task or subagent id, or the
    account window's label). A subagent's reading names its parent (``parent_scope_id``) and
    whether it is already added to the parent's total. ``estimated`` labels a cross-check
    source, ``partial`` a figure that covers only part of its scope, and ``segment`` counts
    the restarts of a cumulative counter stitched per session.
    """

    reading: ReadingKind
    scope: UsageScope
    scope_id: str | None
    parent_scope_id: str | None
    added_to_parent: bool | None
    unit: UsageUnit
    source: UsageSource
    estimated: bool
    partial: bool
    segment: int | None
    freshness: Freshness
    tokens: TokenCounts | None
    allowance: Allowance | None
    context: ContextOccupancy | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "reading",
        "scope",
        "scope_id",
        "parent_scope_id",
        "added_to_parent",
        "unit",
        "source",
        "estimated",
        "partial",
        "segment",
        "freshness",
        "tokens",
        "allowance",
        "context",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.reading, ReadingKind):
            raise ValueError("reading.reading must be a ReadingKind")
        if not isinstance(self.scope, UsageScope):
            raise ValueError("reading.scope must be a UsageScope")
        if not isinstance(self.unit, UsageUnit):
            raise ValueError("reading.unit must be a UsageUnit")
        if not isinstance(self.source, UsageSource):
            raise ValueError("reading.source must be a UsageSource")
        for name in ("scope_id", "parent_scope_id"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value):
                raise ValueError(f"reading.{name} must be a non-empty string or None")
        if self.added_to_parent is not None and not isinstance(self.added_to_parent, bool):
            raise ValueError("reading.added_to_parent must be a boolean or None")
        if (self.parent_scope_id is None) != (self.added_to_parent is None):
            raise ValueError("reading.added_to_parent is given exactly with parent_scope_id")
        for name in ("estimated", "partial"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"reading.{name} must be a boolean")
        _check_count(self.segment, "reading.segment")
        if not isinstance(self.freshness, Freshness):
            raise ValueError("reading.freshness must be Freshness")
        values = {
            ReadingKind.SESSION_TOKENS: (self.tokens, TokenCounts),
            ReadingKind.ALLOWANCE: (self.allowance, Allowance),
            ReadingKind.CONTEXT: (self.context, ContextOccupancy),
        }
        for kind, (value, expected) in values.items():
            if kind is self.reading:
                if not isinstance(value, expected):
                    raise ValueError(f"a {kind} reading carries its {expected.__name__}")
            elif value is not None:
                raise ValueError(f"a {self.reading} reading carries no {expected.__name__}")
        expected_unit = UsageUnit.TOKENS
        if self.reading is not ReadingKind.SESSION_TOKENS:
            expected_unit = UsageUnit.PERCENT_BP
        if self.unit is not expected_unit:
            raise ValueError(f"a {self.reading} reading is in {expected_unit}")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reading": self.reading.value,
            "scope": self.scope.value,
            "scope_id": self.scope_id,
            "parent_scope_id": self.parent_scope_id,
            "added_to_parent": self.added_to_parent,
            "unit": self.unit.value,
            "source": self.source.value,
            "estimated": self.estimated,
            "partial": self.partial,
            "segment": self.segment,
            "freshness": self.freshness.to_dict(),
            "tokens": None if self.tokens is None else self.tokens.to_dict(),
            "allowance": None if self.allowance is None else self.allowance.to_dict(),
            "context": None if self.context is None else self.context.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "reading"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        added = document["added_to_parent"]
        if added is not None and not isinstance(added, bool):
            raise ValueError("reading.added_to_parent must be true, false or null")
        tokens = read_optional_object(document, "tokens", what)
        allowance = read_optional_object(document, "allowance", what)
        context = read_optional_object(document, "context", what)
        return cls(
            reading=read_enum(document, "reading", ReadingKind, what),
            scope=read_enum(document, "scope", UsageScope, what),
            scope_id=read_optional_str(document, "scope_id", what),
            parent_scope_id=read_optional_str(document, "parent_scope_id", what),
            added_to_parent=added,
            unit=read_enum(document, "unit", UsageUnit, what),
            source=read_enum(document, "source", UsageSource, what),
            estimated=read_bool(document, "estimated", what),
            partial=read_bool(document, "partial", what),
            segment=read_optional_int(document, "segment", what),
            freshness=Freshness.from_dict(read_object(document, "freshness", what)),
            tokens=None if tokens is None else TokenCounts.from_dict(tokens),
            allowance=None if allowance is None else Allowance.from_dict(allowance),
            context=None if context is None else ContextOccupancy.from_dict(context),
        )


@dataclass(frozen=True, slots=True)
class UsageView:
    """The snapshot's ``usage`` entries and the ``usage`` status item: one provider's
    readings, each complete with its source, scope, unit and freshness."""

    provider: Agent
    readings: tuple[UsageReading, ...]

    REQUIRED: ClassVar[tuple[str, ...]] = ("provider", "readings")

    def __post_init__(self) -> None:
        if not isinstance(self.provider, Agent):
            raise ValueError("usage.provider must be an Agent")
        if not isinstance(self.readings, tuple) or not all(
            isinstance(item, UsageReading) for item in self.readings
        ):
            raise ValueError("usage.readings must be a tuple of UsageReading")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "provider": self.provider.value,
            "readings": [item.to_dict() for item in self.readings],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "usage"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            provider=read_enum(document, "provider", Agent, what),
            readings=tuple(
                UsageReading.from_dict(item) for item in read_list(document, "readings", what)
            ),
        )
