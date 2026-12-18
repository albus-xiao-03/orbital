"""The monitor interface's routes: ``/m1/`` for ORBITAL Monitor (R3 section 9).

Every request is signed under the monitor key with R1's scheme, and every response to a
request with a well-formed nonce is signed, refusals included (R3 section 9.1). Every body
starts with the envelope, ``v`` and ``host_instance_id``, error bodies too: the framework's own
``401``, ``411``, ``413`` and ``500`` build theirs through
:meth:`MonitorRequestHandler.error_document` like every route's refusal. Every string sent has
its lone surrogates replaced with U+FFFD: a Swift ``String`` cannot hold one, so one would fail
the whole message in the app. A connection stays open between requests (``keep_alive``, D5).

Phase 1 serves ``GET /m1/hello``, ``GET /m1/snapshot``, ``GET /m1/channels/<channel>``
(``status`` and ``events``; ``cursor``, and ``wait`` up to 25 s), ``POST /m1/commands`` and
``GET /m1/commands/<request_id>``. ``/m1/terminals/…`` and ``/m1/git/…`` answer
``404 invalid_request`` until Phases 2 and 10, like every path not served. An expired or
foreign cursor is a ``200`` page with ``gap: true``, never R2's ``410``. A recorded command's
refusal is its state, never an HTTP error: the HTTP errors are for requests that were never
recorded (R3 section 9.2).

The requests in progress are bounded (:class:`~orbital_core.host.monitor_server.MonitorLimiter`,
D5); a request beyond the bounds is refused at once with ``503 server_busy``. An
unauthenticated request is refused ``401`` before it takes a slot.
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Mapping
from typing import TYPE_CHECKING, Any, ClassVar, cast

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import path_segments
from orbital_core.host.authority_store import StorageUnavailableError
from orbital_core.host.channel_hub import CHANNELS, decode_cursor
from orbital_core.host.command_ledger import CommandRefusedError
from orbital_core.host.messages.channel_page import Channel
from orbital_core.host.messages.command_request import CommandRequest
from orbital_core.host.messages.hello import envelope
from orbital_core.host.utils import storage_refusal

if TYPE_CHECKING:
    from orbital_core.host.monitor_server import MonitorServer

MONITOR_PREFIX = "/m1/"

_SURROGATE = re.compile("[\ud800-\udfff]")


def scrub_surrogates(value: Any) -> Any:
    """*value* with every lone surrogate in its strings, keys included, replaced by U+FFFD.
    A Python string never holds a pair, so every surrogate in one is lone."""
    if isinstance(value, str):
        return _SURROGATE.sub("\ufffd", value)
    if isinstance(value, Mapping):
        return {scrub_surrogates(key): scrub_surrogates(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [scrub_surrogates(item) for item in value]
    return value


class MonitorRequestHandler(JsonRequestHandler):
    """Routes of the monitor interface."""

    keep_alive: ClassVar[bool] = True
    failure_message: ClassVar[str] = (
        "The host's monitor interface failed unexpectedly while handling the request."
    )

    @property
    def monitor(self) -> MonitorServer:
        return cast("MonitorServer", self.server)

    def error_document(
        self,
        code: ErrorCode,
        message: str,
        task_id: str | None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The shared error body after the envelope: ``{v, host_instance_id, error,
        task_id, …}``, where ``reason`` refines the code."""
        return self._body(super().error_document(code, message, task_id, extra))

    def route(self, request: Request) -> Reply:
        # D5: the request holds one of the interface's slots while its route works, given back
        # however the route ends; with none free it is refused at once.
        limiter = self.monitor.limiter
        slot = limiter.take(reserved=_reserved(request), waiter=_waiter(request))
        if isinstance(slot, str):
            raise RequestError(503, ErrorCode.SERVER_BUSY, slot)
        try:
            reply = self._route(request)
        finally:
            limiter.give(slot)
        return Reply(reply.status, self._body(reply.document), reply.headers)

    def _body(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """*document* after the envelope, every string scrubbed."""
        body = envelope(self.monitor.host_instance_id)
        for key, value in document.items():
            if key in body:
                raise ValueError(f"a monitor body cannot redefine {key!r}")
            body[key] = value
        return cast("dict[str, Any]", scrub_surrogates(body))

    def _route(self, request: Request) -> Reply:
        segments = path_segments(request.path, MONITOR_PREFIX)
        try:
            match segments:
                case ("hello",):
                    self.require_method(request, "GET")
                    return Reply(200, self.monitor.hello().to_dict())
                case ("snapshot",):
                    self.require_method(request, "GET")
                    return Reply(200, self.monitor.hub.snapshot().to_dict())
                case ("channels", name):
                    self.require_method(request, "GET")
                    return self._channel(request, name)
                case ("commands",):
                    self.require_method(request, "POST")
                    return self._submit(request)
                case ("commands", request_id):
                    self.require_method(request, "GET")
                    return self._outcome(request_id)
        except StorageUnavailableError as exc:
            raise RequestError(
                503,
                ErrorCode.STORAGE_UNAVAILABLE,
                f"The host's store could not be read ({exc}); read again later.",
            ) from None
        raise self.unknown_route(request)

    def _channel(self, request: Request, name: str) -> Reply:
        """A page of channel *name* after the query's ``cursor``, waiting up to ``wait``
        seconds for an item. An empty ``cursor`` is none, like an absent one."""
        try:
            channel = Channel(name)
        except ValueError:
            raise RequestError(
                404, ErrorCode.INVALID_REQUEST, f"This host offers no channel {name!r}."
            ) from None
        if channel not in CHANNELS:
            raise RequestError(
                404,
                ErrorCode.INVALID_REQUEST,
                f"This host does not serve the {channel.value} channel yet.",
            )
        cursor = request.query_value("cursor") or None
        if cursor is not None:
            try:
                parsed = decode_cursor(cursor)
            except ValueError as exc:
                raise RequestError(
                    400, ErrorCode.INVALID_REQUEST, f"The cursor is malformed: {exc}."
                ) from None
            if parsed.channel is not channel:
                raise RequestError(
                    400,
                    ErrorCode.INVALID_REQUEST,
                    f"The cursor belongs to the {parsed.channel.value} channel, not to "
                    f"{channel.value}.",
                )
        wait = request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)
        return Reply(200, self.monitor.hub.read(channel, cursor, wait).to_dict())

    def _submit(self, request: Request) -> Reply:
        """Record a command: ``202`` when this request created its row, whatever its
        state; ``200`` with the row for a copy with the same digest."""
        document = request.json()
        try:
            command = CommandRequest.from_dict(document)
        except ValueError as exc:
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, f"Invalid command request: {exc}."
            ) from None
        try:
            outcome, created = self.monitor.ledger.submit(command)
        except CommandRefusedError as exc:
            extra = None if exc.reason is None else {"reason": exc.reason}
            raise RequestError(
                exc.status, exc.code, exc.message, task_id=command.task_id, extra=extra
            ) from None
        except StorageUnavailableError as exc:
            refused = storage_refusal(exc, task_id=command.task_id)
            raise RequestError(
                503, refused.code, refused.message, task_id=command.task_id
            ) from None
        return Reply(202 if created else 200, outcome.to_dict())

    def _outcome(self, request_id: str) -> Reply:
        """A command's outcome; ``404 request_not_found`` means only that this host has no
        record of it, never that it was not applied."""
        if not is_task_id(request_id):
            raise RequestError(
                400,
                ErrorCode.INVALID_REQUEST,
                "The request id in the path is not a canonical, lowercase UUID version 4.",
            )
        outcome = self.monitor.ledger.outcome(request_id)
        if outcome is None:
            raise RequestError(
                404,
                ErrorCode.REQUEST_NOT_FOUND,
                f"This host has no record of command request {request_id}; that does not say "
                "whether it was applied.",
            )
        return Reply(200, outcome.to_dict())


def _reserved(request: Request) -> bool:
    """Whether *request* may take the interface's last slots (D5): one that never
    waits, ``POST /m1/commands``, ``GET /m1/hello``, ``GET /m1/snapshot`` or
    ``GET /m1/commands/<request_id>``."""
    segments = path_segments(request.path, MONITOR_PREFIX)
    if segments is None:
        return False
    if request.method == "POST":
        return segments == ("commands",)
    if request.method == "GET":
        if segments in (("hello",), ("snapshot",)):
            return True
        return len(segments) == 2 and segments[0] == "commands"
    return False


def _waiter(request: Request) -> Hashable | None:
    """The key a channel read that will wait counts against: the key that verified
    ``GET /m1/channels/<channel>`` with one valid ``wait`` from 1 to 25 s; ``None`` for any
    other request, one the route refuses included."""
    if request.method != "GET":
        return None
    segments = path_segments(request.path, MONITOR_PREFIX)
    if segments is None or len(segments) != 2 or segments[0] != "channels":
        return None
    waits = request.query_values("wait")
    if len(waits) != 1 or not (waits[0].isascii() and waits[0].isdigit()):
        return None
    if not 0 < int(waits[0]) <= MAX_WAIT_SECONDS:
        return None
    return request.key
