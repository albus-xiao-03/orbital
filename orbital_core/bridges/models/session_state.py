"""Availability of a Claude session ORBITAL knows (R1a section 6.2)."""

from __future__ import annotations

from enum import StrEnum


class SessionState(StrEnum):
    """Whether a known Claude session can be selected or resumed.

    * ``reserved``: an id allocated for a creation (a request's ``new_session_id``), not yet
      committed; it can be selected only by the transition it was allocated for.
    * ``available``: a conversation with trusted history that a decision may select.
    * ``unavailable``: Claude Code could not find or resume it (``session_unavailable``).
    * ``uncertain``: an activation or a task on it ended with an unknown outcome; a hold
      decides it.
    * ``retired``: never selectable again: a fresh id whose transition closed without a
      commit, or an id a gate retired (D31, ``session_change_unauthorized``).
    """

    RESERVED = "reserved"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNCERTAIN = "uncertain"
    RETIRED = "retired"

    @property
    def is_selectable(self) -> bool:
        """``True`` only for ``available``: a switch, return or adoption may name it."""
        return self is SessionState.AVAILABLE
