"""Lifecycle of a session request (R1a section 6.3)."""

from __future__ import annotations

from enum import StrEnum


class RequestState(StrEnum):
    """``pending`` -> ``approved`` (deferred or activating) -> ``applied`` | ``failed``; or
    ``denied``, ``expired``, ``stale``, ``withdrawn``, ``cancelled``, ``cutoff_passed``.

    ``unknown`` is the outcome of a superseded decision after a detected restore of the host
    store: the store cannot show whether it was applied, so the attempt is retired and Codex
    proposes again (R1a section 6.6). A request superseded by a restart returns to
    ``pending``.
    """

    PENDING = "pending"
    APPROVED = "approved"
    APPLIED = "applied"
    FAILED = "failed"
    DENIED = "denied"
    EXPIRED = "expired"
    STALE = "stale"
    WITHDRAWN = "withdrawn"
    CANCELLED = "cancelled"
    CUTOFF_PASSED = "cutoff_passed"
    UNKNOWN = "unknown"

    @property
    def is_open(self) -> bool:
        """``True`` while the request can still change the selection."""
        return self in {RequestState.PENDING, RequestState.APPROVED}

    @property
    def is_final(self) -> bool:
        """``True`` once nothing can change the request any more."""
        return not self.is_open
