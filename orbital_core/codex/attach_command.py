"""``orbital-codex attach``: this terminal on the relay's PTY, where the genuine Codex TUI runs
(plan R3 7.1, 12.5).

``orbital-codex attach-token`` prints a one-time code. ``attach`` reads it from the terminal
without echo, never from its arguments, which ``/proc`` shows. It sends the code only to a
socket of this user at the relay's attach path (not a link), served by this user or root
(``SO_PEERCRED``), with the window's size. Once attached, the terminal is raw: what you type
goes to the TUI, the TUI's output comes here (the last 256 KiB of it first, then the screen is
redrawn), and a resize of the window follows it (``SIGWINCH``). Ctrl-] (0x1d), as in telnet,
detaches and restores the terminal; a terminal that goes away detaches too. When the TUI ends a
line says so, and the stream goes on with the TUI the relay starts next; when the relay closes
the stream (it stopped, or restarts), ``attach`` ends with status 1. One terminal is attached at
a time: the relay refuses a second while one is attached.

``--probe`` uses the probe relay's state directory (``ORBITAL_CODEX_PROBE_STATE_DIR``, F-C's
``serve --probe``); otherwise the relay's (``ORBITAL_RELAY_STATE_DIR``).
"""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import select
import signal
import socket
import sys
import termios
import threading
import tty
from collections.abc import Mapping
from pathlib import Path
from types import FrameType
from typing import Any, TextIO

from orbital_core.codex.relay_config import attach_socket_path, probe_state_dir, relay_state_dir
from orbital_core.codex.tui_proxy import (
    ATTACH_REQUEST,
    DETACH,
    DETACH_KEY,
    ENDED,
    INPUT,
    OUTPUT,
    RESIZE,
    WINDOW_SIZE,
    ProxyError,
    read_frame,
    request_attach_token,
    send_frame,
)
from orbital_core.terminals.utils import check_window_size, window_size

DETACH_KEY_NAME = "Ctrl-]"
READ_BYTES = 4096
MAX_CODE_CHARS = 256
CODE_PROMPT = "One-time attach code (from orbital-codex attach-token): "
EXIT_DETACHED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


class AttachError(Exception):
    """``attach`` cannot start, and why."""


def attach_command(*, probe: bool, environment: Mapping[str, str] | None = None) -> int:
    """``orbital-codex attach [--probe]``: read the code, attach, and pump until detached."""
    source = os.environ if environment is None else environment
    try:
        state_dir = probe_state_dir(source) if probe else relay_state_dir(source)
    except ValueError as exc:
        print(f"orbital-codex: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        stdin_fd, stdout_fd = sys.stdin.fileno(), sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):  # closed, or not a file
        stdin_fd = stdout_fd = -1
    if stdin_fd < 0 or not os.isatty(stdin_fd) or not os.isatty(stdout_fd):
        print("orbital-codex: error: attach needs a terminal", file=sys.stderr)
        return EXIT_USAGE
    try:
        code = read_code(getpass.getpass(CODE_PROMPT))
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        return EXIT_FAILED
    except AttachError as exc:
        print(f"orbital-codex: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return attach(attach_socket_path(state_dir), code, stdin_fd, stdout_fd, sys.stderr)


def read_code(text: str) -> str:
    """The code as typed, without surrounding blanks; raises :class:`AttachError` for none."""
    code = text.strip()
    if not code or len(code) > MAX_CODE_CHARS or any(c.isspace() for c in code):
        raise AttachError("the attach code is one word, as attach-token printed it")
    return code


def terminal_size(fd: int) -> tuple[int, int] | None:
    """The terminal *fd*'s size as ``(rows, columns)``, or ``None`` if it has none usable."""
    try:
        rows, columns = window_size(fd)
        check_window_size(rows, columns)
    except (OSError, ValueError):
        return None
    return rows, columns


def attach(path: Path, code: str, stdin_fd: int, stdout_fd: int, notices: TextIO) -> int:
    """Attach through the socket at *path* with *code*; then pump *stdin_fd* to the TUI and
    its output to *stdout_fd* until detached (``0``) or the stream ends (``1``). *notices*
    takes the lines about attaching and its end, outside the TUI's stream."""
    size = terminal_size(stdout_fd)
    request: dict[str, Any] = {"request": ATTACH_REQUEST, "code": code}
    if size is not None:
        request["rows"], request["columns"] = size
    try:
        connection = request_attach_token(path, request=request)
    except ProxyError as exc:
        print(f"orbital-codex: error: {exc}", file=notices)
        return EXIT_FAILED
    print(
        f"Attached to the relay's Codex TUI; detach with {DETACH_KEY_NAME}.",
        file=notices,
        flush=True,
    )
    with connection:
        status, why = pump(connection, stdin_fd, stdout_fd)
    print(f"\r\norbital-codex: {why}", file=notices, flush=True)
    return status


def pump(connection: socket.socket, stdin_fd: int, stdout_fd: int) -> tuple[int, str]:
    """Pump an attached *connection* until detached or ended: ``(status, why)``. A terminal
    *stdin_fd* is raw meanwhile and restored after; the window's resizes are sent as long as
    this runs in the main thread (where ``SIGWINCH`` can be caught)."""
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_write, False)
    ended = threading.Event()
    reasons: list[str] = []
    saved = termios.tcgetattr(stdin_fd) if os.isatty(stdin_fd) else None
    previous: Any = None
    catches_resize = threading.current_thread() is threading.main_thread()

    def wake(signal_byte: bytes) -> None:
        with contextlib.suppress(BlockingIOError, OSError):
            os.write(wake_write, signal_byte)

    def on_resize(signum: int, frame: FrameType | None) -> None:
        wake(b"w")

    def output() -> None:
        try:
            while True:
                frame = read_frame(connection)
                if frame is None:
                    reasons.append("the relay closed the attach stream")
                    return
                kind, payload = frame
                if kind == OUTPUT:
                    _write_all(stdout_fd, payload)
                elif kind == ENDED:
                    _write_all(stdout_fd, ended_notice(payload))
        except (OSError, ProxyError) as exc:
            reasons.append(f"the attach stream failed ({exc})")
        finally:
            ended.set()
            wake(b"x")

    reader = threading.Thread(target=output, name="attach-output", daemon=True)
    try:
        if saved is not None:
            tty.setraw(stdin_fd)
        if catches_resize:
            previous = signal.signal(signal.SIGWINCH, on_resize)
        reader.start()
        while True:
            ready, _, _ = select.select([stdin_fd, wake_read], [], [])
            if wake_read in ready:
                woken = os.read(wake_read, 64)
                if ended.is_set():
                    return EXIT_FAILED, reasons[0] if reasons else "the attach stream ended"
                if b"w" in woken:
                    size = terminal_size(stdout_fd)
                    if size is not None:
                        send_frame(connection, RESIZE, WINDOW_SIZE.pack(*size))
            if stdin_fd in ready:
                try:
                    data = os.read(stdin_fd, READ_BYTES)
                except OSError:  # the terminal went away (EIO after a hangup)
                    data = b""
                head, key, _ = data.partition(DETACH_KEY)
                if head:
                    send_frame(connection, INPUT, head)
                if key or not data:
                    with contextlib.suppress(OSError):
                        send_frame(connection, DETACH)
                    return EXIT_DETACHED, "detached" if key else "the terminal went away"
    except OSError as exc:
        return EXIT_FAILED, f"the attach stream failed ({exc})"
    finally:
        if catches_resize and previous is not None:
            signal.signal(signal.SIGWINCH, previous)
        if saved is not None:
            with contextlib.suppress(termios.error):
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, saved)
        with contextlib.suppress(OSError):
            connection.shutdown(socket.SHUT_RDWR)
        if reader.is_alive():
            reader.join(timeout=5)
        if not reader.is_alive():  # else it may still wake the pipe: never a reused descriptor
            os.close(wake_read)
            os.close(wake_write)


def ended_notice(payload: bytes) -> bytes:
    """The line shown in the stream when the TUI ended. An ``ENDED`` frame's payload names its
    status and whether the relay starts it again: not when the relay stopped it, at a handoff
    to the probe or at its own stop."""
    try:
        document = json.loads(payload)
        status, restarts = document.get("returncode"), document.get("restarts") is not False
    except (ValueError, AttributeError):
        status, restarts = None, True
    shown = "unknown" if status is None else str(status)
    if restarts:
        text = f"the Codex TUI ended (status {shown}); the relay starts it again."
    else:
        text = (
            f"the relay stopped the Codex TUI (status {shown}); it starts it again after a "
            "handoff to the TUI or when the relay starts again."
        )
    return f"\r\n[orbital-codex: {text} Detach with {DETACH_KEY_NAME}.]\r\n".encode()


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]
