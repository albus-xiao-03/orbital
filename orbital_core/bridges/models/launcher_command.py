"""Commands the host sends to the launcher on ``/l1/`` and the launcher's receipts (§7.4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.time_bound import ExchangeMeasurement
from orbital_core.bridges.models.utils import (
    check_uuid,
    is_epoch,
    read_enum,
    read_int,
    read_object,
    read_optional_object,
    read_optional_str,
    read_str,
    read_uuid,
    require_exact_keys,
    require_object,
)


class LauncherCommandKind(StrEnum):
    """The launcher's commands, each idempotent by its command id."""

    OPEN_DISPATCH = "open_dispatch"
    START = "start"
    FREEZE = "freeze"
    TERMINATE = "terminate"
    SET_DEADLINE = "set_deadline"
    ABORT_TRANSITION = "abort_transition"
    DRAIN_SESSION = "drain_session"
    REVOKE_DRAIN = "revoke_drain"
    CLOSE_DISPATCH = "close_dispatch"
    # R2 (sections 7.2 and 8.1): the engagement's worker plugin, written by the launcher from
    # its release copy, and an external installation you enrol instead, hashed by the launcher.
    REGISTER_ENGAGEMENT = "register_engagement"
    ENROLL_SKILL = "enroll_skill"
    # R3 (section 6.2, D11): the interactive process's start, the operator's bytes and window
    # size, and the engagement's mode, each applied by the launcher's interactive owner.
    TERMINAL_START = "terminal_start"
    TERMINAL_INPUT = "terminal_input"
    TERMINAL_RESIZE = "terminal_resize"
    SET_MODE = "set_mode"


class ReceiptState(StrEnum):
    """What a component recorded for a command.

    ``applied``; ``applying`` (recorded as begun, outcome not yet final); ``not_applied``
    with its reason (``stale_fence``, ``epoch_superseded``, ``drain_revoked``, ``admitted``,
    and for a terminal command ``target_ended``, ``window_passed`` or ``slot_busy``, ...);
    ``refused`` with its reason (``deadline_reached``, ``dispatch_consumed``,
    ``cutoff_passed``, ...); ``revoked`` (a drain revoked before it began);
    ``not_propagated`` (an extension whose preparation was not answered in time);
    ``application_unknown`` (R3: a terminal write recorded as intended whose outcome a crash
    lost; its bytes are never written again).
    """

    APPLIED = "applied"
    APPLYING = "applying"
    NOT_APPLIED = "not_applied"
    REFUSED = "refused"
    REVOKED = "revoked"
    NOT_PROPAGATED = "not_propagated"
    APPLICATION_UNKNOWN = "application_unknown"

    @property
    def is_final(self) -> bool:
        """``True`` unless the command is still being applied."""
        return self is not ReceiptState.APPLYING


@dataclass(frozen=True, slots=True)
class HostClockStamp:
    """What every command and lease carries for the component's time bound (D29): the host
    clock's error bound and its measurement of the previous exchange, if any."""

    error_bound_ns: int
    measurement: ExchangeMeasurement | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"error_bound_ns", "measurement"})

    def __post_init__(self) -> None:
        value = self.error_bound_ns
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("error_bound_ns must be an integer of at least 0")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "error_bound_ns": self.error_bound_ns,
            "measurement": None if self.measurement is None else self.measurement.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "clock"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        measurement = read_optional_object(document, "measurement", what)
        return cls(
            read_int(document, "error_bound_ns", what),
            None if measurement is None else ExchangeMeasurement.from_dict(measurement),
        )


@dataclass(frozen=True, slots=True)
class LauncherCommand:
    """One instruction to the launcher: id, sequence and the receiver's epoch (section 6.1)."""

    command_id: str
    sequence: int
    epoch: str
    kind: LauncherCommandKind
    payload: dict[str, Any]
    clock: HostClockStamp

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"command_id", "sequence", "epoch", "kind", "payload", "clock"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.command_id, "command_id")
        seq = self.sequence
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError("sequence must be a positive integer")
        if not is_epoch(self.epoch):
            raise ValueError("epoch must be an authorization epoch")
        if not isinstance(self.kind, LauncherCommandKind):
            raise ValueError("kind must be a LauncherCommandKind")
        if not isinstance(self.payload, dict):
            raise ValueError("payload must be a JSON object")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "command_id": self.command_id,
            "sequence": self.sequence,
            "epoch": self.epoch,
            "kind": self.kind.value,
            "payload": self.payload,
            "clock": self.clock.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the envelope; the payload is the command kind's to parse."""
        what = "command"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "command_id", what),
            read_int(document, "sequence", what),
            read_str(document, "epoch", what),
            read_enum(document, "kind", LauncherCommandKind, what),
            dict(read_object(document, "payload", what)),
            HostClockStamp.from_dict(read_object(document, "clock", what)),
        )


@dataclass(frozen=True, slots=True)
class CommandReceipt:
    """A component's durable answer to one command, returned again for every copy of it."""

    command_id: str
    kind: str
    state: ReceiptState
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    KEYS: ClassVar[frozenset[str]] = frozenset({"command_id", "kind", "state", "reason", "detail"})

    def __post_init__(self) -> None:
        check_uuid(self.command_id, "command_id")
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError("kind must be a non-empty string")
        if not isinstance(self.state, ReceiptState):
            raise ValueError("state must be a ReceiptState")
        needs_reason = self.state in {ReceiptState.NOT_APPLIED, ReceiptState.REFUSED}
        if needs_reason != (self.reason is not None):
            raise ValueError(
                f"a {self.state} receipt {'needs' if needs_reason else 'has no'} reason"
            )
        if not isinstance(self.detail, dict):
            raise ValueError("detail must be a JSON object")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "command_id": self.command_id,
            "kind": self.kind,
            "state": self.state.value,
            "reason": self.reason,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "receipt"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "command_id", what),
            read_str(document, "kind", what),
            read_enum(document, "state", ReceiptState, what),
            read_optional_str(document, "reason", what),
            dict(read_object(document, "detail", what)),
        )
