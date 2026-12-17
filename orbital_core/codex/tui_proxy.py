"""The TUI proxy and the attach socket: the genuine Codex TUI the relay runs, on thread C only,
never answering a request (plan R3 7.1, 7.2).

The relay starts the TUI itself, in its own PTY, as ``codex --remote unix://<state>/tui.sock
resume C`` (D6). Codex 0.172.0 speaks WebSocket on a ``unix://`` remote (``GET /rpc``) and
refuses a token option there (measured), so the proxy is that socket: ``0600`` in the relay's
``0700`` state directory, admitting only the process the relay launched. The peer's pid and user
(``SO_PEERCRED``) and the pid's start time must all match the launch (a reused pid has another
start time). The proxy remembers the socket's inode, and :meth:`TuiProxy.path_intact` reports a
path replaced under it, so the relay never launches a TUI through a path it did not create.

For each admitted connection the proxy opens its own upstream to the app-server under the
relay's capability token, a new connection incarnation whose messages it numbers as the
relay's link numbers its own, and forwards the TUI's JSON-RPC both ways, except:

- **up:** a request that would move the TUI off thread C is refused with a JSON-RPC error whose
  ``data`` names ``thread_change_refused`` (``thread/start`` and ``thread/fork`` always; any
  request naming a thread other than C or one of C's subagent threads; ``thread/archive`` and
  ``thread/delete`` of C; a detached ``review/start``); every answer the TUI sends (a message
  without ``method``) is dropped, since it never receives a request to answer. Every method is
  logged by name with its verdict, and an interrupt is reported to the board, which is told
  again if the app-server refuses it. Policy changes pass: for ``turn/start`` and
  ``thread/resume`` the log also names the override fields the TUI sent (``approvalPolicy``,
  ``approvalsReviewer``, ``sandbox``, ``sandboxPolicy``, ``config``), never their values.
- **down:** every server request is withheld from the TUI and reported to the board as an
  occurrence of this upstream; ``attestation/generate`` is declined at once, as on the relay's
  link. Notifications and responses pass unchanged; the thread lock learns subagent threads.
  The answer to a ``thread/resume`` the TUI sent is logged with the policy it reports
  (``approvalPolicy``, ``approvalsReviewer``, ``sandbox``), the policy in force for the TUI.

The guard answers a request seen on an upstream through :meth:`TuiProxy.respond`, on that
upstream's incarnation only. The proxy never grants compression, so every message stays
readable to it, and its log holds methods, ids and verdicts, never text.

The attach socket (``attach.sock``, ``0600``; the relay's user or root) serves ``orbital-codex
attach-token``, which prints a one-time code, and ``orbital-codex attach``, which with that code
turns its connection into a framed stream of the relay's PTY: its output (from the ring), your
input, and resizes. One terminal is attached at a time, a terminal that goes away detaches,
and the stream follows the TUI across its restarts. Without the protected relay profile (S-0b) a
process of the same user can obtain a code too (K10); the boundary is that profile.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import logging
import os
import secrets
import socket
import stat
import struct
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, overload

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import utc_now
from orbital_core.codex.app_server_link import (
    DECLINED_SERVER_REQUESTS,
    POLICY_FIELDS,
    TUI_CONNECTION,
    AppServerLinkError,
    RequestId,
    ServerRequest,
    StaleConnectionError,
    decline_message,
    is_request_id,
)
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
from orbital_core.terminals.pty_session import PtySession, PtySessionError
from orbital_core.terminals.utils import check_window_size, proc_start_time

LOG = logging.getLogger(__name__)

ALWAYS_REFUSED = frozenset({"thread/start", "thread/fork"})
REFUSED_ON_THREAD_C = frozenset({"thread/archive", "thread/delete"})
# The TUI's methods that may change the policy in force (Codex 0.172.0), and their fields that
# do: forwarded, and logged by name
POLICY_METHODS = frozenset({"turn/start", "thread/resume"})
POLICY_OVERRIDES = ("approvalPolicy", "approvalsReviewer", "sandbox", "sandboxPolicy", "config")
JSONRPC_INVALID_REQUEST = -32600
HANDSHAKE_SECONDS = 10.0
# How long a connection waits for the relay to admit the TUI it has just launched
ADMIT_WAIT_SECONDS = 2.0
ATTACH_REQUEST_BYTES = 4096
MAX_OPEN_CODES = 4
ATTACH_CODE_REQUEST = "attach_token"
ATTACH_REQUEST = "attach"
DETACH_KEY = b"\x1d"  # Ctrl-], as in telnet
REPLAY_BYTES = 256 * 1024
OUTPUT_POLL_SECONDS = 0.2
# The attach stream's frames: a kind byte and a length, then the payload
FRAME = struct.Struct(">cI")
MAX_FRAME_BYTES = 1024 * 1024
INPUT = b"i"
RESIZE = b"r"
DETACH = b"d"
OUTPUT = b"o"
ENDED = b"x"
WINDOW_SIZE = struct.Struct(">HH")  # a RESIZE frame's payload: rows, then columns

Upstream = Callable[[], tuple[str, str]]


class ProxyError(Exception):
    """The proxy or the attach socket cannot serve, or refused."""


class ProxyObserver(Protocol):
    """What the proxy reports to the relay: connections (recorded before a message can name
    one), server requests, notifications, interrupts and the refused ones, and its log of
    methods."""

    def upstream_opened(self, incarnation: str, pid: int) -> None: ...

    def upstream_closed(self, incarnation: str) -> None: ...

    def server_request(self, request: ServerRequest) -> None: ...

    def notification(
        self, incarnation: str, sequence: int, method: str, params: Mapping[str, Any]
    ) -> None: ...

    def interrupt_requested(self, thread_id: str, turn_id: str) -> None: ...

    def interrupt_withdrawn(self, thread_id: str, turn_id: str) -> None: ...

    def event(self, fields: Mapping[str, Any]) -> None: ...


class TerminalHost(Protocol):
    """The relay's PTY as the attach socket uses it: the current TUI session (``None`` while
    none runs), whether a TUI that ends starts again (not after the relay stopped it), input,
    resizes (kept for the next session too) and a redraw."""

    def current_session(self) -> PtySession | None: ...

    @property
    def restarts(self) -> bool: ...

    def write(self, data: bytes) -> int: ...

    def resize(self, rows: int, columns: int) -> None: ...

    def redraw(self) -> None: ...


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
class Verdict:
    """What to do with one message from the TUI: ``forward`` it, ``drop`` it (an answer),
    ``refuse`` it (``reply`` is the error, ``None`` for a notification), or ``close``.
    ``overrides`` names the policy fields a ``turn/start`` or ``thread/resume`` carries."""

    action: str
    method: str | None = None
    reply: str | None = None
    overrides: tuple[str, ...] = ()


def classify(lock: ThreadLock, text: str) -> Verdict:
    """The proxy's verdict on one message the TUI sent."""
    try:
        message = json.loads(text)
    except ValueError:
        return Verdict("close")
    if not isinstance(message, dict):
        return Verdict("close")
    method = message.get("method")
    if not isinstance(method, str):
        return Verdict("drop")
    params = message.get("params")
    fields = params if isinstance(params, dict) else {}
    overrides = (
        tuple(name for name in POLICY_OVERRIDES if fields.get(name) is not None)
        if method in POLICY_METHODS
        else ()
    )
    reason = lock.refusal(method, fields)
    if reason is None:
        return Verdict("forward", method, overrides=overrides)
    if "id" not in message:
        return Verdict("refuse", method, overrides=overrides)
    thread = lock.codex_thread_id
    reply = {
        "id": message["id"],
        "error": {
            "code": JSONRPC_INVALID_REQUEST,
            "message": f"ORBITAL keeps this TUI on thread {thread}: {reason}.",
            "data": {
                "orbital_error": ErrorCode.THREAD_CHANGE_REFUSED.value,
                "codex_thread_id": thread,
                "reason": reason,
            },
        },
    }
    return Verdict("refuse", method, json.dumps(reply), overrides)


def peer_credentials(connection: socket.socket) -> tuple[int, int, int] | None:
    """A Unix socket peer's pid, user and group ids (``SO_PEERCRED``)."""
    try:
        raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return None
    pid, uid, gid = struct.unpack("3i", raw)
    return int(pid), int(uid), int(gid)


def peer_uid(connection: socket.socket) -> int | None:
    """The user id of a Unix socket's peer (``SO_PEERCRED``)."""
    credentials = peer_credentials(connection)
    return None if credentials is None else credentials[1]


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


def socket_identity(path: Path) -> tuple[int, int] | None:
    """The device and inode of the socket at *path*, if one of this user's is there."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
        return None
    return info.st_dev, info.st_ino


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


@dataclass(frozen=True, slots=True)
class AdmittedTui:
    """The TUI process the proxy admits: the one the relay launched."""

    pid: int
    start_time: int | None


@dataclass(eq=False, slots=True)
class _Session:
    incarnation: str
    pid: int
    tui: WebSocket
    upstream: WebSocket
    # The ids of the TUI's thread/resume requests not yet answered (under the proxy's guard)
    resumes: set[RequestId] = field(default_factory=set)
    # The TUI's turn/interrupt requests not yet answered, by id: the turn each interrupts
    interrupts: dict[RequestId, tuple[str, str]] = field(default_factory=dict)


class TuiProxy:
    """The TUI proxy at ``<state>/tui.sock``; :meth:`start` binds it, :meth:`admit` names the
    launched TUI."""

    def __init__(
        self,
        path: Path,
        lock: ThreadLock,
        upstream: Upstream,
        observer: ProxyObserver,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.path = path
        self.lock = lock
        self._upstream = upstream
        self._observer = observer
        self._clock = clock
        self._guard = threading.Lock()
        self._admission = threading.Condition(self._guard)
        self._ended = threading.Condition(self._guard)  # a connection's end was reported
        self._listener: socket.socket | None = None
        self._identity: tuple[int, int] | None = None
        self._admitted: AdmittedTui | None = None
        self._sessions: dict[str, _Session] = {}
        self._closed = False

    def start(self) -> None:
        """Bind the socket (``0600``) and serve it."""
        listener = bind_private_socket(self.path)
        with self._guard:
            self._listener = listener
            self._identity = socket_identity(self.path)
        threading.Thread(target=self._accept_loop, name="tui-proxy", daemon=True).start()

    def path_intact(self) -> bool:
        """``True`` while the socket at the path is still the one :meth:`start` created."""
        with self._guard:
            identity = self._identity
        return identity is not None and socket_identity(self.path) == identity

    def admit(self, pid: int, start_time: int | None) -> None:
        """Admit the launched TUI (its pid and start time) and nothing else; without a start
        time (the process ended at once) nothing is admitted."""
        with self._admission:
            self._admitted = AdmittedTui(pid, start_time)
            self._admission.notify_all()

    def revoke(self) -> None:
        """Admit no TUI (it ended, or is stopped)."""
        with self._guard:
            self._admitted = None

    def incarnations(self) -> list[str]:
        """The incarnations of the upstreams open now."""
        with self._guard:
            return list(self._sessions)

    def respond(
        self,
        incarnation: str,
        request_id: RequestId,
        *,
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> None:
        """Answer a server request seen on the upstream *incarnation*: the guard's channel
        (raises :class:`StaleConnectionError` if that upstream has ended, nothing sent)."""
        if (result is None) == (error is None):
            raise ValueError("an answer carries a result or an error")
        with self._guard:
            session = self._sessions.get(incarnation)
        if session is None or session.upstream.closed:
            raise StaleConnectionError("the TUI's upstream the request was seen on has ended")
        message: dict[str, Any] = {"id": request_id}
        if result is not None:
            message["result"] = dict(result)
        else:
            message["error"] = dict(error or {})
        try:
            session.upstream.send_text(json.dumps(message, ensure_ascii=False))
        except WebSocketError as exc:
            raise AppServerLinkError(f"cannot send the answer ({exc})") from None
        self._event("tui_answer_injected", incarnation, request_id=request_id)

    def close_sessions(self) -> None:
        """Close every TUI connection and its upstream."""
        with self._guard:
            sessions = list(self._sessions.values())
        for session in sessions:
            session.tui.close()
            session.upstream.close()

    def close(self, wait_seconds: float = 5.0) -> None:
        """Stop serving: the socket (removed if still ours) and every connection, waiting up to
        *wait_seconds* until each connection's end has been reported."""
        with self._guard:
            self._closed = True
            listener, self._listener = self._listener, None
            identity, self._identity = self._identity, None
            self._admitted = None
        if listener is not None:
            listener.close()
            if identity is not None and socket_identity(self.path) == identity:
                with contextlib.suppress(FileNotFoundError):
                    self.path.unlink()
        self.close_sessions()
        with self._ended:
            self._ended.wait_for(lambda: not self._sessions, wait_seconds)

    # --- connections ---------------------------------------------------------------------

    def _accept_loop(self) -> None:
        while True:
            with self._guard:
                listener = self._listener
            if listener is None:
                return
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            threading.Thread(
                target=self._serve, args=(connection,), name="tui-proxy-session", daemon=True
            ).start()

    def _refusal(self, connection: socket.socket) -> tuple[int, str | None]:
        credentials = peer_credentials(connection)
        if credentials is None:
            return 0, "no peer credentials"
        pid, uid, _ = credentials
        if uid != os.geteuid():
            return pid, f"user {uid} is not the relay's"
        with self._admission:
            # The relay admits the TUI as soon as it is launched; it cannot connect sooner,
            # but it may get here before the relay has recorded it
            self._admission.wait_for(
                lambda: self._admitted is not None and self._admitted.pid == pid,
                ADMIT_WAIT_SECONDS,
            )
            admitted = self._admitted
        if admitted is None:
            return pid, "no TUI is launched"
        if pid != admitted.pid:
            return pid, f"pid {pid} is not the launched TUI's"
        if admitted.start_time is None or proc_start_time(pid) != admitted.start_time:
            return pid, f"pid {pid} is another process than the launched TUI"
        return pid, None

    def _serve(self, connection: socket.socket) -> None:
        pid, refusal = self._refusal(connection)
        if refusal is not None:
            LOG.warning("the TUI proxy refused a connection: %s", refusal)
            self._event("tui_peer_refused", None, pid=pid, reason=refusal)
            connection.close()
            return
        try:
            tui = accept_websocket(connection)
        except WebSocketError as exc:
            LOG.info("TUI handshake failed: %s", exc)
            connection.close()
            return
        incarnation = str(uuid.uuid4())
        try:
            self._observer.upstream_opened(incarnation, pid)
        except Exception as exc:  # an unrecorded connection is not opened
            LOG.warning("the TUI cannot be attached: its connection is not recorded (%s)", exc)
            tui.close(1011, "the relay cannot record the connection")
            return
        try:
            url, token = self._upstream()
            upstream = connect(url, headers={"Authorization": f"Bearer {token}"})
        except Exception as exc:  # any failure: the TUI is told, nothing leaks
            LOG.warning("the TUI cannot be attached: the app-server is unavailable (%s)", exc)
            tui.close(1011, "the app-server is unavailable")
            self._observer.upstream_closed(incarnation)
            return
        session = _Session(incarnation, pid, tui, upstream)
        with self._guard:
            closed = self._closed
            if not closed:
                self._sessions[incarnation] = session
        if closed:
            tui.close()
            upstream.close()
            self._observer.upstream_closed(incarnation)
            return
        self._event("tui_connected", incarnation, pid=pid)
        downstream = threading.Thread(
            target=self._pump_down, args=(session,), name="tui-proxy-down", daemon=True
        )
        downstream.start()
        try:
            self._pump_up(session)
        finally:
            tui.close()
            upstream.close()
            downstream.join(timeout=5)
            try:
                self._observer.upstream_closed(incarnation)
                self._event("tui_disconnected", incarnation)
            finally:  # respond() already refuses it: its upstream is closed
                with self._guard:
                    self._sessions.pop(incarnation, None)
                    self._ended.notify_all()

    def _pump_up(self, session: _Session) -> None:
        """TUI to app-server, under the thread lock; answers dropped."""
        while True:
            try:
                text = session.tui.receive()
            except WebSocketError:
                return
            if text is None:
                return
            verdict = classify(self.lock, text)
            try:
                if verdict.action == "close":
                    session.tui.close(CLOSE_PROTOCOL_ERROR, "not a JSON-RPC message")
                    return
                if verdict.action == "drop":
                    LOG.warning("the TUI proxy dropped an answer from the TUI")
                    self._event("tui_answer_dropped", session.incarnation, id=_id_of(text))
                    continue
                logged: dict[str, Any] = {"method": verdict.method, "verdict": verdict.action}
                if verdict.method in POLICY_METHODS:
                    logged["overrides"] = list(verdict.overrides)
                self._event("tui_method", session.incarnation, **logged)
                if verdict.action == "refuse":
                    LOG.warning("the TUI proxy refused %s", verdict.method)
                    if verdict.reply is not None:
                        session.tui.send_text(verdict.reply)
                    continue
                if verdict.method == "turn/interrupt":
                    self._interrupt(session, text)
                elif verdict.method == "thread/resume":
                    ident = _id_of(text)
                    if ident is not None:
                        with self._guard:
                            session.resumes.add(ident)
                session.upstream.send_text(text)
            except WebSocketError:
                return

    def _pump_down(self, session: _Session) -> None:
        """App-server to TUI: server requests withheld, the rest unchanged."""
        sequence = 0
        while True:
            try:
                text = session.upstream.receive()
            except WebSocketError:
                break
            if text is None:
                break
            sequence += 1
            try:
                message = json.loads(text)
            except ValueError:
                LOG.warning("the app-server sent the TUI's upstream a message that is not JSON")
                continue
            if isinstance(message, dict):
                method = message.get("method")
                params = message.get("params")
                params = params if isinstance(params, dict) else {}
                if isinstance(method, str) and message.get("id") is not None:
                    self._withhold(session, sequence, message, method, params)
                    continue
                self.lock.learn(message)
                if method is None:
                    self._resumed(session, message)
                    self._interrupt_answered(session, message)
                elif isinstance(method, str):
                    try:
                        self._observer.notification(session.incarnation, sequence, method, params)
                    except Exception:
                        LOG.exception("the relay failed to handle %s", method)
            try:
                session.tui.send_text(text)
            except WebSocketError:
                break
        session.tui.close()

    def _withhold(
        self,
        session: _Session,
        sequence: int,
        message: Mapping[str, Any],
        method: str,
        params: Mapping[str, Any],
    ) -> None:
        ident = message.get("id")
        if not is_request_id(ident):
            LOG.warning("the app-server sent %s with an invalid request id", method)
            return
        declined = method in DECLINED_SERVER_REQUESTS
        if declined:
            try:
                session.upstream.send_text(json.dumps(decline_message(ident, method)))
            except WebSocketError:
                LOG.info("cannot decline %s: the upstream failed", method)
        request = ServerRequest(
            TUI_CONNECTION,
            session.incarnation,
            sequence,
            ident,
            method,
            params,
            self._clock(),
            declined=declined,
        )
        self._event(
            "server_request_withheld",
            session.incarnation,
            sequence=sequence,
            method=method,
            request_id=ident,
            declined=declined,
        )
        try:
            self._observer.server_request(request)
        except Exception:
            LOG.exception("the relay failed to record server request %s", method)

    def _resumed(self, session: _Session, message: Mapping[str, Any]) -> None:
        """A response: if it answers a ``thread/resume`` the TUI sent, log the policy in force
        for the TUI that it reports, or the error's code."""
        ident = message.get("id")
        if not is_request_id(ident):
            return
        with self._guard:
            if ident not in session.resumes:
                return
            session.resumes.discard(ident)
        result = message.get("result")
        if isinstance(result, dict):
            thread = result.get("thread")
            self._event(
                "tui_thread_resumed",
                session.incarnation,
                rpc_request_id=ident,
                codex_thread_id=thread.get("id") if isinstance(thread, dict) else None,
                policy={name: result[name] for name in POLICY_FIELDS if name in result},
            )
            return
        error = message.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        self._event(
            "tui_thread_resume_failed",
            session.incarnation,
            rpc_request_id=ident,
            rpc_error_code=code if isinstance(code, int) else None,
        )

    def _interrupt(self, session: _Session, text: str) -> None:
        """The TUI interrupts a turn: the board is told first, and the request's id kept, so
        that a refusal withdraws the interrupt (:meth:`_interrupt_answered`)."""
        with contextlib.suppress(ValueError, AttributeError):
            message = json.loads(text)
            params = message.get("params") or {}
            thread_id, turn_id = params.get("threadId"), params.get("turnId")
            if isinstance(thread_id, str) and isinstance(turn_id, str):
                ident = message.get("id")
                if is_request_id(ident):
                    with self._guard:
                        session.interrupts[ident] = (thread_id, turn_id)
                self._observer.interrupt_requested(thread_id, turn_id)

    def _interrupt_answered(self, session: _Session, message: Mapping[str, Any]) -> None:
        """A response: if it refuses a ``turn/interrupt`` the TUI sent, that interrupt did not
        happen, and the board is told. One applied stays reported."""
        ident = message.get("id")
        if not is_request_id(ident):
            return
        with self._guard:
            turn = session.interrupts.pop(ident, None)
        if turn is not None and "error" in message:
            try:
                self._observer.interrupt_withdrawn(*turn)
            except Exception:
                LOG.exception("the relay failed to withdraw the interrupt of %s", turn[1])

    def _event(self, kind: str, incarnation: str | None, **fields: Any) -> None:
        try:
            self._observer.event(
                {"event": kind, "connection": TUI_CONNECTION, "incarnation": incarnation, **fields}
            )
        except Exception:
            LOG.exception("the relay failed to log %s", kind)


def _id_of(text: str) -> RequestId | None:
    with contextlib.suppress(ValueError, AttributeError):
        ident = json.loads(text).get("id")
        if is_request_id(ident):
            return ident
    return None


# --- the attach stream -----------------------------------------------------------------------


def send_frame(connection: socket.socket, kind: bytes, payload: bytes = b"") -> None:
    """One frame of the attach stream."""
    connection.sendall(FRAME.pack(kind, len(payload)) + payload)


def read_frame(connection: socket.socket) -> tuple[bytes, bytes] | None:
    """The next frame of the attach stream, or ``None`` at its end; raises
    :class:`ProxyError` for one that is not a frame."""
    head = _receive_exactly(connection, FRAME.size)
    if head is None:
        return None
    kind, length = FRAME.unpack(head)
    if length > MAX_FRAME_BYTES:
        raise ProxyError("an attach frame is too large")
    payload = _receive_exactly(connection, length) if length else b""
    if payload is None:
        raise ProxyError("the attach stream ended inside a frame")
    return kind, payload


def _receive_exactly(connection: socket.socket, size: int) -> bytes | None:
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            if data:
                raise ProxyError("the attach stream ended inside a frame")
            return None
        data += chunk
    return data


def _read_line(connection: socket.socket) -> dict[str, Any] | None:
    data = b""
    while b"\n" not in data and len(data) <= ATTACH_REQUEST_BYTES:
        chunk = connection.recv(1)  # byte by byte: the stream that may follow is not read
        if not chunk:
            break
        data += chunk
    try:
        request = json.loads(data.split(b"\n", 1)[0] or b"null")
    except ValueError:
        return None
    return request if isinstance(request, dict) else None


class AttachServer:
    """The attach socket: one-time codes, then the relay's PTY for one terminal at a time.
    *command* is what a code's answer tells you to run with it."""

    def __init__(
        self,
        path: Path,
        host: TerminalHost,
        *,
        code_seconds: float = 600.0,
        on_event: Callable[[Mapping[str, Any]], None] | None = None,
        command: str = "orbital-codex attach",
    ) -> None:
        self.path = path
        self._host = host
        self._code_seconds = code_seconds
        self._on_event = on_event
        self._command = command
        self._guard = threading.Lock()
        self._listener: socket.socket | None = None
        self._codes: dict[str, float] = {}
        self._attached: socket.socket | None = None

    @property
    def attached(self) -> bool:
        with self._guard:
            return self._attached is not None

    def start(self) -> None:
        listener = bind_private_socket(self.path)
        with self._guard:
            self._listener = listener
        threading.Thread(target=self._serve, name="attach-socket", daemon=True).start()

    def close(self) -> None:
        with self._guard:
            listener, self._listener = self._listener, None
            attached, self._attached = self._attached, None
        if listener is not None:
            listener.close()
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()
        if attached is not None:
            with contextlib.suppress(OSError):
                attached.shutdown(socket.SHUT_RDWR)

    def issue_code(self) -> str:
        """A fresh one-time code, valid for ``code_seconds``."""
        now = time.monotonic()
        with self._guard:
            self._codes = {d: t for d, t in self._codes.items() if t > now}
            if len(self._codes) >= MAX_OPEN_CODES:
                raise ProxyError("too many attach codes are open; use one or let them expire")
            code = secrets.token_hex(16)
            self._codes[_digest(code)] = now + self._code_seconds
        self._event("attach_code_issued")
        return code

    def _serve(self) -> None:
        while True:
            with self._guard:
                listener = self._listener
            if listener is None:
                return
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            threading.Thread(
                target=self._answer, args=(connection,), name="attach", daemon=True
            ).start()

    def _answer(self, connection: socket.socket) -> None:
        with connection:
            if not peer_allowed(connection):
                LOG.warning("a connection from another user was refused at the attach socket")
                self._event("attach_peer_refused")
                return
            connection.settimeout(5.0)
            try:
                request = _read_line(connection)
            except OSError:
                return
            kind = request.get("request") if request is not None else None
            if kind == ATTACH_CODE_REQUEST:
                try:
                    answer: dict[str, Any] = {
                        "code": self.issue_code(),
                        "expires_in_seconds": self._code_seconds,
                        "command": self._command,
                    }
                except ProxyError as exc:
                    answer = {"error": str(exc)}
                _send_line(connection, answer)
            elif kind == ATTACH_REQUEST and request is not None:
                self._attach(connection, request)
            else:
                _send_line(connection, {"error": "unknown request"})

    def _attach(self, connection: socket.socket, request: Mapping[str, Any]) -> None:
        code = request.get("code")
        size = _window(request.get("rows"), request.get("columns"))
        now = time.monotonic()
        refusal: str | None = None
        with self._guard:
            # The code is spent whatever follows: a code is tried once
            expiry = self._codes.pop(_digest(code), None) if isinstance(code, str) else None
            if expiry is None or expiry <= now:
                refusal = "the attach code is wrong, used or expired"
            elif isinstance(size, str):
                refusal = size
            elif self._attached is not None:
                refusal = "a terminal is attached already"
            elif self._host.current_session() is None:
                refusal = "the TUI is not running"
            else:
                self._attached = connection
        if refusal is not None:
            self._event("attach_refused", reason=refusal)
            _send_line(connection, {"error": refusal})
            return
        connection.settimeout(None)
        self._event("attached")
        output: threading.Thread | None = None
        try:
            _send_line(connection, {"attached": True, "detach_key": "Ctrl-]"})
            if isinstance(size, tuple):
                self._resize(*size)
            self._host.redraw()
            output = threading.Thread(
                target=self._pump_output, args=(connection,), name="attach-output", daemon=True
            )
            output.start()
            self._pump_input(connection)
        finally:
            with self._guard:
                if self._attached is connection:
                    self._attached = None
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
            if output is not None:
                # Before the connection is closed, so no send can reach a reused descriptor
                output.join(timeout=5)
            self._event("detached")

    def _pump_input(self, connection: socket.socket) -> None:
        while True:
            try:
                frame = read_frame(connection)
            except (OSError, ProxyError):
                return
            if frame is None:
                return
            kind, payload = frame
            if kind == DETACH:
                return
            if kind == INPUT:
                try:
                    self._host.write(payload)
                except PtySessionError:
                    LOG.info("input for a TUI that is not running was dropped")
            elif kind == RESIZE and len(payload) == WINDOW_SIZE.size:
                self._resize(*WINDOW_SIZE.unpack(payload))

    def _resize(self, rows: int, columns: int) -> None:
        try:
            self._host.resize(rows, columns)
        except (ValueError, PtySessionError) as exc:
            LOG.info("resize to %dx%d not applied: %s", columns, rows, exc)

    def _pump_output(self, connection: socket.socket) -> None:
        """The current TUI's output, from the last ``REPLAY_BYTES`` of its ring on; an
        ``ENDED`` frame once it ended (its status, and whether the relay starts it again),
        then the next TUI's output when the relay restarts it."""
        session: PtySession | None = None
        offset = 0
        ended_sent = True
        while True:
            with self._guard:
                if self._attached is not connection:
                    return
            current = self._host.current_session()
            try:
                if current is not session:
                    if session is not None and not ended_sent:
                        send_frame(connection, ENDED, _ended(session, self._host.restarts))
                    session, ended_sent = current, current is None
                    if session is not None:
                        offset = max(session.ring.earliest, session.ring.end - REPLAY_BYTES)
                if session is None:
                    time.sleep(OUTPUT_POLL_SECONDS)
                    continue
                read = session.ring.read_wait(offset, OUTPUT_POLL_SECONDS)
                if read.data:
                    send_frame(connection, OUTPUT, read.data)
                offset = read.next_offset
                if read.ended and not read.data:
                    if not ended_sent:
                        send_frame(connection, ENDED, _ended(session, self._host.restarts))
                        ended_sent = True
                    time.sleep(OUTPUT_POLL_SECONDS)
            except OSError:
                return

    def _event(self, kind: str, **fields: Any) -> None:
        if self._on_event is not None:
            try:
                self._on_event({"event": kind, **fields})
            except Exception:
                LOG.exception("the relay failed to log %s", kind)


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _window(rows: object, columns: object) -> tuple[int, int] | str | None:
    """An attach request's window size: ``None`` if it names none, else the size, or why it
    is refused."""
    if rows is None and columns is None:
        return None
    if type(rows) is not int or type(columns) is not int:
        return "the window size must be two integers"
    try:
        check_window_size(rows, columns)
    except ValueError as exc:
        return str(exc)
    return rows, columns


def _ended(session: PtySession, restarts: bool) -> bytes:
    return json.dumps({"returncode": session.returncode, "restarts": restarts}).encode()


def _send_line(connection: socket.socket, answer: Mapping[str, Any]) -> None:
    with contextlib.suppress(OSError):
        connection.sendall((json.dumps(answer) + "\n").encode("utf-8"))


@overload
def request_attach_token(
    path: Path, timeout_seconds: float = ..., *, request: None = None
) -> dict[str, Any]: ...


@overload
def request_attach_token(
    path: Path, timeout_seconds: float = ..., *, request: Mapping[str, Any]
) -> socket.socket: ...


def request_attach_token(
    path: Path,
    timeout_seconds: float = 10.0,
    *,
    request: Mapping[str, Any] | None = None,
) -> dict[str, Any] | socket.socket:
    """Ask the relay at attach socket *path* for a one-time code (``orbital-codex
    attach-token``): its answer. With *request* (``orbital-codex attach``: the code and the
    window size), the attached connection itself, ready for frames. Nothing is sent unless
    *path* is a socket of this user (not a link) and the process serving it is this user or
    root (``SO_PEERCRED``), so a code never goes to another user's socket. Raises
    :class:`ProxyError`, with the relay's reason when it refused."""
    try:
        identity = socket_identity(path)
    except OSError as exc:
        raise ProxyError(f"{path} cannot be checked ({exc.strerror})") from None
    if identity is None:
        raise ProxyError(f"{path} is not the relay's attach socket (a socket of this user)")
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(timeout_seconds)
    try:
        connection.connect(str(path))
        if peer_uid(connection) not in (os.geteuid(), 0):
            connection.close()
            raise ProxyError(f"the process serving {path} is not this user's or root's")
        body = dict(request) if request is not None else {"request": ATTACH_CODE_REQUEST}
        connection.sendall((json.dumps(body) + "\n").encode())
        answer = _read_line(connection)
    except OSError as exc:
        connection.close()
        raise ProxyError(f"the relay's attach socket {path} is unavailable ({exc})") from None
    if answer is None or "error" in answer:
        connection.close()
        reason = "its answer is not readable" if answer is None else answer["error"]
        raise ProxyError(f"the relay refused: {reason}")
    if request is None:
        connection.close()
        return answer
    connection.settimeout(None)
    return connection
