"""How a task's Claude Code process ran (R2 section 6.5)."""

from __future__ import annotations

from enum import StrEnum


class ExecutionMode(StrEnum):
    """The execution mode a task's capsule records.

    * ``headless``: the launcher's print mode, ``claude -p`` reading the brief from standard
      input; R2's only mode. R3 adds ``interactive``.
    """

    HEADLESS = "headless"
