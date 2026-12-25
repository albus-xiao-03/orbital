"""The relay's ``/r1/`` interface, authenticated with the relay key (plan R1a 7.1, 7.4, 8.1;
R3 6.10, 7.1-7.3, 12.5).

R1a's routes:

- ``GET /r1/hello``: instance, epoch, thread C, versions and the app-server connection.
- ``POST /r1/lease``: the host's lease; one naming an earlier epoch of the relay is refused
  ``409 epoch_superseded`` (fenced).
- ``GET /r1/attestations?thread=&digest=&wait_ms=``: ``{"attestation": ...}``, the oldest valid
  unconsumed attestation of the digest on the thread, or ``null`` after waiting at most
  ``wait_ms`` (at most 10 s). Without ``digest``: ``{"attestations": [...]}``, the ledger,
  newest first (``thread`` and ``limit`` optional).
- ``POST /r1/attestations/<id>/consume`` ``{"bound_kind", "bound_id"}``: the host's intake
  consumed it; a repeat is answered the same, another consumer ``409``, an unknown id ``404``.

The structured path (R3 7.1), which ``orbital-codex probe`` uses in F-C and the host from R3's
Phase 1 on:

- ``GET /r1/status``: the writer, the TUI, the app-server and its connections, the pending
  set's version and the feeds' last numbers.
- ``GET /r1/notifications?after=&limit=&wait_ms=`` and ``GET /r1/events?after=&limit=&wait_ms=``:
  long-polls of thread C's notifications and of the relay's events (ids, methods and verdicts,
  never text): the entries after number ``after``, waiting at most ``wait_ms`` (at most 10 s)
  for one; ``gap`` when entries after ``after`` were dropped or ``after`` is another life's
  (each answer names the relay's ``epoch``).
- ``GET /r1/server-requests?version=&wait_ms=``: the pending server requests and the set's
  version; with ``version``, once the set's version differs from it or after ``wait_ms``.
- ``POST /r1/server-requests/<incarnation>/<sequence>/answer``: an answer bound to that
  occurrence (R3 7.2), applied once per request id; ``{"command": ...}`` with its outcome.
- ``POST /r1/rpc`` ``{"method", "params", "request_id"?}``: the allow-list
  (``thread_attachment``): reads answered as the app-server answers them, ``turn/start`` and
  ``turn/interrupt`` once per request id.
- ``GET /r1/commands/<request_id>``: an outcome query (R3 6.10), for answers, writes and
  terminal commands alike.
- ``POST /r1/handoff`` ``{"writer": "tui"|"probe"}``: the writer handoff (R3 7.3).
- ``POST /r1/probe/raw-answer`` ``{"connection", "incarnation", "rpc_request_id", "result"}``:
  ``serve --probe`` only (anywhere else the route does not exist, ``404``): an answer sent as it
  is on the named connection, around the guard, for F-C's check of identical successors.

The TUI as a terminal (R3 6.1, 6.6), which the host uses from R3's Phase 2 on; ``<id>`` is a
terminal's id, a canonical UUID (anything else is no route, ``404``):

- ``GET /r1/terminals``: the TUI's current launch (running, or just ended) and the one before,
  each a terminal with its facts, and the writer, the restarts and the app-server's state.
- ``GET /r1/terminals/<id>/output?offset=&wait_ms=``: the terminal's output from ``offset``
  (default 0), waiting at most ``wait_ms`` (at most 10 s) for a byte; an expired offset gets
  the screen's snapshot and the offset it reproduces instead.
- ``GET /r1/terminals/<id>/screen``: the terminal's screen snapshot.
- ``POST /r1/terminals/<id>/input`` ``{"request_id", "data", "recorded_at",
  "pending_version"}`` and ``POST /r1/terminals/<id>/resize`` ``{"request_id", "rows",
  "cols", "recorded_at", "pending_version"}``: the host's input and resizes, applied once per
  request id through the TUI's arbiter; ``{"command": ...}`` with its outcome, a refusal
  recorded too.

Every answer carries the relay's boot-clock time ``boot_ns`` (D29).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, cast

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import is_uuid
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import (
    CONSUME,
    RELAY_ATTESTATIONS_PATH,
    RELAY_HELLO_PATH,
    RELAY_PREFIX,
    RELAY_TERMINALS_PATH,
    TERMINAL_INPUT,
    TERMINAL_OUTPUT,
    TERMINAL_RESIZE,
    TERMINAL_SCREEN,
    path_segments,
)

# One definition for the relay and the host's link; re-exported for the relay's probe.
from orbital_core.bridges.utils import RELAY_COMMANDS_PATH as RELAY_COMMANDS_PATH

RELAY_LEASE_PATH = RELAY_PREFIX + "lease"
RELAY_STATUS_PATH = RELAY_PREFIX + "status"
RELAY_NOTIFICATIONS_PATH = RELAY_PREFIX + "notifications"
RELAY_EVENTS_PATH = RELAY_PREFIX + "events"
RELAY_SERVER_REQUESTS_PATH = RELAY_PREFIX + "server-requests"
RELAY_RPC_PATH = RELAY_PREFIX + "rpc"
RELAY_HANDOFF_PATH = RELAY_PREFIX + "handoff"
RELAY_RAW_ANSWER_PATH = RELAY_PREFIX + "probe/raw-answer"
ANSWER = "answer"
MAX_WAIT_MS = 10_000
MAX_LIST = 500
MAX_CURSOR = 2**53


class RelayRefusalError(Exception):
    """A ``/r1/`` request the relay refuses: *status*, *code* and *message*."""

    def __init__(self, status: int, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class RelayApi(Protocol):
    """What the handler asks of the relay service."""

    @property
    def probe_mode(self) -> bool: ...

    def hello_document(self) -> dict[str, Any]: ...

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def attestation(self, thread: str, digest: str, wait_seconds: float) -> dict[str, Any]: ...

    def attestations(self, thread: str | None, limit: int) -> dict[str, Any]: ...

    def consume(self, attestation_id: str, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def status_document(self) -> dict[str, Any]: ...

    def notifications_page(self, after: int, limit: int, wait_seconds: float) -> dict[str, Any]: ...

    def events_page(self, after: int, limit: int, wait_seconds: float) -> dict[str, Any]: ...

    def server_requests(self, version: int | None, wait_seconds: float) -> dict[str, Any]: ...

    def answer(self, occurrence_id: str, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def rpc(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def command(self, request_id: str) -> dict[str, Any]: ...

    def handoff(self, writer: str) -> dict[str, Any]: ...

    def raw_answer(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def terminals_document(self) -> dict[str, Any]: ...

    def terminal_output(
        self, terminal_id: str, offset: int, wait_seconds: float
    ) -> dict[str, Any]: ...

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]: ...

    def terminal_input(self, terminal_id: str, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def terminal_resize(self, terminal_id: str, document: Mapping[str, Any]) -> dict[str, Any]: ...


class RelayServing(Protocol):
    relay: RelayApi


class RelayRequestHandler(JsonRequestHandler):
    """Routes ``/r1/``; every request is verified with the relay key."""

    failure_message = "The relay failed unexpectedly while handling the request."

    @property
    def relay(self) -> RelayApi:
        return cast(RelayServing, self.server).relay

    def route(self, request: Request) -> Reply:
        try:
            return self._route(request)
        except RelayRefusalError as refusal:
            raise RequestError(refusal.status, refusal.code, str(refusal)) from None

    def _route(self, request: Request) -> Reply:
        path = request.path
        if path == RELAY_HELLO_PATH:
            self.require_method(request, "GET")
            return Reply(200, self.relay.hello_document())
        if path == RELAY_LEASE_PATH:
            self.require_method(request, "POST")
            return Reply(200, self.relay.lease(request.json()))
        if path == RELAY_ATTESTATIONS_PATH:
            self.require_method(request, "GET")
            return self._attestations(request)
        segments = path_segments(path, RELAY_ATTESTATIONS_PATH + "/")
        if segments is not None and len(segments) == 2 and segments[1] == CONSUME:
            self.require_method(request, "POST")
            return Reply(200, self.relay.consume(segments[0], request.json()))
        if path == RELAY_STATUS_PATH:
            self.require_method(request, "GET")
            return Reply(200, self.relay.status_document())
        if path in (RELAY_NOTIFICATIONS_PATH, RELAY_EVENTS_PATH):
            self.require_method(request, "GET")
            after = request.query_int("after", 0, minimum=0, maximum=MAX_CURSOR)
            limit = request.query_int("limit", MAX_LIST, minimum=1, maximum=MAX_LIST)
            wait = _wait_seconds(request)
            if path == RELAY_NOTIFICATIONS_PATH:
                return Reply(200, self.relay.notifications_page(after, limit, wait))
            return Reply(200, self.relay.events_page(after, limit, wait))
        if path == RELAY_SERVER_REQUESTS_PATH:
            self.require_method(request, "GET")
            version: int | None = None
            if request.query_value("version") is not None:
                version = request.query_int("version", 0, minimum=0, maximum=MAX_CURSOR)
            return Reply(200, self.relay.server_requests(version, _wait_seconds(request)))
        segments = path_segments(path, RELAY_SERVER_REQUESTS_PATH + "/")
        if segments is not None and len(segments) == 3 and segments[2] == ANSWER:
            self.require_method(request, "POST")
            occurrence = f"{segments[0]}/{segments[1]}"
            return Reply(200, self.relay.answer(occurrence, request.json()))
        if path == RELAY_RPC_PATH:
            self.require_method(request, "POST")
            return Reply(200, self.relay.rpc(request.json()))
        segments = path_segments(path, RELAY_COMMANDS_PATH + "/")
        if segments is not None and len(segments) == 1:
            self.require_method(request, "GET")
            return Reply(200, self.relay.command(segments[0]))
        if path == RELAY_HANDOFF_PATH:
            self.require_method(request, "POST")
            writer = request.json().get("writer")
            if not isinstance(writer, str):
                raise RelayRefusalError(
                    400, ErrorCode.INVALID_REQUEST, "A handoff names its writer: tui or probe."
                )
            return Reply(200, self.relay.handoff(writer))
        if path == RELAY_RAW_ANSWER_PATH and self.relay.probe_mode:
            self.require_method(request, "POST")
            return Reply(200, self.relay.raw_answer(request.json()))
        if path == RELAY_TERMINALS_PATH:
            self.require_method(request, "GET")
            return Reply(200, self.relay.terminals_document())
        segments = path_segments(path, RELAY_TERMINALS_PATH + "/")
        if segments is not None and len(segments) == 2 and is_uuid(segments[0]):
            return self._terminal(request, segments[0], segments[1])
        raise self.unknown_route(request)

    def _terminal(self, request: Request, terminal_id: str, part: str) -> Reply:
        """One terminal's routes: its output, its screen, its input and its resize."""
        if part == TERMINAL_OUTPUT:
            self.require_method(request, "GET")
            offset = request.query_int("offset", 0, minimum=0, maximum=MAX_CURSOR)
            wait = _wait_seconds(request)
            return Reply(200, self.relay.terminal_output(terminal_id, offset, wait))
        if part == TERMINAL_SCREEN:
            self.require_method(request, "GET")
            return Reply(200, self.relay.terminal_screen(terminal_id))
        if part == TERMINAL_INPUT:
            self.require_method(request, "POST")
            return Reply(200, self.relay.terminal_input(terminal_id, request.json()))
        if part == TERMINAL_RESIZE:
            self.require_method(request, "POST")
            return Reply(200, self.relay.terminal_resize(terminal_id, request.json()))
        raise self.unknown_route(request)

    def _attestations(self, request: Request) -> Reply:
        thread = request.query_value("thread")
        digest = request.query_value("digest")
        if digest is not None:
            if thread is None:
                raise RelayRefusalError(
                    400, ErrorCode.INVALID_REQUEST, "An attestation query names its thread."
                )
            wait_ms = request.query_int("wait_ms", 0, minimum=0, maximum=MAX_WAIT_MS)
            return Reply(200, self.relay.attestation(thread, digest, wait_ms / 1000))
        limit = request.query_int("limit", 100, minimum=1, maximum=MAX_LIST)
        return Reply(200, self.relay.attestations(thread, limit))


def _wait_seconds(request: Request) -> float:
    return request.query_int("wait_ms", 0, minimum=0, maximum=MAX_WAIT_MS) / 1000
