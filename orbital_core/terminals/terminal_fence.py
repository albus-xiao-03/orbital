"""The five values a command touching the Claude terminal must still match (plan R3 6.6).

``TerminalFence`` is what the sender saw: the session the terminal's process speaks for, the
terminal, the exact process incarnation (so a reused pid never matches), the selection
revision and the writer generation. The host checks it before committing a command, and the
terminal's owner rechecks the whole fence immediately before applying the command, after any
queueing: once the fenced process has ended the command is refused ``target_ended`` (the
host's ``denied``, the owner's ``not_applied``), and on any other difference ``stale_fence``.

It has the wire form of the host's command fence; the terminals' owners never import the
host, so the type is their own. A task-bound action carries its task beside the fence, not
in it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Final, Self

from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_uuid,
    read_int,
    read_object,
    read_uuid,
    require_exact_keys,
    require_object,
)

STALE_FENCE: Final = "stale_fence"
"""The reason a command whose fence differs from the terminal's values is refused with."""
TARGET_ENDED: Final = "target_ended"
"""The reason a command whose fenced process has ended is refused with."""


@dataclass(frozen=True, slots=True)
class TerminalFence:
    """What the sender saw, which the terminal must still match when the command applies."""

    claude_session_id: str
    terminal_id: str
    process: ProcessIncarnation
    selection_revision: int
    writer_generation: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"claude_session_id", "terminal_id", "process", "selection_revision", "writer_generation"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.claude_session_id, "fence.claude_session_id")
        check_uuid(self.terminal_id, "fence.terminal_id")
        if not isinstance(self.process, ProcessIncarnation):
            raise ValueError("fence.process must be a ProcessIncarnation")
        check_non_negative_int(self.selection_revision, "fence.selection_revision")
        check_non_negative_int(self.writer_generation, "fence.writer_generation")

    def check(self, current: TerminalFence, *, ended: bool) -> str | None:
        """Why a command fenced with this cannot apply to the terminal whose values are
        *current* now, or ``None``: ``target_ended`` when this fence names *current*'s
        terminal and process and that process has ended (*ended*), else ``stale_fence`` on
        any difference."""
        if ended and (self.terminal_id, self.process) == (current.terminal_id, current.process):
            return TARGET_ENDED
        return None if self == current else STALE_FENCE

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "claude_session_id": self.claude_session_id,
            "terminal_id": self.terminal_id,
            "process": self.process.to_dict(),
            "selection_revision": self.selection_revision,
            "writer_generation": self.writer_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "fence"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            claude_session_id=read_uuid(document, "claude_session_id", what),
            terminal_id=read_uuid(document, "terminal_id", what),
            process=ProcessIncarnation.from_dict(read_object(document, "process", what)),
            selection_revision=read_int(document, "selection_revision", what),
            writer_generation=read_int(document, "writer_generation", what),
        )
