"""A task's binding to the interactive terminal, recorded before delivery (plan R3 6.4).

Before the launcher delivers a task's brief it records the binding: the task, the terminal,
the terminal's process incarnation, the session and the selection revision, the task's Git
locations, the transcript's offset at that moment and the writer generation. It publishes the
binding, and every action bound to the task carries it as its fence (plan R3 6.6). The host
keeps it with the task.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_uuid,
    read_int,
    read_object,
    read_optional_str,
    read_uuid,
    require_exact_keys,
    require_object,
)
from orbital_core.terminals.terminal_fence import TerminalFence


def _check_location(value: object, what: str) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not value.startswith("/") or chr(0) in value:
        raise ValueError(f"{what} must be an absolute path or None")


@dataclass(frozen=True, slots=True)
class TerminalBinding:
    """The launcher's record that a task's turn runs in a terminal (plan R3 6.4, item 2).

    ``worktree``, ``git_dir`` and ``index_path`` are the task's Git locations, absolute, each
    ``None`` when the task has none; ``transcript_offset`` is the session transcript's size in
    bytes when the binding was recorded.
    """

    task_id: str
    terminal_id: str
    process: ProcessIncarnation
    claude_session_id: str
    selection_revision: int
    worktree: str | None
    git_dir: str | None
    index_path: str | None
    transcript_offset: int
    writer_generation: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "task_id",
            "terminal_id",
            "process",
            "claude_session_id",
            "selection_revision",
            "worktree",
            "git_dir",
            "index_path",
            "transcript_offset",
            "writer_generation",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.task_id, "binding.task_id")
        check_uuid(self.terminal_id, "binding.terminal_id")
        if not isinstance(self.process, ProcessIncarnation):
            raise ValueError("binding.process must be a ProcessIncarnation")
        check_uuid(self.claude_session_id, "binding.claude_session_id")
        for name in ("selection_revision", "transcript_offset", "writer_generation"):
            check_non_negative_int(getattr(self, name), f"binding.{name}")
        for name in ("worktree", "git_dir", "index_path"):
            _check_location(getattr(self, name), f"binding.{name}")

    def fence(self) -> TerminalFence:
        """The fence every action bound to the task carries."""
        return TerminalFence(
            claude_session_id=self.claude_session_id,
            terminal_id=self.terminal_id,
            process=self.process,
            selection_revision=self.selection_revision,
            writer_generation=self.writer_generation,
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "task_id": self.task_id,
            "terminal_id": self.terminal_id,
            "process": self.process.to_dict(),
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "worktree": self.worktree,
            "git_dir": self.git_dir,
            "index_path": self.index_path,
            "transcript_offset": self.transcript_offset,
            "writer_generation": self.writer_generation,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "binding"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            task_id=read_uuid(document, "task_id", what),
            terminal_id=read_uuid(document, "terminal_id", what),
            process=ProcessIncarnation.from_dict(read_object(document, "process", what)),
            claude_session_id=read_uuid(document, "claude_session_id", what),
            selection_revision=read_int(document, "selection_revision", what),
            worktree=read_optional_str(document, "worktree", what),
            git_dir=read_optional_str(document, "git_dir", what),
            index_path=read_optional_str(document, "index_path", what),
            transcript_offset=read_int(document, "transcript_offset", what),
            writer_generation=read_int(document, "writer_generation", what),
        )
