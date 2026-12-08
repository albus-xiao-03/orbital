"""Your signed decision document: what you see is what you sign (R1a section 6.4, D2, D14)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.decision_context import (
    DecisionContext,
    DecisionUnsupportedError,
    must_understand,
    require_version,
)
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.engagement import EngagementMode
from orbital_core.bridges.models.utils import (
    canonical_json,
    check_time,
    check_uuid,
    decode_canonical_json,
    encode_text,
    format_time,
    is_epoch,
    is_sha256,
    read_bool,
    read_int,
    read_object,
    read_optional_str,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_text,
    read_time,
    read_uuid,
    require_object,
    sha256_hex,
)

DOCUMENT_TYPE = "orbital-decision"
DOCUMENT_VERSION = 1
SIGNING_NAMESPACE = "orbital-decision@v1"
PRINCIPAL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,127}")


class DecisionOperation(StrEnum):
    """The operations an R1a authority implements.

    ``credential_rotate`` is the signed rotation of the coordinator credential (section 7.3).
    """

    ENGAGEMENT_CREATE = "engagement_create"
    ENGAGEMENT_CLOSE = "engagement_close"
    CREDENTIAL_ROTATE = "credential_rotate"
    CREATE_AND_SELECT = "create_and_select"
    SWITCH = "switch"
    SELECT_EXISTING = "select_existing"
    CREATE = "create"
    CANCEL_DEFERRED = "cancel_deferred"
    RECOVER_RESOLVE = "recover_resolve"
    EXTEND_DEADLINE = "extend_deadline"

    @property
    def answers_request(self) -> bool:
        """``True`` for the operations that decide a Codex request (approve or deny)."""
        return self in {DecisionOperation.CREATE_AND_SELECT, DecisionOperation.SWITCH}

    @property
    def is_transition(self) -> bool:
        """``True`` when an approval starts a transition and carries a first task."""
        return self in {
            DecisionOperation.CREATE_AND_SELECT,
            DecisionOperation.SWITCH,
            DecisionOperation.SELECT_EXISTING,
            DecisionOperation.CREATE,
        }


COMMON_KEYS = frozenset(
    {
        "type",
        "version",
        "decision_id",
        "request_id",
        "transition_id",
        "operation",
        "verdict",
        "engagement_id",
        "authorization_epoch",
        "approval_expires_at",
        "decided_by",
        "decided_at",
    }
)
TRANSITION_KEYS = frozenset(
    {"source", "target", "purpose", "brief", "brief_sha256", "brief_bytes", "context", "first_task"}
)
EXTRA_KEYS: Mapping[DecisionOperation, frozenset[str]] = {
    DecisionOperation.ENGAGEMENT_CREATE: frozenset({"engagement"}),
    DecisionOperation.ENGAGEMENT_CLOSE: frozenset(),
    DecisionOperation.CREDENTIAL_ROTATE: frozenset(),
    DecisionOperation.CREATE_AND_SELECT: TRANSITION_KEYS,
    DecisionOperation.SWITCH: TRANSITION_KEYS,
    DecisionOperation.SELECT_EXISTING: TRANSITION_KEYS,
    DecisionOperation.CREATE: TRANSITION_KEYS,
    DecisionOperation.CANCEL_DEFERRED: frozenset(),
    DecisionOperation.RECOVER_RESOLVE: frozenset({"hold_id", "resolution"}),
    DecisionOperation.EXTEND_DEADLINE: frozenset({"extension"}),
}


def document_keys(operation: DecisionOperation, verdict: DecisionVerdict) -> frozenset[str]:
    """The exact key set of a version 1 document for *operation* and *verdict*.

    A denial carries only the common fields: it changes nothing but its request's state.
    """
    if verdict is DecisionVerdict.DENY:
        return COMMON_KEYS
    return COMMON_KEYS | EXTRA_KEYS[operation]


@dataclass(frozen=True, slots=True)
class EngagementSpec:
    """What an ``engagement_create`` document creates."""

    mode: EngagementMode
    codex_thread_id: str | None
    workdir: str
    label: str | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"mode", "codex_thread_id", "workdir", "label"})

    def __post_init__(self) -> None:
        if not isinstance(self.mode, EngagementMode):
            raise ValueError("engagement.mode must be an EngagementMode")
        if self.mode is EngagementMode.BOUND:
            check_uuid(self.codex_thread_id, "a bound engagement's codex_thread_id")
        elif self.codex_thread_id is not None:
            raise ValueError("a compatibility engagement has no Codex thread")
        if not isinstance(self.workdir, str) or not self.workdir.startswith("/"):
            raise ValueError("engagement.workdir must be an absolute path")
        if self.label is not None and (not isinstance(self.label, str) or not self.label.strip()):
            raise ValueError("engagement.label must be a non-blank string or null")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "mode": self.mode.value,
            "codex_thread_id": self.codex_thread_id,
            "workdir": self.workdir,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "engagement"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        mode = read_str(document, "mode", what)
        try:
            parsed = EngagementMode(mode)
        except ValueError:
            raise DecisionUnsupportedError(f"engagement.mode {mode!r} is not implemented") from None
        return cls(
            parsed,
            read_optional_uuid(document, "codex_thread_id", what),
            read_str(document, "workdir", what),
            read_optional_str(document, "label", what),
        )


@dataclass(frozen=True, slots=True)
class DecisionSource:
    """The selection the change starts from: Codex thread, session and revision."""

    codex_thread_id: str | None
    claude_session_id: str | None
    selection_revision: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"codex_thread_id", "claude_session_id", "selection_revision"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.codex_thread_id, "source.codex_thread_id", optional=True)
        check_uuid(self.claude_session_id, "source.claude_session_id", optional=True)
        rev = self.selection_revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise ValueError("source.selection_revision must be an integer of at least 0")
        if (self.claude_session_id is None) != (rev == 0):
            raise ValueError("only an unbound selection (revision 0) has no source session")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "codex_thread_id": self.codex_thread_id,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "source"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_optional_uuid(document, "codex_thread_id", what),
            read_optional_uuid(document, "claude_session_id", what),
            read_int(document, "selection_revision", what),
        )


@dataclass(frozen=True, slots=True)
class DecisionTarget:
    """The session the change selects: a fresh id reserved for it, or an existing session."""

    fresh: bool
    session_id: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"fresh", "session_id"})

    def __post_init__(self) -> None:
        if not isinstance(self.fresh, bool):
            raise ValueError("target.fresh must be a boolean")
        check_uuid(self.session_id, "target.session_id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"fresh": self.fresh, "session_id": self.session_id}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "target"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(read_bool(document, "fresh", what), read_uuid(document, "session_id", what))


@dataclass(frozen=True, slots=True)
class FirstTask:
    """The approved first task and its signed absolute cutoff (OD-12)."""

    task_id: str
    execution_cutoff_at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"task_id", "execution_cutoff_at"})

    def __post_init__(self) -> None:
        check_uuid(self.task_id, "first_task.task_id")
        check_time(self.execution_cutoff_at, "first_task.execution_cutoff_at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "task_id": self.task_id,
            "execution_cutoff_at": format_time(self.execution_cutoff_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "first_task"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "task_id", what), read_time(document, "execution_cutoff_at", what)
        )


@dataclass(frozen=True, slots=True)
class ExtensionSpec:
    """An ``extend_deadline``: the task, its dispatch, the deadline you saw and the new one."""

    task_id: str
    dispatch_id: str
    deadline_seen: datetime
    new_deadline: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"task_id", "dispatch_id", "deadline_seen", "new_deadline"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.task_id, "extension.task_id")
        check_uuid(self.dispatch_id, "extension.dispatch_id")
        check_time(self.deadline_seen, "extension.deadline_seen")
        check_time(self.new_deadline, "extension.new_deadline")
        if self.new_deadline <= self.deadline_seen:
            raise ValueError("an extension's new deadline must be later than the one it replaces")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "task_id": self.task_id,
            "dispatch_id": self.dispatch_id,
            "deadline_seen": format_time(self.deadline_seen),
            "new_deadline": format_time(self.new_deadline),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "extension"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "task_id", what),
            read_uuid(document, "dispatch_id", what),
            read_time(document, "deadline_seen", what),
            read_time(document, "new_deadline", what),
        )


@dataclass(frozen=True, slots=True)
class OperatorDecision:
    """A parsed version 1 decision document.

    The host renders the canonical bytes (:meth:`canonical_bytes`), ``orbital-control``
    parses those exact bytes (:meth:`from_bytes`), displays every field and signs the same
    bytes with ``ssh-keygen -Y sign -n orbital-decision@v1``. Parsing is must-understand: an
    unknown field, an unimplemented document, ``context`` or ``history`` version or an
    unimplemented operation raises :class:`DecisionUnsupportedError` before anything else is read;
    other malformations raise ``ValueError``. Cross-field rules (the brief's digest, the
    approval expiry against the cutoff, the request's fields) are the verifier's, checked in
    the order of section 8.3.
    """

    decision_id: str
    operation: DecisionOperation
    verdict: DecisionVerdict
    engagement_id: str
    authorization_epoch: str
    approval_expires_at: datetime
    decided_by: str
    decided_at: datetime
    request_id: str | None = None
    transition_id: str | None = None
    engagement: EngagementSpec | None = None
    source: DecisionSource | None = None
    target: DecisionTarget | None = None
    purpose: str | None = None
    brief: str | None = None
    brief_sha256: str | None = None
    brief_bytes: int | None = None
    context: DecisionContext | None = None
    first_task: FirstTask | None = None
    hold_id: str | None = None
    resolution: str | None = None
    extension: ExtensionSpec | None = None

    def __post_init__(self) -> None:
        check_uuid(self.decision_id, "decision_id")
        if not isinstance(self.operation, DecisionOperation):
            raise ValueError("operation must be a DecisionOperation")
        if not isinstance(self.verdict, DecisionVerdict):
            raise ValueError("verdict must be a DecisionVerdict")
        if self.verdict is DecisionVerdict.DENY and not self.operation.answers_request:
            raise ValueError(f"{self.operation} cannot be denied; only a request can")
        check_uuid(self.engagement_id, "engagement_id")
        if not is_epoch(self.authorization_epoch):
            raise ValueError("authorization_epoch must be 128 bits of lowercase hex")
        check_time(self.approval_expires_at, "approval_expires_at")
        if not isinstance(self.decided_by, str) or not PRINCIPAL_PATTERN.fullmatch(self.decided_by):
            raise ValueError("decided_by must be a principal such as alice@macbook")
        check_time(self.decided_at, "decided_at")
        check_uuid(self.request_id, "request_id", optional=True)
        check_uuid(self.transition_id, "transition_id", optional=True)
        self._check_shape()

    def _check_shape(self) -> None:
        present = {
            name
            for name in (*TRANSITION_KEYS, "engagement", "hold_id", "resolution", "extension")
            if getattr(self, name) is not None
        }
        expected = document_keys(self.operation, self.verdict) - COMMON_KEYS
        if present != expected:
            raise ValueError(
                f"a {self.verdict} {self.operation} document carries exactly "
                f"{sorted(expected) or 'no extra fields'}"
            )
        op = self.operation
        needs_request = op.answers_request or op is DecisionOperation.CANCEL_DEFERRED
        if needs_request != (self.request_id is not None):
            raise ValueError(f"a {op} document {'names' if needs_request else 'has no'} request")
        needs_transition = (
            op.is_transition and self.verdict is DecisionVerdict.APPROVE
        ) or op is DecisionOperation.CANCEL_DEFERRED
        if needs_transition != (self.transition_id is not None):
            raise ValueError(
                f"a {self.verdict} {op} document {'names' if needs_transition else 'has no'} "
                "transition"
            )
        if self.brief is not None and not self.brief.strip():
            raise ValueError("brief must not be blank")
        if self.brief_sha256 is not None and not is_sha256(self.brief_sha256):
            raise ValueError("brief_sha256 must be a SHA-256 digest")
        if self.brief_bytes is not None and (
            isinstance(self.brief_bytes, bool)
            or not isinstance(self.brief_bytes, int)
            or self.brief_bytes < 1
        ):
            raise ValueError("brief_bytes must be a positive integer")
        if self.purpose is not None and not self.purpose.strip():
            raise ValueError("purpose must not be blank")
        if self.hold_id is not None:
            check_uuid(self.hold_id, "hold_id")
        if self.resolution is not None and not self.resolution.strip():
            raise ValueError("resolution must not be blank")

    @property
    def brief_digest_matches(self) -> bool:
        """``True`` when ``brief_sha256`` and ``brief_bytes`` describe ``brief`` exactly."""
        if self.brief is None:
            return self.brief_sha256 is None and self.brief_bytes is None
        try:
            data = encode_text(self.brief)
        except ValueError:
            return False
        return self.brief_sha256 == sha256_hex(data) and self.brief_bytes == len(data)

    def to_dict(self) -> dict[str, Any]:
        """The document's fields, exactly the keys :func:`document_keys` names."""
        document: dict[str, Any] = {
            "type": DOCUMENT_TYPE,
            "version": DOCUMENT_VERSION,
            "decision_id": self.decision_id,
            "request_id": self.request_id,
            "transition_id": self.transition_id,
            "operation": self.operation.value,
            "verdict": self.verdict.value,
            "engagement_id": self.engagement_id,
            "authorization_epoch": self.authorization_epoch,
            "approval_expires_at": format_time(self.approval_expires_at),
            "decided_by": self.decided_by,
            "decided_at": format_time(self.decided_at),
        }
        if self.engagement is not None:
            document["engagement"] = self.engagement.to_dict()
        if self.source is not None:
            document["source"] = self.source.to_dict()
        if self.target is not None:
            document["target"] = self.target.to_dict()
        for name in ("purpose", "brief", "brief_sha256", "brief_bytes", "hold_id", "resolution"):
            value = getattr(self, name)
            if value is not None:
                document[name] = value
        if self.context is not None:
            document["context"] = self.context.to_dict()
        if self.first_task is not None:
            document["first_task"] = self.first_task.to_dict()
        if self.extension is not None:
            document["extension"] = self.extension.to_dict()
        return document

    def canonical_bytes(self) -> bytes:
        """The canonical bytes you sign and the host keeps unchanged."""
        return canonical_json(self.to_dict())

    @classmethod
    def from_bytes(cls, raw: bytes) -> Self:
        """Parse signed bytes, which must be canonical, with the must-understand rules.

        The bytes must also be the one spelling this model writes (a time written ``.5Z``
        instead of ``.500Z`` is refused), so a verified document has exactly one byte form.
        """
        decision = cls.from_dict(decode_canonical_json(raw, "decision document"))
        if decision.canonical_bytes() != raw:
            raise ValueError("the decision document is not in its normal form")
        return decision

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse a document: type and version first, then the operation's exact key set."""
        what = "decision"
        document = require_object(value, what)
        if document.get("type") != DOCUMENT_TYPE:
            raise ValueError(f"the document's type is not {DOCUMENT_TYPE!r}")
        require_version(document, DOCUMENT_VERSION, what)
        operation_text = document.get("operation")
        verdict_text = document.get("verdict")
        if not isinstance(operation_text, str) or not isinstance(verdict_text, str):
            raise ValueError("decision.operation and decision.verdict must be strings")
        try:
            operation = DecisionOperation(operation_text)
            verdict = DecisionVerdict(verdict_text)
        except ValueError:
            raise DecisionUnsupportedError(
                f"operation {operation_text!r} with verdict {verdict_text!r} is not implemented"
            ) from None
        must_understand(document, document_keys(operation, verdict), what)
        fields: dict[str, Any] = {
            "decision_id": read_uuid(document, "decision_id", what),
            "operation": operation,
            "verdict": verdict,
            "engagement_id": read_uuid(document, "engagement_id", what),
            "authorization_epoch": read_str(document, "authorization_epoch", what),
            "approval_expires_at": read_time(document, "approval_expires_at", what),
            "decided_by": read_str(document, "decided_by", what),
            "decided_at": read_time(document, "decided_at", what),
            "request_id": read_optional_uuid(document, "request_id", what),
            "transition_id": read_optional_uuid(document, "transition_id", what),
        }
        if "engagement" in document:
            fields["engagement"] = EngagementSpec.from_dict(document["engagement"])
        if "context" in document:
            # The must-understand field is parsed first among the transition fields, so an
            # unknown context or history version is refused before anything it describes.
            fields["context"] = DecisionContext.from_dict(document["context"])
        if "source" in document:
            fields["source"] = DecisionSource.from_dict(document["source"])
        if "target" in document:
            fields["target"] = DecisionTarget.from_dict(document["target"])
        if "purpose" in document:
            fields["purpose"] = read_text(document, "purpose", what)
        if "brief" in document:
            fields["brief"] = read_str(document, "brief", what)
            fields["brief_sha256"] = read_sha256(document, "brief_sha256", what)
            fields["brief_bytes"] = read_int(document, "brief_bytes", what)
        if "first_task" in document:
            fields["first_task"] = FirstTask.from_dict(read_object(document, "first_task", what))
        if "hold_id" in document:
            fields["hold_id"] = read_uuid(document, "hold_id", what)
            fields["resolution"] = read_text(document, "resolution", what)
        if "extension" in document:
            fields["extension"] = ExtensionSpec.from_dict(document["extension"])
        return cls(**fields)
