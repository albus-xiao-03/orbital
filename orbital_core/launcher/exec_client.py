"""The exec client: Claude Code's shell commands, sent to the exec service (plan R1a 5.7, 7.4).

``CLAUDE_CODE_SHELL_PREFIX`` names this program (``<launch>/bin/orbital-exec``), so Claude Code
runs each Bash tool call, and every other command it starts through the prefix, as
``orbital-exec '<command>'``: the command line as one argument. :mod:`shell_shim` (``SHELL``)
and :mod:`git_shim` (``git``) forward through the same :func:`run`. Nothing runs in the launch
sandbox: the command runs in the worker sandbox, as the tool user, in the dispatch's cgroup,
under the dispatch's exec token (``ORBITAL_EXEC_TOKEN``) at ``ORBITAL_EXEC_URL``.

``POST /e1/run`` carries ``{"v": 1, "dispatch_id", "argv" | "shell", "cwd", "env"}`` with the
token as a bearer credential. The answer streams NDJSON frames: ``started``, then ``out`` and
``err`` (base64), then ``exit`` (``code``, ``signal``) or ``error`` (``code``, ``message``). The
client writes the frames to its own standard output and error as they arrive and exits with
the command's status (``128 + signal`` for a signal). A refusal, an unreachable service or a
broken stream exits :data:`EXIT_UNAVAILABLE` with the reason on standard error. Closing the
connection (this process ending, for example when Claude Code stops the command) ends the
command on the worker side.

Standard input is not forwarded: a command reads an empty input. No ``ORBITAL_`` variable, no
credential and nothing that changes how programs load reaches the worker side; only the
variables in :data:`FORWARDED` and ``LC_*`` do.
"""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import os
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

from orbital_core.bridges.utils import EXEC_PREFIX, join_path

PROTOCOL_VERSION = 1
RUN_PATH = join_path(EXEC_PREFIX, "run")
CONTROL_PATH = join_path(EXEC_PREFIX, "control")
EXTENSION_OPERATIONS = frozenset({"deadline_prepare", "deadline_commit"})
CONTROL_OPERATIONS = (
    frozenset({"suspend_token", "freeze_tools", "terminate_tools", "root_ended"})
    | EXTENSION_OPERATIONS
)
EXTENSION_FIELDS = frozenset({"decision_id", "old_deadline", "new_deadline"})
CONTROL_TIMEOUT_SECONDS = 2.0
URL_VARIABLE = "ORBITAL_EXEC_URL"
TOKEN_VARIABLE = "ORBITAL_EXEC_TOKEN"  # noqa: S105 - the variable's name, not a token
DISPATCH_VARIABLE = "ORBITAL_DISPATCH_ID"
SHELL_VARIABLE = "SHELL"
PREFIX_VARIABLE = "CLAUDE_CODE_SHELL_PREFIX"
WORKER_SHELL = "bash"
CONNECT_TIMEOUT_SECONDS = 10.0
READ_TIMEOUT_SECONDS = 24 * 3600.0
MAX_FRAME_BYTES = 8 * 1024 * 1024
EXIT_UNAVAILABLE = 126
EXIT_USAGE = 2
MAX_UNWRAP = 4

FORWARDED = frozenset(
    {
        "TERM",
        "LANG",
        "LANGUAGE",
        "TZ",
        "COLUMNS",
        "LINES",
        "NO_COLOR",
        "FORCE_COLOR",
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "GIT_EDITOR",
        "GIT_TERMINAL_PROMPT",
    }
)


class ExecUnavailableError(Exception):
    """The command could not be run at the exec service; the message says why."""


def main(argv: list[str] | None = None) -> int:
    """``orbital-exec COMMAND`` (one shell command line) or ``orbital-exec PROGRAM ARGS...``."""
    args = sys.argv[1:] if argv is None else argv
    if not args:
        _say("orbital-exec: usage: orbital-exec COMMAND | PROGRAM [ARGUMENT ...]")
        return EXIT_USAGE
    request = normalize(args, os.environ)
    return forward(request, os.environ)


def normalize(args: list[str], environ: dict[str, str] | Any) -> dict[str, Any]:
    """The command to run on the worker side: ``{"argv": [...]}`` or ``{"shell": "..."}``.

    A single argument is a shell command line. One that only wraps another call through the
    prefix (``'<prefix>' '<command>'``) is unwrapped, and one that starts with the shell shim
    (``SHELL``, a launch-side path) runs with the worker's shell instead, its arguments kept.
    """
    if len(args) > 1:
        return {"argv": _worker_argv(list(args), environ)}
    command = args[0]
    prefix = environ.get(PREFIX_VARIABLE) or ""
    shell = environ.get(SHELL_VARIABLE) or ""
    for _ in range(MAX_UNWRAP):
        try:
            tokens = shlex.split(command)
        except ValueError:
            return {"shell": command}
        if prefix and len(tokens) == 2 and tokens[0] == prefix:
            command = tokens[1]
            continue
        if shell and tokens and tokens[0] == shell:
            return {"argv": [WORKER_SHELL, *tokens[1:]]}
        return {"shell": command}
    return {"shell": command}


def _worker_argv(argv: list[str], environ: dict[str, str] | Any) -> list[str]:
    shell = environ.get(SHELL_VARIABLE) or ""
    if shell and argv and argv[0] == shell:
        return [WORKER_SHELL, *argv[1:]]
    return argv


def forwarded_environment(environ: dict[str, str] | Any) -> dict[str, str]:
    """The variables that reach the worker side (never ``ORBITAL_`` or credentials)."""
    return {
        name: value
        for name, value in environ.items()
        if (name in FORWARDED or name.startswith("LC_")) and isinstance(value, str)
    }


def forward(command: dict[str, Any], environ: dict[str, str] | Any) -> int:
    """Run *command* at the exec service and relay it; returns the exit status to use."""
    try:
        return _forward(command, environ, sys.stdout.buffer, sys.stderr.buffer)
    except ExecUnavailableError as exc:
        _say(f"orbital-exec: {exc}")
        return EXIT_UNAVAILABLE


def _forward(
    command: dict[str, Any], environ: dict[str, str] | Any, out: BinaryIO, err: BinaryIO
) -> int:
    url = environ.get(URL_VARIABLE) or ""
    token = environ.get(TOKEN_VARIABLE) or ""
    if not url or not token:
        raise ExecUnavailableError(f"{URL_VARIABLE} and {TOKEN_VARIABLE} must be set")
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        raise ExecUnavailableError(f"{URL_VARIABLE} must be an http:// URL")
    try:
        cwd: str | None = str(Path.cwd())
    except OSError:
        cwd = None
    body = {
        "v": PROTOCOL_VERSION,
        "dispatch_id": environ.get(DISPATCH_VARIABLE) or None,
        **command,
        "cwd": cwd,
        "env": forwarded_environment(environ),
    }
    data = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    connection = http.client.HTTPConnection(
        parts.hostname, parts.port or 80, timeout=CONNECT_TIMEOUT_SECONDS
    )
    try:
        try:
            connection.request(
                "POST",
                RUN_PATH,
                body=data,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/x-ndjson",
                },
            )
            if connection.sock is not None:
                connection.sock.settimeout(READ_TIMEOUT_SECONDS)
            response = connection.getresponse()
        except (OSError, http.client.HTTPException) as exc:
            raise ExecUnavailableError(f"the exec service cannot be reached ({exc})") from None
        if response.status != 200:
            raise ExecUnavailableError(_refusal(response))
        return _relay(response, out, err)
    finally:
        connection.close()


def _relay(response: http.client.HTTPResponse, out: BinaryIO, err: BinaryIO) -> int:
    while True:
        try:
            line = response.readline(MAX_FRAME_BYTES + 1)
        except (OSError, http.client.HTTPException) as exc:
            raise ExecUnavailableError(f"the command's stream broke ({exc})") from None
        if not line:
            raise ExecUnavailableError("the command's stream ended without its exit status")
        if len(line) > MAX_FRAME_BYTES:
            raise ExecUnavailableError("the exec service sent an oversized frame")
        try:
            frame = json.loads(line)
        except ValueError:
            raise ExecUnavailableError("the exec service sent an unreadable frame") from None
        if not isinstance(frame, dict):
            raise ExecUnavailableError("the exec service sent an unreadable frame")
        kind = frame.get("t")
        if kind in {"out", "err"}:
            try:
                chunk = base64.b64decode(frame.get("d") or "", validate=True)
            except ValueError:
                raise ExecUnavailableError("the exec service sent unreadable output") from None
            target = out if kind == "out" else err
            with contextlib.suppress(OSError, ValueError):
                target.write(chunk)
                target.flush()
        elif kind == "exit":
            return _status(frame)
        elif kind == "error":
            raise ExecUnavailableError(
                f"refused: {frame.get('code') or 'error'}: {frame.get('message') or ''}".rstrip()
            )
        elif kind != "started":
            raise ExecUnavailableError(f"the exec service sent an unknown frame {kind!r}")


def _status(frame: dict[str, Any]) -> int:
    code = frame.get("code")
    signal_number = frame.get("signal")
    if isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 255:
        return code
    if isinstance(signal_number, int) and not isinstance(signal_number, bool):
        return 128 + signal_number if 0 < signal_number < 128 else EXIT_UNAVAILABLE
    return EXIT_UNAVAILABLE


def _refusal(response: http.client.HTTPResponse) -> str:
    try:
        document = json.loads(response.read(64 * 1024) or b"{}")
    except (OSError, ValueError, http.client.HTTPException):
        document = {}
    error = document.get("error") if isinstance(document, dict) else None
    if isinstance(error, dict):
        return f"refused: {error.get('code')}: {error.get('message')}"
    return f"refused with HTTP {response.status}"


class ControlError(Exception):
    """A control request the exec service did not apply; the message says why."""


def control(
    url: str,
    token: str,
    operation: str,
    dispatch_id: str,
    *,
    timeout: float = CONTROL_TIMEOUT_SECONDS,
    fields: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The launcher's control path (section 7.4): one operation on the exec service, with
    the dispatch's exec control token, never through the host. An extension's
    ``deadline_prepare`` and ``deadline_commit`` carry *fields* (decision id, old and new
    deadline; D30). Returns the service's answer; raises :class:`ControlError` when it is
    refused or cannot be delivered."""
    if operation not in CONTROL_OPERATIONS:
        raise ControlError(f"unknown control operation {operation!r}")
    extra = dict(fields or {})
    if (operation in EXTENSION_OPERATIONS) != bool(extra) or set(extra) - EXTENSION_FIELDS:
        raise ControlError(f"{operation} carries {'the' if extra else 'no'} extension's fields")
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        raise ControlError("the exec URL must be an http:// URL")
    body = json.dumps(
        {"v": PROTOCOL_VERSION, "op": operation, "dispatch_id": dispatch_id, **extra},
        separators=(",", ":"),
    ).encode("utf-8")
    connection = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
    try:
        connection.request(
            "POST",
            CONTROL_PATH,
            body=body,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        raw = response.read(64 * 1024)
    except (OSError, http.client.HTTPException) as exc:
        raise ControlError(f"the exec service cannot be reached ({exc})") from None
    finally:
        connection.close()
    try:
        document = json.loads(raw or b"{}")
    except ValueError:
        document = {}
    if not isinstance(document, dict):
        document = {}
    if response.status != 200:
        error = document.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        raise ControlError(f"refused with HTTP {response.status} ({code or 'no code'})")
    return document


def _say(message: str) -> None:
    with contextlib.suppress(OSError, ValueError):
        sys.stderr.write(message + "\n")
        sys.stderr.flush()


if __name__ == "__main__":
    sys.exit(main())
