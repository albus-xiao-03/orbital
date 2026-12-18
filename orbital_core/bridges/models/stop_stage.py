"""The stages of a Stop, side by side (plan R3 6.7)."""

from __future__ import annotations

from enum import StrEnum


class StopStage(StrEnum):
    """How far a Stop has gone on one side.

    The two sides are the Claude process, where the launcher acts, and the turn's tools, where
    the exec service acts. Each side records its stages with their times, and every stage is
    reported: a side whose state cannot be learned is shown as such, never as a later stage.

    * ``ordered``: the host committed the command (plan R3 6.10).
    * ``accepted``: the side recorded the Stop's intent, before any signal.
    * ``input_fenced``: the terminal's writer is none, so no input reaches the PTY from anyone
      until the termination ends and the operator acts.
    * ``signal_delivered``: the first signal was delivered, as each ``kill`` call's result
      records it: SIGTERM to the Claude process and to the turn's tool trees, then, after 5 s,
      the cgroup kill and SIGKILL to every process of those trees.
    * ``exit_confirmed``: the Claude process's cgroup is empty, and every tool process of the
      turn was reaped.
    * ``exit_unknown``: signals were delivered but no exit can be confirmed (a process in
      uninterruptible sleep, for example). A ``leftover_running`` hold is opened, and input
      stays fenced.
    """

    ORDERED = "ordered"
    ACCEPTED = "accepted"
    INPUT_FENCED = "input_fenced"
    SIGNAL_DELIVERED = "signal_delivered"
    EXIT_CONFIRMED = "exit_confirmed"
    EXIT_UNKNOWN = "exit_unknown"
