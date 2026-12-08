"""The process runner: how the exec service starts one tool command (plan R1a 5.3, D17, D18).

Every command starts through the pre-exec helper (:mod:`.utils.process_runner`) in a session
of its own, with an explicit environment, standard input from ``/dev/null``, its output on two
pipes the exec service reads, and the umask ``002`` (what it creates in the project stays
writable to the project's group). The helper reads its spec from a pipe and reports on another
whether the program was executed; :meth:`ProcessRunner.start` returns once it knows.

The runner keeps the pids of the children it started until their status was collected, so the
reaper of inherited orphans (:mod:`orbital_core.bridges.server.tool_tree`) never takes one.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from orbital_core.bridges.executor.utils.process_runner import (
    STATUS_READY,
    HelperFailure,
    bootstrap,
    helper_failure,
    read_status,
    signal_group,
    start_ticks,
)

CHILD_UMASK = 0o002
START_TIMEOUT_SECONDS = 30.0
REAP_TIMEOUT_SECONDS = 5.0
# A spec this small fits the pipe's buffer and is written at once; a larger one by a thread.
DIRECT_SPEC_BYTES = 32 * 1024


class StartError(Exception):
    """The command's program did not run; :attr:`failure` names the helper's step."""

    def __init__(self, failure: HelperFailure) -> None:
        super().__init__(f"{failure.step}: {failure.error}")
        self.failure = failure


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One command: its program and arguments, environment, working directories (the first
    the tool user may enter), its user and its cgroup leaf."""

    argv: tuple[str, ...]
    environment: Mapping[str, str]
    directories: tuple[Path, ...]
    uid: int
    gid: int
    groups: tuple[int, ...]
    change_user: bool
    cgroup: Path | None = None


class RunningTool:
    """A command whose program the helper executed."""

    def __init__(
        self, process: subprocess.Popen[bytes], ticks: int | None, started_monotonic: float
    ) -> None:
        self.process = process
        self.start_ticks = ticks
        self.started_monotonic = started_monotonic

    @property
    def pid(self) -> int:
        return self.process.pid

    @property
    def stdout(self) -> IO[bytes]:
        return _stream(self.process.stdout)

    @property
    def stderr(self) -> IO[bytes]:
        return _stream(self.process.stderr)

    def poll(self) -> int | None:
        return self.process.poll()

    def wait(self, timeout: float | None = None) -> int | None:
        """The exit status once collected, ``None`` if *timeout* passed first."""
        try:
            return self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            return None

    def signal_group(self, signal_number: int) -> str:
        """Signal the command's session (its process group, which its pid names)."""
        return signal_group(self.pid, signal_number)


def _stream(stream: IO[bytes] | None) -> IO[bytes]:
    if stream is None:  # pragma: no cover - both pipes are always requested
        raise ValueError("the command has no such pipe")
    return stream


class ProcessRunner:
    """Starts tool commands through the pre-exec helper (one at a time per call; thread-safe)."""

    def __init__(self, *, python: str, release_dir: Path, umask: int = CHILD_UMASK) -> None:
        self.python = python
        self.release_dir = release_dir
        self.umask = umask
        self._children: set[int] = set()
        self._lock = threading.Lock()

    @property
    def lock(self) -> threading.Lock:
        """Held while a child is created and registered; the orphan reaper takes it too."""
        return self._lock

    def children(self) -> frozenset[int]:
        """The pids of the children whose status is still to be collected (take :attr:`lock`
        first)."""
        return frozenset(self._children)

    def release(self, tool: RunningTool) -> None:
        """Forget a child whose status was collected."""
        with self._lock:
            self._children.discard(tool.pid)

    def start(self, spec: ToolSpec) -> RunningTool:
        """Start *spec*'s program; raises :class:`StartError` naming the step that failed."""
        status_read, status_write = os.pipe()
        spec_read, spec_write = os.pipe()
        document = {
            "status_fd": status_write,
            "cgroup": None if spec.cgroup is None else str(spec.cgroup),
            "change_user": spec.change_user,
            "uid": spec.uid,
            "gid": spec.gid,
            "groups": list(spec.groups),
            "parent_pid": os.getpid(),
            "cwd": [str(directory) for directory in spec.directories],
            "argv": list(spec.argv),
        }
        data = json.dumps(document, ensure_ascii=False).encode("utf-8")
        argv = [self.python, "-I", "-c", bootstrap(self.release_dir), str(spec_read)]
        try:
            with self._lock:
                process = subprocess.Popen(  # noqa: S603 - the executor's own interpreter and helper
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=dict(spec.environment),
                    cwd="/",
                    pass_fds=(status_write, spec_read),
                    start_new_session=True,
                    umask=self.umask,
                )
                self._children.add(process.pid)
        except OSError as exc:
            for fd in (status_read, status_write, spec_read, spec_write):
                os.close(fd)
            raise StartError(
                HelperFailure("helper", f"cannot start the pre-exec helper: {exc}")
            ) from None
        os.close(status_write)
        os.close(spec_read)
        _send_spec(spec_write, data)
        started = time.monotonic()
        try:
            status = read_status(status_read, START_TIMEOUT_SECONDS)
        finally:
            os.close(status_read)
        if status != STATUS_READY:
            self._reap(process)
            raise StartError(helper_failure(status, process.returncode))
        return RunningTool(process, start_ticks(process.pid), started)

    def _reap(self, process: subprocess.Popen[bytes]) -> None:
        try:
            process.wait(timeout=REAP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        with self._lock:
            self._children.discard(process.pid)


def _send_spec(fd: int, data: bytes) -> None:
    """Write the spec and close the pipe; a large spec is written by a thread, so a helper
    that dies before reading it cannot block the caller."""

    def write() -> None:
        try:
            # A helper gone before reading its spec reports why on its status pipe.
            with contextlib.suppress(OSError):
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)

    if len(data) <= DIRECT_SPEC_BYTES:
        write()
        return
    threading.Thread(target=write, name="executor-spec", daemon=True).start()
