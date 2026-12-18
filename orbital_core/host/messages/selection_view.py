"""The engagement and its selection as the monitor shows them: R1a's selection record with
every part typed, and the activation of a switch (plan R3 6.5, 9.2; R1a section 7.6).

The host builds it from its selection snapshot (:meth:`SelectionView.from_snapshot`), whose
parts are checked with exact keys there, so a part that gains a key fails the conversion
rather than vanishing from the monitor. The app decodes it as every response, by R1a D14.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.engagement import EngagementMode
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.recovery_hold import RecoveryHold
from orbital_core.bridges.models.request_kind import RequestKind
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.selection_snapshot import (
    SelectionPointer,
    SelectionSnapshot,
    WorkingSummary,
)
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.transition_kind import TransitionKind
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    is_epoch,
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
    read_sha256,
    read_str,
    read_str_list,
    read_time,
    read_uuid,
    require_exact_keys,
    require_keys,
    require_object,
)


class ActivationState(StrEnum):
    """Where a switch's activation stands: the rows of plan R3 6.5's activation table.

    * ``waiting``: the signature was received; waiting for quiescence and capacity.
    * ``a_ending``: A's end was authorized and A is ending.
    * ``closed_before_b``: A ended and the switch closed before B started.
    * ``superseded``: a host restart superseded the switch before B's dispatch.
    * ``b_starting``: B's dispatch is open and B is starting.
    * ``b_not_ready``: B runs but is not ready.
    * ``prompt_released``: B's first prompt was released, with no admission yet.
    * ``committed``: B was admitted and the revision committed.
    * ``failed``: a start-up failure, a gate refusal or a verified provider error.
    * ``aborted_before_release``, ``aborted_after_release``: Abort activation won, before or
      after the first prompt's release.
    * ``uncertain``: the admission is ambiguous until reconciliation.
    """

    WAITING = "waiting"
    A_ENDING = "a_ending"
    CLOSED_BEFORE_B = "closed_before_b"
    SUPERSEDED = "superseded"
    B_STARTING = "b_starting"
    B_NOT_READY = "b_not_ready"
    PROMPT_RELEASED = "prompt_released"
    COMMITTED = "committed"
    FAILED = "failed"
    ABORTED_BEFORE_RELEASE = "aborted_before_release"
    ABORTED_AFTER_RELEASE = "aborted_after_release"
    UNCERTAIN = "uncertain"


def _check_optional_text(value: object, what: str) -> None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{what} must be a string or None")


def _strict(part: object, keys: frozenset[str], what: str) -> Mapping[str, Any]:
    """*part* checked with exact keys: how the host converts its own snapshot's parts."""
    document = require_object(part, what)
    require_exact_keys(document, keys, what)
    return document


@dataclass(frozen=True, slots=True)
class EngagementView:
    """The open engagement as the selection record publishes it, with its execution mode
    (plan R3 D9): ``headless`` until the operator switches interactive mode on."""

    engagement_id: str
    mode: EngagementMode
    codex_thread_id: str | None
    workdir: str
    label: str | None
    created_at: datetime
    closed_at: datetime | None
    execution_mode: ExecutionMode

    SUMMARY_KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "engagement_id",
            "mode",
            "codex_thread_id",
            "workdir",
            "label",
            "created_at",
            "closed_at",
        }
    )
    """The keys of the engagement's summary in R1a's selection record."""
    REQUIRED: ClassVar[tuple[str, ...]] = (*sorted(SUMMARY_KEYS), "execution_mode")

    def __post_init__(self) -> None:
        check_uuid(self.engagement_id, "engagement.engagement_id")
        if not isinstance(self.mode, EngagementMode):
            raise ValueError("engagement.mode must be an EngagementMode")
        check_uuid(self.codex_thread_id, "engagement.codex_thread_id", optional=True)
        if not isinstance(self.workdir, str):
            raise ValueError("engagement.workdir must be a string")
        _check_optional_text(self.label, "engagement.label")
        check_time(self.created_at, "engagement.created_at")
        check_time(self.closed_at, "engagement.closed_at", optional=True)
        if not isinstance(self.execution_mode, ExecutionMode):
            raise ValueError("engagement.execution_mode must be an ExecutionMode")

    @classmethod
    def from_summary(cls, summary: object, execution_mode: ExecutionMode) -> Self:
        """The host's engagement summary, checked with exact keys, and its execution mode."""
        document = _strict(summary, cls.SUMMARY_KEYS, "engagement")
        return cls.from_dict({**document, "execution_mode": execution_mode.value})

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "engagement_id": self.engagement_id,
            "mode": self.mode.value,
            "codex_thread_id": self.codex_thread_id,
            "workdir": self.workdir,
            "label": self.label,
            "created_at": format_time(self.created_at),
            "closed_at": optional_time(self.closed_at),
            "execution_mode": self.execution_mode.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "engagement"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            engagement_id=read_uuid(document, "engagement_id", what),
            mode=read_enum(document, "mode", EngagementMode, what),
            codex_thread_id=read_optional_uuid(document, "codex_thread_id", what),
            workdir=read_str(document, "workdir", what),
            label=read_optional_str(document, "label", what),
            created_at=read_time(document, "created_at", what),
            closed_at=read_optional_time(document, "closed_at", what),
            execution_mode=read_enum(document, "execution_mode", ExecutionMode, what),
        )


@dataclass(frozen=True, slots=True)
class PendingRequestView:
    """The open session request, as the selection record publishes it: every field but the
    brief's text, which the decision document carries in full (plan R3 6.5)."""

    request_id: str
    engagement_id: str
    thread_hint: str | None
    attestation_id: str | None
    kind: RequestKind
    purpose: str
    target_session_id: str | None
    brief_sha256: str
    brief_bytes: int
    first_task_id: str
    execution_timeout_seconds: int
    expected_session_id: str | None
    expected_selection_revision: int
    state: RequestState
    created_at: datetime
    request_expires_at: datetime
    content_digest: str | None
    new_session_id: str | None
    transition_id: str | None
    decision_id: str | None
    applied_revision: int | None
    closed_reason: str | None
    superseded_decision_ids: tuple[str, ...]
    earlier_transition_ids: tuple[str, ...]

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "request_id",
        "engagement_id",
        "thread_hint",
        "attestation_id",
        "kind",
        "purpose",
        "target_session_id",
        "brief_sha256",
        "brief_bytes",
        "first_task_id",
        "execution_timeout_seconds",
        "expected_session_id",
        "expected_selection_revision",
        "state",
        "created_at",
        "request_expires_at",
        "content_digest",
        "new_session_id",
        "transition_id",
        "decision_id",
        "applied_revision",
        "closed_reason",
        "superseded_decision_ids",
        "earlier_transition_ids",
    )

    def __post_init__(self) -> None:
        for name in ("request_id", "engagement_id", "first_task_id"):
            check_uuid(getattr(self, name), f"pending_request.{name}")
        for name in (
            "thread_hint",
            "attestation_id",
            "target_session_id",
            "expected_session_id",
            "new_session_id",
            "transition_id",
            "decision_id",
        ):
            check_uuid(getattr(self, name), f"pending_request.{name}", optional=True)
        if not isinstance(self.kind, RequestKind):
            raise ValueError("pending_request.kind must be a RequestKind")
        if not isinstance(self.state, RequestState):
            raise ValueError("pending_request.state must be a RequestState")
        if not isinstance(self.purpose, str):
            raise ValueError("pending_request.purpose must be a string")
        if not is_sha256(self.brief_sha256):
            raise ValueError("pending_request.brief_sha256 must be a SHA-256 digest")
        if self.content_digest is not None and not is_sha256(self.content_digest):
            raise ValueError("pending_request.content_digest must be a SHA-256 digest or None")
        for name in ("brief_bytes", "execution_timeout_seconds", "expected_selection_revision"):
            check_non_negative_int(getattr(self, name), f"pending_request.{name}")
        if self.applied_revision is not None:
            check_non_negative_int(self.applied_revision, "pending_request.applied_revision")
        check_time(self.created_at, "pending_request.created_at")
        check_time(self.request_expires_at, "pending_request.request_expires_at")
        _check_optional_text(self.closed_reason, "pending_request.closed_reason")
        for name in ("superseded_decision_ids", "earlier_transition_ids"):
            values = getattr(self, name)
            if not isinstance(values, tuple):
                raise ValueError(f"pending_request.{name} must be a tuple")
            for item in values:
                check_uuid(item, f"pending_request.{name}[]")

    @classmethod
    def from_summary(cls, summary: object) -> Self:
        """The host's request summary, checked with exact keys."""
        return cls.from_dict(_strict(summary, frozenset(cls.REQUIRED), "pending_request"))

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "request_id": self.request_id,
            "engagement_id": self.engagement_id,
            "thread_hint": self.thread_hint,
            "attestation_id": self.attestation_id,
            "kind": self.kind.value,
            "purpose": self.purpose,
            "target_session_id": self.target_session_id,
            "brief_sha256": self.brief_sha256,
            "brief_bytes": self.brief_bytes,
            "first_task_id": self.first_task_id,
            "execution_timeout_seconds": self.execution_timeout_seconds,
            "expected_session_id": self.expected_session_id,
            "expected_selection_revision": self.expected_selection_revision,
            "state": self.state.value,
            "created_at": format_time(self.created_at),
            "request_expires_at": format_time(self.request_expires_at),
            "content_digest": self.content_digest,
            "new_session_id": self.new_session_id,
            "transition_id": self.transition_id,
            "decision_id": self.decision_id,
            "applied_revision": self.applied_revision,
            "closed_reason": self.closed_reason,
            "superseded_decision_ids": list(self.superseded_decision_ids),
            "earlier_transition_ids": list(self.earlier_transition_ids),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "pending_request"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            request_id=read_uuid(document, "request_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            thread_hint=read_optional_uuid(document, "thread_hint", what),
            attestation_id=read_optional_uuid(document, "attestation_id", what),
            kind=read_enum(document, "kind", RequestKind, what),
            purpose=read_str(document, "purpose", what),
            target_session_id=read_optional_uuid(document, "target_session_id", what),
            brief_sha256=read_sha256(document, "brief_sha256", what),
            brief_bytes=read_int(document, "brief_bytes", what),
            first_task_id=read_uuid(document, "first_task_id", what),
            execution_timeout_seconds=read_int(document, "execution_timeout_seconds", what),
            expected_session_id=read_optional_uuid(document, "expected_session_id", what),
            expected_selection_revision=read_int(document, "expected_selection_revision", what),
            state=read_enum(document, "state", RequestState, what),
            created_at=read_time(document, "created_at", what),
            request_expires_at=read_time(document, "request_expires_at", what),
            content_digest=read_optional_sha256(document, "content_digest", what),
            new_session_id=read_optional_uuid(document, "new_session_id", what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            decision_id=read_optional_uuid(document, "decision_id", what),
            applied_revision=read_optional_int(document, "applied_revision", what),
            closed_reason=read_optional_str(document, "closed_reason", what),
            superseded_decision_ids=tuple(read_str_list(document, "superseded_decision_ids", what)),
            earlier_transition_ids=tuple(read_str_list(document, "earlier_transition_ids", what)),
        )


@dataclass(frozen=True, slots=True)
class TransitionSummaryView:
    """The last closed transition, as the selection record summarizes it."""

    transition_id: str
    kind: TransitionKind
    event: TransitionEvent
    closure: TransitionClosure | None
    from_session_id: str | None
    to_session_id: str | None
    revision: int | None
    committed_at: datetime | None
    updated_at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "transition_id",
        "kind",
        "event",
        "closure",
        "from_session_id",
        "to_session_id",
        "revision",
        "committed_at",
        "updated_at",
    )

    def __post_init__(self) -> None:
        check_uuid(self.transition_id, "last_transition.transition_id")
        if not isinstance(self.kind, TransitionKind):
            raise ValueError("last_transition.kind must be a TransitionKind")
        if not isinstance(self.event, TransitionEvent):
            raise ValueError("last_transition.event must be a TransitionEvent")
        if self.closure is not None and not isinstance(self.closure, TransitionClosure):
            raise ValueError("last_transition.closure must be a TransitionClosure or None")
        check_uuid(self.from_session_id, "last_transition.from_session_id", optional=True)
        check_uuid(self.to_session_id, "last_transition.to_session_id", optional=True)
        if self.revision is not None:
            check_non_negative_int(self.revision, "last_transition.revision")
        check_time(self.committed_at, "last_transition.committed_at", optional=True)
        check_time(self.updated_at, "last_transition.updated_at")

    @classmethod
    def from_summary(cls, summary: object) -> Self:
        """The host's transition summary, checked with exact keys."""
        return cls.from_dict(_strict(summary, frozenset(cls.REQUIRED), "last_transition"))

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "transition_id": self.transition_id,
            "kind": self.kind.value,
            "event": self.event.value,
            "closure": None if self.closure is None else self.closure.value,
            "from_session_id": self.from_session_id,
            "to_session_id": self.to_session_id,
            "revision": self.revision,
            "committed_at": optional_time(self.committed_at),
            "updated_at": format_time(self.updated_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "last_transition"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            transition_id=read_uuid(document, "transition_id", what),
            kind=read_enum(document, "kind", TransitionKind, what),
            event=read_enum(document, "event", TransitionEvent, what),
            closure=read_optional_enum(document, "closure", TransitionClosure, what),
            from_session_id=read_optional_uuid(document, "from_session_id", what),
            to_session_id=read_optional_uuid(document, "to_session_id", what),
            revision=read_optional_int(document, "revision", what),
            committed_at=read_optional_time(document, "committed_at", what),
            updated_at=read_time(document, "updated_at", what),
        )


@dataclass(frozen=True, slots=True)
class TransitionMarkerView:
    """The open transition and the event it reached."""

    transition_id: str
    event: TransitionEvent
    updated_at: datetime | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("transition_id", "event", "updated_at")

    def __post_init__(self) -> None:
        check_uuid(self.transition_id, "transition.transition_id")
        if not isinstance(self.event, TransitionEvent):
            raise ValueError("transition.event must be a TransitionEvent")
        check_time(self.updated_at, "transition.updated_at", optional=True)

    @classmethod
    def from_summary(cls, summary: object) -> Self:
        """The host's transition marker, checked with exact keys."""
        return cls.from_dict(_strict(summary, frozenset(cls.REQUIRED), "transition"))

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "transition_id": self.transition_id,
            "event": self.event.value,
            "updated_at": optional_time(self.updated_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "transition"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            transition_id=read_uuid(document, "transition_id", what),
            event=read_enum(document, "event", TransitionEvent, what),
            updated_at=read_optional_time(document, "updated_at", what),
        )


@dataclass(frozen=True, slots=True)
class ActivationFailureView:
    """The last transition, when it closed as a failed activation: its id, closure and time."""

    transition_id: str
    closure: TransitionClosure | None
    at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = ("transition_id", "closure", "at")

    def __post_init__(self) -> None:
        check_uuid(self.transition_id, "last_activation_failure.transition_id")
        if self.closure is not None and not isinstance(self.closure, TransitionClosure):
            raise ValueError("last_activation_failure.closure must be a TransitionClosure or None")
        check_time(self.at, "last_activation_failure.at")

    @classmethod
    def from_summary(cls, summary: object) -> Self:
        """The host's activation failure, checked with exact keys."""
        return cls.from_dict(_strict(summary, frozenset(cls.REQUIRED), "last_activation_failure"))

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "transition_id": self.transition_id,
            "closure": None if self.closure is None else self.closure.value,
            "at": format_time(self.at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "last_activation_failure"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            transition_id=read_uuid(document, "transition_id", what),
            closure=read_optional_enum(document, "closure", TransitionClosure, what),
            at=read_time(document, "at", what),
        )


@dataclass(frozen=True, slots=True)
class StoreConditionView:
    """Whether a store can be written, as its last write found it (R1a section 8.6, disk
    pressure): ``since`` (its first failed write) and ``detail`` (the last one) are set exactly
    while it cannot be. The host's own store, the launcher's and the executor's each have one."""

    writable: bool
    since: datetime | None
    detail: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("writable", "since", "detail")

    def __post_init__(self) -> None:
        if not isinstance(self.writable, bool):
            raise ValueError("store.writable must be a boolean")
        check_time(self.since, "store.since", optional=True)
        _check_optional_text(self.detail, "store.detail")
        unset = self.since is None and self.detail is None
        both = self.since is not None and self.detail is not None
        if not (unset if self.writable else both):
            raise ValueError("since and detail are set exactly while the store cannot be written")

    @classmethod
    def from_summary(cls, summary: object, what: str) -> Self:
        """A store's condition as the host holds it, checked with exact keys."""
        return cls.from_dict(_strict(summary, frozenset(cls.REQUIRED), what), what)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "writable": self.writable,
            "since": optional_time(self.since),
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "store") -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            writable=read_bool(document, "writable", what),
            since=read_optional_time(document, "since", what),
            detail=read_optional_str(document, "detail", what),
        )


def _optional_store(part: object, what: str) -> StoreConditionView | None:
    """A component's store condition in the host's summary: ``None`` until it said."""
    return None if part is None else StoreConditionView.from_summary(part, what)


@dataclass(frozen=True, slots=True)
class ExecutorLinkView:
    """The executor link: reachable, the executor's epoch, the last record sequence applied,
    and the executor's store as it last said (``None`` until it said)."""

    reachable: bool
    epoch: str | None
    last_applied_sequence: int
    store: StoreConditionView | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("reachable", "epoch", "last_applied_sequence", "store")

    def __post_init__(self) -> None:
        if not isinstance(self.reachable, bool):
            raise ValueError("executor.reachable must be a boolean")
        if self.epoch is not None and not is_epoch(self.epoch):
            raise ValueError("executor.epoch must be an epoch or None")
        check_non_negative_int(self.last_applied_sequence, "executor.last_applied_sequence")
        if self.store is not None and not isinstance(self.store, StoreConditionView):
            raise ValueError("executor.store must be a StoreConditionView or None")

    @classmethod
    def from_summary(cls, summary: object) -> Self:
        """The host's executor summary, checked with exact keys, its store's too."""
        document = _strict(summary, frozenset(cls.REQUIRED), "executor")
        _optional_store(document["store"], "executor.store")
        return cls.from_dict(document)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reachable": self.reachable,
            "epoch": self.epoch,
            "last_applied_sequence": self.last_applied_sequence,
            "store": None if self.store is None else self.store.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "executor"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        store = read_optional_object(document, "store", what)
        return cls(
            reachable=read_bool(document, "reachable", what),
            epoch=read_optional_str(document, "epoch", what),
            last_applied_sequence=read_int(document, "last_applied_sequence", what),
            store=None if store is None else StoreConditionView.from_dict(store, "executor.store"),
        )


@dataclass(frozen=True, slots=True)
class LauncherLinkView:
    """The launcher link as the selection record shows it: reachable, the launcher's
    instance, the Claude Code version it reported, the dispatch that holds the slot, the
    gate refusals counted since its start, and the launcher's store as it last said (``None``
    until it said)."""

    reachable: bool
    instance: str | None
    claude_code: str | None
    open_dispatch: str | None
    gate_refusals_since_start: int
    store: StoreConditionView | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "reachable",
        "instance",
        "claude_code",
        "open_dispatch",
        "gate_refusals_since_start",
        "store",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.reachable, bool):
            raise ValueError("launcher.reachable must be a boolean")
        check_uuid(self.instance, "launcher.instance", optional=True)
        _check_optional_text(self.claude_code, "launcher.claude_code")
        check_uuid(self.open_dispatch, "launcher.open_dispatch", optional=True)
        check_non_negative_int(self.gate_refusals_since_start, "launcher.gate_refusals")
        if self.store is not None and not isinstance(self.store, StoreConditionView):
            raise ValueError("launcher.store must be a StoreConditionView or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reachable": self.reachable,
            "instance": self.instance,
            "claude_code": self.claude_code,
            "open_dispatch": self.open_dispatch,
            "gate_refusals_since_start": self.gate_refusals_since_start,
            "store": None if self.store is None else self.store.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "launcher"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        store = read_optional_object(document, "store", what)
        return cls(
            reachable=read_bool(document, "reachable", what),
            instance=read_optional_uuid(document, "instance", what),
            claude_code=read_optional_str(document, "claude_code", what),
            open_dispatch=read_optional_uuid(document, "open_dispatch", what),
            gate_refusals_since_start=read_int(document, "gate_refusals_since_start", what),
            store=None if store is None else StoreConditionView.from_dict(store, "launcher.store"),
        )


@dataclass(frozen=True, slots=True)
class EnforcementView:
    """The enforcement points as the selection record shows them: the launcher link, the
    relay link, and the host's own store: as last measured against its bounds (R2 section
    6.6), passed through as the host reports it, and whether it can be written (R1a section
    8.6)."""

    launcher: LauncherLinkView
    relay_reachable: bool
    host_physical: Mapping[str, Any] | None
    host_store: StoreConditionView

    KEYS: ClassVar[frozenset[str]] = frozenset({"launcher", "relay", "host"})
    REQUIRED: ClassVar[tuple[str, ...]] = ("launcher", "relay", "host")
    HOST_KEYS: ClassVar[tuple[str, ...]] = ("physical", "store")

    def __post_init__(self) -> None:
        if not isinstance(self.launcher, LauncherLinkView):
            raise ValueError("enforcement.launcher must be a LauncherLinkView")
        if not isinstance(self.relay_reachable, bool):
            raise ValueError("enforcement.relay.reachable must be a boolean")
        if self.host_physical is not None and not isinstance(self.host_physical, Mapping):
            raise ValueError("enforcement.host.physical must be a JSON object or None")
        if not isinstance(self.host_store, StoreConditionView):
            raise ValueError("enforcement.host.store must be a StoreConditionView")

    @classmethod
    def from_summary(cls, summary: object) -> Self:
        """The host's enforcement summary, checked with exact keys at every level."""
        document = _strict(summary, cls.KEYS, "enforcement")
        launcher = _strict(document["launcher"], frozenset(LauncherLinkView.REQUIRED), "launcher")
        _optional_store(launcher["store"], "launcher.store")
        _strict(document["relay"], frozenset({"reachable"}), "relay")
        host = _strict(document["host"], frozenset(cls.HOST_KEYS), "host")
        StoreConditionView.from_summary(host["store"], "host.store")
        return cls.from_dict(document)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "launcher": self.launcher.to_dict(),
            "relay": {"reachable": self.relay_reachable},
            "host": {
                "physical": None if self.host_physical is None else dict(self.host_physical),
                "store": self.host_store.to_dict(),
            },
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "enforcement"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        relay = read_object(document, "relay", what)
        require_keys(relay, ("reachable",), "enforcement.relay")
        host = read_object(document, "host", what)
        require_keys(host, cls.HOST_KEYS, "enforcement.host")
        physical = read_optional_object(host, "physical", "enforcement.host")
        return cls(
            launcher=LauncherLinkView.from_dict(read_object(document, "launcher", what)),
            relay_reachable=read_bool(relay, "reachable", "enforcement.relay"),
            host_physical=None if physical is None else dict(physical),
            host_store=StoreConditionView.from_dict(
                read_object(host, "store", "enforcement.host"), "enforcement.host.store"
            ),
        )


@dataclass(frozen=True, slots=True)
class ActivationView:
    """A switch's activation, row by row of plan R3 6.5's table.

    ``a_terminal_id`` is A's terminal (``None`` when A had no live process) and
    ``b_terminal_id`` B's, once B's PTY exists. ``first_prompt`` is B's first prompt's
    delivery: ``None`` before there is a dispatch to deliver it under, ``not_released`` on a
    positive record, ``unknown`` once released and until a response. ``control_generation``
    is B's, which Abort activation and an uncertain activation's ``process`` Stop carry.
    """

    state: ActivationState
    transition_id: str
    a_terminal_id: str | None
    b_terminal_id: str | None
    first_prompt: DeliveryOutcome | None
    control_generation: int | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "state",
        "transition_id",
        "a_terminal_id",
        "b_terminal_id",
        "first_prompt",
        "control_generation",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.state, ActivationState):
            raise ValueError("activation.state must be an ActivationState")
        check_uuid(self.transition_id, "activation.transition_id")
        check_uuid(self.a_terminal_id, "activation.a_terminal_id", optional=True)
        check_uuid(self.b_terminal_id, "activation.b_terminal_id", optional=True)
        if self.first_prompt is not None and not isinstance(self.first_prompt, DeliveryOutcome):
            raise ValueError("activation.first_prompt must be a DeliveryOutcome or None")
        if self.control_generation is not None:
            check_non_negative_int(self.control_generation, "activation.control_generation")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "state": self.state.value,
            "transition_id": self.transition_id,
            "a_terminal_id": self.a_terminal_id,
            "b_terminal_id": self.b_terminal_id,
            "first_prompt": None if self.first_prompt is None else self.first_prompt.value,
            "control_generation": self.control_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "activation"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            state=read_enum(document, "state", ActivationState, what),
            transition_id=read_uuid(document, "transition_id", what),
            a_terminal_id=read_optional_uuid(document, "a_terminal_id", what),
            b_terminal_id=read_optional_uuid(document, "b_terminal_id", what),
            first_prompt=read_optional_enum(document, "first_prompt", DeliveryOutcome, what),
            control_generation=read_optional_int(document, "control_generation", what),
        )


@dataclass(frozen=True, slots=True)
class SelectionView:
    """The snapshot's ``selection`` and the ``selection`` status item.

    R1a's selection record (``GET /v2/selection``), without its ``snapshot_version`` and
    ``host_instance_id``, which the monitor's envelope carries, and with ``activation``, the
    open switch's activation (``None`` when no switch is open).
    """

    as_of: datetime
    authorization_epoch: str
    working: WorkingSummary
    engagement: EngagementView | None
    selection: SelectionPointer | None
    pending_request: PendingRequestView | None
    holds: tuple[RecoveryHold, ...]
    last_transition: TransitionSummaryView | None
    transition: TransitionMarkerView | None
    last_activation_failure: ActivationFailureView | None
    executor: ExecutorLinkView
    enforcement: EnforcementView
    activation: ActivationView | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "as_of",
        "authorization_epoch",
        "working",
        "engagement",
        "selection",
        "pending_request",
        "holds",
        "last_transition",
        "transition",
        "last_activation_failure",
        "executor",
        "enforcement",
        "activation",
    )

    def __post_init__(self) -> None:
        check_time(self.as_of, "selection.as_of")
        if not is_epoch(self.authorization_epoch):
            raise ValueError("selection.authorization_epoch must be an authorization epoch")
        if not isinstance(self.working, WorkingSummary):
            raise ValueError("selection.working must be a WorkingSummary")
        typed = (
            ("engagement", EngagementView),
            ("selection", SelectionPointer),
            ("pending_request", PendingRequestView),
            ("last_transition", TransitionSummaryView),
            ("transition", TransitionMarkerView),
            ("last_activation_failure", ActivationFailureView),
            ("activation", ActivationView),
        )
        for name, kind in typed:
            value = getattr(self, name)
            if value is not None and not isinstance(value, kind):
                raise ValueError(f"selection.{name} must be a {kind.__name__} or None")
        if not isinstance(self.holds, tuple) or not all(
            isinstance(item, RecoveryHold) for item in self.holds
        ):
            raise ValueError("selection.holds must be a tuple of RecoveryHold")
        if not isinstance(self.executor, ExecutorLinkView):
            raise ValueError("selection.executor must be an ExecutorLinkView")
        if not isinstance(self.enforcement, EnforcementView):
            raise ValueError("selection.enforcement must be an EnforcementView")

    @classmethod
    def from_snapshot(
        cls,
        snapshot: SelectionSnapshot,
        execution_mode: ExecutionMode,
        activation: ActivationView | None,
    ) -> Self:
        """The host's selection snapshot, every part typed and checked with exact keys, with
        the engagement's execution mode and the open switch's activation."""
        return cls(
            as_of=snapshot.as_of,
            authorization_epoch=snapshot.authorization_epoch,
            working=snapshot.working,
            engagement=None
            if snapshot.engagement is None
            else EngagementView.from_summary(snapshot.engagement, execution_mode),
            selection=snapshot.selection,
            pending_request=None
            if snapshot.pending_request is None
            else PendingRequestView.from_summary(snapshot.pending_request),
            holds=tuple(RecoveryHold.from_dict(item) for item in snapshot.holds),
            last_transition=None
            if snapshot.last_transition is None
            else TransitionSummaryView.from_summary(snapshot.last_transition),
            transition=None
            if snapshot.transition is None
            else TransitionMarkerView.from_summary(snapshot.transition),
            last_activation_failure=None
            if snapshot.last_activation_failure is None
            else ActivationFailureView.from_summary(snapshot.last_activation_failure),
            executor=ExecutorLinkView.from_summary(snapshot.executor),
            enforcement=EnforcementView.from_summary(snapshot.enforcement),
            activation=activation,
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "as_of": format_time(self.as_of),
            "authorization_epoch": self.authorization_epoch,
            "working": self.working.to_dict(),
            "engagement": None if self.engagement is None else self.engagement.to_dict(),
            "selection": None if self.selection is None else self.selection.to_dict(),
            "pending_request": None
            if self.pending_request is None
            else self.pending_request.to_dict(),
            "holds": [item.to_dict() for item in self.holds],
            "last_transition": None
            if self.last_transition is None
            else self.last_transition.to_dict(),
            "transition": None if self.transition is None else self.transition.to_dict(),
            "last_activation_failure": None
            if self.last_activation_failure is None
            else self.last_activation_failure.to_dict(),
            "executor": self.executor.to_dict(),
            "enforcement": self.enforcement.to_dict(),
            "activation": None if self.activation is None else self.activation.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "selection"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        engagement = read_optional_object(document, "engagement", what)
        selection = read_optional_object(document, "selection", what)
        pending = read_optional_object(document, "pending_request", what)
        last = read_optional_object(document, "last_transition", what)
        transition = read_optional_object(document, "transition", what)
        failure = read_optional_object(document, "last_activation_failure", what)
        activation = read_optional_object(document, "activation", what)
        return cls(
            as_of=read_time(document, "as_of", what),
            authorization_epoch=read_str(document, "authorization_epoch", what),
            working=WorkingSummary.from_dict(read_object(document, "working", what)),
            engagement=None if engagement is None else EngagementView.from_dict(engagement),
            selection=None if selection is None else SelectionPointer.from_dict(selection),
            pending_request=None if pending is None else PendingRequestView.from_dict(pending),
            holds=tuple(
                RecoveryHold.from_dict(item) for item in read_list(document, "holds", what)
            ),
            last_transition=None if last is None else TransitionSummaryView.from_dict(last),
            transition=None if transition is None else TransitionMarkerView.from_dict(transition),
            last_activation_failure=None
            if failure is None
            else ActivationFailureView.from_dict(failure),
            executor=ExecutorLinkView.from_dict(read_object(document, "executor", what)),
            enforcement=EnforcementView.from_dict(read_object(document, "enforcement", what)),
            activation=None if activation is None else ActivationView.from_dict(activation),
        )
