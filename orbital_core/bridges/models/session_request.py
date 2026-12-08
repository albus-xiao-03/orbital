"""Codex's proposal to create and select a session, or to switch (R1a section 6.3)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.request_kind import RequestKind
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    encode_text,
    format_time,
    is_sha256,
    is_uuid,
    read_enum,
    read_int,
    read_optional_int,
    read_optional_str,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_str_list,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    sha256_hex,
)


@dataclass(frozen=True, slots=True)
class SessionRequest:
    """A request with its next input; at most one pending per engagement.

    The brief is kept as the exact text Codex attested; ``brief_sha256`` is the SHA-256 of
    its UTF-8 bytes. ``new_session_id`` is allocated when a create is recorded, so your
    document names it. ``transition_id`` is the id of the transition the current document
    proposes; a document you sign again after a supersession gets a new id, and the earlier
    ids are kept (``earlier_transition_ids``) so no launcher record is ever reused.
    """

    request_id: str
    engagement_id: str
    thread_hint: str | None
    attestation_id: str | None
    kind: RequestKind
    purpose: str
    target_session_id: str | None
    brief: str
    brief_sha256: str
    first_task_id: str
    execution_timeout_seconds: int
    expected_session_id: str | None
    expected_selection_revision: int
    state: RequestState
    created_at: datetime
    request_expires_at: datetime
    content_digest: str | None = None
    new_session_id: str | None = None
    transition_id: str | None = None
    decision_id: str | None = None
    applied_revision: int | None = None
    closed_reason: str | None = None
    superseded_decision_ids: tuple[str, ...] = ()
    earlier_transition_ids: tuple[str, ...] = ()

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "request_id",
            "engagement_id",
            "thread_hint",
            "attestation_id",
            "kind",
            "purpose",
            "target_session_id",
            "brief",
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
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.request_id, "request_id")
        check_uuid(self.engagement_id, "engagement_id")
        check_uuid(self.thread_hint, "thread_hint", optional=True)
        check_uuid(self.attestation_id, "attestation_id", optional=True)
        if not isinstance(self.kind, RequestKind):
            raise ValueError("kind must be a RequestKind")
        if not isinstance(self.purpose, str) or not self.purpose.strip():
            raise ValueError("purpose must be a non-blank string")
        if self.kind is RequestKind.SWITCH:
            check_uuid(self.target_session_id, "a switch's target_session_id")
            if self.new_session_id is not None:
                raise ValueError("a switch allocates no new session id")
        elif self.target_session_id is not None:
            raise ValueError("a create has no target_session_id")
        else:
            check_uuid(self.new_session_id, "a create's new_session_id")
        if not isinstance(self.brief, str) or not self.brief.strip():
            raise ValueError("brief must be non-blank text")
        if not is_sha256(self.brief_sha256) or sha256_hex(encode_text(self.brief)) != (
            self.brief_sha256
        ):
            raise ValueError("brief_sha256 must be the SHA-256 of the brief's UTF-8 bytes")
        check_uuid(self.first_task_id, "first_task_id")
        timeout = self.execution_timeout_seconds
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
            raise ValueError("execution_timeout_seconds must be an integer of at least 1")
        check_uuid(self.expected_session_id, "expected_session_id", optional=True)
        rev = self.expected_selection_revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise ValueError("expected_selection_revision must be an integer of at least 0")
        if (self.expected_session_id is None) != (rev == 0):
            raise ValueError("only an unbound selection (revision 0) has no expected session")
        if not isinstance(self.state, RequestState):
            raise ValueError("state must be a RequestState")
        check_time(self.created_at, "created_at")
        check_time(self.request_expires_at, "request_expires_at")
        if self.content_digest is not None and not is_sha256(self.content_digest):
            raise ValueError("content_digest must be a SHA-256 digest or None")
        check_uuid(self.transition_id, "transition_id", optional=True)
        check_uuid(self.decision_id, "decision_id", optional=True)
        if self.applied_revision is not None and (
            isinstance(self.applied_revision, bool)
            or not isinstance(self.applied_revision, int)
            or self.applied_revision < 1
        ):
            raise ValueError("applied_revision must be a positive integer or None")
        for name in ("superseded_decision_ids", "earlier_transition_ids"):
            values = getattr(self, name)
            if not isinstance(values, tuple) or not all(is_uuid(item) for item in values):
                raise ValueError(f"{name} must be a tuple of UUIDs")

    @property
    def brief_bytes(self) -> int:
        """The brief's size in UTF-8 bytes."""
        return len(encode_text(self.brief))

    @property
    def target_id(self) -> str:
        """The session the request would select: the named one, or the reserved fresh id."""
        target = self.target_session_id or self.new_session_id
        if target is None:  # __post_init__ guarantees one of them
            raise AssertionError("a request always has a target")
        return target

    def with_state(self, state: RequestState, *, reason: str | None = None, **changes: Any) -> Self:
        """This request in *state*, with *reason* when it closes."""
        return replace(self, state=state, closed_reason=reason, **changes)

    def summary(self) -> dict[str, Any]:
        """The request without its brief text, as the snapshot and logs show it."""
        document = self.to_dict()
        del document["brief"]
        return document

    def to_dict(self) -> dict[str, Any]:
        """Wire and store form, brief included."""
        return {
            "request_id": self.request_id,
            "engagement_id": self.engagement_id,
            "thread_hint": self.thread_hint,
            "attestation_id": self.attestation_id,
            "kind": self.kind.value,
            "purpose": self.purpose,
            "target_session_id": self.target_session_id,
            "brief": self.brief,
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
        """Strictly parse :meth:`to_dict`'s form."""
        what = "request"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        request = cls(
            request_id=read_uuid(document, "request_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            thread_hint=read_optional_uuid(document, "thread_hint", what),
            attestation_id=read_optional_uuid(document, "attestation_id", what),
            kind=read_enum(document, "kind", RequestKind, what),
            purpose=read_text(document, "purpose", what),
            target_session_id=read_optional_uuid(document, "target_session_id", what),
            brief=read_str(document, "brief", what),
            brief_sha256=read_sha256(document, "brief_sha256", what),
            first_task_id=read_uuid(document, "first_task_id", what),
            execution_timeout_seconds=read_int(document, "execution_timeout_seconds", what),
            expected_session_id=read_optional_uuid(document, "expected_session_id", what),
            expected_selection_revision=read_int(document, "expected_selection_revision", what),
            state=read_enum(document, "state", RequestState, what),
            created_at=read_time(document, "created_at", what),
            request_expires_at=read_time(document, "request_expires_at", what),
            content_digest=read_optional_str(document, "content_digest", what),
            new_session_id=read_optional_uuid(document, "new_session_id", what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            decision_id=read_optional_uuid(document, "decision_id", what),
            applied_revision=read_optional_int(document, "applied_revision", what),
            closed_reason=read_optional_str(document, "closed_reason", what),
            superseded_decision_ids=tuple(read_str_list(document, "superseded_decision_ids", what)),
            earlier_transition_ids=tuple(read_str_list(document, "earlier_transition_ids", what)),
        )
        if read_int(document, "brief_bytes", what) != request.brief_bytes:
            raise ValueError("request.brief_bytes does not match the brief")
        return request
