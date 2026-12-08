"""Your verdict in a signed decision document (R1a section 6.4)."""

from __future__ import annotations

from enum import StrEnum


class DecisionVerdict(StrEnum):
    """``approve`` authorizes exactly what the document states; ``deny`` closes the request.

    A change you initiate (``request_id`` null) is always ``approve``.
    """

    APPROVE = "approve"
    DENY = "deny"
