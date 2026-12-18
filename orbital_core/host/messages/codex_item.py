"""One item of the Codex view: thread C's transcript and tool activity, its turns, the approvals
and input requests inline, alerts and the writer, with subagent threads listed under C
(plan R3 7.1-7.4)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_enum,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_uuid,
    read_sha256,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)


class CodexItemKind(StrEnum):
    """What an item shows."""

    MESSAGE = "message"
    REASONING = "reasoning"
    TOOL = "tool"
    FILE_CHANGE = "file_change"
    TURN = "turn"
    PENDING_REQUEST = "pending_request"
    RESOLUTION = "resolution"
    ALERT = "alert"
    WRITER = "writer"


class Surface(StrEnum):
    """Where the item's turn was entered: the app's composer or the TUI in the terminal;
    ``unknown`` when that is not known or the item belongs to no turn."""

    COMPOSER = "composer"
    TERMINAL = "terminal"
    UNKNOWN = "unknown"


class TurnStatus(StrEnum):
    """A turn's status: running, ``interrupt_sent`` once Interrupt sent ``turn/interrupt``,
    then the status ``turn/completed`` reported."""

    IN_PROGRESS = "in_progress"
    INTERRUPT_SENT = "interrupt_sent"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class RequestConnection(StrEnum):
    """The app-server connection a server request was seen on: the relay's own, or the TUI's
    upstream, which the relay's proxy holds."""

    RELAY = "relay"
    TUI = "tui"


class RequestState(StrEnum):
    """A server request occurrence's state on the relay's board."""

    PENDING = "pending"
    RESOLVED = "resolved"
    SUPERSEDED = "superseded"
    ENDED = "ended"


class RequestResolution(StrEnum):
    """How a resolved occurrence was answered, or why a superseded or ended one stopped being
    pending."""

    ANSWERED = "answered"
    ANSWERED_ELSEWHERE = "answered_elsewhere"
    ANSWERED_BY_UNKNOWN_CLIENT = "answered_by_unknown_client"
    DECLINED = "declined"
    INTERRUPTED = "interrupted"
    SUCCESSOR = "successor"
    CONNECTION_ENDED = "connection_ended"
    TURN_COMPLETED = "turn_completed"
    RELAY_RESTARTED = "relay_restarted"


RESOLUTIONS: dict[RequestState, frozenset[RequestResolution]] = {
    RequestState.RESOLVED: frozenset(
        {
            RequestResolution.ANSWERED,
            RequestResolution.ANSWERED_ELSEWHERE,
            RequestResolution.ANSWERED_BY_UNKNOWN_CLIENT,
            RequestResolution.DECLINED,
            RequestResolution.INTERRUPTED,
        }
    ),
    RequestState.SUPERSEDED: frozenset({RequestResolution.SUCCESSOR}),
    RequestState.ENDED: frozenset(
        {
            RequestResolution.CONNECTION_ENDED,
            RequestResolution.TURN_COMPLETED,
            RequestResolution.RELAY_RESTARTED,
        }
    ),
}
"""The resolutions each final state takes, as the relay's board records them."""


class CodexAlert(StrEnum):
    """What the relay alerts about: an answer it did not send itself, or a TUI request that
    would have moved the TUI off thread C, refused by its proxy."""

    ANSWERED_BY_UNKNOWN_CLIENT = "answered_by_unknown_client"
    THREAD_CHANGE_REFUSED = "thread_change_refused"


class WriterSurface(StrEnum):
    """The one surface that writes to thread C, where the relay keeps one writer."""

    COMPOSER = "composer"
    TERMINAL = "terminal"


def _check_text(value: object, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-blank string")


def _check_optional_text(value: object, what: str) -> None:
    if value is not None:
        _check_text(value, what)


def _check_bool(value: object, what: str) -> None:
    if not isinstance(value, bool):
        raise ValueError(f"{what} must be a boolean")


def _check_enum(value: object, kind: type[StrEnum], what: str, *, optional: bool = False) -> None:
    if optional and value is None:
        return
    if not isinstance(value, kind):
        raise ValueError(f"{what} must be a {kind.__name__}")


def _read_rpc_id(document: Mapping[str, Any], key: str, what: str) -> int | str:
    value = document[key]
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ValueError(f"{what}.{key} must be an integer or a string")
    return value


@dataclass(frozen=True, slots=True)
class ServerRequestView:
    """A server request occurrence as the relay's board shows it, parameters included.

    ``occurrence_id`` is the connection incarnation and the request's position in that
    connection's message sequence; an answer is bound to it, to ``server_request_id`` (Codex's
    JSON-RPC id, an integer or a string), to the thread, turn and item the request names and
    to ``params_sha256``, the SHA-256 of its parameters' canonical JSON. ``answerable`` is
    false for a request the human surfaces cannot answer, or that the relay could not record
    (then no answer is taken). ``answered_elsewhere_by`` names the occurrence the relay
    answered in its place; ``twins`` lists the occurrence ids of the same request seen on the
    other connection, answered through this one.
    """

    occurrence_id: str
    connection: RequestConnection
    connection_incarnation: str
    sequence: int
    server_request_id: int | str
    method: str
    codex_thread_id: str | None
    turn_id: str | None
    item_id: str | None
    approval_id: str | None
    params_sha256: str
    params: Mapping[str, Any]
    answerable: bool
    recorded: bool
    answered_elsewhere_by: str | None
    seen_at: datetime
    twins: tuple[str, ...]

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "occurrence_id",
        "connection",
        "connection_incarnation",
        "sequence",
        "server_request_id",
        "method",
        "codex_thread_id",
        "turn_id",
        "item_id",
        "approval_id",
        "params_sha256",
        "params",
        "answerable",
        "recorded",
        "answered_elsewhere_by",
        "seen_at",
        "twins",
    )

    def __post_init__(self) -> None:
        _check_enum(self.connection, RequestConnection, "request.connection")
        _check_text(self.connection_incarnation, "request.connection_incarnation")
        check_non_negative_int(self.sequence, "request.sequence")
        if self.occurrence_id != f"{self.connection_incarnation}/{self.sequence}":
            raise ValueError("request.occurrence_id must be <connection_incarnation>/<sequence>")
        rpc_id = self.server_request_id
        if isinstance(rpc_id, bool) or not isinstance(rpc_id, int | str):
            raise ValueError("request.server_request_id must be an integer or a string")
        _check_text(self.method, "request.method")
        for name in ("codex_thread_id", "turn_id", "item_id", "approval_id"):
            _check_optional_text(getattr(self, name), f"request.{name}")
        if not is_sha256(self.params_sha256):
            raise ValueError("request.params_sha256 must be a lowercase hex SHA-256 digest")
        if not isinstance(self.params, Mapping):
            raise ValueError("request.params must be a JSON object")
        _check_bool(self.answerable, "request.answerable")
        _check_bool(self.recorded, "request.recorded")
        if self.answerable and not self.recorded:
            raise ValueError("an occurrence the relay could not record is not answerable")
        _check_optional_text(self.answered_elsewhere_by, "request.answered_elsewhere_by")
        check_time(self.seen_at, "request.seen_at")
        if not isinstance(self.twins, tuple):
            raise ValueError("request.twins must be a tuple")
        for twin in self.twins:
            _check_text(twin, "request.twins[]")
        if self.occurrence_id in self.twins or len(set(self.twins)) != len(self.twins):
            raise ValueError("request.twins lists other occurrences, each once")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "occurrence_id": self.occurrence_id,
            "connection": self.connection.value,
            "connection_incarnation": self.connection_incarnation,
            "sequence": self.sequence,
            "server_request_id": self.server_request_id,
            "method": self.method,
            "codex_thread_id": self.codex_thread_id,
            "turn_id": self.turn_id,
            "item_id": self.item_id,
            "approval_id": self.approval_id,
            "params_sha256": self.params_sha256,
            "params": dict(self.params),
            "answerable": self.answerable,
            "recorded": self.recorded,
            "answered_elsewhere_by": self.answered_elsewhere_by,
            "seen_at": format_time(self.seen_at),
            "twins": list(self.twins),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "request"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        twins = read_list(document, "twins", what)
        if not all(isinstance(twin, str) for twin in twins):
            raise ValueError("request.twins must be a list of strings")
        return cls(
            occurrence_id=read_str(document, "occurrence_id", what),
            connection=read_enum(document, "connection", RequestConnection, what),
            connection_incarnation=read_str(document, "connection_incarnation", what),
            sequence=read_int(document, "sequence", what),
            server_request_id=_read_rpc_id(document, "server_request_id", what),
            method=read_str(document, "method", what),
            codex_thread_id=read_optional_str(document, "codex_thread_id", what),
            turn_id=read_optional_str(document, "turn_id", what),
            item_id=read_optional_str(document, "item_id", what),
            approval_id=read_optional_str(document, "approval_id", what),
            params_sha256=read_sha256(document, "params_sha256", what),
            params=dict(read_object(document, "params", what)),
            answerable=read_bool(document, "answerable", what),
            recorded=read_bool(document, "recorded", what),
            answered_elsewhere_by=read_optional_str(document, "answered_elsewhere_by", what),
            seen_at=read_time(document, "seen_at", what),
            twins=tuple(twins),
        )


@dataclass(frozen=True, slots=True)
class CodexItem:
    """One item of the ``codex`` channel and of the snapshot's ``codex.pending`` and
    ``codex.recent``.

    ``thread_id`` is thread C or a subagent thread, whose ``parent_thread_id`` names C, so its
    activity is listed under C and never becomes the main thread. A ``delta`` item appends
    ``text`` to its item's earlier text. A turn item carries its status. A pending request and
    its resolution carry the request, its state on the board and the pending set's version
    after the change, which keystrokes into the Codex pane must carry; a resolution says why
    the request stopped being pending (the first answer wins, resolved everywhere). An alert
    item carries its alert, a writer item the surface that now writes.
    """

    seq: int
    item_kind: CodexItemKind
    thread_id: str
    parent_thread_id: str | None
    turn_id: str | None
    item_id: str | None
    at: datetime
    surface: Surface
    text: str | None
    delta: bool
    turn_status: TurnStatus | None
    request: ServerRequestView | None
    request_state: RequestState | None
    resolution: RequestResolution | None
    pending_version: int | None
    alert: CodexAlert | None
    writer_surface: WriterSurface | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "seq",
        "item_kind",
        "thread_id",
        "parent_thread_id",
        "turn_id",
        "item_id",
        "at",
        "surface",
        "text",
        "delta",
        "turn_status",
        "request",
        "request_state",
        "resolution",
        "pending_version",
        "alert",
        "writer_surface",
    )

    def __post_init__(self) -> None:
        check_non_negative_int(self.seq, "codex_item.seq")
        _check_enum(self.item_kind, CodexItemKind, "codex_item.item_kind")
        check_uuid(self.thread_id, "codex_item.thread_id")
        check_uuid(self.parent_thread_id, "codex_item.parent_thread_id", optional=True)
        if self.parent_thread_id == self.thread_id:
            raise ValueError("codex_item.parent_thread_id must name another thread")
        _check_optional_text(self.turn_id, "codex_item.turn_id")
        _check_optional_text(self.item_id, "codex_item.item_id")
        check_time(self.at, "codex_item.at")
        _check_enum(self.surface, Surface, "codex_item.surface")
        if self.text is not None and not isinstance(self.text, str):
            raise ValueError("codex_item.text must be a string or None")
        _check_bool(self.delta, "codex_item.delta")
        if self.delta and (self.text is None or self.item_id is None):
            raise ValueError("a delta item carries text for its item")
        _check_enum(self.turn_status, TurnStatus, "codex_item.turn_status", optional=True)
        _check_enum(self.request_state, RequestState, "codex_item.request_state", optional=True)
        _check_enum(self.resolution, RequestResolution, "codex_item.resolution", optional=True)
        _check_enum(self.alert, CodexAlert, "codex_item.alert", optional=True)
        _check_enum(self.writer_surface, WriterSurface, "codex_item.writer_surface", optional=True)
        kind = self.item_kind
        if (self.turn_status is not None) != (kind is CodexItemKind.TURN):
            raise ValueError("codex_item.turn_status is given exactly for a turn item")
        if kind is CodexItemKind.TURN and self.turn_id is None:
            raise ValueError("a turn item names its turn")
        if (self.alert is not None) != (kind is CodexItemKind.ALERT):
            raise ValueError("codex_item.alert is given exactly for an alert item")
        if (self.writer_surface is not None) != (kind is CodexItemKind.WRITER):
            raise ValueError("codex_item.writer_surface is given exactly for a writer item")
        self._check_request()

    def _check_request(self) -> None:
        carries = self.item_kind in (CodexItemKind.PENDING_REQUEST, CodexItemKind.RESOLUTION)
        values = (self.request, self.request_state, self.pending_version)
        if not carries:
            if any(value is not None for value in values) or self.resolution is not None:
                raise ValueError(f"a {self.item_kind} item carries no request")
            return
        if not isinstance(self.request, ServerRequestView):
            raise ValueError(f"a {self.item_kind} item carries its request")
        if self.pending_version is None:
            raise ValueError(f"a {self.item_kind} item carries the pending set's version")
        check_non_negative_int(self.pending_version, "codex_item.pending_version")
        if self.item_kind is CodexItemKind.PENDING_REQUEST:
            if self.request_state is not RequestState.PENDING or self.resolution is not None:
                raise ValueError("a pending_request item's request is pending, unresolved")
        elif self.request_state is None or self.request_state is RequestState.PENDING:
            raise ValueError("a resolution item's request is resolved, superseded or ended")
        elif self.resolution is None:
            raise ValueError("a resolution item names its resolution")
        elif self.resolution not in RESOLUTIONS[self.request_state]:
            raise ValueError(f"a {self.request_state} request is not {self.resolution}")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "seq": self.seq,
            "item_kind": self.item_kind.value,
            "thread_id": self.thread_id,
            "parent_thread_id": self.parent_thread_id,
            "turn_id": self.turn_id,
            "item_id": self.item_id,
            "at": format_time(self.at),
            "surface": self.surface.value,
            "text": self.text,
            "delta": self.delta,
            "turn_status": None if self.turn_status is None else self.turn_status.value,
            "request": None if self.request is None else self.request.to_dict(),
            "request_state": None if self.request_state is None else self.request_state.value,
            "resolution": None if self.resolution is None else self.resolution.value,
            "pending_version": self.pending_version,
            "alert": None if self.alert is None else self.alert.value,
            "writer_surface": None if self.writer_surface is None else self.writer_surface.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "codex_item"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        request = read_optional_object(document, "request", what)
        return cls(
            seq=read_int(document, "seq", what),
            item_kind=read_enum(document, "item_kind", CodexItemKind, what),
            thread_id=read_uuid(document, "thread_id", what),
            parent_thread_id=read_optional_uuid(document, "parent_thread_id", what),
            turn_id=read_optional_str(document, "turn_id", what),
            item_id=read_optional_str(document, "item_id", what),
            at=read_time(document, "at", what),
            surface=read_enum(document, "surface", Surface, what),
            text=read_optional_str(document, "text", what),
            delta=read_bool(document, "delta", what),
            turn_status=read_optional_enum(document, "turn_status", TurnStatus, what),
            request=None if request is None else ServerRequestView.from_dict(request),
            request_state=read_optional_enum(document, "request_state", RequestState, what),
            resolution=read_optional_enum(document, "resolution", RequestResolution, what),
            pending_version=read_optional_int(document, "pending_version", what),
            alert=read_optional_enum(document, "alert", CodexAlert, what),
            writer_surface=read_optional_enum(document, "writer_surface", WriterSurface, what),
        )
