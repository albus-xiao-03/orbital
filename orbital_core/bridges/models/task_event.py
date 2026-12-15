"""A task's event: its envelope, its payload's schema for each kind, and the payload bounds
(R2 sections 6.1, 6.6).

The helper, the executor and the host service validate a payload with the same functions
here, so a payload the helper builds is the payload the executor checks and the host stores.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.event_origin import EventOrigin
from orbital_core.bridges.models.objective_statement import ObjectiveStatement
from orbital_core.bridges.models.outcome_class import OutcomeClass
from orbital_core.bridges.models.task_record import MAX_STATEMENT_TEXT, TaskOrigin
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import (
    canonical_json,
    check_time,
    check_uuid,
    encode_text,
    format_time,
    is_sha256,
    is_task_id,
    is_uuid,
    optional_time,
    parse_time,
    read_bool,
    read_enum,
    read_int,
    read_object,
    read_optional_int,
    read_optional_time,
    read_optional_uuid,
    read_str,
    read_time,
    require_exact_keys,
    require_object,
    sha256_hex,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode

PROTOCOL_VERSION = 1
KIB = 1024

# The worker socket's paths (section 7.3). They live with the event model because the helper
# (``bridges/worker``) may import only ``models`` and ``client/utils`` (section 9).
WORKER_WHOAMI_PATH = "/v2/worker/whoami"
WORKER_EVENTS_PATH = "/v2/worker/events"

DEFAULT_MAX_PAYLOAD = 16 * KIB
"""``ORBITAL_EVENT_MAX_PAYLOAD``'s default: a worker event's payload, canonical JSON bytes."""

QUESTION_TEXT_LIMIT = 8 * KIB
"""A question's text, UTF-8 bytes."""

KIND_PAYLOAD_LIMITS: Mapping[EventKind, int] = {
    EventKind.SKILL_LOADED: 2 * KIB,
    EventKind.REPLY_USED: 512,
}
"""Kinds whose whole payload has a bound of its own, below the general one."""

COMPACTED_EXTRAS = frozenset({"body_sha256", "body_bytes", "receipt"})
"""What a compacted payload may keep beside its kind's keys (section 6.1)."""

SKILL_EVIDENCE_VALUES = frozenset({"verified", "failed", "not_observed"})


class PayloadTooLargeError(ValueError):
    """A payload, or a field with a bound of its own, is over its bound
    (``413 payload_too_large``)."""

    code = ErrorCode.PAYLOAD_TOO_LARGE


# --- field checks ---------------------------------------------------------------------------


def _text(value: object, what: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be a non-empty string")


def _optional_text(value: object, what: str) -> None:
    if value is not None:
        _text(value, what)


def _statement(value: object, what: str) -> None:
    _text(value, what)
    if len(str(value)) > MAX_STATEMENT_TEXT:
        raise ValueError(f"{what} must be at most {MAX_STATEMENT_TEXT} characters")


def _optional_statement(value: object, what: str) -> None:
    if value is not None:
        _statement(value, what)


def _texts(value: object, what: str) -> None:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list of strings")
    for index, item in enumerate(value):
        _text(item, f"{what}[{index}]")


def _checks(value: object, what: str) -> None:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list of {{name, outcome}} objects")
    for index, item in enumerate(value):
        entry = require_object(item, f"{what}[{index}]")
        require_exact_keys(entry, frozenset({"name", "outcome"}), f"{what}[{index}]")
        _text(entry["name"], f"{what}[{index}].name")
        _text(entry["outcome"], f"{what}[{index}].outcome")


def _uuid(value: object, what: str) -> None:
    if not is_uuid(value):
        raise ValueError(f"{what} must be a UUID")


def _session(value: object, what: str) -> None:
    _uuid(value, what)


def _optional_task_id(value: object, what: str) -> None:
    if value is not None and not is_task_id(value):
        raise ValueError(f"{what} must be a task id or null")


def _task_ids(value: object, what: str) -> None:
    if not isinstance(value, list) or not all(is_task_id(item) for item in value):
        raise ValueError(f"{what} must be a list of task ids")


def _sha256(value: object, what: str) -> None:
    if not is_sha256(value):
        raise ValueError(f"{what} must be a SHA-256 digest")


def _time(value: object, what: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a time")
    parse_time(value, what)


def _int(minimum: int) -> Callable[[object, str], None]:
    def check(value: object, what: str) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValueError(f"{what} must be an integer of at least {minimum}")

    return check


def _choice(values: frozenset[str], *, optional: bool = False) -> Callable[[object, str], None]:
    def check(value: object, what: str) -> None:
        if value is None and optional:
            return
        # Strings only: a set's ``in`` raises TypeError for a list or an object.
        if not isinstance(value, str) or value not in values:
            raise ValueError(f"{what} must be one of {', '.join(sorted(values))}")

    return check


def _optional_object(value: object, what: str) -> None:
    if value is not None:
        require_object(value, what)


def _extension_pending(value: object, what: str) -> None:
    if value is None:
        return
    document = require_object(value, what)
    require_exact_keys(document, frozenset({"decision_id", "to"}), what)
    _uuid(document["decision_id"], f"{what}.decision_id")
    _time(document["to"], f"{what}.to")


def _values(kind: type[Any]) -> frozenset[str]:
    return frozenset(member.value for member in kind)


@dataclass(frozen=True, slots=True)
class _Field:
    """One payload field: its check, and whether compaction replaces it with ``null``."""

    check: Callable[[object, str], None]
    text: bool = False


def _f(check: Callable[[object, str], None], *, text: bool = False) -> _Field:
    return _Field(check, text)


PAYLOAD_FIELDS: Mapping[EventKind, Mapping[str, _Field]] = {
    EventKind.TASK_ACCEPTED: {
        "origin": _f(_choice(_values(TaskOrigin))),
        "follow_up_of": _f(_optional_task_id),
        "brief_sha256": _f(_sha256),
        "worker_skill": _f(_choice(_values(WorkerSkillMode), optional=True)),
    },
    EventKind.TASK_DEFERRED: {
        "reason": _f(_choice(frozenset({"report_capacity", "store_physical", "outbox_capacity"}))),
        "waiting_on": _f(_task_ids),
        "since": _f(_time),
    },
    EventKind.SESSION_VERIFIED: {"claude_session_id": _f(_session)},
    EventKind.SKILL_LOADED: {
        "skill": _f(_statement),
        "revision": _f(_statement),
        "install_id": _f(_statement),
    },
    EventKind.SKILL_EVIDENCE: {
        "skill": _f(_statement),
        "install_id": _f(_optional_statement),
        "installed": _f(_choice(SKILL_EVIDENCE_VALUES)),
        "selected": _f(_choice(SKILL_EVIDENCE_VALUES)),
        "invoked": _f(_choice(SKILL_EVIDENCE_VALUES)),
    },
    EventKind.MILESTONE: {
        "activity": _f(_text, text=True),
        "summary": _f(_text, text=True),
        "changed": _f(_texts, text=True),
        "checks": _f(_checks, text=True),
        "next": _f(_optional_text, text=True),
    },
    EventKind.BLOCKER: {
        "activity": _f(_text, text=True),
        "blocked_by": _f(_text, text=True),
        "next": _f(_optional_text, text=True),
    },
    EventKind.QUESTION: {
        "question": _f(_text, text=True),
        "options": _f(_texts, text=True),
        "context": _f(_optional_text, text=True),
    },
    EventKind.REPLY: {
        "question_event_id": _f(_uuid),
        "reply_id": _f(_uuid),
        "body": _f(_text, text=True),
        "body_sha256": _f(_sha256),
    },
    EventKind.REPLY_FORWARDED: {"reply_id": _f(_uuid)},
    EventKind.REPLY_SERVED: {"reply_id": _f(_uuid), "count": _f(_int(1))},
    EventKind.REPLY_ACKNOWLEDGED: {"reply_id": _f(_uuid), "sha256": _f(_sha256)},
    EventKind.REPLY_NOT_DELIVERED: {
        "reply_id": _f(_uuid),
        "reason": _f(_choice(frozenset({"admission_closed"}))),
    },
    EventKind.REPLY_REDELIVERY_REFUSED: {"reply_id": _f(_uuid), "reason": _f(_text)},
    EventKind.REPLY_USED: {"reply_id": _f(_uuid), "summary": _f(_text, text=True)},
    EventKind.HANDOFF: {
        "summary": _f(_text, text=True),
        "files": _f(_texts, text=True),
        "checks": _f(_checks, text=True),
        "objective": _f(_choice(_values(ObjectiveStatement))),
        "reason": _f(_optional_text, text=True),
    },
    EventKind.TASK_SETTLED: {
        "status": _f(_choice(_values(TaskStatus))),
        "error_code": _f(_choice(_values(ErrorCode), optional=True)),
        "outcome_class": _f(_choice(_values(OutcomeClass), optional=True)),
        "reason": _f(_optional_text),
        "stop": _f(_optional_object),
    },
    EventKind.DEADLINE_REACHED: {
        "deadline_at": _f(_time),
        "observed_by": _f(_choice(frozenset({"launcher", "executor", "host_clock"}))),
        "at": _f(_time),
        "extension_pending": _f(_extension_pending),
    },
    EventKind.TERMINATION: {
        "state": _f(_choice(frozenset({"verified", "unverified"}))),
        "at": _f(_time),
        "leftovers_ended": _f(_int(0)),
        "sides": _f(_optional_object),
    },
}


def payload_bytes(payload: Mapping[str, Any]) -> int:
    """A payload's size: its canonical JSON, UTF-8 bytes (section 6.6)."""
    return len(canonical_json(payload))


def validate_payload(
    kind: EventKind, payload: object, *, compacted: bool = False
) -> dict[str, Any]:
    """Check *payload* against *kind*'s schema and bounds; return it as a new ``dict``.

    Raises :class:`PayloadTooLargeError` for a kind's own bound (a question's text, a
    ``skill_loaded`` or ``reply_used`` payload) and ``ValueError`` for anything else. The
    general bound (``ORBITAL_EVENT_MAX_PAYLOAD``) is the executor's to apply, since it is
    configurable. A compacted payload (section 6.1) keeps every non-text field, has each text
    field ``null`` and may add ``body_sha256``, ``body_bytes`` and ``receipt``.
    """
    what = f"{kind.value} payload"
    document = require_object(payload, what)
    fields = PAYLOAD_FIELDS[kind]
    keys = frozenset(fields)
    if compacted:
        unknown = sorted(set(document) - keys - COMPACTED_EXTRAS)
        missing = sorted(keys - set(document))
        if unknown or missing:
            raise ValueError(
                f"the compacted {what} has the wrong keys "
                f"(missing {missing or 'none'}, unknown {unknown or 'none'})"
            )
        for name, spec in fields.items():
            if spec.text:
                if document[name] is not None:
                    raise ValueError(f"{what}.{name} must be null in a compacted event")
            else:
                spec.check(document[name], f"{what}.{name}")
        if "body_sha256" in document:
            _sha256(document["body_sha256"], f"{what}.body_sha256")
        if "body_bytes" in document:
            _int(0)(document["body_bytes"], f"{what}.body_bytes")
        if "receipt" in document:
            require_object(document["receipt"], f"{what}.receipt")
        return dict(document)
    require_exact_keys(document, keys, what)
    for name, spec in fields.items():
        spec.check(document[name], f"{what}.{name}")
    if kind is EventKind.HANDOFF:
        unmet = document["objective"] == ObjectiveStatement.UNMET.value
        if unmet != (document["reason"] is not None):
            raise ValueError(f"{what}.reason is given exactly when the objective is unmet")
    if kind is EventKind.QUESTION and len(encode_text(document["question"])) > QUESTION_TEXT_LIMIT:
        raise PayloadTooLargeError(f"a question's text is at most {QUESTION_TEXT_LIMIT} bytes")
    limit = KIND_PAYLOAD_LIMITS.get(kind)
    if limit is not None and payload_bytes(document) > limit:
        raise PayloadTooLargeError(f"a {kind.value} payload is at most {limit} bytes")
    return dict(document)


def content_sha256(kind: EventKind, payload: Mapping[str, Any]) -> str:
    """The digest an identical retry must match: the canonical JSON of the origin's part,
    ``{"kind", "payload"}``, never what the host adds (section 6.1)."""
    return sha256_hex(canonical_json({"kind": kind.value, "payload": dict(payload)}))


def check_event_id(value: object, what: str) -> None:
    """An event id is a canonical, lowercase UUID version 4, chosen by its origin."""
    if not is_task_id(value):
        raise ValueError(f"{what} must be a lowercase UUID version 4")


@dataclass(frozen=True, slots=True)
class TaskEvent:
    """One event of a task, as the host service stores and serves it (section 6.1).

    * ``seq``: the host's, 1, 2, 3 ... per task, gap-free in commit order.
    * ``at``: when the host committed the event, by its clock.
    * ``received_at``, ``executor_seq``: the executor's receipt of a worker or executor event;
      ``None`` for host and Codex events.
    * ``claude_session_id``, ``selection_revision``: the task's.
    * ``late``: a worker event ingested after its task settled.
    * ``compacted``: the payload is its summary (section 6.6).
    """

    task_id: str
    event_id: str
    kind: EventKind
    seq: int
    at: datetime
    payload: Mapping[str, Any]
    received_at: datetime | None = None
    executor_seq: int | None = None
    claude_session_id: str | None = None
    selection_revision: int | None = None
    late: bool = False
    compacted: bool = False

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "protocol_version",
            "task_id",
            "event_id",
            "origin",
            "kind",
            "class",
            "seq",
            "at",
            "received_at",
            "executor_seq",
            "claude_session_id",
            "selection_revision",
            "late",
            "payload",
            "compacted",
        }
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.task_id):
            raise ValueError("event.task_id must be a task id")
        check_event_id(self.event_id, "event.event_id")
        if not isinstance(self.kind, EventKind):
            raise ValueError("event.kind must be an EventKind")
        if isinstance(self.seq, bool) or not isinstance(self.seq, int) or self.seq < 1:
            raise ValueError("event.seq must be an integer of at least 1")
        check_time(self.at, "event.at")
        check_time(self.received_at, "event.received_at", optional=True)
        relayed = self.kind.origin.relayed
        if (self.received_at is not None) != relayed or (self.executor_seq is not None) != relayed:
            raise ValueError(
                "event.received_at and event.executor_seq are set exactly for worker and "
                "executor events"
            )
        if self.executor_seq is not None and (
            isinstance(self.executor_seq, bool)
            or not isinstance(self.executor_seq, int)
            or self.executor_seq < 1
        ):
            raise ValueError("event.executor_seq must be an integer of at least 1")
        check_uuid(self.claude_session_id, "event.claude_session_id", optional=True)
        revision = self.selection_revision
        if revision is not None and (
            isinstance(revision, bool) or not isinstance(revision, int) or revision < 0
        ):
            raise ValueError("event.selection_revision must be an integer of at least 0")
        if not isinstance(self.late, bool) or not isinstance(self.compacted, bool):
            raise ValueError("event.late and event.compacted must be booleans")
        if self.late and self.kind.origin is not EventOrigin.WORKER:
            raise ValueError("only a worker event can be late")
        validate_payload(self.kind, self.payload, compacted=self.compacted)

    @property
    def origin(self) -> EventOrigin:
        return self.kind.origin

    @property
    def event_class(self) -> EventClass:
        return self.kind.event_class

    @property
    def actionable(self) -> bool:
        return self.kind.actionable

    def to_dict(self) -> dict[str, Any]:
        """Wire form (section 6.1)."""
        return {
            "protocol_version": PROTOCOL_VERSION,
            "task_id": self.task_id,
            "event_id": self.event_id,
            "origin": self.origin.value,
            "kind": self.kind.value,
            "class": self.event_class.value,
            "seq": self.seq,
            "at": format_time(self.at),
            "received_at": optional_time(self.received_at),
            "executor_seq": self.executor_seq,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "late": self.late,
            "payload": dict(self.payload),
            "compacted": self.compacted,
        }

    @property
    def logical_bytes(self) -> int:
        """The envelope's size, payload included: what the logical capacity counts (D20)."""
        return len(canonical_json(self.to_dict()))

    @classmethod
    def from_dict(cls, value: object, what: str = "event") -> Self:
        """Parse the wire form; every key is required and no other is accepted."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        version = document["protocol_version"]
        if isinstance(version, bool) or version != PROTOCOL_VERSION:
            raise ValueError(f"{what}.protocol_version must be {PROTOCOL_VERSION}")
        kind = read_enum(document, "kind", EventKind, what)
        if read_str(document, "origin", what) != kind.origin.value:
            raise ValueError(f"{what}.origin must be {kind.origin.value} for {kind.value}")
        if read_str(document, "class", what) != kind.event_class.value:
            raise ValueError(f"{what}.class must be {kind.event_class.value} for {kind.value}")
        return cls(
            task_id=read_str(document, "task_id", what),
            event_id=read_str(document, "event_id", what),
            kind=kind,
            seq=read_int(document, "seq", what),
            at=read_time(document, "at", what),
            payload=dict(read_object(document, "payload", what)),
            received_at=read_optional_time(document, "received_at", what),
            executor_seq=read_optional_int(document, "executor_seq", what),
            claude_session_id=read_optional_uuid(document, "claude_session_id", what),
            selection_revision=read_optional_int(document, "selection_revision", what),
            late=read_bool(document, "late", what),
            compacted=read_bool(document, "compacted", what),
        )
