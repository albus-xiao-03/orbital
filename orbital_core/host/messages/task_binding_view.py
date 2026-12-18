"""A delegated task as the monitor shows it: its binding to a terminal, readiness, delivery,
outcome, deadline and evidence (plan R3 6.4, 6.6, 6.7, 6.8).

Phase 1 publishes every open task with its deadline; the binding's facts are filled from the
phase that binds a task to the interactive terminal, and are ``None`` in headless mode.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.delivery_mode import DeliveryMode
from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.outcome_class import OutcomeClass
from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.task_record import (
    ENDPOINTS,
    DeadlineExtension,
    EndpointEnforcement,
    Termination,
)
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_enum,
    read_optional_int,
    read_optional_object,
    read_optional_sha256,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)


class EvidenceCase(StrEnum):
    """The launcher's evidence cases for a delegated turn, each from its own source (plan R3
    6.4, item 5). None implies another.

    * ``input_attempted``: the bytes the PTY accepted, and whether the submit key was written.
    * ``exact_request_admitted``: a provider-originated response to the delivered prompt.
    * ``refused``: a positive record that the prompt never left.
    * ``interrupted``: the operator's interrupt key, then the turn's end.
    * ``provider_error``: a verified provider error with no response.
    * ``completed_model_side``: the model side ended (``Stop``, no subagent, the idle prompt).
    * ``tool_effects_ceased``: no process of the turn's commands, and no server it used, runs.
    * ``uncertain``: the records are unreadable or inconclusive.
    * ``post_reboot``: the process record's boot id differs from the current one.
    """

    INPUT_ATTEMPTED = "input_attempted"
    EXACT_REQUEST_ADMITTED = "exact_request_admitted"
    REFUSED = "refused"
    INTERRUPTED = "interrupted"
    PROVIDER_ERROR = "provider_error"
    COMPLETED_MODEL_SIDE = "completed_model_side"
    TOOL_EFFECTS_CEASED = "tool_effects_ceased"
    UNCERTAIN = "uncertain"
    POST_REBOOT = "post_reboot"


@dataclass(frozen=True, slots=True)
class Readiness:
    """Whether the bound terminal's readiness is positively established, and if not, why
    (plan R3 6.4, item 3)."""

    ready: bool
    why: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("ready", "why")

    def __post_init__(self) -> None:
        if not isinstance(self.ready, bool):
            raise ValueError("readiness.ready must be a boolean")
        if self.why is not None and not isinstance(self.why, str):
            raise ValueError("readiness.why must be a string or None")
        if self.ready == (self.why is not None):
            raise ValueError("readiness.why says why exactly when not ready")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"ready": self.ready, "why": self.why}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "readiness"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(read_bool(document, "ready", what), read_optional_str(document, "why", what))


@dataclass(frozen=True, slots=True)
class DeliveryView:
    """How the task's input reached its terminal, and what is known of its delivery to the
    provider (plan R3 6.4, 6.6).

    ``mode``, ``delivered_bytes``, ``total_bytes`` and ``submitted`` come from the launcher's
    write ledger, once a write was attempted; they are ``None`` before and in headless mode.
    ``outcome`` is the delivery fact (R1a D32), ``None`` while nothing establishes one.
    """

    mode: DeliveryMode | None = None
    delivered_bytes: int | None = None
    total_bytes: int | None = None
    submitted: bool | None = None
    outcome: DeliveryOutcome | None = None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "mode",
        "delivered_bytes",
        "total_bytes",
        "submitted",
        "outcome",
    )

    def __post_init__(self) -> None:
        if self.mode is not None and not isinstance(self.mode, DeliveryMode):
            raise ValueError("delivery.mode must be a DeliveryMode or None")
        for name in ("delivered_bytes", "total_bytes"):
            value = getattr(self, name)
            if value is not None:
                check_non_negative_int(value, f"delivery.{name}")
        if self.submitted is not None and not isinstance(self.submitted, bool):
            raise ValueError("delivery.submitted must be a boolean or None")
        if self.outcome is not None and not isinstance(self.outcome, DeliveryOutcome):
            raise ValueError("delivery.outcome must be a DeliveryOutcome or None")
        written = (self.mode, self.delivered_bytes, self.total_bytes, self.submitted)
        if any(item is None for item in written) and any(item is not None for item in written):
            raise ValueError("a write's mode, bytes and submit key are recorded together")
        if (
            self.delivered_bytes is not None
            and self.total_bytes is not None
            and self.delivered_bytes > self.total_bytes
        ):
            raise ValueError("delivery.delivered_bytes must not exceed total_bytes")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "mode": None if self.mode is None else self.mode.value,
            "delivered_bytes": self.delivered_bytes,
            "total_bytes": self.total_bytes,
            "submitted": self.submitted,
            "outcome": None if self.outcome is None else self.outcome.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "delivery"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        submitted = document["submitted"]
        if submitted is not None and not isinstance(submitted, bool):
            raise ValueError("delivery.submitted must be true, false or null")
        return cls(
            mode=read_optional_enum(document, "mode", DeliveryMode, what),
            delivered_bytes=read_optional_int(document, "delivered_bytes", what),
            total_bytes=read_optional_int(document, "total_bytes", what),
            submitted=submitted,
            outcome=read_optional_enum(document, "outcome", DeliveryOutcome, what),
        )


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """One evidence case recorded for the task's turn: when, from which source, and the
    durable id that names it there (plan R3 6.4, item 5)."""

    case: EvidenceCase
    at: datetime
    source: str
    durable_id: str

    REQUIRED: ClassVar[tuple[str, ...]] = ("case", "at", "source", "durable_id")

    def __post_init__(self) -> None:
        if not isinstance(self.case, EvidenceCase):
            raise ValueError("evidence.case must be an EvidenceCase")
        check_time(self.at, "evidence.at")
        for name in ("source", "durable_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"evidence.{name} must be a non-blank string")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "case": self.case.value,
            "at": format_time(self.at),
            "source": self.source,
            "durable_id": self.durable_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "evidence"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            case=read_enum(document, "case", EvidenceCase, what),
            at=read_time(document, "at", what),
            source=read_str(document, "source", what),
            durable_id=read_str(document, "durable_id", what),
        )


@dataclass(frozen=True, slots=True)
class ResultView:
    """A turn's result as the host retained it (plan R3 6.4, "A result shown after a
    reconnect or a restore").

    ``text`` and its ``sha256`` when retained and verified; ``result_lost`` when the retained
    text cannot be shown (after a restore, a digest that does not match), with the digest
    still shown if it is known.
    """

    text: str | None
    sha256: str | None
    result_lost: bool

    REQUIRED: ClassVar[tuple[str, ...]] = ("text", "sha256", "result_lost")

    def __post_init__(self) -> None:
        if self.text is not None and not isinstance(self.text, str):
            raise ValueError("result.text must be a string or None")
        if self.sha256 is not None and not is_sha256(self.sha256):
            raise ValueError("result.sha256 must be a lowercase hex SHA-256 digest or None")
        if not isinstance(self.result_lost, bool):
            raise ValueError("result.result_lost must be a boolean")
        if self.result_lost and self.text is not None:
            raise ValueError("a lost result shows no text")
        if not self.result_lost and (self.text is None or self.sha256 is None):
            raise ValueError("a retained result shows its text and digest")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"text": self.text, "sha256": self.sha256, "result_lost": self.result_lost}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "result"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            text=read_optional_str(document, "text", what),
            sha256=read_optional_sha256(document, "sha256", what),
            result_lost=read_bool(document, "result_lost", what),
        )


@dataclass(frozen=True, slots=True)
class TaskBindingView:
    """A task in the snapshot's ``bindings`` and in ``binding`` status items.

    The binding (``terminal_id``, ``process``, ``transcript_offset``, ``writer_generation``,
    and the Git locations ``worktree``, ``git_dir``, ``index_path``) is the launcher's record
    made before delivery (plan R3 6.4, item 2); every action bound to the task carries it as
    its fence. ``status``, ``error_code``, ``outcome_class`` and ``reason`` are the task's
    outcome (``reason`` is the v2 reason), ``process_exited`` whether the interactive process
    also exited. ``enforcement`` holds each endpoint's enforcement of the deadline, keyed
    ``launcher`` and ``worker``. ``stop_request_id`` names the Stop that targets the task, by
    which its stages are reconciled.
    """

    task_id: str
    claude_session_id: str
    selection_revision: int
    execution_mode: ExecutionMode
    status: TaskStatus
    error_code: ErrorCode | None = None
    outcome_class: OutcomeClass | None = None
    reason: str | None = None
    terminal_id: str | None = None
    process: ProcessIncarnation | None = None
    transcript_offset: int | None = None
    writer_generation: int | None = None
    worktree: str | None = None
    git_dir: str | None = None
    index_path: str | None = None
    readiness: Readiness | None = None
    delivery: DeliveryView = field(default_factory=DeliveryView)
    process_exited: bool | None = None
    deadline_at: datetime | None = None
    enforcement: Mapping[str, EndpointEnforcement] = field(default_factory=dict)
    deadline_extensions: tuple[DeadlineExtension, ...] = ()
    termination: Termination = field(default_factory=Termination)
    evidence: tuple[EvidenceItem, ...] = ()
    result: ResultView | None = None
    stop_request_id: str | None = None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "task_id",
        "claude_session_id",
        "selection_revision",
        "execution_mode",
        "status",
        "error_code",
        "outcome_class",
        "reason",
        "terminal_id",
        "process",
        "transcript_offset",
        "writer_generation",
        "worktree",
        "git_dir",
        "index_path",
        "readiness",
        "delivery",
        "process_exited",
        "deadline_at",
        "enforcement",
        "deadline_extensions",
        "termination",
        "evidence",
        "result",
        "stop_request_id",
    )

    def __post_init__(self) -> None:
        check_uuid(self.task_id, "binding.task_id")
        check_uuid(self.claude_session_id, "binding.claude_session_id")
        check_non_negative_int(self.selection_revision, "binding.selection_revision")
        if not isinstance(self.execution_mode, ExecutionMode):
            raise ValueError("binding.execution_mode must be an ExecutionMode")
        if not isinstance(self.status, TaskStatus):
            raise ValueError("binding.status must be a TaskStatus")
        if self.error_code is not None and not isinstance(self.error_code, ErrorCode):
            raise ValueError("binding.error_code must be an ErrorCode or None")
        if self.outcome_class is not None and not isinstance(self.outcome_class, OutcomeClass):
            raise ValueError("binding.outcome_class must be an OutcomeClass or None")
        for name in ("reason", "worktree", "git_dir", "index_path"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"binding.{name} must be a string or None")
        check_uuid(self.terminal_id, "binding.terminal_id", optional=True)
        check_uuid(self.stop_request_id, "binding.stop_request_id", optional=True)
        if self.process is not None and not isinstance(self.process, ProcessIncarnation):
            raise ValueError("binding.process must be a ProcessIncarnation or None")
        for name in ("transcript_offset", "writer_generation"):
            value = getattr(self, name)
            if value is not None:
                check_non_negative_int(value, f"binding.{name}")
        bound = (self.terminal_id, self.process, self.transcript_offset, self.writer_generation)
        if any(item is None for item in bound) and any(item is not None for item in bound):
            raise ValueError("a binding records its terminal, process, offset and writer together")
        if self.readiness is not None and not isinstance(self.readiness, Readiness):
            raise ValueError("binding.readiness must be Readiness or None")
        if not isinstance(self.delivery, DeliveryView):
            raise ValueError("binding.delivery must be a DeliveryView")
        if self.process_exited is not None and not isinstance(self.process_exited, bool):
            raise ValueError("binding.process_exited must be a boolean or None")
        check_time(self.deadline_at, "binding.deadline_at", optional=True)
        for name, enforcement in self.enforcement.items():
            if name not in ENDPOINTS or not isinstance(enforcement, EndpointEnforcement):
                raise ValueError(f"binding.enforcement {name!r} is not an endpoint's")
        if not isinstance(self.deadline_extensions, tuple) or not all(
            isinstance(item, DeadlineExtension) for item in self.deadline_extensions
        ):
            raise ValueError("binding.deadline_extensions must be a tuple of DeadlineExtension")
        if not isinstance(self.termination, Termination):
            raise ValueError("binding.termination must be a Termination")
        if not isinstance(self.evidence, tuple) or not all(
            isinstance(item, EvidenceItem) for item in self.evidence
        ):
            raise ValueError("binding.evidence must be a tuple of EvidenceItem")
        if self.result is not None and not isinstance(self.result, ResultView):
            raise ValueError("binding.result must be a ResultView or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "task_id": self.task_id,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "execution_mode": self.execution_mode.value,
            "status": self.status.value,
            "error_code": None if self.error_code is None else self.error_code.value,
            "outcome_class": None if self.outcome_class is None else self.outcome_class.value,
            "reason": self.reason,
            "terminal_id": self.terminal_id,
            "process": None if self.process is None else self.process.to_dict(),
            "transcript_offset": self.transcript_offset,
            "writer_generation": self.writer_generation,
            "worktree": self.worktree,
            "git_dir": self.git_dir,
            "index_path": self.index_path,
            "readiness": None if self.readiness is None else self.readiness.to_dict(),
            "delivery": self.delivery.to_dict(),
            "process_exited": self.process_exited,
            "deadline_at": optional_time(self.deadline_at),
            "enforcement": {
                name: enforcement.to_dict()
                for name, enforcement in sorted(self.enforcement.items())
            },
            "deadline_extensions": [item.to_dict() for item in self.deadline_extensions],
            "termination": self.termination.to_record_dict(),
            "evidence": [item.to_dict() for item in self.evidence],
            "result": None if self.result is None else self.result.to_dict(),
            "stop_request_id": self.stop_request_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "binding"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        process = read_optional_object(document, "process", what)
        readiness = read_optional_object(document, "readiness", what)
        result = read_optional_object(document, "result", what)
        exited = document["process_exited"]
        if exited is not None and not isinstance(exited, bool):
            raise ValueError("binding.process_exited must be true, false or null")
        enforcement = read_object(document, "enforcement", what)
        return cls(
            task_id=read_uuid(document, "task_id", what),
            claude_session_id=read_uuid(document, "claude_session_id", what),
            selection_revision=read_int(document, "selection_revision", what),
            execution_mode=read_enum(document, "execution_mode", ExecutionMode, what),
            status=read_enum(document, "status", TaskStatus, what),
            error_code=read_optional_enum(document, "error_code", ErrorCode, what),
            outcome_class=read_optional_enum(document, "outcome_class", OutcomeClass, what),
            reason=read_optional_str(document, "reason", what),
            terminal_id=read_optional_uuid(document, "terminal_id", what),
            process=None if process is None else ProcessIncarnation.from_dict(process),
            transcript_offset=read_optional_int(document, "transcript_offset", what),
            writer_generation=read_optional_int(document, "writer_generation", what),
            worktree=read_optional_str(document, "worktree", what),
            git_dir=read_optional_str(document, "git_dir", what),
            index_path=read_optional_str(document, "index_path", what),
            readiness=None if readiness is None else Readiness.from_dict(readiness),
            delivery=DeliveryView.from_dict(read_object(document, "delivery", what)),
            process_exited=exited,
            deadline_at=read_optional_time(document, "deadline_at", what),
            enforcement={
                name: EndpointEnforcement.from_dict(item) for name, item in enforcement.items()
            },
            deadline_extensions=tuple(
                DeadlineExtension.from_dict(item)
                for item in read_list(document, "deadline_extensions", what)
            ),
            termination=Termination.from_record_dict(read_object(document, "termination", what)),
            evidence=tuple(
                EvidenceItem.from_dict(item) for item in read_list(document, "evidence", what)
            ),
            result=None if result is None else ResultView.from_dict(result),
            stop_request_id=read_optional_uuid(document, "stop_request_id", what),
        )
