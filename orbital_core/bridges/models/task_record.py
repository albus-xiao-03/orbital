"""A task's v2 record: R1's result plus its binding, dispatch and evidence (R1a section 6.5),
and from R2 its capsule, what a settled task reports (R2 section 6.5), and its deferral for
capacity (R2 section 6.6)."""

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
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.executor_report import ExecutorReport
from orbital_core.bridges.models.outcome_class import OutcomeClass
from orbital_core.bridges.models.skill_installation import COORDINATOR_SKILL, revision_skill
from orbital_core.bridges.models.task_result import TaskResult
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.termination_state import TerminationState as TerminationState
from orbital_core.bridges.models.time_bound import BoundedInstant
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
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
    read_optional_sha256,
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
from orbital_core.bridges.models.worker_claims import WorkerClaims
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode


class TaskOrigin(StrEnum):
    """How the task entered: a v1 submission (compatibility engagements only), Codex's
    attested ``delegate``, or the first task of an approved transition."""

    V1_SUBMIT = "v1_submit"
    DELEGATE = "delegate"
    TRANSITION = "transition"


@dataclass(frozen=True, slots=True)
class Termination:
    """The termination of a task's tree, apart from its settlement (R1a section 8.2).

    ``at`` is when the state was established: required for ``verified``, which alone releases
    the slot; allowed for ``unverified``; never for ``pending``. ``sides`` holds each side's
    termination (``claude``, ``tools``) from R3 and is ``None`` in R2.

    Two wire forms: :meth:`to_dict` is R1a's (``verified_at``), which the executor's state
    documents carry over the executor link; :meth:`to_record_dict` is the record's, R2
    section 6.5's ``{"state", "at", "leftovers_ended", "sides"}``.
    """

    state: TerminationState = TerminationState.PENDING
    at: datetime | None = None
    leftovers_ended: int = 0
    sides: Mapping[str, Any] | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset({"state", "verified_at", "leftovers_ended"})
    RECORD_KEYS: ClassVar[frozenset[str]] = frozenset({"state", "at", "leftovers_ended", "sides"})

    def __post_init__(self) -> None:
        if not isinstance(self.state, TerminationState):
            raise ValueError("termination.state must be a TerminationState")
        if self.state is TerminationState.VERIFIED and self.at is None:
            raise ValueError("a verified termination records when (termination.at)")
        if self.state is TerminationState.PENDING and self.at is not None:
            raise ValueError("a pending termination has no time (termination.at)")
        check_time(self.at, "termination.at", optional=True)
        count = self.leftovers_ended
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("termination.leftovers_ended must be an integer of at least 0")
        if self.sides is not None:
            raise ValueError("termination.sides are recorded from R3; R2 records none")

    @property
    def verified_at(self) -> datetime | None:
        """When every process was confirmed ended, for a ``verified`` termination."""
        return self.at if self.state is TerminationState.VERIFIED else None

    def to_dict(self) -> dict[str, Any]:
        """R1a's wire form, the executor's: ``verified_at`` only for ``verified``."""
        return {
            "state": self.state.value,
            "verified_at": optional_time(self.verified_at),
            "leftovers_ended": self.leftovers_ended,
        }

    def to_record_dict(self) -> dict[str, Any]:
        """The record's wire form (R2 section 6.5)."""
        return {
            "state": self.state.value,
            "at": optional_time(self.at),
            "leftovers_ended": self.leftovers_ended,
            "sides": None,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse R1a's wire form."""
        what = "termination"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        state = read_enum(document, "state", TerminationState, what)
        verified_at = read_optional_time(document, "verified_at", what)
        if (state is TerminationState.VERIFIED) != (verified_at is not None):
            raise ValueError("termination.verified_at is set exactly when verified")
        return cls(state, verified_at, read_int(document, "leftovers_ended", what))

    @classmethod
    def from_record_dict(cls, value: object) -> Self:
        """Strictly parse the record's wire form."""
        what = "termination"
        document = require_object(value, what)
        require_exact_keys(document, cls.RECORD_KEYS, what)
        if read_optional_object(document, "sides", what) is not None:
            raise ValueError("termination.sides are recorded from R3; R2 records none")
        return cls(
            read_enum(document, "state", TerminationState, what),
            read_optional_time(document, "at", what),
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


class SkillLabel(StrEnum):
    """One of the launcher's three worker skill labels (R2 section 8.1), each established
    separately: ``verified``, ``unverified`` (a name proving nothing about bytes; never
    *invoked*'s), ``failed`` or ``not_observed``."""

    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    FAILED = "failed"
    NOT_OBSERVED = "not_observed"


class SkillCheck(StrEnum):
    """The host's advisory check of the Codex skill a delegation names: ``match`` when an
    active Codex registration of the engagement has that install id and revision; otherwise
    ``mismatch``. It refuses nothing; the file comparison is ``skills check``'s."""

    MATCH = "match"
    MISMATCH = "mismatch"


class ReportsState(StrEnum):
    """Whether a task's worker reports are all in (R2 section 6.2, step 5).

    * ``pending``: the final report sequence has not been ingested; also while the link is
      down.
    * ``complete``: every event up to the final sequence is ingested, and ``cut_off`` is 0.
    * ``incomplete``: an admitted report was lost (``cut_off`` above 0), events below the
      final sequence cannot be read, or the final sequence did not arrive in time while the
      executor's state stream was delivering.
    """

    PENDING = "pending"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


MAX_STATEMENT_TEXT = 200
"""The longest value a worker statement keeps, in characters."""


@dataclass(frozen=True, slots=True)
class WorkerStatement:
    """The worker's own ``skill_loaded`` statement (R2 section 6.1): advisory, recorded beside
    the launcher's labels and never changing them."""

    event_id: str
    skill: str
    revision: str | None
    install_id: str | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"event_id", "skill", "revision", "install_id"})

    def __post_init__(self) -> None:
        check_uuid(self.event_id, "worker_statement.event_id")
        for name in ("skill", "revision", "install_id"):
            value = getattr(self, name)
            if value is None and name != "skill":
                continue
            if not isinstance(value, str) or not value or len(value) > MAX_STATEMENT_TEXT:
                raise ValueError(
                    f"worker_statement.{name} must be 1 to {MAX_STATEMENT_TEXT} characters"
                )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "event_id": self.event_id,
            "skill": self.skill,
            "revision": self.revision,
            "install_id": self.install_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "worker_statement"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "event_id", what),
            read_str(document, "skill", what),
            read_optional_str(document, "revision", what),
            read_optional_str(document, "install_id", what),
        )


@dataclass(frozen=True, slots=True)
class WorkerSkillEvidence:
    """How the worker skill reached the task, and what established it (R2 section 6.5).

    * ``mode``: ``loaded`` or ``quoted`` as the delegation asked, decided at intake;
      ``disabled`` when the launcher loads no worker skill (scope ``off``, or a launcher
      without worker skills) or the engagement has no worker skill registered.
    * ``install_id``: the registered worker skill's at intake; at settlement, the one the
      run carried, which the labels are about.
    * ``installed``, ``selected``, ``invoked``: the launcher's labels, all three from the
      dispatch's record once the process ended, or none when the run carried no worker
      plugin (or has not ended).
    * ``worker_statement``: the worker's own statement, kept apart from the labels.
    """

    mode: WorkerSkillMode = WorkerSkillMode.DISABLED
    install_id: str | None = None
    installed: SkillLabel | None = None
    selected: SkillLabel | None = None
    invoked: SkillLabel | None = None
    worker_statement: WorkerStatement | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"mode", "install_id", "installed", "selected", "invoked", "worker_statement"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.mode, WorkerSkillMode):
            raise ValueError("worker_skill.mode must be a WorkerSkillMode")
        check_uuid(self.install_id, "worker_skill.install_id", optional=True)
        labels = (self.installed, self.selected, self.invoked)
        if not all(label is None for label in labels) and not all(
            isinstance(label, SkillLabel) for label in labels
        ):
            raise ValueError("worker_skill records all three labels or none")
        if self.invoked is SkillLabel.UNVERIFIED:
            raise ValueError("worker_skill.invoked is never unverified")
        if self.worker_statement is not None and not isinstance(
            self.worker_statement, WorkerStatement
        ):
            raise ValueError("worker_skill.worker_statement must be a WorkerStatement")

    @property
    def labelled(self) -> bool:
        """Whether the launcher's labels are recorded."""
        return self.installed is not None

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "mode": self.mode.value,
            "install_id": self.install_id,
            "installed": None if self.installed is None else self.installed.value,
            "selected": None if self.selected is None else self.selected.value,
            "invoked": None if self.invoked is None else self.invoked.value,
            "worker_statement": None
            if self.worker_statement is None
            else self.worker_statement.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "worker_skill"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        statement = read_optional_object(document, "worker_statement", what)
        return cls(
            mode=read_enum(document, "mode", WorkerSkillMode, what),
            install_id=read_optional_uuid(document, "install_id", what),
            installed=read_optional_enum(document, "installed", SkillLabel, what),
            selected=read_optional_enum(document, "selected", SkillLabel, what),
            invoked=read_optional_enum(document, "invoked", SkillLabel, what),
            worker_statement=None if statement is None else WorkerStatement.from_dict(statement),
        )


@dataclass(frozen=True, slots=True)
class CodexSkill:
    """The coordinator skill a delegation named (``--skill-revision``, ``--skill-install-id``)
    and the host's advisory :class:`SkillCheck` of it (``None`` where none was made)."""

    revision: str
    install_id: str
    check: SkillCheck | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset({"revision", "install_id", "check"})

    def __post_init__(self) -> None:
        if revision_skill(self.revision) != COORDINATOR_SKILL:
            raise ValueError(
                f"codex_skill.revision must be {COORDINATOR_SKILL}@<package version>+<12 hex "
                f"digits>, not {self.revision!r}"
            )
        check_uuid(self.install_id, "codex_skill.install_id")
        if self.check is not None and not isinstance(self.check, SkillCheck):
            raise ValueError("codex_skill.check must be a SkillCheck or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "revision": self.revision,
            "install_id": self.install_id,
            "check": None if self.check is None else self.check.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "codex_skill"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_str(document, "revision", what),
            read_uuid(document, "install_id", what),
            read_optional_enum(document, "check", SkillCheck, what),
        )


@dataclass(frozen=True, slots=True)
class EventSummary:
    """A task's events at a glance (R2 sections 6.2, 6.5, 6.6).

    * ``latest_seq``, ``earliest_retained_seq``: the host's sequence range for the task.
    * ``late``: events ingested after ``reports_state`` became ``incomplete``.
    * ``reports_state``: :class:`ReportsState`.
    * ``final_sequence``: the executor's last ``executor_seq`` of each event class, once
      published; ``None`` before.
    * ``cut_off``: admitted reports lost in the drain or unfinished at its expiry.
    * ``refused_late``: reports refused after the cutoff; never changes completeness.
    * ``missing``: the ranges of ``executor_seq`` below the final sequence that cannot be read,
      each ``[first, last]``.
    """

    latest_seq: int
    earliest_retained_seq: int
    late: int
    reports_state: ReportsState
    final_sequence: Mapping[str, int] | None
    cut_off: int
    refused_late: int
    missing: tuple[tuple[int, int], ...] = ()

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "latest_seq",
            "earliest_retained_seq",
            "late",
            "reports_state",
            "final_sequence",
            "cut_off",
            "refused_late",
            "missing",
        }
    )

    def __post_init__(self) -> None:
        for name in ("latest_seq", "earliest_retained_seq", "late", "cut_off", "refused_late"):
            check_non_negative_int(getattr(self, name), f"events.{name}")
        if not isinstance(self.reports_state, ReportsState):
            raise ValueError("events.reports_state must be a ReportsState")
        if self.final_sequence is not None:
            for name, seq in self.final_sequence.items():
                if not isinstance(name, str) or not name:
                    raise ValueError("events.final_sequence is keyed by event class")
                check_non_negative_int(seq, f"events.final_sequence.{name}")
        previous = 0
        for item in self.missing:
            if (
                not isinstance(item, tuple)
                or len(item) != 2
                or not all(isinstance(n, int) and not isinstance(n, bool) for n in item)
                or not previous < item[0] <= item[1]
            ):
                raise ValueError("events.missing holds ascending, disjoint [first, last] ranges")
            previous = item[1]
        if self.reports_state is ReportsState.COMPLETE and (
            self.cut_off or self.missing or self.final_sequence is None
        ):
            raise ValueError(
                "complete reports have their final sequence, no cut-off and nothing missing"
            )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "latest_seq": self.latest_seq,
            "earliest_retained_seq": self.earliest_retained_seq,
            "late": self.late,
            "reports_state": self.reports_state.value,
            "final_sequence": None
            if self.final_sequence is None
            else dict(sorted(self.final_sequence.items())),
            "cut_off": self.cut_off,
            "refused_late": self.refused_late,
            "missing": [[first, last] for first, last in self.missing],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "events"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        final = read_optional_object(document, "final_sequence", what)
        missing: list[tuple[int, int]] = []
        for item in read_list(document, "missing", what):
            if not isinstance(item, list) or len(item) != 2:
                raise ValueError("events.missing holds [first, last] ranges")
            missing.append((item[0], item[1]))
        return cls(
            latest_seq=read_int(document, "latest_seq", what),
            earliest_retained_seq=read_int(document, "earliest_retained_seq", what),
            late=read_int(document, "late", what),
            reports_state=read_enum(document, "reports_state", ReportsState, what),
            final_sequence=None
            if final is None
            else {name: read_int(final, name, f"{what}.final_sequence") for name in final},
            cut_off=read_int(document, "cut_off", what),
            refused_late=read_int(document, "refused_late", what),
            missing=tuple(missing),
        )


class DeferralReason(StrEnum):
    """What capacity an admitted task waits for before its dispatch (R2 section 6.6, D18): the
    ``reason`` of its ``task_deferred`` events and of its record's ``deferred``.

    * ``report_capacity``: the host's capacity ledger has no room for the task's reservation
      beside the reservations held for unfinished streams;
    * ``store_physical``: the host store's measured size is above its physical limit, or the
      volume's free space is below its floor (D20);
    * ``outbox_capacity``: the executor's outbox has no room for the task's control reserve.
    """

    REPORT_CAPACITY = "report_capacity"
    STORE_PHYSICAL = "store_physical"
    OUTBOX_CAPACITY = "outbox_capacity"


@dataclass(frozen=True, slots=True)
class TaskDeferral:
    """A task's deferral for capacity (R2 section 6.6, D18), shown in its record while it waits
    before its dispatch: the capacity it waits for now, the tasks whose unfinished streams hold
    what it waits on (oldest first; none when it waits for the store), and since when it
    waits."""

    reason: DeferralReason
    waiting_on: tuple[str, ...]
    since: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"reason", "waiting_on", "since"})

    def __post_init__(self) -> None:
        what = "deferred"
        if not isinstance(self.reason, DeferralReason):
            raise ValueError(f"{what}.reason must be a DeferralReason")
        if not isinstance(self.waiting_on, tuple) or not all(
            is_uuid(item) for item in self.waiting_on
        ):
            raise ValueError(f"{what}.waiting_on must be task ids")
        if len(set(self.waiting_on)) != len(self.waiting_on):
            raise ValueError(f"{what}.waiting_on names each task once")
        check_time(self.since, f"{what}.since")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reason": self.reason.value,
            "waiting_on": list(self.waiting_on),
            "since": format_time(self.since),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "deferred"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_enum(document, "reason", DeferralReason, what),
            tuple(read_str_list(document, "waiting_on", what)),
            read_time(document, "since", what),
        )


R1A_KEYS: frozenset[str] = frozenset(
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
"""R1a's record: what a task document written before R2 holds (its ``termination`` in R1a's
form)."""

CAPSULE_KEYS: frozenset[str] = frozenset(
    {
        "execution_mode",
        "brief_sha256",
        "brief_bytes",
        "executor_report",
        "worker_claims",
        "discrepancy",
        "worker_skill",
        "codex_skill",
        "follow_up_of",
        "worker_reports_enabled",
        "refused_reports",
        "events",
    }
)
"""R2 section 6.5's capsule, on every record R2 writes."""

DEFERRAL_KEYS: frozenset[str] = frozenset({"deferred"})
"""R2 section 6.6's deferral for capacity (D18), on every record R2 writes: ``null`` unless
the task waits before its dispatch for capacity."""


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """A task's record, stamped with its engagement, session and revision (R1a-07).

    The status rules are R1's (:class:`TaskResult`), except that a pruned success keeps no
    response (``response_pruned``, D15). ``payload_sha256`` is the digest an identical
    resubmission must match (otherwise ``task_id_conflict``); tombstones keep it for good.
    ``credential_generation`` and ``authorization_epoch`` record the authority the task was
    admitted under, against which the commitment revalidates (section 8.1).

    The capsule (R2 section 6.5) is on every record, each field empty until its phase fills
    it: ``brief_sha256`` and ``brief_bytes`` name the exact prompt bytes the grant releases
    (``brief_sha256`` is ``prompt_sha256``; a record written before R2 has no byte count);
    ``executor_report`` is frozen at settlement with the status; ``worker_claims`` and
    ``discrepancy`` come from the reports admitted before the reporting cutoff.

    ``deferred`` shows a deferral for capacity (R2 section 6.6, D18) while the task waits
    for it before its dispatch: what it waits for, on which tasks and since when. It is
    ``null`` otherwise; the task's ``task_deferred`` events keep the history.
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
    execution_mode: ExecutionMode = ExecutionMode.HEADLESS
    brief_sha256: str | None = None
    brief_bytes: int | None = None
    executor_report: ExecutorReport | None = None
    worker_claims: WorkerClaims | None = None
    discrepancy: str | None = None
    worker_skill: WorkerSkillEvidence = field(default_factory=WorkerSkillEvidence)
    codex_skill: CodexSkill | None = None
    follow_up_of: str | None = None
    worker_reports_enabled: bool = False
    refused_reports: int = 0
    events: EventSummary | None = None
    deferred: TaskDeferral | None = None

    KEYS: ClassVar[frozenset[str]] = R1A_KEYS | CAPSULE_KEYS | DEFERRAL_KEYS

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
        self._check_capsule()

    def _check_capsule(self) -> None:
        if not isinstance(self.termination, Termination):
            raise ValueError("termination must be a Termination")
        if not isinstance(self.execution_mode, ExecutionMode):
            raise ValueError("execution_mode must be an ExecutionMode")
        if self.brief_sha256 is None:
            object.__setattr__(self, "brief_sha256", self.prompt_sha256)
        elif self.brief_sha256 != self.prompt_sha256:
            raise ValueError("brief_sha256 names the prompt's bytes (prompt_sha256)")
        if self.brief_bytes is not None:
            check_non_negative_int(self.brief_bytes, "brief_bytes")
        if self.executor_report is not None and not isinstance(
            self.executor_report, ExecutorReport
        ):
            raise ValueError("executor_report must be an ExecutorReport or None")
        if self.executor_report is not None and not self.is_settled:
            raise ValueError("an executor report is recorded at settlement")
        if self.worker_claims is not None and not isinstance(self.worker_claims, WorkerClaims):
            raise ValueError("worker_claims must be WorkerClaims or None")
        if self.discrepancy is not None and (
            not isinstance(self.discrepancy, str) or not self.discrepancy
        ):
            raise ValueError("discrepancy must be a sentence or None")
        if not isinstance(self.worker_skill, WorkerSkillEvidence):
            raise ValueError("worker_skill must be WorkerSkillEvidence")
        if self.codex_skill is not None and not isinstance(self.codex_skill, CodexSkill):
            raise ValueError("codex_skill must be a CodexSkill or None")
        check_uuid(self.follow_up_of, "follow_up_of", optional=True)
        if self.follow_up_of == self.task_id:
            raise ValueError("a task is not a follow-up of itself")
        if not isinstance(self.worker_reports_enabled, bool):
            raise ValueError("worker_reports_enabled must be a boolean")
        check_non_negative_int(self.refused_reports, "refused_reports")
        if self.events is not None and not isinstance(self.events, EventSummary):
            raise ValueError("events must be an EventSummary or None")
        if self.deferred is not None:
            if not isinstance(self.deferred, TaskDeferral):
                raise ValueError("deferred must be a TaskDeferral or None")
            if self.is_settled or self.dispatch_state is not DispatchState.DEFERRED:
                raise ValueError("only a task waiting before its dispatch shows a deferral")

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
            "termination": self.termination.to_record_dict(),
            "delivery": None if self.delivery is None else self.delivery.value,
            "enforcement": {
                name: value.to_dict() for name, value in sorted(self.enforcement.items())
            },
            "response_pruned": self.response_pruned,
            "accepted_at": format_time(self.accepted_at),
            "settled_at": optional_time(self.settled_at),
            "execution_mode": self.execution_mode.value,
            "brief_sha256": self.brief_sha256,
            "brief_bytes": self.brief_bytes,
            "executor_report": None
            if self.executor_report is None
            else self.executor_report.to_dict(),
            "worker_claims": None if self.worker_claims is None else self.worker_claims.to_dict(),
            "discrepancy": self.discrepancy,
            "worker_skill": self.worker_skill.to_dict(),
            "codex_skill": None if self.codex_skill is None else self.codex_skill.to_dict(),
            "follow_up_of": self.follow_up_of,
            "worker_reports_enabled": self.worker_reports_enabled,
            "refused_reports": self.refused_reports,
            "events": None if self.events is None else self.events.to_dict(),
            "deferred": None if self.deferred is None else self.deferred.to_dict(),
        }

    @classmethod
    def _written_before_r2(cls, document: Mapping[str, Any], *, strict: bool) -> bool:
        """Whether *document* is a record written before R2 (exactly R1a's keys, its
        ``termination`` in R1a's form) rather than R2's; a mixture is refused."""
        present = frozenset(document)
        if strict:
            if present == R1A_KEYS:
                return True
            require_exact_keys(document, cls.KEYS, "task")
            return False
        if present >= R1A_KEYS and not present & (CAPSULE_KEYS | DEFERRAL_KEYS):
            return True
        require_keys(document, cls.KEYS, "task")
        return False

    @staticmethod
    def _capsule(document: Mapping[str, Any]) -> dict[str, Any]:
        """The capsule fields of an R2 record, with its deferral."""
        what = "task"
        report = read_optional_object(document, "executor_report", what)
        claims = read_optional_object(document, "worker_claims", what)
        codex = read_optional_object(document, "codex_skill", what)
        events = read_optional_object(document, "events", what)
        deferred = read_optional_object(document, "deferred", what)
        return {
            "termination": Termination.from_record_dict(read_object(document, "termination", what)),
            "execution_mode": read_enum(document, "execution_mode", ExecutionMode, what),
            "brief_sha256": read_optional_sha256(document, "brief_sha256", what),
            "brief_bytes": read_optional_int(document, "brief_bytes", what),
            "executor_report": None if report is None else ExecutorReport.from_dict(report),
            "worker_claims": None if claims is None else WorkerClaims.from_dict(claims),
            "discrepancy": read_optional_str(document, "discrepancy", what),
            "worker_skill": WorkerSkillEvidence.from_dict(
                read_object(document, "worker_skill", what)
            ),
            "codex_skill": None if codex is None else CodexSkill.from_dict(codex),
            "follow_up_of": read_optional_uuid(document, "follow_up_of", what),
            "worker_reports_enabled": read_bool(document, "worker_reports_enabled", what),
            "refused_reports": read_int(document, "refused_reports", what),
            "events": None if events is None else EventSummary.from_dict(events),
            "deferred": None if deferred is None else TaskDeferral.from_dict(deferred),
        }

    @classmethod
    def from_dict(cls, value: object, *, strict: bool = True) -> Self:
        """Parse the v2 wire form; ``strict=False`` ignores unknown keys (a client, D14).

        A record written before R2 (R1a's keys exactly) reads with the capsule's R1a values:
        ``headless``, the brief's digest from ``prompt_sha256`` and no byte count, no report,
        the worker skill ``disabled``, worker reports off, no refused report."""
        what = "task"
        document = require_object(value, what)
        if cls._written_before_r2(document, strict=strict):
            capsule: dict[str, Any] = {
                "termination": Termination.from_dict(read_object(document, "termination", what))
            }
        else:
            capsule = cls._capsule(document)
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
            delivery=read_optional_enum(document, "delivery", DeliveryOutcome, what),
            enforcement={
                name: EndpointEnforcement.from_dict(item)
                for name, item in read_object(document, "enforcement", what).items()
            },
            response_pruned=read_bool(document, "response_pruned", what),
            accepted_at=read_time(document, "accepted_at", what),
            settled_at=read_optional_time(document, "settled_at", what),
            **capsule,
        )
