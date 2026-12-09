"""ORBITAL's hook command: one call of a session gate (plan R1a 5.7, 8.2; D5, D28, D32).

Claude Code runs it as a managed hook in exec form, which runs without the shell prefix, so it
runs in the launch sandbox as ``claude-run``, under the launch's Landlock ruleset:
``<python> -I <release copy>/orbital_core/launcher/hook_command.py <event>``. It uses the
standard library only and imports nothing else, so it starts quickly and loads nothing from
the project tree.

It reads the hook's JSON from standard input, sends one line ``{"v": 1, "event", "dispatch_id",
"payload"}`` to the launcher's gate socket (``ORBITAL_GATE_SOCKET``), and reads one line back,
``{"v": 1, "decision": "allow" | "block", "reason", "output"}``. The launcher identifies the
caller by its peer credentials, never by what the line says.

- ``allow``: exit 0. Nothing is printed unless the gate sent a JSON ``output`` object: plain
  output of a ``SessionStart`` or ``UserPromptSubmit`` hook would be added to the context.
- ``block``: the reason on standard error, exit 2 (documented to block the prompt, the tool
  call or the compaction).
- No answer within :data:`ANSWER_TIMEOUT_SECONDS`, an unreachable socket, an unreadable answer
  or an unreadable payload: for the gating events, the same as ``block``. For the events that
  only record (``InstructionsLoaded`` among them), exit 0, since exit 2 on ``Stop`` or
  ``SubagentStop`` would make Claude Code continue the turn: their record is missing, and the
  launcher treats a missing record as no evidence.

Each of ORBITAL's hooks is also configured with ``onFailure: "block"`` and a 5 s timeout, so a
crash of this command, or one that cannot start, blocks as exit 2 does.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import time
from typing import Any

PROTOCOL_VERSION = 1
SOCKET_VARIABLE = "ORBITAL_GATE_SOCKET"
DISPATCH_VARIABLE = "ORBITAL_DISPATCH_ID"
ANSWER_TIMEOUT_SECONDS = 3.0
MAX_PAYLOAD_BYTES = 16 * 1024 * 1024
MAX_ANSWER_BYTES = 1024 * 1024
MAX_SUN_PATH = 107
EXIT_ALLOW = 0
EXIT_BLOCK = 2

# The events whose exit 2 blocks what they gate; the others only record.
GATING_EVENTS = frozenset({"UserPromptSubmit", "PreToolUse", "PostToolUse", "PreCompact"})
EVENTS = GATING_EVENTS | frozenset(
    {
        "SessionStart",
        "SessionEnd",
        "Stop",
        "StopFailure",
        "SubagentStart",
        "SubagentStop",
        "ConfigChange",
        "InstructionsLoaded",
        "CwdChanged",
        "WorktreeCreate",
        "Notification",
    }
)


class GateUnavailableError(Exception):
    """The gate could not be asked, or its answer could not be read."""


def main(argv: list[str] | None = None) -> int:
    """Run one hook call; returns the exit code Claude Code acts on."""
    args = sys.argv[1:] if argv is None else argv
    event = args[0] if len(args) == 1 else None
    try:
        if event is None or event not in EVENTS:
            raise GateUnavailableError(f"usage: hook_command.py EVENT (one of {sorted(EVENTS)})")
        payload = _read_payload(sys.stdin.buffer)
        named = payload.get("hook_event_name")
        if named is not None and named != event:
            raise GateUnavailableError(f"the payload names {named!r}, the hook {event!r}")
        path = os.environ.get(SOCKET_VARIABLE, "")
        if not path:
            raise GateUnavailableError(f"{SOCKET_VARIABLE} is not set")
        request = {
            "v": PROTOCOL_VERSION,
            "event": event,
            "dispatch_id": os.environ.get(DISPATCH_VARIABLE) or None,
            "payload": payload,
        }
        answer = ask(path, request, timeout=ANSWER_TIMEOUT_SECONDS)
    except GateUnavailableError as exc:
        _say(f"ORBITAL gate unavailable: {exc}")
        return EXIT_BLOCK if event is None or event in GATING_EVENTS else EXIT_ALLOW
    if answer["decision"] == "allow":
        output = answer.get("output")
        if isinstance(output, dict):
            sys.stdout.write(json.dumps(output, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        return EXIT_ALLOW
    _say(f"ORBITAL gate: {answer.get('reason') or 'refused'}")
    return EXIT_BLOCK


def ask(path: str, request: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    """Send *request* to the gate socket at *path* and return its validated answer."""
    deadline = time.monotonic() + timeout
    line = json.dumps(request, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if b"\n" in line:  # pragma: no cover - json.dumps escapes every newline
        raise GateUnavailableError("the request cannot be framed")
    with _connect(path, deadline) as connection:
        try:
            connection.settimeout(_remaining(deadline))
            connection.sendall(line + b"\n")
            raw = _read_line(connection, deadline)
        except (OSError, ValueError) as exc:
            raise GateUnavailableError(f"the gate did not answer ({exc})") from None
    try:
        answer = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise GateUnavailableError("the gate's answer is not JSON") from None
    if (
        not isinstance(answer, dict)
        or answer.get("v") != PROTOCOL_VERSION
        or answer.get("decision") not in {"allow", "block"}
    ):
        raise GateUnavailableError("the gate's answer is malformed")
    reason = answer.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise GateUnavailableError("the gate's answer has a malformed reason")
    return answer


def _read_payload(stream: Any) -> dict[str, Any]:
    raw = stream.read(MAX_PAYLOAD_BYTES + 1)
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise GateUnavailableError("the hook payload is too large")
    try:
        payload = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except (UnicodeDecodeError, ValueError):
        raise GateUnavailableError("the hook payload is not JSON") from None
    if not isinstance(payload, dict):
        raise GateUnavailableError("the hook payload is not a JSON object")
    return payload


def _connect(path: str, deadline: float) -> socket.socket:
    """A connected stream socket; a path longer than ``sun_path`` holds is reached through
    an ``O_PATH`` descriptor of its directory."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    directory_fd: int | None = None
    try:
        target = path
        if len(os.fsencode(path)) > MAX_SUN_PATH:
            directory, name = os.path.split(path)
            directory_fd = os.open(directory, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            target = f"/proc/self/fd/{directory_fd}/{name}"
        connection.settimeout(_remaining(deadline))
        connection.connect(target)
    except (OSError, ValueError) as exc:
        connection.close()
        raise GateUnavailableError(f"the gate socket {path} cannot be reached ({exc})") from None
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
    return connection


def _read_line(connection: socket.socket, deadline: float) -> bytes:
    data = bytearray()
    while True:
        connection.settimeout(_remaining(deadline))
        chunk = connection.recv(65536)
        if not chunk:
            raise ValueError("the connection closed before a full answer")
        data += chunk
        end = data.find(b"\n")
        if end >= 0:
            return bytes(data[:end])
        if len(data) > MAX_ANSWER_BYTES:
            raise ValueError("the answer is too large")


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise ValueError("timed out")
    return left


def _say(message: str) -> None:
    with contextlib.suppress(OSError, ValueError):
        sys.stderr.write(message + "\n")
        sys.stderr.flush()


if __name__ == "__main__":
    sys.exit(main())
