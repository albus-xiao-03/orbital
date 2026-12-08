"""What is known about a prompt's delivery to the provider (R1a sections 6.7 and 8.4, D32)."""

from __future__ import annotations

from enum import StrEnum


class DeliveryOutcome(StrEnum):
    """The delivery fact of a released (or withheld) prompt, from evidence only.

    * ``not_released``: a positive record of prevention: the launcher never handed the bytes
      over, or, on a mode qualified by its fail-closed evidence, its gate refused them or none
      was released before the dispatch closed.
    * ``admitted``: the launcher recorded a provider-originated response start (D26).
    * ``provider_error``: the provider answered with a verified error and no response.
    * ``unknown``: delivery was possible and nothing establishes it; never inferred from
      silence, an empty response, an exit or elapsed time, and never replayed.
    """

    NOT_RELEASED = "not_released"
    ADMITTED = "admitted"
    PROVIDER_ERROR = "provider_error"
    UNKNOWN = "unknown"
