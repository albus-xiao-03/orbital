"""Replies and their receipts (R2 sections 6.3, 7.1 to 7.3, D9, D19).

* :class:`ReplyRequest`: ``POST /v2/tasks/<id>/replies``, what ``orbital-bridge reply``
  sends;
* :class:`ReplyReceipt`: the host's receipt, its levels with their times, the forward's
  state, the refusals recorded beside the levels and any evidence imported from the
  executor;
* :class:`ExecutorReplyReceipt`: the executor's own receipt (``GET /x1/replies/<id>``), bound
  at its first durable record to the engagement, task, question, reply id, body digest and
  size;
* :class:`WorkerReply`: what the worker socket returns to a helper's fetch;
* :class:`ReplyFetch` and :class:`ReplyAck`: the helper's fetch and acknowledgement.

A reply's body is text. Its canonical bytes are its UTF-8 encoding as the host receives it,
over which ``body_sha256`` and ``body_bytes`` are taken (:func:`body_digest`). The ``reply``
event's id is the reply id: the Codex client chooses it before any I/O (section 6.1).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self
from urllib.parse import urlencode

from orbital_core.bridges.models.attestation import AttestedContent
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.receipt_level import ReceiptLevel, highest_level
from orbital_core.bridges.models.task_event import KIB, PayloadTooLargeError, check_event_id
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    encode_text,
    format_time,
    is_epoch,
    is_sha256,
    is_task_id,
    is_uuid,
    optional_time,
    parse_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    sha256_hex,
)

REPLY_BODY_LIMIT = 64 * KIB
"""A reply's body, UTF-8 bytes (section 6.6)."""

REPLY_EVENT_LIMIT = 65 * KIB
"""A ``reply`` event as delivered, envelope included, canonical JSON bytes (section 6.6)."""

TASK_REPLIES = "replies"
"""A task's replies under its path: ``/v2/tasks/<id>/replies`` and
``/v2/tasks/<id>/replies/<reply_id>``, at the agent gateway and the operator socket."""

EXECUTOR_REPLIES_PATH = "/x1/replies"
"""The executor's receipt for a reply, ``GET /x1/replies/<reply_id>`` (section 7.2)."""

WORKER_REPLIES_PATH = "/v2/worker/replies"
"""The worker socket's reply fetch, ``GET /v2/worker/replies?task_id=&question_event_id=&wait=``,
and, under it, ``POST /v2/worker/replies/<reply_id>/ack`` (section 7.3). Here, like the other
worker paths, because the helper may import only ``models`` and ``client/utils``."""

WORKER_ACK = "ack"

REPLY_REQUEST_KEYS = frozenset({"reply_id", "question_event_id", "body"})
"""The keys a reply request must carry; ``engagement_id``, ``thread_hint`` and ``attested`` are
optional and other keys are ignored, as a task submission's are."""


def worker_ack_path(reply_id: str) -> str:
    """``POST`` here acknowledges a reply (section 7.3)."""
    return f"{WORKER_REPLIES_PATH}/{reply_id}/{WORKER_ACK}"


def body_digest(body: str) -> tuple[str, int]:
    """The canonical digest and size of a reply's body: the SHA-256 and the length of its UTF-8
    bytes (D19). Raises ``ValueError`` for a lone surrogate."""
    data = encode_text(body)
    return sha256_hex(data), len(data)


def check_body(body: object, what: str = "body") -> tuple[str, int]:
    """A reply's body: non-blank text of at most :data:`REPLY_BODY_LIMIT` UTF-8 bytes; its
    digest and size. Raises :class:`PayloadTooLargeError` past the bound, else
    ``ValueError``."""
    if not isinstance(body, str) or not body.strip():
        raise ValueError(f"{what} must be non-blank text")
    digest, size = body_digest(body)
    if size > REPLY_BODY_LIMIT:
        raise PayloadTooLargeError(f"a reply's body is at most {REPLY_BODY_LIMIT} bytes")
    return digest, size


@dataclass(frozen=True, slots=True)
class ReplyRequest:
    """``POST /v2/tasks/<id>/replies`` (section 7.1): the reply id the client chose before any
    I/O, the question it answers and the body; on a thread-bound engagement, ``attested``, the
    content of the command thread C's model emitted, as the CLI rebuilds it from its own argv
    and input (R1a section 7.5)."""

    reply_id: str
    question_event_id: str
    body: str
    engagement_id: str | None = None
    thread_hint: str | None = None
    attested: AttestedContent | None = None
    body_sha256: str = field(init=False)
    body_bytes: int = field(init=False)

    def __post_init__(self) -> None:
        if not is_task_id(self.reply_id):
            raise ValueError("reply_id must be a canonical, lowercase UUID version 4")
        check_event_id(self.question_event_id, "question_event_id")
        digest, size = check_body(self.body)
        object.__setattr__(self, "body_sha256", digest)
        object.__setattr__(self, "body_bytes", size)
        for name in ("engagement_id", "thread_hint"):
            value = getattr(self, name)
            if value is not None and not is_uuid(value):
                raise ValueError(f"{name} must be a canonical UUID or null")
        if self.attested is not None and not isinstance(self.attested, AttestedContent):
            raise ValueError("attested must be the attested content or null")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reply_id": self.reply_id,
            "question_event_id": self.question_event_id,
            "body": self.body,
            "engagement_id": self.engagement_id,
            "thread_hint": self.thread_hint,
            "attested": None if self.attested is None else self.attested.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "reply") -> Self:
        """Parse a request body: its three keys required, the optional ones checked, others
        ignored. Raises :class:`PayloadTooLargeError` for a body past its bound, else
        ``ValueError``."""
        document = require_object(value, what)
        missing = sorted(REPLY_REQUEST_KEYS - set(document))
        if missing:
            raise ValueError(f"the request is missing {', '.join(missing)}")
        attested = document.get("attested")
        body = document["body"]
        if not isinstance(body, str):
            raise ValueError(f"{what}.body must be text")
        return cls(
            reply_id=read_str(document, "reply_id", what),
            question_event_id=read_str(document, "question_event_id", what),
            body=body,
            engagement_id=document.get("engagement_id"),
            thread_hint=document.get("thread_hint"),
            attested=None if attested is None else AttestedContent.from_dict(attested),
        )


class ForwardingState(StrEnum):
    """What the host knows of its ``deliver_reply`` for a reply (sections 6.2, 6.3).

    ``unconfirmed``: recorded and sent, or about to be, without the executor's answer yet;
    ``confirmed``: the executor stored the reply; ``refused``: the executor refused it, with
    its reason; ``unknown``: the forward may have been applied and its record lost, or the
    executor's store cannot show it: its later effect is unknown, and it is never sent again.
    """

    UNCONFIRMED = "unconfirmed"
    CONFIRMED = "confirmed"
    REFUSED = "refused"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Forwarding:
    """The forward's state, the command that carries it, the reason of a refusal or of an
    unknown outcome, and when the host learned it."""

    state: ForwardingState
    command_id: str | None = None
    reason: str | None = None
    at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset({"state", "command_id", "reason", "at"})

    def __post_init__(self) -> None:
        if not isinstance(self.state, ForwardingState):
            raise ValueError("forwarding.state must be a ForwardingState")
        check_uuid(self.command_id, "forwarding.command_id", optional=True)
        if self.reason is not None and (not isinstance(self.reason, str) or not self.reason):
            raise ValueError("forwarding.reason must be a non-empty string or null")
        needs_reason = self.state in (ForwardingState.REFUSED, ForwardingState.UNKNOWN)
        if needs_reason != (self.reason is not None):
            raise ValueError("forwarding.reason is given exactly when refused or unknown")
        check_time(self.at, "forwarding.at", optional=True)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "state": self.state.value,
            "command_id": self.command_id,
            "reason": self.reason,
            "at": optional_time(self.at),
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "forwarding") -> Self:
        """Strictly parse the wire form."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            state=read_enum(document, "state", ForwardingState, what),
            command_id=read_optional_uuid(document, "command_id", what),
            reason=read_optional_str(document, "reason", what),
            at=read_optional_time(document, "at", what),
        )


LEVEL_KEYS: Mapping[ReceiptLevel, frozenset[str]] = {
    ReceiptLevel.ACCEPTED: frozenset({"at"}),
    ReceiptLevel.FORWARDED: frozenset({"at"}),
    ReceiptLevel.SERVED: frozenset({"at", "count"}),
    ReceiptLevel.ACKNOWLEDGED: frozenset({"at", "sha256"}),
    ReceiptLevel.NOT_DELIVERED: frozenset({"at", "reason"}),
    ReceiptLevel.USED: frozenset({"at", "event_id", "summary"}),
}
"""Each level's record: when it was established and what its event carried."""

REFUSAL_KINDS = frozenset({"reply_redelivery_refused", "reply_id_conflict", "digest_mismatch"})
"""What a receipt records beside its levels, never lowering them (section 6.3)."""


def _check_level(level: ReceiptLevel, record: Mapping[str, Any]) -> None:
    what = f"levels.{level.value}"
    require_exact_keys(record, LEVEL_KEYS[level], what)
    parse_time(read_str(record, "at", what), f"{what}.at")
    if level is ReceiptLevel.SERVED:
        count = record["count"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError(f"{what}.count must be a positive integer")
    elif level is ReceiptLevel.ACKNOWLEDGED:
        if not is_sha256(record["sha256"]):
            raise ValueError(f"{what}.sha256 must be a SHA-256 digest")
    elif level is ReceiptLevel.NOT_DELIVERED:
        if record["reason"] != "admission_closed":
            raise ValueError(f"{what}.reason must be admission_closed")
    elif level is ReceiptLevel.USED:
        check_event_id(record["event_id"], f"{what}.event_id")
        if not isinstance(record["summary"], str):
            raise ValueError(f"{what}.summary must be text")


def _check_refusal(record: object, index: int) -> Mapping[str, Any]:
    what = f"refusals[{index}]"
    document = require_object(record, what)
    require_exact_keys(document, frozenset({"kind", "reason", "at"}), what)
    if document["kind"] not in REFUSAL_KINDS:
        raise ValueError(f"{what}.kind must be one of {sorted(REFUSAL_KINDS)}")
    if not isinstance(document["reason"], str) or not document["reason"]:
        raise ValueError(f"{what}.reason must be a non-empty string")
    parse_time(read_str(document, "at", what), f"{what}.at")
    return document


@dataclass(frozen=True, slots=True)
class ExecutorReplyReceipt:
    """The executor's receipt for a reply (section 7.2, ``GET /x1/replies/<reply_id>``): bound
    at its first durable record to the engagement, task, question, reply id, body digest and
    size, with the executor's store identity (``instance_id``) and epoch then; how often it
    was served and whether the helper acknowledged it. It never carries the body. A receipt
    whose bound fields differ from the host's is a conflict, never a match."""

    reply_id: str
    engagement_id: str
    task_id: str
    question_event_id: str
    body_sha256: str
    body_bytes: int
    instance_id: str
    epoch: str
    stored_at: datetime
    served_count: int = 0
    first_served_at: datetime | None = None
    acknowledged_at: datetime | None = None
    acknowledged_sha256: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "reply_id",
            "engagement_id",
            "task_id",
            "question_event_id",
            "body_sha256",
            "body_bytes",
            "instance_id",
            "epoch",
            "stored_at",
            "served_count",
            "first_served_at",
            "acknowledged",
        }
    )

    def __post_init__(self) -> None:
        for name in ("reply_id", "engagement_id", "task_id", "question_event_id"):
            check_uuid(getattr(self, name), f"receipt.{name}")
        if not is_sha256(self.body_sha256):
            raise ValueError("receipt.body_sha256 must be a SHA-256 digest")
        check_non_negative_int(self.body_bytes, "receipt.body_bytes")
        if not isinstance(self.instance_id, str) or not self.instance_id:
            raise ValueError("receipt.instance_id must be a non-empty string")
        if not is_epoch(self.epoch):
            raise ValueError("receipt.epoch must be an authorization epoch")
        check_time(self.stored_at, "receipt.stored_at")
        check_non_negative_int(self.served_count, "receipt.served_count")
        check_time(self.first_served_at, "receipt.first_served_at", optional=True)
        if (self.served_count == 0) != (self.first_served_at is None):
            raise ValueError("receipt.first_served_at is given exactly when it was served")
        check_time(self.acknowledged_at, "receipt.acknowledged_at", optional=True)
        if (self.acknowledged_at is None) != (self.acknowledged_sha256 is None):
            raise ValueError("an acknowledgement has its time and its digest")
        if self.acknowledged_sha256 is not None:
            if self.acknowledged_sha256 != self.body_sha256:
                raise ValueError("an acknowledgement confirms the reply's own digest")
            if self.served_count == 0:
                raise ValueError("only a served reply is acknowledged")

    @property
    def acknowledged(self) -> bool:
        """Whether the helper's acknowledgement is stored."""
        return self.acknowledged_at is not None

    @property
    def bound(self) -> tuple[str, str, str, str, str, int]:
        """The fields a receipt is bound to (D19): engagement, task, question, reply id, body
        digest and size."""
        return (
            self.engagement_id,
            self.task_id,
            self.question_event_id,
            self.reply_id,
            self.body_sha256,
            self.body_bytes,
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reply_id": self.reply_id,
            "engagement_id": self.engagement_id,
            "task_id": self.task_id,
            "question_event_id": self.question_event_id,
            "body_sha256": self.body_sha256,
            "body_bytes": self.body_bytes,
            "instance_id": self.instance_id,
            "epoch": self.epoch,
            "stored_at": format_time(self.stored_at),
            "served_count": self.served_count,
            "first_served_at": optional_time(self.first_served_at),
            "acknowledged": None
            if self.acknowledged_at is None
            else {"at": format_time(self.acknowledged_at), "sha256": self.acknowledged_sha256},
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "receipt") -> Self:
        """Strictly parse the wire form."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        acknowledged = read_optional_object(document, "acknowledged", what)
        if acknowledged is not None:
            require_exact_keys(acknowledged, frozenset({"at", "sha256"}), f"{what}.acknowledged")
        return cls(
            reply_id=read_uuid(document, "reply_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            task_id=read_uuid(document, "task_id", what),
            question_event_id=read_uuid(document, "question_event_id", what),
            body_sha256=read_sha256(document, "body_sha256", what),
            body_bytes=read_int(document, "body_bytes", what),
            instance_id=read_str(document, "instance_id", what),
            epoch=read_str(document, "epoch", what),
            stored_at=read_time(document, "stored_at", what),
            served_count=read_int(document, "served_count", what),
            first_served_at=read_optional_time(document, "first_served_at", what),
            acknowledged_at=None
            if acknowledged is None
            else read_time(acknowledged, "at", f"{what}.acknowledged"),
            acknowledged_sha256=None
            if acknowledged is None
            else read_sha256(acknowledged, "sha256", f"{what}.acknowledged"),
        )


@dataclass(frozen=True, slots=True)
class ReplyReceipt:
    """The host's receipt for a reply (sections 6.3, 7.1, D19), kept in the reply's row.

    ``levels`` holds each level's record, keyed by level, in its wire form (:data:`LEVEL_KEYS`).
    ``forwarding`` is the host's ``deliver_reply`` and what came of it; ``forwards`` the number of
    such commands the host recorded for the reply: one for a reply it accepted, none for one it
    imported (whose forwarding names no command). ``served_count`` is the last count the host
    learned, from ``reply_served`` or an executor receipt, at ``served_count_at``: the executor
    raises its counter at every serve without an event. ``refusals`` are recorded beside the
    levels and never lower them. ``imported`` holds the executor's receipt and when the host
    took it in: when the host's own record was lost and the receipt was imported from the
    executor as evidence (section 6.3), ``accepted`` being then the import's time and the levels
    beyond it what the executor's receipt states; or when the executor's receipt for a reply
    sent again added facts the host had not learned."""

    reply_id: str
    task_id: str
    engagement_id: str
    question_event_id: str
    body_sha256: str
    body_bytes: int
    levels: Mapping[ReceiptLevel, Mapping[str, Any]]
    forwarding: Forwarding
    forwards: int = 1
    served_count: int = 0
    served_count_at: datetime | None = None
    refusals: tuple[Mapping[str, Any], ...] = ()
    imported: Mapping[str, Any] | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "reply_id",
            "task_id",
            "engagement_id",
            "question_event_id",
            "event_id",
            "body_sha256",
            "body_bytes",
            "level",
            "levels",
            "forwarding",
            "forwards",
            "served_count",
            "served_count_at",
            "refusals",
            "imported",
        }
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.reply_id):
            raise ValueError("receipt.reply_id must be a canonical, lowercase UUID version 4")
        for name in ("task_id", "engagement_id", "question_event_id"):
            check_uuid(getattr(self, name), f"receipt.{name}")
        if not is_sha256(self.body_sha256):
            raise ValueError("receipt.body_sha256 must be a SHA-256 digest")
        check_non_negative_int(self.body_bytes, "receipt.body_bytes")
        if not isinstance(self.levels, Mapping) or not all(
            isinstance(level, ReceiptLevel) for level in self.levels
        ):
            raise ValueError("receipt.levels must map receipt levels to their records")
        for level, record in self.levels.items():
            _check_level(level, record)
        highest_level(self.levels.keys())
        if not isinstance(self.forwarding, Forwarding):
            raise ValueError("receipt.forwarding must be a Forwarding")
        check_non_negative_int(self.forwards, "receipt.forwards")
        check_non_negative_int(self.served_count, "receipt.served_count")
        check_time(self.served_count_at, "receipt.served_count_at", optional=True)
        if (self.served_count == 0) != (self.served_count_at is None):
            raise ValueError("receipt.served_count_at is given exactly with a count")
        for index, refusal in enumerate(self.refusals):
            _check_refusal(refusal, index)
        if self.imported is not None:
            ExecutorReplyReceipt.from_dict(self.imported.get("receipt"), "receipt.imported")
            parse_time(read_str(self.imported, "at", "receipt.imported"), "receipt.imported.at")

    @property
    def event_id(self) -> str:
        """The ``reply`` event's id: the reply id."""
        return self.reply_id

    @property
    def level(self) -> ReceiptLevel:
        """The level the receipt shows (``receipt_level.highest_level``)."""
        return highest_level(self.levels.keys())

    def has(self, level: ReceiptLevel) -> bool:
        """Whether *level* was established."""
        return level in self.levels

    def admits(self, level: ReceiptLevel) -> bool:
        """Whether recording *level* would change this receipt: a level is recorded once, and
        ``not_delivered`` and the levels beyond ``accepted`` exclude each other (the first
        recorded stands; section 6.3)."""
        if level in self.levels:
            return False
        if level is ReceiptLevel.NOT_DELIVERED:
            return self.level is ReceiptLevel.ACCEPTED
        return level is ReceiptLevel.ACCEPTED or ReceiptLevel.NOT_DELIVERED not in self.levels

    def with_level(self, level: ReceiptLevel, record: Mapping[str, Any]) -> Self:
        """This receipt with *level* recorded when :meth:`admits` allows it, else unchanged:
        no level is ever removed or recorded twice. Raises ``ValueError`` for an invalid
        record."""
        if not self.admits(level):
            return self
        levels = dict(self.levels)
        levels[level] = dict(record)
        return replace(self, levels=levels)

    def with_refusal(self, kind: str, reason: str, at: datetime) -> Self:
        """This receipt with a refusal recorded beside its levels."""
        refusal = {"kind": kind, "reason": reason, "at": format_time(at)}
        return replace(self, refusals=(*self.refusals, refusal))

    def with_served_count(self, count: int, at: datetime) -> Self:
        """This receipt with a served count learned at *at*, if it is higher than the last."""
        if count <= self.served_count:
            return self
        return replace(self, served_count=count, served_count_at=at)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reply_id": self.reply_id,
            "task_id": self.task_id,
            "engagement_id": self.engagement_id,
            "question_event_id": self.question_event_id,
            "event_id": self.event_id,
            "body_sha256": self.body_sha256,
            "body_bytes": self.body_bytes,
            "level": self.level.value,
            "levels": {
                level.value: (dict(self.levels[level]) if level in self.levels else None)
                for level in ReceiptLevel
            },
            "forwarding": self.forwarding.to_dict(),
            "forwards": self.forwards,
            "served_count": self.served_count,
            "served_count_at": optional_time(self.served_count_at),
            "refusals": [dict(refusal) for refusal in self.refusals],
            "imported": None if self.imported is None else dict(self.imported),
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "receipt") -> Self:
        """Strictly parse the wire form; ``event_id`` and ``level`` must agree with the rest."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        raw_levels = read_object(document, "levels", what)
        require_exact_keys(raw_levels, frozenset(level.value for level in ReceiptLevel), what)
        levels: dict[ReceiptLevel, Mapping[str, Any]] = {}
        for level in ReceiptLevel:
            record = raw_levels[level.value]
            if record is not None:
                levels[level] = dict(require_object(record, f"{what}.levels.{level.value}"))
        refusals = tuple(
            dict(_check_refusal(item, index))
            for index, item in enumerate(read_list(document, "refusals", what))
        )
        imported = read_optional_object(document, "imported", what)
        receipt = cls(
            reply_id=read_str(document, "reply_id", what),
            task_id=read_uuid(document, "task_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            question_event_id=read_uuid(document, "question_event_id", what),
            body_sha256=read_sha256(document, "body_sha256", what),
            body_bytes=read_int(document, "body_bytes", what),
            levels=levels,
            forwarding=Forwarding.from_dict(document["forwarding"], f"{what}.forwarding"),
            forwards=read_int(document, "forwards", what),
            served_count=read_int(document, "served_count", what),
            served_count_at=read_optional_time(document, "served_count_at", what),
            refusals=refusals,
            imported=None if imported is None else dict(imported),
        )
        if read_str(document, "event_id", what) != receipt.event_id:
            raise ValueError(f"{what}.event_id must be the reply id")
        if read_enum(document, "level", ReceiptLevel, what) is not receipt.level:
            raise ValueError(f"{what}.level must be the highest level its levels reach")
        return receipt


@dataclass(frozen=True, slots=True)
class WorkerReply:
    """A reply as the worker socket returns it to a helper's fetch (section 7.3).

    Before its durable acknowledgement: its original bytes, ``{"reply_id",
    "question_event_id", "acknowledged": false, "body", "sha256", "bytes"}``. After it:
    ``{"reply_id", "acknowledged": true, "sha256", "bytes", "body_available"}``, with the body
    only while it is kept; the executor reduces it to its digest at the acknowledgement
    (section 6.6), so ``body_available`` is false there."""

    reply_id: str
    sha256: str
    bytes: int
    acknowledged: bool
    question_event_id: str | None = None
    body: str | None = None
    body_available: bool = True

    PENDING_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"reply_id", "question_event_id", "acknowledged", "body", "sha256", "bytes"}
    )
    ACKNOWLEDGED_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"reply_id", "acknowledged", "sha256", "bytes", "body_available"}
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.reply_id):
            raise ValueError("reply.reply_id must be a canonical, lowercase UUID version 4")
        if not is_sha256(self.sha256):
            raise ValueError("reply.sha256 must be a SHA-256 digest")
        check_non_negative_int(self.bytes, "reply.bytes")
        if not isinstance(self.acknowledged, bool) or not isinstance(self.body_available, bool):
            raise ValueError("reply.acknowledged and reply.body_available are booleans")
        if not self.acknowledged:
            check_event_id(self.question_event_id, "reply.question_event_id")
            if self.body is None or not self.body_available:
                raise ValueError("a reply not yet acknowledged carries its body")
        elif self.body_available != (self.body is not None):
            raise ValueError("an acknowledged reply carries its body exactly when available")
        if self.body is not None and body_digest(self.body) != (self.sha256, self.bytes):
            raise ValueError("reply.sha256 and reply.bytes are the body's")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: one of the two shapes."""
        if not self.acknowledged:
            return {
                "reply_id": self.reply_id,
                "question_event_id": self.question_event_id,
                "acknowledged": False,
                "body": self.body,
                "sha256": self.sha256,
                "bytes": self.bytes,
            }
        document: dict[str, Any] = {
            "reply_id": self.reply_id,
            "acknowledged": True,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "body_available": self.body_available,
        }
        if self.body is not None:
            document["body"] = self.body
        return document

    @classmethod
    def from_dict(cls, value: object, what: str = "reply") -> Self:
        """Strictly parse either shape."""
        document = require_object(value, what)
        acknowledged = read_bool(document, "acknowledged", what)
        if not acknowledged:
            require_exact_keys(document, cls.PENDING_KEYS, what)
            return cls(
                reply_id=read_str(document, "reply_id", what),
                question_event_id=read_str(document, "question_event_id", what),
                acknowledged=False,
                body=read_text(document, "body", what),
                sha256=read_sha256(document, "sha256", what),
                bytes=read_int(document, "bytes", what),
            )
        available = read_bool(document, "body_available", what)
        keys = cls.ACKNOWLEDGED_KEYS | ({"body"} if available else set())
        require_exact_keys(document, frozenset(keys), what)
        return cls(
            reply_id=read_str(document, "reply_id", what),
            acknowledged=True,
            sha256=read_sha256(document, "sha256", what),
            bytes=read_int(document, "bytes", what),
            body=read_text(document, "body", what) if available else None,
            body_available=available,
        )


@dataclass(frozen=True, slots=True)
class ReplyFetch:
    """``GET /v2/worker/replies?task_id=&question_event_id=&wait=`` (section 7.3): the reply
    to one of the task's questions, waited for up to ``wait`` seconds (at most
    :data:`MAX_WAIT_SECONDS`, the long-poll ceiling)."""

    task_id: str
    question_event_id: str
    wait: int = 0

    def __post_init__(self) -> None:
        if not is_task_id(self.task_id):
            raise ValueError("task_id must be a task id")
        check_event_id(self.question_event_id, "question_event_id")
        if (
            isinstance(self.wait, bool)
            or not isinstance(self.wait, int)
            or not 0 <= self.wait <= MAX_WAIT_SECONDS
        ):
            raise ValueError(f"wait must be 0 to {MAX_WAIT_SECONDS} seconds")

    def path(self) -> str:
        """The request's path and query."""
        query = urlencode(
            {
                "task_id": self.task_id,
                "question_event_id": self.question_event_id,
                "wait": str(self.wait),
            }
        )
        return f"{WORKER_REPLIES_PATH}?{query}"


@dataclass(frozen=True, slots=True)
class ReplyAck:
    """``POST /v2/worker/replies/<reply_id>/ack``'s body (section 7.3): the task and the SHA-256
    of the body the helper wrote. Answered ``202 {"reply_id", "acknowledged": true,
    "executor_seq"}``, or ``200`` with the same for an acknowledgement already stored."""

    task_id: str
    sha256: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"task_id", "sha256"})

    def __post_init__(self) -> None:
        if not is_task_id(self.task_id):
            raise ValueError("task_id must be a task id")
        if not is_sha256(self.sha256):
            raise ValueError("sha256 must be a SHA-256 digest")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"task_id": self.task_id, "sha256": self.sha256}

    @classmethod
    def from_dict(cls, value: object, what: str = "acknowledgement") -> Self:
        """Strictly parse the wire form."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_str(document, "task_id", what), read_str(document, "sha256", what))


def receipt_time(record: Mapping[str, Any]) -> datetime:
    """A level record's time, parsed."""
    return parse_time(read_str(record, "at", "level"), "level.at")
