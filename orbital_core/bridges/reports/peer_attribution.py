"""Speaker attribution on the worker socket (R2 section 6.4): which dispatch, if any, a
connecting process speaks for.

An anchor is a command process the exec service started for a dispatch, keyed
``(boot_id, pid, start_time)`` as the ``anchors`` table is. It is registered in memory as
soon as the runner has started the process, then persisted. Live attribution uses memory;
the table serves audit. An anchor stays valid while its process lives, since a reused pid
has another start time.

Attribution has two halves:

* :func:`peer_credentials` and :meth:`PeerAttribution.ancestry` run on the accepting
  thread, right after ``accept()``. The first reads the kernel's ``SO_PEERCRED`` (the
  connecting process's pid, uid and gid at ``connect()``); the second records the
  speaker's chain of processes from that pid, each with its start time, while that tree
  still exists. It follows parent pids up to the executor, pid 1, a vanished process, or
  :data:`MAX_ANCESTRY` steps.
* :meth:`PeerAttribution.attribute` matches the chain against the anchors: the nearest
  anchored process names the dispatch.

A command can connect before its anchor is registered, because the runner starts the
program right after its READY line with no go signal. The exec service therefore takes a
pending start before each start, and gives it back at registration or when the start
fails. A chain that ends at an unregistered direct child of the executor, while starts are
pending, waits up to :data:`START_WAIT_SECONDS` for registration, on the request's thread.

An orphan of a finished command is re-parented to the executor, its child subreaper, and
reaches it without passing an anchor: never recorded as started, it has no anchor.

The ``/proc`` readers are passed in, so ``reports`` imports nothing from ``executor`` or
``server`` (section 9).
"""

from __future__ import annotations

import logging
import socket
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from orbital_core.bridges.models.utils import format_time, utc_now
from orbital_core.bridges.reports.report_outbox import ReportStore, ReportStoreError

LOG = logging.getLogger(__name__)

START_WAIT_SECONDS = 2.0
"""How long a speaker waits for a pending start to register its anchor."""

MAX_ANCESTRY = 64
"""The most parent steps followed from a speaker."""

_UCRED = struct.Struct("=iII")
"""Linux's ``struct ucred``: ``pid_t pid``, ``uid_t uid``, ``gid_t gid``."""


@dataclass(frozen=True, slots=True)
class PeerCredentials:
    """A Unix-socket peer as the kernel recorded it at ``connect()``."""

    pid: int
    uid: int
    gid: int


def peer_credentials(connection: socket.socket) -> PeerCredentials | None:
    """The connection's ``SO_PEERCRED``, or ``None`` when there is none to trust: the
    platform has no such option, the read fails, or the pid is 0 (a peer in a pid
    namespace this process cannot see, whose ancestry cannot be followed)."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        return None
    try:
        raw = connection.getsockopt(socket.SOL_SOCKET, option, _UCRED.size)
    except OSError:
        return None
    if len(raw) != _UCRED.size:
        return None
    pid, uid, gid = _UCRED.unpack(raw)
    if pid <= 0:
        return None
    return PeerCredentials(pid, uid, gid)


@dataclass(frozen=True, slots=True)
class Anchor:
    """A command process started for a dispatch; ``start_time`` is in clock ticks since
    boot (``/proc/<pid>/stat`` field 22)."""

    boot_id: str
    pid: int
    start_time: int
    task_id: str
    dispatch_id: str
    tool_id: str | None
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class Ancestry:
    """A speaker's processes at ``accept()``, ``(pid, start_time)`` from the speaker up.
    ``reaches_executor``: the last one is a direct child of the executor."""

    chain: tuple[tuple[int, int], ...]
    reaches_executor: bool


class PendingStart:
    """A start the exec service is about to make: give it back to
    :meth:`PeerAttribution.register` or :meth:`PeerAttribution.release`."""

    __slots__ = ()


class PeerAttribution:
    """The anchors of this executor process, and attribution against them. Thread-safe."""

    def __init__(
        self,
        store: ReportStore,
        *,
        boot_id: str,
        executor_pid: int,
        parent_of: Callable[[int], int | None],
        start_of: Callable[[int], int | None],
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        start_wait: float = START_WAIT_SECONDS,
    ) -> None:
        self._store = store
        self._boot_id = boot_id
        self._executor_pid = executor_pid
        self._parent_of = parent_of
        self._start_of = start_of
        self._now = now
        self._monotonic = monotonic
        self._start_wait = start_wait
        self._lock = threading.Condition()
        self._anchors: dict[tuple[int, int], Anchor] = {}
        self._pending: set[PendingStart] = set()

    # --- the exec service's side --------------------------------------------------------

    def pending_start(self) -> PendingStart:
        """Before a command starts: a speaker that reaches the executor waits for it."""
        ticket = PendingStart()
        with self._lock:
            self._pending.add(ticket)
        return ticket

    def release(self, ticket: PendingStart) -> None:
        """The start failed: nothing will register."""
        with self._lock:
            self._pending.discard(ticket)
            self._lock.notify_all()

    def register(
        self,
        ticket: PendingStart,
        *,
        pid: int,
        start_time: int,
        task_id: str,
        dispatch_id: str,
        tool_id: str | None,
    ) -> Anchor:
        """The command has started: anchor it in memory at once, then persist it. Call it
        outside any transaction of the executor's registry, which would hold the write
        lock this needs. A failed write is logged; attribution does not depend on it."""
        anchor = Anchor(self._boot_id, pid, start_time, task_id, dispatch_id, tool_id, self._now())
        with self._lock:
            self._anchors[(pid, start_time)] = anchor
            self._pending.discard(ticket)
            self._lock.notify_all()
        try:
            with self._store.transaction():
                self._store.execute(
                    "INSERT OR IGNORE INTO anchors (boot_id, pid, start_time, task_id, "
                    "dispatch_id, tool_id, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        anchor.boot_id,
                        pid,
                        start_time,
                        task_id,
                        dispatch_id,
                        tool_id,
                        format_time(anchor.recorded_at),
                    ),
                )
        except ReportStoreError as exc:
            LOG.warning(
                "the anchor of pid %d for dispatch %s could not be recorded (%s)",
                pid,
                dispatch_id,
                exc,
            )
        return anchor

    def forget_dispatch(self, dispatch_id: str) -> None:
        """The dispatch's tools are closed: its anchors no longer attribute anyone."""
        with self._lock:
            for key in [k for k, a in self._anchors.items() if a.dispatch_id == dispatch_id]:
                del self._anchors[key]

    # --- the worker socket's side -------------------------------------------------------

    def ancestry(self, pid: int) -> Ancestry:
        """The speaker's chain, read from ``/proc`` now; cheap enough for the accepting
        thread. Each start time is read again after the parent, so a process that ended
        meanwhile, its pid perhaps reused, ends the chain instead of misleading it."""
        chain: list[tuple[int, int]] = []
        current = pid
        for _ in range(MAX_ANCESTRY):
            if current <= 1 or current == self._executor_pid:
                break
            start = self._start_of(current)
            if start is None:
                break
            parent = self._parent_of(current)
            if parent is None or self._start_of(current) != start:
                break
            chain.append((current, start))
            if parent == self._executor_pid:
                return Ancestry(tuple(chain), reaches_executor=True)
            current = parent
        return Ancestry(tuple(chain), reaches_executor=False)

    def attribute(self, ancestry: Ancestry) -> Anchor | None:
        """The anchor nearest the speaker, or ``None``. A chain that reaches the executor
        without an anchor waits while starts are pending, up to the start wait."""
        deadline: float | None = None
        with self._lock:
            while True:
                for key in ancestry.chain:
                    anchor = self._anchors.get(key)
                    if anchor is not None:
                        return anchor
                if not ancestry.reaches_executor or not self._pending:
                    return None
                now = self._monotonic()
                if deadline is None:
                    deadline = now + self._start_wait
                remaining = deadline - now
                if remaining <= 0:
                    return None
                self._lock.wait(remaining)
