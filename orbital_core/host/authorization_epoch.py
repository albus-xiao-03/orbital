"""The host's authorization epoch (plan R1a sections 6.1 and 6.6).

Every start of the host service begins a new epoch of 128 random bits. Every decision document
carries the epoch it was issued in, and a document from another epoch is refused
(``epoch_superseded``), so a document prepared before a restart is signed again. A decision
recorded but not yet applied when the epoch ends is superseded: one that has not reached the
authority to end A (event 2) is closed here, and its request, if it answered one, returns to
``pending``. One that reached that authority is left to the reconciliation of the launcher's
record (section 6.6's four cases), which runs before anything new is decided.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.utils import is_epoch, new_id
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.utils import new_epoch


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

    Its decision is marked superseded, and a request it answered returns to ``pending`` with
    the decision and the transition listed as superseded (section 6.3), so a new document gets
    a new transition id and, by default, the superseded decision's cutoff. Returns the ids of
    the superseded decisions. Call it inside a transaction.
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
        if transition.request_id is not None:
            request = store.request(transition.request_id)
            if request is not None and request.state is RequestState.APPROVED:
                store.put_request(
                    request.with_state(
                        RequestState.PENDING,
                        transition_id=None,
                        decision_id=None,
                        superseded_decision_ids=(
                            *request.superseded_decision_ids,
                            transition.decision_id,
                        ),
                        earlier_transition_ids=(
                            *request.earlier_transition_ids,
                            transition.transition_id,
                        ),
                    )
                )
        store.record(
            "decision_superseded",
            at,
            epoch=epoch,
            subject=transition.decision_id,
            detail={"transition_id": transition.transition_id, "request_id": transition.request_id},
        )
    return superseded
