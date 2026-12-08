"""Refusals and start-up failures of the executor (plan R1a 7.4)."""

from __future__ import annotations

from orbital_core.bridges.models.error_code import ErrorCode


class ExecutorStartError(Exception):
    """The executor cannot start: its state, its scope or one of its listeners."""


class ExecutorRefusalError(Exception):
    """A request on ``/x1/`` or ``/e1/`` the executor refuses: *status*, *code* and *message*.
    Nothing was done."""

    def __init__(self, status: int, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
