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
terminal attaches and resizes it, and keeps the last size across detaches and restarts.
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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from orbital_core.bridges.utils import CODEX_SIDE_VARIABLES, child_environment
from orbital_core.terminals.output_ring import DEFAULT_CAPACITY
from orbital_core.terminals.pty_session import PtyProcess, PtySession, PtySessionError
from orbital_core.terminals.utils import (
    DEFAULT_COLUMNS,
    DEFAULT_ROWS,
    check_window_size,
    new_marker,
    terminal_environment,
)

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


class RelayTui:
    """The relay-owned TUI in a PTY, kept running from :meth:`start` to :meth:`stop`; the
    attach socket's terminal host (:meth:`current_session`, :meth:`write`, :meth:`resize`,
    :meth:`redraw`). Before each start it asks *ready*, when given, and starts nothing while
    the answer is ``False`` (the relay no longer vouches for the proxy's socket)."""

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
    ) -> None:
        if not argv:
            raise ValueError("no TUI to run")
        check_window_size(rows, columns)
        if capacity < 1:
            raise ValueError("the PTY's output ring needs a positive capacity")
        self._argv = tuple(argv)
        self._observer = observer
        self._capacity = capacity
        self._source = environment
        self._policy = policy or RestartPolicy()
        self._ready = ready
        self._python = python
        self._guard = threading.Lock()
        self._changed = threading.Condition(self._guard)
        self._size = (rows, columns)
        self._session: PtySession | None = None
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
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="relay-tui", daemon=True)
                self._thread.start()
            self._changed.notify_all()

    def stop(self, timeout: float = 15.0) -> None:
        """End the TUI (``stopped``) and run none until :meth:`start`."""
        with self._guard:
            self._wanted = False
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
        session = self.current_session()
        if session is None:
            raise PtySessionError("the TUI is not running")
        return session.write(data)

    def resize(self, rows: int, columns: int) -> None:
        """Resize the PTY; the size holds for the TUI's next starts too."""
        check_window_size(rows, columns)
        with self._guard:
            self._size = (rows, columns)
            session = self._session
        if session is not None and session.running:
            with contextlib.suppress(PtySessionError):
                session.resize(rows, columns)

    def redraw(self) -> None:
        """Make the TUI draw its whole screen for a terminal that just attached: its screen
        library sends only what changed, but redraws everything at a new size, so the size
        changes and comes back."""
        session = self.current_session()
        if session is None or not session.running:
            return
        rows, columns = self.size
        with contextlib.suppress(PtySessionError):
            session.resize(rows, columns - 1 if columns > 1 else columns + 1)
            time.sleep(REDRAW_PAUSE_SECONDS)
            session.resize(*self.size)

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
        session = PtySession(
            self._argv,
            environment=terminal_environment(source, new_marker()),
            rows=rows,
            columns=columns,
            capacity=self._capacity,
            python=self._python,
        )
        try:
            facts = session.start()
        except PtySessionError as exc:
            LOG.warning("the TUI cannot start: %s", exc)
            return
        self._watch(session, facts)

    def _watch(self, session: PtySession, facts: PtyProcess) -> None:
        with self._guard:
            self._session = session
            self._launches += 1
        try:
            self._observer.tui_started(facts)
        except Exception:  # the TUI then cannot connect, ends, and starts again
            LOG.exception("the relay failed to take the TUI's start (pid %s)", facts.pid)
        with self._guard:
            # stop() came between this start and the session's publication: it did not see it
            unwanted = not self._wanted
            if unwanted:
                self._ending = session
        if unwanted:
            session.terminate()
        status = session.wait()
        with self._guard:
            reason = TUI_STOPPED if self._ending is session else TUI_EXITED
            self._ending = None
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
