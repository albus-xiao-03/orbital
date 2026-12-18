"""The monitor's channels and snapshot (plan R3 sections 9.1 and 9.2).

The ``status`` channel carries whole objects, never deltas: the selection, each open task's
binding, the versions and each command, as ``{kind, id, value}`` items, ``value`` ``None`` once
an object is gone (a task's binding when it settles: its outcome travels as R2's
``task_settled`` event). One thread, ``orbital-host-hub``, recomputes every section each
second, and at once after a command ledger change, and appends an item to a ring of
:data:`STATUS_RING` items for each object whose content changed. The ``events`` channel is
every task's events in the store's ``ingest_seq`` order, read from the store, never copied;
R2's per-task reads stay as they are.

A cursor is unpadded base64url JSON ``{channel, instance, position}``: opaque to the app, safe
in a query, and bound to the host instance, so a host restart is a gap by construction. A read
without a cursor starts at the oldest item still retained. ``gap`` is true, and the page starts
again at the oldest item retained, when the cursor's instance is not this host's, when its
position is older than the ring or past what was ever served, or when events after it were
reclaimed: a hole in ``ingest_seq``, or a sequence allocated past the last event held. The app
then reloads the snapshot. Following from the snapshot's cursors may repeat an item but never
misses one: its status parts are exactly what the hub had published at its status cursor (a
pass runs first), and its events cursor is taken before anything else. A pass publishes each
section whole or not at all: an item reaches the ring together with the digest it stands for,
and a section that fails is skipped alone and tried again by the next pass. A command is
published by id after every change the ledger reports, so a final state is never lost, even
when more commands become final between two passes than the listing holds. A page holds at
most :data:`~orbital_core.host.messages.channel_page.MAX_ITEMS` items and about
:data:`~orbital_core.host.messages.channel_page.MAX_BYTES` encoded (a page always carries the
first item waiting, however large); a read waits up to its ``wait`` for an item, and
:meth:`ChannelHub.stop` ends every wait.

Phase 1 serves the ``status`` and ``events`` channels; the snapshot's selection, bindings (the
deadlines of open tasks), versions and commands are available, and every other part is
unavailable with ``not_offered`` until the phase that builds it. A part whose section was never
computed is unavailable with the reason of its last failure: ``storage_unavailable``, or
``source_failed``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.task_event import TaskEvent
from orbital_core.bridges.models.task_record import TaskRecord
from orbital_core.bridges.models.utils import utc_now
from orbital_core.bridges.utils import encode_json
from orbital_core.host.authority_store import AuthorityStore, StorageUnavailableError
from orbital_core.host.command_ledger import CommandLedger
from orbital_core.host.event_log import _stored_event, settle_reason
from orbital_core.host.messages.channel_page import (
    MAX_BYTES,
    MAX_ITEMS,
    Channel,
    ChannelPage,
    StatusItem,
    StatusKind,
    StatusValue,
    check_cursor,
    status_id,
)
from orbital_core.host.messages.hello import Versions
from orbital_core.host.messages.selection_view import SelectionView
from orbital_core.host.messages.snapshot import (
    NOT_OFFERED,
    PARTS,
    PartState,
    PartStatus,
    Snapshot,
    SnapshotCursors,
)
from orbital_core.host.messages.task_binding_view import TaskBindingView

LOG = logging.getLogger(__name__)

POLL_SECONDS = 1.0
"""How often the hub recomputes the status sections and looks for new events."""

STATUS_RING = 1024
"""How many status items the hub keeps; a cursor older than the ring reads a gap."""

PAGE_MARGIN = 2048
"""The bytes of :data:`MAX_BYTES` kept for the page's own fields and the envelope."""

CHANNELS = (Channel.STATUS, Channel.EVENTS)
"""The channels Phase 1 serves."""

STORAGE_UNAVAILABLE = "storage_unavailable"
"""A part's reason when its section could not be read from the store."""

SOURCE_FAILED = "source_failed"
"""A part's reason when its section failed for any other reason (logged)."""

_CURSOR_KEYS = frozenset({"channel", "instance", "position"})
_SECTIONS = (StatusKind.SELECTION, StatusKind.BINDING, StatusKind.VERSIONS, StatusKind.COMMAND)
_PART_KINDS = {
    "selection": StatusKind.SELECTION,
    "bindings": StatusKind.BINDING,
    "versions": StatusKind.VERSIONS,
    "commands": StatusKind.COMMAND,
}
_Key = tuple[StatusKind, str | None]


class HubSources(Protocol):
    """Where the status sections come from (the host service wires the authority, the
    store and the links in; a unit test its fakes)."""

    def selection(self) -> SelectionView:
        """The engagement and its selection, now."""
        ...

    def bindings(self) -> tuple[TaskBindingView, ...]:
        """Every open task of the open engagement, oldest first."""
        ...

    def versions(self) -> Versions:
        """The versions of the host and of the components it talks to."""
        ...


@dataclass(frozen=True, slots=True)
class Cursor:
    """A channel position on one host instance."""

    channel: Channel
    instance: str
    position: int


def encode_cursor(cursor: Cursor) -> str:
    """The cursor's text: unpadded base64url of its compact JSON."""
    document = {
        "channel": cursor.channel.value,
        "instance": cursor.instance,
        "position": cursor.position,
    }
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(text: str) -> Cursor:
    """Parse a cursor's text; raises ``ValueError`` for anything :func:`encode_cursor` would
    not write."""
    check_cursor(text, "the cursor")
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        document = json.loads(raw.decode("ascii"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise ValueError("the cursor is not one this host wrote") from None
    if not isinstance(document, dict) or set(document) != _CURSOR_KEYS:
        raise ValueError("the cursor is not one this host wrote")
    channel = document["channel"]
    instance = document["instance"]
    position = document["position"]
    if (
        channel not in {item.value for item in Channel}
        or not isinstance(instance, str)
        or not instance
        or not isinstance(position, int)
        or isinstance(position, bool)
        or position < 0
    ):
        raise ValueError("the cursor is not one this host wrote")
    cursor = Cursor(Channel(channel), instance, position)
    if encode_cursor(cursor) != text:
        raise ValueError("the cursor is not one this host wrote")
    return cursor


def binding_view(task: TaskRecord) -> TaskBindingView:
    """An open task as the monitor shows it in Phase 1: its session, selection revision and
    mode, its outcome so far and its deadline with each endpoint's enforcement; the terminal
    binding is Phase 2's and Phase 4's."""
    error = task.error
    return TaskBindingView(
        task_id=task.task_id,
        claude_session_id=task.claude_session_id,
        selection_revision=task.selection_revision,
        execution_mode=task.execution_mode,
        status=task.status,
        error_code=None if error is None else error.code,
        outcome_class=task.outcome_class,
        reason=settle_reason(task),
        deadline_at=task.deadline_at,
        enforcement=dict(task.enforcement),
        deadline_extensions=task.deadline_extensions,
        termination=task.termination,
    )


@dataclass(frozen=True, slots=True)
class _Entry:
    position: int
    item: StatusItem
    size: int


@dataclass(frozen=True, slots=True)
class _Section:
    """One section's share of a pass, staged before anything is published: its items with
    their encoded sizes, the objects it now holds (digest and value, by key), the keys it no
    longer holds, and its objects' order."""

    kind: StatusKind
    items: tuple[tuple[StatusItem, int], ...]
    publish: dict[_Key, tuple[str, StatusValue]]
    forget: tuple[_Key, ...]
    order: tuple[str | None, ...]


class ChannelHub:
    """The channels over the store, the ledger and the hub's sources; see the module's
    text."""

    def __init__(
        self,
        store: AuthorityStore,
        ledger: CommandLedger,
        sources: HubSources,
        *,
        host_instance_id: str,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        poll_seconds: float = POLL_SECONDS,
        ring_size: int = STATUS_RING,
    ) -> None:
        self._store = store
        self._ledger = ledger
        self._sources = sources
        self._instance = host_instance_id
        self._clock = clock
        self._monotonic = monotonic
        self._poll = poll_seconds
        self._condition = threading.Condition()
        # One pass at a time: the hub's thread and the snapshot both run passes.
        self._pass_lock = threading.Lock()
        self._ring: deque[_Entry] = deque(maxlen=ring_size)
        self._head = 0
        # What the ring's items amount to: each object the hub has published, with its digest,
        # and each section's order. Written only by a pass, under the condition.
        self._published: dict[_Key, tuple[str, StatusValue]] = {}
        self._order: dict[StatusKind, tuple[str | None, ...]] = {}
        # Sections never computed yet, with the reason of their last failure.
        self._failures: dict[StatusKind, str] = {}
        # Request ids the ledger reported changed and no pass has published yet.
        self._changed_commands: set[str] = set()
        self._events_head = 0
        self._version = 0
        self._poked = False
        self._stopped = False
        self._thread: threading.Thread | None = None

    @property
    def host_instance_id(self) -> str:
        return self._instance

    # --- lifecycle ------------------------------------------------------------------------

    def start(self) -> None:
        """Compute every section once, so that the first read finds the current state, then
        start the hub's thread."""
        if self._thread is not None:
            raise RuntimeError("the hub has started already")
        self._pass()
        self._thread = threading.Thread(target=self._run, name="orbital-host-hub", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the thread and end every waiting read; later reads do not wait."""
        with self._condition:
            self._stopped = True
            self._condition.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)

    def poke(self, request_ids: Iterable[str] = ()) -> None:
        """Recompute the sections now, publishing the commands *request_ids* names whether or
        not they are still listed (the command ledger's listener)."""
        with self._condition:
            self._changed_commands.update(request_ids)
            self._poked = True
            self._condition.notify_all()

    # --- reads ----------------------------------------------------------------------------

    def read(self, channel: Channel, cursor: str | None, wait: float) -> ChannelPage:
        """A page of *channel* after *cursor*, waiting up to *wait* seconds for an item.
        Raises ``ValueError`` for a malformed cursor or one of another channel, and
        ``KeyError`` for a channel this host does not serve."""
        if channel not in CHANNELS:
            raise KeyError(channel)
        parsed = None if cursor is None else decode_cursor(cursor)
        if parsed is not None and parsed.channel is not channel:
            raise ValueError(f"the cursor belongs to the {parsed.channel} channel")
        deadline = self._monotonic() + max(0.0, wait)
        while True:
            with self._condition:
                version = self._version
            page = self._page(channel, cursor, parsed)
            if page.items or page.gap:
                return page
            with self._condition:
                remaining = deadline - self._monotonic()
                if remaining <= 0 or self._stopped:
                    return page
                if self._version == version:
                    self._condition.wait(remaining)

    def snapshot(self) -> Snapshot:
        """Every part this phase builds. The events cursor is taken first; then a pass runs,
        and the status cursor and the status parts are read together, so the parts are
        exactly what the hub had published at that cursor. A store failure while the events
        cursor is read fails the snapshot (``StorageUnavailableError``)."""
        events = encode_cursor(
            Cursor(Channel.EVENTS, self._instance, self._store.last_ingest_seq())
        )
        with self._pass_lock:
            self._pass_locked()
            with self._condition:
                head = self._head
                published = dict(self._published)
                order = dict(self._order)
                failures = dict(self._failures)
        status = encode_cursor(Cursor(Channel.STATUS, self._instance, head))
        values: dict[str, Any] = {}
        for name, kind in _PART_KINDS.items():
            if kind not in order:
                continue
            objects = tuple(published[(kind, key)][1] for key in order[kind])
            values[name] = (
                objects if kind in {StatusKind.BINDING, StatusKind.COMMAND} else (objects[0])
            )
        parts = {
            name: (
                PartStatus(PartState.AVAILABLE, None)
                if name in values
                else PartStatus(
                    PartState.UNAVAILABLE,
                    failures.get(_PART_KINDS[name], NOT_OFFERED)
                    if name in _PART_KINDS
                    else NOT_OFFERED,
                )
            )
            for name in PARTS
        }
        return Snapshot(
            as_of=self._clock(),
            cursors=SnapshotCursors(status=status, events=events, codex=None),
            parts=parts,
            selection=values.get("selection"),
            terminals=None,
            bindings=values.get("bindings"),
            codex=None,
            usage=None,
            git=None,
            metrics=None,
            health=None,
            versions=values.get("versions"),
            commands=values.get("commands"),
        )

    def _page(self, channel: Channel, text: str | None, cursor: Cursor | None) -> ChannelPage:
        foreign = cursor is not None and cursor.instance != self._instance
        position = None if cursor is None or foreign else cursor.position
        if channel is Channel.STATUS:
            return self._status_page(text, position, foreign)
        return self._events_page(text, position, foreign)

    def _status_page(self, text: str | None, position: int | None, foreign: bool) -> ChannelPage:
        with self._condition:
            entries = list(self._ring)
            head = self._head
        oldest = entries[0].position if entries else head + 1
        gap = foreign or (position is not None and not oldest - 1 <= position <= head)
        start = oldest - 1 if position is None or gap else position
        budget = MAX_BYTES - PAGE_MARGIN
        chosen: list[_Entry] = []
        waiting = [entry for entry in entries if entry.position > start]
        for entry in waiting:
            if len(chosen) == MAX_ITEMS or (chosen and entry.size > budget):
                break
            chosen.append(entry)
            budget -= entry.size
        end = chosen[-1].position if chosen else start
        return ChannelPage(
            channel=Channel.STATUS,
            cursor=text,
            next_cursor=encode_cursor(Cursor(Channel.STATUS, self._instance, end)),
            gap=gap,
            items=tuple(entry.item for entry in chosen),
            more=len(chosen) < len(waiting),
        )

    def _events_page(self, text: str | None, position: int | None, foreign: bool) -> ChannelPage:
        store = self._store
        gap = foreign
        with store.reading():
            last = store.last_ingest_seq()
            if position is not None and position > last:
                gap = True
            after = 0 if position is None or gap else position
            rows = store.events_from(after, MAX_ITEMS + 1)
            if position is not None and not gap:
                expected = [after + 1 + index for index in range(len(rows))]
                if [seq for seq, _ in rows] != expected or (not rows and last > after):
                    gap = True
                    after = 0
                    rows = store.events_from(after, MAX_ITEMS + 1)
            replies = store.replies_of(
                [
                    row.event_id
                    for _, row in rows
                    if row.compacted and row.kind == EventKind.REPLY.value
                ]
            )
        budget = MAX_BYTES - PAGE_MARGIN
        chosen: list[tuple[int, TaskEvent]] = []
        for seq, row in rows[:MAX_ITEMS]:
            event = _stored_event(row, replies.get(row.event_id))
            size = len(encode_json(event.to_dict()))
            if chosen and size > budget:
                break
            chosen.append((seq, event))
            budget -= size
        end = chosen[-1][0] if chosen else max(after, last)
        return ChannelPage(
            channel=Channel.EVENTS,
            cursor=text,
            next_cursor=encode_cursor(Cursor(Channel.EVENTS, self._instance, end)),
            gap=gap,
            items=tuple(event for _, event in chosen),
            more=len(chosen) < len(rows),
        )

    # --- the hub's thread -----------------------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._condition:
                if not self._poked and not self._stopped:
                    self._condition.wait(self._poll)
                if self._stopped:
                    return
                self._poked = False
            try:
                self._pass()
            except Exception:  # the hub must outlive one failed pass
                LOG.exception("a pass of the channel hub failed")

    def _pass(self) -> None:
        """Recompute every section and publish what changed (see :meth:`_pass_locked`)."""
        with self._pass_lock:
            self._pass_locked()

    def _pass_locked(self) -> None:
        """Stage each section, then publish every staged section at once: its items reach
        the ring together with the digests they stand for. A section that fails is skipped
        alone, so nothing of it is published, and the next pass tries it again. The waiting
        reads are woken when anything changed (an item, or a new event)."""
        with self._condition:
            changed = frozenset(self._changed_commands)
        staged: list[_Section] = []
        failures: dict[StatusKind, str] = {}
        for kind in _SECTIONS:
            try:
                staged.append(self._section(kind, changed))
            except StorageUnavailableError as exc:
                LOG.info("the hub skips the %s section this pass: %s", kind, exc)
                failures[kind] = STORAGE_UNAVAILABLE
            except Exception:  # one section's failure must not stop the others
                LOG.exception("the hub's %s section failed this pass", kind)
                failures[kind] = SOURCE_FAILED
        try:
            events_head: int | None = self._store.last_ingest_seq()
        except StorageUnavailableError:
            events_head = None
        with self._condition:
            appended = False
            for section in staged:
                for item, size in section.items:
                    self._head += 1
                    self._ring.append(_Entry(self._head, item, size))
                    appended = True
                for key in section.forget:
                    self._published.pop(key, None)
                self._published.update(section.publish)
                self._order[section.kind] = section.order
                self._failures.pop(section.kind, None)
                if section.kind is StatusKind.COMMAND:
                    self._changed_commands -= changed
            for kind, reason in failures.items():
                if kind not in self._order:
                    self._failures[kind] = reason
            moved = events_head is not None and events_head != self._events_head
            if moved and events_head is not None:
                self._events_head = events_head
            if appended or moved:
                self._version += 1
                self._condition.notify_all()

    def _section(self, kind: StatusKind, changed: frozenset[str]) -> _Section:
        """*kind*'s share of a pass, against what the hub has published; raises whatever its
        source raises. A binding gone is removed with a ``None`` item. A command is published
        when it changed, listed or not (*changed* names those the ledger reported); the hub
        keeps the listed ones, and forgets one that leaves the listing without an item, its
        final state having been published."""
        removable = kind is StatusKind.BINDING
        extra: list[StatusValue] = []
        if kind is StatusKind.SELECTION:
            listed: list[StatusValue] = [self._sources.selection()]
        elif kind is StatusKind.BINDING:
            listed = [*self._sources.bindings()]
        elif kind is StatusKind.VERSIONS:
            listed = [self._sources.versions()]
        else:
            listed = [*self._ledger.snapshot_commands()]
            listed_ids = {status_id(value) for value in listed}
            for request_id in sorted(changed - {key for key in listed_ids if key is not None}):
                outcome = self._ledger.outcome(request_id)
                if outcome is not None:
                    extra.append(outcome)
        items: list[tuple[StatusItem, int]] = []
        publish: dict[_Key, tuple[str, StatusValue]] = {}
        order: list[str | None] = []
        for value in [*listed, *extra]:
            key = status_id(value)
            digest = _digest(value)
            known = self._published.get((kind, key))
            if known is None or known[0] != digest:
                item = StatusItem(kind=kind, id=key, value=value)
                items.append((item, len(encode_json(item.to_dict()))))
            if len(order) < len(listed):
                order.append(key)
                publish[(kind, key)] = (digest, value)
        held = set(order)
        forget = tuple(
            entry for entry in self._published if entry[0] is kind and entry[1] not in held
        )
        if removable:
            for _, key in forget:
                item = StatusItem(kind=kind, id=key, value=None)
                items.append((item, len(encode_json(item.to_dict()))))
        return _Section(kind, tuple(items), publish, forget, tuple(order))


def _digest(value: StatusValue) -> str:
    """What decides whether an object changed: its wire form, without the selection's
    ``as_of``, the time it was read, which is new at every read."""
    document = value.to_dict()
    if isinstance(value, SelectionView):
        document.pop("as_of", None)
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()
