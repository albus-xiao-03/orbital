"""What a selection transition does (R1a section 6.2)."""

from __future__ import annotations

from enum import StrEnum


class TransitionKind(StrEnum):
    """The kind of an approved transition.

    * ``initial_create`` / ``initial_select``: the first selection of an engagement, by a
      fresh session or by adopting an existing conversation.
    * ``create``: a fresh session replaces the selection (Codex's create-and-select, or a
      creation you initiate).
    * ``switch``: another retained session ORBITAL ran is selected.
    * ``return``: a switch back to a session selected earlier in the engagement.
    * ``adopt``: a conversation ORBITAL did not run, selected while one is already selected.
    """

    INITIAL_CREATE = "initial_create"
    INITIAL_SELECT = "initial_select"
    CREATE = "create"
    SWITCH = "switch"
    RETURN = "return"
    ADOPT = "adopt"

    @property
    def fresh_target(self) -> bool:
        """``True`` when the target is a fresh id allocated for the transition (D31)."""
        return self in {TransitionKind.INITIAL_CREATE, TransitionKind.CREATE}
