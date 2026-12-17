"""The relay's own JSON-RPC connection to its app-server on thread C (plan R1a 5.7; R3 7.1,
7.2 and F-C).

Each connection is one *incarnation* (a fresh UUID): ``initialize``, the ``initialized``
notification, then ``thread/resume`` of thread C, so the app-server sends this connection
thread C's notifications, whichever connection (the TUI's, through the proxy) started the
turn. A link built without a thread (``serve --probe``'s first start, R3 F-C) starts one with
``thread/start`` instead and takes its id, which the relay then binds its store to.

Every message the app-server sends on a connection takes that connection's next sequence
number, from 1. A server request's *occurrence* is its incarnation and that position (R3 7.2),
so an identical successor, which reuses the request id and contents, is still a new
occurrence. Every notification goes to the relay's handler with its incarnation and sequence
(an attestation records the incarnation). Every server request goes to the server-request
handler as a :class:`ServerRequest` and stays unanswered until the relay's guard answers it
with :meth:`AppServerLink.respond`, on the incarnation it arrived on and nowhere else. The link
itself declines ``attestation/generate`` (Codex's own client attestation, unrelated to
ORBITAL's) at once, and reports it declined. :meth:`AppServerLink.send_raw` sends a message
around the guard, for ``serve --probe``'s check of identical successors (R3 F-C) only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeGuard

from orbital_core.bridges.models.utils import is_uuid, utc_now
from orbital_core.codex.utils import RELAY_SERVICE, RELEASE
from orbital_core.codex.websocket_client import WebSocket, WebSocketError, connect

LOG = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30.0
DECLINED_SERVER_REQUESTS = frozenset({"attestation/generate"})
JSONRPC_METHOD_NOT_FOUND = -32601
RELAY_CONNECTION = "relay"
TUI_CONNECTION = "tui"
# The settings of thread/start's and thread/resume's answers that say who approves what
POLICY_FIELDS = ("approvalPolicy", "approvalsReviewer", "sandbox")

RequestId = int | str
NotificationHandler = Callable[[str, int, str, Mapping[str, Any]], None]
ServerRequestHandler = Callable[["ServerRequest"], None]


class AppServerLinkError(Exception):
    """The connection failed, or the app-server refused a request (*code*, if it answered)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class StaleConnectionError(AppServerLinkError):
    """The connection a message was bound to (an answer's, or the current one for a request)
    has ended; nothing was sent (R3 7.2: a restarted connection may reuse request ids)."""


def is_request_id(value: object) -> TypeGuard[RequestId]:
    """``True`` for a JSON-RPC request id the app-server may send: an integer or a string."""
    return isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def request_id_text(value: RequestId) -> str:
    """A request id as text that keeps ``5`` and ``"5"`` apart (its JSON form)."""
    return json.dumps(value, ensure_ascii=False)


def occurrence_id(incarnation: str, sequence: int) -> str:
    """The occurrence of a server request: its connection's incarnation and its position in
    that connection's message sequence (R3 7.2)."""
    return f"{incarnation}/{sequence}"


def canonical_digest(value: object) -> str:
    """The SHA-256 (hex) of *value*'s canonical JSON: sorted keys, no spaces, UTF-8, numbers as
    parsed. A server request's digest is this of its parameters (R3 7.2, "its contents")."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def decline_message(request_id: RequestId, method: str) -> dict[str, Any]:
    """The relay's answer to a server request it never serves (``attestation/generate``)."""
    return {
        "id": request_id,
        "error": {
            "code": JSONRPC_METHOD_NOT_FOUND,
            "message": f"{RELAY_SERVICE} does not answer {method}",
        },
    }


def _text(params: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = params.get(name)
        if isinstance(value, str) and value:
            return value
    return None


@dataclass(frozen=True, slots=True)
class ServerRequest:
    """A request the app-server sent on one connection (R3 7.2): *connection* is
    :data:`RELAY_CONNECTION` (the relay's own link) or :data:`TUI_CONNECTION` (the TUI's
    upstream, which the proxy holds); *sequence* is the message's position on that
    connection's *incarnation*; *declined* is set when the relay has already refused it. Its
    ``repr`` leaves out the parameters, which may hold command text."""

    connection: str
    incarnation: str
    sequence: int
    request_id: RequestId
    method: str
    params: Mapping[str, Any] = field(repr=False)
    seen_at: datetime = field(default_factory=utc_now)
    declined: bool = False
    params_digest: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "params_digest", canonical_digest(self.params))

    @property
    def occurrence_id(self) -> str:
        return occurrence_id(self.incarnation, self.sequence)

    @property
    def request_key(self) -> str:
        """The request id as stored (:func:`request_id_text`)."""
        return request_id_text(self.request_id)

    @property
    def thread_id(self) -> str | None:
        """``threadId``, or a v1 request's ``conversationId``."""
        return _text(self.params, "threadId", "conversationId")

    @property
    def turn_id(self) -> str | None:
        return _text(self.params, "turnId")

    @property
    def item_id(self) -> str | None:
        """``itemId``, or the ``callId`` of a tool call or a v1 request."""
        return _text(self.params, "itemId", "callId")

    @property
    def approval_id(self) -> str | None:
        return _text(self.params, "approvalId")


class AppServerLink:
    """One connection to the app-server, resumed on thread C; :meth:`open` to start it.

    *codex_thread_id* is ``None`` only for ``serve --probe``'s first start: :meth:`open` then
    starts a thread and sets it.
    """

    def __init__(
        self,
        codex_thread_id: str | None,
        on_notification: NotificationHandler,
        *,
        on_server_request: ServerRequestHandler | None = None,
        on_closed: Callable[[str], None] | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.codex_thread_id = codex_thread_id
        self._on_notification = on_notification
        self._on_server_request = on_server_request
        self._on_closed = on_closed
        self._clock = clock
        self._socket: WebSocket | None = None
        self._incarnation: str | None = None
        self._next_id = 1
        self._pending: dict[int, dict[str, Any] | None] = {}
        self._lock = threading.Condition()
        self._reader: threading.Thread | None = None
        self._ready: str | None = None
        self.thread_document: dict[str, Any] | None = None
        self.policy: dict[str, Any] | None = None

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
        """Connect with the capability token, initialize and resume thread C (or start a thread,
        without one); the connection's incarnation (*incarnation*, recorded by the caller before
        any message can name it, or a fresh one). Raises :class:`AppServerLinkError`."""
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
        starting = self.codex_thread_id is None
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
            if starting:
                answer = self.request("thread/start", {}, timeout_seconds=timeout_seconds)
            else:
                answer = self.request(
                    "thread/resume",
                    {"threadId": self.codex_thread_id},
                    timeout_seconds=timeout_seconds,
                )
        except AppServerLinkError:
            self.close()
            raise
        thread = answer.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread, dict) or not is_uuid(thread_id):
            self.close()
            raise AppServerLinkError("the app-server's answer names no thread")
        if not starting and thread_id != self.codex_thread_id:
            self.close()
            raise AppServerLinkError("the app-server resumed another thread")
        self.codex_thread_id = str(thread_id)
        self.thread_document = thread
        self.policy = {name: answer[name] for name in POLICY_FIELDS if name in answer}
        self._ready = incarnation
        LOG.info(
            "app-server connection %s %s thread %s",
            incarnation,
            "started" if starting else "resumed",
            self.codex_thread_id,
        )
        return incarnation

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        """Send a request and wait for its result; raises :class:`StaleConnectionError`, having
        sent nothing, when the connection is closed, and :class:`AppServerLinkError` when the
        send fails, no answer comes in time (the request may or may not have left) or the
        app-server refuses the request (with its JSON-RPC code)."""
        with self._lock:
            socket = self._socket
            if socket is None or socket.closed:
                raise StaleConnectionError("the app-server connection is closed")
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

    def respond(
        self,
        incarnation: str,
        request_id: RequestId,
        *,
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> None:
        """Answer server request *request_id*, seen on *incarnation*, with *result* or *error*.

        Raises :class:`StaleConnectionError`, having sent nothing, when that connection has
        ended, and :class:`AppServerLinkError` when sending fails (the answer may or may not
        have left)."""
        if (result is None) == (error is None):
            raise ValueError("an answer carries a result or an error")
        message: dict[str, Any] = {"id": request_id}
        if result is not None:
            message["result"] = dict(result)
        else:
            message["error"] = dict(error or {})
        self._send(message, incarnation)

    def send_raw(self, message: Mapping[str, Any], *, incarnation: str | None = None) -> str:
        """Send *message* as it is on the current connection (only on *incarnation*, if given),
        around the guard: ``serve --probe``'s check of identical successors (R3 F-C), and
        nothing else. Returns the incarnation it went out on; raises like :meth:`respond`."""
        return self._send(dict(message), incarnation)

    def close(self, *, wait_seconds: float = 0.0) -> None:
        """Close the connection (idempotent); with *wait_seconds*, wait up to that long for its
        reader to end, so that ``on_closed`` has reported the end."""
        with self._lock:
            socket, self._socket = self._socket, None
            self._ready = None
            reader = self._reader
            self._lock.notify_all()
        if socket is not None:
            socket.close()
        if wait_seconds > 0 and reader is not None and reader is not threading.current_thread():
            reader.join(wait_seconds)

    def _send(self, message: dict[str, Any], incarnation: str | None) -> str:
        with self._lock:
            socket = self._socket
            current = self._incarnation
        if (
            socket is None
            or socket.closed
            or current is None
            or (incarnation is not None and incarnation != current)
        ):
            raise StaleConnectionError("the connection the answer is bound to has ended")
        try:
            socket.send_text(json.dumps(message, ensure_ascii=False))
        except WebSocketError as exc:
            raise AppServerLinkError(f"cannot send the answer ({exc})") from None
        return current

    def _read(self, socket: WebSocket, incarnation: str) -> None:
        sequence = 0
        try:
            while True:
                text = socket.receive()
                if text is None:
                    break
                sequence += 1
                self._dispatch(socket, incarnation, sequence, text)
        except WebSocketError as exc:
            LOG.info("app-server connection %s failed: %s", incarnation, exc)
        finally:
            with self._lock:
                self._lock.notify_all()
            socket.close()
            LOG.info("app-server connection %s closed after %d messages", incarnation, sequence)
            if self._on_closed is not None:
                self._on_closed(incarnation)

    def _dispatch(self, socket: WebSocket, incarnation: str, sequence: int, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            LOG.warning("the app-server sent a message that is not JSON (%d)", sequence)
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
                    self._on_notification(incarnation, sequence, method, params)
                except Exception:
                    LOG.exception("the relay failed to handle %s", method)
                return
            if not is_request_id(ident):
                LOG.warning("the app-server sent %s with an invalid request id", method)
                return
            declined = method in DECLINED_SERVER_REQUESTS
            if declined:
                try:
                    socket.send_text(json.dumps(decline_message(ident, method)))
                except WebSocketError:
                    LOG.info("cannot decline %s: the connection failed", method)
            request = ServerRequest(
                RELAY_CONNECTION,
                incarnation,
                sequence,
                ident,
                method,
                params,
                self._clock(),
                declined=declined,
            )
            if self._on_server_request is None:
                LOG.debug("server request %s has no handler", method)
                return
            try:
                self._on_server_request(request)
            except Exception:
                LOG.exception("the relay failed to record server request %s", method)
            return
        if isinstance(ident, int) and not isinstance(ident, bool):
            with self._lock:
                if ident in self._pending:
                    self._pending[ident] = message
                    self._lock.notify_all()
