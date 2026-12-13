"""A reply's receipt levels (R2 section 6.3), each established by a positive event of its own."""

from __future__ import annotations

from collections.abc import Collection
from enum import StrEnum

from orbital_core.bridges.models.event_kind import EventKind


class ReceiptLevel(StrEnum):
    """What is known of a reply, level by level. Silence establishes none of them.

    * ``accepted``: the host service persisted the reply (the ``reply`` event);
    * ``forwarded``: the executor stored it (``reply_forwarded``);
    * ``served``: the worker socket returned it to a helper, possibly more than once
      (``reply_served``); diagnostic, not receipt;
    * ``acknowledged``: the helper wrote the complete reply to its standard output, flushed,
      and confirmed it with the reply's SHA-256 (``reply_acknowledged``);
    * ``not_delivered``: the executor refused the reply's first delivery because the task's
      admission had closed, before it ever stored the reply (``reply_not_delivered``); never
      set once any level beyond ``accepted`` exists;
    * ``used``: the worker stated that it used the reply, and how (``reply_used``); advisory.

    Levels only rise: each is recorded once, with its time, and none is ever removed. A later
    refusal is recorded beside them.
    """

    ACCEPTED = "accepted"
    FORWARDED = "forwarded"
    SERVED = "served"
    ACKNOWLEDGED = "acknowledged"
    NOT_DELIVERED = "not_delivered"
    USED = "used"

    @property
    def event_kind(self) -> EventKind:
        """The event that establishes this level."""
        return _EVENTS[self]


_EVENTS = {
    ReceiptLevel.ACCEPTED: EventKind.REPLY,
    ReceiptLevel.FORWARDED: EventKind.REPLY_FORWARDED,
    ReceiptLevel.SERVED: EventKind.REPLY_SERVED,
    ReceiptLevel.ACKNOWLEDGED: EventKind.REPLY_ACKNOWLEDGED,
    ReceiptLevel.NOT_DELIVERED: EventKind.REPLY_NOT_DELIVERED,
    ReceiptLevel.USED: EventKind.REPLY_USED,
}

RISING_ORDER = (
    ReceiptLevel.ACCEPTED,
    ReceiptLevel.FORWARDED,
    ReceiptLevel.SERVED,
    ReceiptLevel.ACKNOWLEDGED,
    ReceiptLevel.USED,
)
"""The order of the levels a delivered reply can reach; ``not_delivered`` stands apart."""

WAITABLE_LEVELS = frozenset({ReceiptLevel.ACKNOWLEDGED, ReceiptLevel.USED})
"""The levels ``orbital-bridge receipt --wait-for`` waits for (section 7.4)."""

BEYOND_ACCEPTED = frozenset(RISING_ORDER[1:])
"""The levels that rule ``not_delivered`` out: the executor stored the reply."""


def highest_level(levels: Collection[ReceiptLevel]) -> ReceiptLevel:
    """The level a receipt shows as its own: ``not_delivered`` when it was recorded (it is
    recorded only while nothing beyond ``accepted`` exists), else the highest reached in
    :data:`RISING_ORDER`. Raises ``ValueError`` without ``accepted`` or with both
    ``not_delivered`` and a level beyond ``accepted``."""
    if ReceiptLevel.ACCEPTED not in levels:
        raise ValueError("every receipt has the accepted level")
    if ReceiptLevel.NOT_DELIVERED in levels:
        if BEYOND_ACCEPTED & set(levels):
            raise ValueError("not_delivered excludes every level beyond accepted")
        return ReceiptLevel.NOT_DELIVERED
    return max(levels, key=RISING_ORDER.index)
