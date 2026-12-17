"""The host's capacity ledger (R2 section 6.6, D18): what the task events of the host store may
hold, the reservation each task holds against it, and the admission check that defers a task
while the reservations held leave no room for its own.

The sizes (section 6.6, the minimum store):

* a task's reservation, R: its control reserve (``ORBITAL_EVENT_CONTROL_RESERVE``, 2,420 KiB
  by default) and the summary reserve, 100 KiB (100 compacted question and reply pairs, each
  two summaries of at most 512 bytes);
* the settlement headroom, H: the control reserve's system part (192 KiB by default), where
  the lifecycle and settlement events of a task holding no reservation are written;
* the payload budget, B: the logical limit (``ORBITAL_EVENT_STORE_LIMIT``) less 1,152 KiB of
  allowances (1,024 KiB of journal and 128 KiB of writes pending), divided by the overhead
  factor 1.2, in whole bytes.

The admission check holds when the reservations held, each counted at the larger of its size
and what its task's control events use, plus one more reservation, plus H, fit in B. At the
10 MiB minimum one unfinished stream leaves room for a new task and two do not; at 16 MiB three
do. Everything else the store holds can be reclaimed (progress, late events, and the events of
a task holding no reservation), and the event log reclaims it when an event would not fit.

Whether one event fits (:meth:`CapacityLedger.shortfall`), in the transaction that would store
it: the room is B, less H, less the logical bytes the events hold (U, the store's running
total), less what each held reservation has not used yet. Each held reservation so counts at
the larger of R and what its task's charged events use (its control events that are not late,
and its compacted pairs' summaries), and every other event counts as itself. An event charged
to a held reservation needs room only for what takes its task past R; a system event (the
host's and the executor's own: lifecycle, receipts, settlement) may also use H; progress and
late events need room for themselves. What is missing, the event log reclaims, or it prunes a
progress or late event on its arrival (:mod:`orbital_core.host.event_log`).

A reservation is live from its task's intake: held at once when the check passes, otherwise
its task is deferred until a later check passes. An approved first task is taken in by your
decision (R1a event 1), so its reservation is recorded then, keyed by the task id the decision
signs, before its record exists (event 2b); its transition waits for it before the authority
to end A (event 2a), and it is released when the transition closes before its first task is
recorded, whatever closed it, a host start's supersession of its decision included
(:func:`release_reservation`). A task waiting before its dispatch when a transition of its
engagement is decided
hands its held reservation back: it cannot dispatch while the transition is open, and closes
stale if the transition commits, so holding capacity would only keep the first task waiting.
It takes its reservation again, as a deferred task does, if the transition closes first.

A reservation is released in the transaction that makes its task's stream final
(``reports_state`` ``complete`` or ``incomplete``), which for a task closed before its dispatch
is its closing transaction, since such a task has nothing to report. A grant the executor may
hold for it is then to be cancelled (``cancelling``), unless the task's dispatch bound it: the
executor releases a bound grant itself once the host has read the task's final notice.

The executor's grant (section 6.6, section 7.2): a reporting task, once its own reservation is
held, asks the executor to reserve its control reserve in the outbox (:meth:`CapacityLedger.
request`). The fields it asks with are kept on the row, and every later request or cancellation
carries them unchanged, since the executor binds a reservation id to its fields. The answer
settles the row: granted, which ``open_tools`` binds to the dispatch attempt; refused for the
outbox's capacity, asked again once the executor states room for it; or no longer obtainable by
that id (cancelled, in conflict, bound or released at the executor), and then the row is renewed
(:meth:`CapacityLedger.renew`): it closes, its grant to be cancelled, and a new row with a new id
and dispatch attempt takes its place. A task handed back at a transition's decision renews its
row the same way when it holds a grant, which frees the executor's outbox for the transition's
first task as the hand-back frees the store.

After any restart, the host's or the executor's (a new epoch in its hello), nothing is
dispatched until every grant the host has not settled is reconciled by its id
(:meth:`CapacityLedger.unresolved`): one that a dispatch which opened bound stays bound; one
asked for or granted under an earlier authorization epoch, unused, is renewed, so that it is
cancelled; one the executor no longer holds is asked for again by its id
(:meth:`CapacityLedger.reconciled`); and every cancellation is answered.

The ledger reads and writes in its caller's transaction, under the authority's lock; a release,
a reservation handed back or a grant cancelled wakes the tasks waiting for capacity once it
commits.

The physical store (section 6.6, D20) is measured beside the ledger (:class:`StoreMeter`): the
database's pages in use and its write-ahead log against the physical limit
(``ORBITAL_EVENT_STORE_PHYSICAL_LIMIT``), and its volume's free space against the floor
(``ORBITAL_STORE_FREE_SPACE_MIN``). Above the limit, or below the floor, admission defers
(``store_physical``) once the task's own reservation is held: an admission threshold, not a
bound on admitted work, which keeps writing its reserved events. Below the floor, progress and
late events are pruned on their arrival, reduction and compaction pause, and Codex's new replies
are refused; settlement, receipts and lifecycle events are still written, and so are the
worker's questions, blockers, hand-offs and ``reply_used``, which the executor has already
accepted, room being made for them only by deleting reclaimable events.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, Self

from orbital_core.bridges.models.event_class import KIB, ReservePart
from orbital_core.bridges.models.executor_command import CapacityReservation
from orbital_core.bridges.models.task_record import TaskDeferral
from orbital_core.bridges.models.utils import format_time, new_id
from orbital_core.bridges.reports.utils import EventBounds
from orbital_core.host.authority_store import (
    AuthorityStore,
    ReservationRow,
    StorageUnavailableError,
    StoreMeasure,
)

LOG = logging.getLogger(__name__)

SUMMARY_RESERVE = 100 * KIB
"""The summary reserve in each reservation (section 6.6): 100 compacted question and reply
pairs, each two summaries of at most 512 bytes."""

STORE_ALLOWANCES = 1152 * KIB
"""What the logical limit keeps aside before the payload budget (section 6.6): 1,024 KiB of
journal and 128 KiB of writes pending."""

TRANSITION_CLOSED = "transition_closed"
"""What released an approved first task's reservation when its transition closed before the
task was recorded (in place of the ``reports_state`` that releases any other)."""

HANDED_BACK = "handed_back"
"""What closed a reservation whose task handed it back at a transition's decision while it held
an executor grant: a new row took its place, so that the grant could be cancelled."""

GRANT_RENEWED = "grant_renewed"
"""What closed a reservation whose executor grant could no longer be obtained or used by its id
(cancelled, in conflict, bound or released at the executor): a new row took its place."""

GRANT_POLL_SECONDS = 2.0
"""How long a task waiting for room in the executor's outbox waits at most before the outbox's
free capacity is read again; a release of the host's ledger wakes it sooner."""

CHECKPOINT_SECONDS = 5.0
"""How often the host attempts a passive checkpoint of its store, on its reports thread, and
measures the store after it (section 6.6)."""

STORE_READER_PINNED = "store_reader_pinned"
"""The timeline record of the free-space floor reached (section 6.6, K17): the processes other
than the host that hold the store's files open, for the operator to end the reader that keeps
the write-ahead log from restarting."""

SUMMARIES = "summaries"
"""The stream document's bucket for a task's compacted question and reply pairs (section 6.6):
their summaries stay charged to its reservation, against the summary reserve."""

_PARTS = frozenset(part.value for part in ReservePart)
_CHARGED = _PARTS | {SUMMARIES}


def payload_budget(store_limit: int) -> int:
    """The payload budget B for the logical limit *store_limit*: the limit less the
    allowances, divided by the overhead factor 1.2, in whole bytes (section 6.6)."""
    return max(0, (store_limit - STORE_ALLOWANCES) * 5 // 6)


class GrantState(StrEnum):
    """The executor's grant for a reservation, as the host knows it (section 6.6, D18).

    * ``none``: not asked for; or refused, which the executor does not keep, so it is asked
      for again;
    * ``requested``: ``reserve_capacity`` was sent and its answer is not known yet;
    * ``granted``: the executor holds the grant;
    * ``bound``: the dispatch's ``open_tools`` bound it: it stays until the executor has
      delivered the task's stream;
    * ``cancelling``: the task or its dispatch attempt closed unused, or its row was renewed,
      and ``cancel_reservation`` is sent until it is answered;
    * ``cancelled``: the executor recorded it cancelled.
    """

    NONE = "none"
    REQUESTED = "requested"
    GRANTED = "granted"
    BOUND = "bound"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"

    @property
    def unresolved(self) -> bool:
        """Whether the executor may hold a grant the host has not settled: asked for, granted
        or being cancelled. The reconciliation after a restart asks the executor about these."""
        return self in (GrantState.REQUESTED, GrantState.GRANTED, GrantState.CANCELLING)


UNRESOLVED = tuple(state.value for state in GrantState if state.unresolved)
"""The grant states the reconciliation after a restart asks the executor about."""


class GrantStep(StrEnum):
    """How one pass of a task's executor grant step ended (section 6.6, section 7.2).

    * ``granted``: the task's reservation holds the executor's grant;
    * ``outbox``: the executor's outbox has no room for it now; the task waits, deferred
      ``outbox_capacity``;
    * ``retry``: nothing settled (the link down, the reservation renewed or closed, the
      command recorded under an earlier executor epoch), so the next pass asks again;
    * ``failed``: the grant cannot be had for this task: the executor refused the reservation
      itself (``invalid_payload``), which no later request would change, answered with
      something that is not an answer, or did not answer within the command's budget. The
      task closes ``not_started``, as an unanswered or refused ``open_tools`` closes it.
    """

    GRANTED = "granted"
    OUTBOX = "outbox"
    RETRY = "retry"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CapacitySizes:
    """The ledger's sizes in bytes for one configuration (section 6.6): a task's
    *reservation* (R), the settlement *headroom* (H) and the payload *budget* (B)."""

    reservation: int
    headroom: int
    budget: int

    def __post_init__(self) -> None:
        for name in ("reservation", "headroom", "budget"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be an integer of at least 0")

    @classmethod
    def of(cls, store_limit: int, bounds: EventBounds) -> Self:
        """The sizes for the logical limit *store_limit* and the shared *bounds*."""
        return cls(
            reservation=bounds.control_reserve + SUMMARY_RESERVE,
            headroom=bounds.part_bytes(ReservePart.SYSTEM),
            budget=payload_budget(store_limit),
        )

    @property
    def control_reserve(self) -> int:
        """What the executor's grant reserves in its outbox: the reservation less the summary
        reserve, which only the host keeps (section 6.6); at least one byte."""
        return max(1, self.reservation - SUMMARY_RESERVE)


@dataclass(frozen=True, slots=True)
class CapacityCheck:
    """One admission check (section 6.6): whether one more reservation fits, what the held
    ones occupy, and the tasks holding them, oldest first: the tasks a deferred task waits
    on."""

    fits: bool
    occupied: int
    holders: tuple[str, ...]


class CapacityLedger:
    """The capacity ledger on the authority store; see the module's text."""

    def __init__(self, store: AuthorityStore, sizes: CapacitySizes) -> None:
        self._store = store
        self.sizes = sizes
        self._condition = threading.Condition()
        self._version = 0

    # --- reads ----------------------------------------------------------------------------

    def used(self, task_id: str) -> int:
        """The logical bytes *task_id*'s control events use of its reservation: those charged
        to the control reserve's parts, its compacted pairs at their summaries' size
        (:data:`SUMMARIES`). Progress and late events are not charged to it."""
        stream = self._store.event_stream(task_id)
        charged = None if stream is None else stream.document.get("bytes")
        if not isinstance(charged, Mapping):
            return 0
        return sum(_count(value) for part, value in charged.items() if part in _CHARGED)

    def held_use(self) -> dict[str, int]:
        """What each held reservation's task uses of it (:meth:`used`), by task, oldest
        reservation first."""
        return {row.task_id: self.used(row.task_id) for row in self._store.held_reservations()}

    def shortfall(self, task_id: str, size: int, part: ReservePart | None) -> int:
        """How many bytes the task events must still free before an event of *task_id* fits
        (section 6.6); 0 when it fits. *size* is its logical bytes and *part* the control
        reserve's part it draws on (``None`` for progress and for a late event); see the
        module's text."""
        store = self._store
        sizes = self.sizes
        stored = store.event_bytes()
        held = store.held_reservations()
        if stored + size + len(held) * sizes.reservation + sizes.headroom <= sizes.budget:
            return 0
        use = {row.task_id: self.used(row.task_id) for row in held}
        room = (
            sizes.budget
            - sizes.headroom
            - stored
            - sum(max(sizes.reservation - used, 0) for used in use.values())
        )
        allowance = sizes.headroom if part is ReservePart.SYSTEM else 0
        if part is not None and task_id in use:
            used = use[task_id]
            added = max(0, used + size - max(sizes.reservation, used))
            return 0 if added == 0 else max(0, added - room - allowance)
        return max(0, size - room - allowance)

    def check(self) -> CapacityCheck:
        """Whether one more reservation fits beside those held (section 6.6)."""
        held = self._store.held_reservations()
        occupied = sum(max(row.size, self.used(row.task_id)) for row in held)
        sizes = self.sizes
        fits = occupied + sizes.reservation + sizes.headroom <= sizes.budget
        return CapacityCheck(fits, occupied, tuple(row.task_id for row in held))

    def reservation(self, task_id: str) -> ReservationRow | None:
        """*task_id*'s live reservation, if it has one."""
        return self._store.live_reservation(task_id)

    def deferral(self, task_id: str) -> TaskDeferral | None:
        """The deferral noted on *task_id*'s live reservation (:meth:`mark`), if any."""
        row = self._store.live_reservation(task_id)
        noted = None if row is None else row.document.get("deferred")
        return None if noted is None else TaskDeferral.from_dict(noted)

    # --- writes, in the caller's transaction ----------------------------------------------

    def open(
        self, task_id: str, engagement_id: str | None, now: datetime, *, held: bool
    ) -> ReservationRow:
        """Record the reservation of *task_id* at its intake (an approved first task's at its
        decision), held when the check passed (*held*). Its dispatch attempt is drawn now: the
        dispatch id its commitment will use, to which the executor's grant is bound (section
        7.2)."""
        row = ReservationRow(
            reservation_id=new_id(),
            task_id=task_id,
            engagement_id=engagement_id,
            is_live=True,
            is_held=held,
            size=self.sizes.reservation,
            grant_state=GrantState.NONE.value,
            created_at=now,
            document={
                "dispatch_attempt": new_id(),
                "held_at": format_time(now) if held else None,
                "handed_back_at": None,
                "deferred": None,
                "released_at": None,
                "released_with": None,
            },
        )
        self._store.insert_reservation(row)
        return row

    def hold(self, task_id: str, now: datetime) -> CapacityCheck | None:
        """Hold *task_id*'s live reservation if the check passes now. The check made, whether
        it held the reservation (``fits``); a reservation already held passes with nothing
        counted. ``None`` when the task has no live reservation (it closed, or was taken in
        before the ledger)."""
        row = self._store.live_reservation(task_id)
        if row is None:
            return None
        if row.is_held:
            return CapacityCheck(True, 0, ())
        check = self.check()
        if check.fits:
            document = dict(row.document) | {"held_at": format_time(now)}
            self._store.update_reservation(replace(row, is_held=True, document=document))
        return check

    def hand_back(self, task_id: str, now: datetime) -> bool:
        """Hand back *task_id*'s held reservation, which stays live: its task waits before its
        dispatch, and a transition of its engagement was decided (see the module's text). A
        reservation whose executor grant was asked for or granted is renewed first, so that
        the grant is cancelled and the outbox's room freed as well. Whether it held one. Wakes
        the waiting tasks once the transaction commits."""
        row = self._store.live_reservation(task_id)
        if row is None or not row.is_held:
            return False
        if GrantState(row.grant_state) in (GrantState.REQUESTED, GrantState.GRANTED):
            renewed = self.renew(task_id, now, HANDED_BACK)
            if renewed is not None:
                row = renewed
        document = dict(row.document) | {"held_at": None, "handed_back_at": format_time(now)}
        self._store.update_reservation(replace(row, is_held=False, document=document))
        self._store.after_commit(self._changed)
        return True

    def mark(self, task_id: str, deferral: TaskDeferral | None) -> None:
        """Note on *task_id*'s live reservation that its task waits, deferred (*deferral*), or
        no longer (``None``). An approved first task's deferral is shown so, since its record
        does not exist yet; any other task's is its record's."""
        row = self._store.live_reservation(task_id)
        if row is None:
            return
        noted = None if deferral is None else deferral.to_dict()
        if row.document.get("deferred") != noted:
            document = dict(row.document) | {"deferred": noted}
            self._store.update_reservation(replace(row, document=document))

    def release(self, task_id: str, now: datetime, cause: str) -> ReservationRow | None:
        """Release *task_id*'s live reservation: its stream became final (*cause* is its
        ``reports_state``), or its transition closed before it was recorded
        (:data:`TRANSITION_CLOSED`), in this transaction. It no longer counts, and a grant the
        executor may hold for it that no dispatch bound is to be cancelled. ``None`` when the
        task held none (it was taken in before the ledger, or its reservation was released
        already). Wakes the waiting tasks once the transaction commits."""
        released = release_reservation(self._store, task_id, now, cause)
        if released is not None:
            self._store.after_commit(self._changed)
        return released

    def renew(self, task_id: str, now: datetime, cause: str) -> ReservationRow | None:
        """Replace *task_id*'s live reservation (*cause*: :data:`GRANT_RENEWED` or
        :data:`HANDED_BACK`): the row closes, its executor grant to be cancelled when it was
        asked for or granted, and a new live row with a new id and dispatch attempt takes its
        place, held as the old one was, its deferral note kept. The new row; the row itself
        when its grant is bound (it belongs to its dispatch); ``None`` when the task holds no
        live reservation. Capacity held does not change."""
        row = self._store.live_reservation(task_id)
        if row is None:
            return None
        grant = GrantState(row.grant_state)
        if grant is GrantState.BOUND:
            return row
        if grant in (GrantState.REQUESTED, GrantState.GRANTED):
            grant = GrantState.CANCELLING
        closed = dict(row.document) | {"released_at": format_time(now), "released_with": cause}
        self._store.update_reservation(
            replace(row, is_live=False, is_held=False, grant_state=grant.value, document=closed)
        )
        renewed = self.open(task_id, row.engagement_id, now, held=row.is_held)
        document = dict(renewed.document) | {
            "held_at": row.document.get("held_at") if row.is_held else None,
            "deferred": row.document.get("deferred"),
            "renewed_from": row.reservation_id,
        }
        renewed = replace(renewed, document=document)
        self._store.update_reservation(renewed)
        return renewed

    # --- the executor's grant (section 6.6, section 7.2), in the caller's transaction ------

    def request(
        self, task_id: str, engagement_id: str, authority_epoch: str, now: datetime
    ) -> CapacityReservation | None:
        """Ask the executor's grant for *task_id*'s live, held reservation: the reservation as
        ``reserve_capacity`` carries it, the row's grant ``requested`` before the command is
        sent (intent before effect). The fields first asked with (the engagement, the
        authorization epoch, the control reserve) are kept on the row and carried unchanged
        by every later request and cancellation. ``None`` when the task holds no live, held
        reservation, or its grant is not to be asked for (granted, bound, being cancelled)."""
        row = self._store.live_reservation(task_id)
        if row is None or not row.is_held:
            return None
        if GrantState(row.grant_state) not in (GrantState.NONE, GrantState.REQUESTED):
            return None
        fields = row.document.get("grant")
        if not isinstance(fields, Mapping):
            fields = {
                "engagement_id": engagement_id,
                "authority_epoch": authority_epoch,
                "bytes": self.sizes.control_reserve,
            }
        document = dict(row.document) | {
            "grant": dict(fields),
            "grant_requested_at": format_time(now),
        }
        requested = replace(row, grant_state=GrantState.REQUESTED.value, document=document)
        self._store.update_reservation(requested)
        return grant_reservation(requested)

    def granted(self, reservation_id: str, executor_epoch: str | None, now: datetime) -> bool:
        """The executor granted the reservation: a live row asked for becomes ``granted``.
        Whether the grant is its task's to use; ``False`` for one that arrived after its row
        closed (released or renewed), whose grant stays to be cancelled (``cancelling``)."""
        row = self._store.reservation(reservation_id)
        if row is None or not row.is_live:
            return False
        grant = GrantState(row.grant_state)
        if grant is GrantState.GRANTED:
            return True
        if grant is not GrantState.REQUESTED:
            return False
        document = dict(row.document) | {
            "grant_granted_at": format_time(now),
            "grant_executor_epoch": executor_epoch,
            "grant_refused": None,
        }
        self._store.update_reservation(
            replace(row, grant_state=GrantState.GRANTED.value, document=document)
        )
        return True

    def refused(
        self, reservation_id: str, outbox_free: int | None, needed: int | None, now: datetime
    ) -> None:
        """The executor refused the grant, keeping nothing: the row asked for goes back to
        ``none``, to be asked again. An ``outbox_capacity`` refusal's sizes are kept
        (``grant_refused``), so that it is asked again only once the executor states room."""
        row = self._store.reservation(reservation_id)
        if row is None or GrantState(row.grant_state) is not GrantState.REQUESTED:
            return
        refusal = (
            None
            if needed is None
            else {"outbox_free": outbox_free, "needed": needed, "at": format_time(now)}
        )
        document = dict(row.document) | {"grant_refused": refusal}
        self._store.update_reservation(
            replace(row, grant_state=GrantState.NONE.value, document=document)
        )

    def bound(self, reservation_id: str, now: datetime) -> None:
        """The dispatch's ``open_tools`` bound the grant (section 7.2): the executor keeps it
        until the task's stream is delivered, and it is never cancelled. A row released or
        renewed meanwhile (``cancelling``) is bound all the same: the executor would refuse
        its cancellation."""
        row = self._store.reservation(reservation_id)
        if row is None:
            return
        if GrantState(row.grant_state) not in (GrantState.GRANTED, GrantState.CANCELLING):
            return
        document = dict(row.document) | {"grant_bound_at": format_time(now)}
        self._store.update_reservation(
            replace(row, grant_state=GrantState.BOUND.value, document=document)
        )

    def cancellations(self) -> list[ReservationRow]:
        """The executor grants to cancel (``cancelling``), oldest first."""
        return self._store.reservations_in((GrantState.CANCELLING.value,))

    def note_cancel_command(self, reservation_id: str, command_id: str | None) -> None:
        """Keep the ``cancel_reservation`` command recorded for the grant (``None``: none in
        flight), asked for by its id before another is recorded."""
        row = self._store.reservation(reservation_id)
        if row is None or row.document.get("cancel_command_id") == command_id:
            return
        document = dict(row.document) | {"cancel_command_id": command_id}
        self._store.update_reservation(replace(row, document=document))

    def cancel_answered(self, reservation_id: str, state: GrantState, now: datetime) -> None:
        """The executor answered the cancellation: the grant is ``cancelled``, or ``bound`` when
        a dispatch had bound it (the executor releases it once the stream is delivered). A
        cancelled grant frees its reserve in the outbox, so it wakes the tasks waiting for
        capacity once the transaction commits."""
        row = self._store.reservation(reservation_id)
        if row is None or GrantState(row.grant_state) is not GrantState.CANCELLING:
            return
        document = dict(row.document) | {
            "grant_closed_at": format_time(now),
            "cancel_command_id": None,
        }
        self._store.update_reservation(replace(row, grant_state=state.value, document=document))
        if state is GrantState.CANCELLED:
            self._store.after_commit(self._changed)

    def grant_holders(self, task_id: str) -> tuple[str, ...]:
        """The tasks other than *task_id* whose live reservations hold an executor grant,
        oldest first: what a task deferred for the outbox's capacity waits on."""
        rows = self._store.reservations_in(
            (GrantState.GRANTED.value, GrantState.BOUND.value), live=True
        )
        return tuple(row.task_id for row in rows if row.task_id != task_id)

    # --- the reconciliation after a restart (section 6.6), in the caller's transaction ----

    def unresolved(self) -> list[ReservationRow]:
        """The rows whose executor grant the host has not settled, oldest first: asked for,
        granted, or being cancelled. After any restart each is reconciled by its id before
        anything is dispatched."""
        return self._store.reservations_in(UNRESOLVED)

    def reconciled(
        self, reservation_id: str, state: GrantState, executor_epoch: str, now: datetime
    ) -> None:
        """Settle a live row asked for or granted by the executor's row, read by its id after a
        restart (*state*): ``bound``, a dispatch that opened bound the grant, which stays until
        the task's stream is delivered; ``granted``, the executor holds the grant asked for
        under this authorization epoch; ``none``, the executor holds nothing of it (a request it
        never received, or a restored store), so the reservation is asked for again by its id.
        A row settled meanwhile is left as it is."""
        if state not in (GrantState.BOUND, GrantState.GRANTED, GrantState.NONE):
            raise ValueError(
                f"a reconciliation settles a grant bound, granted or none, not {state}"
            )
        row = self._store.reservation(reservation_id)
        if row is None or GrantState(row.grant_state) not in (
            GrantState.REQUESTED,
            GrantState.GRANTED,
        ):
            return
        document = dict(row.document) | {"grant_reconciled_at": format_time(now)}
        if state is GrantState.BOUND:
            document |= {"grant_bound_at": format_time(now), "grant_executor_epoch": executor_epoch}
        elif state is GrantState.GRANTED:
            document |= {
                "grant_granted_at": row.document.get("grant_granted_at") or format_time(now),
                "grant_executor_epoch": executor_epoch,
                "grant_refused": None,
            }
        else:
            document |= {"grant_executor_epoch": None, "grant_refused": None}
        self._store.update_reservation(replace(row, grant_state=state.value, document=document))

    # --- waking the tasks that wait for capacity ------------------------------------------

    @property
    def version(self) -> int:
        """Counts the releases, hand-backs and grant cancellations committed; read it before a
        check, then :meth:`wait` on it."""
        with self._condition:
            return self._version

    def wait(self, seen: int, timeout: float) -> int:
        """Wait at most *timeout* seconds for a release, a hand-back or a grant cancellation
        committed after :attr:`version` was *seen*; the version then."""
        with self._condition:
            self._condition.wait_for(lambda: self._version != seen, timeout)
            return self._version

    def _changed(self) -> None:
        with self._condition:
            self._version += 1
            self._condition.notify_all()


class StoreMeter:
    """The host store as measured (section 6.6, D20): its files against the physical limit,
    and its volume's free space against the floor.

    The store is measured at each admission check (a task's intake and its capacity step, an
    approved first task's wait before the authority to end A) and after each checkpoint
    attempt (:meth:`checkpoint`, every :data:`CHECKPOINT_SECONDS` on the reports thread); the
    last measurement is kept, with its time, for the host's status (:meth:`summary`). Whether
    the floor is reached is read from the last measurement (:meth:`at_floor`), which each
    event's write consults, so that it costs no measurement of its own.

    *limit* bounds the database's pages in use and its write-ahead log; *floor* is the free
    space the volume keeps for settlement, receipts and lifecycle events."""

    def __init__(self, store: AuthorityStore, *, limit: int, floor: int) -> None:
        self._store = store
        self._limit = limit
        self._floor = floor
        self._lock = threading.Lock()
        self._last: StoreMeasure | None = None
        self._pinned: dict[str, Any] | None = None

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def floor(self) -> int:
        return self._floor

    @property
    def last(self) -> StoreMeasure | None:
        """The last measurement, ``None`` before the first."""
        with self._lock:
            return self._last

    def measure(self) -> StoreMeasure:
        """The store's files and its volume's free space as they are now, kept as the last
        measurement."""
        found = self._store.measure()
        with self._lock:
            self._last = found
        return found

    def refusal(self, found: StoreMeasure) -> str | None:
        """Why the measurement *found* defers admission, as a phrase (the volume below its
        floor, or the files above the limit); ``None`` when it admits."""
        if self._below_floor(found):
            return (
                f"its volume has {found.volume_free_bytes} bytes free, below the floor of "
                f"{self._floor} bytes"
            )
        if found.used > self._limit:
            return f"its files use {found.used} bytes, above the limit of {self._limit} bytes"
        return None

    def admits(self) -> bool:
        """At an admission check: whether the store, measured now, admits a task."""
        return self.refusal(self.measure()) is None

    def at_floor(self) -> bool:
        """Whether the last measurement found the volume below its floor: the host then writes
        only settlement, receipts and lifecycle events."""
        found = self.last
        return found is not None and self._below_floor(found)

    def checkpoint(self) -> StoreMeasure:
        """On the reports thread: one passive checkpoint attempt, which never waits for a
        reader, then a measurement (:meth:`measure`). A checkpoint the store refuses is
        logged, and the store measured all the same."""
        try:
            result = self._store.checkpoint()
        except StorageUnavailableError as exc:
            LOG.warning("the host store could not be checkpointed: %s", exc)
        else:
            if not result.complete:
                LOG.debug(
                    "a checkpoint wrote back %d of the %d frames of the host store's log",
                    result.checkpointed_frames,
                    result.log_frames,
                )
        return self.measure()

    def pinned_due(self, found: StoreMeasure) -> bool:
        """Whether *found*, a checkpoint's measurement, is below the floor in an episode not
        yet reported (``store_reader_pinned``, :meth:`note_pinned`). A measurement above the
        floor ends the episode, so that the next one is reported again."""
        if self._below_floor(found):
            with self._lock:
                return self._pinned is None
        with self._lock:
            ended = self._pinned is not None
            self._pinned = None
        if ended:
            LOG.info("the host store's volume is above its free-space floor again")
        return False

    def note_pinned(self, at: datetime, holders: list[dict[str, Any]]) -> None:
        """The floor's episode, reported at *at* with the processes holding the store's files
        open (*holders*), until a measurement finds the volume above the floor."""
        with self._lock:
            self._pinned = {"since": format_time(at), "holders": [dict(item) for item in holders]}

    def summary(self) -> dict[str, Any]:
        """The host's status of its store (section 6.6): the bounds, the last measurement with
        its time, whether it admits a task, whether the floor is reached, and while it is, the
        processes reported holding the store's files open."""
        with self._lock:
            found = self._last
            pinned = None if self._pinned is None else dict(self._pinned)
        return {
            "limit_bytes": self._limit,
            "free_space_min_bytes": self._floor,
            "measured": None if found is None else found.to_dict(),
            "admits": None if found is None else self.refusal(found) is None,
            "at_floor": found is not None and self._below_floor(found),
            "reader_pinned": pinned,
        }

    def _below_floor(self, found: StoreMeasure) -> bool:
        free = found.volume_free_bytes
        return free is not None and free < self._floor


def release_reservation(
    store: AuthorityStore, task_id: str, now: datetime, cause: str
) -> ReservationRow | None:
    """Release *task_id*'s live reservation in the caller's transaction, as
    :meth:`CapacityLedger.release` does, waking no one: it no longer counts, and a grant the
    executor may hold for it that no dispatch bound is to be cancelled (``cancelling``). A host
    start uses it directly, before any ledger or waiting task exists, when the new epoch
    supersedes a decision whose first task was taken in at event 1
    (:func:`orbital_core.host.authorization_epoch.supersede_unapplied`). ``None`` when the task
    holds no live reservation."""
    row = store.live_reservation(task_id)
    if row is None:
        return None
    grant = GrantState(row.grant_state)
    if grant in (GrantState.REQUESTED, GrantState.GRANTED):
        grant = GrantState.CANCELLING
    document = dict(row.document) | {
        "deferred": None,
        "released_at": format_time(now),
        "released_with": cause,
    }
    released = replace(
        row, is_live=False, is_held=False, grant_state=grant.value, document=document
    )
    store.update_reservation(released)
    return released


def grant_reservation(row: ReservationRow) -> CapacityReservation:
    """The reservation the executor's grant for *row* binds: its id, its task, its dispatch
    attempt and the fields kept when the grant was first asked for. Raises ``ValueError`` for a
    row whose grant was never asked for, or whose kept fields are not a reservation's."""
    fields = row.document.get("grant")
    if not isinstance(fields, Mapping):
        raise ValueError(f"reservation {row.reservation_id}'s grant was never asked for")
    try:
        return CapacityReservation(
            reservation_id=row.reservation_id,
            engagement_id=str(fields["engagement_id"]),
            task_id=row.task_id,
            dispatch_attempt=str(row.document["dispatch_attempt"]),
            authority_epoch=str(fields["authority_epoch"]),
            size=fields["bytes"],
        )
    except KeyError as exc:
        raise ValueError(f"reservation {row.reservation_id} keeps no {exc}") from None


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
