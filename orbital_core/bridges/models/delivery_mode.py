"""How a delegated turn's approved input reached its terminal (plan R3 6.4, D26)."""

from __future__ import annotations

from enum import StrEnum


class DeliveryMode(StrEnum):
    """Who wrote a dispatch's approved input into the PTY, as the launcher's write ledger
    records it.

    * ``automatic``: the launcher, once the terminal's readiness was positively established
      (plan R3 6.4, item 3).
    * ``manual``: the operator's Deliver, the one recovery when readiness is inconclusive. It
      writes the exact approved bytes once per dispatch, and only into a terminal shown to
      accept a conversation prompt with its input box empty (plan R3 D26).
    """

    AUTOMATIC = "automatic"
    MANUAL = "manual"
