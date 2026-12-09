"""The executor's ``/x1/`` interface for the host, authenticated with the executor key (plan
R1a 7.1, 7.4, 8.6; D8, D29).

R1's ``/v1/`` routes moved to the host, which serves them byte for byte (section 7.7); the
worker side answers the host's executor link only:

- ``GET /x1/hello``: instance, epoch, release, the worker profile as the executor sees it, its
  cgroup, its lease and time bound.
- ``POST /x1/lease``: the host's lease; one naming an earlier epoch of the executor is refused
  ``409 epoch_superseded`` (fenced).
- ``POST /x1/commands``: one command (``open_tools``, ``freeze_tools``, ``terminate_tools``,
  ``close_tools``; ``deliver_reply`` is R2's), idempotent by its id: ``{"receipt": ...}``.
- ``GET /x1/commands/<id>``: the receipt of a command (``404`` when none was received).
- ``GET /x1/state?dispatch=&after=&limit=``: each dispatch's tool tree (commands started,
  running, ended and reaped; under the protected profile its cgroup's ``populated`` and
  ``frozen``), its termination, and the executor's evidence stream.

Every answer carries the executor's boot-clock time ``boot_ns``; every lease and command from
the host carries its clock stamp, from which the executor keeps its time bound (D29).
"""

from __future__ import annotations

import logging
from typing import Any, Protocol, cast

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import is_uuid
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
        self, *, after: int, limit: int, dispatch_id: str | None, dispatches: int
    ) -> dict[str, Any]: ...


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
            return self._route(request)
        except ExecutorRefusalError as refusal:
            raise RequestError(refusal.status, refusal.code, str(refusal)) from None
        except ExecutorStoreError as exc:
            # A failed write refuses the operation whole (section 8.6): nothing applied.
            raise RequestError(
                503,
                ErrorCode.STORAGE_UNAVAILABLE,
                f"The executor's record failed ({exc}); nothing was applied.",
            ) from None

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
                ),
            )
        segments = path_segments(path, EXECUTOR_COMMANDS_PATH + "/")
        if segments is not None:
            if len(segments) != 1 or not is_uuid(segments[0]):
                raise RequestError(400, ErrorCode.INVALID_REQUEST, "The path needs one id.")
            self.require_method(request, "GET")
            return Reply(200, executor.command_status(segments[0]))
        raise self.unknown_route(request)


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
