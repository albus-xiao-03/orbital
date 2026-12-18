"""A command's outcome: its state and its history, the commitment, and each command's own facts
(Stop's stages per side, Abort activation's three outcomes, an extension's outcome, byte
counts, discarded writes, the relay's record, a started turn, a rendered decision document)
(plan R3 6.6, 6.7, 6.10, 9.2)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from itertools import pairwise
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.selection_transition import TargetProcess
from orbital_core.bridges.models.stop_stage import StopStage
from orbital_core.bridges.models.task_record import DeadlineExtension
from orbital_core.bridges.models.terminal_stop_outcome import TerminalStopOutcome
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    is_task_id,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_enum,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_sha256,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
    sha256_hex,
)
from orbital_core.bridges.utils import decode_base64, encode_base64
from orbital_core.host.messages.command_request import CommandName, Fence, StopTarget

_REASON = re.compile(r"[a-z][a-z0-9_]*")


class CommandState(StrEnum):
    """A command's state (plan R3 6.10): ``queued`` (the host recorded it), ``denied``
    (refused before commitment), ``committed`` (the host's irrevocable decision), then at
    the endpoint ``applied``, ``not_applied`` or ``application_unknown``. States only move
    forward; an unknown application is settled by the outcome query."""

    QUEUED = "queued"
    DENIED = "denied"
    COMMITTED = "committed"
    APPLIED = "applied"
    NOT_APPLIED = "not_applied"
    APPLICATION_UNKNOWN = "application_unknown"


NEXT_STATES: dict[CommandState, frozenset[CommandState]] = {
    CommandState.QUEUED: frozenset({CommandState.DENIED, CommandState.COMMITTED}),
    CommandState.COMMITTED: frozenset(
        {CommandState.APPLIED, CommandState.NOT_APPLIED, CommandState.APPLICATION_UNKNOWN}
    ),
    CommandState.APPLICATION_UNKNOWN: frozenset({CommandState.APPLIED, CommandState.NOT_APPLIED}),
    CommandState.DENIED: frozenset(),
    CommandState.APPLIED: frozenset(),
    CommandState.NOT_APPLIED: frozenset(),
}
"""The states each state may move to."""

COMMITTED_STATES = frozenset(
    {
        CommandState.COMMITTED,
        CommandState.APPLIED,
        CommandState.NOT_APPLIED,
        CommandState.APPLICATION_UNKNOWN,
    }
)
"""The states of a committed command, which carries its commitment."""

FINAL_STATES = frozenset(state for state, following in NEXT_STATES.items() if not following)
"""The states a command never leaves: ``denied``, ``applied`` and ``not_applied``."""

_REASONED = frozenset({CommandState.DENIED, CommandState.NOT_APPLIED})
_UNREASONED = frozenset({CommandState.QUEUED, CommandState.COMMITTED, CommandState.APPLIED})


class Endpoint(StrEnum):
    """Where a command is applied: the host itself, the launcher, the exec service or the
    relay, each recording its outcome under the command's request id."""

    HOST = "host"
    LAUNCHER = "launcher"
    EXECUTOR = "executor"
    RELAY = "relay"


class SideExit(StrEnum):
    """What is known of a side's exit: ``confirmed`` (the Claude process's cgroup is empty;
    the exec service reaped every tool process), or ``unknown`` (signals were delivered but
    no exit can be confirmed; ``leftover_running`` holds)."""

    CONFIRMED = "confirmed"
    UNKNOWN = "unknown"


class ExitCause(StrEnum):
    """What ended a side's processes, by the evidence: ``stop`` (after the Stop's recorded
    intent and delivered first signal), ``own_exit`` (before any signal: the Stop is then
    ``not_applied: target_ended``), or ``unknown`` (a crash left no record of which action
    ended them: "stopped by: unknown")."""

    STOP = "stop"
    OWN_EXIT = "own_exit"
    UNKNOWN = "unknown"


class RelayCommandState(StrEnum):
    """The relay's record of a command: ``intended`` until its effect is known, then once
    ``applied``, ``not_applied`` or ``application_unknown``."""

    INTENDED = "intended"
    APPLIED = "applied"
    NOT_APPLIED = "not_applied"
    APPLICATION_UNKNOWN = "application_unknown"


STAGE_ORDER: dict[StopStage, int] = {
    StopStage.ORDERED: 0,
    StopStage.ACCEPTED: 1,
    StopStage.INPUT_FENCED: 2,
    StopStage.SIGNAL_DELIVERED: 3,
    StopStage.EXIT_UNKNOWN: 4,
    StopStage.EXIT_CONFIRMED: 5,
}
"""Stop's stages in the order a side reaches them; an exit first unknown may be confirmed
later."""


def _check_reason(state: CommandState, reason: object, what: str) -> None:
    if reason is not None and (not isinstance(reason, str) or not _REASON.fullmatch(reason)):
        raise ValueError(f"{what} must be a snake_case reason")
    if state in _REASONED and reason is None:
        raise ValueError(f"a command in the state {state} records its reason ({what})")
    if state in _UNREASONED and reason is not None:
        raise ValueError(f"a command in the state {state} has no reason ({what})")


def _check_enum(value: object, kind: type[StrEnum], what: str) -> None:
    if not isinstance(value, kind):
        raise ValueError(f"{what} must be a {kind.__name__}")


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """A state the command reached, when, and its reason."""

    state: CommandState
    at: datetime
    reason: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("state", "at", "reason")

    def __post_init__(self) -> None:
        _check_enum(self.state, CommandState, "history.state")
        check_time(self.at, "history.at")
        _check_reason(self.state, self.reason, "history.reason")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"state": self.state.value, "at": format_time(self.at), "reason": self.reason}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "history"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            state=read_enum(document, "state", CommandState, what),
            at=read_time(document, "at", what),
            reason=read_optional_str(document, "reason", what),
        )


@dataclass(frozen=True, slots=True)
class Commitment:
    """The host's commitment: the action, the digest of its payload and the target fence it
    binds (``None`` for a command without a fence), and when."""

    action: str
    payload_sha256: str
    fence: Fence | None
    at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = ("action", "payload_sha256", "fence", "at")

    def __post_init__(self) -> None:
        if not isinstance(self.action, str) or not self.action.strip():
            raise ValueError("committed.action must be a non-blank string")
        if not is_sha256(self.payload_sha256):
            raise ValueError("committed.payload_sha256 must be a lowercase hex SHA-256 digest")
        if self.fence is not None and not isinstance(self.fence, Fence):
            raise ValueError("committed.fence must be a Fence or None")
        check_time(self.at, "committed.at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "action": self.action,
            "payload_sha256": self.payload_sha256,
            "fence": None if self.fence is None else self.fence.to_dict(),
            "at": format_time(self.at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "committed"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        fence = read_optional_object(document, "fence", what)
        return cls(
            action=read_str(document, "action", what),
            payload_sha256=read_sha256(document, "payload_sha256", what),
            fence=None if fence is None else Fence.from_dict(fence),
            at=read_time(document, "at", what),
        )


@dataclass(frozen=True, slots=True)
class StageMark:
    """A Stop stage a side reached, and when."""

    stage: StopStage
    at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = ("stage", "at")

    def __post_init__(self) -> None:
        _check_enum(self.stage, StopStage, "stage.stage")
        check_time(self.at, "stage.at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"stage": self.stage.value, "at": format_time(self.at)}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "stage"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            stage=read_enum(document, "stage", StopStage, what),
            at=read_time(document, "at", what),
        )


@dataclass(frozen=True, slots=True)
class StopSide:
    """One side of a Stop: the Claude process (the launcher) or the turn's tools (the exec
    service), each with its own stage.

    ``stages`` lists every stage reached, in order, from ``ordered``; ``stage`` is the
    latest. R2's per-side facts sit beside them: ``intent_at`` is the ``accepted`` stage's
    time and ``first_signal_at`` the ``signal_delivered`` stage's. A confirmed exit has its
    time and its cause; an exit recorded apart, after a crash, is confirmed without the
    ``exit_confirmed`` stage, its cause ``unknown``.
    """

    stage: StopStage | None
    stages: tuple[StageMark, ...]
    intent_at: datetime | None
    first_signal_at: datetime | None
    exit: SideExit | None
    exit_at: datetime | None
    cause: ExitCause | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "stage",
        "stages",
        "intent_at",
        "first_signal_at",
        "exit",
        "exit_at",
        "cause",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.stages, tuple) or not all(
            isinstance(mark, StageMark) for mark in self.stages
        ):
            raise ValueError("side.stages must be a tuple of StageMark")
        for earlier, later in pairwise(self.stages):
            if STAGE_ORDER[later.stage] <= STAGE_ORDER[earlier.stage] or later.at < earlier.at:
                raise ValueError("side.stages lists each stage once, in order and in time")
        if self.stages and self.stages[0].stage is not StopStage.ORDERED:
            raise ValueError("side.stages starts with ordered")
        latest = self.stages[-1].stage if self.stages else None
        if self.stage is not latest:
            raise ValueError("side.stage must be the latest of side.stages")
        marks = {mark.stage: mark.at for mark in self.stages}
        check_time(self.intent_at, "side.intent_at", optional=True)
        check_time(self.first_signal_at, "side.first_signal_at", optional=True)
        if self.intent_at != marks.get(StopStage.ACCEPTED):
            raise ValueError("side.intent_at must be the accepted stage's time")
        if self.first_signal_at != marks.get(StopStage.SIGNAL_DELIVERED):
            raise ValueError("side.first_signal_at must be the signal_delivered stage's time")
        self._check_exit(marks)

    def _check_exit(self, marks: Mapping[StopStage, datetime]) -> None:
        if self.exit is not None:
            _check_enum(self.exit, SideExit, "side.exit")
        if self.cause is not None:
            _check_enum(self.cause, ExitCause, "side.cause")
        check_time(self.exit_at, "side.exit_at", optional=True)
        confirmed = self.exit is SideExit.CONFIRMED
        if confirmed != (self.exit_at is not None) or confirmed != (self.cause is not None):
            raise ValueError("a confirmed exit, and only one, has its time and its cause")
        if StopStage.EXIT_CONFIRMED in marks and not confirmed:
            raise ValueError("an exit_confirmed side has a confirmed exit")
        if self.stage is StopStage.EXIT_UNKNOWN and self.exit is not SideExit.UNKNOWN:
            raise ValueError("an exit_unknown side has an unknown exit")
        if self.cause is ExitCause.STOP and self.first_signal_at is None:
            raise ValueError("a side ended by the Stop had its first signal delivered")
        if self.cause is ExitCause.OWN_EXIT and self.first_signal_at is not None:
            raise ValueError("a side that ended on its own did so before any signal")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "stage": None if self.stage is None else self.stage.value,
            "stages": [mark.to_dict() for mark in self.stages],
            "intent_at": optional_time(self.intent_at),
            "first_signal_at": optional_time(self.first_signal_at),
            "exit": None if self.exit is None else self.exit.value,
            "exit_at": optional_time(self.exit_at),
            "cause": None if self.cause is None else self.cause.value,
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "side") -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            stage=read_optional_enum(document, "stage", StopStage, what),
            stages=tuple(StageMark.from_dict(mark) for mark in read_list(document, "stages", what)),
            intent_at=read_optional_time(document, "intent_at", what),
            first_signal_at=read_optional_time(document, "first_signal_at", what),
            exit=read_optional_enum(document, "exit", SideExit, what),
            exit_at=read_optional_time(document, "exit_at", what),
            cause=read_optional_enum(document, "cause", ExitCause, what),
        )


@dataclass(frozen=True, slots=True)
class StopView:
    """A Stop's outcome: the reply, which reports what is true now, the target it was bound
    to, and each side's stages and exit."""

    reply: TerminalStopOutcome
    target: StopTarget
    claude: StopSide
    tools: StopSide

    REQUIRED: ClassVar[tuple[str, ...]] = ("reply", "target", "sides")
    SIDES: ClassVar[tuple[str, ...]] = ("claude", "tools")

    def __post_init__(self) -> None:
        _check_enum(self.reply, TerminalStopOutcome, "stop.reply")
        if not isinstance(self.target, StopTarget):
            raise ValueError("stop.target must be a StopTarget")
        for name in self.SIDES:
            if not isinstance(getattr(self, name), StopSide):
                raise ValueError(f"stop.sides.{name} must be a StopSide")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reply": self.reply.value,
            "target": self.target.to_dict(),
            "sides": {"claude": self.claude.to_dict(), "tools": self.tools.to_dict()},
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "stop"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        sides = read_object(document, "sides", what)
        require_keys(sides, cls.SIDES, f"{what}.sides")
        return cls(
            reply=read_enum(document, "reply", TerminalStopOutcome, what),
            target=StopTarget.from_dict(read_object(document, "target", what)),
            claude=StopSide.from_dict(sides["claude"], f"{what}.sides.claude"),
            tools=StopSide.from_dict(sides["tools"], f"{what}.sides.tools"),
        )


@dataclass(frozen=True, slots=True)
class AbortView:
    """Abort activation's three outcomes, kept apart: the selection (session and revision)
    it left, B's process and the first prompt's delivery."""

    claude_session_id: str
    revision: int
    b_process: TargetProcess
    first_prompt: DeliveryOutcome

    REQUIRED: ClassVar[tuple[str, ...]] = ("selection", "b_process", "first_prompt")
    SELECTION: ClassVar[tuple[str, ...]] = ("claude_session_id", "revision")

    def __post_init__(self) -> None:
        check_uuid(self.claude_session_id, "abort.selection.claude_session_id")
        check_non_negative_int(self.revision, "abort.selection.revision")
        _check_enum(self.b_process, TargetProcess, "abort.b_process")
        _check_enum(self.first_prompt, DeliveryOutcome, "abort.first_prompt")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "selection": {"claude_session_id": self.claude_session_id, "revision": self.revision},
            "b_process": self.b_process.value,
            "first_prompt": self.first_prompt.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "abort"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        selection = read_object(document, "selection", what)
        require_keys(selection, cls.SELECTION, f"{what}.selection")
        return cls(
            claude_session_id=read_uuid(selection, "claude_session_id", f"{what}.selection"),
            revision=read_int(selection, "revision", f"{what}.selection"),
            b_process=read_enum(document, "b_process", TargetProcess, what),
            first_prompt=read_enum(document, "first_prompt", DeliveryOutcome, what),
        )


@dataclass(frozen=True, slots=True)
class DeliveryCounts:
    """A delivery's bytes: delivered N of M, discarded M - N, and whether the submit key was
    written, which happens only after every byte. No byte is reported delivered that the
    PTY did not accept."""

    delivered_bytes: int
    total_bytes: int
    discarded_bytes: int
    submitted: bool

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "delivered_bytes",
        "total_bytes",
        "discarded_bytes",
        "submitted",
    )

    def __post_init__(self) -> None:
        for name in ("delivered_bytes", "total_bytes", "discarded_bytes"):
            check_non_negative_int(getattr(self, name), f"delivery.{name}")
        if not isinstance(self.submitted, bool):
            raise ValueError("delivery.submitted must be a boolean")
        if self.delivered_bytes + self.discarded_bytes != self.total_bytes:
            raise ValueError("delivery: delivered and discarded bytes make up the total")
        if self.submitted and self.discarded_bytes:
            raise ValueError("a submitted delivery discarded nothing")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "delivered_bytes": self.delivered_bytes,
            "total_bytes": self.total_bytes,
            "discarded_bytes": self.discarded_bytes,
            "submitted": self.submitted,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "delivery"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            delivered_bytes=read_int(document, "delivered_bytes", what),
            total_bytes=read_int(document, "total_bytes", what),
            discarded_bytes=read_int(document, "discarded_bytes", what),
            submitted=read_bool(document, "submitted", what),
        )


@dataclass(frozen=True, slots=True)
class DiscardedWrite:
    """A queued Codex write discarded when you took control or released the writer: its
    request id and its size."""

    request_id: str
    bytes: int

    REQUIRED: ClassVar[tuple[str, ...]] = ("request_id", "bytes")

    def __post_init__(self) -> None:
        if not is_task_id(self.request_id):
            raise ValueError("discarded_write.request_id must be a canonical UUID version 4")
        check_non_negative_int(self.bytes, "discarded_write.bytes")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"request_id": self.request_id, "bytes": self.bytes}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "discarded_write"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            request_id=read_str(document, "request_id", what),
            bytes=read_int(document, "bytes", what),
        )


@dataclass(frozen=True, slots=True)
class RelayOutcome:
    """The relay's record of the command, as its outcome query answers it.

    A ``not_applied`` record has its reason: ``app_server_refused`` (the JSON-RPC code kept
    in ``result`` as ``rpc_error_code``, never Codex's message), ``connection_ended``
    (nothing was sent), or the approval guard's ``stale_request`` and ``stale_pending``.
    ``result`` is the record's ids, passed through: the started turn's for ``turn/start``.
    """

    outcome: RelayCommandState
    reason: str | None
    result: Mapping[str, Any] | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("outcome", "reason", "result")

    def __post_init__(self) -> None:
        _check_enum(self.outcome, RelayCommandState, "relay.outcome")
        if self.reason is not None and (
            not isinstance(self.reason, str) or not _REASON.fullmatch(self.reason)
        ):
            raise ValueError("relay.reason must be a snake_case reason")
        if (self.reason is not None) != (self.outcome is RelayCommandState.NOT_APPLIED):
            raise ValueError("relay.reason is given exactly for not_applied")
        if self.result is not None and not isinstance(self.result, Mapping):
            raise ValueError("relay.result must be a JSON object or None")
        settled = (RelayCommandState.APPLIED, RelayCommandState.NOT_APPLIED)
        if self.result is not None and self.outcome not in settled:
            raise ValueError("only an applied or refused command has a relay result")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "outcome": self.outcome.value,
            "reason": self.reason,
            "result": None if self.result is None else dict(self.result),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "relay"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        result = read_optional_object(document, "result", what)
        return cls(
            outcome=read_enum(document, "outcome", RelayCommandState, what),
            reason=read_optional_str(document, "reason", what),
            result=None if result is None else dict(result),
        )


@dataclass(frozen=True, slots=True)
class DecisionDocumentView:
    """A decision document as the host rendered it, for the app to show from its bytes and
    sign: the exact bytes and their SHA-256."""

    data: bytes
    sha256: str

    REQUIRED: ClassVar[tuple[str, ...]] = ("data", "sha256")

    def __post_init__(self) -> None:
        if not isinstance(self.data, bytes):
            raise ValueError("document.data must be bytes")
        if not is_sha256(self.sha256) or self.sha256 != sha256_hex(self.data):
            raise ValueError("document.sha256 must be the SHA-256 of document.data")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the bytes in base64."""
        return {"data": encode_base64(self.data), "sha256": self.sha256}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "document"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            data=decode_base64(document["data"], f"{what}.data"),
            sha256=read_sha256(document, "sha256", what),
        )


_PART_COMMANDS: dict[str, frozenset[CommandName]] = {
    "stop": frozenset({CommandName.CLAUDE_STOP}),
    "abort": frozenset({CommandName.TERMINAL_ABORT_ACTIVATION}),
    "extension": frozenset({CommandName.SESSION_DECIDE}),
    "delivery": frozenset(
        {
            CommandName.TERMINAL_DELIVER,
            CommandName.TERMINAL_TAKE_CONTROL,
            CommandName.TERMINAL_INPUT,
        }
    ),
    "refused_bytes": frozenset({CommandName.TERMINAL_INPUT}),
    "turn_id": frozenset({CommandName.CODEX_TURN_START}),
    "document": frozenset({CommandName.SESSION_DECISION_DOCUMENT}),
}
"""The commands each optional part belongs to."""

_DISCARDING_COMMANDS = frozenset({CommandName.TERMINAL_TAKE_CONTROL, CommandName.TERMINAL_RELEASE})


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """The reply of ``POST /m1/commands`` and ``GET /m1/commands/<request_id>``, and the
    ``command`` status item.

    ``history`` holds every state reached, from ``queued``, each with its time; the last is
    the current state and its reason. A committed command carries its commitment. Each other
    part belongs to the commands it describes and is ``None`` (or empty) otherwise, and
    until its facts exist.
    """

    request_id: str
    command: CommandName
    state: CommandState
    reason: str | None
    history: tuple[HistoryEntry, ...]
    endpoint: Endpoint
    committed: Commitment | None
    stop: StopView | None
    abort: AbortView | None
    extension: DeadlineExtension | None
    delivery: DeliveryCounts | None
    refused_bytes: int | None
    discarded_writes: tuple[DiscardedWrite, ...]
    relay: RelayOutcome | None
    turn_id: str | None
    document: DecisionDocumentView | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "request_id",
        "command",
        "state",
        "reason",
        "history",
        "endpoint",
        "committed",
        "stop",
        "abort",
        "extension",
        "delivery",
        "refused_bytes",
        "discarded_writes",
        "relay",
        "turn_id",
        "document",
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.request_id):
            raise ValueError("outcome.request_id must be a canonical UUID version 4")
        _check_enum(self.command, CommandName, "outcome.command")
        _check_enum(self.state, CommandState, "outcome.state")
        _check_reason(self.state, self.reason, "outcome.reason")
        _check_enum(self.endpoint, Endpoint, "outcome.endpoint")
        self._check_history()
        if (self.committed is not None) != (self.state in COMMITTED_STATES):
            raise ValueError("outcome.committed is given exactly for a committed command")
        if self.committed is not None and not isinstance(self.committed, Commitment):
            raise ValueError("outcome.committed must be a Commitment")
        self._check_parts()

    def _check_history(self) -> None:
        history = self.history
        if not isinstance(history, tuple) or not history:
            raise ValueError("outcome.history must be a non-empty tuple")
        if not all(isinstance(entry, HistoryEntry) for entry in history):
            raise ValueError("outcome.history must hold HistoryEntry items")
        if history[0].state is not CommandState.QUEUED:
            raise ValueError("outcome.history starts with queued")
        for earlier, later in pairwise(history):
            if later.state not in NEXT_STATES[earlier.state] or later.at < earlier.at:
                raise ValueError("outcome.history only moves forward, in time")
        if history[-1].state is not self.state or history[-1].reason != self.reason:
            raise ValueError("outcome.history ends with the current state and its reason")

    def _check_parts(self) -> None:
        types: dict[str, type] = {
            "stop": StopView,
            "abort": AbortView,
            "extension": DeadlineExtension,
            "delivery": DeliveryCounts,
            "document": DecisionDocumentView,
        }
        for name, commands in _PART_COMMANDS.items():
            value = getattr(self, name)
            if value is None:
                continue
            if self.command not in commands:
                raise ValueError(f"a {self.command} outcome has no {name}")
            expected = types.get(name)
            if expected is not None and not isinstance(value, expected):
                raise ValueError(f"outcome.{name} must be a {expected.__name__}")
        if self.refused_bytes is not None:
            check_non_negative_int(self.refused_bytes, "outcome.refused_bytes")
        if self.turn_id is not None and (
            not isinstance(self.turn_id, str) or not self.turn_id.strip()
        ):
            raise ValueError("outcome.turn_id must be a non-blank string")
        if not isinstance(self.discarded_writes, tuple) or not all(
            isinstance(item, DiscardedWrite) for item in self.discarded_writes
        ):
            raise ValueError("outcome.discarded_writes must be a tuple of DiscardedWrite")
        if self.discarded_writes and self.command not in _DISCARDING_COMMANDS:
            raise ValueError(f"a {self.command} outcome discards no writes")
        if self.relay is not None:
            if not isinstance(self.relay, RelayOutcome):
                raise ValueError("outcome.relay must be a RelayOutcome")
            if self.endpoint is not Endpoint.RELAY:
                raise ValueError("only a command applied at the relay has its record")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "request_id": self.request_id,
            "command": self.command.value,
            "state": self.state.value,
            "reason": self.reason,
            "history": [entry.to_dict() for entry in self.history],
            "endpoint": self.endpoint.value,
            "committed": None if self.committed is None else self.committed.to_dict(),
            "stop": None if self.stop is None else self.stop.to_dict(),
            "abort": None if self.abort is None else self.abort.to_dict(),
            "extension": None if self.extension is None else self.extension.to_dict(),
            "delivery": None if self.delivery is None else self.delivery.to_dict(),
            "refused_bytes": self.refused_bytes,
            "discarded_writes": [item.to_dict() for item in self.discarded_writes],
            "relay": None if self.relay is None else self.relay.to_dict(),
            "turn_id": self.turn_id,
            "document": None if self.document is None else self.document.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "outcome"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        committed = read_optional_object(document, "committed", what)
        stop = read_optional_object(document, "stop", what)
        abort = read_optional_object(document, "abort", what)
        extension = read_optional_object(document, "extension", what)
        delivery = read_optional_object(document, "delivery", what)
        relay = read_optional_object(document, "relay", what)
        rendered = read_optional_object(document, "document", what)
        return cls(
            request_id=read_str(document, "request_id", what),
            command=read_enum(document, "command", CommandName, what),
            state=read_enum(document, "state", CommandState, what),
            reason=read_optional_str(document, "reason", what),
            history=tuple(
                HistoryEntry.from_dict(entry) for entry in read_list(document, "history", what)
            ),
            endpoint=read_enum(document, "endpoint", Endpoint, what),
            committed=None if committed is None else Commitment.from_dict(committed),
            stop=None if stop is None else StopView.from_dict(stop),
            abort=None if abort is None else AbortView.from_dict(abort),
            extension=None if extension is None else DeadlineExtension.from_dict(extension),
            delivery=None if delivery is None else DeliveryCounts.from_dict(delivery),
            refused_bytes=read_optional_int(document, "refused_bytes", what),
            discarded_writes=tuple(
                DiscardedWrite.from_dict(item)
                for item in read_list(document, "discarded_writes", what)
            ),
            relay=None if relay is None else RelayOutcome.from_dict(relay),
            turn_id=read_optional_str(document, "turn_id", what),
            document=None if rendered is None else DecisionDocumentView.from_dict(rendered),
        )
