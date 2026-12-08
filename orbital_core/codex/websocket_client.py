"""A minimal RFC 6455 WebSocket client, and the frame codec the TUI proxy's server side shares.

The relay speaks JSON-RPC to Codex's app-server over a WebSocket (plan R1a section 5.7;
R3 D6): ``codex app-server --listen ws://127.0.0.1:<port> --ws-auth capability-token
--ws-token-sha256 <digest>``, the capability token sent as ``Authorization: Bearer <token>``
and held only by the relay. Codex's TUI speaks the same protocol on a ``unix://`` remote
(``GET /rpc``, measured on Codex 0.172.0), which the TUI proxy serves.

Only text, close, ping and pong frames are used, and no extension is ever negotiated: the TUI
asks for ``x-codex-app-server-compression: zstd-stream-v1``, the proxy does not grant it, so
every message the proxy forwards stays readable to it.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import secrets
import socket
import struct
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NoReturn
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
CONTROL_OPCODES = frozenset({OP_CLOSE, OP_PING, OP_PONG})
DATA_OPCODES = frozenset({OP_CONTINUATION, OP_TEXT, OP_BINARY})
# Codex's app-server announces 16 MiB as its largest unfragmented message.
MAX_MESSAGE_BYTES = 16 * 1024 * 1024
MAX_HEAD_BYTES = 16 * 1024
CLOSE_NORMAL = 1000
CLOSE_PROTOCOL_ERROR = 1002
CLOSE_UNSUPPORTED = 1003
CLOSE_INVALID_DATA = 1007
CLOSE_TOO_BIG = 1009
COMPRESSION_HEADER = "x-codex-app-server-compression"


class WebSocketError(Exception):
    """The connection failed, or the peer broke the protocol; the connection is unusable."""


@dataclass(frozen=True, slots=True)
class HttpHead:
    """An HTTP/1.1 request or response head: the start line and the lower-cased headers."""

    start_line: str
    headers: Mapping[str, str]

    def header(self, name: str) -> str:
        """The value of header *name* (``""`` when absent)."""
        return self.headers.get(name.lower(), "")


def accept_key(key: str) -> str:
    """``Sec-WebSocket-Accept`` for the client's ``Sec-WebSocket-Key``."""
    digest = hashlib.sha1((key + GUID).encode("ascii"), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode("ascii")


def read_head(sock: socket.socket) -> tuple[HttpHead, bytes]:
    """Read one HTTP head from *sock*; return it and the bytes received after it."""
    data = b""
    while b"\r\n\r\n" not in data:
        if len(data) > MAX_HEAD_BYTES:
            raise WebSocketError("the HTTP head is too large")
        try:
            chunk = sock.recv(4096)
        except OSError as exc:
            raise WebSocketError(f"the connection failed during the handshake ({exc})") from None
        if not chunk:
            raise WebSocketError("the connection closed during the handshake")
        data += chunk
    raw, _, rest = data.partition(b"\r\n\r\n")
    try:
        lines = raw.decode("latin-1").split("\r\n")
    except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes every byte
        raise WebSocketError("the HTTP head is not text") from None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not name or name != name.strip():
            raise WebSocketError("the HTTP head has a malformed header line")
        key = name.lower()
        if key in headers:
            headers[key] = f"{headers[key]}, {value.strip()}"
        else:
            headers[key] = value.strip()
    return HttpHead(lines[0], headers), rest


def header_tokens(value: str) -> set[str]:
    """The comma-separated tokens of a header value, lower-cased."""
    return {token.strip().lower() for token in value.split(",") if token.strip()}


def encode_frame(opcode: int, payload: bytes, *, mask: bool, fin: bool = True) -> bytes:
    """One frame; a client masks every frame it sends, a server never does."""
    first = (0x80 if fin else 0) | opcode
    length = len(payload)
    mask_bit = 0x80 if mask else 0
    if length < 126:
        head = struct.pack("!BB", first, mask_bit | length)
    elif length < 1 << 16:
        head = struct.pack("!BBH", first, mask_bit | 126, length)
    else:
        head = struct.pack("!BBQ", first, mask_bit | 127, length)
    if not mask:
        return head + payload
    masking_key = secrets.token_bytes(4)
    return head + masking_key + apply_mask(payload, masking_key)


def apply_mask(payload: bytes, masking_key: bytes) -> bytes:
    """XOR *payload* with the repeated 4-byte *masking_key* (its own inverse)."""
    if not payload:
        return payload
    repeated = (masking_key * (len(payload) // 4 + 1))[: len(payload)]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(repeated, "big")).to_bytes(
        len(payload), "big"
    )


class WebSocket:
    """One established WebSocket connection, either side.

    One thread reads (:meth:`receive`); any thread may send, as sends are serialized. A ping is
    answered and a pong ignored inside :meth:`receive`, which returns each text message whole
    and ``None`` once the peer closed the connection.
    """

    def __init__(
        self,
        sock: socket.socket,
        *,
        client: bool,
        buffered: bytes = b"",
        max_message_bytes: int = MAX_MESSAGE_BYTES,
    ) -> None:
        self._sock = sock
        self._client = client
        self._buffer = bytearray(buffered)
        self._max = max_message_bytes
        self._send_lock = threading.Lock()
        self._close_sent = False
        self._closed = False

    @property
    def closed(self) -> bool:
        """``True`` once either side closed it or it failed."""
        return self._closed

    def send_text(self, text: str) -> None:
        """Send one text message; raises :class:`WebSocketError` if the connection failed."""
        self._send(OP_TEXT, text.encode("utf-8"))

    def receive(self) -> str | None:
        """The next text message, or ``None`` when the peer closed the connection."""
        parts: list[bytes] = []
        size = 0
        message_opcode: int | None = None
        while True:
            fin, opcode, payload = self._read_frame()
            if opcode in CONTROL_OPCODES:
                if opcode == OP_PING:
                    self._send(OP_PONG, payload)
                elif opcode == OP_CLOSE:
                    self._answer_close(payload)
                    return None
                continue
            if opcode == OP_CONTINUATION:
                if message_opcode is None:
                    self._fail(CLOSE_PROTOCOL_ERROR, "a continuation frame without a message")
            elif message_opcode is not None:
                self._fail(CLOSE_PROTOCOL_ERROR, "a new message inside a fragmented one")
            else:
                message_opcode = opcode
            size += len(payload)
            if size > self._max:
                self._fail(CLOSE_TOO_BIG, "the message is larger than the limit")
            parts.append(payload)
            if fin:
                break
        if message_opcode != OP_TEXT:
            self._fail(CLOSE_UNSUPPORTED, "only text messages are accepted")
        try:
            return b"".join(parts).decode("utf-8")
        except UnicodeDecodeError:
            self._fail(CLOSE_INVALID_DATA, "a text message is not UTF-8")

    def close(self, code: int = CLOSE_NORMAL, reason: str = "") -> None:
        """Send a close frame if none was sent, then close the socket (idempotent)."""
        if not self._closed:
            self._send_close(code, reason)
        self._shutdown()

    def _send(self, opcode: int, payload: bytes) -> None:
        with self._send_lock:
            if self._closed or self._close_sent:
                raise WebSocketError("the connection is closed")
            try:
                self._sock.sendall(encode_frame(opcode, payload, mask=self._client))
            except OSError as exc:
                self._closed = True
                raise WebSocketError(f"the connection failed ({exc})") from None

    def _send_close(self, code: int, reason: str) -> None:
        with self._send_lock:
            if self._close_sent or self._closed:
                return
            self._close_sent = True
            payload = struct.pack("!H", code) + reason.encode("utf-8")[:120]
            try:
                self._sock.sendall(encode_frame(OP_CLOSE, payload, mask=self._client))
            except OSError:
                self._closed = True

    def _answer_close(self, payload: bytes) -> None:
        code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else CLOSE_NORMAL
        self._send_close(code if 1000 <= code < 5000 else CLOSE_PROTOCOL_ERROR, "")
        self._shutdown()

    def _fail(self, code: int, message: str) -> NoReturn:
        self._send_close(code, message)
        self._shutdown()
        raise WebSocketError(message)

    def _shutdown(self) -> None:
        self._closed = True
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        self._sock.close()

    def _read_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            try:
                chunk = self._sock.recv(max(65536, count - len(self._buffer)))
            except OSError as exc:
                self._closed = True
                raise WebSocketError(f"the connection failed ({exc})") from None
            if not chunk:
                self._closed = True
                raise WebSocketError("the connection closed without a close frame")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:count])
        del self._buffer[:count]
        return data

    def _read_frame(self) -> tuple[bool, int, bytes]:
        first, second = self._read_exact(2)
        fin = bool(first & 0x80)
        if first & 0x70:
            self._fail(CLOSE_PROTOCOL_ERROR, "a frame uses an extension that was not negotiated")
        opcode = first & 0x0F
        if opcode not in CONTROL_OPCODES | DATA_OPCODES:
            self._fail(CLOSE_PROTOCOL_ERROR, f"unknown opcode {opcode}")
        masked = bool(second & 0x80)
        if masked == self._client:
            self._fail(CLOSE_PROTOCOL_ERROR, "a frame's masking is wrong for its direction")
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read_exact(8))[0]
        if opcode in CONTROL_OPCODES and (length > 125 or not fin):
            self._fail(CLOSE_PROTOCOL_ERROR, "a control frame is fragmented or too long")
        if length > self._max:
            self._fail(CLOSE_TOO_BIG, "a frame is larger than the limit")
        masking_key = self._read_exact(4) if masked else b""
        payload = self._read_exact(length)
        if masked:
            payload = apply_mask(payload, masking_key)
        return fin, opcode, payload


def connect(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout_seconds: float = 10.0,
    max_message_bytes: int = MAX_MESSAGE_BYTES,
) -> WebSocket:
    """Open a client connection to ``ws://host:port[/path]`` or ``unix://PATH`` (path ``/rpc``).

    The handshake runs with *timeout_seconds*; the connection then blocks without a timeout.
    Raises :class:`WebSocketError` (a ``401`` answer included).
    """
    parts = urlsplit(url)
    if parts.scheme == "ws" and parts.hostname:
        family = socket.AF_INET6 if ":" in parts.hostname else socket.AF_INET
        address: str | tuple[str, int] = (parts.hostname, parts.port or 80)
        host_header = f"{parts.hostname}:{parts.port or 80}"
        if family == socket.AF_INET6:
            host_header = f"[{parts.hostname}]:{parts.port or 80}"
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    elif parts.scheme == "unix" and url.startswith("unix://") and len(url) > len("unix://"):
        family = socket.AF_UNIX
        address = url[len("unix://") :]
        host_header = "localhost"
        path = "/rpc"
    else:
        raise WebSocketError(f"{url!r} is not a ws:// or unix:// URL")
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(timeout_seconds)
    try:
        sock.connect(address)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host_header}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        for name, value in (headers or {}).items():
            if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
                raise WebSocketError("a header contains a line break")
            lines.append(f"{name}: {value}")
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        head, rest = read_head(sock)
        status = head.start_line.split(" ", 2)
        if len(status) < 2 or status[0] != "HTTP/1.1" or status[1] != "101":
            raise WebSocketError(f"the server refused the upgrade ({head.start_line})")
        if (
            head.header("upgrade").lower() != "websocket"
            or "upgrade" not in header_tokens(head.header("connection"))
            or head.header("sec-websocket-accept") != accept_key(key)
        ):
            raise WebSocketError("the server's upgrade answer is not valid")
        if head.header("sec-websocket-extensions") or head.header(COMPRESSION_HEADER):
            raise WebSocketError("the server enabled an extension that was not asked for")
    except OSError as exc:
        sock.close()
        raise WebSocketError(f"cannot connect to {url} ({exc})") from None
    except WebSocketError:
        sock.close()
        raise
    sock.settimeout(None)
    return WebSocket(sock, client=True, buffered=rest, max_message_bytes=max_message_bytes)
