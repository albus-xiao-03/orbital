"""The relay's own JSON-RPC connection to its app-server on thread C (plan R1a 5.7).

Each connection is one *incarnation* (a fresh UUID): ``initialize``, the ``initialized``
notification, then ``thread/resume`` of thread C, so the app-server sends this connection
thread C's notifications, whichever connection (the TUI's, through the proxy) started the
turn. Every notification goes to the relay's handler with the incarnation it arrived on, which
is what an attestation records.

The relay answers no approval and no input request: those belong to you, in the TUI. It
declines ``attestation/generate`` (Codex's own client attestation, unrelated to ORBITAL's).
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from orbital_core.codex.utils import RELAY_SERVICE, RELEASE
from orbital_core.codex.websocket_client import WebSocket, WebSocketError, connect

LOG = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30.0
DECLINED_SERVER_REQUESTS = frozenset({"attestation/generate"})
JSONRPC_METHOD_NOT_FOUND = -32601

NotificationHandler = Callable[[str, str, Mapping[str, Any]], None]


class AppServerLinkError(Exception):
    """The connection failed, or the app-server refused a request (*code*, if it answered)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class AppServerLink:
    """One connection to the app-server, resumed on thread C; :meth:`open` to start it."""

    def __init__(
        self,
        codex_thread_id: str,
        on_notification: NotificationHandler,
        *,
        on_closed: Callable[[str], None] | None = None,
    ) -> None:
        self.codex_thread_id = codex_thread_id
        self._on_notification = on_notification
        self._on_closed = on_closed
        self._socket: WebSocket | None = None
        self._incarnation: str | None = None
        self._next_id = 1
        self._pending: dict[int, dict[str, Any] | None] = {}
        self._lock = threading.Condition()
        self._reader: threading.Thread | None = None
        self._ready: str | None = None
        self.thread_document: dict[str, Any] | None = None

    @property
    def incarnation(self) -> str | None:
        """The current connection's incarnation, or ``None`` when not connected."""
        return self._incarnation if self.connected else None

    @property
    def connected(self) -> bool:
        """``True`` once the connection has resumed thread C (so it receives C's items), and
        until it closes."""
        socket = self._socket
        return (
            socket is not None
            and not socket.closed
            and self._ready is not None
            and self._ready == self._incarnation
        )

    def open(
        self,
        url: str,
        token: str,
        *,
        incarnation: str | None = None,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> str:
        """Connect with the capability token, initialize and resume thread C; the connection's
        incarnation (*incarnation*, recorded by the caller before any notification can name
        it, or a fresh one). Raises :class:`AppServerLinkError`."""
        self.close()
        try:
            socket = connect(
                url,
                headers={"Authorization": f"Bearer {token}"},
                timeout_seconds=timeout_seconds,
            )
        except WebSocketError as exc:
            raise AppServerLinkError(f"cannot connect to the app-server ({exc})") from None
        incarnation = incarnation or str(uuid.uuid4())
        with self._lock:
            self._socket = socket
            self._incarnation = incarnation
            self._pending.clear()
        self._reader = threading.Thread(
            target=self._read, args=(socket, incarnation), name="app-server-link", daemon=True
        )
        self._reader.start()
        try:
            self.request(
                "initialize",
                {
                    "clientInfo": {
                        "name": RELAY_SERVICE,
                        "title": "ORBITAL relay",
                        "version": RELEASE,
                    }
                },
                timeout_seconds=timeout_seconds,
            )
            self.notify("initialized")
            resumed = self.request(
                "thread/resume",
                {"threadId": self.codex_thread_id},
                timeout_seconds=timeout_seconds,
            )
        except AppServerLinkError:
            self.close()
            raise
        thread = resumed.get("thread")
        if not isinstance(thread, dict) or thread.get("id") != self.codex_thread_id:
            self.close()
            raise AppServerLinkError("the app-server resumed another thread")
        self.thread_document = thread
        self._ready = incarnation
        LOG.info("app-server connection %s resumed thread %s", incarnation, self.codex_thread_id)
        return incarnation

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        """Send a request and wait for its result; raises :class:`AppServerLinkError`."""
        with self._lock:
            socket = self._socket
            if socket is None or socket.closed:
                raise AppServerLinkError("the app-server connection is closed")
            ident = self._next_id
            self._next_id += 1
            self._pending[ident] = None
        message: dict[str, Any] = {"id": ident, "method": method}
        if params is not None:
            message["params"] = dict(params)
        try:
            socket.send_text(json.dumps(message, ensure_ascii=False))
        except WebSocketError as exc:
            with self._lock:
                self._pending.pop(ident, None)
            raise AppServerLinkError(f"cannot send {method} ({exc})") from None
        with self._lock:
            self._lock.wait_for(
                lambda: self._pending.get(ident) is not None or socket.closed,
                timeout=timeout_seconds,
            )
            reply = self._pending.pop(ident, None)
        if reply is None:
            reason = "the connection closed" if socket.closed else "no answer in time"
            raise AppServerLinkError(f"{method}: {reason}")
        error = reply.get("error")
        if error is not None:
            code = error.get("code") if isinstance(error, dict) else None
            text = error.get("message") if isinstance(error, dict) else None
            raise AppServerLinkError(
                f"{method} refused: {text or 'no message'}",
                code if isinstance(code, int) else None,
            )
        result = reply.get("result")
        return result if isinstance(result, dict) else {}

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        """Send a notification; raises :class:`AppServerLinkError`."""
        socket = self._socket
        if socket is None:
            raise AppServerLinkError("the app-server connection is closed")
        message: dict[str, Any] = {"method": method}
        if params is not None:
            message["params"] = dict(params)
        try:
            socket.send_text(json.dumps(message, ensure_ascii=False))
        except WebSocketError as exc:
            raise AppServerLinkError(f"cannot send {method} ({exc})") from None

    def close(self) -> None:
        """Close the connection (idempotent)."""
        with self._lock:
            socket, self._socket = self._socket, None
            self._ready = None
            self._lock.notify_all()
        if socket is not None:
            socket.close()

    def _read(self, socket: WebSocket, incarnation: str) -> None:
        try:
            while True:
                text = socket.receive()
                if text is None:
                    break
                self._dispatch(socket, incarnation, text)
        except WebSocketError as exc:
            LOG.info("app-server connection %s failed: %s", incarnation, exc)
        finally:
            with self._lock:
                self._lock.notify_all()
            socket.close()
            LOG.info("app-server connection %s closed", incarnation)
            if self._on_closed is not None:
                self._on_closed(incarnation)

    def _dispatch(self, socket: WebSocket, incarnation: str, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            LOG.warning("the app-server sent a message that is not JSON")
            return
        if not isinstance(message, dict):
            return
        method = message.get("method")
        ident = message.get("id")
        if isinstance(method, str):
            params = message.get("params")
            params = params if isinstance(params, dict) else {}
            if ident is None:
                try:
                    self._on_notification(incarnation, method, params)
                except Exception:
                    LOG.exception("the relay failed to handle %s", method)
            elif method in DECLINED_SERVER_REQUESTS:
                reply = {
                    "id": ident,
                    "error": {
                        "code": JSONRPC_METHOD_NOT_FOUND,
                        "message": f"{RELAY_SERVICE} does not answer {method}",
                    },
                }
                try:
                    socket.send_text(json.dumps(reply))
                except WebSocketError:
                    return
            else:
                LOG.debug("server request %s left to the TUI", method)
            return
        if isinstance(ident, int) and not isinstance(ident, bool):
            with self._lock:
                if ident in self._pending:
                    self._pending[ident] = message
                    self._lock.notify_all()
