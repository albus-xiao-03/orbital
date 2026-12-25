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

``PtySession.adopt`` takes instead a program another owner started with the slave as its
controlling terminal and its standard input, output and error (the launcher's interactive
process, R3 6.2). The session takes the master and reads it as above, but signals that
program only through a pidfd taken at adoption, so a signal never reaches a process that
reused the pid, and the owner's ``kill`` (its cgroup) ends what a signal does not. That kill
is asked for once, by whichever of the session's two ends asks first: ``terminate``, or the
reader when the PTY closes while the program still runs.

A ``listener``, when given, gets each chunk right after the ring took it, under the ring's
lock (``OutputRing.locked``), so a screen model it feeds has always consumed exactly the
ring's bytes so far (R3 D10). A listener that fails is logged and gets no more output; the
program and the ring carry on.

The session ends when the program has exited and the PTY's output is drained: the ring is
closed, then ``on_exit`` is called with the exit status (``Popen.returncode``: the exit code,
or the negated signal number). If the PTY closes while the program still runs (it closed its
terminal), the session first ends the program, once ``EXIT_SECONDS`` have passed without its
exit showing.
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
EXIT_SECONDS = 0.5
"""How long the reader waits for the program's exit once the PTY has closed, before it takes
the program as still running: a dying program's descriptors, the PTY's slave among them, close
a moment before its exit can be waited for, and ``Popen.poll`` answers ``None`` while another
thread waits for the process (``terminate``)."""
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
    """``time.time()`` when it was started (or adopted)."""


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
        listener: Callable[[bytes], None] | None = None,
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
        self._listener = listener
        self._listener_failed = False
        self._pidfd: int | None = None
        """An adopted program's pidfd, through which it is signalled; ``None`` otherwise."""
        self._kill: Callable[[], bool] | None = None
        """An adopted program's owner's kill (its cgroup); ``None`` otherwise."""
        self._kill_asked = False
        """Whether the owner's kill has been asked for, which happens once at most."""
        self._signals = threading.Lock()
        """Held while the pidfd is used or closed, and while ``_kill_asked`` is read and set."""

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

    @classmethod
    def adopt(
        cls,
        process: subprocess.Popen[bytes],
        master: int,
        *,
        argv: Sequence[str],
        start_time: int | None,
        rows: int,
        columns: int,
        kill: Callable[[], bool],
        capacity: int = DEFAULT_CAPACITY,
        on_exit: Callable[[int], None] | None = None,
        listener: Callable[[bytes], None] | None = None,
    ) -> PtySession:
        """A running session for *process*, which another owner started with this PTY's slave
        as its controlling terminal and standard input, output and error, after it set the
        window size to *rows* by *columns*. The session takes *master*, which it closes at
        the end, and reaps *process*, which nothing may have waited for. *argv* and
        *start_time* are the program's facts; a process at that pid with another start time
        is refused. *kill* ends the program and whatever it left (the owner's cgroup):
        ``True`` once that is confirmed. On a failure nothing is taken: the caller still
        holds *master* and *process*."""
        session = cls(
            argv,
            environment={},
            rows=rows,
            columns=columns,
            capacity=capacity,
            on_exit=on_exit,
            listener=listener,
        )
        if process.returncode is not None:
            raise PtySessionError("the program has already been waited for")
        try:
            pidfd = os.pidfd_open(process.pid)
        except OSError as exc:
            raise PtySessionError(f"cannot take the program's process ({exc})") from None
        if start_time is not None and proc_start_time(process.pid) != start_time:
            os.close(pidfd)
            raise PtySessionError("the process at the program's pid is another one")
        with session._lock:
            try:
                os.set_blocking(master, False)
            except OSError as exc:
                os.close(pidfd)
                raise PtySessionError(f"cannot take the terminal ({exc})") from None
            session._master = master
            session._process = process
            session._pidfd = pidfd
            session._kill = kill
            session._facts = PtyProcess(
                pid=process.pid, start_time=start_time, argv=tuple(argv), started_at=time.time()
            )
            reader = threading.Thread(
                target=session._read_until_end,
                args=(master, process),
                name=f"pty-reader-{process.pid}",
                daemon=True,
            )
            try:
                reader.start()
            except RuntimeError as exc:
                session._master = None
                session._process = None
                session._pidfd = None
                session._kill = None
                session._facts = None
                os.close(pidfd)
                raise PtySessionError(f"cannot start the terminal's reader ({exc})") from None
            session._reader = reader
        LOG.info("terminal program adopted (pid %s)", process.pid)
        return session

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

    @property
    def listener_failed(self) -> bool:
        """Whether the listener failed; it has had no output since."""
        return self._listener_failed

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
        started a session), or to an adopted program itself through its pidfd, which never
        reaches a process that reused the pid; ``False`` when it has ended, or the kernel
        refused the signal."""
        process = self._process
        if process is None or process.poll() is not None:
            return False
        try:
            with self._signals:
                pidfd = self._pidfd
                if pidfd is not None:
                    signal.pidfd_send_signal(pidfd, signum)
                elif self._kill is not None:
                    return False
                else:
                    os.killpg(process.pid, signum)
        except ProcessLookupError:
            return False
        except PermissionError:
            LOG.warning(
                "signal %s to the terminal program was refused (pid %s)", signum, process.pid
            )
            return False
        return True

    def terminate(self, grace: float = STOP_GRACE_SECONDS) -> int | None:
        """``SIGTERM`` as :meth:`signal` sends it, then ``SIGKILL`` to the program's group if it
        still runs after *grace* seconds, or at once when the ``SIGTERM`` could not be sent (an
        adopted program: its owner's ``kill``); the exit status once the session has ended."""
        if self._process is None:
            return None
        if self.signal(signal.SIGTERM) and self._process.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(grace)
        if self._process.poll() is None:
            if self._kill is not None:
                self._end_adopted(self._process.pid)
            else:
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
                with self.ring.locked():
                    self.ring.append(chunk)
                    self._notify(chunk, process.pid)
        except Exception:  # pragma: no cover - logged, then the session ends
            LOG.exception("the terminal reader failed (pid %s)", process.pid)
        finally:
            self._finish(master, process)

    def _notify(self, chunk: bytes, pid: int) -> None:
        """Give *chunk* to the listener (under the ring's lock); a listener that fails gets no
        more output."""
        listener = self._listener
        if listener is None or self._listener_failed:
            return
        try:
            listener(chunk)
        except Exception:
            self._listener_failed = True
            LOG.exception("the terminal's listener failed (pid %s); it gets no more output", pid)

    def _end_adopted(self, pid: int) -> None:
        """End an adopted program that still runs: its owner's ``kill``, then ``SIGKILL``
        through its pidfd if the kill is not confirmed. Asked once: :meth:`terminate` and the
        reader at the PTY's close may both ask, and the later one does nothing, since the first
        ends the program."""
        with self._signals:
            if self._kill_asked:
                return
            self._kill_asked = True
        kill = self._kill
        confirmed = False
        if kill is not None:
            try:
                confirmed = kill()
            except Exception:
                LOG.exception("the terminal program's kill failed (pid %s)", pid)
        if not confirmed:
            self.signal(signal.SIGKILL)

    def _finish(self, master: int, process: subprocess.Popen[bytes]) -> None:
        returncode = process.poll()
        if returncode is None:
            # Unknown so far is not running: the exit may only be late to show (EXIT_SECONDS).
            with contextlib.suppress(subprocess.TimeoutExpired):
                returncode = process.wait(EXIT_SECONDS)
        if returncode is None:
            # The PTY closed while the program still runs (it closed its terminal): end it.
            if self._kill is not None:
                self._end_adopted(process.pid)
            else:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            returncode = process.wait()
        with self._lock:
            self._returncode = returncode
            self._master = None
            os.close(master)
        with self._signals:
            pidfd, self._pidfd = self._pidfd, None
        if pidfd is not None:
            os.close(pidfd)
        self.ring.close()
        self._ended.set()
        LOG.info("terminal program ended (pid %s, status %s)", process.pid, returncode)
        if self._on_exit is not None:
            try:
                self._on_exit(returncode)
            except Exception:  # pragma: no cover - the callback's own failure
                LOG.exception("the terminal's exit callback failed (pid %s)", process.pid)
