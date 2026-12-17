"""A program in a PTY (plan R3 6.1, R3-02).

``PtySession`` opens a PTY pair, sets its window size, and starts the program through the
trampoline with the slave as its standard input, output and error, in a new session, so the
slave becomes its controlling terminal. The relay keeps only the master. A reader thread
appends what the program writes to the session's ``OutputRing``; input is written to the
master; a resize sets the window size, and the kernel sends ``SIGWINCH`` to the terminal's
foreground process group.

The program keeps the trampoline's pid (the trampoline ``execv``s it), and the session records
that pid with its start time (``/proc/<pid>/stat``), which together name the process for good.

``PR_SET_PDEATHSIG`` follows the thread that created the child, so start a session from a
thread that lives as long as the session should (the relay's TUI thread, R3 7.1).

The session ends when the program has exited and the PTY's output is drained: the ring is
closed, then ``on_exit`` is called with the exit status (``Popen.returncode``: the exit code,
or the negated signal number).
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from orbital_core.terminals.output_ring import DEFAULT_CAPACITY, OutputRing
from orbital_core.terminals.trampoline import bootstrap_argv, release_root
from orbital_core.terminals.utils import (
    DEFAULT_COLUMNS,
    DEFAULT_ROWS,
    check_window_size,
    proc_start_time,
    set_window_size,
)

LOG = logging.getLogger(__name__)

READ_CHUNK = 64 * 1024
POLL_SECONDS = 0.2
DRAIN_SECONDS = 0.5
"""How long the reader keeps reading after the program exited while another process still
holds the PTY's slave open (a child the program left behind)."""
STOP_GRACE_SECONDS = 5.0


class PtySessionError(Exception):
    """The session could not start, or is not running."""


@dataclass(frozen=True, slots=True)
class PtyProcess:
    """The facts of a session's program: its pid and start time name it for good."""

    pid: int
    start_time: int | None
    argv: tuple[str, ...]
    started_at: float
    """``time.time()`` when it was started."""


class PtySession:
    """One program in one PTY."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        environment: Mapping[str, str],
        cwd: str | None = None,
        rows: int = DEFAULT_ROWS,
        columns: int = DEFAULT_COLUMNS,
        capacity: int = DEFAULT_CAPACITY,
        python: str = sys.executable,
        on_exit: Callable[[int], None] | None = None,
    ) -> None:
        if not argv:
            raise ValueError("no program to run")
        check_window_size(rows, columns)
        self._argv = tuple(argv)
        self._environment = dict(environment)
        self._cwd = cwd
        self._rows = rows
        self._columns = columns
        self._python = python
        self._on_exit = on_exit
        self.ring = OutputRing(capacity)
        self._lock = threading.Lock()
        self._master: int | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._facts: PtyProcess | None = None
        self._reader: threading.Thread | None = None
        self._returncode: int | None = None
        self._ended = threading.Event()

    # The program -------------------------------------------------------------------------

    def start(self) -> PtyProcess:
        """Start the program; its facts. A session starts once."""
        with self._lock:
            if self._process is not None:
                raise PtySessionError("the session has already started")
            program = self._resolve(self._argv[0])
            argv = bootstrap_argv(
                self._python, release_root(), os.getpid(), [program, *self._argv[1:]]
            )
            master, slave = os.openpty()
            try:
                set_window_size(master, self._rows, self._columns)
                process = subprocess.Popen(  # noqa: S603 - the configured program, resolved
                    argv,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    env=self._environment,
                    cwd=self._cwd,
                    start_new_session=True,
                    close_fds=True,
                )
            except (OSError, ValueError) as exc:
                os.close(master)
                os.close(slave)
                raise PtySessionError(f"cannot start {program} in a terminal ({exc})") from None
            os.close(slave)
            os.set_blocking(master, False)
            self._master = master
            self._process = process
            self._facts = PtyProcess(
                pid=process.pid,
                start_time=proc_start_time(process.pid),
                argv=(program, *self._argv[1:]),
                started_at=time.time(),
            )
            self._reader = threading.Thread(
                target=self._read_until_end,
                args=(master, process),
                name=f"pty-reader-{process.pid}",
                daemon=True,
            )
            self._reader.start()
            LOG.info("terminal program started (pid %s)", process.pid)
            return self._facts

    def _resolve(self, program: str) -> str:
        if os.sep in program:
            return program
        found = shutil.which(program, path=self._environment.get("PATH", os.defpath))
        if found is None:
            raise PtySessionError(f"{program} is not on the terminal's PATH")
        return found

    @property
    def facts(self) -> PtyProcess | None:
        return self._facts

    @property
    def size(self) -> tuple[int, int]:
        """The window size last set, as ``(rows, columns)``."""
        with self._lock:
            return self._rows, self._columns

    @property
    def returncode(self) -> int | None:
        """The program's exit status once the session has ended, else ``None``."""
        return self._returncode if self._ended.is_set() else None

    @property
    def running(self) -> bool:
        return self._process is not None and not self._ended.is_set()

    def wait(self, timeout: float | None = None) -> int | None:
        """Wait for the session to end; the exit status, or ``None`` at the timeout."""
        if self._process is None:
            raise PtySessionError("the session has not started")
        self._ended.wait(timeout)
        return self.returncode

    # Input and size -----------------------------------------------------------------------

    def write(self, data: bytes, timeout: float = 5.0) -> int:
        """Write *data* to the program's terminal, all of it within *timeout* seconds; the
        number of bytes written (fewer when the program stops reading)."""
        deadline = time.monotonic() + timeout
        written = 0
        view = memoryview(data)
        with self._lock:
            master = self._open_master()
            while written < len(view):
                try:
                    written += os.write(master, view[written:])
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    select.select([], [master], [], min(remaining, POLL_SECONDS))
                except OSError as exc:
                    if exc.errno in (errno.EIO, errno.EBADF):
                        raise PtySessionError("the terminal has closed") from None
                    raise
        return written

    def resize(self, rows: int, columns: int) -> None:
        """Set the window size; the kernel sends ``SIGWINCH`` to the foreground group."""
        check_window_size(rows, columns)
        with self._lock:
            set_window_size(self._open_master(), rows, columns)
            self._rows, self._columns = rows, columns

    def _open_master(self) -> int:
        if self._master is None or self._ended.is_set():
            raise PtySessionError("the terminal is not running")
        return self._master

    # Ending -------------------------------------------------------------------------------

    def signal(self, signum: int) -> bool:
        """Send *signum* to the program's process group (the program leads it, since it
        started a session); ``False`` when it has ended."""
        process = self._process
        if process is None or process.poll() is not None:
            return False
        try:
            os.killpg(process.pid, signum)
        except ProcessLookupError:
            return False
        return True

    def terminate(self, grace: float = STOP_GRACE_SECONDS) -> int | None:
        """``SIGTERM`` to the program's group, ``SIGKILL`` after *grace* seconds; the exit
        status once the session has ended."""
        if self._process is None:
            return None
        if self.signal(signal.SIGTERM) and self._process.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(grace)
        if self._process.poll() is None:
            self.signal(signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(grace)
        return self.wait(grace + DRAIN_SECONDS + POLL_SECONDS)

    # The reader ---------------------------------------------------------------------------

    def _read_until_end(self, master: int, process: subprocess.Popen[bytes]) -> None:
        exited_at: float | None = None
        poller = select.poll()
        poller.register(master, select.POLLIN | select.POLLHUP | select.POLLERR)
        try:
            while True:
                if exited_at is None and process.poll() is not None:
                    exited_at = time.monotonic()
                if exited_at is not None and time.monotonic() - exited_at > DRAIN_SECONDS:
                    break
                if not poller.poll(int(POLL_SECONDS * 1000)):
                    continue
                try:
                    chunk = os.read(master, READ_CHUNK)
                except BlockingIOError:
                    continue
                except OSError as exc:
                    if exc.errno == errno.EIO:  # every slave descriptor is closed
                        break
                    raise
                if not chunk:
                    break
                self.ring.append(chunk)
        except Exception:  # pragma: no cover - logged, then the session ends
            LOG.exception("the terminal reader failed (pid %s)", process.pid)
        finally:
            self._finish(master, process)

    def _finish(self, master: int, process: subprocess.Popen[bytes]) -> None:
        returncode = process.poll()
        if returncode is None:
            # The PTY closed while the program still runs (it closed its terminal): end it.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            returncode = process.wait()
        with self._lock:
            self._returncode = returncode
            self._master = None
            os.close(master)
        self.ring.close()
        self._ended.set()
        LOG.info("terminal program ended (pid %s, status %s)", process.pid, returncode)
        if self._on_exit is not None:
            try:
                self._on_exit(returncode)
            except Exception:  # pragma: no cover - the callback's own failure
                LOG.exception("the terminal's exit callback failed (pid %s)", process.pid)
