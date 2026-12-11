"""The executor's report of a task: facts from Claude Code's final ``result`` line (R2 section
6.5; D10)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    read_int,
    read_list,
    read_optional_int,
    read_optional_str,
    read_str,
    require_exact_keys,
    require_object,
)

MAX_DENIED_TOOLS = 64
"""The most tools a report lists; the launcher keeps the first by name beyond it."""

MAX_TOOL_NAME = 200
"""The longest tool name a report keeps, in characters."""

MAX_TERMINAL_REASON = 200
"""The longest ``terminal_reason`` a report keeps, in characters."""

UNATTRIBUTED_TOOL = "(unattributed)"
"""Where a report counts denials whose tool it cannot name: a denial the ``result`` line gave
no tool name, the tools past :data:`MAX_DENIED_TOOLS`, and every denial a launcher before R2
reported only as a count."""


@dataclass(frozen=True, slots=True)
class PermissionDenial:
    """The permission denials Claude Code reported for one tool: its name and how many."""

    tool_name: str
    count: int

    KEYS: ClassVar[frozenset[str]] = frozenset({"tool_name", "count"})

    def __post_init__(self) -> None:
        name = self.tool_name
        if not isinstance(name, str) or not name or len(name) > MAX_TOOL_NAME:
            raise ValueError(f"tool_name must be 1 to {MAX_TOOL_NAME} characters")
        count = self.count
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError("a denial count must be an integer of at least 1")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"tool_name": self.tool_name, "count": self.count}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "permission_denial"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(read_str(document, "tool_name", what), read_int(document, "count", what))


def fold_denials(counts: Mapping[str, int]) -> tuple[PermissionDenial, ...]:
    """Denial counts by tool name as a report lists them: each name cut to
    :data:`MAX_TOOL_NAME` characters (an empty one is :data:`UNATTRIBUTED_TOOL`), sorted, at
    most :data:`MAX_DENIED_TOOLS` entries, the tools past the first ones by name counted under
    :data:`UNATTRIBUTED_TOOL`. Counts below 1 are left out; the total is kept otherwise."""
    merged: dict[str, int] = {}
    for name, count in counts.items():
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            continue
        key = name[:MAX_TOOL_NAME] if name else UNATTRIBUTED_TOOL
        merged[key] = merged.get(key, 0) + count
    if len(merged) > MAX_DENIED_TOOLS:
        unattributed = merged.pop(UNATTRIBUTED_TOOL, 0)
        names = sorted(merged)
        unattributed += sum(merged[name] for name in names[MAX_DENIED_TOOLS - 1 :])
        merged = {name: merged[name] for name in names[: MAX_DENIED_TOOLS - 1]}
        merged[UNATTRIBUTED_TOOL] = unattributed
    return tuple(PermissionDenial(name, merged[name]) for name in sorted(merged))


@dataclass(frozen=True, slots=True)
class ExecutorReport:
    """What the launcher captured from the final ``result`` line, and the exit status.

    Frozen at settlement, with the status. A tool denial is a fact here; whether the objective
    was met is the worker's statement (``worker_claims.objective``) or Codex's own check of the
    acceptance evidence, never this report. Token usage is left to R3. A run that left no
    ``result`` line has no report.

    * ``exit_status``: the process's exit status as the launcher reaped it, or ``None``.
    * ``terminal_reason``, ``num_turns``, ``duration_ms``: the ``result`` line's own fields,
      ``None`` where it did not carry them.
    * ``permission_denials``: one entry per tool, sorted by name, with its count; never the
      tool's input.
    """

    exit_status: int | None
    terminal_reason: str | None
    num_turns: int | None
    duration_ms: int | None
    permission_denials: tuple[PermissionDenial, ...] = ()

    SOURCE: ClassVar[str] = "result_line"
    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "source",
            "exit_status",
            "terminal_reason",
            "num_turns",
            "duration_ms",
            "permission_denials",
        }
    )

    def __post_init__(self) -> None:
        status = self.exit_status
        if status is not None and (isinstance(status, bool) or not isinstance(status, int)):
            raise ValueError("exit_status must be an integer or None")
        reason = self.terminal_reason
        if reason is not None and (
            not isinstance(reason, str) or not reason or len(reason) > MAX_TERMINAL_REASON
        ):
            raise ValueError(f"terminal_reason must be 1 to {MAX_TERMINAL_REASON} characters")
        for name in ("num_turns", "duration_ms"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError(f"{name} must be an integer of at least 0 or None")
        denials = self.permission_denials
        if not isinstance(denials, tuple) or not all(
            isinstance(item, PermissionDenial) for item in denials
        ):
            raise ValueError("permission_denials must be a tuple of PermissionDenial")
        if len(denials) > MAX_DENIED_TOOLS:
            raise ValueError(f"a report lists at most {MAX_DENIED_TOOLS} denied tools")
        names = [item.tool_name for item in denials]
        if names != sorted(set(names)):
            raise ValueError("permission_denials are sorted by tool name, one entry per tool")

    @property
    def denial_count(self) -> int:
        """The denials the report lists, over every tool."""
        return sum(item.count for item in self.permission_denials)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "source": self.SOURCE,
            "exit_status": self.exit_status,
            "terminal_reason": self.terminal_reason,
            "num_turns": self.num_turns,
            "duration_ms": self.duration_ms,
            "permission_denials": [item.to_dict() for item in self.permission_denials],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "executor_report"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        source = read_str(document, "source", what)
        if source != cls.SOURCE:
            raise ValueError(f"executor_report.source {source!r} is not {cls.SOURCE!r}")
        return cls(
            exit_status=read_optional_int(document, "exit_status", what),
            terminal_reason=read_optional_str(document, "terminal_reason", what),
            num_turns=read_optional_int(document, "num_turns", what),
            duration_ms=read_optional_int(document, "duration_ms", what),
            permission_denials=tuple(
                PermissionDenial.from_dict(item)
                for item in read_list(document, "permission_denials", what)
            ),
        )
