"""Whether every process of a task has ended (R1a section 8.2; R2 sections 6.1, 6.5)."""

from __future__ import annotations

from enum import StrEnum


class TerminationState(StrEnum):
    """A task's termination, kept apart from its settlement and its reporting state.

    * ``pending``: some process of the task's tree may still run; the slot stays held.
    * ``verified``: every process of the tree is confirmed ended; only this releases the slot.
    * ``unverified``: bounded termination could not confirm it (``leftover_running``).

    Neither settlement nor the reporting cutoff implies a termination state.
    """

    PENDING = "pending"
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
