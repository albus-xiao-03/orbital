"""``POST /m1/commands``: a command the app sends, with its fence and its arguments (plan R3
6.6, 6.10, 9.1, 9.2).

A request is parsed with exact keys at every level: an unknown or missing key anywhere in it,
its fence, its Stop target or its arguments refuses it whole (``400 invalid_request``), so the
host never applies a command it does not fully understand. Every key is always present, null
when it has no value.

The app chooses the request id (a fresh UUID version 4) and keeps the request's exact bytes:
a retry sends the same id, and the host applies each request at most once.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.engagement import EngagementMode
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    is_sha256,
    is_task_id,
    optional_time,
    read_enum,
    read_int,
    read_object,
    read_optional_enum,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_text,
    read_uuid,
    require_exact_keys,
    require_object,
)
from orbital_core.bridges.utils import decode_base64, encode_base64
from orbital_core.host.messages.hello import PROTOCOL_VERSION, Agent, read_version
from orbital_core.terminals.utils import check_window_size


class CommandName(StrEnum):
    """The sixteen commands of the monitor protocol (plan R3 9.2).

    Each is offered from the phase that applies it; hello names those this host applies, and a
    command not offered is refused before anything is recorded.
    """

    CODEX_TURN_START = "codex.turn.start"
    CODEX_TURN_INTERRUPT = "codex.turn.interrupt"
    CODEX_REQUEST_RESPOND = "codex.request.respond"
    TERMINAL_INPUT = "terminal.input"
    TERMINAL_RESIZE = "terminal.resize"
    TERMINAL_TAKE_CONTROL = "terminal.take_control"
    TERMINAL_HAND_BACK = "terminal.hand_back"
    TERMINAL_RELEASE = "terminal.release"
    TERMINAL_DELIVER = "terminal.deliver"
    TERMINAL_RESTART = "terminal.restart"
    TERMINAL_ABORT_ACTIVATION = "terminal.abort_activation"
    CLAUDE_STOP = "claude.stop"
    SESSION_DECISION_DOCUMENT = "session.decision_document"
    SESSION_DECIDE = "session.decide"
    ENGAGEMENT_SET_MODE = "engagement.set_mode"
    GIT_REFRESH = "git.refresh"


class StopTargetKind(StrEnum):
    """What a Stop targets (plan R3 6.7).

    * ``task``: the task whose turn is running, named by the request's ``task_id``.
    * ``turn``: the operator's own turn, by its turn id.
    * ``process``: a process incarnation and its worker-side tool group, when no turn runs on
      a selected, unfrozen process: an idle process, an off-selection or frozen one, a
      switch's process whose exit cannot be confirmed, or an activation left uncertain.
    """

    TASK = "task"
    TURN = "turn"
    PROCESS = "process"


class DocumentSource(StrEnum):
    """Which canonical decision document ``session.decision_document`` asks for.

    * ``issue``: a change the operator initiates, by its ``operation``.
    * ``answer``: the answer to a pending session request (approve or deny).
    * ``extension``: an ``extend_deadline`` for the request's task.
    """

    ISSUE = "issue"
    ANSWER = "answer"
    EXTENSION = "extension"


class FenceRule(Enum):
    """Whether a command carries the five-value fence."""

    REQUIRED = "required"
    NONE = "none"
    TERMINAL = "terminal"
    """Required for the Claude terminal, absent for the Codex terminal (plan R3 9.1). A
    request names its terminal only by id, so the message checks only that a fence it
    carries names that terminal; the host, which knows the terminal, checks the rest."""


class TaskRule(Enum):
    """Whether a command carries the task it is bound to."""

    REQUIRED = "required"
    NONE = "none"
    OPTIONAL = "optional"
    """The task the pane showed running, when the bytes are meant for it (an interrupt)."""
    TARGET = "target"
    """Exactly when the Stop targets a task."""


def _check_text(value: object, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-blank string")


def _check_optional_text(value: object, what: str) -> None:
    if value is not None:
        _check_text(value, what)


def _check_generation(value: object, what: str, *, optional: bool = False) -> None:
    if optional and value is None:
        return
    check_non_negative_int(value, what)


@dataclass(frozen=True, slots=True)
class Fence:
    """What the operator saw, which a command touching the Claude terminal must still match.

    The host checks it before committing the command (``denied: stale_fence``), and the
    launcher, or the executor for tools, checks it again immediately before applying it
    (``not_applied: stale_fence``). ``process`` is the exact incarnation, the binding's own
    (plan R3 6.4), so a reused pid never matches.
    """

    claude_session_id: str
    terminal_id: str
    process: ProcessIncarnation
    selection_revision: int
    writer_generation: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"claude_session_id", "terminal_id", "process", "selection_revision", "writer_generation"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.claude_session_id, "fence.claude_session_id")
        check_uuid(self.terminal_id, "fence.terminal_id")
        if not isinstance(self.process, ProcessIncarnation):
            raise ValueError("fence.process must be a ProcessIncarnation")
        check_non_negative_int(self.selection_revision, "fence.selection_revision")
        check_non_negative_int(self.writer_generation, "fence.writer_generation")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "claude_session_id": self.claude_session_id,
            "terminal_id": self.terminal_id,
            "process": self.process.to_dict(),
            "selection_revision": self.selection_revision,
            "writer_generation": self.writer_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "fence"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            claude_session_id=read_uuid(document, "claude_session_id", what),
            terminal_id=read_uuid(document, "terminal_id", what),
            process=ProcessIncarnation.from_dict(read_object(document, "process", what)),
            selection_revision=read_int(document, "selection_revision", what),
            writer_generation=read_int(document, "writer_generation", what),
        )


@dataclass(frozen=True, slots=True)
class StopTarget:
    """A Stop's exact target (plan R3 6.7).

    ``turn_id`` names the operator's turn, only for ``turn``. ``process`` and
    ``control_generation`` name the observed incarnation and the control generation the pane
    showed, only for ``process``; the launcher refuses another generation (``not_applied:
    stale_fence``). ``transition_id`` binds a ``process`` Stop to a switch: its process whose
    exit cannot be confirmed, or B under ``activation_uncertain``.
    """

    kind: StopTargetKind
    turn_id: str | None = None
    process: ProcessIncarnation | None = None
    transition_id: str | None = None
    control_generation: int | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"kind", "turn_id", "process", "transition_id", "control_generation"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.kind, StopTargetKind):
            raise ValueError("target.kind must be a StopTargetKind")
        check_uuid(self.turn_id, "target.turn_id", optional=True)
        check_uuid(self.transition_id, "target.transition_id", optional=True)
        if self.process is not None and not isinstance(self.process, ProcessIncarnation):
            raise ValueError("target.process must be a ProcessIncarnation or None")
        _check_generation(self.control_generation, "target.control_generation", optional=True)
        is_turn = self.kind is StopTargetKind.TURN
        is_process = self.kind is StopTargetKind.PROCESS
        if is_turn != (self.turn_id is not None):
            raise ValueError("target.turn_id is set exactly for a turn")
        if is_process != (self.process is not None):
            raise ValueError("target.process is set exactly for a process")
        if is_process != (self.control_generation is not None):
            raise ValueError("target.control_generation is set exactly for a process")
        if self.transition_id is not None and not is_process:
            raise ValueError("target.transition_id is set only for a process")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "kind": self.kind.value,
            "turn_id": self.turn_id,
            "process": None if self.process is None else self.process.to_dict(),
            "transition_id": self.transition_id,
            "control_generation": self.control_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "target"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        process = read_optional_object(document, "process", what)
        return cls(
            kind=read_enum(document, "kind", StopTargetKind, what),
            turn_id=read_optional_uuid(document, "turn_id", what),
            process=None if process is None else ProcessIncarnation.from_dict(process),
            transition_id=read_optional_uuid(document, "transition_id", what),
            control_generation=read_optional_int(document, "control_generation", what),
        )


@dataclass(frozen=True, slots=True)
class CodexTurnStartArgs:
    """``codex.turn.start``: a turn on the engagement's Codex thread, typed in the composer."""

    thread_id: str
    text: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"thread_id", "text"})

    def __post_init__(self) -> None:
        check_uuid(self.thread_id, "args.thread_id")
        _check_text(self.text, "args.text")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"thread_id": self.thread_id, "text": self.text}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_uuid(document, "thread_id", what), read_str(document, "text", what))


@dataclass(frozen=True, slots=True)
class CodexTurnInterruptArgs:
    """``codex.turn.interrupt``: interrupt the Codex turn shown running."""

    thread_id: str
    turn_id: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"thread_id", "turn_id"})

    def __post_init__(self) -> None:
        check_uuid(self.thread_id, "args.thread_id")
        _check_text(self.turn_id, "args.turn_id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"thread_id": self.thread_id, "turn_id": self.turn_id}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_uuid(document, "thread_id", what), read_str(document, "turn_id", what))


@dataclass(frozen=True, slots=True)
class CodexRequestRespondArgs:
    """``codex.request.respond``: the answer to one occurrence of a Codex server request.

    The answer is bound to the occurrence the app showed: its thread, turn and item, Codex's
    JSON-RPC id (an integer or a string), the relay's occurrence id, the digest of its
    parameters and the pending set's version, each copied from the pending request's view
    (``thread_id`` is its ``codex_thread_id``, ``None`` when the request names no thread). The
    relay's guard rechecks, immediately before forwarding, that the request is still pending
    in that turn (``stale_request``) and that the set has not changed (``stale_pending``).
    ``answer`` is Codex's result object, passed through.
    """

    thread_id: str | None
    turn_id: str | None
    item_id: str | None
    server_request_id: int | str
    occurrence_id: str
    params_sha256: str
    pending_version: int
    answer: Mapping[str, Any]

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "thread_id",
            "turn_id",
            "item_id",
            "server_request_id",
            "occurrence_id",
            "params_sha256",
            "pending_version",
            "answer",
        }
    )

    def __post_init__(self) -> None:
        _check_optional_text(self.thread_id, "args.thread_id")
        _check_optional_text(self.turn_id, "args.turn_id")
        _check_optional_text(self.item_id, "args.item_id")
        rpc_id = self.server_request_id
        if isinstance(rpc_id, bool) or not isinstance(rpc_id, int | str):
            raise ValueError("args.server_request_id must be an integer or a string")
        _check_text(self.occurrence_id, "args.occurrence_id")
        if not is_sha256(self.params_sha256):
            raise ValueError("args.params_sha256 must be a lowercase hex SHA-256 digest")
        check_non_negative_int(self.pending_version, "args.pending_version")
        if not isinstance(self.answer, Mapping):
            raise ValueError("args.answer must be a JSON object")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "thread_id": self.thread_id,
            "turn_id": self.turn_id,
            "item_id": self.item_id,
            "server_request_id": self.server_request_id,
            "occurrence_id": self.occurrence_id,
            "params_sha256": self.params_sha256,
            "pending_version": self.pending_version,
            "answer": dict(self.answer),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        rpc_id = document["server_request_id"]
        if isinstance(rpc_id, bool) or not isinstance(rpc_id, int | str):
            raise ValueError("args.server_request_id must be an integer or a string")
        return cls(
            thread_id=read_optional_str(document, "thread_id", what),
            turn_id=read_optional_str(document, "turn_id", what),
            item_id=read_optional_str(document, "item_id", what),
            server_request_id=rpc_id,
            occurrence_id=read_str(document, "occurrence_id", what),
            params_sha256=read_sha256(document, "params_sha256", what),
            pending_version=read_int(document, "pending_version", what),
            answer=dict(read_object(document, "answer", what)),
        )


@dataclass(frozen=True, slots=True)
class TerminalInputArgs:
    """``terminal.input``: bytes for a terminal, through its input arbiter (plan R3 6.6).

    ``pending_version`` is the Codex pane's pending-set version while a request is pending
    there (plan R3 7.2), and ``None`` otherwise.
    """

    terminal_id: str
    data: bytes
    pending_version: int | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"terminal_id", "data", "pending_version"})

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "args.terminal_id")
        if not isinstance(self.data, bytes) or not self.data:
            raise ValueError("args.data must be non-empty bytes")
        _check_generation(self.pending_version, "args.pending_version", optional=True)

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the bytes in standard base64."""
        return {
            "terminal_id": self.terminal_id,
            "data": encode_base64(self.data),
            "pending_version": self.pending_version,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            terminal_id=read_uuid(document, "terminal_id", what),
            data=decode_base64(document["data"], "args.data"),
            pending_version=read_optional_int(document, "pending_version", what),
        )


@dataclass(frozen=True, slots=True)
class TerminalResizeArgs:
    """``terminal.resize``: the PTY's window size, for everyone watching it (plan R3 D18)."""

    terminal_id: str
    rows: int
    cols: int

    KEYS: ClassVar[frozenset[str]] = frozenset({"terminal_id", "rows", "cols"})

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "args.terminal_id")
        for name in ("rows", "cols"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"args.{name} must be an integer")
        check_window_size(self.rows, self.cols)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"terminal_id": self.terminal_id, "rows": self.rows, "cols": self.cols}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "terminal_id", what),
            read_int(document, "rows", what),
            read_int(document, "cols", what),
        )


@dataclass(frozen=True, slots=True)
class TerminalArgs:
    """``terminal.take_control``, ``terminal.hand_back`` and ``terminal.release``: the
    terminal whose writer changes (plan R3 6.6)."""

    terminal_id: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"terminal_id"})

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "args.terminal_id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"terminal_id": self.terminal_id}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_uuid(document, "terminal_id", what))


@dataclass(frozen=True, slots=True)
class TerminalDeliverArgs:
    """``terminal.deliver``: the operator's manual delivery of the exact approved input, once
    (plan R3 6.4, D26). ``transition_id`` names the activation it belongs to, if any."""

    terminal_id: str
    transition_id: str | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"terminal_id", "transition_id"})

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "args.terminal_id")
        check_uuid(self.transition_id, "args.transition_id", optional=True)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"terminal_id": self.terminal_id, "transition_id": self.transition_id}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "terminal_id", what),
            read_optional_uuid(document, "transition_id", what),
        )


@dataclass(frozen=True, slots=True)
class TerminalRestartArgs:
    """``terminal.restart``: start the selected session's Claude process again (plan R3 D11).

    A restart has no live process to fence, so its own arguments are its fence: the selected
    session and revision the operator saw, the terminal it replaces (``None`` when none was
    shown) and that terminal's writer generation (``None`` likewise). The host refuses a
    mismatch (``denied: stale_fence``), and the launcher starts nothing until both sides'
    exits of the process it replaces are confirmed.
    """

    terminal_id: str | None
    claude_session_id: str
    selection_revision: int
    writer_generation: int | None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"terminal_id", "claude_session_id", "selection_revision", "writer_generation"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "args.terminal_id", optional=True)
        check_uuid(self.claude_session_id, "args.claude_session_id")
        check_non_negative_int(self.selection_revision, "args.selection_revision")
        _check_generation(self.writer_generation, "args.writer_generation", optional=True)
        if (self.terminal_id is None) != (self.writer_generation is None):
            raise ValueError("args.writer_generation is set exactly with args.terminal_id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "terminal_id": self.terminal_id,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "writer_generation": self.writer_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            terminal_id=read_optional_uuid(document, "terminal_id", what),
            claude_session_id=read_uuid(document, "claude_session_id", what),
            selection_revision=read_int(document, "selection_revision", what),
            writer_generation=read_optional_int(document, "writer_generation", what),
        )


@dataclass(frozen=True, slots=True)
class AbortActivationArgs:
    """``terminal.abort_activation``: close a switch's activation (plan R3 6.5, D25).

    Targeted at the transition, B's process incarnation and the control generation the pane
    showed, and serialized at the launcher with the release and with admission.
    ``process`` is ``None`` before B's dispatch opens, when B has no process yet.
    """

    transition_id: str
    process: ProcessIncarnation | None
    control_generation: int | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"transition_id", "process", "control_generation"})

    def __post_init__(self) -> None:
        check_uuid(self.transition_id, "args.transition_id")
        if self.process is not None and not isinstance(self.process, ProcessIncarnation):
            raise ValueError("args.process must be a ProcessIncarnation or None")
        _check_generation(self.control_generation, "args.control_generation", optional=True)
        if (self.process is None) != (self.control_generation is None):
            raise ValueError("args.control_generation is set exactly with args.process")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "transition_id": self.transition_id,
            "process": None if self.process is None else self.process.to_dict(),
            "control_generation": self.control_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        process = read_optional_object(document, "process", what)
        return cls(
            transition_id=read_uuid(document, "transition_id", what),
            process=None if process is None else ProcessIncarnation.from_dict(process),
            control_generation=read_optional_int(document, "control_generation", what),
        )


@dataclass(frozen=True, slots=True)
class ClaudeStopArgs:
    """``claude.stop``: Stop Claude, at its exact target (plan R3 6.7)."""

    target: StopTarget

    KEYS: ClassVar[frozenset[str]] = frozenset({"target"})

    def __post_init__(self) -> None:
        if not isinstance(self.target, StopTarget):
            raise ValueError("args.target must be a StopTarget")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"target": self.target.to_dict()}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(StopTarget.from_dict(read_object(document, "target", what)))


@dataclass(frozen=True, slots=True)
class DecisionDocumentArgs:
    """``session.decision_document``: ask the host for a canonical decision document to
    render and sign (plan R3 D17).

    ``source`` picks the document: ``issue`` (a change the operator initiates, by its
    ``operation``), ``answer`` (approve or deny the pending request ``session_request_id``)
    or ``extension`` (an ``extend_deadline`` of the request's task to ``new_deadline_at``).
    Every operation's parameters have a key here, null when they do not apply; the host
    checks them as R1a section 6.4 states for the document asked for. ``instructions`` is
    ``"all"``, a list of instruction paths, or ``None`` for none included.
    """

    source: DocumentSource
    decision_id: str
    decided_by: str
    operation: DecisionOperation | None = None
    session_request_id: str | None = None
    verdict: DecisionVerdict | None = None
    approval_expires_at: datetime | None = None
    cutoff_at: datetime | None = None
    cutoff_in_seconds: int | None = None
    instructions: str | tuple[str, ...] | None = None
    new_deadline_at: datetime | None = None
    engagement_id: str | None = None
    engagement_mode: EngagementMode | None = None
    codex_thread_id: str | None = None
    label: str | None = None
    workdir: str | None = None
    session_id: str | None = None
    purpose: str | None = None
    brief: str | None = None
    hold_id: str | None = None
    resolution: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "source",
            "decision_id",
            "decided_by",
            "operation",
            "session_request_id",
            "verdict",
            "approval_expires_at",
            "cutoff_at",
            "cutoff_in_seconds",
            "instructions",
            "new_deadline_at",
            "engagement_id",
            "engagement_mode",
            "codex_thread_id",
            "label",
            "workdir",
            "session_id",
            "purpose",
            "brief",
            "hold_id",
            "resolution",
        }
    )

    def __post_init__(self) -> None:
        if not isinstance(self.source, DocumentSource):
            raise ValueError("args.source must be a DocumentSource")
        if not is_task_id(self.decision_id):
            raise ValueError("args.decision_id must be a fresh lowercase UUID version 4")
        _check_text(self.decided_by, "args.decided_by")
        if self.operation is not None and not isinstance(self.operation, DecisionOperation):
            raise ValueError("args.operation must be a DecisionOperation or None")
        if self.verdict is not None and not isinstance(self.verdict, DecisionVerdict):
            raise ValueError("args.verdict must be a DecisionVerdict or None")
        if self.engagement_mode is not None and not isinstance(
            self.engagement_mode, EngagementMode
        ):
            raise ValueError("args.engagement_mode must be an EngagementMode or None")
        for name in ("session_request_id", "engagement_id", "codex_thread_id", "session_id"):
            check_uuid(getattr(self, name), f"args.{name}", optional=True)
        check_uuid(self.hold_id, "args.hold_id", optional=True)
        for name in ("approval_expires_at", "cutoff_at", "new_deadline_at"):
            check_time(getattr(self, name), f"args.{name}", optional=True)
        if self.cutoff_in_seconds is not None:
            check_non_negative_int(self.cutoff_in_seconds, "args.cutoff_in_seconds")
            if self.cutoff_at is not None:
                raise ValueError("args.cutoff_at and args.cutoff_in_seconds are exclusive")
        for name in ("label", "workdir", "purpose", "brief", "resolution"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"args.{name} must be a string or None")
        instructions = self.instructions
        if (
            instructions is not None
            and instructions != "all"
            and (
                not isinstance(instructions, tuple)
                or not all(isinstance(item, str) and item for item in instructions)
            )
        ):
            raise ValueError("args.instructions must be 'all', a list of paths or None")
        source = self.source
        if (source is DocumentSource.ISSUE) != (self.operation is not None):
            raise ValueError("args.operation is set exactly for an issued document")
        if (source is DocumentSource.EXTENSION) != (self.new_deadline_at is not None):
            raise ValueError("args.new_deadline_at is set exactly for an extension")
        if source is DocumentSource.ANSWER and self.session_request_id is None:
            raise ValueError("an answer names the pending request (args.session_request_id)")
        if self.verdict is not None and source is not DocumentSource.ANSWER:
            raise ValueError("args.verdict is set only for an answer")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        instructions = self.instructions
        return {
            "source": self.source.value,
            "decision_id": self.decision_id,
            "decided_by": self.decided_by,
            "operation": None if self.operation is None else self.operation.value,
            "session_request_id": self.session_request_id,
            "verdict": None if self.verdict is None else self.verdict.value,
            "approval_expires_at": optional_time(self.approval_expires_at),
            "cutoff_at": optional_time(self.cutoff_at),
            "cutoff_in_seconds": self.cutoff_in_seconds,
            "instructions": list(instructions) if isinstance(instructions, tuple) else instructions,
            "new_deadline_at": optional_time(self.new_deadline_at),
            "engagement_id": self.engagement_id,
            "engagement_mode": None if self.engagement_mode is None else self.engagement_mode.value,
            "codex_thread_id": self.codex_thread_id,
            "label": self.label,
            "workdir": self.workdir,
            "session_id": self.session_id,
            "purpose": self.purpose,
            "brief": self.brief,
            "hold_id": self.hold_id,
            "resolution": self.resolution,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        raw_instructions = document["instructions"]
        instructions: str | tuple[str, ...] | None
        if raw_instructions is None or raw_instructions == "all":
            instructions = raw_instructions
        elif isinstance(raw_instructions, list) and all(
            isinstance(item, str) for item in raw_instructions
        ):
            instructions = tuple(raw_instructions)
        else:
            raise ValueError("args.instructions must be 'all', a list of paths or null")
        return cls(
            source=read_enum(document, "source", DocumentSource, what),
            decision_id=read_uuid(document, "decision_id", what),
            decided_by=read_text(document, "decided_by", what),
            operation=read_optional_enum(document, "operation", DecisionOperation, what),
            session_request_id=read_optional_uuid(document, "session_request_id", what),
            verdict=read_optional_enum(document, "verdict", DecisionVerdict, what),
            approval_expires_at=read_optional_time(document, "approval_expires_at", what),
            cutoff_at=read_optional_time(document, "cutoff_at", what),
            cutoff_in_seconds=read_optional_int(document, "cutoff_in_seconds", what),
            instructions=instructions,
            new_deadline_at=read_optional_time(document, "new_deadline_at", what),
            engagement_id=read_optional_uuid(document, "engagement_id", what),
            engagement_mode=read_optional_enum(document, "engagement_mode", EngagementMode, what),
            codex_thread_id=read_optional_uuid(document, "codex_thread_id", what),
            label=read_optional_str(document, "label", what),
            workdir=read_optional_str(document, "workdir", what),
            session_id=read_optional_uuid(document, "session_id", what),
            purpose=read_optional_str(document, "purpose", what),
            brief=read_optional_str(document, "brief", what),
            hold_id=read_optional_uuid(document, "hold_id", what),
            resolution=read_optional_str(document, "resolution", what),
        )


@dataclass(frozen=True, slots=True)
class DecideArgs:
    """``session.decide``: a decision document's exact bytes and the operator's SSH signature
    over them, which the host verifies and applies (plan R3 D17)."""

    document: bytes
    signature: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"document", "signature"})

    def __post_init__(self) -> None:
        if not isinstance(self.document, bytes) or not self.document:
            raise ValueError("args.document must be non-empty bytes")
        _check_text(self.signature, "args.signature")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the document in standard base64, the signature armored."""
        return {"document": encode_base64(self.document), "signature": self.signature}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            decode_base64(document["document"], "args.document"),
            read_str(document, "signature", what),
        )


@dataclass(frozen=True, slots=True)
class SetModeArgs:
    """``engagement.set_mode``: switch the engagement's execution mode (plan R3 D9).

    Switching is a fenced action of yours (plan R3 6.2), but before a process exists its five
    fence values do not, so the arguments carry what the operator saw, as ``terminal.restart``
    does: the selected session and the selection's revision (both ``None`` when no session was
    shown), and the live terminal with its writer generation (both ``None`` when none was
    shown). The two pairs are independent: a terminal can outlive the engagement whose session
    it was started for, so it is named whether or not a session is selected. The host refuses
    any difference from its own state (``denied: stale_fence``).
    """

    engagement_id: str
    mode: ExecutionMode
    claude_session_id: str | None
    selection_revision: int | None
    terminal_id: str | None
    writer_generation: int | None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "engagement_id",
            "mode",
            "claude_session_id",
            "selection_revision",
            "terminal_id",
            "writer_generation",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.engagement_id, "args.engagement_id")
        if not isinstance(self.mode, ExecutionMode):
            raise ValueError("args.mode must be an ExecutionMode")
        check_uuid(self.claude_session_id, "args.claude_session_id", optional=True)
        if self.selection_revision is not None:
            check_non_negative_int(self.selection_revision, "args.selection_revision")
        check_uuid(self.terminal_id, "args.terminal_id", optional=True)
        _check_generation(self.writer_generation, "args.writer_generation", optional=True)
        if (self.claude_session_id is None) != (self.selection_revision is None):
            raise ValueError("args.selection_revision is set exactly with args.claude_session_id")
        if (self.terminal_id is None) != (self.writer_generation is None):
            raise ValueError("args.writer_generation is set exactly with args.terminal_id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "engagement_id": self.engagement_id,
            "mode": self.mode.value,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "terminal_id": self.terminal_id,
            "writer_generation": self.writer_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            engagement_id=read_uuid(document, "engagement_id", what),
            mode=read_enum(document, "mode", ExecutionMode, what),
            claude_session_id=read_optional_uuid(document, "claude_session_id", what),
            selection_revision=read_optional_int(document, "selection_revision", what),
            terminal_id=read_optional_uuid(document, "terminal_id", what),
            writer_generation=read_optional_int(document, "writer_generation", what),
        )


@dataclass(frozen=True, slots=True)
class GitRefreshArgs:
    """``git.refresh``: read an agent's Git state now, rather than at the next 2 s refresh."""

    agent: Agent

    KEYS: ClassVar[frozenset[str]] = frozenset({"agent"})

    def __post_init__(self) -> None:
        if not isinstance(self.agent, Agent):
            raise ValueError("args.agent must be an Agent")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"agent": self.agent.value}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "args"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_enum(document, "agent", Agent, what))


CommandArgs = (
    CodexTurnStartArgs
    | CodexTurnInterruptArgs
    | CodexRequestRespondArgs
    | TerminalInputArgs
    | TerminalResizeArgs
    | TerminalArgs
    | TerminalDeliverArgs
    | TerminalRestartArgs
    | AbortActivationArgs
    | ClaudeStopArgs
    | DecisionDocumentArgs
    | DecideArgs
    | SetModeArgs
    | GitRefreshArgs
)


@dataclass(frozen=True, slots=True)
class CommandRule:
    """What one command carries: its arguments' type, its fence and its task."""

    args: type[CommandArgs]
    fence: FenceRule
    task: TaskRule


COMMAND_RULES: Mapping[CommandName, CommandRule] = {
    CommandName.CODEX_TURN_START: CommandRule(CodexTurnStartArgs, FenceRule.NONE, TaskRule.NONE),
    CommandName.CODEX_TURN_INTERRUPT: CommandRule(
        CodexTurnInterruptArgs, FenceRule.NONE, TaskRule.NONE
    ),
    CommandName.CODEX_REQUEST_RESPOND: CommandRule(
        CodexRequestRespondArgs, FenceRule.NONE, TaskRule.NONE
    ),
    CommandName.TERMINAL_INPUT: CommandRule(
        TerminalInputArgs, FenceRule.TERMINAL, TaskRule.OPTIONAL
    ),
    CommandName.TERMINAL_RESIZE: CommandRule(TerminalResizeArgs, FenceRule.TERMINAL, TaskRule.NONE),
    CommandName.TERMINAL_TAKE_CONTROL: CommandRule(TerminalArgs, FenceRule.TERMINAL, TaskRule.NONE),
    CommandName.TERMINAL_HAND_BACK: CommandRule(TerminalArgs, FenceRule.TERMINAL, TaskRule.NONE),
    CommandName.TERMINAL_RELEASE: CommandRule(TerminalArgs, FenceRule.TERMINAL, TaskRule.NONE),
    CommandName.TERMINAL_DELIVER: CommandRule(
        TerminalDeliverArgs, FenceRule.REQUIRED, TaskRule.REQUIRED
    ),
    CommandName.TERMINAL_RESTART: CommandRule(TerminalRestartArgs, FenceRule.NONE, TaskRule.NONE),
    CommandName.TERMINAL_ABORT_ACTIVATION: CommandRule(
        AbortActivationArgs, FenceRule.NONE, TaskRule.NONE
    ),
    CommandName.CLAUDE_STOP: CommandRule(ClaudeStopArgs, FenceRule.REQUIRED, TaskRule.TARGET),
    CommandName.SESSION_DECISION_DOCUMENT: CommandRule(
        DecisionDocumentArgs, FenceRule.NONE, TaskRule.OPTIONAL
    ),
    CommandName.SESSION_DECIDE: CommandRule(DecideArgs, FenceRule.NONE, TaskRule.NONE),
    CommandName.ENGAGEMENT_SET_MODE: CommandRule(SetModeArgs, FenceRule.NONE, TaskRule.NONE),
    CommandName.GIT_REFRESH: CommandRule(GitRefreshArgs, FenceRule.NONE, TaskRule.NONE),
}
"""Each command's arguments, fence and task (plan R3 6.6, 9.1)."""


@dataclass(frozen=True, slots=True)
class CommandRequest:
    """The body of ``POST /m1/commands``.

    ``fence`` is the five values the operator saw, for a command that touches the Claude
    terminal; a Codex-terminal command carries none. ``task_id`` names the task a task-bound
    command targets: Deliver, a Stop for a task, an extension's document and, optionally,
    terminal input meant for the running task (an interrupt key), so that a delayed command
    for one task never reaches a later one (``denied: stale_turn``).
    """

    request_id: str
    command: CommandName
    fence: Fence | None
    task_id: str | None
    args: CommandArgs

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"v", "request_id", "command", "fence", "task_id", "args"}
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.request_id):
            raise ValueError("request_id must be a fresh lowercase UUID version 4")
        if not isinstance(self.command, CommandName):
            raise ValueError("command must be a CommandName")
        if self.fence is not None and not isinstance(self.fence, Fence):
            raise ValueError("fence must be a Fence or None")
        check_uuid(self.task_id, "task_id", optional=True)
        rule = COMMAND_RULES[self.command]
        if not isinstance(self.args, rule.args):
            raise ValueError(f"{self.command} takes {rule.args.__name__}")
        if rule.fence is FenceRule.REQUIRED and self.fence is None:
            raise ValueError(f"{self.command} carries the fence")
        if rule.fence is FenceRule.NONE and self.fence is not None:
            raise ValueError(f"{self.command} carries no fence")
        terminal_id = getattr(self.args, "terminal_id", None)
        if (
            self.fence is not None
            and terminal_id is not None
            and self.fence.terminal_id != terminal_id
        ):
            raise ValueError("fence.terminal_id must be the terminal the command targets")
        if rule.task is TaskRule.TARGET and isinstance(self.args, ClaudeStopArgs):
            needs_task = self.args.target.kind is StopTargetKind.TASK
            if needs_task != (self.task_id is not None):
                raise ValueError("a Stop carries task_id exactly when it targets a task")
        elif rule.task is TaskRule.REQUIRED and self.task_id is None:
            raise ValueError(f"{self.command} carries the task it is bound to (task_id)")
        elif rule.task is TaskRule.NONE and self.task_id is not None:
            raise ValueError(f"{self.command} is not bound to a task (task_id)")
        if isinstance(self.args, DecisionDocumentArgs):
            is_extension = self.args.source is DocumentSource.EXTENSION
            if is_extension != (self.task_id is not None):
                raise ValueError("a decision document names task_id exactly for an extension")

    def to_dict(self) -> dict[str, Any]:
        """Wire form, with ``v`` first."""
        return {
            "v": PROTOCOL_VERSION,
            "request_id": self.request_id,
            "command": self.command.value,
            "fence": None if self.fence is None else self.fence.to_dict(),
            "task_id": self.task_id,
            "args": self.args.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form: exact keys at every level."""
        what = "request"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        read_version(document, what)
        command = read_enum(document, "command", CommandName, what)
        fence = read_optional_object(document, "fence", what)
        args = COMMAND_RULES[command].args.from_dict(read_object(document, "args", what))
        return cls(
            request_id=read_uuid(document, "request_id", what),
            command=command,
            fence=None if fence is None else Fence.from_dict(fence),
            task_id=read_optional_uuid(document, "task_id", what),
            args=args,
        )
