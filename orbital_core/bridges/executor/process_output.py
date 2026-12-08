"""How one tool command ended, as the exec service records and reports it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Why a command was ended rather than ending by itself.
ENDED_DISCONNECTED = "disconnected"
ENDED_TERMINATED = "terminated"


@dataclass(frozen=True, slots=True)
class ProcessOutput:
    """The outcome of one tool command that ran (:meth:`ClaudeCodeExecutor.relay`).

    * ``exit_code`` (0-255) when the command's process exited, ``signal`` when a signal ended
      it; both ``None`` only when, after its client went away, the command outlived the wait
      and its status is collected in the background.
    * ``stdout_bytes`` and ``stderr_bytes`` count what was streamed to the exec client. The
      bytes themselves are never kept.
    * ``ended_by`` names why the executor ended the command: its client went away
      (``disconnected``) or the dispatch's tools were ended (``terminated``).
    * ``pipes_held_open`` is set when a process the command left kept its output open after the
      command exited; what it writes later is drained and discarded, so it never blocks.

    A command whose program never ran has no outcome here: the pre-exec helper's failure
    (``HelperFailure``) stands for it, recorded as ``tool_start_failed``.
    """

    exit_code: int | None
    signal: int | None
    stdout_bytes: int
    stderr_bytes: int
    duration_seconds: float
    ended_by: str | None = None
    pipes_held_open: bool = False

    @classmethod
    def from_returncode(
        cls,
        returncode: int | None,
        *,
        stdout_bytes: int,
        stderr_bytes: int,
        duration_seconds: float,
        ended_by: str | None = None,
        pipes_held_open: bool = False,
    ) -> ProcessOutput:
        """The outcome from :attr:`subprocess.Popen.returncode` (negative: the signal)."""
        exit_code = returncode if returncode is not None and returncode >= 0 else None
        signal = -returncode if returncode is not None and returncode < 0 else None
        return cls(
            exit_code,
            signal,
            stdout_bytes,
            stderr_bytes,
            duration_seconds,
            ended_by,
            pipes_held_open,
        )

    def to_dict(self) -> dict[str, Any]:
        """The record's form (no output)."""
        return {
            "exit_code": self.exit_code,
            "signal": self.signal,
            "stdout_bytes": self.stdout_bytes,
            "stderr_bytes": self.stderr_bytes,
            "duration_ms": round(self.duration_seconds * 1000),
            "ended_by": self.ended_by,
            "pipes_held_open": self.pipes_held_open,
        }
