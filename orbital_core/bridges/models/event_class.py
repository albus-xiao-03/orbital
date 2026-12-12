"""Event classes and the control reserve's parts (R2 sections 6.1, 6.6; D8)."""

from __future__ import annotations

from enum import StrEnum

KIB = 1024


class EventClass(StrEnum):
    """How an event is carried and bounded.

    * ``control``: carried on the executor's state stream and always given room: each kind
      draws on its part of the task's control reserve (:class:`ReservePart`).
    * ``progress``: milestones, on the progress stream; rate-limited, refused first when the
      outbox fills, and the first space reclaimed.
    """

    CONTROL = "control"
    PROGRESS = "progress"


class ReservePart(StrEnum):
    """A part of a task's control reserve (section 6.6), and the kinds that draw on it.

    The parts scale with ``ORBITAL_EVENT_CONTROL_RESERVE`` in proportion to their defaults
    (2,420 KiB in all). ``system`` holds the host's and the executor's own events (lifecycle,
    receipts, settlement) and is never refused. A late event (section 6.4) draws on no part.
    """

    QUESTIONS = "questions"
    REPLIES = "replies"
    BLOCKERS = "blockers"
    HANDOFFS = "handoffs"
    STATEMENTS = "statements"
    SYSTEM = "system"

    @property
    def default_bytes(self) -> int:
        """This part's size in the default 2,420 KiB reserve."""
        return _DEFAULT_BYTES[self]


_DEFAULT_BYTES = {
    ReservePart.QUESTIONS: 320 * KIB,
    ReservePart.REPLIES: 1300 * KIB,
    ReservePart.BLOCKERS: 320 * KIB,
    ReservePart.HANDOFFS: 160 * KIB,
    ReservePart.STATEMENTS: 128 * KIB,
    ReservePart.SYSTEM: 192 * KIB,
}

DEFAULT_CONTROL_RESERVE = sum(_DEFAULT_BYTES.values())
