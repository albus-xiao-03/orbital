"""A terminal's run as its owner knows it (plan R3 6.1).

The launcher, the owner of the interactive Claude process's PTY, publishes the terminal's run
with its other facts: ``starting``, then ``running``, and in the end ``exited`` (the process
exited on its own, with its exit code or signal), ``ended`` (the launcher ended it, or found it
ended, for a reason) or ``start_failed`` (with the launch step that failed). A run never
leaves those last three. The relay keeps its own record of its Codex TUI's launches.

Whether a terminal is detached, or its owner unreachable, is for the host and the app to show,
never for the owner (plan R3 6.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Final, Self

from orbital_core.bridges.models.utils import (
    check_time,
    format_time,
    read_enum,
    read_optional_enum,
    read_optional_int,
    read_optional_str,
    read_time,
    require_exact_keys,
    require_object,
)

MAX_EXIT_CODE: Final = 255
MAX_SIGNAL: Final = 127


class RunState(StrEnum):
    """Where a terminal's run stands."""

    STARTING = "starting"
    RUNNING = "running"
    EXITED = "exited"
    ENDED = "ended"
    START_FAILED = "start_failed"

    @property
    def is_final(self) -> bool:
        """``True`` once the run is over."""
        return self in _FINAL


_FINAL: Final = frozenset({RunState.EXITED, RunState.ENDED, RunState.START_FAILED})

NEXT_STATES: Final[dict[RunState, frozenset[RunState]]] = {
    RunState.STARTING: frozenset({RunState.RUNNING, RunState.ENDED, RunState.START_FAILED}),
    RunState.RUNNING: frozenset({RunState.EXITED, RunState.ENDED}),
    RunState.EXITED: frozenset(),
    RunState.ENDED: frozenset(),
    RunState.START_FAILED: frozenset(),
}
"""The states each state may move to."""


class EndReason(StrEnum):
    """Why an owner ended its terminal, or found it ended.

    * ``mode_off``: interactive mode was switched off.
    * ``restart``: ``terminal.restart`` replaced it.
    * ``launcher_restarted``: the launcher's restart found it from its previous instance; no
      PTY outlives the launcher.
    * ``launcher_stopping``: the launcher ended it as it stopped.
    """

    MODE_OFF = "mode_off"
    RESTART = "restart"
    LAUNCHER_RESTARTED = "launcher_restarted"
    LAUNCHER_STOPPING = "launcher_stopping"


def _check_status(value: object, what: str, maximum: int, minimum: int) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{what} must be an integer from {minimum} to {maximum} or None")


@dataclass(frozen=True, slots=True)
class TerminalRun:
    """A terminal's run: its state since ``since``, with what ended it.

    ``exit_code`` or ``signal`` is the process's exit status: exactly one of them for
    ``exited``, at most one for ``ended`` (none when the owner could not observe the exit),
    none otherwise. ``reason`` is set exactly for ``ended``, ``step`` exactly for
    ``start_failed``.
    """

    state: RunState
    since: datetime
    exit_code: int | None = None
    signal: int | None = None
    reason: EndReason | None = None
    step: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"state", "since", "exit_code", "signal", "reason", "step"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.state, RunState):
            raise ValueError("run.state must be a RunState")
        check_time(self.since, "run.since")
        _check_status(self.exit_code, "run.exit_code", MAX_EXIT_CODE, 0)
        _check_status(self.signal, "run.signal", MAX_SIGNAL, 1)
        if self.reason is not None and not isinstance(self.reason, EndReason):
            raise ValueError("run.reason must be an EndReason or None")
        if self.step is not None and (not isinstance(self.step, str) or not self.step.strip()):
            raise ValueError("run.step must be a non-blank string or None")
        statuses = (self.exit_code is not None) + (self.signal is not None)
        if statuses > 1:
            raise ValueError("a run has an exit code or a signal, not both")
        if self.state is RunState.EXITED:
            if statuses != 1:
                raise ValueError("an exited run has its exit code or its signal")
        elif self.state is not RunState.ENDED and statuses:
            raise ValueError(f"a {self.state} run has no exit status")
        if (self.reason is not None) != (self.state is RunState.ENDED):
            raise ValueError("a run has its reason exactly when it ended")
        if (self.step is not None) != (self.state is RunState.START_FAILED):
            raise ValueError("a run has its failed step exactly when its start failed")

    @classmethod
    def from_returncode(
        cls, returncode: int, since: datetime, *, reason: EndReason | None = None
    ) -> Self:
        """The run after its process's exit with *returncode* (the exit code, or the negated
        signal number): ``exited``, or ``ended`` for *reason*."""
        code, signal = (None, -returncode) if returncode < 0 else (returncode, None)
        state = RunState.EXITED if reason is None else RunState.ENDED
        return cls(state, since, exit_code=code, signal=signal, reason=reason)

    def follows(self, previous: TerminalRun) -> bool:
        """``True`` if the run may move from *previous* to this one."""
        return self.state in NEXT_STATES[previous.state]

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "state": self.state.value,
            "since": format_time(self.since),
            "exit_code": self.exit_code,
            "signal": self.signal,
            "reason": None if self.reason is None else self.reason.value,
            "step": self.step,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "run"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            state=read_enum(document, "state", RunState, what),
            since=read_time(document, "since", what),
            exit_code=read_optional_int(document, "exit_code", what),
            signal=read_optional_int(document, "signal", what),
            reason=read_optional_enum(document, "reason", EndReason, what),
            step=read_optional_str(document, "step", what),
        )
