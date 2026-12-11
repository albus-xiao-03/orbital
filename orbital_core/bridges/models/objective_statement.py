"""The worker's own statement about a task's objective (R2 sections 6.1, 6.5)."""

from __future__ import annotations

from enum import StrEnum


class ObjectiveStatement(StrEnum):
    """What the worker's ``handoff`` report says about the objective; advisory, never an
    outcome.

    * ``met``: the worker states the objective met.
    * ``unmet``: the worker states it unmet, with a reason.
    * ``not_stated``: the worker made no statement, or sent no ``handoff``.

    A succeeded run with permission denials and an objective ``unmet`` or ``not_stated`` is
    an objective that may be unmet; ``met`` with denials is a denial the worker worked
    around. The executor's report alone says how the process ended.
    """

    MET = "met"
    UNMET = "unmet"
    NOT_STATED = "not_stated"
