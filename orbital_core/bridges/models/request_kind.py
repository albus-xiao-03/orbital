"""What Codex may propose (R1a section 6.3, R1a-03)."""

from __future__ import annotations

from enum import StrEnum


class RequestKind(StrEnum):
    """A session request's kind: a fresh session for independent work, or a switch.

    A switch names a known ``available`` session other than the current one; a return is a
    switch to a session selected earlier. Both carry a purpose and the next input.
    """

    CREATE_AND_SELECT = "create_and_select"
    SWITCH = "switch"
