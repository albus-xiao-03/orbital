"""The selection's working state, exactly one at a time (R1a section 6.2), and the reason
a deferral for capacity gives it (R2 section 6.6)."""

from __future__ import annotations

from enum import StrEnum

from orbital_core.bridges.models.error_code import ErrorCode

REPORT_CAPACITY = "report_capacity"
"""The reason of ``working``, ``transition_pending`` or ``activating`` while a task of the
engagement waits before its dispatch, deferred for capacity (R2 section 6.6, D18), an approved
first task included: a new task's ``server_busy`` names it, whichever capacity the deferred
task waits for (its record's ``deferred`` names that; an approved first task's shows on its
reservation until its record exists)."""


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

    R2 (section 6.6): while a task of the engagement waits before its dispatch, deferred
    for capacity, ``working``, ``transition_pending`` and ``activating`` give the reason
    :data:`REPORT_CAPACITY` instead of their own. An approved first task waits so in
    ``transition_pending``, before the authority to end A. A deferral changes only the
    reason: the state stays one of R1a's, which every client reads.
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
        """The code and reason a new task gets in this state, or ``None`` when admitted.

        The reason is the state's own; the host gives a held selection its hold's kind and a
        deferral for capacity :data:`REPORT_CAPACITY` instead."""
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
