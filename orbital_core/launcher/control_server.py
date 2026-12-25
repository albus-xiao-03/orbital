"""The launcher's ``/l1/`` interface for the host, authenticated with the launcher key (plan R1a
7.1, 7.4, 8.6; D29).

- ``GET /l1/hello``: instance, epoch, project root, versions (launcher, Claude Code, the managed
  settings' digest, Landlock's ABI) and the qualification records that apply (D32).
- ``POST /l1/lease``: the host's lease; one naming an earlier epoch of the launcher is refused
  ``409 epoch_superseded`` (fenced).
- ``POST /l1/commands``: one command, idempotent by its id: ``{"receipt": ...}``.
- ``GET /l1/commands/<id>``: the receipt of a command (``404`` when none was received).
- ``GET /l1/dispatches/<id>`` (with ``?reconcile=1`` the host's reconciliation read: an id
  never opened is tombstoned and answered ``never_opened``, section 8.6); ``GET
  /l1/transitions/<id>``, with its drain's state (``not received`` releases nothing); ``GET
  /l1/extensions/<decision id>``, the one outcome.
- ``GET /l1/state?after=&limit=&dispatch=&transition=&since=``: the launcher's record, as a
  stream: process facts, gate events and admission records.
- ``GET /l1/context?session=``: the effective context the launcher derives, for section 6.4's
  document, and a session's history head (with ``as_is=1`` the head of its transcript as it
  is, read without recording, for an adoption's document, section 8.4 step 8). With
  ``engagement=`` (R2 section 8.1) it lists that engagement's worker plugin as the launcher
  hashes it now (``skills``), or what differs from its record (``skill_problems``).
- ``GET /l1/terminals/<id>/output?offset=&wait=`` and ``GET /l1/terminals/<id>/screen`` (R3
  section 6.1): the interactive terminal's output from an offset, waiting up to 25 s for it,
  and its screen snapshot (``monitor_endpoints.py``).

Every answer carries the launcher's boot-clock time ``boot_ns``; every lease and command from
the host carries its clock stamp, from which the launcher keeps its time bound (D29).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Protocol, cast

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.utils import is_uuid, parse_time
from orbital_core.bridges.server.json_request_handler import (
    JsonHttpServer,
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import (
    LAUNCHER_COMMANDS_PATH,
    LAUNCHER_CONTEXT_PATH,
    LAUNCHER_DISPATCHES_PATH,
    LAUNCHER_EXTENSIONS_PATH,
    LAUNCHER_HELLO_PATH,
    LAUNCHER_LEASE_PATH,
    LAUNCHER_STATE_PATH,
    LAUNCHER_TERMINALS_PATH,
    LAUNCHER_TRANSITIONS_PATH,
    TERMINAL_OUTPUT,
    TERMINAL_SCREEN,
    path_segments,
)
from orbital_core.launcher.launcher_store import LauncherStoreError

MAX_RECORDS = 1000
MAX_OFFSET = 2**53
# The test profile's route for a session's stand-in (plan R1a 11.2, IT-13c (f) and (g)); the
# launcher answers 404 for it unless it was started with ``serve --test-profile``.
LAUNCHER_TEST_SESSION_PATH = "/l1/test/session"
# The test profile's route that gives you the interactive terminal's writer role, as Take
# Control will (R3 section 6.6); 404 unless the launcher was started with ``--test-profile``.
LAUNCHER_TEST_WRITER_PATH = "/l1/test/writer"


class LauncherRefusalError(Exception):
    """A ``/l1/`` request the launcher refuses: *status*, *code* and *message*."""

    def __init__(self, status: int, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class LauncherApi(Protocol):
    """What the handler asks of the launcher service."""

    def hello_document(self) -> dict[str, Any]: ...

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def command(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def command_status(self, command_id: str) -> dict[str, Any]: ...

    def dispatch_document(self, dispatch_id: str, *, reconcile: bool = False) -> dict[str, Any]: ...

    def transition_document(self, transition_id: str) -> dict[str, Any]: ...

    def extension_document(self, decision_id: str) -> dict[str, Any]: ...

    def state_document(
        self,
        *,
        after: int,
        limit: int,
        dispatch_id: str | None,
        transition_id: str | None,
        since: datetime | None,
    ) -> dict[str, Any]: ...

    def context_document(
        self, session_id: str | None, *, as_is: bool = False, engagement_id: str | None = None
    ) -> dict[str, Any]: ...

    def test_session(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def terminal_output(
        self, terminal_id: str, offset: int, wait_seconds: float
    ) -> dict[str, Any]: ...

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]: ...

    def test_writer(self, document: Mapping[str, Any]) -> dict[str, Any]: ...


class LauncherServing(Protocol):
    launcher: LauncherApi


class ControlRequestHandler(JsonRequestHandler):
    """Routes ``/l1/``; every request is verified with the launcher key."""

    failure_message = "The launcher failed unexpectedly while handling the request."

    @property
    def launcher(self) -> LauncherApi:
        return cast(LauncherServing, self.server).launcher

    def route(self, request: Request) -> Reply:
        try:
            return self._route(request)
        except LauncherRefusalError as refusal:
            raise RequestError(refusal.status, refusal.code, str(refusal)) from None
        except LauncherStoreError as exc:
            # A failed write refuses the operation whole (section 8.6): nothing applied.
            raise RequestError(
                503,
                ErrorCode.STORAGE_UNAVAILABLE,
                f"The launcher's record failed ({exc}); nothing was applied.",
            ) from None

    def _route(self, request: Request) -> Reply:
        launcher = self.launcher
        path = request.path
        if path == LAUNCHER_HELLO_PATH:
            self.require_method(request, "GET")
            return Reply(200, launcher.hello_document())
        if path == LAUNCHER_LEASE_PATH:
            self.require_method(request, "POST")
            return Reply(200, launcher.lease(request.json()))
        if path == LAUNCHER_COMMANDS_PATH:
            self.require_method(request, "POST")
            return Reply(200, launcher.command(request.json()))
        if path == LAUNCHER_STATE_PATH:
            self.require_method(request, "GET")
            return Reply(
                200,
                launcher.state_document(
                    after=request.query_int("after", 0, minimum=0, maximum=2**53),
                    limit=request.query_int("limit", 100, minimum=1, maximum=MAX_RECORDS),
                    dispatch_id=_optional_id(request, "dispatch"),
                    transition_id=_optional_id(request, "transition"),
                    since=_optional_time(request, "since"),
                ),
            )
        if path == LAUNCHER_CONTEXT_PATH:
            self.require_method(request, "GET")
            session = _optional_id(request, "session")
            as_is = _flag(request, "as_is")
            engagement = _optional_id(request, "engagement")
            return Reply(
                200, launcher.context_document(session, as_is=as_is, engagement_id=engagement)
            )
        if path == LAUNCHER_TEST_SESSION_PATH:
            self.require_method(request, "POST")
            return Reply(200, launcher.test_session(request.json()))
        if path == LAUNCHER_TEST_WRITER_PATH:
            self.require_method(request, "POST")
            return Reply(200, launcher.test_writer(request.json()))
        terminal = path_segments(path, LAUNCHER_TERMINALS_PATH + "/")
        if terminal is not None:
            return self._terminal(request, terminal)
        by_id: dict[str, Callable[[str], dict[str, Any]]] = {
            LAUNCHER_COMMANDS_PATH: launcher.command_status,
            LAUNCHER_DISPATCHES_PATH: launcher.dispatch_document,
            LAUNCHER_TRANSITIONS_PATH: launcher.transition_document,
            LAUNCHER_EXTENSIONS_PATH: launcher.extension_document,
        }
        for prefix, read in by_id.items():
            segments = path_segments(path, prefix + "/")
            if segments is None:
                continue
            if len(segments) != 1 or not is_uuid(segments[0]):
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "The path needs one id.")
            self.require_method(request, "GET")
            if prefix == LAUNCHER_DISPATCHES_PATH:
                reconcile = _flag(request, "reconcile")
                return Reply(200, launcher.dispatch_document(segments[0], reconcile=reconcile))
            return Reply(200, read(segments[0]))
        raise self.unknown_route(request)

    def _terminal(self, request: Request, segments: tuple[str, ...]) -> Reply:
        """``GET /l1/terminals/<id>/output?offset=&wait=`` (the offset required, the wait
        0-25 s) and ``GET /l1/terminals/<id>/screen``."""
        if (
            len(segments) != 2
            or not is_uuid(segments[0])
            or segments[1] not in (TERMINAL_OUTPUT, TERMINAL_SCREEN)
        ):
            raise RequestError(
                400,
                ErrorCode.INVALID_REQUEST,
                "The path needs a terminal id, then output or screen.",
            )
        self.require_method(request, "GET")
        terminal_id, read = segments
        if read == TERMINAL_SCREEN:
            return Reply(200, self.launcher.terminal_screen(terminal_id))
        if not request.query_value("offset"):
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, "The query parameter offset is required."
            )
        offset = request.query_int("offset", 0, minimum=0, maximum=MAX_OFFSET)
        wait = request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)
        return Reply(200, self.launcher.terminal_output(terminal_id, offset, wait))


def _flag(request: Request, name: str) -> bool:
    """A query flag: absent is ``False``, ``1`` is ``True``, anything else ``400``."""
    value = request.query_value(name)
    if value is None:
        return False
    if value != "1":
        raise RequestError(400, ErrorCode.INVALID_REQUEST, f"{name} takes the value 1.")
    return True


def _optional_id(request: Request, name: str) -> str | None:
    value = request.query_value(name)
    if value is not None and not is_uuid(value):
        raise RequestError(400, ErrorCode.INVALID_REQUEST, f"{name} must be an id.")
    return value


def _optional_time(request: Request, name: str) -> datetime | None:
    value = request.query_value(name)
    if value is None:
        return None
    try:
        return parse_time(value, name)
    except ValueError as exc:
        raise RequestError(400, ErrorCode.INVALID_REQUEST, f"{exc}.") from None


class ControlServer(JsonHttpServer):
    """Serves ``/l1/`` for the host service's launcher link under the launcher key."""

    def __init__(
        self,
        address: tuple[str, int],
        launcher: LauncherApi,
        *,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        authenticator: MessageAuthenticator,
    ) -> None:
        self.launcher = launcher
        super().__init__(
            address,
            ControlRequestHandler,
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
            authenticator=authenticator,
        )
