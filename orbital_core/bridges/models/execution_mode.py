"""How a task's Claude Code process ran (R2 section 6.5), and the engagement's mode (R3 D9)."""

from __future__ import annotations

from enum import StrEnum


class ExecutionMode(StrEnum):
    """The execution mode a task's capsule records, and the engagement's mode.

    * ``headless``: the launcher's print mode, ``claude -p`` reading the brief from standard
      input; R2's only mode.
    * ``interactive`` (R3): one interactive Claude Code process for the selected session, in a
      terminal the launcher owns (D11). You switch the engagement to it and back (D9).
    """

    HEADLESS = "headless"
    INTERACTIVE = "interactive"
