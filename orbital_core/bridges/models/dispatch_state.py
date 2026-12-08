"""Where a task is between its intake and its settlement (R1a sections 8.1 and 8.2)."""

from __future__ import annotations

from enum import StrEnum


class DispatchState(StrEnum):
    """A task's progress through admission and dispatch.

    * ``accepted``: intake recorded the task and consumed its authorization (section 8.1
      step 1.8).
    * ``deferred``: waiting for capacity or a free slot, holding no slot (step 2).
    * ``committed``: the dispatch id and ``deadline_at`` are recorded and the slot taken; the
      launcher has been or is being asked to open the dispatch (step 3).
    * ``opened``: the launcher recorded the dispatch's opening.
    * ``launched``: the launcher started the process.
    * ``running``: the prompt was released to the process.
    * ``settled``: the outcome is known (settlement is not termination, section 6.5).
    * ``closed``: the task closed before any dispatch opened, with its reason.
    """

    ACCEPTED = "accepted"
    DEFERRED = "deferred"
    COMMITTED = "committed"
    OPENED = "opened"
    LAUNCHED = "launched"
    RUNNING = "running"
    SETTLED = "settled"
    CLOSED = "closed"

    @property
    def is_dispatched(self) -> bool:
        """``True`` once a dispatch id was recorded for the task: it is reconciled, never
        replayed (section 8.6)."""
        return self in {
            DispatchState.COMMITTED,
            DispatchState.OPENED,
            DispatchState.LAUNCHED,
            DispatchState.RUNNING,
            DispatchState.SETTLED,
        }

    @property
    def is_final(self) -> bool:
        """``True`` for ``settled`` and ``closed``."""
        return self in {DispatchState.SETTLED, DispatchState.CLOSED}
