"""``GET /m1/snapshot``: everything the app shows at once, each part available or unavailable
with its reason, and the channel cursors it reflects (plan R3 9.1, 9.2)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from itertools import pairwise
from typing import Any, ClassVar, Self, TypeVar

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_object,
    read_optional_str,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)
from orbital_core.host.messages.channel_page import check_cursor
from orbital_core.host.messages.codex_item import (
    CodexItem,
    CodexItemKind,
    RequestState,
    TurnStatus,
)
from orbital_core.host.messages.command_outcome import FINAL_STATES, CommandOutcome
from orbital_core.host.messages.git_view import GitView, GitViewKind
from orbital_core.host.messages.health_item import HealthComponent, HealthItem
from orbital_core.host.messages.hello import Agent, Versions
from orbital_core.host.messages.metrics_sample import MetricsSample
from orbital_core.host.messages.selection_view import SelectionView
from orbital_core.host.messages.task_binding_view import TaskBindingView
from orbital_core.host.messages.terminal_state import TerminalState
from orbital_core.host.messages.usage_view import UsageView

T = TypeVar("T")

NOT_OFFERED = "not_offered"
"""The reason of a part this host does not build yet."""

RECENT_FINAL_COMMANDS = 50
"""``commands`` lists every command not yet final and this many of the most recent final
ones."""

PARTS: tuple[str, ...] = (
    "selection",
    "terminals",
    "bindings",
    "codex",
    "usage",
    "git",
    "metrics",
    "health",
    "versions",
    "commands",
)
"""The snapshot's parts, each with its state in ``parts``."""


class PartState(StrEnum):
    """Whether a part's value is there; one component down leaves the others updating."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


def _check_text(value: object, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-blank string")


def _check_items(value: object, kind: type, what: str) -> None:
    if not isinstance(value, tuple) or not all(isinstance(item, kind) for item in value):
        raise ValueError(f"{what} must be a tuple of {kind.__name__}")


def _check_unique(keys: list[object], what: str) -> None:
    if len(set(keys)) != len(keys):
        raise ValueError(f"{what} lists each object once")


def _optional_list(
    document: Mapping[str, Any], key: str, what: str, parse: Callable[[object], T]
) -> tuple[T, ...] | None:
    if document[key] is None:
        return None
    return tuple(parse(item) for item in read_list(document, key, what))


@dataclass(frozen=True, slots=True)
class PartStatus:
    """A part's state: available, or unavailable with its reason (``not_offered`` before
    the phase that builds it, or a runtime outage such as ``launcher_unreachable``)."""

    state: PartState
    reason: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("state", "reason")

    def __post_init__(self) -> None:
        if not isinstance(self.state, PartState):
            raise ValueError("part.state must be a PartState")
        if (self.reason is not None) != (self.state is PartState.UNAVAILABLE):
            raise ValueError("part.reason is given exactly for an unavailable part")
        if self.reason is not None:
            _check_text(self.reason, "part.reason")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"state": self.state.value, "reason": self.reason}

    @classmethod
    def from_dict(cls, value: object, what: str = "part") -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            state=read_enum(document, "state", PartState, what),
            reason=read_optional_str(document, "reason", what),
        )


@dataclass(frozen=True, slots=True)
class SnapshotCursors:
    """Where to follow each channel from. The status parts are exactly what the host had
    published at the status cursor, and the events cursor was taken before anything else, so
    following from these cursors may repeat an item but never misses one. ``codex`` is
    ``None`` while this host offers no Codex channel."""

    status: str
    events: str
    codex: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("status", "events", "codex")

    def __post_init__(self) -> None:
        check_cursor(self.status, "cursors.status")
        check_cursor(self.events, "cursors.events")
        if self.codex is not None:
            check_cursor(self.codex, "cursors.codex")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"status": self.status, "events": self.events, "codex": self.codex}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "cursors"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            status=read_str(document, "status", what),
            events=read_str(document, "events", what),
            codex=read_optional_str(document, "codex", what),
        )


@dataclass(frozen=True, slots=True)
class CodexTurn:
    """Thread C's current or last turn and its status."""

    turn_id: str
    status: TurnStatus

    REQUIRED: ClassVar[tuple[str, ...]] = ("turn_id", "status")

    def __post_init__(self) -> None:
        _check_text(self.turn_id, "codex.turn.turn_id")
        if not isinstance(self.status, TurnStatus):
            raise ValueError("codex.turn.status must be a TurnStatus")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"turn_id": self.turn_id, "status": self.status.value}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "codex.turn"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            turn_id=read_str(document, "turn_id", what),
            status=read_enum(document, "status", TurnStatus, what),
        )


@dataclass(frozen=True, slots=True)
class CodexState:
    """Thread C's state: its subagent threads, listed under it; its turn; the pending
    requests with the pending set's version, which keystrokes into the Codex pane carry; and
    its most recent items, in order. The state is read after every item it lists, so no item
    is newer than the pending set and no request still pending is resolved among them."""

    thread_id: str
    subagent_thread_ids: tuple[str, ...]
    turn: CodexTurn | None
    pending_version: int
    pending: tuple[CodexItem, ...]
    recent: tuple[CodexItem, ...]

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "thread_id",
        "subagent_thread_ids",
        "turn",
        "pending_version",
        "pending",
        "recent",
    )

    def __post_init__(self) -> None:
        check_uuid(self.thread_id, "codex.thread_id")
        if not isinstance(self.subagent_thread_ids, tuple):
            raise ValueError("codex.subagent_thread_ids must be a tuple")
        for thread in self.subagent_thread_ids:
            check_uuid(thread, "codex.subagent_thread_ids[]")
        threads = [self.thread_id, *self.subagent_thread_ids]
        _check_unique(list(threads), "codex.subagent_thread_ids")
        if self.turn is not None and not isinstance(self.turn, CodexTurn):
            raise ValueError("codex.turn must be a CodexTurn or None")
        check_non_negative_int(self.pending_version, "codex.pending_version")
        _check_items(self.pending, CodexItem, "codex.pending")
        _check_items(self.recent, CodexItem, "codex.recent")
        for item in self.pending:
            if (
                item.item_kind is not CodexItemKind.PENDING_REQUEST
                or item.request_state is not RequestState.PENDING
                or item.pending_version is None
                or item.pending_version > self.pending_version
            ):
                raise ValueError("codex.pending lists pending requests of the current set")
        occurrences = [item.request.occurrence_id for item in self.pending if item.request]
        _check_unique(list(occurrences), "codex.pending")
        if any(later.seq <= earlier.seq for earlier, later in pairwise(self.recent)):
            raise ValueError("codex.recent comes in seq order, each item once")
        known = set(threads)
        if any(item.thread_id not in known for item in (*self.pending, *self.recent)):
            raise ValueError("codex items belong to thread C or its subagent threads")
        if any(
            item.pending_version is not None and item.pending_version > self.pending_version
            for item in self.recent
        ):
            raise ValueError("codex.recent holds no change newer than the pending set")
        resolved = {
            item.request.occurrence_id
            for item in self.recent
            if item.item_kind is CodexItemKind.RESOLUTION and item.request is not None
        }
        if not resolved.isdisjoint(occurrences):
            raise ValueError("codex.pending holds no request that codex.recent resolves")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "thread_id": self.thread_id,
            "subagent_thread_ids": list(self.subagent_thread_ids),
            "turn": None if self.turn is None else self.turn.to_dict(),
            "pending_version": self.pending_version,
            "pending": [item.to_dict() for item in self.pending],
            "recent": [item.to_dict() for item in self.recent],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "codex"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        subagents = read_list(document, "subagent_thread_ids", what)
        if not all(isinstance(thread, str) for thread in subagents):
            raise ValueError("codex.subagent_thread_ids must be a list of strings")
        turn = read_optional_object(document, "turn", what)
        return cls(
            thread_id=read_uuid(document, "thread_id", what),
            subagent_thread_ids=tuple(subagents),
            turn=None if turn is None else CodexTurn.from_dict(turn),
            pending_version=read_int(document, "pending_version", what),
            pending=tuple(
                CodexItem.from_dict(item) for item in read_list(document, "pending", what)
            ),
            recent=tuple(CodexItem.from_dict(item) for item in read_list(document, "recent", what)),
        )


@dataclass(frozen=True, slots=True)
class GitSummaries:
    """Each agent's Git summary, ``None`` while its worktree is not known to this host."""

    claude: GitView | None
    codex: GitView | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("claude", "codex")

    def __post_init__(self) -> None:
        for agent in Agent:
            view = getattr(self, agent.value)
            if view is None:
                continue
            if not isinstance(view, GitView) or view.agent is not agent:
                raise ValueError(f"git.{agent} must be {agent}'s GitView")
            if view.view is not GitViewKind.SUMMARY:
                raise ValueError(f"git.{agent} is a summary view")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "claude": None if self.claude is None else self.claude.to_dict(),
            "codex": None if self.codex is None else self.codex.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        claude = read_optional_object(document, "claude", what)
        codex = read_optional_object(document, "codex", what)
        return cls(
            claude=None if claude is None else GitView.from_dict(claude),
            codex=None if codex is None else GitView.from_dict(codex),
        )


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The reply of ``GET /m1/snapshot``.

    Every part is listed in ``parts``; an available part has its value, and an unavailable
    one is ``None``, with its reason there. ``commands`` lists every command not yet final
    and the most recent final ones. The host never sends the app's own health entry.
    """

    as_of: datetime
    cursors: SnapshotCursors
    parts: Mapping[str, PartStatus]
    selection: SelectionView | None
    terminals: tuple[TerminalState, ...] | None
    bindings: tuple[TaskBindingView, ...] | None
    codex: CodexState | None
    usage: tuple[UsageView, ...] | None
    git: GitSummaries | None
    metrics: MetricsSample | None
    health: tuple[HealthItem, ...] | None
    versions: Versions | None
    commands: tuple[CommandOutcome, ...] | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("as_of", "cursors", "parts", *PARTS)

    def __post_init__(self) -> None:
        check_time(self.as_of, "snapshot.as_of")
        if not isinstance(self.cursors, SnapshotCursors):
            raise ValueError("snapshot.cursors must be SnapshotCursors")
        if not isinstance(self.parts, Mapping) or set(self.parts) != set(PARTS):
            raise ValueError("snapshot.parts lists every part")
        for name in PARTS:
            status = self.parts[name]
            if not isinstance(status, PartStatus):
                raise ValueError(f"snapshot.parts.{name} must be a PartStatus")
            if (getattr(self, name) is None) != (status.state is PartState.UNAVAILABLE):
                raise ValueError(f"snapshot.{name} is given exactly while available")
        if self.cursors.codex is None and self.parts["codex"].state is PartState.AVAILABLE:
            raise ValueError("an available codex part has its cursor")
        self._check_values()

    def _check_values(self) -> None:
        singles: dict[str, type] = {
            "selection": SelectionView,
            "codex": CodexState,
            "git": GitSummaries,
            "metrics": MetricsSample,
            "versions": Versions,
        }
        for name, kind in singles.items():
            value = getattr(self, name)
            if value is not None and not isinstance(value, kind):
                raise ValueError(f"snapshot.{name} must be a {kind.__name__}")
        if self.terminals is not None:
            _check_items(self.terminals, TerminalState, "snapshot.terminals")
            _check_unique([item.terminal_id for item in self.terminals], "snapshot.terminals")
        if self.bindings is not None:
            _check_items(self.bindings, TaskBindingView, "snapshot.bindings")
            _check_unique([item.task_id for item in self.bindings], "snapshot.bindings")
        if self.usage is not None:
            _check_items(self.usage, UsageView, "snapshot.usage")
            _check_unique([item.provider for item in self.usage], "snapshot.usage")
        if self.health is not None:
            _check_items(self.health, HealthItem, "snapshot.health")
            _check_unique([item.component for item in self.health], "snapshot.health")
            if any(item.component is HealthComponent.APP_HOST for item in self.health):
                raise ValueError("the host never sends the app's own health entry")
        if self.commands is not None:
            _check_items(self.commands, CommandOutcome, "snapshot.commands")
            _check_unique([item.request_id for item in self.commands], "snapshot.commands")
            finals = sum(1 for item in self.commands if item.state in FINAL_STATES)
            if finals > RECENT_FINAL_COMMANDS:
                raise ValueError(
                    f"snapshot.commands lists at most {RECENT_FINAL_COMMANDS} final commands"
                )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""

        def listed(items: tuple[Any, ...] | None) -> list[dict[str, Any]] | None:
            return None if items is None else [item.to_dict() for item in items]

        def single(value: Any) -> dict[str, Any] | None:
            return None if value is None else value.to_dict()

        return {
            "as_of": format_time(self.as_of),
            "cursors": self.cursors.to_dict(),
            "parts": {name: self.parts[name].to_dict() for name in PARTS},
            "selection": single(self.selection),
            "terminals": listed(self.terminals),
            "bindings": listed(self.bindings),
            "codex": single(self.codex),
            "usage": listed(self.usage),
            "git": single(self.git),
            "metrics": single(self.metrics),
            "health": listed(self.health),
            "versions": single(self.versions),
            "commands": listed(self.commands),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14), unknown
        parts included."""
        what = "snapshot"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        parts = read_object(document, "parts", what)
        require_keys(parts, PARTS, f"{what}.parts")
        selection = read_optional_object(document, "selection", what)
        codex = read_optional_object(document, "codex", what)
        git = read_optional_object(document, "git", what)
        metrics = read_optional_object(document, "metrics", what)
        versions = read_optional_object(document, "versions", what)
        return cls(
            as_of=read_time(document, "as_of", what),
            cursors=SnapshotCursors.from_dict(read_object(document, "cursors", what)),
            parts={
                name: PartStatus.from_dict(parts[name], f"{what}.parts.{name}") for name in PARTS
            },
            selection=None if selection is None else SelectionView.from_dict(selection),
            terminals=_optional_list(document, "terminals", what, TerminalState.from_dict),
            bindings=_optional_list(document, "bindings", what, TaskBindingView.from_dict),
            codex=None if codex is None else CodexState.from_dict(codex),
            usage=_optional_list(document, "usage", what, UsageView.from_dict),
            git=None if git is None else GitSummaries.from_dict(git),
            metrics=None if metrics is None else MetricsSample.from_dict(metrics),
            health=_optional_list(document, "health", what, HealthItem.from_dict),
            versions=None if versions is None else Versions.from_dict(versions),
            commands=_optional_list(document, "commands", what, CommandOutcome.from_dict),
        )
