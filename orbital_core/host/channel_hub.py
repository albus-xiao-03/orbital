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
deadlines of open tasks), versions and commands are available. Phase 2 adds the ``terminal``
section and the snapshot's terminals when the hub's sources also give the terminals
(:class:`TerminalSources`): per agent, the live terminal and the last ended one, Claude's from
the launcher's view (:func:`claude_terminals`) and Codex's from the relay's
(:func:`codex_terminals`). Terminal items are removable, as bindings are, so a terminal that
leaves the source is removed with a ``None`` item. What decides whether a terminal changed
leaves out its offsets, so its output never floods the ring; the snapshot carries the offsets
of its own pass. Every other part, and the terminals without that source, is unavailable with
``not_offered`` until the phase that builds it. A part whose section was never computed is
unavailable with the reason of its last failure: ``storage_unavailable``, or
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
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Protocol, cast, runtime_checkable

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.task_event import TaskEvent
from orbital_core.bridges.models.task_record import TaskRecord
from orbital_core.bridges.models.utils import check_uuid, utc_now
from orbital_core.bridges.utils import encode_json
from orbital_core.host.authority_store import AuthorityStore, StorageUnavailableError, TurnRow
from orbital_core.host.codex_link import LaunchState, RelayTerminal, RelayTerminals
from orbital_core.host.command_ledger import CommandLedger
from orbital_core.host.event_log import _stored_event, settle_reason
from orbital_core.host.launcher_link import LauncherTerminal, LauncherTerminals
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
from orbital_core.host.messages.command_request import CommandName
from orbital_core.host.messages.hello import Agent, Versions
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
from orbital_core.host.messages.terminal_state import (
    Offers,
    TerminalRole,
    TerminalState,
    TerminalStatus,
    Writer,
)
from orbital_core.host.messages.terminal_state import WriterOwner as ShownOwner
from orbital_core.host.turn_evidence import LIVE
from orbital_core.terminals.terminal_status import RunState
from orbital_core.terminals.writer_state import WriterOwner, WriterState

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

START_FAILED: Final = "start_failed"
"""A Claude terminal's reason, its status ``unavailable``, when its start failed."""

STOPPED: Final = "stopped"
"""A Codex terminal's reason once the relay ended its launch."""

PROBE_WRITER: Final = "probe"
"""The relay's writer while the probe holds the Codex terminal's handoff."""

OFFSETS_KEPT: Final = 16
"""How many terminals :class:`TerminalOffsets` keeps the offsets of, those noted most recently
(each agent shows two)."""

_CURSOR_KEYS = frozenset({"channel", "instance", "position"})
_SECTIONS = (StatusKind.SELECTION, StatusKind.BINDING, StatusKind.VERSIONS, StatusKind.COMMAND)
_TERMINAL_SECTIONS = (
    StatusKind.SELECTION,
    StatusKind.TERMINAL,
    StatusKind.BINDING,
    StatusKind.VERSIONS,
    StatusKind.COMMAND,
)
_PART_KINDS = {
    "selection": StatusKind.SELECTION,
    "terminals": StatusKind.TERMINAL,
    "bindings": StatusKind.BINDING,
    "versions": StatusKind.VERSIONS,
    "commands": StatusKind.COMMAND,
}
# The parts that are tuples of objects; each other part is one object.
_LISTS = frozenset({StatusKind.TERMINAL, StatusKind.BINDING, StatusKind.COMMAND})
# The sections whose objects are removed with a ``None`` item once their source drops them.
_REMOVABLE = frozenset({StatusKind.TERMINAL, StatusKind.BINDING})
_OFFSET_KEYS = ("earliest_offset", "next_offset")
_LIVE_TURNS: Final = frozenset(state.value for state in LIVE)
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


@runtime_checkable
class TerminalSources(HubSources, Protocol):
    """Sources that also give the terminals: with them the hub serves the ``terminal`` section
    and the snapshot's terminals (plan R3 sections 6.1 and 9.2)."""

    def terminals(self) -> tuple[TerminalState, ...]:
        """Each agent's live terminal and its last ended one, as the host shows them now
        (:func:`claude_terminals` and :func:`codex_terminals`)."""
        ...


class _LinkState(Protocol):
    """What :func:`link_lost` reads of a component link."""

    @property
    def up(self) -> bool: ...

    @property
    def facts(self) -> object: ...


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


class TerminalOffsets:
    """The highest output offsets the host has seen for each terminal, from the output and
    screen reads it forwards. The launcher's terminal facts carry no offsets, so Claude's
    terminals take theirs from here. Each offset only moves forward, so it is never ahead of
    the terminal's owner, and only the :data:`OFFSETS_KEPT` terminals noted most recently are
    kept. Safe from any thread."""

    def __init__(self, kept: int = OFFSETS_KEPT) -> None:
        if isinstance(kept, bool) or not isinstance(kept, int) or kept < 1:
            raise ValueError("kept must be a positive integer")
        self._kept = kept
        self._lock = threading.Lock()
        # Each terminal's earliest and next offsets, the terminal noted least recently first.
        self._offsets: dict[str, tuple[int, int]] = {}

    def note(self, terminal_id: str, *, next_offset: int, earliest_offset: int = 0) -> None:
        """Move *terminal_id*'s offsets forward to these, each only forward: a chunk's
        ``earliest_offset`` and ``next_offset``, or a screen's offset as *next_offset*.
        ``ValueError`` for an id that is not a canonical UUID, an offset below 0, or an
        earliest offset after the next one."""
        check_uuid(terminal_id, "terminal_id")
        for name, value in (("earliest_offset", earliest_offset), ("next_offset", next_offset)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be an integer of at least 0")
        if earliest_offset > next_offset:
            raise ValueError("earliest_offset must not be after next_offset")
        with self._lock:
            earliest, last = self._offsets.pop(terminal_id, (0, 0))
            self._offsets[terminal_id] = (max(earliest, earliest_offset), max(last, next_offset))
            while len(self._offsets) > self._kept:
                del self._offsets[next(iter(self._offsets))]

    def offsets(self, terminal_id: str) -> tuple[int, int]:
        """*terminal_id*'s earliest and next offsets as noted; 0 and 0 before any note."""
        with self._lock:
            return self._offsets.get(terminal_id, (0, 0))


def link_lost(link: _LinkState) -> bool:
    """Whether the host has lost its link to a terminal's owner: the link is down (no answer
    for 10 s, a failed exchange, an integrity failure) or has had no hello."""
    return not link.up or link.facts is None


def claude_terminals(
    view: LauncherTerminals | None,
    *,
    lost: bool,
    selection: SelectionView,
    turns_of: Callable[[str], Sequence[TurnRow]],
    offsets: TerminalOffsets,
) -> tuple[TerminalState, ...]:
    """Claude's terminals as the host shows them (plan R3 sections 6.1 and 6.2): the
    launcher view's live terminal, then its last ended one; none before the view's first read.

    Each is labelled ``Claude PTY`` and the first eight characters of its id, speaks for its
    session under the open engagement's execution mode (``None`` without an engagement), and
    is ``selected`` while its run is not over and its session is the selected one. Its status
    follows its run: ``starting``; while it runs, ``off_selection`` when it speaks for another
    session than the selected one, else ``turn_running`` while a turn is live on it, else
    ``not_ready``, as nothing establishes readiness yet; ``ended`` once its process exited,
    with the launcher's reason when the launcher ended it; ``unavailable``, with reason
    ``start_failed``, when its start failed. *turns_of* gives a terminal's most recent turns,
    the most recently opened first; while it runs, the newest live one that names a task gives
    its ``task_id``. While the link is lost (*lost*) each terminal keeps its last state, with
    status ``connection_lost`` and reason ``launcher_unreachable``. Its offsets are those the
    host's forwarded reads saw (*offsets*), as the launcher's facts carry none.

    The current terminal (the live one, else the last ended one) carries the offers:
    ``terminal.input`` and ``terminal.resize`` while it runs (so it has the process its fence
    names) and its writer is ``human``; ``terminal.restart`` in interactive mode;
    ``engagement.set_mode`` while an engagement is open. An ended terminal beside a live one
    offers nothing.
    """
    if view is None:
        return ()
    engagement = selection.engagement
    mode = None if engagement is None else engagement.execution_mode
    pointer = selection.selection
    selected = None if pointer is None else pointer.claude_session_id
    current = view.live if view.live is not None else view.last_ended
    return tuple(
        _claude_state(
            terminal,
            current=terminal is current,
            lost=lost,
            selected=selected,
            mode=mode,
            turns_of=turns_of,
            offsets=offsets,
        )
        for terminal in (view.live, view.last_ended)
        if terminal is not None
    )


def _claude_state(
    terminal: LauncherTerminal,
    *,
    current: bool,
    lost: bool,
    selected: str | None,
    mode: ExecutionMode | None,
    turns_of: Callable[[str], Sequence[TurnRow]],
    offsets: TerminalOffsets,
) -> TerminalState:
    """One Claude terminal's state (see :func:`claude_terminals`)."""
    run = terminal.run
    running = run.state is RunState.RUNNING
    live = (
        [turn for turn in turns_of(terminal.terminal_id) if turn.state in _LIVE_TURNS]
        if running
        else []
    )
    status: TerminalStatus
    reason: str | None = None
    if lost:
        status, reason = TerminalStatus.CONNECTION_LOST, ErrorCode.LAUNCHER_UNREACHABLE.value
    elif run.state is RunState.STARTING:
        status = TerminalStatus.STARTING
    elif running:
        if terminal.claude_session_id != selected:
            status = TerminalStatus.OFF_SELECTION
        elif live:
            status = TerminalStatus.TURN_RUNNING
        else:
            status = TerminalStatus.NOT_READY
    elif run.state is RunState.START_FAILED:
        status, reason = TerminalStatus.UNAVAILABLE, START_FAILED
    else:
        status = TerminalStatus.ENDED
        reason = None if run.reason is None else run.reason.value
    commands: list[CommandName] = []
    if current:
        if running and terminal.writer.owner is WriterOwner.HUMAN:
            commands += [CommandName.TERMINAL_INPUT, CommandName.TERMINAL_RESIZE]
        if mode is ExecutionMode.INTERACTIVE:
            commands.append(CommandName.TERMINAL_RESTART)
        if mode is not None:
            commands.append(CommandName.ENGAGEMENT_SET_MODE)
    selected_here = not terminal.over and terminal.claude_session_id == selected
    earliest, next_offset = offsets.offsets(terminal.terminal_id)
    return TerminalState(
        terminal_id=terminal.terminal_id,
        label=f"Claude PTY {terminal.terminal_id[:8]}",
        agent=Agent.CLAUDE,
        sandbox=None,
        process=terminal.process,
        claude_session_id=terminal.claude_session_id,
        codex_thread_id=None,
        writer=_writer(terminal.writer),
        control_generation=None,
        task_id=next((turn.task_id for turn in live if turn.task_id is not None), None),
        mode=mode,
        status=status,
        reason=reason,
        role=TerminalRole.SELECTED if selected_here else TerminalRole.NONE,
        transition_id=None,
        switch_note=None,
        exits=None,
        holding=(),
        release_qualified=None,
        rows=terminal.rows,
        cols=terminal.cols,
        earliest_offset=earliest,
        next_offset=next_offset,
        offers=Offers(tuple(commands), None),
    )


def codex_terminals(view: RelayTerminals | None, *, lost: bool) -> tuple[TerminalState, ...]:
    """The Codex terminal as the host shows it (plan R3 section 6.1): the relay's current
    launch, then, while the current one runs, the one before it; none before the view's
    first read. Each launch is a terminal of its own, labelled ``Codex TUI`` and its number,
    with no process incarnation, session, task or mode; only the current launch runs.

    Its status: ``detached`` for the current launch while the probe holds the handoff;
    ``ready`` while it runs, or ``not_ready`` until the relay is connected to the app-server;
    once it ended, ``no_process`` for the current launch while the relay starts an ended TUI
    again, else ``ended``, with reason ``stopped`` when the relay ended it. While the link is
    lost (*lost*) each launch keeps its last state, with status ``connection_lost`` and reason
    ``relay_unreachable``. Its offsets are the relay's. ``terminal.input`` and
    ``terminal.resize``, which carry no fence, are offered while it runs and its writer is
    ``human``.
    """
    if view is None or not view.terminals:
        return ()
    current = view.terminals[0]
    shown = [current]
    if current.running:
        shown += [launch for launch in view.terminals[1:] if not launch.running]
    return tuple(
        _codex_state(launch, view, current=launch is current, lost=lost) for launch in shown
    )


def _codex_state(
    launch: RelayTerminal, view: RelayTerminals, *, current: bool, lost: bool
) -> TerminalState:
    """One launch's state (see :func:`codex_terminals`)."""
    status: TerminalStatus
    reason: str | None = None
    if lost:
        status, reason = TerminalStatus.CONNECTION_LOST, ErrorCode.RELAY_UNREACHABLE.value
    elif current and view.writer == PROBE_WRITER:
        status = TerminalStatus.DETACHED
    elif launch.running:
        status = TerminalStatus.READY if view.app_server_connected else TerminalStatus.NOT_READY
    else:
        status = TerminalStatus.NO_PROCESS if current and view.restarts else TerminalStatus.ENDED
        reason = STOPPED if launch.state is LaunchState.STOPPED else None
    commands: tuple[CommandName, ...] = ()
    if launch.running and launch.writer.owner is WriterOwner.HUMAN:
        commands = (CommandName.TERMINAL_INPUT, CommandName.TERMINAL_RESIZE)
    return TerminalState(
        terminal_id=launch.terminal_id,
        label=f"Codex TUI {launch.launch}",
        agent=Agent.CODEX,
        sandbox=None,
        process=None,
        claude_session_id=None,
        codex_thread_id=None,
        writer=_writer(launch.writer),
        control_generation=None,
        task_id=None,
        mode=None,
        status=status,
        reason=reason,
        role=TerminalRole.NONE,
        transition_id=None,
        switch_note=None,
        exits=None,
        holding=(),
        release_qualified=None,
        rows=launch.rows,
        cols=launch.cols,
        earliest_offset=launch.earliest_offset,
        next_offset=launch.next_offset,
        offers=Offers(commands, None),
    )


def _writer(state: WriterState) -> Writer:
    """A writer record as the host publishes it, from its owner's."""
    return Writer(ShownOwner(state.owner.value), state.generation, state.label, state.since)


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
        self._sections = _TERMINAL_SECTIONS if isinstance(sources, TerminalSources) else _SECTIONS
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
            values[name] = objects if kind in _LISTS else objects[0]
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
            terminals=values.get("terminals"),
            bindings=values.get("bindings"),
            codex=None,
            usage=None,
            git=None,
            metrics=None,
            health=None,
            versions=values.get("versions"),
            commands=values.get("commands"),
        )

    def terminal(self, terminal_id: str) -> TerminalState | None:
        """The terminal *terminal_id* as the hub last published it, with the offsets of that
        pass, or ``None`` when the hub holds no such terminal: the status a terminal read
        answers with (plan R3 section 9.2)."""
        with self._condition:
            found = self._published.get((StatusKind.TERMINAL, terminal_id))
        value = None if found is None else found[1]
        return value if isinstance(value, TerminalState) else None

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
        for kind in self._sections:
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
        source raises. A binding or a terminal gone is removed with a ``None`` item, and a
        terminal the source lists twice keeps its first state. A command is published when it
        changed, listed or not (*changed* names those the ledger reported); the hub keeps the
        listed ones, and forgets one that leaves the listing without an item, its final state
        having been published."""
        removable = kind in _REMOVABLE
        extra: list[StatusValue] = []
        if kind is StatusKind.SELECTION:
            listed: list[StatusValue] = [self._sources.selection()]
        elif kind is StatusKind.TERMINAL:
            # Listed only for sources that give the terminals (see __init__).
            listed = _distinct(cast(TerminalSources, self._sources).terminals())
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


def _distinct(terminals: Iterable[TerminalState]) -> list[StatusValue]:
    """*terminals* with each id once, the first state listed kept: the two owners choose
    their ids apart, so a repeat is logged."""
    kept: dict[str, TerminalState] = {}
    for terminal in terminals:
        if terminal.terminal_id in kept:
            LOG.warning(
                "the terminals source lists %s twice; its first state is kept",
                terminal.terminal_id,
            )
            continue
        kept[terminal.terminal_id] = terminal
    return list(kept.values())


def _digest(value: StatusValue) -> str:
    """What decides whether an object changed: its wire form, without the selection's
    ``as_of``, the time it was read, which is new at every read, or a terminal's offsets,
    which move with its output (the snapshot carries them)."""
    document = value.to_dict()
    if isinstance(value, SelectionView):
        document.pop("as_of", None)
    elif isinstance(value, TerminalState):
        for key in _OFFSET_KEYS:
            document.pop(key, None)
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()
