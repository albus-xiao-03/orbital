"""The launcher's terminal reads for the host: a terminal's output from an offset, and its
screen (plan R3 6.1, D10). The control server routes them under the launcher key (D13).

``GET /l1/terminals/<id>/output?offset=&wait=`` (:meth:`TerminalReads.output`):

- With ``earliest_offset <= offset <= next_offset``: the bytes from ``offset``, at most
  256 KiB. With ``wait`` (at most 25 s) the read first waits until a byte at or after
  ``offset`` has arrived or the output has ended; after the end it never waits. ``screen`` is
  null.
- With ``offset`` expired (before ``earliest_offset``): ``gap`` is true and ``screen`` is the
  screen model's snapshot, taken under the output ring's lock together with the ring's end X.
  The answer's ``offset`` and ``next_offset`` are X and its data is empty, so the snapshot and
  the bytes from X on reproduce the terminal (D10). Once the model has failed, no snapshot
  matches the bytes: ``410 cursor_expired``, and a client that reads on from
  ``earliest_offset`` knows that it missed output.
- With ``offset`` past ``next_offset``: ``400 invalid_request``, since no read gave it.
- ``ended`` says that the output has ended and nothing follows ``next_offset``.

``GET /l1/terminals/<id>/screen`` (:meth:`TerminalReads.screen`): the snapshot and the offset
it reproduces; ``409 terminal_unavailable`` once the model has failed.

The screen is in the host's ``ScreenState`` form (``terminal_id``, ``offset``, ``data`` in
standard base64, ``rows``, ``cols``, ``taken_at``) and the output in its ``TerminalChunk``
form, except that the terminal's facts (``terminal``) stand for its status and reason, which
the host takes from its own view of the terminal.

Only the live terminal and the last one that ended have output here, an ended terminal
serving its last bytes; any other id is ``404``, its facts staying in the launcher's record.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import format_time, utc_now
from orbital_core.bridges.utils import encode_base64
from orbital_core.launcher.control_server import LauncherRefusalError
from orbital_core.launcher.interactive_owner import InteractiveProcess, ScreenRead
from orbital_core.terminals.output_ring import DEFAULT_READ_LIMIT, RingRead

READ_LIMIT = DEFAULT_READ_LIMIT
"""The most bytes one output read returns: 256 KiB, about 342 KiB in base64."""


class TerminalSource(Protocol):
    """Where the reads find a terminal (the interactive owner)."""

    def terminal(self, terminal_id: str) -> InteractiveProcess | None: ...


class TerminalReads:
    """The two reads over *source*; *clock* stamps a snapshot's ``taken_at``.

    A process's facts take its lock, so they are read once the ring's lock is released: the
    reader thread records an exit under the process's lock, then takes the ring's."""

    def __init__(self, source: TerminalSource, *, clock: Callable[[], datetime] = utc_now) -> None:
        self._source = source
        self._clock = clock

    def output(self, terminal_id: str, offset: int, wait_seconds: float) -> dict[str, Any]:
        """The terminal's output from *offset*, after waiting up to *wait_seconds* for it."""
        process = self._process(terminal_id)
        ring = process.ring
        end = ring.end
        if offset > end:
            raise LauncherRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                f"The offset {offset} is past the end of terminal {terminal_id}'s output "
                f"({end}); no read gave it.",
            )
        if wait_seconds > 0:
            ring.wait(offset, wait_seconds)
        snapshot: dict[str, Any] | None = None
        with ring.locked():
            read = ring.read(offset, READ_LIMIT)
            if read.gap:
                screen = process.screen()
                if screen is None:
                    raise LauncherRefusalError(
                        410,
                        ErrorCode.CURSOR_EXPIRED,
                        f"The offset {offset} of terminal {terminal_id} has expired, and its "
                        "screen model has failed, so no snapshot covers what was missed; read "
                        f"on from {read.earliest}.",
                    )
                snapshot = _screen(terminal_id, screen, self._clock())
                read = RingRead(b"", screen.offset, screen.offset, ring.earliest, True, ring.ended)
        facts = process.facts()
        return {
            "terminal_id": terminal_id,
            "data": encode_base64(read.data),
            "offset": read.offset,
            "next_offset": read.next_offset,
            "earliest_offset": read.earliest,
            "gap": read.gap,
            "ended": read.ended,
            "screen": snapshot,
            "terminal": facts.to_dict(),
        }

    def screen(self, terminal_id: str) -> dict[str, Any]:
        """The terminal's screen snapshot and the offset it reproduces."""
        process = self._process(terminal_id)
        screen = process.screen()
        if screen is None:
            raise LauncherRefusalError(
                409,
                ErrorCode.TERMINAL_UNAVAILABLE,
                f"The screen model of terminal {terminal_id} has failed, so no snapshot "
                "matches its output.",
            )
        return _screen(terminal_id, screen, self._clock())

    def _process(self, terminal_id: str) -> InteractiveProcess:
        process = self._source.terminal(terminal_id)
        if process is None:
            message = f"No terminal with id {terminal_id} has output here."
            raise LauncherRefusalError(404, ErrorCode.INVALID_REQUEST, message)
        return process


def _screen(terminal_id: str, screen: ScreenRead, taken_at: datetime) -> dict[str, Any]:
    """*screen* in the host's ``ScreenState`` form."""
    return {
        "terminal_id": terminal_id,
        "offset": screen.offset,
        "data": encode_base64(screen.snapshot.data),
        "rows": screen.rows,
        "cols": screen.cols,
        "taken_at": format_time(taken_at),
    }
