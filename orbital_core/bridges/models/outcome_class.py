"""The evidence class of a task's outcome (R1a section 6.5)."""

from __future__ import annotations

from enum import StrEnum
from typing import assert_never

from orbital_core.bridges.models.task_status import TaskStatus


class OutcomeClass(StrEnum):
    """How the outcome of a dispatched task was established.

    * ``succeeded``: R1's success rule on the final ``result``, which names the target.
    * ``confirmed_failure``: the process was reaped and Claude Code reported failure, could
      not start or reported another session; or the launcher record shows the prompt's bytes
      never handed over (or, on a mode qualified by its fail-closed gate, never released).
    * ``timed_out``: the deadline was reached, the tree terminated and its exit confirmed.
    * ``confirmed_exit``: the process is confirmed gone but its result was not captured.
    * ``unknown``: nothing establishes the outcome; a hold is opened.
    """

    SUCCEEDED = "succeeded"
    CONFIRMED_FAILURE = "confirmed_failure"
    TIMED_OUT = "timed_out"
    CONFIRMED_EXIT = "confirmed_exit"
    UNKNOWN = "unknown"

    @property
    def status(self) -> TaskStatus:
        """The task status this class is reported with."""
        match self:
            case OutcomeClass.SUCCEEDED:
                return TaskStatus.SUCCEEDED
            case OutcomeClass.CONFIRMED_FAILURE | OutcomeClass.CONFIRMED_EXIT:
                return TaskStatus.FAILED
            case OutcomeClass.TIMED_OUT:
                return TaskStatus.TIMED_OUT
            case OutcomeClass.UNKNOWN:
                return TaskStatus.COMMUNICATION_ERROR
            case _:
                assert_never(self)
