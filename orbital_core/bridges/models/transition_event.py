"""The observable events of a transition and how it can close (R1a section 8.4)."""

from __future__ import annotations

from enum import StrEnum


class TransitionEvent(StrEnum):
    """The events a transition X reaches, in their order, and its final events.

    Event 1 is ``decision_verified``; event 2 is ``drain_authorized`` (2a), ``source_ended``
    (A's exits confirmed) and ``dispatch_opened`` (2b); event 3 is ``admitted``, followed by
    ``committed``. ``closed`` ends a transition that never committed (its
    :class:`TransitionClosure` says why) and ``uncertain`` opens ``activation_uncertain``.
    """

    DECISION_VERIFIED = "decision_verified"
    DRAIN_AUTHORIZED = "drain_authorized"
    SOURCE_ENDED = "source_ended"
    DISPATCH_OPENED = "dispatch_opened"
    ADMITTED = "admitted"
    COMMITTED = "committed"
    UNCERTAIN = "uncertain"
    CLOSED = "closed"

    @property
    def order(self) -> int:
        """Position in the transition's sequence; the final events share the last position."""
        return _ORDER[self]

    @property
    def is_final(self) -> bool:
        """``True`` for ``committed`` and ``closed``: nothing further happens to X."""
        return self in {TransitionEvent.COMMITTED, TransitionEvent.CLOSED}

    @property
    def authority_recorded(self) -> bool:
        """``True`` once the host has recorded its authority to end A (event 2a or later)."""
        return self not in {TransitionEvent.DECISION_VERIFIED}


_ORDER = {
    TransitionEvent.DECISION_VERIFIED: 1,
    TransitionEvent.DRAIN_AUTHORIZED: 2,
    TransitionEvent.SOURCE_ENDED: 3,
    TransitionEvent.DISPATCH_OPENED: 4,
    TransitionEvent.ADMITTED: 5,
    TransitionEvent.UNCERTAIN: 5,
    TransitionEvent.COMMITTED: 6,
    TransitionEvent.CLOSED: 6,
}


class TransitionClosure(StrEnum):
    """Why a transition closed without committing (R1a sections 6.6 and 8.4)."""

    DENIED = "denied"
    WITHDRAWN = "withdrawn"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    CUTOFF_PASSED = "cutoff_passed"
    STALE = "stale"
    RELEASE_GATE_UNQUALIFIED = "release_gate_unqualified"
    SESSION_UNAVAILABLE = "session_unavailable"
    HISTORY_MISMATCH = "history_mismatch"
    ABORTED = "aborted"
    FAILED = "failed"
    DISCARDED = "discarded"
    UNKNOWN = "unknown"
