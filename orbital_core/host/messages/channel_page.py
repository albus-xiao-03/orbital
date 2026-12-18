"""``GET /m1/channels/<channel>``: one page of the ``status``, ``events`` or ``codex`` channel,
followed by cursor (plan R3 9.1, 9.2)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.task_event import TaskEvent
from orbital_core.bridges.models.utils import (
    read_bool,
    read_enum,
    read_list,
    read_optional_object,
    read_optional_str,
    read_str,
    require_keys,
    require_object,
)
from orbital_core.host.messages.codex_item import CodexItem
from orbital_core.host.messages.command_outcome import CommandOutcome
from orbital_core.host.messages.health_item import HealthComponent, HealthItem
from orbital_core.host.messages.hello import Versions
from orbital_core.host.messages.metrics_sample import MetricsSample
from orbital_core.host.messages.selection_view import SelectionView
from orbital_core.host.messages.task_binding_view import TaskBindingView
from orbital_core.host.messages.terminal_state import TerminalState
from orbital_core.host.messages.usage_view import UsageView

MAX_ITEMS = 500
"""A page stops at this many items, with ``more`` true."""

MAX_BYTES = 256 * 1024
"""A page stops before its body passes this size, with ``more`` true, but it always carries the
first item waiting, however large."""

_CURSOR = re.compile(r"[A-Za-z0-9_-]+")


class Channel(StrEnum):
    """The three channels: whole-state updates, R2's task events, and the Codex view."""

    STATUS = "status"
    EVENTS = "events"
    CODEX = "codex"


class StatusKind(StrEnum):
    """What a ``status`` item carries; each kind updates its part of the snapshot."""

    SELECTION = "selection"
    BINDING = "binding"
    TERMINAL = "terminal"
    HEALTH = "health"
    METRICS = "metrics"
    USAGE = "usage"
    VERSIONS = "versions"
    COMMAND = "command"


StatusValue = (
    SelectionView
    | TaskBindingView
    | TerminalState
    | HealthItem
    | MetricsSample
    | UsageView
    | Versions
    | CommandOutcome
)

STATUS_TYPES: dict[StatusKind, type[StatusValue]] = {
    StatusKind.SELECTION: SelectionView,
    StatusKind.BINDING: TaskBindingView,
    StatusKind.TERMINAL: TerminalState,
    StatusKind.HEALTH: HealthItem,
    StatusKind.METRICS: MetricsSample,
    StatusKind.USAGE: UsageView,
    StatusKind.VERSIONS: Versions,
    StatusKind.COMMAND: CommandOutcome,
}
"""Each kind's value type."""

SINGLE_KINDS = frozenset({StatusKind.SELECTION, StatusKind.METRICS, StatusKind.VERSIONS})
"""The kinds of a single object, whose items have no id."""


def status_id(value: StatusValue) -> str | None:
    """The id a status item names *value* by: a task, terminal or request id, a health
    component, a provider, or ``None`` for a single object."""
    if isinstance(value, TaskBindingView):
        return value.task_id
    if isinstance(value, TerminalState):
        return value.terminal_id
    if isinstance(value, HealthItem):
        return value.component.value
    if isinstance(value, UsageView):
        return value.provider.value
    if isinstance(value, CommandOutcome):
        return value.request_id
    return None


def check_cursor(value: object, what: str) -> None:
    """Raise ``ValueError`` unless *value* is a cursor: unpadded base64url, safe in a query."""
    if not isinstance(value, str) or not _CURSOR.fullmatch(value):
        raise ValueError(f"{what} must be an unpadded base64url cursor")


@dataclass(frozen=True, slots=True)
class StatusItem:
    """A ``status`` item: the whole current object of its kind, never a delta, or ``None``
    once the object is gone. ``id`` names the object, ``None`` for a single object."""

    kind: StatusKind
    id: str | None
    value: StatusValue | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("kind", "id", "value")

    def __post_init__(self) -> None:
        if not isinstance(self.kind, StatusKind):
            raise ValueError("status_item.kind must be a StatusKind")
        if (self.id is None) != (self.kind in SINGLE_KINDS):
            raise ValueError("status_item.id names every object but a single one")
        if self.id is not None and (not isinstance(self.id, str) or not self.id):
            raise ValueError("status_item.id must be a non-empty string")
        if self.kind is StatusKind.HEALTH and self.id == HealthComponent.APP_HOST.value:
            raise ValueError("the host never sends the app's own health entry")
        if self.value is not None:
            expected = STATUS_TYPES[self.kind]
            if not isinstance(self.value, expected):
                raise ValueError(f"a {self.kind} item's value is a {expected.__name__}")
            if status_id(self.value) != self.id:
                raise ValueError("status_item.id must be its value's id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "kind": self.kind.value,
            "id": self.id,
            "value": None if self.value is None else self.value.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "status_item"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        kind = read_enum(document, "kind", StatusKind, what)
        item = read_optional_object(document, "value", what)
        return cls(
            kind=kind,
            id=read_optional_str(document, "id", what),
            value=None if item is None else STATUS_TYPES[kind].from_dict(item),
        )


ChannelItem = StatusItem | TaskEvent | CodexItem

ITEM_TYPES: dict[Channel, type[ChannelItem]] = {
    Channel.STATUS: StatusItem,
    Channel.EVENTS: TaskEvent,
    Channel.CODEX: CodexItem,
}
"""Each channel's item type: events are R2's envelope as served (R2 section 6.1)."""


@dataclass(frozen=True, slots=True)
class ChannelPage:
    """A page of one channel.

    ``cursor`` echoes the request's (``None`` without one: the page then starts at the oldest
    item still retained) and ``next_cursor`` continues after the last item. Cursors are
    opaque, carry the host instance, and travel in a query unescaped. ``gap`` says items
    were lost since the cursor (a host restart, an expired or foreign cursor, a source's own
    gap): the items start at the oldest retained, and the app reloads the snapshot. ``more``
    says the page stopped at its item or size limit with more items ready.
    """

    channel: Channel
    cursor: str | None
    next_cursor: str
    gap: bool
    items: tuple[ChannelItem, ...]
    more: bool

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "channel",
        "cursor",
        "next_cursor",
        "gap",
        "items",
        "more",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.channel, Channel):
            raise ValueError("page.channel must be a Channel")
        if self.cursor is not None:
            check_cursor(self.cursor, "page.cursor")
        check_cursor(self.next_cursor, "page.next_cursor")
        if not isinstance(self.gap, bool) or not isinstance(self.more, bool):
            raise ValueError("page.gap and page.more must be booleans")
        expected = ITEM_TYPES[self.channel]
        if not isinstance(self.items, tuple) or not all(
            isinstance(item, expected) for item in self.items
        ):
            raise ValueError(f"the {self.channel} channel's items are {expected.__name__}")
        if len(self.items) > MAX_ITEMS:
            raise ValueError(f"a page holds at most {MAX_ITEMS} items")
        if self.channel is Channel.CODEX:
            codex = [item for item in self.items if isinstance(item, CodexItem)]
            if any(later.seq <= earlier.seq for earlier, later in pairwise(codex)):
                raise ValueError("the codex channel's items come in seq order, each once")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "channel": self.channel.value,
            "cursor": self.cursor,
            "next_cursor": self.next_cursor,
            "gap": self.gap,
            "items": [item.to_dict() for item in self.items],
            "more": self.more,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14); an event
        is parsed as R2 serves it, exact keys."""
        what = "page"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        channel = read_enum(document, "channel", Channel, what)
        parse = ITEM_TYPES[channel].from_dict
        return cls(
            channel=channel,
            cursor=read_optional_str(document, "cursor", what),
            next_cursor=read_str(document, "next_cursor", what),
            gap=read_bool(document, "gap", what),
            items=tuple(parse(item) for item in read_list(document, "items", what)),
            more=read_bool(document, "more", what),
        )
