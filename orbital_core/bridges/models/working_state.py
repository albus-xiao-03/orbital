"""The selection's working state, exactly one at a time (R1a section 6.2)."""

from __future__ import annotations

from enum import StrEnum

from orbital_core.bridges.models.error_code import ErrorCode


class WorkingState(StrEnum):
    """What the selected session is doing, kept by the host service.

    ======================  ========================================================
    ``unbound``             no session selected; no task (``no_selection``)
    ``idle``                selected, no task and no leftover; a task is admitted
    ``working``             a task runs (``server_busy``)
    ``draining``            processes of the last task's tree still run after its root
                            ended (``server_busy``, reason ``draining``)
    ``activating``          events 2 and 3 of a transition (``server_busy``, reason
                            ``activating``)
    ``transition_pending``  an approved transition waits for quiescence
                            (``server_busy``, reason ``transition_pending``)
    ``held``                a hold is open (``selection_held``)
    ======================  ========================================================
    """

    UNBOUND = "unbound"
    IDLE = "idle"
    WORKING = "working"
    DRAINING = "draining"
    ACTIVATING = "activating"
    TRANSITION_PENDING = "transition_pending"
    HELD = "held"

    @property
    def admits_task(self) -> bool:
        """``True`` only in ``idle``."""
        return self is WorkingState.IDLE

    @property
    def task_refusal(self) -> tuple[ErrorCode, str | None] | None:
        """The code and reason a new task gets in this state, or ``None`` when admitted."""
        match self:
            case WorkingState.IDLE:
                return None
            case WorkingState.UNBOUND:
                return ErrorCode.NO_SELECTION, None
            case WorkingState.WORKING:
                return ErrorCode.SERVER_BUSY, "working"
            case WorkingState.DRAINING:
                return ErrorCode.SERVER_BUSY, "draining"
            case WorkingState.ACTIVATING:
                return ErrorCode.SERVER_BUSY, "activating"
            case WorkingState.TRANSITION_PENDING:
                return ErrorCode.SERVER_BUSY, "transition_pending"
            case WorkingState.HELD:
                return ErrorCode.SELECTION_HELD, None
        raise AssertionError(self)
