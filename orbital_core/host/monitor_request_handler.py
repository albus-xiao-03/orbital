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
``GET /m1/commands/<request_id>``. An expired or foreign cursor is a ``200`` page with
``gap: true``, never R2's ``410``. A recorded command's refusal is its state, never an HTTP
error: the HTTP errors are for requests that were never recorded (R3 section 9.2).

Phase 2 serves a terminal's reads when the server has them (``terminal_reads``; hello then
offers ``terminal.output`` and ``terminal.screen``): ``GET /m1/terminals/<id>/output``
(``offset``, required, and ``wait`` up to 25 s) answers a ``TerminalChunk`` and
``GET /m1/terminals/<id>/screen`` a ``ScreenState`` (R3 sections 6.1 and 9.2), each read from
the terminal's owner with the status and reason the host shows
(:class:`ForwardedTerminalReads`). An owner's refusal the monitor documents keeps its status,
code and message: for ``410 cursor_expired`` the message names the offset to read on from.
Without terminal reads, for an id that is not a canonical UUID, and for ``/m1/git/`` until
Phase 10, the path answers ``404 invalid_request`` like every path not served.

The requests in progress are bounded (:class:`~orbital_core.host.monitor_server.MonitorLimiter`,
D5); a request beyond the bounds is refused at once with ``503 server_busy``. An
unauthenticated request is refused ``401`` before it takes a slot.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final, Protocol, cast

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.utils import is_task_id, is_uuid
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import TERMINAL_OUTPUT, TERMINAL_SCREEN, path_segments
from orbital_core.host.authority_store import StorageUnavailableError
from orbital_core.host.channel_hub import CHANNELS, TerminalOffsets, decode_cursor
from orbital_core.host.codex_link import MAX_TERMINAL_WAIT_SECONDS, RelayTerminals
from orbital_core.host.command_ledger import CommandRefusedError
from orbital_core.host.launcher_link import LauncherTerminals, TerminalReadRefusedError
from orbital_core.host.messages.channel_page import Channel
from orbital_core.host.messages.command_request import CommandRequest
from orbital_core.host.messages.hello import envelope
from orbital_core.host.messages.screen_state import ScreenState
from orbital_core.host.messages.terminal_chunk import TerminalChunk
from orbital_core.host.messages.terminal_state import TerminalState
from orbital_core.host.utils import LinkError, LinkRefusedError, storage_refusal

if TYPE_CHECKING:
    from orbital_core.host.monitor_server import MonitorServer

MONITOR_PREFIX = "/m1/"

MAX_OFFSET: Final = 2**53
"""The largest offset a terminal output read takes: the largest integer a JSON number holds
exactly, as the terminals' owners take it."""

_TERMINAL_READS: Final = frozenset({TERMINAL_OUTPUT, TERMINAL_SCREEN})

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


class TerminalReads(Protocol):
    """A terminal's two reads as the monitor serves them (R3 sections 6.1 and 9.2): its output
    from an offset, waiting up to *wait_seconds* for a byte at or after it, and its screen. A
    read the host refuses raises :class:`RequestError` with the answer to give."""

    def output(self, terminal_id: str, offset: int, wait_seconds: int) -> TerminalChunk: ...

    def screen(self, terminal_id: str) -> ScreenState: ...


class TerminalOwner(Protocol):
    """A terminal's owner as its link reads it, the launcher's (Claude's terminals) or the
    relay's (Codex's): the answer's document, which names the terminal asked for. A refusal
    raises :class:`LinkRefusedError`, a :class:`TerminalReadRefusedError` carrying the owner's
    message; an exchange that did not complete, or an answer for another terminal,
    :class:`LinkError`."""

    def terminal_output(
        self, terminal_id: str, offset: int, wait_seconds: int
    ) -> dict[str, Any]: ...

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class _Owner:
    """A terminal owner as the reads use it: its name in messages, its link, the longest wait
    it holds a read for, the code of a read it cannot answer, and whether the host notes the
    offsets its reads see (the launcher's facts carry none)."""

    name: str
    link: TerminalOwner
    longest_wait: int
    unreachable: ErrorCode
    notes_offsets: bool


_PASSED: Final[Mapping[tuple[int, str | None], ErrorCode]] = {
    (400, ErrorCode.INVALID_REQUEST.value): ErrorCode.INVALID_REQUEST,
    (404, ErrorCode.INVALID_REQUEST.value): ErrorCode.INVALID_REQUEST,
    (409, ErrorCode.TERMINAL_UNAVAILABLE.value): ErrorCode.TERMINAL_UNAVAILABLE,
    (410, ErrorCode.CURSOR_EXPIRED.value): ErrorCode.CURSOR_EXPIRED,
}
"""The owners' refusals of a terminal read the monitor passes on, by status and code: an
offset past the output's end, a terminal the owner does not serve, no screen snapshot, and an
expired offset with no snapshot."""


class ForwardedTerminalReads:
    """The terminal reads, each forwarded to the terminal's owner (R3 sections 6.1 and 9.2).

    A terminal is read when the hub shows it (*shown* gives the state it last published) and
    a terminal view holds it: the launcher's (*launcher_terminals*, asked first) for Claude's
    terminals, the relay's (*relay_terminals*) for Codex's. Any other id is ``404``. The read
    goes to that owner's link (*launcher* or *relay*) with its wait cut to what the owner
    holds a read for (25 s, 10 s). The answer is the owner's, with the status and reason the
    hub shows once the owner has answered (those before the read when the hub no longer
    shows the terminal), so the owner's own facts are not passed on; an output answer must
    start at the offset asked for, or after it with a gap. The launcher's reads note the
    offsets they see in *offsets*, since its facts carry none.

    A refusal the monitor documents keeps the owner's status, code and message: ``400
    invalid_request`` (an offset past the output's end), ``404 invalid_request`` (a terminal
    the owner does not serve), ``409 terminal_unavailable`` (no screen snapshot) and ``410
    cursor_expired`` (an expired offset and no snapshot: the message names the offset to read
    on from). Any other refusal, an exchange that did not complete and an answer not in its
    form are ``503`` with the owner's code, ``launcher_unreachable`` or
    ``relay_unreachable``: read again later. Safe from any thread.
    """

    def __init__(
        self,
        launcher: TerminalOwner,
        relay: TerminalOwner,
        launcher_terminals: Callable[[], LauncherTerminals | None],
        relay_terminals: Callable[[], RelayTerminals | None],
        shown: Callable[[str], TerminalState | None],
        offsets: TerminalOffsets,
    ) -> None:
        self._launcher = _Owner(
            "launcher", launcher, MAX_WAIT_SECONDS, ErrorCode.LAUNCHER_UNREACHABLE, True
        )
        self._relay = _Owner(
            "relay", relay, int(MAX_TERMINAL_WAIT_SECONDS), ErrorCode.RELAY_UNREACHABLE, False
        )
        self._launcher_terminals = launcher_terminals
        self._relay_terminals = relay_terminals
        self._shown = shown
        self._offsets = offsets

    def output(self, terminal_id: str, offset: int, wait_seconds: int) -> TerminalChunk:
        """The output of terminal *terminal_id* from *offset*, its owner waiting up to
        *wait_seconds* (cut to what it holds a read for) for a byte at or after it."""
        owner, before = self._resolve(terminal_id)
        wait = min(max(wait_seconds, 0), owner.longest_wait)
        document = _read(
            owner,
            terminal_id,
            "output",
            lambda: owner.link.terminal_output(terminal_id, offset, wait),
        )
        after = self._shown(terminal_id)
        state = before if after is None else after
        try:
            chunk = TerminalChunk.from_dict(
                dict(document, status=state.status.value, reason=state.reason)
            )
        except ValueError as exc:
            raise _unreadable(owner, terminal_id, "output", str(exc)) from None
        if not _answers(chunk, offset):
            raise _unreadable(
                owner, terminal_id, "output", f"it starts at {chunk.offset}, read from {offset}"
            )
        if owner.notes_offsets:
            self._offsets.note(
                terminal_id, next_offset=chunk.next_offset, earliest_offset=chunk.earliest_offset
            )
        return chunk

    def screen(self, terminal_id: str) -> ScreenState:
        """The screen snapshot of terminal *terminal_id* and the offset it reproduces."""
        owner, _ = self._resolve(terminal_id)
        document = _read(
            owner, terminal_id, "screen", lambda: owner.link.terminal_screen(terminal_id)
        )
        try:
            screen = ScreenState.from_dict(document)
        except ValueError as exc:
            raise _unreadable(owner, terminal_id, "screen", str(exc)) from None
        if owner.notes_offsets:
            self._offsets.note(terminal_id, next_offset=screen.offset)
        return screen

    def _resolve(self, terminal_id: str) -> tuple[_Owner, TerminalState]:
        """The owner of terminal *terminal_id* and the state the hub shows for it; ``404``
        unless the hub shows it and a terminal view holds it."""
        state = self._shown(terminal_id)
        owner = None if state is None else self._owner(terminal_id)
        if state is None or owner is None:
            raise RequestError(
                404, ErrorCode.INVALID_REQUEST, f"This host shows no terminal {terminal_id}."
            )
        return owner, state

    def _owner(self, terminal_id: str) -> _Owner | None:
        """The owner whose terminal view holds *terminal_id*, the launcher's asked first."""
        launcher = self._launcher_terminals()
        if launcher is not None and launcher.terminal(terminal_id) is not None:
            return self._launcher
        relay = self._relay_terminals()
        if relay is not None and relay.terminal(terminal_id) is not None:
            return self._relay
        return None


def _read(
    owner: _Owner, terminal_id: str, what: str, read: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    """*read*'s answer, or its refusal as the monitor gives it: see
    :class:`ForwardedTerminalReads`."""
    try:
        return read()
    except LinkRefusedError as exc:
        passed = _PASSED.get((exc.status, exc.code))
        if passed is None:
            raise RequestError(
                503,
                owner.unreachable,
                f"The {owner.name} refused terminal {terminal_id}'s {what} ({exc.status} "
                f"{exc.code or 'without a code'}); read again later.",
            ) from None
        detail = exc.detail if isinstance(exc, TerminalReadRefusedError) else None
        raise RequestError(
            exc.status,
            passed,
            detail or f"The {owner.name} refused terminal {terminal_id}'s {what}.",
        ) from None
    except LinkError as exc:
        raise RequestError(
            503,
            owner.unreachable,
            f"The host could not read terminal {terminal_id}'s {what} from the {owner.name} "
            f"({exc}); read again later.",
        ) from None


def _unreadable(owner: _Owner, terminal_id: str, what: str, problem: str) -> RequestError:
    """The refusal of an owner's answer that is not in its form."""
    return RequestError(
        503,
        owner.unreachable,
        f"The {owner.name} answered terminal {terminal_id}'s {what} in a form the host cannot "
        f"read ({problem}); read again later.",
    )


def _answers(chunk: TerminalChunk, offset: int) -> bool:
    """Whether *chunk* answers a read from *offset*: it starts there, or after it with a gap,
    its screen snapshot standing for the expired bytes before it."""
    return chunk.offset > offset if chunk.gap else chunk.offset == offset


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
                case ("terminals", terminal_id, read):
                    return self._terminal(request, terminal_id, read)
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

    def _terminal(self, request: Request, terminal_id: str, read: str) -> Reply:
        """Terminal *terminal_id*'s ``output`` (the query's ``offset``, required, and ``wait``
        up to 25 s) or ``screen``. Without terminal reads, for an id that is not a canonical
        UUID and for any other read, an unknown route."""
        reads = self.monitor.terminal_reads
        if reads is None or not is_uuid(terminal_id) or read not in _TERMINAL_READS:
            raise self.unknown_route(request)
        self.require_method(request, "GET")
        if read == TERMINAL_SCREEN:
            return Reply(200, reads.screen(terminal_id).to_dict())
        if not request.query_value("offset"):
            raise RequestError(
                400, ErrorCode.INVALID_REQUEST, "The query parameter offset is required."
            )
        offset = request.query_int("offset", 0, minimum=0, maximum=MAX_OFFSET)
        wait = request.query_int("wait", 0, minimum=0, maximum=MAX_WAIT_SECONDS)
        return Reply(200, reads.output(terminal_id, offset, wait).to_dict())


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
    """The key a read that will wait counts against: the key that verified
    ``GET /m1/channels/<channel>`` or ``GET /m1/terminals/<id>/output`` (*id* a canonical
    UUID) with one valid ``wait`` from 1 to 25 s; ``None`` for any other request, one the route
    refuses included."""
    if request.method != "GET" or not _may_wait(path_segments(request.path, MONITOR_PREFIX)):
        return None
    waits = request.query_values("wait")
    if len(waits) != 1 or not (waits[0].isascii() and waits[0].isdigit()):
        return None
    if not 0 < int(waits[0]) <= MAX_WAIT_SECONDS:
        return None
    return request.key


def _may_wait(segments: tuple[str, ...] | None) -> bool:
    """Whether a GET of the path *segments* is a read that may wait: a channel's, or a
    terminal's output."""
    match segments:
        case ("channels", _):
            return True
        case ("terminals", terminal_id, read):
            return read == TERMINAL_OUTPUT and is_uuid(terminal_id)
    return False
