"""The shared request base of every ORBITAL HTTP interface.

The host service's agent gateway and operator socket, the launcher's ``/l1/``, the relay's
``/r1/`` and the executor's interfaces handle a request in the order R1's bridge server does:
framing, authentication, routing, then exactly one response, signed whenever the request
carried a well-formed nonce. A route returns a :class:`Reply` or raises :class:`RequestError`;
it never writes to the connection itself.

This module depends only on ``models``, ``auth`` and ``bridges/utils.py``, so the launcher and
the relay can import it (plan R1a section 9).
"""

from __future__ import annotations

import logging
import re
import socket
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any, ClassVar, cast
from urllib.parse import parse_qs, urlsplit

from orbital_core.bridges.auth.errors import AuthenticationError
from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.utils import PROTOCOL_HEADER, PROTOCOL_VERSION, SCHEME, header_value
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.utils import (
    JSON_CONTENT_TYPE,
    SERVICE_NAME,
    decode_json_object,
    encode_json,
)

CONTENT_LENGTH_PATTERN = re.compile(r"[0-9]{1,15}")
MAX_QUERY_FIELDS = 32


class RequestError(Exception):
    """A route's refusal: answer *status* with the error document of *code* and *message*.

    *extra* adds top-level fields to the error document (a ``/v2/`` refusal's ``reason``, for
    example); ``/v1/`` routes never pass it, so their documents keep R1's exact shape.
    """

    def __init__(
        self,
        status: int,
        code: ErrorCode,
        message: str,
        *,
        task_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
        headers: Sequence[tuple[str, str]] = (),
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.task_id = task_id
        self.extra = dict(extra) if extra else {}
        self.headers = tuple(headers)

    @classmethod
    def of(
        cls,
        code: ErrorCode,
        message: str,
        *,
        task_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> RequestError:
        """The refusal with *code*'s own HTTP status (:attr:`ErrorCode.http_status`)."""
        status = code.http_status
        if status is None:
            raise ValueError(f"{code} is not a code a server answers with")
        return cls(status, code, message, task_id=task_id, extra=extra)


@dataclass(frozen=True, slots=True)
class Request:
    """One framed (and, where the interface requires it, authenticated) request.

    ``key`` is the authenticator that verified it (``None`` on an interface without one), so a
    route can tell which key spoke even if the server's key was replaced since.
    """

    method: str
    target: str
    path: str
    query: Mapping[str, tuple[str, ...]]
    headers: Mapping[str, str]
    body: bytes
    peer: str
    key: MessageAuthenticator | None = None

    def json(self) -> dict[str, Any]:
        """The body as a strictly decoded JSON object; a ``400 invalid_request`` otherwise."""
        try:
            return decode_json_object(self.body)
        except ValueError as exc:
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, f"Invalid request body: {exc}."
            ) from None

    def query_values(self, name: str) -> tuple[str, ...]:
        """Every value of query parameter *name*, in order (``()`` when absent)."""
        return self.query.get(name, ())

    def query_value(self, name: str) -> str | None:
        """The one value of query parameter *name*, ``None`` when absent; given twice is a
        ``400 invalid_request``."""
        values = self.query_values(name)
        if len(values) > 1:
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, f"The query parameter {name} is given twice."
            )
        return values[0] if values else None

    def query_int(self, name: str, default: int, *, minimum: int, maximum: int) -> int:
        """Query parameter *name* as an integer within ``[minimum, maximum]``, or *default*.
        Only ASCII digits make one: ``str.isdigit`` also takes other scripts' digits, some
        of which ``int`` reads (Arabic-Indic or fullwidth digits) and some not (a
        superscript two), and the agent gateway counts a waiting read by its ASCII
        ``wait`` (R2 section 6.6)."""
        text = self.query_value(name)
        if text is None or text == "":
            return default
        if not (text.isascii() and text.isdigit()) or not minimum <= int(text) <= maximum:
            raise RequestError(
                400,
                ErrorCode.INVALID_REQUEST,
                f"The query parameter {name} must be an integer from {minimum} to {maximum}.",
            )
        return int(text)


@dataclass(frozen=True, slots=True)
class Reply:
    """A route's answer: the status, the JSON document and any extra headers."""

    status: int
    document: Mapping[str, Any]
    headers: tuple[tuple[str, str], ...] = field(default=())


class JsonServing:
    """What a request handler needs from its server; mixed into each component's server.

    :attr:`authenticator` is read once per request, so a component can replace its key while it
    serves (the host's coordinator credential rotates); ``None`` means that no key exists, and
    an interface that requires one then refuses every request with ``401``.
    """

    log: logging.Logger
    max_request_bytes: int
    socket_timeout_seconds: float

    def init_serving(
        self,
        *,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        authenticator: MessageAuthenticator | None = None,
    ) -> None:
        if max_request_bytes < 1 or socket_timeout_seconds <= 0:
            raise ValueError("max_request_bytes and socket_timeout_seconds must be positive")
        self.log = log
        self.max_request_bytes = max_request_bytes
        self.socket_timeout_seconds = socket_timeout_seconds
        self._authenticator = authenticator

    @property
    def authenticator(self) -> MessageAuthenticator | None:
        """The authenticator of the next request (``None``: no key yet, or none needed)."""
        return self._authenticator

    def set_authenticator(self, authenticator: MessageAuthenticator | None) -> None:
        """Replace the key for every later request (an in-flight request keeps its own)."""
        self._authenticator = authenticator


class JsonHttpServer(JsonServing, ThreadingHTTPServer):
    """A threading HTTP server on TCP (IPv4 or IPv6) for one :class:`JsonRequestHandler`.

    It binds on construction, so :attr:`port` is known even when the port asked for is 0.
    """

    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[JsonRequestHandler],
        *,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        authenticator: MessageAuthenticator | None = None,
    ) -> None:
        self.init_serving(
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
            authenticator=authenticator,
        )
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, handler)

    def server_bind(self) -> None:
        # Skip HTTPServer.server_bind, which does a reverse DNS lookup of the bind address.
        TCPServer.server_bind(self)
        self.server_name = str(self.server_address[0])
        self.server_port = int(self.server_address[1])

    @property
    def port(self) -> int:
        """The port the server is listening on."""
        return int(self.server_address[1])


class JsonRequestHandler(BaseHTTPRequestHandler):
    """Framing, authentication, routing and a (signed) JSON response, in that order.

    Subclasses implement :meth:`route`. With :attr:`authenticated` true (the default) every
    request must carry a valid signature under the server's current key, and every response to
    a request with a well-formed nonce is signed, ``401``, ``411`` and ``413`` included. With it
    false (the operator's Unix socket, whose access is the socket's own) nothing is verified
    or signed, and :meth:`admit` decides who may speak.

    Every response closes its connection, unless :attr:`keep_alive` is true (R3's monitor
    interface) and the request was read whole and authenticated: that connection then stays
    open for the client's next request, until the client closes it, sends
    ``Connection: close`` or an HTTP/1.0 request, or sends nothing for the socket timeout.
    """

    protocol_version = "HTTP/1.1"
    server_version = SERVICE_NAME
    authenticated: ClassVar[bool] = True
    keep_alive: ClassVar[bool] = False
    failure_message: ClassVar[str] = (
        "The bridge server failed unexpectedly while handling the request."
    )

    @property
    def serving(self) -> JsonServing:
        """The server, as the settings this handler reads."""
        return cast(JsonServing, self.server)

    def setup(self) -> None:
        super().setup()
        # A per-connection socket timeout, so a slow client cannot hold a thread.
        self.connection.settimeout(self.serving.socket_timeout_seconds)

    def version_string(self) -> str:
        return SERVICE_NAME

    def log_message(self, format: str, *args: Any) -> None:
        self.serving.log.debug("%s %s", self.peer_text(), format % args)

    def peer_text(self) -> str:
        """``host:port`` of the client, or ``local`` on a Unix socket, for logs."""
        address = self.client_address
        if isinstance(address, tuple) and len(address) >= 2:
            return f"{address[0]}:{address[1]}"
        return "local"

    # http.server dispatches on do_<METHOD>; every method goes through the same pipeline.
    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def do_PUT(self) -> None:
        self._handle()

    def do_DELETE(self) -> None:
        self._handle()

    def do_PATCH(self) -> None:
        self._handle()

    def route(self, request: Request) -> Reply:
        """Answer one request; raise :class:`RequestError` to refuse it."""
        raise NotImplementedError

    def admit(self, request: Request) -> None:
        """Refuse a request before routing, by raising :class:`RequestError` (default: none)."""

    def error_document(
        self,
        code: ErrorCode,
        message: str,
        task_id: str | None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The error body ``{"error": {...}, "task_id": ...}``, plus *extra* fields."""
        document: dict[str, Any] = {"error": ErrorDetail(code, message).to_dict()}
        document["task_id"] = task_id
        for key, value in (extra or {}).items():
            if key in document:
                raise ValueError(f"an error document cannot redefine {key!r}")
            document[key] = value
        return document

    @staticmethod
    def require_method(request: Request, *allowed: str) -> None:
        """Refuse any method but *allowed* with ``405`` and an ``Allow`` header."""
        if request.method not in allowed:
            names = ", ".join(allowed)
            raise RequestError(
                405,
                ErrorCode.INVALID_REQUEST,
                f"{request.method} is not allowed on {request.target}; use {names}.",
                headers=(("Allow", names),),
            )

    @staticmethod
    def unknown_route(request: Request) -> RequestError:
        """The ``404 invalid_request`` for a path this interface does not serve."""
        return RequestError(404, ErrorCode.INVALID_REQUEST, f"Unknown route {request.target}.")

    def _handle(self) -> None:
        self._responded = False
        self._reusable = False
        started = time.monotonic()
        method = self.command
        target = normalize_target(self.path)
        headers = dict(self.headers.items())
        authenticator = self.serving.authenticator if self.authenticated else None
        nonce = authenticator.request_nonce(headers) if authenticator is not None else None
        status = 0
        try:
            status = self._process(method, target, headers, authenticator, nonce)
        except Exception:
            self.serving.log.exception("unexpected error while handling %s %s", method, target)
            if not self._responded:
                self._reusable = False
                document = self.error_document(ErrorCode.SERVER_ERROR, self.failure_message, None)
                status = self._respond(authenticator, method, target, nonce, 500, document)
        self.serving.log.info(
            "%s %s -> %s in %.3f s",
            method,
            target.partition("?")[0],
            status or "closed",
            time.monotonic() - started,
        )

    def _process(
        self,
        method: str,
        target: str,
        headers: dict[str, str],
        authenticator: MessageAuthenticator | None,
        nonce: str | None,
    ) -> int:
        def refuse(error: RequestError) -> int:
            document = self.error_document(error.code, error.message, error.task_id, error.extra)
            return self._respond(
                authenticator, method, target, nonce, error.status, document, error.headers
            )

        try:
            length = self._framing(method, headers)
        except RequestError as error:
            return refuse(error)
        try:
            body = self.rfile.read(length) if length else b""
        except OSError:
            self.close_connection = True
            return 0
        if len(body) != (length or 0):
            self.close_connection = True
            return 0
        if self.authenticated:
            if authenticator is None:
                self.serving.log.warning("refused %s %s: no key is configured", method, target)
                missing = RequestError(
                    401,
                    ErrorCode.UNAUTHORIZED,
                    "no_credential: this interface has no key yet",
                    headers=(("WWW-Authenticate", SCHEME),),
                )
                return refuse(missing)
            try:
                authenticator.verify_request(method, target, headers, body)
            except AuthenticationError as exc:
                self.serving.log.warning(
                    "authentication failed for %s %s from %s: %s",
                    method,
                    target,
                    self.peer_text(),
                    exc,
                )
                message = f"{exc.reason.value}: {exc.detail}" if exc.detail else exc.reason.value
                failed = RequestError(
                    401, ErrorCode.UNAUTHORIZED, message, headers=(("WWW-Authenticate", SCHEME),)
                )
                return refuse(failed)
            if nonce is None:  # verify_request guarantees a well-formed nonce
                raise RuntimeError("an authenticated request has no nonce")
        # Read whole and authenticated: a keep-alive interface may read the next request on
        # this connection.
        self._reusable = True
        path, _, query_text = target.partition("?")
        try:
            query = parse_query(query_text)
        except ValueError as exc:
            return refuse(RequestError(400, ErrorCode.INVALID_REQUEST, str(exc)))
        request = Request(
            method, target, path, query, headers, body, self.peer_text(), authenticator
        )
        try:
            self.admit(request)
            reply = self.route(request)
        except RequestError as error:
            return refuse(error)
        return self._respond(
            authenticator, method, target, nonce, reply.status, reply.document, reply.headers
        )

    def _framing(self, method: str, headers: Mapping[str, str]) -> int | None:
        if header_value(headers, "Transfer-Encoding") is not None:
            raise RequestError(
                411,
                ErrorCode.INVALID_REQUEST,
                "Chunked request bodies are not supported; send Content-Length.",
            )
        try:
            length = parse_content_length(header_value(headers, "Content-Length"))
        except ValueError as exc:
            raise RequestError(400, ErrorCode.INVALID_REQUEST, str(exc)) from None
        if method == "POST" and length is None:
            raise RequestError(
                411, ErrorCode.INVALID_REQUEST, "A POST request needs a Content-Length header."
            )
        if method != "POST" and length:
            raise RequestError(
                411, ErrorCode.INVALID_REQUEST, f"A {method} request must not have a body."
            )
        limit = self.serving.max_request_bytes
        if length is not None and length > limit:
            raise RequestError(
                413,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The request body is {length} bytes; this server accepts at most {limit} bytes.",
            )
        return length

    def _respond(
        self,
        authenticator: MessageAuthenticator | None,
        method: str,
        target: str,
        nonce: str | None,
        status: int,
        document: Mapping[str, Any],
        extra_headers: Iterable[tuple[str, str]] = (),
    ) -> int:
        body = encode_json(document)
        # parse_request set close_connection from the request's version and Connection header.
        keep = self.keep_alive and self._reusable and not self.close_connection
        self.send_response(status)
        self.send_header("Content-Type", JSON_CONTENT_TYPE)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "keep-alive" if keep else "close")
        self.send_header("Cache-Control", "no-store")
        if authenticator is not None and nonce is not None:
            signed = authenticator.sign_response(method, target, nonce, status, body)
            for name, value in signed.items():
                self.send_header(name, value)
        else:
            self.send_header(PROTOCOL_HEADER, PROTOCOL_VERSION)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = not keep
        self._responded = True
        return status


def normalize_target(target: str) -> str:
    """The origin-form path (and query) of a request target, which is what a client signs.

    A proxy may forward an absolute-form target (``http://host:port/v1/...``); only its path
    and query are kept.
    """
    if target.startswith(("http://", "https://")):
        parts = urlsplit(target)
        path = parts.path or "/"
        return f"{path}?{parts.query}" if parts.query else path
    return target


def parse_content_length(value: str | None) -> int | None:
    """The ``Content-Length`` as an integer, ``None`` if absent; ``ValueError`` if malformed."""
    if value is None:
        return None
    text = value.strip()
    if not CONTENT_LENGTH_PATTERN.fullmatch(text):
        raise ValueError(f"The Content-Length header {value!r} is not a valid length.")
    return int(text)


def parse_query(text: str) -> dict[str, tuple[str, ...]]:
    """A query string as ``{name: (value, ...)}``; ``ValueError`` if it is malformed."""
    if not text:
        return {}
    try:
        parsed = parse_qs(
            text,
            keep_blank_values=True,
            strict_parsing=True,
            encoding="utf-8",
            errors="strict",
            max_num_fields=MAX_QUERY_FIELDS,
        )
    except (ValueError, UnicodeDecodeError):
        raise ValueError("The query string is malformed.") from None
    return {name: tuple(values) for name, values in parsed.items()}
