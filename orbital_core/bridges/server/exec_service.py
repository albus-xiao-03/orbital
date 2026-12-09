"""The exec service, ``/e1/`` on ``ORBITAL_EXEC_BIND:ORBITAL_EXEC_PORT`` (plan R1a 5.3, 7.4;
D17, D18, D29).

- ``POST /e1/run`` with ``Authorization: Bearer <exec token>``: one tool command,
  ``{"v": 1, "dispatch_id", "argv" | "shell", "cwd", "env"}``. It is refused before anything
  runs, with ``{"error": {"code", "message"}}``: ``401`` for a token that names no open
  dispatch or was suspended or closed, ``503 time_bound_unavailable`` without a time bound,
  ``409 cutoff_passed`` once the bound reaches the deadline minus m, ``400`` for a malformed
  request, ``411`` and ``413`` for its framing. Otherwise the answer is ``200`` and an NDJSON
  stream until the connection closes: ``started``, then ``out`` and ``err`` (base64) as the
  command writes them, then ``exit`` (``code``, ``signal``) or ``error`` (``code``,
  ``message``).
- ``POST /e1/control`` with ``Authorization: Bearer <control token>``: one operation of the
  launcher's, ``{"v": 1, "op", "dispatch_id"}`` (``suspend_token``, ``freeze_tools``,
  ``terminate_tools``, ``root_ended``), answered with the dispatch's state; an extension's
  ``deadline_prepare`` and ``deadline_commit`` also carry ``decision_id``, ``old_deadline`` and
  ``new_deadline`` (D30), answered with ``prepared`` or ``adopted`` and the reason.

Both tokens are per dispatch, and reach the executor only as digests (``open_tools``); the
executor key authorizes nothing here. A connection that closes before ``exit`` ends its
command, with everything the command started. Every answer carries the executor's boot-clock
time ``boot_ns``.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import socket
import threading
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any, cast
from urllib.parse import urlsplit

from orbital_core.bridges.executor.process_output import ENDED_DISCONNECTED
from orbital_core.bridges.executor.utils.claude_code_executor import ToolRequest
from orbital_core.bridges.executor.utils.process_runner import HelperFailure
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import is_uuid
from orbital_core.bridges.server.errors import ExecutorRefusalError
from orbital_core.bridges.server.json_request_handler import parse_content_length
from orbital_core.bridges.server.task_supervisor import (
    EXTENSION_OPERATIONS,
    DispatchTools,
    TaskSupervisor,
)
from orbital_core.bridges.server.utils import EXECUTOR_SERVICE, bearer_token
from orbital_core.bridges.utils import EXEC_PREFIX, decode_json_object, join_path

RUN_PATH = join_path(EXEC_PREFIX, "run")
CONTROL_PATH = join_path(EXEC_PREFIX, "control")
EXTENSION_FIELDS = frozenset({"decision_id", "old_deadline", "new_deadline"})
PROTOCOL_VERSION = 1
NDJSON_CONTENT_TYPE = "application/x-ndjson"
JSON_CONTENT_TYPE = "application/json; charset=utf-8"


class ExecServer(ThreadingHTTPServer):
    """A threading HTTP server for ``/e1/`` (IPv4 or IPv6); it binds on construction."""

    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        supervisor: TaskSupervisor,
        *,
        boot_clock: Callable[[], int],
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
    ) -> None:
        self.supervisor = supervisor
        self.boot_clock = boot_clock
        self.log = log
        self.max_request_bytes = max_request_bytes
        self.socket_timeout_seconds = socket_timeout_seconds
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, ExecRequestHandler)

    def server_bind(self) -> None:
        # Skip HTTPServer.server_bind, which does a reverse DNS lookup of the bind address.
        TCPServer.server_bind(self)
        self.server_name = str(self.server_address[0])
        self.server_port = int(self.server_address[1])

    @property
    def port(self) -> int:
        """The port the server is listening on."""
        return int(self.server_address[1])


class _Sink:
    """The exec client's stream: one NDJSON frame per write."""

    def __init__(self, handler: ExecRequestHandler) -> None:
        self._wfile = handler.wfile
        self._socket = cast(socket.socket, handler.connection)
        self._lock = threading.Lock()

    def frame(self, document: Mapping[str, Any]) -> None:
        data = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        with self._lock:
            self._wfile.write(data + b"\n")
            self._wfile.flush()

    def started(self, tool_id: str) -> None:
        self.frame({"t": "started", "tool_id": tool_id})

    def output(self, stream: str, data: bytes) -> None:
        self.frame({"t": stream, "d": base64.b64encode(data).decode("ascii")})

    def client_fd(self) -> int | None:
        try:
            return self._socket.fileno()
        except OSError:
            return None

    def client_gone(self) -> bool:
        """``True`` once the client closed its side (a zero-byte peek)."""
        try:
            peeked = self._socket.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except (BlockingIOError, InterruptedError):
            return False
        except OSError:
            return True
        return peeked == b""


class ExecRequestHandler(BaseHTTPRequestHandler):
    """Routes ``/e1/``: framing, the bearer token, then the run or the control operation."""

    protocol_version = "HTTP/1.0"
    server_version = EXECUTOR_SERVICE

    @property
    def exec_server(self) -> ExecServer:
        return cast(ExecServer, self.server)

    def setup(self) -> None:
        super().setup()
        self._streaming = False
        # A per-connection timeout, so a client that stops reading cannot hold a thread.
        self.connection.settimeout(self.exec_server.socket_timeout_seconds)

    def version_string(self) -> str:
        return EXECUTOR_SERVICE

    def log_message(self, format: str, *args: Any) -> None:
        self.exec_server.log.debug("exec %s", format % args)

    def do_POST(self) -> None:
        try:
            self._handle()
        except ExecutorRefusalError as refusal:
            self._refuse(refusal.status, refusal.code, str(refusal))
        except Exception:
            self.exec_server.log.exception("the exec service failed a request")
            self._refuse(
                503,
                ErrorCode.EXECUTOR_UNAVAILABLE,
                "The exec service failed unexpectedly while handling the request.",
            )

    def do_GET(self) -> None:
        self._refuse(405, ErrorCode.INVALID_REQUEST, "Only POST is served here.")

    def do_PUT(self) -> None:
        self.do_GET()

    def do_DELETE(self) -> None:
        self.do_GET()

    def do_PATCH(self) -> None:
        self.do_GET()

    def _handle(self) -> None:
        target = self.path
        if target.startswith(("http://", "https://")):
            target = urlsplit(target).path or "/"
        path = target.split("?", 1)[0]
        if path not in (RUN_PATH, CONTROL_PATH):
            raise ExecutorRefusalError(404, ErrorCode.INVALID_REQUEST, "No such path here.")
        token = bearer_token(self.headers.get("Authorization"))
        if token is None:
            raise ExecutorRefusalError(
                401, ErrorCode.UNAUTHORIZED, "A dispatch's token is needed (Bearer)."
            )
        if path == RUN_PATH:
            dispatch = self.exec_server.supervisor.authorize(token, None)
            self._run(dispatch, self._body())
        else:
            self._control(token, self._body())

    def _body(self) -> dict[str, Any]:
        if self.headers.get("Transfer-Encoding"):
            raise ExecutorRefusalError(
                411, ErrorCode.INVALID_REQUEST, "The body needs a Content-Length."
            )
        try:
            length = parse_content_length(self.headers.get("Content-Length"))
        except ValueError as exc:
            raise ExecutorRefusalError(400, ErrorCode.INVALID_REQUEST, str(exc)) from None
        if length is None:
            raise ExecutorRefusalError(
                411, ErrorCode.INVALID_REQUEST, "The body needs a Content-Length."
            )
        if length > self.exec_server.max_request_bytes:
            raise ExecutorRefusalError(
                413, ErrorCode.PAYLOAD_TOO_LARGE, "The request is larger than the service takes."
            )
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ExecutorRefusalError(400, ErrorCode.INVALID_REQUEST, "The body is incomplete.")
        try:
            return decode_json_object(raw)
        except ValueError as exc:
            raise ExecutorRefusalError(400, ErrorCode.INVALID_REQUEST, f"{exc}.") from None

    def _run(self, dispatch: DispatchTools, document: dict[str, Any]) -> None:
        supervisor = self.exec_server.supervisor
        try:
            request = ToolRequest.from_dict(document)
        except ValueError as exc:
            raise ExecutorRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"The command is invalid: {exc}."
            ) from None
        if request.dispatch_id is not None and request.dispatch_id != dispatch.dispatch_id:
            raise ExecutorRefusalError(
                401, ErrorCode.UNAUTHORIZED, "The exec token belongs to another dispatch."
            )
        prepared = supervisor.prepare(dispatch, request)
        self._streaming = True
        sink = _Sink(self)
        # A client already gone shows when the command starts, which ends it at once.
        with contextlib.suppress(OSError):
            self.send_response(200)
            self.send_header("Content-Type", NDJSON_CONTENT_TYPE)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.flush()
        result = supervisor.execute(prepared, sink)
        try:
            if isinstance(result, HelperFailure):
                status = result.exit_status
                if status is not None:
                    sink.output("err", f"orbital-exec: {result.error}\n".encode())
                    sink.frame({"t": "exit", "code": status, "signal": None})
                else:
                    sink.frame(
                        {
                            "t": "error",
                            "code": ErrorCode.EXECUTOR_FAILED.value,
                            "message": f"the command could not start ({result.step}): "
                            f"{result.error}",
                        }
                    )
            elif result.ended_by != ENDED_DISCONNECTED:
                sink.frame({"t": "exit", "code": result.exit_code, "signal": result.signal})
        except (OSError, ValueError):
            return

    def _control(self, token: str, document: dict[str, Any]) -> None:
        version = document.get("v")
        operation = document.get("op")
        dispatch_id = document.get("dispatch_id")
        allowed = {"v", "op", "dispatch_id"}
        if operation in EXTENSION_OPERATIONS:
            allowed |= EXTENSION_FIELDS
        if (
            isinstance(version, bool)
            or version != PROTOCOL_VERSION
            or not isinstance(operation, str)
            or not is_uuid(dispatch_id)
            or set(document) - allowed
        ):
            raise ExecutorRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A control request is {v: 1, op, dispatch_id}; an extension's also carries "
                "decision_id, old_deadline and new_deadline.",
            )
        fields = {key: document[key] for key in EXTENSION_FIELDS if key in document}
        answer = self.exec_server.supervisor.control(
            token, operation, str(dispatch_id), fields or None
        )
        self._json(200, {"v": PROTOCOL_VERSION, **answer})

    def _json(self, status: int, document: Mapping[str, Any]) -> None:
        body = json.dumps(
            {**document, "boot_ns": self.exec_server.boot_clock()},
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", JSON_CONTENT_TYPE)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            return

    def _refuse(self, status: int, code: ErrorCode, message: str) -> None:
        if getattr(self, "_streaming", False):
            # The stream has begun: the refusal is its last frame.
            with contextlib.suppress(OSError, ValueError):
                _Sink(self).frame({"t": "error", "code": code.value, "message": message})
            return
        self.close_connection = True
        self._json(status, {"error": {"code": code.value, "message": message}})
