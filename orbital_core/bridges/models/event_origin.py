"""Who publishes an event (R2 section 6.1)."""

from __future__ import annotations

from enum import StrEnum


class EventOrigin(StrEnum):
    """The component that chose an event's id and published it.

    * ``worker``: the reporting helper, under the task's capability, through the worker socket.
    * ``codex``: the Codex-side client (a ``reply``).
    * ``host``: the host service (lifecycle events and receipts it records itself).
    * ``executor``: the executor (reply receipts), relayed over its state stream.

    Each :class:`~.event_kind.EventKind` has exactly one origin.
    """

    WORKER = "worker"
    CODEX = "codex"
    HOST = "host"
    EXECUTOR = "executor"

    @property
    def relayed(self) -> bool:
        """Whether the executor received the event first (``received_at``, ``executor_seq``)."""
        return self in (EventOrigin.WORKER, EventOrigin.EXECUTOR)
