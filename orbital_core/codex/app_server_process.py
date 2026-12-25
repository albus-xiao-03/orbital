"""The relay's Codex app-server process (plan R1a 5.2; R3 D6).

``codex app-server --listen ws://127.0.0.1:<port> --ws-auth capability-token
--ws-token-sha256 <digest>``: the capability token exists only in the relay's memory (the
relay is non-dumpable, D18), argv carries only its SHA-256, and the app-server refuses every
upgrade without it (``401``, measured on Codex 0.172.0). So only the relay, and the TUI through
the relay's proxy, reach the app-server that serves thread C.

The child gets an explicit environment without any ORBITAL credential, its own process group,
and ``PR_SET_PDEATHSIG`` so it does not outlive the relay (the relay starts it from a thread
that lives as long as the service, since the signal follows the creating thread).

Its standard output and error go to ``/dev/null``: ORBITAL keeps none of what Codex
writes, whatever its log level, since that may hold thread C's items, a brief included
(plan R2 6.7: a refused brief leaves nothing in any ORBITAL-owned file or log; R1a 8.7:
logs never hold payloads). Codex keeps its conversation in its own home, outside ORBITAL.

The relay also runs the genuine TUI, in a PTY of its own (R3 7.1, D6): ``codex --remote
unix://<state>/tui.sock resume C``, which reaches the app-server only through the relay's proxy.
:class:`RelayTui` starts it, tells the relay each start (so the proxy admits that process, by
pid and start time, and the store records it) and each end, and starts it again with ``resume
C`` whenever it ends: at once when the relay ended it, else after a back-off (1 s,
doubling to 30 s, reset after 60 s up), and never while the proxy's socket is no longer the
one the relay made. Its environment holds no ORBITAL variable, not even the Codex side's:
tools run in the app-server, never in the TUI. Its PTY is 80 columns by 24 rows until a
terminal attaches or the host resizes it, and keeps the last size across detaches and
restarts.

Each start is a terminal of its own (R3 6.1), a :class:`TuiLaunch`: an id the relay's store
and the host name it by, its PTY, a screen model fed every chunk of output under the ring's
lock, so the model has always consumed exactly the ring's bytes, and the model's answers to
the TUI's queries (the cursor position, the device attributes), written back unless a
terminal is attached, since an attached terminal answers them itself. :class:`RelayTui`
keeps the current launch and the one before it, whose output and screen stay readable.

RelayTui is the only way into the TUI's input (R3 6.6). Attach typing, the host's input,
every resize and every answer take one write lock, so a paste from the app never interleaves
with typing and an answer never lands inside a batch. The host's batch is at most 256 KiB,
written in 4 KiB chunks within 5 s, the terminal checked before each chunk: it must still be
the current launch and run. Bytes the PTY does not take are discarded and reported, never
written again. The writer is you from each launch on, and nobody once the probe takes the
handoff (R3 7.3). A resize sets the PTY's window and the screen model's together, within the
model's bounds.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import http.client
import logging
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from orbital_core.bridges.models.utils import format_time, utc_now
from orbital_core.bridges.utils import CODEX_SIDE_VARIABLES, child_environment
from orbital_core.terminals.input_arbiter import (
    INPUT_TOO_LARGE,
    MAX_BATCH,
    NOT_ACCEPTED,
    WRITE_CHUNK,
    WRITE_SECONDS,
)
from orbital_core.terminals.output_ring import DEFAULT_CAPACITY
from orbital_core.terminals.pty_session import PtyProcess, PtySession, PtySessionError
from orbital_core.terminals.screen_model import (
    WINDOW_TOO_LARGE,
    ScreenModel,
    check_window,
    window_fits,
)
from orbital_core.terminals.screen_snapshot import Snapshot, take_snapshot
from orbital_core.terminals.terminal_fence import STALE_FENCE, TARGET_ENDED
from orbital_core.terminals.terminal_replies import TerminalReplies
from orbital_core.terminals.utils import (
    DEFAULT_COLUMNS,
    DEFAULT_ROWS,
    check_window_size,
    new_marker,
    terminal_environment,
)
from orbital_core.terminals.writer_state import LABELS, WriterOwner, WriterState

LOG = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
READY_PATH = "/readyz"
_PR_SET_PDEATHSIG = 1
STOP_GRACE_SECONDS = 5.0
# How a TUI process ended, as the store records it
TUI_EXITED = "exited"
TUI_STOPPED = "stopped"
TUI_RELAY_RESTARTED = "relay_restarted"  # an earlier life of the relay left its end unrecorded
REDRAW_PAUSE_SECONDS = 0.15
"""How long the PTY keeps the other size when the TUI is made to redraw."""
TUI_RUNNING = "running"
"""A launch's state in its facts until its end is recorded (then ``exited`` or ``stopped``)."""


class AppServerError(Exception):
    """The app-server did not start, or is not running."""


def free_loopback_port() -> int:
    """A port on 127.0.0.1 that is free now (the app-server binds it next)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


def _arm_parent_death_signal() -> None:  # pragma: no cover - runs in the child
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)


class AppServerProcess:
    """One app-server process at a time; :meth:`start` again after it exited."""

    def __init__(
        self,
        codex_bin: str,
        *,
        environment: Mapping[str, str] | None = None,
        extra_args: Sequence[str] = (),
    ) -> None:
        self._codex_bin = codex_bin
        self._environment = environment
        self._extra_args = tuple(extra_args)
        self._process: subprocess.Popen[bytes] | None = None
        self._token: str | None = None
        self._url: str | None = None

    @property
    def pid(self) -> int | None:
        return None if self._process is None else self._process.pid

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def url(self) -> str:
        if self._url is None:
            raise AppServerError("the app-server is not started")
        return self._url

    @property
    def token(self) -> str:
        """The capability token; never logged, never written."""
        if self._token is None:
            raise AppServerError("the app-server is not started")
        return self._token

    def start(self, timeout_seconds: float) -> None:
        """Start a fresh app-server with a fresh token and wait until it is ready."""
        self.stop()
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        port = free_loopback_port()
        url = f"ws://{LOOPBACK}:{port}"
        argv = [
            self._codex_bin,
            "app-server",
            *self._extra_args,
            "--listen",
            url,
            "--ws-auth",
            "capability-token",
            "--ws-token-sha256",
            digest,
        ]
        source = os.environ if self._environment is None else self._environment
        environment = child_environment(source, keep=CODEX_SIDE_VARIABLES)
        try:
            self._process = subprocess.Popen(  # noqa: S603 - the configured Codex CLI
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=environment,
                start_new_session=True,
                preexec_fn=_arm_parent_death_signal,
                close_fds=True,
            )
        except OSError as exc:
            raise AppServerError(f"cannot start {self._codex_bin} app-server ({exc})") from None
        self._token = token
        self._url = url
        LOG.info("app-server started (pid %s) on %s", self._process.pid, url)
        self._wait_ready(port, timeout_seconds)

    def _wait_ready(self, port: int, timeout_seconds: float) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if not self.running:
                code = None if self._process is None else self._process.returncode
                self.stop()
                raise AppServerError(
                    f"the app-server exited during start (status {code}); ORBITAL keeps none "
                    f"of its output: run {self._codex_bin} app-server by hand to see why"
                )
            if _ready(port):
                return
            time.sleep(0.1)
        self.stop()
        raise AppServerError(f"the app-server was not ready within {timeout_seconds:g} s")

    def stop(self) -> None:
        """Terminate the app-server's process group, then kill it after a grace period."""
        process, self._process = self._process, None
        self._token = None
        self._url = None
        if process is not None and process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            LOG.info("app-server stopped (pid %s)", process.pid)


def _ready(port: int) -> bool:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=1.0)
    try:
        connection.request("GET", READY_PATH)
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def tui_argv(codex_bin: str, socket_path: Path, codex_thread_id: str) -> list[str]:
    """The genuine TUI on thread C, through the relay's proxy (D6)."""
    return [codex_bin, "--remote", f"unix://{socket_path}", "resume", codex_thread_id]


class TuiObserver(Protocol):
    """What the relay does as its TUI starts and ends: the proxy admits the started process,
    and the store records both (``reason``: ``exited``, or ``stopped`` when the relay ended
    it)."""

    def tui_started(self, facts: PtyProcess) -> None: ...

    def tui_ended(self, facts: PtyProcess, status: int | None, reason: str) -> None: ...


@dataclass(frozen=True, slots=True)
class RestartPolicy:
    """The back-off between a TUI's end and its next start."""

    initial_seconds: float = 1.0
    max_seconds: float = 30.0
    reset_seconds: float = 60.0
    """A TUI up this long restarts after the initial delay again."""


@dataclass(frozen=True, slots=True)
class TuiWrite:
    """What became of one of the host's commands at the TUI's PTY (R3 6.6): the bytes it carried
    and the bytes the PTY took (none for a resize), and why it stopped short, ``None`` when it
    applied whole. ``begun`` is ``False`` for a command refused before its intent was recorded,
    of which nothing was written."""

    total_bytes: int
    accepted_bytes: int
    reason: str | None
    begun: bool

    @property
    def discarded_bytes(self) -> int:
        """The bytes refused or discarded: not written, and never written later."""
        return self.total_bytes - self.accepted_bytes


@dataclass(frozen=True, slots=True)
class TuiScreen:
    """A launch's screen snapshot with the ring's end it reproduces and the window's size, taken
    together under the ring's lock (R3 D10)."""

    snapshot: Snapshot
    offset: int
    rows: int
    cols: int


@dataclass(frozen=True, slots=True)
class SnapshotCounts:
    """The snapshots taken of a launch's screen model, and how many gave up each step to stay
    within the cap: the oldest scrollback rows, then the attributes, then the text (given up
    only with the attributes)."""

    taken: int = 0
    scrollback_trimmed: int = 0
    attributes_dropped: int = 0
    text_dropped: int = 0

    def counted(self, snapshot: Snapshot) -> SnapshotCounts:
        """These counts with *snapshot* added."""
        return SnapshotCounts(
            taken=self.taken + 1,
            scrollback_trimmed=self.scrollback_trimmed + int(snapshot.scrollback_dropped > 0),
            attributes_dropped=self.attributes_dropped + int(snapshot.attributes_dropped),
            text_dropped=self.text_dropped + int(snapshot.text_dropped),
        )

    def to_dict(self) -> dict[str, int]:
        """Wire form."""
        return {
            "taken": self.taken,
            "scrollback_trimmed": self.scrollback_trimmed,
            "attributes_dropped": self.attributes_dropped,
            "text_dropped": self.text_dropped,
        }


class TuiLaunch:
    """One start of the TUI, a terminal of its own (R3 6.1): its id, its PTY session, the screen
    model the session's output feeds and the model's answers to the TUI's queries, its start
    and its end.

    The session's listener feeds the model each chunk under the ring's lock, so the model has
    always consumed exactly the ring's bytes, and offers the model's answers to the launch's
    replies, which write them into this launch's PTY under the TUI's write lock *writes*; while
    *answering* says no (a terminal is attached and answers itself), they are counted
    ``attached`` instead. *session_of* makes the session with that listener.
    """

    def __init__(
        self,
        terminal_id: str,
        session_of: Callable[[Callable[[bytes], None]], PtySession],
        rows: int,
        columns: int,
        *,
        writes: threading.RLock,
        answering: Callable[[], bool],
    ) -> None:
        self.terminal_id = terminal_id
        self.model = ScreenModel(rows, columns)
        self.replies = TerminalReplies(self, name=terminal_id[:8])
        self._writes = writes
        self._answering = answering
        self._lock = threading.Lock()
        """Guards the start's and the end's records, the writer's release and the refused
        bytes; held for no call out."""
        self._facts: PtyProcess | None = None
        self._number = 0
        self._started_at: datetime | None = None
        self._end: tuple[int | None, str, datetime] | None = None
        self._released: datetime | None = None
        self._refused = 0
        self._attached = 0
        """The answers not offered while a terminal was attached; kept under the ring's lock."""
        self._snapshots = SnapshotCounts()
        """Kept under the ring's lock, as the model is."""
        self.session = session_of(self._listen)

    @property
    def facts(self) -> PtyProcess | None:
        """The process's facts, once the launch is published."""
        with self._lock:
            return self._facts

    @property
    def started_at(self) -> datetime | None:
        """When the launch was published (by the TUI's clock), once it is."""
        with self._lock:
            return self._started_at

    def record_start(self, facts: PtyProcess, number: int, at: datetime) -> None:
        """The launch is the TUI's *number*-th start, published at *at*."""
        with self._lock:
            self._facts, self._number, self._started_at = facts, number, at

    def record_end(self, status: int | None, reason: str, at: datetime) -> None:
        """The launch ended at *at* with *status*, for *reason* (``exited`` or ``stopped``)."""
        with self._lock:
            self._end = (status, reason, at)

    def release(self, at: datetime) -> None:
        """The probe took the handoff at *at* (R3 7.3): the writer is nobody from then on, for
        good; a later release changes nothing."""
        with self._lock:
            if self._released is None:
                self._released = at

    def count_refused(self, count: int) -> None:
        """*count* more input bytes refused or discarded, which the PTY never took."""
        if count > 0:
            with self._lock:
                self._refused += count

    def resize(self, rows: int, columns: int) -> None:
        """Set the PTY's window and the model's together under the ring's lock, between two
        chunks of output, so the model is always at the size of the bytes it was fed; raises
        :class:`PtySessionError` once the PTY has closed (the model then keeps its size)."""
        with self.session.ring.locked():
            self.session.resize(rows, columns)
            self.model.resize(rows, columns)

    def reply(self, data: bytes, timeout: float) -> bool:
        """Write *data*, the model's answer to one of the TUI's queries, whole within *timeout*
        seconds under the TUI's write lock, so never inside a write: ``False`` once this launch
        has ended or its PTY did not take all of it (the rest is discarded)."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("an answer has at least one byte")
        if timeout < 0:
            raise ValueError("the wait is not negative")
        with self._writes:
            if not self.session.running:
                return False
            try:
                return self.session.write(data, timeout) == len(data)
            except PtySessionError:
                return False

    def screen(self) -> TuiScreen | None:
        """The model's snapshot with the ring's end, taken together under the ring's lock and
        counted; ``None`` once the listener has failed, since the model no longer matches the
        bytes."""
        ring = self.session.ring
        with ring.locked():
            if self.session.listener_failed:
                return None
            snapshot = take_snapshot(self.model)
            self._snapshots = self._snapshots.counted(snapshot)
            return TuiScreen(snapshot, ring.end, self.model.rows, self.model.columns)

    def document(self) -> dict[str, Any]:
        """The launch's facts, as ``/r1/terminals`` gives them (R3 6.1, 6.6)."""
        with self._lock:
            facts, number, started_at = self._facts, self._number, self._started_at
            end, released, refused = self._end, self._released, self._refused
        if facts is None or started_at is None:
            raise PtySessionError("the TUI's launch has not started")
        ring = self.session.ring
        with ring.locked():
            counters, failed = self.model.counters(), self.session.listener_failed
            rows, cols = self.model.rows, self.model.columns
            earliest, next_offset = ring.earliest, ring.end
            attached, snapshots = self._attached, self._snapshots
        replies = self.replies.counts()
        writer = WriterState(WriterOwner.HUMAN, 0, LABELS[WriterOwner.HUMAN], started_at)
        if released is not None:
            writer = writer.changed(WriterOwner.NONE, max(released, started_at))
        status, state, ended_at = (None, TUI_RUNNING, None) if end is None else end
        return {
            "terminal_id": self.terminal_id,
            "launch": number,
            "pid": facts.pid,
            "start_time": facts.start_time,
            "started_at": format_time(started_at),
            "state": state,
            "exit_status": status,
            "ended_at": None if ended_at is None else format_time(ended_at),
            "writer": writer.to_dict(),
            "rows": rows,
            "cols": cols,
            "earliest_offset": earliest,
            "next_offset": next_offset,
            "refused_bytes": {
                owner.value: refused if owner is WriterOwner.HUMAN else 0 for owner in WriterOwner
            },
            "answers": {
                "queued": counters.answers,
                "written": replies.written,
                "dropped": counters.dropped_answers + replies.dropped,
                "failed": replies.failed,
                "attached": attached,
            },
            "screen": {
                "unhandled": counters.unhandled,
                "strings": counters.strings,
                "dropped_marks": counters.dropped_marks,
                "failed": failed,
                "snapshots": snapshots.to_dict(),
            },
        }

    def _listen(self, chunk: bytes) -> None:
        """The session's listener, under the ring's lock (see the class)."""
        self.model.feed(chunk)
        answers = self.model.take_answers()
        if not answers:
            return
        if self._answers_wanted():
            self.replies.offer(answers)
        else:
            self._attached += len(answers)

    def _answers_wanted(self) -> bool:
        try:
            return self._answering()
        except Exception:  # never fails the listener, which would stop feeding the model
            LOG.exception("whether a terminal is attached is not known: the answers are written")
            return True


class RelayTui:
    """The relay-owned TUI in a PTY, kept running from :meth:`start` to :meth:`stop`, each start
    a :class:`TuiLaunch`: the attach socket's terminal host (:meth:`current_session`,
    :meth:`write`, :meth:`resize`, :meth:`redraw`) and the host's (:meth:`terminal`,
    :meth:`write_input`, :meth:`resize_terminal`), the only way into the TUI's input (R3 6.6).
    Before each start it asks *ready*, when given, and starts nothing while the answer is
    ``False`` (the relay no longer vouches for the proxy's socket). *answers*, when given, says
    whether the screen model's answers to the TUI's queries are written now (not while a
    terminal is attached); *clock* stamps the launches' starts and ends; *chunk* and *seconds*
    are a host batch's chunk and deadline."""

    def __init__(
        self,
        argv: Sequence[str],
        observer: TuiObserver,
        *,
        environment: Mapping[str, str] | None = None,
        rows: int = DEFAULT_ROWS,
        columns: int = DEFAULT_COLUMNS,
        capacity: int = DEFAULT_CAPACITY,
        policy: RestartPolicy | None = None,
        ready: Callable[[], bool] | None = None,
        python: str = sys.executable,
        answers: Callable[[], bool] | None = None,
        clock: Callable[[], datetime] = utc_now,
        chunk: int = WRITE_CHUNK,
        seconds: float = WRITE_SECONDS,
    ) -> None:
        if not argv:
            raise ValueError("no TUI to run")
        check_window_size(rows, columns)
        check_window(rows, columns)
        if capacity < 1:
            raise ValueError("the PTY's output ring needs a positive capacity")
        if chunk < 1 or seconds < 0:
            raise ValueError("a chunk holds at least one byte, and the wait is not negative")
        self._argv = tuple(argv)
        self._observer = observer
        self._capacity = capacity
        self._source = environment
        self._policy = policy or RestartPolicy()
        self._ready = ready
        self._python = python
        self._answers = answers
        self._clock = clock
        self._chunk = chunk
        self._seconds = seconds
        self._guard = threading.Lock()
        self._changed = threading.Condition(self._guard)
        self._writes = threading.RLock()
        """Makes the writes, the resizes and the answers one at a time (R3 6.6)."""
        self._size = (rows, columns)
        self._session: PtySession | None = None
        self._current: TuiLaunch | None = None
        """The launch whose session ``current_session`` gives: running, or just ended."""
        self._previous: TuiLaunch | None = None
        self._release_at: datetime | None = None
        """When the probe took the handoff, until the next start."""
        self._ending: PtySession | None = None
        self._wanted = False
        self._at_once = False
        self._thread: threading.Thread | None = None
        self._launches = 0

    @property
    def size(self) -> tuple[int, int]:
        """The PTY's size as ``(rows, columns)``, for this TUI and the next."""
        with self._guard:
            return self._size

    @property
    def launches(self) -> int:
        """How many TUI processes have started."""
        with self._guard:
            return self._launches

    @property
    def running(self) -> bool:
        session = self.current_session()
        return session is not None and session.running

    @property
    def restarts(self) -> bool:
        """Whether a TUI that ends starts again: from :meth:`start` until :meth:`stop`."""
        with self._guard:
            return self._wanted

    def start(self) -> None:
        """Run the TUI, and again whenever it ends, until :meth:`stop`."""
        with self._guard:
            if self._wanted:
                return
            self._wanted = True
            self._release_at = None
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="relay-tui", daemon=True)
                self._thread.start()
            self._changed.notify_all()

    def stop(self, timeout: float = 15.0, *, release_at: datetime | None = None) -> None:
        """End the TUI (``stopped``) and run none until :meth:`start`. With *release_at* (the
        probe takes the handoff, R3 7.3), the writer is nobody from then on: the current
        launch's, else the previous one's, and that of a launch published meanwhile."""
        with self._guard:
            self._wanted = False
            if release_at is not None:
                self._release_at = release_at
                released = self._current if self._current is not None else self._previous
                if released is not None:
                    released.release(release_at)
            session, thread = self._session, self._thread
            if session is not None and session.running:
                self._ending = session
            self._changed.notify_all()
        if session is not None:
            session.terminate()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        with self._guard:
            if not self._wanted:
                self._session = None
                if self._current is not None:
                    self._previous, self._current = self._current, None

    def restart(self) -> None:
        """End the running TUI (``stopped``) and start it again at once, as after the
        app-server's restart; nothing while none runs."""
        with self._guard:
            session = self._session
            if not self._wanted or session is None or not session.running:
                return
            self._ending, self._at_once = session, True
        session.terminate()

    # --- the terminal host ---------------------------------------------------------------

    def current_session(self) -> PtySession | None:
        """The TUI's session, running or just ended; ``None`` while stopped."""
        with self._guard:
            return self._session

    def write(self, data: bytes) -> int:
        """Attach typing: *data* written into the current TUI under the write lock, so it never
        lands inside the host's batch or an answer; the bytes written (fewer when the TUI stops
        reading: the rest counts as refused). Raises :class:`PtySessionError` with no TUI, or
        one that has ended."""
        with self._writes:
            with self._guard:
                launch = self._current
            if launch is None:
                raise PtySessionError("the TUI is not running")
            try:
                written = launch.session.write(data)
            except PtySessionError:
                launch.count_refused(len(data))
                raise
            launch.count_refused(len(data) - written)
            return written

    def resize(self, rows: int, columns: int) -> None:
        """Resize the PTY and its screen model; the size holds for the TUI's next starts too.
        Raises ``ValueError`` for a size ``check_window_size`` refuses, then for one beyond the
        screen model's bounds (``window_too_large``)."""
        check_window_size(rows, columns)
        check_window(rows, columns)
        with self._writes:
            with self._guard:
                self._size = (rows, columns)
                launch = self._current
            if launch is not None and launch.session.running:
                with contextlib.suppress(PtySessionError):
                    launch.resize(rows, columns)

    def redraw(self) -> None:
        """Make the TUI draw its whole screen for a terminal that just attached: its screen
        library sends only what changed, but redraws everything at a new size, so the size
        changes and comes back, both under the write lock, so no write comes between."""
        with self._writes:
            with self._guard:
                launch, (rows, columns) = self._current, self._size
            if launch is None or not launch.session.running:
                return
            with contextlib.suppress(PtySessionError):
                launch.resize(rows, columns - 1 if columns > 1 else columns + 1)
                time.sleep(REDRAW_PAUSE_SECONDS)
                launch.resize(rows, columns)

    # --- the launches (R3 6.1, 6.6) ------------------------------------------------------

    def launch_of(self, facts: PtyProcess) -> TuiLaunch | None:
        """The current or previous launch whose start gave *facts*, that very object."""
        with self._guard:
            for launch in (self._current, self._previous):
                if launch is not None and launch.facts is facts:
                    return launch
        return None

    def terminal(self, terminal_id: str) -> TuiLaunch | None:
        """The current or previous launch by id: their output and screen stay readable."""
        with self._guard:
            for launch in (self._current, self._previous):
                if launch is not None and launch.terminal_id == terminal_id:
                    return launch
        return None

    def terminals(self) -> list[TuiLaunch]:
        """The current launch and the one before it, the current first."""
        with self._guard:
            return [launch for launch in (self._current, self._previous) if launch is not None]

    def write_input(
        self,
        terminal_id: str,
        data: bytes,
        *,
        admit: Callable[[], str | None] | None = None,
        begin: Callable[[], None] | None = None,
    ) -> TuiWrite:
        """Write *data*, the host's input for the terminal *terminal_id*, under the write lock
        (R3 6.6). It is refused ``input_too_large`` beyond ``MAX_BATCH``, then for the reason
        *admit* returns, when given, then unless the terminal is the current launch and runs
        (:meth:`_target`). Then *begin*, when given, records the intent: what it raises
        propagates, and nothing is written. The bytes go in chunks within one deadline, the
        terminal checked again before each chunk; a chunk the PTY does not take whole ends the
        write ``not_accepted``, a PTY that closes ``target_ended``, and the rest is discarded,
        never written again. The bytes refused or discarded count on the named launch."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("a write has at least one byte")
        total = len(data)
        with self._writes:
            reason = INPUT_TOO_LARGE if total > MAX_BATCH else None
            if reason is None and admit is not None:
                reason = admit()
            target = self._target(terminal_id) if reason is None else reason
            if isinstance(target, str):
                self._count_refused(terminal_id, total)
                return TuiWrite(total, 0, target, begun=False)
            if begin is not None:
                begin()
            accepted = 0
            deadline = time.monotonic() + self._seconds
            while accepted < total:
                again = self._target(terminal_id)
                if isinstance(again, str):
                    reason = again
                    break
                chunk = data[accepted : accepted + self._chunk]
                try:
                    written = target.session.write(chunk, max(deadline - time.monotonic(), 0.0))
                except PtySessionError:
                    reason = TARGET_ENDED
                    break
                accepted += written
                if written < len(chunk):
                    reason = NOT_ACCEPTED
                    break
            target.count_refused(total - accepted)
            return TuiWrite(total, accepted, reason, begun=True)

    def resize_terminal(
        self,
        terminal_id: str,
        rows: int,
        columns: int,
        *,
        admit: Callable[[], str | None] | None = None,
        begin: Callable[[], None] | None = None,
    ) -> TuiWrite:
        """Set the window of the terminal *terminal_id* to *rows* by *columns* for the host,
        checked and recorded as :meth:`write_input` checks and records bytes; a size beyond the
        screen model's bounds is refused ``window_too_large``. A resize that applied holds for
        the next launches too. Raises ``ValueError`` for a size ``check_window_size``
        refuses."""
        check_window_size(rows, columns)
        with self._writes:
            reason = None if window_fits(rows, columns) else WINDOW_TOO_LARGE
            if reason is None and admit is not None:
                reason = admit()
            target = self._target(terminal_id) if reason is None else reason
            if isinstance(target, str):
                return TuiWrite(0, 0, target, begun=False)
            if begin is not None:
                begin()
            again = self._target(terminal_id)
            if isinstance(again, str):
                return TuiWrite(0, 0, again, begun=True)
            try:
                target.resize(rows, columns)
            except PtySessionError:
                return TuiWrite(0, 0, TARGET_ENDED, begun=True)
            with self._guard:
                self._size = (rows, columns)
            return TuiWrite(0, 0, None, begun=True)

    def _target(self, terminal_id: str) -> TuiLaunch | str:
        """The current launch if *terminal_id* names it and it runs; else why not:
        ``target_ended`` for it or the previous launch once ended, ``stale_fence`` for any
        other id (a launch older than the previous one, or none of this relay's)."""
        with self._guard:
            current, previous = self._current, self._previous
        if current is not None and current.terminal_id == terminal_id:
            return current if current.session.running else TARGET_ENDED
        if previous is not None and previous.terminal_id == terminal_id:
            return TARGET_ENDED
        return STALE_FENCE

    def _count_refused(self, terminal_id: str, count: int) -> None:
        launch = self.terminal(terminal_id)
        if launch is not None:
            launch.count_refused(count)

    def _answering(self) -> bool:
        """Whether the screen models' answers are written now."""
        return self._answers is None or self._answers()

    # --- the lifecycle -------------------------------------------------------------------

    def _run(self) -> None:
        delay = self._policy.initial_seconds
        while True:
            with self._guard:
                if not self._wanted:
                    return
                self._at_once = False
                rows, columns = self._size
            started = time.monotonic()
            if self._ready is None or self._ready():
                self._launch(rows, columns)
            else:  # retried after the back-off, as a failed start
                LOG.error("the TUI is not started: the relay does not vouch for its socket")
            if time.monotonic() - started >= self._policy.reset_seconds:
                delay = self._policy.initial_seconds
            with self._guard:
                at_once = self._at_once
                if not at_once:
                    self._changed.wait_for(lambda: not self._wanted or self._at_once, delay)
            if not at_once:
                delay = min(delay * 2, self._policy.max_seconds)

    def _launch(self, rows: int, columns: int) -> None:
        source = os.environ if self._source is None else self._source
        environment = terminal_environment(source, new_marker())

        def session_of(listener: Callable[[bytes], None]) -> PtySession:
            return PtySession(
                self._argv,
                environment=environment,
                rows=rows,
                columns=columns,
                capacity=self._capacity,
                python=self._python,
                listener=listener,
            )

        launch = TuiLaunch(
            str(uuid.uuid4()),
            session_of,
            rows,
            columns,
            writes=self._writes,
            answering=self._answering,
        )
        launch.replies.start()
        try:
            facts = launch.session.start()
        except PtySessionError as exc:
            launch.replies.stop(0)
            LOG.warning("the TUI cannot start: %s", exc)
            return
        self._watch(launch, facts)

    def _watch(self, launch: TuiLaunch, facts: PtyProcess) -> None:
        session = launch.session
        now = self._clock()
        with self._guard:
            self._launches += 1
            launch.record_start(facts, self._launches, now)
            if self._current is not None:
                self._previous = self._current
            self._current, self._session = launch, session
        try:
            self._observer.tui_started(facts)
        except Exception:  # the TUI then cannot connect, ends, and starts again
            LOG.exception("the relay failed to take the TUI's start (pid %s)", facts.pid)
        with self._guard:
            # stop() came between this start and the session's publication: it did not see it
            unwanted = not self._wanted
            if unwanted:
                self._ending = session
                if self._release_at is not None:
                    launch.release(self._release_at)
        if unwanted:
            session.terminate()
        status = session.wait()
        ended_at = self._clock()
        with self._guard:
            reason = TUI_STOPPED if self._ending is session else TUI_EXITED
            self._ending = None
        launch.record_end(status, reason, ended_at)
        launch.replies.stop(0)
        LOG.info("the TUI ended (pid %s, status %s, %s)", facts.pid, status, reason)
        try:
            self._observer.tui_ended(facts, status, reason)
        except Exception:
            LOG.exception("the relay failed to take the TUI's end (pid %s)", facts.pid)


def codex_version(codex_bin: str, environment: Mapping[str, str] | None = None) -> str | None:
    """``codex --version``'s first line, or ``None`` if it cannot be read."""
    source = os.environ if environment is None else environment
    try:
        completed = subprocess.run(  # noqa: S603 - the configured Codex CLI
            [codex_bin, "--version"],
            capture_output=True,
            timeout=15,
            check=False,
            env=child_environment(source, keep=CODEX_SIDE_VARIABLES),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = completed.stdout.decode("utf-8", errors="replace").strip().splitlines()
    return lines[0].strip() if completed.returncode == 0 and lines else None
