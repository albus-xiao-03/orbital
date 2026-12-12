"""The 19 event kinds, each with a fixed origin, class and reserve part (R2 section 6.1)."""

from __future__ import annotations

from enum import StrEnum

from orbital_core.bridges.models.event_class import EventClass, ReservePart
from orbital_core.bridges.models.event_origin import EventOrigin


class EventKind(StrEnum):
    """What an event reports. Its origin, class and reserve part follow from the kind.

    Actionable kinds (D7: ``question``, ``blocker``, ``task_settled``) end a waiting read at
    once; the others reach a reader within its long-poll round.
    """

    TASK_ACCEPTED = "task_accepted"
    TASK_DEFERRED = "task_deferred"
    SESSION_VERIFIED = "session_verified"
    SKILL_LOADED = "skill_loaded"
    SKILL_EVIDENCE = "skill_evidence"
    MILESTONE = "milestone"
    BLOCKER = "blocker"
    QUESTION = "question"
    REPLY = "reply"
    REPLY_FORWARDED = "reply_forwarded"
    REPLY_SERVED = "reply_served"
    REPLY_ACKNOWLEDGED = "reply_acknowledged"
    REPLY_NOT_DELIVERED = "reply_not_delivered"
    REPLY_REDELIVERY_REFUSED = "reply_redelivery_refused"
    REPLY_USED = "reply_used"
    HANDOFF = "handoff"
    TASK_SETTLED = "task_settled"
    DEADLINE_REACHED = "deadline_reached"
    TERMINATION = "termination"

    @property
    def origin(self) -> EventOrigin:
        """The only component that publishes this kind."""
        return _ORIGIN[self]

    @property
    def event_class(self) -> EventClass:
        """``progress`` for milestones; ``control`` for every other kind."""
        return EventClass.PROGRESS if self is EventKind.MILESTONE else EventClass.CONTROL

    @property
    def part(self) -> ReservePart | None:
        """The control reserve's part this kind draws on; ``None`` for progress."""
        return _PART.get(self)

    @property
    def actionable(self) -> bool:
        """Whether a waiting read returns as soon as an event of this kind is there (D7)."""
        return self in ACTIONABLE_KINDS


_ORIGIN = {
    EventKind.TASK_ACCEPTED: EventOrigin.HOST,
    EventKind.TASK_DEFERRED: EventOrigin.HOST,
    EventKind.SESSION_VERIFIED: EventOrigin.HOST,
    EventKind.SKILL_LOADED: EventOrigin.WORKER,
    EventKind.SKILL_EVIDENCE: EventOrigin.HOST,
    EventKind.MILESTONE: EventOrigin.WORKER,
    EventKind.BLOCKER: EventOrigin.WORKER,
    EventKind.QUESTION: EventOrigin.WORKER,
    EventKind.REPLY: EventOrigin.CODEX,
    EventKind.REPLY_FORWARDED: EventOrigin.HOST,
    EventKind.REPLY_SERVED: EventOrigin.EXECUTOR,
    EventKind.REPLY_ACKNOWLEDGED: EventOrigin.EXECUTOR,
    EventKind.REPLY_NOT_DELIVERED: EventOrigin.EXECUTOR,
    EventKind.REPLY_REDELIVERY_REFUSED: EventOrigin.EXECUTOR,
    EventKind.REPLY_USED: EventOrigin.WORKER,
    EventKind.HANDOFF: EventOrigin.WORKER,
    EventKind.TASK_SETTLED: EventOrigin.HOST,
    EventKind.DEADLINE_REACHED: EventOrigin.HOST,
    EventKind.TERMINATION: EventOrigin.HOST,
}

_PART = {
    **{
        kind: ReservePart.SYSTEM
        for kind, origin in _ORIGIN.items()
        if origin in (EventOrigin.HOST, EventOrigin.EXECUTOR)
    },
    EventKind.REPLY: ReservePart.REPLIES,
    EventKind.QUESTION: ReservePart.QUESTIONS,
    EventKind.BLOCKER: ReservePart.BLOCKERS,
    EventKind.HANDOFF: ReservePart.HANDOFFS,
    EventKind.SKILL_LOADED: ReservePart.STATEMENTS,
    EventKind.REPLY_USED: ReservePart.STATEMENTS,
}

ACTIONABLE_KINDS = frozenset({EventKind.QUESTION, EventKind.BLOCKER, EventKind.TASK_SETTLED})

WORKER_KINDS = frozenset(kind for kind, origin in _ORIGIN.items() if origin is EventOrigin.WORKER)
