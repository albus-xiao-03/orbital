"""The executor's ``/x1/`` interface for the host, authenticated with the executor key (plan
R1a 7.1, 7.4, 8.6; D8, D29).

R1's ``/v1/`` routes moved to the host, which serves them byte for byte (section 7.7); the
worker side answers the host's executor link only:

- ``GET /x1/hello``: instance, epoch, release, the worker profile as the executor sees it, its
  cgroup, its lease and time bound.
- ``POST /x1/lease``: the host's lease; one naming an earlier epoch of the executor is refused
  ``409 epoch_superseded`` (fenced).
- ``POST /x1/commands``: one command (``open_tools``, ``freeze_tools``, ``terminate_tools``,
  ``close_tools``, ``deadline_prepare``, ``deadline_commit``, R2's ``deliver_reply``,
  ``reserve_capacity`` and ``cancel_reservation``, and R3's ``open_process`` and
  ``close_process`` for an interactive Claude Code process's dispatch), idempotent by its id:
  ``{"receipt": ..., "outbox_free": ...}``, R2 adding the outbox's free capacity after it.
- ``GET /x1/commands/<id>``: the receipt of a command (``404`` when none was received).
- ``GET /x1/state?dispatch=&after=&limit=``: each dispatch's tool tree (commands started,
  running, ended and reaped; under the protected profile its cgroup's ``populated`` and
  ``frozen``), its termination, and the executor's evidence stream. R2 adds
  ``events_after`` (the host's control cursor; absent, no events), ``events_limit`` (100,
  at most 500) and ``wait`` (at most 25 s): the control events after the cursor, the
  outbox's newest sequence, and each dispatch's ``reports``. The read returns at once when
  such events exist, else at the first new one or when ``wait`` ends; an empty answer then
  is the stream's heartbeat (R2 section 6.2).
- ``GET /x1/progress?after=&limit=&wait=`` (R2): milestones after the progress cursor, in
  the same page and limits.
- ``GET /x1/replies/<reply_id>`` (R2 section 7.2): the executor's own receipt for a reply,
  bound to the engagement, task, question, reply id, body digest and size, never its body;
  ``404 reply_not_found`` when no such reply is stored.
- ``GET /x1/reservations/<reservation_id>`` (R2 sections 6.6, 7.2): the executor's record of
  a capacity reservation, ``null`` when none is stored, and the outbox's free capacity.
- ``GET /x1/processes`` (R3 section 6.2): the executor's records of the interactive
  processes' dispatches that are not closed, most recently changed first, at most 100;
  closing them reaches the rest.
- ``GET /x1/processes/<dispatch_id>`` (R3 section 6.2): the executor's record of one such
  dispatch, closed ones included, ``null`` when none is stored. No record holds a token or a
  digest.

Every answer carries the executor's boot-clock time ``boot_ns``; every lease and command from
the host carries its clock stamp, from which the executor keeps its time bound (D29). Every
answer, refusals included, also carries ``executor_time``, the executor's UTC wall clock,
from which the host keeps its offset estimate (R2 section 7.2).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Protocol, cast

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import (
    DEFAULT_PAGE_EVENTS,
    EXECUTOR_PROGRESS_PATH,
    MAX_PAGE_EVENTS,
    MAX_WAIT_SECONDS,
)
from orbital_core.bridges.models.executor_command import (
    EXECUTOR_PROCESSES_PATH,
    EXECUTOR_RESERVATIONS_PATH,
)
from orbital_core.bridges.models.reply_receipt import EXECUTOR_REPLIES_PATH
from orbital_core.bridges.models.utils import format_time, is_task_id, is_uuid, utc_now
from orbital_core.bridges.server.errors import ExecutorRefusalError
from orbital_core.bridges.server.executor_store_schema import ExecutorStoreError
from orbital_core.bridges.server.json_request_handler import (
    JsonHttpServer,
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import (
    EXECUTOR_COMMANDS_PATH,
    EXECUTOR_HELLO_PATH,
    EXECUTOR_LEASE_PATH,
    EXECUTOR_STATE_PATH,
    path_segments,
)

MAX_RECORDS = 1000
MAX_DISPATCHES = 200


class ExecutorApi(Protocol):
    """What the handler asks of the executor."""

    def hello_document(self) -> dict[str, Any]: ...

    def lease(self, document: dict[str, Any]) -> dict[str, Any]: ...

    def command(self, document: dict[str, Any]) -> dict[str, Any]: ...

    def command_status(self, command_id: str) -> dict[str, Any]: ...

    def state_document(
        self,
        *,
        after: int,
        limit: int,
        dispatch_id: str | None,
        dispatches: int,
        events_after: int | None = None,
        events_limit: int = DEFAULT_PAGE_EVENTS,
        wait: int = 0,
    ) -> dict[str, Any]: ...

    def progress_document(self, *, after: int, limit: int, wait: int) -> dict[str, Any]: ...

    def reply_receipt(self, reply_id: str) -> dict[str, Any]: ...

    def reservation_document(self, reservation_id: str) -> dict[str, Any]: ...

    def processes_document(self) -> dict[str, Any]: ...

    def process_document(self, dispatch_id: str) -> dict[str, Any]: ...


class ExecutorServing(Protocol):
    executor: ExecutorApi


class ExecutorRequestHandler(JsonRequestHandler):
    """Routes ``/x1/``; every request is verified with the executor key."""

    failure_message = "The executor failed unexpectedly while handling the request."

    @property
    def executor(self) -> ExecutorApi:
        return cast(ExecutorServing, self.server).executor

    def route(self, request: Request) -> Reply:
        try:
            reply = self._route(request)
        except ExecutorRefusalError as refusal:
            raise RequestError(refusal.status, refusal.code, str(refusal)) from None
        except ExecutorStoreError as exc:
            # A failed write refuses the operation whole (section 8.6): nothing applied.
            raise RequestError(
                503,
                ErrorCode.STORAGE_UNAVAILABLE,
                f"The executor's record failed ({exc}); nothing was applied.",
            ) from None
        return Reply(reply.status, {**reply.document, "executor_time": _now()}, reply.headers)

    def error_document(
        self,
        code: ErrorCode,
        message: str,
        task_id: str | None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """A refusal carries ``executor_time`` too, so any exchange serves the host's
        offset estimate (R2 section 7.2)."""
        document = super().error_document(code, message, task_id, extra)
        document["executor_time"] = _now()
        return document

    def _route(self, request: Request) -> Reply:
        executor = self.executor
        path = request.path
        if path == EXECUTOR_HELLO_PATH:
            self.require_method(request, "GET")
            return Reply(200, executor.hello_document())
        if path == EXECUTOR_LEASE_PATH:
            self.require_method(request, "POST")
            return Reply(200, executor.lease(request.json()))
        if path == EXECUTOR_COMMANDS_PATH:
            self.require_method(request, "POST")
            return Reply(200, executor.command(request.json()))
        if path == EXECUTOR_STATE_PATH:
            self.require_method(request, "GET")
            dispatch_id = request.query_value("dispatch")
            if dispatch_id is not None and not is_uuid(dispatch_id):
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "dispatch must be an id.")
            return Reply(
                200,
                executor.state_document(
                    after=request.query_int("after", 0, minimum=0, maximum=2**53),
                    limit=request.query_int("limit", 100, minimum=0, maximum=MAX_RECORDS),
                    dispatch_id=dispatch_id,
                    dispatches=request.query_int(
                        "dispatches", 50, minimum=0, maximum=MAX_DISPATCHES
                    ),
                    events_after=_events_after(request),
                    events_limit=_page_limit(request, "events_limit"),
                    wait=_wait(request),
                ),
            )
        if path == EXECUTOR_PROGRESS_PATH:
            self.require_method(request, "GET")
            return Reply(
                200,
                executor.progress_document(
                    after=request.query_int("after", 0, minimum=0, maximum=2**53),
                    limit=_page_limit(request, "limit"),
                    wait=_wait(request),
                ),
            )
        if path == EXECUTOR_PROCESSES_PATH:
            self.require_method(request, "GET")
            return Reply(200, executor.processes_document())
        segments = path_segments(path, EXECUTOR_COMMANDS_PATH + "/")
        if segments is not None:
            if len(segments) != 1 or not is_uuid(segments[0]):
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "The path needs one id.")
            self.require_method(request, "GET")
            return Reply(200, executor.command_status(segments[0]))
        segments = path_segments(path, EXECUTOR_REPLIES_PATH + "/")
        if segments is not None:
            if len(segments) != 1 or not is_task_id(segments[0]):
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "The path needs one reply id.")
            self.require_method(request, "GET")
            return Reply(200, executor.reply_receipt(segments[0]))
        segments = path_segments(path, EXECUTOR_RESERVATIONS_PATH + "/")
        if segments is not None:
            if len(segments) != 1 or not is_uuid(segments[0]):
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, "The path needs one reservation id."
                )
            self.require_method(request, "GET")
            return Reply(200, executor.reservation_document(segments[0]))
        segments = path_segments(path, EXECUTOR_PROCESSES_PATH + "/")
        if segments is not None:
            if len(segments) != 1 or not is_uuid(segments[0]):
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, "The path needs one dispatch id."
                )
            self.require_method(request, "GET")
            return Reply(200, executor.process_document(segments[0]))
        raise self.unknown_route(request)


def _now() -> str:
    return format_time(utc_now())


def _events_after(request: Request) -> int | None:
    """The control cursor; absent (or empty), the read asks for no events."""
    text = request.query_value("events_after")
    if text is None or text == "":
        return None
    return request.query_int("events_after", 0, minimum=0, maximum=2**53)


def _page_limit(request: Request, name: str) -> int:
    return request.query_int(name, DEFAULT_PAGE_EVENTS, minimum=1, maximum=MAX_PAGE_EVENTS)


def _wait(request: Request) -> int:
    return request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)


class ExecutorLinkServer(JsonHttpServer):
    """Serves ``/x1/`` for the host service's executor link under the executor key."""

    def __init__(
        self,
        address: tuple[str, int],
        executor: ExecutorApi,
        *,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        authenticator: MessageAuthenticator,
    ) -> None:
        self.executor = executor
        super().__init__(
            address,
            ExecutorRequestHandler,
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
            authenticator=authenticator,
        )
