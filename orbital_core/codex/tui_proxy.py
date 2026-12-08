"""The TUI proxy and its thread lock: the genuine Codex TUI attached to thread C, and only C.

You attach the TUI with ``codex --remote unix://<path> resume C``. Codex 0.172.0 speaks
WebSocket on a ``unix://`` remote (``GET /rpc``) and refuses ``--remote-auth-token-env`` there
(measured), so the attach token cannot travel as a bearer token: ``orbital-codex
attach-token`` asks the relay, over its attach socket, for a one-time code, and the code is the
name of a one-time proxy socket (``<state>/proxy/tui-<code>.sock``) that admits one connection
and is removed when it is accepted or when the code expires. Both sockets are ``0600`` in the
relay's ``0700`` state directory, and both check the peer's user (``SO_PEERCRED``): only the
relay's own user, or root, can attach. Without the protected relay profile (S-0b) a process of
that same user can obtain a code too (K10); the boundary is that profile.

For each TUI connection the proxy opens its own connection to the app-server under the relay's
capability token and forwards the TUI's JSON-RPC both ways, except what would move the TUI off
thread C: ``thread/start`` and ``thread/fork`` always; any request naming a thread other than C
or one of C's subagent threads; ``thread/archive`` and ``thread/delete`` of C itself; and a
detached ``review/start``, which starts another thread. A refused request is answered with a
JSON-RPC error and never reaches the app-server. The proxy never grants compression, so every
message stays readable to it. Approvals reach the TUI unchanged: in R1a you answer them there.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import logging
import os
import secrets
import socket
import stat
import struct
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.utils import format_time, utc_now
from orbital_core.codex.websocket_client import (
    CLOSE_PROTOCOL_ERROR,
    MAX_MESSAGE_BYTES,
    WebSocket,
    WebSocketError,
    accept_key,
    connect,
    header_tokens,
    read_head,
)

LOG = logging.getLogger(__name__)

ALWAYS_REFUSED = frozenset({"thread/start", "thread/fork"})
REFUSED_ON_THREAD_C = frozenset({"thread/archive", "thread/delete"})
JSONRPC_INVALID_REQUEST = -32600
HANDSHAKE_SECONDS = 10.0
ATTACH_REQUEST_BYTES = 4096
MAX_OPEN_GRANTS = 4
ATTACH_CODE_REQUEST = "attach_token"

Upstream = Callable[[], tuple[str, str]]


class ProxyError(Exception):
    """The proxy cannot serve (its socket cannot be created, or the app-server is down)."""


class ThreadLock:
    """Which threads a TUI may name: thread C and the subagent threads under it."""

    def __init__(self, codex_thread_id: str) -> None:
        self.codex_thread_id = codex_thread_id
        self._allowed = {codex_thread_id}
        self._lock = threading.Lock()

    def allows(self, thread_id: object) -> bool:
        with self._lock:
            return isinstance(thread_id, str) and thread_id in self._allowed

    def refusal(self, method: str, params: Mapping[str, Any]) -> str | None:
        """Why *method* with *params* is refused, or ``None`` if it may pass."""
        if method in ALWAYS_REFUSED:
            return f"{method} would leave thread {self.codex_thread_id}"
        thread_id = params.get("threadId")
        if thread_id is not None and not self.allows(thread_id):
            return f"{method} names thread {thread_id}, not {self.codex_thread_id}"
        if method in REFUSED_ON_THREAD_C and thread_id == self.codex_thread_id:
            return f"{method} would end thread {self.codex_thread_id}"
        if method == "review/start" and params.get("delivery") == "detached":
            return "a detached review starts another thread"
        return None

    def learn(self, message: Mapping[str, Any]) -> None:
        """Add the subagent threads a message from the app-server shows under allowed ones."""
        threads: list[object] = []
        params = message.get("params")
        if isinstance(params, Mapping):
            threads.append(params.get("thread"))
        result = message.get("result")
        if isinstance(result, Mapping):
            threads.append(result.get("thread"))
            data = result.get("data")
            if isinstance(data, list):
                threads.extend(data)
        with self._lock:
            for thread in threads:
                if not isinstance(thread, Mapping):
                    continue
                child = thread.get("id")
                parent = thread.get("parentThreadId")
                if isinstance(child, str) and isinstance(parent, str) and parent in self._allowed:
                    self._allowed.add(child)


@dataclass(frozen=True, slots=True)
class AttachGrant:
    """A one-time code and the socket it names."""

    code: str
    path: Path
    expires_at: datetime

    @property
    def url(self) -> str:
        return f"unix://{self.path}"


def peer_uid(connection: socket.socket) -> int | None:
    """The user id of a Unix socket's peer (``SO_PEERCRED``)."""
    try:
        raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return None
    return int(struct.unpack("3i", raw)[1])


def peer_allowed(connection: socket.socket) -> bool:
    """``True`` for the relay's own user and for root."""
    uid = peer_uid(connection)
    return uid is not None and uid in (os.geteuid(), 0)


def bind_private_socket(path: Path) -> socket.socket:
    """A listening Unix socket at *path*, mode ``0600``; a stale socket of ours is replaced,
    anything else at the path is refused."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        info = None
    if info is not None:
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise ProxyError(f"{path} exists and is not a socket of this user")
        path.unlink()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.umask(0o177)
    try:
        listener.bind(str(path))
    except OSError as exc:
        listener.close()
        raise ProxyError(f"cannot create {path} ({exc})") from None
    finally:
        os.umask(previous)
    path.chmod(0o600)
    listener.listen(8)
    return listener


def accept_websocket(connection: socket.socket) -> WebSocket:
    """The server side of a WebSocket handshake on *connection*; no extension is granted."""
    connection.settimeout(HANDSHAKE_SECONDS)
    head, rest = read_head(connection)
    parts = head.start_line.split(" ")
    key = head.header("sec-websocket-key")
    try:
        key_bytes = base64.b64decode(key, validate=True)
    except (binascii.Error, ValueError):
        key_bytes = b""
    if (
        len(parts) != 3
        or parts[0] != "GET"
        or parts[2] != "HTTP/1.1"
        or head.header("upgrade").lower() != "websocket"
        or "upgrade" not in header_tokens(head.header("connection"))
        or head.header("sec-websocket-version") != "13"
        or len(key_bytes) != 16
    ):
        with contextlib.suppress(OSError):
            connection.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        raise WebSocketError("not a WebSocket upgrade")
    answer = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key(key)}\r\n"
        f"x-codex-websocket-max-unfragmented-message-bytes: {MAX_MESSAGE_BYTES}\r\n\r\n"
    )
    try:
        connection.sendall(answer.encode("ascii"))
    except OSError as exc:
        raise WebSocketError(f"the handshake failed ({exc})") from None
    connection.settimeout(None)
    return WebSocket(connection, client=False, buffered=rest)


class TuiProxy:
    """One-time proxy sockets for the genuine TUI, each forwarding under the thread lock."""

    def __init__(
        self,
        proxy_dir: Path,
        lock: ThreadLock,
        upstream: Upstream,
        *,
        grant_seconds: int = 600,
    ) -> None:
        self.proxy_dir = proxy_dir
        self.lock = lock
        self._upstream = upstream
        self._grant_seconds = grant_seconds
        self._guard = threading.Lock()
        self._listeners: dict[str, socket.socket] = {}
        self._sessions: set[WebSocket] = set()
        self._closed = False

    def prepare(self) -> None:
        """Create the proxy directory (``0700``) and remove sockets an earlier run left."""
        self.proxy_dir.mkdir(mode=0o700, exist_ok=True)
        self.proxy_dir.chmod(0o700)
        for leftover in self.proxy_dir.glob("tui-*.sock"):
            info = leftover.lstat()
            if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid():
                leftover.unlink()

    def grant(self) -> AttachGrant:
        """A fresh one-time code and its socket, valid until it is used or expires."""
        with self._guard:
            if self._closed:
                raise ProxyError("the proxy is closed")
            if len(self._listeners) >= MAX_OPEN_GRANTS:
                raise ProxyError("too many attach codes are open; use one or let them expire")
            code = secrets.token_hex(16)
            path = self.proxy_dir / f"tui-{code}.sock"
            listener = bind_private_socket(path)
            self._listeners[code] = listener
        grant = AttachGrant(code, path, utc_now() + timedelta(seconds=self._grant_seconds))
        threading.Thread(
            target=self._await_tui, args=(grant, listener), name="tui-proxy-grant", daemon=True
        ).start()
        LOG.info("attach code issued (expires %s)", format_time(grant.expires_at))
        return grant

    def close(self) -> None:
        """Close every open code and every attached TUI."""
        with self._guard:
            self._closed = True
            listeners = list(self._listeners.items())
            self._listeners.clear()
            sessions = list(self._sessions)
        for code, listener in listeners:
            self._discard(code, listener)
        for session in sessions:
            session.close()

    def _discard(self, code: str, listener: socket.socket) -> None:
        listener.close()
        path = self.proxy_dir / f"tui-{code}.sock"
        with contextlib.suppress(FileNotFoundError):
            path.unlink()

    def _await_tui(self, grant: AttachGrant, listener: socket.socket) -> None:
        listener.settimeout(self._grant_seconds)
        try:
            connection, _ = listener.accept()
        except OSError:
            connection = None
        with self._guard:
            self._listeners.pop(grant.code, None)
        self._discard(grant.code, listener)
        if connection is None:
            LOG.info("attach code expired unused")
            return
        if not peer_allowed(connection):
            LOG.warning("a connection from another user was refused at the TUI proxy")
            connection.close()
            return
        self._serve(connection)

    def _serve(self, connection: socket.socket) -> None:
        try:
            tui = accept_websocket(connection)
        except WebSocketError as exc:
            LOG.info("TUI handshake failed: %s", exc)
            connection.close()
            return
        try:
            url, token = self._upstream()
            app_server = connect(url, headers={"Authorization": f"Bearer {token}"})
        except (ProxyError, WebSocketError) as exc:
            LOG.warning("the TUI cannot be attached: the app-server is unavailable (%s)", exc)
            tui.close(1011, "the app-server is unavailable")
            return
        with self._guard:
            if self._closed:
                tui.close()
                app_server.close()
                return
            self._sessions.update((tui, app_server))
        LOG.info("TUI attached through the proxy")
        downstream = threading.Thread(
            target=self._pump_down, args=(app_server, tui), name="tui-proxy-down", daemon=True
        )
        downstream.start()
        try:
            self._pump_up(tui, app_server)
        finally:
            tui.close()
            app_server.close()
            downstream.join(timeout=5)
            with self._guard:
                self._sessions.discard(tui)
                self._sessions.discard(app_server)
            LOG.info("TUI detached")

    def _pump_up(self, tui: WebSocket, app_server: WebSocket) -> None:
        """TUI to app-server, under the thread lock."""
        while True:
            try:
                text = tui.receive()
            except WebSocketError:
                return
            if text is None:
                return
            verdict = self.check(text)
            try:
                if verdict.reply is not None:
                    tui.send_text(verdict.reply)
                if verdict.close:
                    tui.close(CLOSE_PROTOCOL_ERROR, "not a JSON-RPC message")
                    return
                if verdict.forward:
                    app_server.send_text(text)
            except WebSocketError:
                return

    def _pump_down(self, app_server: WebSocket, tui: WebSocket) -> None:
        """App-server to TUI, unchanged; subagent threads are learned on the way."""
        while True:
            try:
                text = app_server.receive()
            except WebSocketError:
                break
            if text is None:
                break
            try:
                message = json.loads(text)
            except ValueError:
                message = None
            if isinstance(message, dict):
                self.lock.learn(message)
            try:
                tui.send_text(text)
            except WebSocketError:
                break
        tui.close()

    def check(self, text: str) -> Verdict:
        """What to do with one message from the TUI."""
        try:
            message = json.loads(text)
        except ValueError:
            return Verdict(forward=False, reply=None, close=True)
        if not isinstance(message, dict):
            return Verdict(forward=False, reply=None, close=True)
        method = message.get("method")
        if not isinstance(method, str):
            return Verdict(forward=True, reply=None, close=False)
        params = message.get("params")
        reason = self.lock.refusal(method, params if isinstance(params, dict) else {})
        if reason is None:
            return Verdict(forward=True, reply=None, close=False)
        LOG.warning("TUI proxy refused %s: %s", method, reason)
        if "id" not in message:
            return Verdict(forward=False, reply=None, close=False)
        thread = self.lock.codex_thread_id
        reply = {
            "id": message["id"],
            "error": {
                "code": JSONRPC_INVALID_REQUEST,
                "message": f"ORBITAL keeps this TUI on thread {thread}: {reason}.",
            },
        }
        return Verdict(forward=False, reply=json.dumps(reply), close=False)


@dataclass(frozen=True, slots=True)
class Verdict:
    """Forward the message, answer it (``reply``), or close the connection."""

    forward: bool
    reply: str | None
    close: bool


class AttachServer:
    """The attach socket: ``orbital-codex attach-token`` asks it for a one-time code."""

    def __init__(self, path: Path, proxy: TuiProxy) -> None:
        self.path = path
        self._proxy = proxy
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._listener = bind_private_socket(self.path)
        self._thread = threading.Thread(target=self._serve, name="attach-socket", daemon=True)
        self._thread.start()

    def close(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.close()
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()

    def _serve(self) -> None:
        while True:
            listener = self._listener
            if listener is None:
                return
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            with connection:
                self._answer(connection)

    def _answer(self, connection: socket.socket) -> None:
        if not peer_allowed(connection):
            LOG.warning("a connection from another user was refused at the attach socket")
            return
        connection.settimeout(5.0)
        data = b""
        try:
            while b"\n" not in data and len(data) <= ATTACH_REQUEST_BYTES:
                chunk = connection.recv(1024)
                if not chunk:
                    break
                data += chunk
            request = json.loads(data.split(b"\n", 1)[0] or b"null")
        except (OSError, ValueError):
            request = None
        if not isinstance(request, dict) or request.get("request") != ATTACH_CODE_REQUEST:
            answer: dict[str, Any] = {"error": "unknown request"}
        else:
            try:
                grant = self._proxy.grant()
            except ProxyError as exc:
                answer = {"error": str(exc)}
            else:
                thread = self._proxy.lock.codex_thread_id
                answer = {
                    "code": grant.code,
                    "url": grant.url,
                    "codex_thread_id": thread,
                    "expires_at": format_time(grant.expires_at),
                    "command": f"codex --remote {grant.url} resume {thread}",
                }
        with contextlib.suppress(OSError):
            connection.sendall((json.dumps(answer) + "\n").encode("utf-8"))


def request_attach_token(path: Path, timeout_seconds: float = 10.0) -> dict[str, Any]:
    """Ask the relay at attach socket *path* for a one-time code (``orbital-codex
    attach-token``); raises :class:`ProxyError`."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(timeout_seconds)
    try:
        connection.connect(str(path))
        connection.sendall((json.dumps({"request": ATTACH_CODE_REQUEST}) + "\n").encode())
        data = b""
        while b"\n" not in data and len(data) <= ATTACH_REQUEST_BYTES:
            chunk = connection.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError as exc:
        raise ProxyError(f"the relay's attach socket {path} is unavailable ({exc})") from None
    finally:
        connection.close()
    try:
        answer = json.loads(data.split(b"\n", 1)[0])
    except ValueError:
        raise ProxyError("the relay's answer is not readable") from None
    if not isinstance(answer, dict):
        raise ProxyError("the relay's answer is not readable")
    if "error" in answer:
        raise ProxyError(f"the relay refused: {answer['error']}")
    return answer
