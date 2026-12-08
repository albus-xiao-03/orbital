"""The kinds of recovery hold (R1a sections 6.2, 8.4 and 8.6)."""

from __future__ import annotations

from enum import StrEnum


class HoldKind(StrEnum):
    """Why work is held. Every hold blocks new work on the selection until it is released.

    * ``outcome_unknown``: a dispatched task's outcome cannot be established.
    * ``activation_uncertain``: a transition's first prompt was released (or handed over)
      and neither admission nor failure is recorded.
    * ``orphan_running``: a process of a dispatch the host considers ended is still live.
    * ``leftover_running``: a process left by a task's root could not be confirmed gone.
    * ``dispatch_open_unknown``: whether the launcher opened a dispatch is unknown.
    * ``integrity_failure``: a record's instance changed, its sequence went backwards, a
      recorded decision no longer verifies, or a restore was detected.
    * ``profile_violation``: the worker sandbox does not hold the supported profile
      (a ``foreign_run``, section 8.5).
    * ``drain_pending``: A's drain hold (D33), released only on its evidence.
    * ``config_changed``: Claude Code's configuration changed during a session.
    """

    OUTCOME_UNKNOWN = "outcome_unknown"
    ACTIVATION_UNCERTAIN = "activation_uncertain"
    ORPHAN_RUNNING = "orphan_running"
    LEFTOVER_RUNNING = "leftover_running"
    DISPATCH_OPEN_UNKNOWN = "dispatch_open_unknown"
    INTEGRITY_FAILURE = "integrity_failure"
    PROFILE_VIOLATION = "profile_violation"
    DRAIN_PENDING = "drain_pending"
    CONFIG_CHANGED = "config_changed"

    @property
    def keeps_slot(self) -> bool:
        """``True`` when the hold also keeps the root slot taken (section 8.2, D33)."""
        return self in {
            HoldKind.ORPHAN_RUNNING,
            HoldKind.LEFTOVER_RUNNING,
            HoldKind.DISPATCH_OPEN_UNKNOWN,
            HoldKind.DRAIN_PENDING,
            HoldKind.OUTCOME_UNKNOWN,
            HoldKind.ACTIVATION_UNCERTAIN,
        }

    @property
    def stops_admission(self) -> bool:
        """``True`` when no new work is admitted anywhere until you resolve it."""
        return self in {HoldKind.INTEGRITY_FAILURE, HoldKind.PROFILE_VIOLATION}
