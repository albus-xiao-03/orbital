"""Commands the host sends to the executor on ``/x1/`` (R1a section 7.4), and R2's payloads:
``deliver_reply``'s, and the capacity reservation that ``reserve_capacity`` and
``cancel_reservation`` carry, with the executor's record of it (R2 sections 6.6 and 7.2).
R3 adds ``open_process``'s payload and the executor's record of an interactive process's
dispatch (R3 section 6.2)."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.launcher_command import HostClockStamp
from orbital_core.bridges.models.reply_receipt import check_body
from orbital_core.bridges.models.task_event import check_event_id
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    is_epoch,
    is_sha256,
    is_task_id,
    read_enum,
    read_int,
    read_object,
    read_sha256,
    read_str,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)


class ExecutorCommandKind(StrEnum):
    """The executor's commands, idempotent by command id; R2 adds ``deliver_reply``,
    ``reserve_capacity`` and ``cancel_reservation`` (sections 6.6 and 7.2), the last two also
    idempotent by their reservation id.

    ``deadline_prepare`` and ``deadline_commit`` are the host's copies of an extension's two
    messages (section 6.6, D30: "the host sends the same over the executor link"), idempotent
    by the extension's decision id whichever path brings them first.

    R3 adds ``open_process`` and ``close_process`` (R3 section 6.2): the one executor dispatch
    of an interactive Claude Code process, whose exec token and exec control token serve all
    its turns. A process has neither a task nor a deadline (each turn brings its task), so
    these are not forms of ``open_tools`` and ``close_tools``; both are idempotent by the
    dispatch id too."""

    OPEN_TOOLS = "open_tools"
    FREEZE_TOOLS = "freeze_tools"
    TERMINATE_TOOLS = "terminate_tools"
    CLOSE_TOOLS = "close_tools"
    DEADLINE_PREPARE = "deadline_prepare"
    DEADLINE_COMMIT = "deadline_commit"
    DELIVER_REPLY = "deliver_reply"
    RESERVE_CAPACITY = "reserve_capacity"
    CANCEL_RESERVATION = "cancel_reservation"
    # R3 (section 6.2): an interactive process's dispatch
    OPEN_PROCESS = "open_process"
    CLOSE_PROCESS = "close_process"


@dataclass(frozen=True, slots=True)
class ExecutorCommand:
    """One instruction to the executor: id, sequence and the executor's epoch.

    ``open_tools`` carries the dispatch id, the exec token's digest and ``deadline_at``, and
    ``open_process`` an interactive process's (:class:`OpenProcess`); the executor answers with
    a :class:`~orbital_core.bridges.models.launcher_command.CommandReceipt`.
    The executor's records are evidence only: matching sequences never prove that a command
    did not run (section 8.6).
    """

    command_id: str
    sequence: int
    epoch: str
    kind: ExecutorCommandKind
    payload: dict[str, Any]
    clock: HostClockStamp

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"command_id", "sequence", "epoch", "kind", "payload", "clock"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.command_id, "command_id")
        seq = self.sequence
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError("sequence must be a positive integer")
        if not is_epoch(self.epoch):
            raise ValueError("epoch must be an authorization epoch")
        if not isinstance(self.kind, ExecutorCommandKind):
            raise ValueError("kind must be an ExecutorCommandKind")
        if not isinstance(self.payload, dict):
            raise ValueError("payload must be a JSON object")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "command_id": self.command_id,
            "sequence": self.sequence,
            "epoch": self.epoch,
            "kind": self.kind.value,
            "payload": self.payload,
            "clock": self.clock.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the envelope; the payload is the command kind's to parse."""
        what = "command"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "command_id", what),
            read_int(document, "sequence", what),
            read_str(document, "epoch", what),
            read_enum(document, "kind", ExecutorCommandKind, what),
            dict(read_object(document, "payload", what)),
            HostClockStamp.from_dict(read_object(document, "clock", what)),
        )

    def recorded(self) -> dict[str, Any]:
        """The command as the host's and the executor's records keep it: its wire form, a
        reply's body replaced by its digest and size (R2 section 6.6: the executor keeps a
        body only until its acknowledgement, the host once, in the reply's row). A
        ``deliver_reply`` whose payload is not a reply's is kept as received: it is refused
        ``invalid_payload``."""
        document = self.to_dict()
        if self.kind is ExecutorCommandKind.DELIVER_REPLY:
            with suppress(ValueError):
                document["payload"] = DeliverReply.from_dict(self.payload).recorded()
        return document


class DeliveryRefusal(StrEnum):
    """Why the executor refused a ``deliver_reply`` (R2 sections 6.2, 6.3, 7.2): the reason of
    its ``refused`` receipt.

    * ``admission_closed``: the task's report admission had closed before the executor ever
      stored the reply, and its store has a continuous history since the task's
      ``open_tools``; it writes ``reply_not_delivered``: never served, and it cannot be;
    * ``history_unknown``: admission had closed, but the store's history since the task's
      ``open_tools`` is not continuous (another store identity or epoch, or no record of the
      task): the absence of a record proves nothing, and the reply's outcome is unknown;
    * ``reply_redelivery_refused``: a later delivery of a reply it had already stored or
      served; it writes ``reply_redelivery_refused``, recorded beside the levels;
    * ``reply_id_conflict``: the reply id is stored with other bound fields;
    * ``question_answered``: the executor holds another reply to the question (one reply per
      question, D9), which the host can only have forgotten by a restore of its records;
    * ``payload_contains_credential``: the body carries a credential the executor holds (a
      live worker capability, its key, a live exec token: section 6.6); nothing is written,
      and the reply is never served.
    """

    ADMISSION_CLOSED = "admission_closed"
    HISTORY_UNKNOWN = "history_unknown"
    REDELIVERY_REFUSED = "reply_redelivery_refused"
    REPLY_ID_CONFLICT = "reply_id_conflict"
    QUESTION_ANSWERED = "question_answered"
    PAYLOAD_CONTAINS_CREDENTIAL = "payload_contains_credential"


@dataclass(frozen=True, slots=True)
class DeliverReply:
    """``deliver_reply``'s payload (R2 section 7.2): a reply for a question of a task, with the
    engagement the executor's receipt is bound to, since the executor knows no engagement
    otherwise. The host records the command without the body (:meth:`recorded`): the body
    stays in the reply's own row, from which a resend rebuilds it
    (:meth:`from_recorded`)."""

    task_id: str
    reply_id: str
    question_event_id: str
    body: str
    engagement_id: str

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"task_id", "reply_id", "question_event_id", "body", "engagement_id"}
    )
    RECORDED_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"task_id", "reply_id", "question_event_id", "body_sha256", "body_bytes", "engagement_id"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.task_id, "deliver_reply.task_id")
        if not is_task_id(self.reply_id):
            raise ValueError("deliver_reply.reply_id must be a canonical, lowercase UUID version 4")
        check_event_id(self.question_event_id, "deliver_reply.question_event_id")
        check_uuid(self.engagement_id, "deliver_reply.engagement_id")
        check_body(self.body, "deliver_reply.body")

    @property
    def digest(self) -> tuple[str, int]:
        """The body's canonical digest and size (D19)."""
        return check_body(self.body, "deliver_reply.body")

    def to_dict(self) -> dict[str, Any]:
        """The payload as sent."""
        return {
            "task_id": self.task_id,
            "reply_id": self.reply_id,
            "question_event_id": self.question_event_id,
            "body": self.body,
            "engagement_id": self.engagement_id,
        }

    def recorded(self) -> dict[str, Any]:
        """The payload as the host records it: the body replaced by its digest and size."""
        sha256, size = self.digest
        return {
            "task_id": self.task_id,
            "reply_id": self.reply_id,
            "question_event_id": self.question_event_id,
            "body_sha256": sha256,
            "body_bytes": size,
            "engagement_id": self.engagement_id,
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "deliver_reply") -> Self:
        """Strictly parse the payload as sent."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            task_id=read_uuid(document, "task_id", what),
            reply_id=read_str(document, "reply_id", what),
            question_event_id=read_str(document, "question_event_id", what),
            body=read_str(document, "body", what),
            engagement_id=read_uuid(document, "engagement_id", what),
        )

    @classmethod
    def from_recorded(cls, value: object, body: str, what: str = "deliver_reply") -> Self:
        """Rebuild the payload from its record and the reply's body, which must be the one
        recorded (its digest and size)."""
        document = require_object(value, what)
        require_exact_keys(document, cls.RECORDED_KEYS, what)
        if not is_sha256(document["body_sha256"]):
            raise ValueError(f"{what}.body_sha256 must be a SHA-256 digest")
        check_non_negative_int(document["body_bytes"], f"{what}.body_bytes")
        payload = cls(
            task_id=read_uuid(document, "task_id", what),
            reply_id=read_str(document, "reply_id", what),
            question_event_id=read_str(document, "question_event_id", what),
            body=body,
            engagement_id=read_uuid(document, "engagement_id", what),
        )
        if payload.digest != (document["body_sha256"], document["body_bytes"]):
            raise ValueError(f"{what}: the body is not the one recorded")
        return payload


EXECUTOR_RESERVATIONS_PATH = "/x1/reservations"
"""The executor's record of a reservation, ``GET /x1/reservations/<reservation_id>`` (R2
sections 6.6 and 7.2): ``{"boot_ns", "reservation", "outbox_free"}``, the reservation ``null``
when the executor stores none by that id."""


class ReservationState(StrEnum):
    """An executor reservation's state (R2 sections 6.6 and 7.2, D18).

    * ``granted``: the reserve fitted the outbox, and the reservation was persisted before the
      answer;
    * ``bound``: ``open_tools`` named it for its dispatch; it stays held until the task's stream
      is delivered;
    * ``released``: the host's state read has passed the task's final notice, so the stream is
      delivered and its reserve is free again;
    * ``cancelled``: ``cancel_reservation`` cancelled it, or recorded it cancelled before any
      grant (a tombstone), so a later ``reserve_capacity`` for it is refused by its id.

    Only ``granted`` and ``bound`` hold outbox capacity."""

    GRANTED = "granted"
    BOUND = "bound"
    RELEASED = "released"
    CANCELLED = "cancelled"

    @property
    def holds_capacity(self) -> bool:
        """Whether a reservation in this state holds its reserve."""
        return self in (ReservationState.GRANTED, ReservationState.BOUND)


class ReservationRefusal(StrEnum):
    """Why the executor refused ``reserve_capacity``, ``cancel_reservation`` or the reservation
    ``open_tools`` names (R2 sections 6.6 and 7.2): the reason of its ``refused`` receipt.

    * ``outbox_capacity``: the reserve does not fit beside the progress share and the live
      reservations; nothing is stored, so the same reservation may be asked for again;
    * ``reservation_cancelled``: the reservation was cancelled, and is never granted after that;
    * ``reservation_conflict``: the reservation id is stored with other bound fields;
    * ``reservation_bound``: a cancellation of a reservation its dispatch has bound: it stays
      held until its stream is delivered;
    * ``reservation_missing``: ``open_tools`` names no granted reservation of its task and
      dispatch.
    """

    OUTBOX_CAPACITY = "outbox_capacity"
    RESERVATION_CANCELLED = "reservation_cancelled"
    RESERVATION_CONFLICT = "reservation_conflict"
    RESERVATION_BOUND = "reservation_bound"
    RESERVATION_MISSING = "reservation_missing"


@dataclass(frozen=True, slots=True)
class CapacityReservation:
    """A reservation's bound fields (R2 sections 6.6 and 7.2, D18), the payload of both
    ``reserve_capacity`` and ``cancel_reservation``.

    The executor's reservation of a task's control reserve is bound to the engagement, the
    task, the dispatch attempt (the dispatch id the host's commitment will use), the host's
    authorization epoch and the reserve's size (``bytes`` on the wire). It is idempotent by its
    id: a request naming the id with other fields is a conflict, never a match. A cancellation
    carries the same fields, so a reservation cancelled before its grant arrived is stored
    whole."""

    reservation_id: str
    engagement_id: str
    task_id: str
    dispatch_attempt: str
    authority_epoch: str
    size: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "reservation_id",
            "engagement_id",
            "task_id",
            "dispatch_attempt",
            "authority_epoch",
            "bytes",
        }
    )

    def __post_init__(self) -> None:
        what = "reservation"
        check_uuid(self.reservation_id, f"{what}.reservation_id")
        check_uuid(self.engagement_id, f"{what}.engagement_id")
        check_uuid(self.task_id, f"{what}.task_id")
        check_uuid(self.dispatch_attempt, f"{what}.dispatch_attempt")
        if not is_epoch(self.authority_epoch):
            raise ValueError(f"{what}.authority_epoch must be an authorization epoch")
        size = self.size
        if isinstance(size, bool) or not isinstance(size, int) or size < 1:
            raise ValueError(f"{what}.bytes must be a positive integer")

    def to_dict(self) -> dict[str, Any]:
        """The payload as sent."""
        return {
            "reservation_id": self.reservation_id,
            "engagement_id": self.engagement_id,
            "task_id": self.task_id,
            "dispatch_attempt": self.dispatch_attempt,
            "authority_epoch": self.authority_epoch,
            "bytes": self.size,
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "reservation") -> Self:
        """Strictly parse the payload."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            reservation_id=read_uuid(document, "reservation_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            task_id=read_uuid(document, "task_id", what),
            dispatch_attempt=read_uuid(document, "dispatch_attempt", what),
            authority_epoch=read_str(document, "authority_epoch", what),
            size=read_int(document, "bytes", what),
        )


@dataclass(frozen=True, slots=True)
class ExecutorReservation:
    """The executor's record of a reservation (R2 section 7.2): its bound fields, its state, the
    dispatch that bound it, and its times. It is ``GET /x1/reservations/<id>``'s answer and the
    detail of a reservation command's receipt. A bound or released reservation names its
    dispatch, which is its dispatch attempt; a granted or cancelled one names none."""

    reservation: CapacityReservation
    state: ReservationState
    dispatch_id: str | None
    created_at: datetime
    updated_at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"reservation", "state", "dispatch_id", "created_at", "updated_at"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.reservation, CapacityReservation):
            raise ValueError("reservation must be a CapacityReservation")
        if not isinstance(self.state, ReservationState):
            raise ValueError("state must be a ReservationState")
        if self.state in (ReservationState.BOUND, ReservationState.RELEASED):
            if self.dispatch_id != self.reservation.dispatch_attempt:
                raise ValueError("a bound reservation names its dispatch attempt as its dispatch")
        elif self.dispatch_id is not None:
            raise ValueError("only a bound or released reservation names a dispatch")
        if self.updated_at < self.created_at:
            raise ValueError("a reservation is not updated before it was created")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reservation": self.reservation.to_dict(),
            "state": self.state.value,
            "dispatch_id": self.dispatch_id,
            "created_at": format_time(self.created_at),
            "updated_at": format_time(self.updated_at),
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "executor_reservation") -> Self:
        """Strictly parse the wire form."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        dispatch_id = document["dispatch_id"]
        if dispatch_id is not None:
            dispatch_id = read_uuid(document, "dispatch_id", what)
        return cls(
            CapacityReservation.from_dict(
                read_object(document, "reservation", what), f"{what}.reservation"
            ),
            read_enum(document, "state", ReservationState, what),
            dispatch_id,
            read_time(document, "created_at", what),
            read_time(document, "updated_at", what),
        )


EXECUTOR_PROCESSES_PATH = "/x1/processes"
"""The executor's records of interactive processes' dispatches (R3 section 6.2):
``GET /x1/processes`` answers ``{"boot_ns", "processes"}``, those not closed, and
``GET /x1/processes/<dispatch_id>`` answers ``{"boot_ns", "process"}``, the process ``null``
when the executor stores none by that id."""


class ExecutorProcessState(StrEnum):
    """An interactive process's executor dispatch (R3 section 6.2).

    * ``open``: ``open_process`` was applied: the process's tokens name this dispatch, and its
      worker credential was issued and persisted before the answer;
    * ``closed``: ``close_process`` was applied; the tokens and the credential name nothing
      that runs;
    * ``lost``: an earlier executor process opened it, so its credential died with that
      process and was closed at this one's start, and its tokens are refused;
      ``close_process`` still answers ``applied`` and closes it.
    """

    OPEN = "open"
    CLOSED = "closed"
    LOST = "lost"


class ProcessRefusal(StrEnum):
    """Why the executor refused ``open_process`` or ``close_process`` (R3 section 6.2): the
    reason of its ``refused`` receipt. A payload that does not parse is ``invalid_payload``,
    as for every command.

    * ``dispatch_conflict``: ``open_process`` names a dispatch id the executor holds for a
      task's dispatch, or for a process's with other fields; nothing is opened;
    * ``dispatch_lost``: ``open_process`` repeats the fields of a dispatch that is closed, or
      lost to an executor restart; it is answered with the dispatch's record and never opened
      again;
    * ``token_reused``: a digest ``open_process`` carries already names another dispatch;
    * ``dispatch_unknown``: ``close_process`` names no process dispatch the executor holds.
    """

    DISPATCH_CONFLICT = "dispatch_conflict"
    DISPATCH_LOST = "dispatch_lost"
    TOKEN_REUSED = "token_reused"  # noqa: S105 - a refusal reason, not a token
    DISPATCH_UNKNOWN = "dispatch_unknown"


@dataclass(frozen=True, slots=True)
class OpenProcess:
    """``open_process``'s payload (R3 section 6.2): an interactive Claude Code process's
    dispatch id, the session it runs, and the SHA-256 digests of its exec token and exec
    control token, which serve all its turns (R1a section 7.4). It has no task and no
    deadline: each turn brings its task (R3 section 6.3).

    The host sends it before the launcher starts the process, so the tokens are known before
    the process exists. It carries no worker credential: the executor issues the process's
    own and stores only its digest, since the exec service gives it to each command. A copy
    with the same fields is answered with the dispatch's record; other fields under the same
    dispatch id are a conflict (:class:`ProcessRefusal`)."""

    dispatch_id: str
    session_id: str
    exec_token_sha256: str
    control_token_sha256: str

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"dispatch_id", "session_id", "exec_token_sha256", "control_token_sha256"}
    )

    def __post_init__(self) -> None:
        what = "open_process"
        check_uuid(self.dispatch_id, f"{what}.dispatch_id")
        check_uuid(self.session_id, f"{what}.session_id")
        for name in ("exec_token_sha256", "control_token_sha256"):
            if not is_sha256(getattr(self, name)):
                raise ValueError(f"{what}.{name} must be a lowercase hex SHA-256 digest")
        if self.exec_token_sha256 == self.control_token_sha256:
            raise ValueError(f"{what}: the two tokens must differ")

    def to_dict(self) -> dict[str, Any]:
        """The payload as sent, and as recorded: it holds digests only."""
        return {
            "dispatch_id": self.dispatch_id,
            "session_id": self.session_id,
            "exec_token_sha256": self.exec_token_sha256,
            "control_token_sha256": self.control_token_sha256,
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "open_process") -> Self:
        """Strictly parse the payload."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            dispatch_id=read_uuid(document, "dispatch_id", what),
            session_id=read_uuid(document, "session_id", what),
            exec_token_sha256=read_sha256(document, "exec_token_sha256", what),
            control_token_sha256=read_sha256(document, "control_token_sha256", what),
        )


@dataclass(frozen=True, slots=True)
class ExecutorProcess:
    """The executor's record of an interactive process's dispatch (R3 section 6.2): its
    dispatch and session, its state and its times, as :class:`ExecutorReservation` has them.
    It is ``GET /x1/processes/<dispatch_id>``'s answer and the detail of a process command's
    receipt. It holds no token and no digest: the host holds the tokens' digests, and only
    the executor needs the credential's."""

    dispatch_id: str
    session_id: str
    state: ExecutorProcessState
    created_at: datetime
    updated_at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"dispatch_id", "session_id", "state", "created_at", "updated_at"}
    )

    def __post_init__(self) -> None:
        what = "executor_process"
        check_uuid(self.dispatch_id, f"{what}.dispatch_id")
        check_uuid(self.session_id, f"{what}.session_id")
        if not isinstance(self.state, ExecutorProcessState):
            raise ValueError(f"{what}.state must be an ExecutorProcessState")
        check_time(self.created_at, f"{what}.created_at")
        check_time(self.updated_at, f"{what}.updated_at")
        if self.updated_at < self.created_at:
            raise ValueError("a process dispatch is not updated before it was created")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "dispatch_id": self.dispatch_id,
            "session_id": self.session_id,
            "state": self.state.value,
            "created_at": format_time(self.created_at),
            "updated_at": format_time(self.updated_at),
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "executor_process") -> Self:
        """Strictly parse the wire form."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_uuid(document, "dispatch_id", what),
            read_uuid(document, "session_id", what),
            read_enum(document, "state", ExecutorProcessState, what),
            read_time(document, "created_at", what),
            read_time(document, "updated_at", what),
        )
