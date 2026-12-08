"""The executor of Claude Code's tool commands on the worker side (plan R1a 5.3, 7.4; D17, D18).

R1's executor launched Claude Code; the launcher does that now, in the launch sandbox (section
5.7). What reaches the worker sandbox is each command Claude Code's tools issue (its shell
commands, hook commands, status line and stdio MCP servers), sent by the exec client. This
class runs one: through the process runner, as the tool user, in the cgroup leaf it is given,
relaying the command's output to the exec client as it arrives.

Relaying watches the client's connection too: when it closes before the command ends (Claude
Code stopped the command, or its process ended), the command is ended at once, with everything
it started. After the command's own process exits, its pipes get a short grace; a process it
left that still holds them is drained in the background, so it never blocks on a full pipe.
"""

from __future__ import annotations

import contextlib
import logging
import os
import selectors
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Protocol

from orbital_core.bridges.executor.process_output import (
    ENDED_DISCONNECTED,
    ProcessOutput,
)
from orbital_core.bridges.executor.process_runner import ProcessRunner, RunningTool, ToolSpec
from orbital_core.bridges.executor.utils.claude_code_executor import (
    ToolRequest,
    ToolUser,
    command_argv,
    tool_environment,
    working_directories,
)

LOG = logging.getLogger(__name__)

CHUNK_BYTES = 64 * 1024
PIPE_GRACE_SECONDS = 2.0
SELECT_SECONDS = 0.1
KILL_WAIT_SECONDS = 5.0


class OutputSink(Protocol):
    """Where a command's output goes: the exec client's stream."""

    def started(self, tool_id: str) -> None:
        """Tell the client the command's program runs; raises ``OSError`` once it is gone."""

    def output(self, stream: str, data: bytes) -> None:
        """Send *data* of ``out`` or ``err``; raises ``OSError`` once the client is gone."""

    def client_fd(self) -> int | None:
        """The client's socket, watched for its closing (``None``: not watched)."""

    def client_gone(self) -> bool:
        """``True`` once the client closed its side of the connection."""


class _DisconnectedError(Exception):
    """The exec client went away before the command ended."""


class ClaudeCodeExecutor:
    """Runs one tool command at a time per call (thread-safe: each call is independent)."""

    def __init__(
        self,
        *,
        runner: ProcessRunner,
        user: ToolUser,
        workdir: Path,
        tool_path: str,
        shell: str,
        log: logging.Logger | None = None,
    ) -> None:
        self.runner = runner
        self.user = user
        self.workdir = workdir
        self.tool_path = tool_path
        self.shell = shell
        self.log = log or LOG

    def spec(self, request: ToolRequest, cgroup: Path | None) -> ToolSpec:
        """How *request* runs: its arguments, environment, directories, user and leaf."""
        return ToolSpec(
            argv=command_argv(request, self.shell),
            environment=tool_environment(
                request.env, self.user, path=self.tool_path, shell=self.shell
            ),
            directories=working_directories(request, self.workdir),
            uid=self.user.uid,
            gid=self.user.gid,
            groups=self.user.groups,
            change_user=not self.user.is_executor,
            cgroup=cgroup,
        )

    def start(self, request: ToolRequest, cgroup: Path | None) -> RunningTool:
        """Start *request*; raises :class:`~.process_runner.StartError`."""
        return self.runner.start(self.spec(request, cgroup))

    def relay(
        self,
        tool: RunningTool,
        sink: OutputSink,
        *,
        end_tool: Callable[[], None],
        ended_by: Callable[[], str | None],
    ) -> ProcessOutput:
        """Relay *tool*'s output to *sink* until it ends; returns how it ended.

        *end_tool* ends the command and everything it started (called when the client goes
        away); *ended_by* names why the executor ended it, if it did (the dispatch's tools
        were ended while it ran)."""
        counts = {"out": 0, "err": 0}
        streams: dict[int, tuple[str, IO[bytes]]] = {
            tool.stdout.fileno(): ("out", tool.stdout),
            tool.stderr.fileno(): ("err", tool.stderr),
        }
        disconnected = False
        selector = selectors.DefaultSelector()
        try:
            for fd in streams:
                os.set_blocking(fd, False)
                selector.register(fd, selectors.EVENT_READ, "pipe")
            client = sink.client_fd()
            if client is not None:
                selector.register(client, selectors.EVENT_READ, "client")
            try:
                self._pump(tool, sink, selector, streams, counts)
            except _DisconnectedError:
                disconnected = True
        finally:
            selector.close()
        returncode = tool.poll()
        if disconnected and returncode is None:
            end_tool()
        if returncode is None:
            returncode = tool.wait(KILL_WAIT_SECONDS if disconnected else None)
        if returncode is not None:
            self.runner.release(tool)
        else:
            _collect_later(self.runner, tool)
        held = bool(streams)
        _drain(list(streams.values()))
        return ProcessOutput.from_returncode(
            returncode,
            stdout_bytes=counts["out"],
            stderr_bytes=counts["err"],
            duration_seconds=time.monotonic() - tool.started_monotonic,
            ended_by=ENDED_DISCONNECTED if disconnected else ended_by(),
            pipes_held_open=held,
        )

    def _pump(
        self,
        tool: RunningTool,
        sink: OutputSink,
        selector: selectors.BaseSelector,
        streams: dict[int, tuple[str, IO[bytes]]],
        counts: dict[str, int],
    ) -> None:
        """Move output until the command's process exited and its pipes closed (or their grace
        passed); raises :class:`_DisconnectedError` when the client goes away first."""
        exited_at: float | None = None
        while True:
            if exited_at is None and tool.poll() is not None:
                exited_at = time.monotonic()
            if exited_at is not None and (
                not streams or time.monotonic() - exited_at > PIPE_GRACE_SECONDS
            ):
                return
            for key, _ in selector.select(SELECT_SECONDS):
                if key.data == "client":
                    if sink.client_gone():
                        raise _DisconnectedError
                    # Bytes the client sent after its request mean nothing; stop watching.
                    selector.unregister(key.fd)
                    continue
                fd = int(key.fd)
                name, _ = streams[fd]
                chunk = _read(fd)
                if chunk is None:
                    continue
                if not chunk:
                    selector.unregister(fd)
                    streams.pop(fd)[1].close()
                    continue
                counts[name] += len(chunk)
                try:
                    sink.output(name, chunk)
                except (OSError, ValueError):
                    raise _DisconnectedError from None


def _read(fd: int) -> bytes | None:
    """A chunk of *fd*; ``None`` when nothing is there yet, ``b""`` at its end (or when it
    broke)."""
    try:
        return os.read(fd, CHUNK_BYTES)
    except BlockingIOError:
        return None
    except OSError:
        return b""


def _collect_later(runner: ProcessRunner, tool: RunningTool) -> None:
    """Collect the status of a command that outlived its relay (its process did not end in
    the wait after the client went away), in the background, so it never stays a zombie."""

    def collect() -> None:
        tool.wait(None)
        runner.release(tool)

    threading.Thread(target=collect, name="executor-collect", daemon=True).start()


def _drain(streams: list[tuple[str, IO[bytes]]]) -> None:
    """Read what processes a command left still write to its pipes, and discard it, until
    they close (in the background)."""
    remaining = {stream.fileno(): stream for _, stream in streams}
    if not remaining:
        return

    def drain() -> None:
        selector = selectors.DefaultSelector()
        try:
            for fd in remaining:
                selector.register(fd, selectors.EVENT_READ)
            while remaining:
                for key, _ in selector.select(None):
                    chunk = _read(int(key.fd))
                    if chunk is None or chunk:
                        continue
                    selector.unregister(key.fd)
                    with contextlib.suppress(OSError):
                        remaining.pop(int(key.fd)).close()
        finally:
            selector.close()

    threading.Thread(target=drain, name="executor-drain", daemon=True).start()
