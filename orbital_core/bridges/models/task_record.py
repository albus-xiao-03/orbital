"""A task's v2 record: R1's result plus its binding, dispatch and evidence (R1a section 6.5)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_state import DispatchState
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.outcome_class import OutcomeClass
from orbital_core.bridges.models.task_result import TaskResult
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.time_bound import BoundedInstant
from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    is_epoch,
    is_sha256,
    is_uuid,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_int_list,
    read_list,
    read_object,
    read_optional_enum,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_str_list,
    read_time,
    read_uuid,
    require_exact_keys,
    require_keys,
    require_object,
)


class TaskOrigin(StrEnum):
    """How the task entered: a v1 submission (compatibility engagements only), Codex's
    attested ``delegate``, or the first task of an approved transition."""

    V1_SUBMIT = "v1_submit"
    DELEGATE = "delegate"
    TRANSITION = "transition"


class TerminationState(StrEnum):
    """``pending`` until every process of the task's tree is confirmed ended (``verified``)
    or bounded termination could not confirm it (``unverified``, with ``leftover_running``).
    The slot is released only on ``verified`` (section 8.2)."""

    PENDING = "pending"
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


@dataclass(frozen=True, slots=True)
class Termination:
    """The termination of a task's tree, apart from its settlement."""

    state: TerminationState = TerminationState.PENDING
    verified_at: datetime | None = None
    leftovers_ended: int = 0

    KEYS: ClassVar[frozenset[str]] = frozenset({"state", "verified_at", "leftovers_ended"})

    def __post_init__(self) -> None:
        if not isinstance(self.state, TerminationState):
            raise ValueError("termination.state must be a TerminationState")
        if (self.state is TerminationState.VERIFIED) != (self.verified_at is not None):
            raise ValueError("termination.verified_at is set exactly when verified")
        check_time(self.verified_at, "termination.verified_at", optional=True)
        count = self.leftovers_ended
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("termination.leftovers_ended must be an integer of at least 0")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "state": self.state.value,
            "verified_at": optional_time(self.verified_at),
            "leftovers_ended": self.leftovers_ended,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "termination"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_enum(document, "state", TerminationState, what),
            read_optional_time(document, "verified_at", what),
            read_int(document, "leftovers_ended", what),
        )


class EnforcementState(StrEnum):
    """One endpoint's enforcement of a deadline (section 6.6).

    ``freeze_late``: the freeze was confirmed after the signed time, no effect observed.
    ``cutoff_breach``: an independent instrument timestamped a project write or a new
    provider submission after it. Both are failures of the cutoff, never ``timed_out``.
    """

    PENDING = "pending"
    ON_TIME = "on_time"
    FREEZE_LATE = "freeze_late"
    CUTOFF_BREACH = "cutoff_breach"
    UNKNOWN = "unknown"


ENFORCEMENT_POINTS = ("cutoff", "closure", "freeze_requested", "freeze_confirmed", "exit_confirmed")
ENDPOINTS = ("launcher", "worker")


@dataclass(frozen=True, slots=True)
class EndpointEnforcement:
    """What one enforcement point recorded for a deadline: its points with [L, U] bounds."""

    state: EnforcementState = EnforcementState.PENDING
    deadline_at: datetime | None = None
    points: Mapping[str, BoundedInstant] = field(default_factory=dict)
    lateness_ns: int | None = None
    cause: str | None = None
    evidence: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"state", "deadline_at", "points", "lateness_ns", "cause", "evidence"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.state, EnforcementState):
            raise ValueError("enforcement.state must be an EnforcementState")
        check_time(self.deadline_at, "enforcement.deadline_at", optional=True)
        for name, instant in self.points.items():
            if name not in ENFORCEMENT_POINTS or not isinstance(instant, BoundedInstant):
                raise ValueError(f"enforcement point {name!r} is not a recorded point")
        late = self.state in {EnforcementState.FREEZE_LATE, EnforcementState.CUTOFF_BREACH}
        if late != (self.lateness_ns is not None):
            raise ValueError("lateness_ns is recorded exactly for a late freeze or a breach")
        if late and not self.cause:
            raise ValueError("a late freeze or a breach records its cause")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "state": self.state.value,
            "deadline_at": optional_time(self.deadline_at),
            "points": {name: point.to_dict() for name, point in sorted(self.points.items())},
            "lateness_ns": self.lateness_ns,
            "cause": self.cause,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "enforcement"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        points = read_object(document, "points", what)
        return cls(
            read_enum(document, "state", EnforcementState, what),
            read_optional_time(document, "deadline_at", what),
            {name: BoundedInstant.from_dict(point) for name, point in points.items()},
            read_optional_int(document, "lateness_ns", what),
            read_optional_str(document, "cause", what),
            read_optional_str(document, "evidence", what),
        )


class ExtensionOutcome(StrEnum):
    """An extension's one authoritative outcome, the launcher's record (D30).

    ``sent``: recorded and sent, the launcher's answer not yet read ("application unknown").
    """

    SENT = "sent"
    APPLIED = "applied"
    REFUSED = "refused"
    NOT_PROPAGATED = "not_propagated"


@dataclass(frozen=True, slots=True)
class DeadlineExtension:
    """One ``extend_deadline`` decision applied to a task, with each side's facts apart."""

    decision_id: str
    deadline_seen: datetime
    new_deadline: datetime
    outcome: ExtensionOutcome
    recorded_at: datetime
    reason: str | None = None
    launcher_deadline: datetime | None = None
    worker_deadline: datetime | None = None
    launcher_exit: str | None = None
    worker_exit: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "decision_id",
            "deadline_seen",
            "new_deadline",
            "outcome",
            "recorded_at",
            "reason",
            "launcher_deadline",
            "worker_deadline",
            "launcher_exit",
            "worker_exit",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.decision_id, "extension.decision_id")
        for name in ("deadline_seen", "new_deadline", "recorded_at"):
            check_time(getattr(self, name), f"extension.{name}")
        for name in ("launcher_deadline", "worker_deadline"):
            check_time(getattr(self, name), f"extension.{name}", optional=True)
        if not isinstance(self.outcome, ExtensionOutcome):
            raise ValueError("extension.outcome must be an ExtensionOutcome")
        if (self.outcome is ExtensionOutcome.REFUSED) != (self.reason is not None):
            raise ValueError("an extension records a reason exactly when refused")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "decision_id": self.decision_id,
            "deadline_seen": format_time(self.deadline_seen),
            "new_deadline": format_time(self.new_deadline),
            "outcome": self.outcome.value,
            "recorded_at": format_time(self.recorded_at),
            "reason": self.reason,
            "launcher_deadline": optional_time(self.launcher_deadline),
            "worker_deadline": optional_time(self.worker_deadline),
            "launcher_exit": self.launcher_exit,
            "worker_exit": self.worker_exit,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "extension"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            decision_id=read_uuid(document, "decision_id", what),
            deadline_seen=read_time(document, "deadline_seen", what),
            new_deadline=read_time(document, "new_deadline", what),
            outcome=read_enum(document, "outcome", ExtensionOutcome, what),
            recorded_at=read_time(document, "recorded_at", what),
            reason=read_optional_str(document, "reason", what),
            launcher_deadline=read_optional_time(document, "launcher_deadline", what),
            worker_deadline=read_optional_time(document, "worker_deadline", what),
            launcher_exit=read_optional_str(document, "launcher_exit", what),
            worker_exit=read_optional_str(document, "worker_exit", what),
        )


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """A task's record, stamped with its engagement, session and revision (R1a-07).

    The status rules are R1's (:class:`TaskResult`), except that a pruned success keeps no
    response (``response_pruned``, D15). ``payload_sha256`` is the digest an identical
    resubmission must match (otherwise ``task_id_conflict``); tombstones keep it for good.
    ``credential_generation`` and ``authorization_epoch`` record the authority the task was
    admitted under, against which the commitment revalidates (section 8.1).
    """

    task_id: str
    status: TaskStatus
    engagement_id: str
    claude_session_id: str
    selection_revision: int
    origin: TaskOrigin
    prompt_sha256: str
    payload_sha256: str
    execution_timeout_seconds: int
    dispatch_state: DispatchState
    accepted_at: datetime
    authorization_epoch: str
    response: str | None = None
    error: ErrorDetail | None = None
    thread_hint: str | None = None
    attestation_id: str | None = None
    transition_id: str | None = None
    credential_generation: int | None = None
    dispatch_id: str | None = None
    earlier_dispatch_ids: tuple[str, ...] = ()
    outcome_class: OutcomeClass | None = None
    deadline_at: datetime | None = None
    deadline_extensions: tuple[DeadlineExtension, ...] = ()
    session_verified: bool = False
    leftover_pids: tuple[int, ...] = ()
    termination: Termination = field(default_factory=Termination)
    delivery: DeliveryOutcome | None = None
    enforcement: Mapping[str, EndpointEnforcement] = field(default_factory=dict)
    response_pruned: bool = False
    settled_at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "task_id",
            "status",
            "response",
            "error",
            "engagement_id",
            "claude_session_id",
            "selection_revision",
            "thread_hint",
            "attestation_id",
            "origin",
            "transition_id",
            "prompt_sha256",
            "payload_sha256",
            "execution_timeout_seconds",
            "credential_generation",
            "authorization_epoch",
            "dispatch_id",
            "earlier_dispatch_ids",
            "dispatch_state",
            "outcome_class",
            "deadline_at",
            "deadline_extensions",
            "session_verified",
            "leftover_pids",
            "termination",
            "delivery",
            "enforcement",
            "response_pruned",
            "accepted_at",
            "settled_at",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.task_id, "task_id")
        if not isinstance(self.status, TaskStatus):
            raise ValueError("status must be a TaskStatus")
        check_uuid(self.engagement_id, "engagement_id")
        check_uuid(self.claude_session_id, "claude_session_id")
        rev = self.selection_revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise ValueError("selection_revision must be an integer of at least 0")
        if not isinstance(self.origin, TaskOrigin):
            raise ValueError("origin must be a TaskOrigin")
        for name in ("prompt_sha256", "payload_sha256"):
            if not is_sha256(getattr(self, name)):
                raise ValueError(f"{name} must be a SHA-256 digest")
        timeout = self.execution_timeout_seconds
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
            raise ValueError("execution_timeout_seconds must be an integer of at least 1")
        if not isinstance(self.dispatch_state, DispatchState):
            raise ValueError("dispatch_state must be a DispatchState")
        check_time(self.accepted_at, "accepted_at")
        if not is_epoch(self.authorization_epoch):
            raise ValueError("authorization_epoch must be an authorization epoch")
        for name in ("thread_hint", "attestation_id", "transition_id", "dispatch_id"):
            check_uuid(getattr(self, name), name, optional=True)
        if (self.origin is TaskOrigin.TRANSITION) != (self.transition_id is not None):
            raise ValueError("transition_id is set exactly for a transition's first task")
        if not all(is_uuid(item) for item in self.earlier_dispatch_ids):
            raise ValueError("earlier_dispatch_ids must be UUIDs")
        if self.dispatch_state.is_dispatched and (
            self.dispatch_id is None or self.deadline_at is None
        ):
            raise ValueError("a dispatched task records its dispatch id and deadline_at")
        check_time(self.deadline_at, "deadline_at", optional=True)
        check_time(self.settled_at, "settled_at", optional=True)
        if not all(
            isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
            for pid in self.leftover_pids
        ):
            raise ValueError("leftover_pids must be positive integers")
        for name, value in self.enforcement.items():
            if name not in ENDPOINTS or not isinstance(value, EndpointEnforcement):
                raise ValueError(f"enforcement endpoint {name!r} is unknown")
        self._check_status()

    def _check_status(self) -> None:
        if self.error is not None and not isinstance(self.error, ErrorDetail):
            raise ValueError("error must be an ErrorDetail or None")
        if self.status is TaskStatus.RUNNING:
            if self.response is not None or self.error is not None or self.settled_at:
                raise ValueError("a running task has no response, error or settlement")
            return
        if self.settled_at is None:
            raise ValueError("a finished task records settled_at")
        if self.status is TaskStatus.SUCCEEDED:
            if self.error is not None or (self.response is None) != self.response_pruned:
                raise ValueError("a succeeded task has its response, or is pruned")
            return
        if self.response is not None or self.error is None:
            raise ValueError(f"a {self.status} task has an error and no response")
        if self.error.code.category is not self.status:
            raise ValueError(f"error code {self.error.code} does not belong to {self.status}")

    @property
    def is_settled(self) -> bool:
        """``True`` once the outcome is known (settlement is not termination)."""
        return self.status is not TaskStatus.RUNNING

    def with_changes(self, **changes: Any) -> Self:
        """A copy with *changes*, validated again."""
        return replace(self, **changes)

    def tombstone(self) -> Self:
        """The record after pruning (D15): status, outcome class, error, digests and ids stay;
        the response text goes and ``response_pruned`` says so. Every settled status is pruned
        alike, so a v1-submitted task is kept whole or not at all (section 7.7)."""
        if not self.is_settled:
            raise ValueError("only a settled task is pruned")
        return replace(self, response=None, response_pruned=True)

    def to_v1_result(self) -> TaskResult:
        """R1's record shape, with v2-only codes mapped (section 7.7). A task closed before
        dispatch with a refusal (status ``rejected``, which R1's server never reports in a
        record) reads as R1's ``failed`` with ``executor_failed``: it could not start. A pruned
        record has no R1 form, since a v1 record is never shown without its response: the
        gateway answers it ``404``."""
        if self.response_pruned:
            raise ValueError("a pruned record has no R1 form")
        if self.error is None:
            if self.status is TaskStatus.SUCCEEDED and self.response is not None:
                return TaskResult.succeeded(self.task_id, self.response)
            return TaskResult.running(self.task_id)
        message = self.error.message
        if self.status is TaskStatus.REJECTED:
            return TaskResult.from_error(
                self.task_id,
                ErrorCode.EXECUTOR_FAILED,
                f"The task could not start: {message} (v2 code {self.error.code.value})",
            )
        code = self.error.code.v1_equivalent
        if code is not self.error.code:
            message = f"{message} (v2 code {self.error.code.value})"
        return TaskResult.from_error(self.task_id, code, message)

    def to_dict(self) -> dict[str, Any]:
        """The v2 wire form, also the host store's."""
        return {
            "task_id": self.task_id,
            "status": self.status.value,
            "response": self.response,
            "error": None if self.error is None else self.error.to_dict(),
            "engagement_id": self.engagement_id,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "thread_hint": self.thread_hint,
            "attestation_id": self.attestation_id,
            "origin": self.origin.value,
            "transition_id": self.transition_id,
            "prompt_sha256": self.prompt_sha256,
            "payload_sha256": self.payload_sha256,
            "execution_timeout_seconds": self.execution_timeout_seconds,
            "credential_generation": self.credential_generation,
            "authorization_epoch": self.authorization_epoch,
            "dispatch_id": self.dispatch_id,
            "earlier_dispatch_ids": list(self.earlier_dispatch_ids),
            "dispatch_state": self.dispatch_state.value,
            "outcome_class": None if self.outcome_class is None else self.outcome_class.value,
            "deadline_at": optional_time(self.deadline_at),
            "deadline_extensions": [item.to_dict() for item in self.deadline_extensions],
            "session_verified": self.session_verified,
            "leftover_pids": list(self.leftover_pids),
            "termination": self.termination.to_dict(),
            "delivery": None if self.delivery is None else self.delivery.value,
            "enforcement": {
                name: value.to_dict() for name, value in sorted(self.enforcement.items())
            },
            "response_pruned": self.response_pruned,
            "accepted_at": format_time(self.accepted_at),
            "settled_at": optional_time(self.settled_at),
        }

    @classmethod
    def from_dict(cls, value: object, *, strict: bool = True) -> Self:
        """Parse the v2 wire form; ``strict=False`` ignores unknown keys (a client, D14)."""
        what = "task"
        document = require_object(value, what)
        if strict:
            require_exact_keys(document, cls.KEYS, what)
        else:
            require_keys(document, cls.KEYS, what)
        error = read_optional_object(document, "error", what)
        status = read_str(document, "status", what)
        try:
            parsed_status = TaskStatus(status)
        except ValueError:
            raise ValueError(f"task.status {status!r} is not a known status") from None
        return cls(
            task_id=read_uuid(document, "task_id", what),
            status=parsed_status,
            response=read_optional_str(document, "response", what),
            error=None if error is None else ErrorDetail.from_dict(error),
            engagement_id=read_uuid(document, "engagement_id", what),
            claude_session_id=read_uuid(document, "claude_session_id", what),
            selection_revision=read_int(document, "selection_revision", what),
            thread_hint=read_optional_uuid(document, "thread_hint", what),
            attestation_id=read_optional_uuid(document, "attestation_id", what),
            origin=read_enum(document, "origin", TaskOrigin, what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            prompt_sha256=read_sha256(document, "prompt_sha256", what),
            payload_sha256=read_sha256(document, "payload_sha256", what),
            execution_timeout_seconds=read_int(document, "execution_timeout_seconds", what),
            credential_generation=read_optional_int(document, "credential_generation", what),
            authorization_epoch=read_str(document, "authorization_epoch", what),
            dispatch_id=read_optional_uuid(document, "dispatch_id", what),
            earlier_dispatch_ids=tuple(read_str_list(document, "earlier_dispatch_ids", what)),
            dispatch_state=read_enum(document, "dispatch_state", DispatchState, what),
            outcome_class=read_optional_enum(document, "outcome_class", OutcomeClass, what),
            deadline_at=read_optional_time(document, "deadline_at", what),
            deadline_extensions=tuple(
                DeadlineExtension.from_dict(item)
                for item in read_list(document, "deadline_extensions", what)
            ),
            session_verified=read_bool(document, "session_verified", what),
            leftover_pids=tuple(read_int_list(document, "leftover_pids", what)),
            termination=Termination.from_dict(read_object(document, "termination", what)),
            delivery=read_optional_enum(document, "delivery", DeliveryOutcome, what),
            enforcement={
                name: EndpointEnforcement.from_dict(item)
                for name, item in read_object(document, "enforcement", what).items()
            },
            response_pruned=read_bool(document, "response_pruned", what),
            accepted_at=read_time(document, "accepted_at", what),
            settled_at=read_optional_time(document, "settled_at", what),
        )
