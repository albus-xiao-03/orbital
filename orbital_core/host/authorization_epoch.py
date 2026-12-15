"""The host's authorization epoch (plan R1a sections 6.1 and 6.6).

Every start of the host service begins a new epoch of 128 random bits. Every decision document
carries the epoch it was issued in, and a document from another epoch is refused
(``epoch_superseded``), so a document prepared before a restart is signed again. A decision
recorded but not yet applied when the epoch ends is superseded: one that has not reached the
authority to end A (event 2) is closed here, and its request, if it answered one, returns to
``pending`` with a new request expiry; R2 (section 6.6) releases its first task's reservation,
recorded at event 1, in the same transaction. One that reached that authority is left to the
reconciliation of the launcher's record (section 6.6's four cases, the transition
coordinator's), which runs before anything new is decided.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.selection_transition import SelectionTransition
from orbital_core.bridges.models.session_request import SessionRequest
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.utils import is_epoch, new_id
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.report_capacity import TRANSITION_CLOSED, release_reservation
from orbital_core.host.utils import REQUEST_LIFETIME, new_epoch


@dataclass(frozen=True, slots=True)
class AuthorizationEpoch:
    """The current epoch, the host instance that began it, and when."""

    value: str
    host_instance_id: str
    started_at: datetime

    def __post_init__(self) -> None:
        if not is_epoch(self.value):
            raise ValueError("an authorization epoch is 128 bits of lowercase hex")

    def is_current(self, epoch: object) -> bool:
        """``True`` only for this epoch's own value."""
        return epoch == self.value


def begin_epoch(
    store: AuthorityStore,
    at: datetime,
    *,
    epoch: str | None = None,
    host_instance_id: str | None = None,
) -> AuthorizationEpoch:
    """Record a new epoch and supersede the decisions the previous one left unapplied.

    Both happen in one transaction, so no decision of the old epoch is applied in the new one.
    """
    value = epoch if epoch is not None else new_epoch()
    instance = host_instance_id if host_instance_id is not None else new_id()
    with store.transaction():
        previous = store.current_epoch()
        store.begin_epoch(value, instance, at)
        superseded = supersede_unapplied(store, value, at)
        store.record(
            "epoch_started",
            at,
            epoch=value,
            subject=instance,
            detail={"previous_epoch": previous, "superseded_decisions": superseded},
        )
    return AuthorizationEpoch(value, instance, at)


def supersede_unapplied(store: AuthorityStore, epoch: str, at: datetime) -> list[str]:
    """Close every open transition still at ``decision_verified`` as ``superseded``.

    Its decision is marked superseded, and a request it answered returns to ``pending``
    (:func:`return_to_pending`). Its first task's reservation, recorded at event 1, is released
    (R2 section 6.6, ``transition_closed``), as any transition closing before its first task is
    recorded releases it: its executor grant is cancelled, never renewed, and a decision signed
    again takes the same first task in with a reservation of its own. Returns the ids of the
    superseded decisions. Call it inside a transaction.
    """
    superseded: list[str] = []
    for transition in store.open_transitions():
        if transition.event is not TransitionEvent.DECISION_VERIFIED:
            continue
        closed = transition.advanced(
            TransitionEvent.CLOSED, at, closure=TransitionClosure.SUPERSEDED
        )
        store.update_transition(closed, {"reason": "epoch_superseded", "epoch": epoch})
        store.set_decision_state(transition.decision_id, "superseded")
        superseded.append(transition.decision_id)
        return_to_pending(store, transition, at)
        if store.task(transition.first_task_id) is None:
            release_reservation(store, transition.first_task_id, at, TRANSITION_CLOSED)
        store.record(
            "decision_superseded",
            at,
            epoch=epoch,
            subject=transition.decision_id,
            detail={"transition_id": transition.transition_id, "request_id": transition.request_id},
        )
    return superseded


def return_to_pending(
    store: AuthorityStore, transition: SelectionTransition, at: datetime
) -> SessionRequest | None:
    """Return the request a superseded transition answered to ``pending`` (sections 6.3 and
    6.6): with a new request expiry, and the decision and the transition listed as superseded,
    so a new document gets a new transition id and, by default, the superseded decision's
    cutoff. ``None`` when the transition answered no request still approved for it. Call it
    inside a transaction.
    """
    if transition.request_id is None:
        return None
    request = store.request(transition.request_id)
    if (
        request is None
        or request.state is not RequestState.APPROVED
        or request.transition_id != transition.transition_id
    ):
        return None
    pending = request.with_state(
        RequestState.PENDING,
        transition_id=None,
        decision_id=None,
        request_expires_at=at + REQUEST_LIFETIME,
        superseded_decision_ids=(*request.superseded_decision_ids, transition.decision_id),
        earlier_transition_ids=(*request.earlier_transition_ids, transition.transition_id),
    )
    store.put_request(pending)
    return pending
