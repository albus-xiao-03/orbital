"""What the reply to a Stop reports (plan R3 6.7)."""

from __future__ import annotations

from enum import StrEnum


class TerminalStopOutcome(StrEnum):
    """The reply to a Stop: what is true now, mapped onto the command's states (plan R3 6.10).

    * ``stop_pending``: the Stop is committed, its intent recorded or its first signal
      delivered, and an exit is not yet confirmed on both sides.
    * ``stopped``: both sides' exits are confirmed (``exit_confirmed``).
    * ``already_finished``: the targeted turn had already ended. The host refused the Stop as
      ``denied: stale_turn``, or the launcher as ``not_applied: target_ended``.
    * ``exit_unknown``: signals were delivered, and an exit cannot be confirmed.
    * ``unknown``: the Stop's application is unknown (``application_unknown``); the host asks
      the endpoint for the outcome by the request id.
    """

    STOP_PENDING = "stop_pending"
    STOPPED = "stopped"
    ALREADY_FINISHED = "already_finished"
    EXIT_UNKNOWN = "exit_unknown"
    UNKNOWN = "unknown"
