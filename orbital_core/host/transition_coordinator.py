"""The host's coordination of a transition after its event 1 (R1a section 8.4; D27, D31, D33).

The session authority records event 1 (``decision_verified``) when it applies your decision.
From there one driver thread per open transition X carries it, never holding the host's lock
while it waits on another component:

1. It waits until A is quiescent: the slot free, no hold, no dispatched task, and the
   launcher showing no turn of A running. A task taken in meanwhile waits at its commitment;
   a new one is refused ``server_busy``, reason ``transition_pending``. X closes if its
   approval expires or its cutoff comes within the launcher's freeze margin first.
2. Event 2a, under the lock and in one transaction: section 6.6's rechecks in their order,
   then the authority to end A bound to X (``drain_authorized``, a fresh drain id), A's drain
   hold (``drain_pending``) and the slot reserved for X. A failed recheck closes X and changes
   nothing else. With no source (the first selection) X reaches ``source_ended`` at once.
3. The drain: ``drain_session`` to the launcher. Only its record releases the hold: the drain
   applied with A's exits confirmed on both sides (X ``source_ended``), or its final record
   that the drain never applied (``stale_fence``, ``drain_revoked``), after which X waits for a
   fresh authority. An exit that cannot be confirmed opens ``leftover_running``; B never
   starts.
4. Event 2b, after its rechecks: B's first task recorded with the signed cutoff as its
   ``deadline_at`` and dispatched through the session authority's stages (``open_tools``,
   ``open_dispatch``, ``start``), the launcher's record followed.
5. Event 3: on the launcher's admission record bound to X, one transaction commits the
   selection's next revision, X (``admitted``, ``committed``) and the request (``applied``).
   Otherwise X closes by the evidence, or waits in ``activation_uncertain`` when the delivery
   is unknown: nothing committed, nothing replayed.

An abort (D27) is ordered against 2a and 2b by the lock; once B's dispatch is open it goes to
the launcher. At a host start every transition past event 1 and every open drain hold is
carried again from the launcher's record before the servers take anything (section 6.6's four
cases): an authority of the previous epoch is superseded and its drain revoked by id unless it
applied, and a dispatch is followed by evidence, never replayed.
"""

from __future__ import annotations

import logging
import math
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, TypeGuard

from orbital_core.bridges.models.claude_session import ClaudeSession, SessionOrigin
from orbital_core.bridges.models.decision_context import DecisionContext, HistoryHead
from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_grant import DispatchGrant, LaunchMode
from orbital_core.bridges.models.dispatch_state import DispatchState
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.executor_command import ExecutorCommandKind
from orbital_core.bridges.models.hold_kind import HoldKind
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    LauncherCommandKind,
    ReceiptState,
)
from orbital_core.bridges.models.operator_decision import FirstTask, OperatorDecision
from orbital_core.bridges.models.recovery_hold import RecoveryHold
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.selection_transition import (
    SelectionTransition,
    SourceProcess,
    TargetProcess,
)
from orbital_core.bridges.models.session_request import SessionRequest
from orbital_core.bridges.models.session_state import SessionState
from orbital_core.bridges.models.task_record import (
    DeferralReason,
    TaskDeferral,
    TaskOrigin,
    TaskRecord,
    TerminationState,
)
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.utils import (
    canonical_json,
    encode_text,
    format_time,
    new_id,
    sha256_hex,
)
from orbital_core.bridges.utils import encode_base64
from orbital_core.host.authority_store import (
    AuthorityStore,
    DrainRow,
    SelectionRow,
    StorageUnavailableError,
)
from orbital_core.host.authorization_epoch import AuthorizationEpoch, return_to_pending
from orbital_core.host.executor_link import ExecutorLink
from orbital_core.host.launcher_link import (
    LauncherLink,
    grant_skill_fields,
    intake_worker_skill,
)
from orbital_core.host.report_capacity import (
    GRANT_POLL_SECONDS,
    CapacityLedger,
    GrantState,
    GrantStep,
)
from orbital_core.host.utils import (
    COMMAND_BUDGET_SECONDS,
    DISPATCH_POLL_SECONDS,
    TOKEN_BYTES,
    AuthorityError,
    DispatchRun,
    HeldError,
    LinkError,
    LinkRefusedError,
    LiveTokens,
    StoppingError,
    token_digest,
)

LOG = logging.getLogger("orbital.host.transitions")

# m while the launcher's hello has not named its freeze margin (the launcher's default).
DEFAULT_FREEZE_MARGIN = timedelta(seconds=1)
# The exec service's dispatches read for A's worker side: its live ones first, then the most
# recently changed (its listing's maximum).
EXECUTOR_DISPATCHES = 200
# The launcher's record of a drain or an abort it never received.
NOT_RECEIVED = "not_received"
# The launcher's final records that a drain never applied (D33 (b)), and a refused one.
NOT_APPLIED_STATES = frozenset({"not_applied", "revoked", "refused"})
# The launch side's exits an applied drain may record, and A's process they leave X with.
LAUNCH_EXITS = {
    "none_live": SourceProcess.NONE_LIVE,
    "exit_confirmed": SourceProcess.EXIT_CONFIRMED,
}
# The closure of X when a component refused B's dispatch for this reason (section 8.4 step 4);
# every other refusal closes it ``failed``.
REFUSAL_CLOSURES = {
    "cutoff_passed": TransitionClosure.CUTOFF_PASSED,
    "release_gate_unqualified": TransitionClosure.RELEASE_GATE_UNQUALIFIED,
    "session_unavailable": TransitionClosure.SESSION_UNAVAILABLE,
    "history_mismatch": TransitionClosure.HISTORY_MISMATCH,
    "epoch_superseded": TransitionClosure.SUPERSEDED,
}
# The state of the request a closed transition answered (section 6.3); every other closure
# but ``superseded`` (the request returns to ``pending``) leaves it ``failed``.
REQUEST_STATES = {
    TransitionClosure.CANCELLED: RequestState.CANCELLED,
    TransitionClosure.ABORTED: RequestState.CANCELLED,
    TransitionClosure.EXPIRED: RequestState.EXPIRED,
    TransitionClosure.CUTOFF_PASSED: RequestState.CUTOFF_PASSED,
    TransitionClosure.STALE: RequestState.STALE,
    TransitionClosure.UNKNOWN: RequestState.UNKNOWN,
}


@dataclass(frozen=True, slots=True)
class LauncherFacts:
    """The launcher's answers for a recheck, read before the host's lock is taken: its context
    answer for the target (with the target's session, for an existing one), A's live process
    (its incarnation and writer generation) if one runs, or the code it refused the target
    with."""

    context: Mapping[str, Any] | None
    source_process: Mapping[str, Any] | None = None
    refused: str | None = None


class TransitionCoordinator:
    """The state machine of a transition after its event 1 (section 8.4), part of the session
    authority: the driver, the authority to end A and its drain hold, B's dispatch and its
    commit, the abort, the cancellation of a waiting transition and the reconciliation at a
    host start. It shares the authority's store, lock, links, slot and dispatcher stages.
    """

    _store: AuthorityStore
    _epoch: AuthorizationEpoch
    _launcher: LauncherLink
    _executor: ExecutorLink
    _lock: threading.RLock
    _now: Callable[[], datetime]
    _slot: str | None
    # R2 (section 6.7): the token digests of the dispatch carried last, for the credential
    # guard; every run made here is noted in it.
    _live_tokens: LiveTokens
    _dispatch_lock: threading.Lock
    _dispatchers: dict[str, threading.Thread]
    _closing: threading.Event
    # R2 (section 6.6): the capacity ledger, where X's first task holds its reservation.
    _capacity: CapacityLedger
    # Called with X and no lock held right before 2a's transaction (fixtures: IT-13c (a)).
    before_authority: Callable[[SelectionTransition], None]

    if TYPE_CHECKING:

        def _deliver(
            self,
            send: Callable[[], tuple[Any, CommandReceipt | None]],
            resend: Callable[[Any], CommandReceipt | None],
            status: Callable[[str], CommandReceipt | None],
            budget_seconds: float,
        ) -> CommandReceipt | None: ...

        def _announce(self, run: DispatchRun) -> bool: ...

        def _open(self, run: DispatchRun) -> bool: ...

        def _start(self, run: DispatchRun) -> bool: ...

        def _follow(self, run: DispatchRun) -> dict[str, Any] | None: ...

        def _never_started(self, run: DispatchRun) -> dict[str, Any] | None: ...

        def _settle(self, run: DispatchRun, outcome: dict[str, Any] | None) -> None: ...

        def _close_both(self, run: DispatchRun, *, launcher_too: bool = True) -> None: ...

        def _await_termination(self, run: DispatchRun) -> None: ...

        def _check_closing(self) -> None: ...

        def _sleep(self, seconds: float) -> None: ...

        def _open_holds(self, engagement_id: str) -> list[RecoveryHold]: ...

        def _recorded_decision(self, decision_id: str | None) -> OperatorDecision | None: ...

        def _close_transition(
            self,
            transition: SelectionTransition,
            closure: TransitionClosure,
            now: datetime,
            reason: str,
            *,
            retire_target: bool = True,
            **changes: Any,
        ) -> SelectionTransition: ...

        def _close_request(
            self,
            request: SessionRequest,
            state: RequestState,
            now: datetime,
            reason: str,
            *,
            closure: TransitionClosure = TransitionClosure.CANCELLED,
            **changes: Any,
        ) -> SessionRequest: ...

        def _close_before_dispatch(
            self, task: TaskRecord, code: ErrorCode, message: str, now: datetime
        ) -> TaskRecord: ...

        def _obtain_grant(
            self, task_id: str, engagement_id: str
        ) -> tuple[GrantStep, str | None]: ...

        def reconcile_grants(self) -> bool: ...

        def _grants_reconciled(self) -> bool: ...

        def _store_admits(self) -> bool: ...

        def open_hold(
            self,
            kind: HoldKind,
            detail: str,
            *,
            engagement_id: str | None = None,
            task_id: str | None = None,
            transition_id: str | None = None,
            session_id: str | None = None,
        ) -> RecoveryHold: ...

    # --- drivers -------------------------------------------------------------------------

    def drive_transitions(self) -> None:
        """Carry every open transition, and every drain whose transition closed before its
        evidence arrived, on a driver thread of its own (one per transition). A transition in
        ``activation_uncertain`` waits for its resolution instead."""
        for transition in self._store.open_transitions():
            if transition.event is not TransitionEvent.UNCERTAIN:
                self._begin_transition(transition.transition_id)
        for hold in self._store.open_holds():
            if hold.kind is HoldKind.DRAIN_PENDING and hold.transition_id is not None:
                self._begin_transition(hold.transition_id)

    def resume_transitions(self) -> None:
        """Section 6.6 at a host start, after the links' first hello and lease and before the
        servers take anything: a task taken in whose dispatch never opened closes
        ``not_started`` (``host_restarted``); every transition past event 1 and every open
        drain hold is then carried again from the launcher's record (the four cases)."""
        now = self._now()
        with self._lock:
            engagement = self._store.open_engagement()
            waiting = (
                [] if engagement is None else self._store.tasks_waiting(engagement.engagement_id)
            )
            if waiting:
                with self._store.transaction():
                    for task in waiting:
                        self._close_before_dispatch(
                            task,
                            ErrorCode.NOT_STARTED,
                            "The host service restarted before the task's dispatch was opened "
                            "(host_restarted); nothing was started.",
                            now,
                        )
        self.drive_transitions()

    def _begin_transition(self, transition_id: str) -> None:
        with self._dispatch_lock:
            if self._closing.is_set() or transition_id in self._dispatchers:
                return
            thread = threading.Thread(
                target=self._drive,
                args=(transition_id,),
                name=f"orbital-host-transition-{transition_id[:8]}",
                daemon=True,
            )
            self._dispatchers[transition_id] = thread
        thread.start()

    def _drive(self, transition_id: str) -> None:
        try:
            self._carry_transition(transition_id)
        except StoppingError:
            LOG.info("transitions stopped; transition %s stays as recorded", transition_id)
        except HeldError:
            LOG.warning("transition %s is held; it waits for reconciliation", transition_id)
        except StorageUnavailableError as exc:
            LOG.warning("the store failed while transition %s was carried: %s", transition_id, exc)
        except Exception:
            LOG.exception("transition %s failed", transition_id)
        finally:
            with self._dispatch_lock:
                self._dispatchers.pop(transition_id, None)

    def _carry_transition(self, transition_id: str) -> None:
        while True:
            self._check_closing()
            transition = self._store.transition(transition_id)
            if transition is None:
                return
            hold = self._drain_hold_of(transition_id)
            if hold is not None:
                if not self._follow_drain(hold):
                    return  # an exit could not be confirmed: the drain hold stays
                continue
            if not transition.is_open or transition.event is TransitionEvent.UNCERTAIN:
                return
            if self._previous_epoch(transition):
                self._reconcile_previous(transition)
                return
            if is_waiting(transition):
                self._await_authority(transition_id)
            elif _at_dispatch(transition):
                self._activate(transition_id)
            else:
                return  # B's dispatch was carried here, or waits for its reconciliation

    # --- event 2a: the authority to end A ----------------------------------------------------

    def _await_authority(self, transition_id: str) -> None:
        """Wait for A's quiescence, then record the authority (2a), or close X when its
        approval expires or its cutoff comes within m first. R2 (section 6.6): X also waits
        for its first task's reservation, which an approved first task's admission holds
        before 2a, its signed cutoff running, for the store as measured to admit it (D20),
        and, when its dispatch reports, for the executor's grant of it (section 7.2), asked for
        outside the lock."""
        while True:
            self._check_closing()
            with self._lock:
                transition = self._store.transition(transition_id)
                if transition is None or not is_waiting(transition):
                    return
                decision = self._decision_of(transition)
                now = self._now()
                ended = self._waiting_ended(decision, now)
                if ended is not None:
                    with self._store.transaction():
                        self._close_open(transition, ended[0], now, ended[1])
                    return
                quiet = self._host_quiescent(transition)
                held = self._first_capacity(transition, now)
                granted = held and self._first_granted(transition)
            if held and not granted:
                granted = self._first_grant(transition_id, at_dispatch=False)
            if quiet and granted:
                facts = self._launcher_facts(transition, source=True)
                if facts is not None:
                    self.before_authority(transition)
                    if self._authorize(transition_id, facts):
                        return
            self._sleep(DISPATCH_POLL_SECONDS)

    def _authorize(self, transition_id: str, facts: LauncherFacts) -> bool:
        """2a's transaction, under the lock: ``True`` once X holds the authority or closed,
        ``False`` when A stopped being quiescent meanwhile, or X's first task no longer holds
        its reservation or the executor's grant of it (the driver waits again)."""
        with self._lock:
            transition = self._store.transition(transition_id)
            if transition is None or not is_waiting(transition):
                return True
            if not self._host_quiescent(transition):
                return False
            decision = self._decision_of(transition)
            now = self._now()
            if not self._first_capacity(transition, now) or not self._first_granted(transition):
                return False
            problem = self._authority_problem(transition, decision, facts, now)
            with self._store.transaction():
                if problem is not None:
                    self._close_open(transition, problem[0], now, problem[1])
                    return True
                self._record_authority(transition, facts, now)
            self._slot = transition.first_task_id
            return True

    def _waiting_ended(
        self, decision: OperatorDecision, now: datetime
    ) -> tuple[TransitionClosure, str] | None:
        """The first rechecks after X's own (section 6.6): the epoch, the cutoff more than m
        ahead and the approval's expiry. The cutoff is named first when both have passed, as
        the request's own closure does (UT-CUTOFF: at and after the cutoff the task never
        starts, ``cutoff_passed``, though an approval by default expires at it)."""
        if decision.authorization_epoch != self._epoch.value:
            return TransitionClosure.SUPERSEDED, "epoch_superseded"
        first = _first_task(decision)
        if first.execution_cutoff_at - now <= self._freeze_margin():
            return TransitionClosure.CUTOFF_PASSED, "cutoff_passed"
        if now >= decision.approval_expires_at:
            return TransitionClosure.EXPIRED, "approval_expired"
        return None

    def _authority_problem(
        self,
        transition: SelectionTransition,
        decision: OperatorDecision,
        facts: LauncherFacts,
        now: datetime,
    ) -> tuple[TransitionClosure, str] | None:
        """Section 6.6's rechecks before 2a, in their order, after X's own: the epoch, the
        approval's expiry, the cutoff, the selection, the CLI mode, the target, the first
        task id, the brief and the context."""
        ended = self._waiting_ended(decision, now)
        if ended is not None:
            return ended
        selection = self._store.current_selection(transition.engagement_id)
        current = (None, 0) if selection is None else (selection.session_id, selection.revision)
        if current != (transition.from_session_id, transition.from_revision):
            return TransitionClosure.STALE, "selection_changed"
        if not self._launcher.qualified():
            return TransitionClosure.RELEASE_GATE_UNQUALIFIED, "release_gate_unqualified"
        target = self._target_problem(transition, decision, facts)
        if target is not None:
            return target
        if self._store.task(transition.first_task_id) is not None:
            return TransitionClosure.STALE, "first_task_used"
        request = (
            None if transition.request_id is None else self._store.request(transition.request_id)
        )
        if (
            decision.brief is None
            or not decision.brief_digest_matches
            or (request is not None and request.brief_sha256 != decision.brief_sha256)
        ):
            return TransitionClosure.STALE, "brief_changed"
        signed = decision.context
        if signed is None or facts.context is None:
            return TransitionClosure.STALE, "context_unavailable"
        changed = context_change(signed, facts.context)
        if changed is not None:
            return TransitionClosure.STALE, f"context_changed:{changed}"
        return None

    def _target_problem(
        self, transition: SelectionTransition, decision: OperatorDecision, facts: LauncherFacts
    ) -> tuple[TransitionClosure, str] | None:
        """The target as signed: a fresh id still reserved for X; an existing session whose
        transcript is present, held by no live process, and whose history is the signed
        one."""
        if facts.refused is not None:
            return TransitionClosure.SESSION_UNAVAILABLE, facts.refused
        if transition.fresh:
            reserved = self._store.session(transition.to_session_id)
            if (
                reserved is None
                or reserved.engagement_id != transition.engagement_id
                or reserved.state is not SessionState.RESERVED
            ):
                return TransitionClosure.SESSION_UNAVAILABLE, "target_not_reserved"
            return None
        session = None if facts.context is None else facts.context.get("session")
        if not isinstance(session, Mapping) or session.get("present") is not True:
            return TransitionClosure.SESSION_UNAVAILABLE, "transcript_missing"
        if session.get("process") is not None:
            return TransitionClosure.SESSION_UNAVAILABLE, "target_held"
        signed = None if decision.context is None else decision.context.history
        try:
            head = HistoryHead.from_dict(session.get("history"))
        except ValueError:
            return TransitionClosure.HISTORY_MISMATCH, "history_unreadable"
        if signed is None or (head.sha256, head.through) != (signed.sha256, signed.through):
            return TransitionClosure.HISTORY_MISMATCH, "history_mismatch"
        return None

    def _record_authority(
        self, transition: SelectionTransition, facts: LauncherFacts, now: datetime
    ) -> None:
        """2a's records, in the caller's transaction: X at ``drain_authorized``; with a
        source, a fresh drain bound to X and to A's incarnation where live, and A's drain
        hold; with none, ``source_ended`` at once."""
        epoch = self._epoch.value
        source = transition.from_session_id
        if source is None:
            authorized = transition.advanced(TransitionEvent.DRAIN_AUTHORIZED, now)
            self._store.update_transition(authorized, {"drain_id": None, "source": None})
            ended = authorized.advanced(
                TransitionEvent.SOURCE_ENDED, now, source_process=SourceProcess.NONE_LIVE
            )
            self._store.update_transition(ended, {"evidence": "no_source"})
            self._store.record(
                "transition_authorized",
                now,
                epoch=epoch,
                subject=transition.transition_id,
                detail={"drain_id": None, "source": None},
            )
            return
        process = facts.source_process
        incarnation = None if process is None else process.get("incarnation")
        writer = None if process is None else process.get("writer_generation")
        drain_id = new_id()
        authorized = transition.advanced(TransitionEvent.DRAIN_AUTHORIZED, now, drain_id=drain_id)
        self._store.update_transition(
            authorized,
            {"drain_id": drain_id, "incarnation": incarnation, "writer_generation": writer},
        )
        self._store.put_drain(
            DrainRow(
                drain_id=drain_id,
                transition_id=transition.transition_id,
                session_id=source,
                state="authorized",
                created_at=now,
                updated_at=now,
                document={
                    "engagement_id": transition.engagement_id,
                    "authorization_epoch": epoch,
                    "incarnation": incarnation,
                    "writer_generation": writer,
                },
            )
        )
        hold = RecoveryHold(
            hold_id=new_id(),
            kind=HoldKind.DRAIN_PENDING,
            opened_at=now,
            detail=f"session {source} is being ended for transition {transition.transition_id}",
            engagement_id=transition.engagement_id,
            transition_id=transition.transition_id,
            drain_id=drain_id,
            session_id=source,
        )
        self._store.put_hold(hold)
        self._store.record(
            "hold_opened",
            now,
            epoch=epoch,
            subject=hold.hold_id,
            detail={"kind": hold.kind.value, "engagement_id": transition.engagement_id},
        )
        self._store.record(
            "transition_authorized",
            now,
            epoch=epoch,
            subject=transition.transition_id,
            detail={"drain_id": drain_id, "source": source, "incarnation": incarnation},
        )

    def _host_quiescent(self, transition: SelectionTransition) -> bool:
        """The host's part of A's quiescence: the slot free, no hold, no dispatched task."""
        eid = transition.engagement_id
        if self._slot is not None or self._open_holds(eid):
            return False
        return not any(task.dispatch_state.is_dispatched for task in self._store.open_tasks(eid))

    def _first_capacity(
        self, transition: SelectionTransition, now: datetime, *, measured: bool = True
    ) -> bool:
        """Under the lock, R2 section 6.6: whether X's first task holds its host reservation
        and, *measured*, whether the store as measured now admits it (D20). Your decision took
        the task in (event 1), recording its reservation, and its activation is admitted as a
        delegation is: X waits before the authority to end A (2a) until the reservation is
        held and the store admits it, its signed cutoff running, and 2a and 2b check it again;
        2b counts only the reservation, since A is being ended by then. The reservation is
        taken here, in a transaction of its own, once the check passes; until then, and while
        the store does not admit the task (``store_physical``), the deferral is noted on the
        reservation, and in the timeline whenever its reason changes. A held reservation passes
        even while an ``outbox_capacity`` deferral is noted: that one is the executor grant's
        to end (:meth:`_first_grant`)."""
        task_id = transition.first_task_id
        row = self._capacity.reservation(task_id)
        noted = None if row is None else self._capacity.deferral(task_id)
        if (
            row is None
            or not row.is_held
            or (noted is not None and noted.reason is DeferralReason.REPORT_CAPACITY)
        ):
            with self._store.transaction():
                if row is None:
                    # X was decided before the ledger kept reservations.
                    self._capacity.open(task_id, transition.engagement_id, now, held=False)
                check = self._capacity.hold(task_id, now)
                if check is not None and not check.fits:
                    self._first_deferred(
                        transition, DeferralReason.REPORT_CAPACITY, check.holders, now
                    )
                    return False
                if measured and not self._store_admits():
                    self._first_deferred(transition, DeferralReason.STORE_PHYSICAL, (), now)
                    return False
                self._capacity.mark(task_id, None)
                return True
        if not measured or self._store_admits():
            if noted is not None and noted.reason is DeferralReason.STORE_PHYSICAL:
                with self._store.transaction():
                    self._capacity.mark(task_id, None)
            return True
        with self._store.transaction():
            self._first_deferred(transition, DeferralReason.STORE_PHYSICAL, (), now)
        return False

    def _first_deferred(
        self,
        transition: SelectionTransition,
        reason: DeferralReason,
        waiting_on: tuple[str, ...],
        now: datetime,
    ) -> None:
        """In the caller's transaction, note X's first task deferred for capacity (*reason*),
        waiting on the tasks *waiting_on*, on its reservation, since its record does not exist
        yet: ``since`` kept from when the deferral began, and the timeline's
        ``transition_deferred`` whenever its reason changes."""
        task_id = transition.first_task_id
        noted = self._capacity.deferral(task_id)
        deferral = TaskDeferral(reason, waiting_on, now if noted is None else noted.since)
        self._capacity.mark(task_id, deferral)
        if noted is None or noted.reason is not deferral.reason:
            self._store.record(
                "transition_deferred",
                now,
                epoch=self._epoch.value,
                subject=transition.transition_id,
                detail={
                    "first_task_id": task_id,
                    "waiting_for": deferral.reason.value,
                    "waiting_on": list(deferral.waiting_on),
                },
            )

    def _first_granted(self, transition: SelectionTransition) -> bool:
        """Under the lock, R2 section 7.2: whether X's first task holds the executor's grant
        for its reservation, which its dispatch needs when it reports: whenever the launcher
        reports a worker skill, since B's first task reports at its default. After a restart,
        reporting or not, not before the executor's grants are reconciled by their ids (R2
        section 6.6): nothing is dispatched until then."""
        if not self._grants_reconciled():
            return False
        if self._launcher.worker_skill is None:
            return True
        row = self._capacity.reservation(transition.first_task_id)
        return row is not None and GrantState(row.grant_state) is GrantState.GRANTED

    def _first_grant(self, transition_id: str, *, at_dispatch: bool) -> bool:
        """Outside the lock, R2 sections 6.6 and 7.2: ask the executor's grant for X's first
        task's held reservation, as a delegation's is asked for (:meth:`_obtain_grant`), while
        X waits for 2a or, *at_dispatch*, for 2b's record. Whether it is granted. An outbox
        without room notes the first task deferred (``outbox_capacity``) on its reservation,
        its signed cutoff running, and waits until the ledger changes or
        :data:`GRANT_POLL_SECONDS` pass. A grant that cannot be had closes X ``failed`` with
        the executor's reason. After a restart the executor's grants are reconciled first
        (:meth:`reconcile_grants`); a first task that needs no grant then counts as granted."""
        seen = self._capacity.version
        if not self.reconcile_grants():
            return False  # the caller waits before asking again
        with self._lock:
            transition = self._store.transition(transition_id)
            if not _grant_awaited(transition, at_dispatch=at_dispatch):
                return False
            if self._first_granted(transition):
                return True  # granted already, or none needed
            task_id = transition.first_task_id
            engagement_id = transition.engagement_id
        step, reason = self._obtain_grant(task_id, engagement_id)
        if step is GrantStep.RETRY:
            return False
        with self._lock:
            transition = self._store.transition(transition_id)
            if not _grant_awaited(transition, at_dispatch=at_dispatch):
                return False
            now = self._now()
            with self._store.transaction():
                if step is GrantStep.GRANTED:
                    self._capacity.mark(task_id, None)
                    return True
                if step is GrantStep.FAILED:
                    LOG.warning(
                        "transition %s: the executor did not grant its first task's report "
                        "capacity reservation (%s)",
                        transition_id,
                        reason,
                    )
                    changes = {"delivery": DeliveryOutcome.NOT_RELEASED} if at_dispatch else {}
                    closing = reason or GrantStep.FAILED.value
                    self._close_open(transition, TransitionClosure.FAILED, now, closing, **changes)
                    return False
                holders = self._capacity.grant_holders(task_id)
                self._first_deferred(transition, DeferralReason.OUTBOX_CAPACITY, holders, now)
        self._capacity.wait(seen, GRANT_POLL_SECONDS)
        return False

    def _attempt(self, task_id: str) -> tuple[str, str | None]:
        """Under the lock, R2 section 7.2: the dispatch id for *task_id*'s dispatch, its live
        reservation's dispatch attempt, to which the executor's grant is bound, and the
        reservation's id; a new id and none for a task without a live reservation (taken in
        before the ledger kept reservations)."""
        row = self._capacity.reservation(task_id)
        attempt = None if row is None else row.document.get("dispatch_attempt")
        if row is None or not isinstance(attempt, str):
            return new_id(), None
        return attempt, row.reservation_id

    def _launcher_facts(
        self, transition: SelectionTransition, *, source: bool
    ) -> LauncherFacts | None:
        """The launcher's answers for a recheck, outside the lock; ``None`` while it cannot be
        read or (with *source*) while it shows a turn of A running."""
        launcher = self._launcher
        if not launcher.up or not self._leased():
            return None
        process: Mapping[str, Any] | None = None
        try:
            if source and transition.from_session_id is not None:
                process = session_process(launcher.context(transition.from_session_id))
                if process is not None and process.get("turn_running") is True:
                    return None
            target = None if transition.fresh else transition.to_session_id
            try:
                context = launcher.context(target)
            except LinkRefusedError as exc:
                return LauncherFacts(None, process, exc.code or "session_unavailable")
        except LinkError:
            return None
        return LauncherFacts(context, process)

    def _leased(self) -> bool:
        """The launcher holds this epoch's lease (section 6.6). Until it does, it may still
        hold an earlier host's lease, under which a late command of that epoch (a copy of its
        drain) would pass its epoch check: nothing is sent, read or released from it before."""
        return self._launcher.leased_epoch == self._epoch.value

    # --- A's drain (D33) -----------------------------------------------------------------

    def _drain_hold_of(self, transition_id: str) -> RecoveryHold | None:
        for hold in self._store.open_holds():
            if hold.kind is HoldKind.DRAIN_PENDING and hold.transition_id == transition_id:
                return hold
        return None

    def _follow_drain(self, hold: RecoveryHold) -> bool:
        """Carry A's drain to its evidence: ``True`` once its hold was released, ``False``
        when it applied but an exit could not be confirmed (``leftover_running``; the hold
        stays and B never starts). A drain of an earlier epoch is never sent again: X is
        superseded and, unless the launcher shows the drain applied, it is revoked by its id
        (section 6.6, case 1); an answer that it is applying is followed to its outcome."""
        drain_id = hold.drain_id
        transition_id = hold.transition_id
        row = None if drain_id is None else self._store.drain(drain_id)
        if drain_id is None or transition_id is None or row is None:
            raise StorageUnavailableError(f"the drain of hold {hold.hold_id} is missing")
        current = row.document.get("authorization_epoch") == self._epoch.value
        if not current:
            self._supersede_authority(transition_id)
        sent_at: float | None = None
        while True:
            self._check_closing()
            if not self._leased():
                self._sleep(DISPATCH_POLL_SECONDS)
                continue  # nothing is sent, read or released before this epoch's lease
            record = self._drain_record(transition_id, drain_id)
            state = None if record is None else record.get("state")
            if record is not None and state == "applied":
                return self._drain_applied(hold, row, record)
            if record is not None and state in NOT_APPLIED_STATES:
                self._release_drain(hold, record, None)
                return True
            due = sent_at is None or time.monotonic() - sent_at > COMMAND_BUDGET_SECONDS
            if record is not None and (
                (state == NOT_RECEIVED and due) or (not current and sent_at is None)
            ):
                sent_at = time.monotonic()
                receipt = self._send_drain(row, revoke=not current)
                if receipt is not None and receipt.state.is_final:
                    continue  # its record says what happened
            self._sleep(DISPATCH_POLL_SECONDS)

    def _send_drain(self, row: DrainRow, *, revoke: bool) -> CommandReceipt | None:
        """``drain_session`` for a drain of this epoch, ``revoke_drain`` for an earlier
        one's; a copy is answered from the launcher's record by the drain id. A revocation's
        answer is the drain's state when it arrived (``revoked``, or ``applying`` and so on),
        which its receipt keeps, so it is taken as given and the drain's record followed."""
        launcher = self._launcher
        document = row.document
        kind = LauncherCommandKind.REVOKE_DRAIN if revoke else LauncherCommandKind.DRAIN_SESSION
        payload: dict[str, Any] = {"drain_id": row.drain_id, "transition_id": row.transition_id}
        if not revoke:
            payload |= {
                "session_id": row.session_id,
                "incarnation": document.get("incarnation"),
                "writer_generation": document.get("writer_generation"),
                "authorization_epoch": document.get("authorization_epoch"),
            }
        now = self._now()
        with self._lock, self._store.transaction():
            sent = dict(document)
            sent["revoke_sent_at" if revoke else "sent_at"] = format_time(now)
            self._store.put_drain(
                replace(row, state="revoking" if revoke else "sent", updated_at=now, document=sent)
            )
        return self._deliver(
            lambda: launcher.send(kind, payload),
            launcher.resend,
            launcher.command_status,
            0.0 if revoke else COMMAND_BUDGET_SECONDS,
        )

    def _drain_record(self, transition_id: str, drain_id: str) -> dict[str, Any] | None:
        """The launcher's record of one drain (``GET /l1/transitions/<id>``), ``state``
        ``not_received`` when it has none; ``None`` while it cannot be read."""
        try:
            found = self._launcher.transition(transition_id)
        except LinkError:
            return None
        document = found.get("document")
        drains = document.get("drains") if isinstance(document, Mapping) else None
        record = drains.get(drain_id) if isinstance(drains, Mapping) else None
        return dict(record) if isinstance(record, Mapping) else {"state": NOT_RECEIVED}

    def _drain_applied(self, hold: RecoveryHold, row: DrainRow, record: dict[str, Any]) -> bool:
        """The drain applied: its hold is released once both of A's exits are confirmed, the
        launch side's by the launcher's record and the worker side's by the exec service's."""
        launch_exit = record.get("launch_exit")
        source = LAUNCH_EXITS.get(launch_exit) if isinstance(launch_exit, str) else None
        if source is None:
            self._leftover(hold, "the launcher could not confirm that A's process ended")
            return False
        while True:
            self._check_closing()
            worker = self._worker_side_ended(row.session_id)
            if worker is True:
                break
            if worker is False:
                self._leftover(hold, "the exec service could not confirm that A's tools ended")
                return False
            self._sleep(DISPATCH_POLL_SECONDS)
        self._release_drain(hold, record, source)
        return True

    def _worker_side_ended(self, session_id: str) -> bool | None:
        """Whether the exec service's record shows every tool tree of *session_id* ended
        (``True``), one it could not confirm ended (``False``), or one still ending or no
        answer (``None``)."""
        try:
            answer = self._executor.state(limit=0, dispatches=EXECUTOR_DISPATCHES)
        except LinkError:
            return None
        for found in answer.get("dispatches") or []:
            if not isinstance(found, Mapping) or found.get("session_id") != session_id:
                continue
            termination = found.get("termination")
            ended = termination.get("state") if isinstance(termination, Mapping) else None
            if ended == "verified":
                continue
            if found.get("state") in {"leftover_running", "lost"} and ended == "unverified":
                return False
            return None
        return True

    def _leftover(self, hold: RecoveryHold, detail: str) -> None:
        """An exit of A that cannot be confirmed: ``leftover_running`` (once), A's process
        ``exit_unknown`` on X; the drain hold stays and B never starts."""
        now = self._now()
        with self._lock:
            for other in self._store.open_holds():
                if (
                    other.kind is HoldKind.LEFTOVER_RUNNING
                    and other.transition_id == hold.transition_id
                ):
                    return
            transition = (
                None if hold.transition_id is None else self._store.transition(hold.transition_id)
            )
            if transition is not None and transition.is_open:
                unknown = transition.advanced(
                    transition.event, now, source_process=SourceProcess.EXIT_UNKNOWN
                )
                with self._store.transaction():
                    self._store.update_transition(unknown, {"evidence": "exit_unknown"})
            self.open_hold(
                HoldKind.LEFTOVER_RUNNING,
                detail,
                engagement_id=hold.engagement_id,
                transition_id=hold.transition_id,
                session_id=hold.session_id,
            )

    def _release_drain(
        self, hold: RecoveryHold, record: Mapping[str, Any], source: SourceProcess | None
    ) -> None:
        """Release A's drain hold on its evidence, in one transaction: the drain applied with
        both exits confirmed (*source*: A's process as the launcher recorded it), or the
        launcher's final record that it never applied (*source* ``None``)."""
        now = self._now()
        evidence = (
            "drain_applied"
            if source is not None
            else str(record.get("reason") or record.get("state") or "not_applied")
        )
        with self._lock:
            found = self._store.hold(hold.hold_id)
            if found is None or not found.is_open:
                return
            row = None if hold.drain_id is None else self._store.drain(hold.drain_id)
            transition = (
                None if hold.transition_id is None else self._store.transition(hold.transition_id)
            )
            with self._store.transaction():
                self._store.put_hold(
                    found.released(
                        now,
                        "drain_applied" if source is not None else "drain_not_applied",
                        evidence=evidence,
                    )
                )
                if row is not None:
                    self._store.put_drain(
                        replace(
                            row,
                            state="released",
                            updated_at=now,
                            document={
                                **row.document,
                                "outcome": dict(record),
                                "evidence": evidence,
                                "released_at": format_time(now),
                            },
                        )
                    )
                self._store.record(
                    "hold_released",
                    now,
                    epoch=self._epoch.value,
                    subject=hold.hold_id,
                    detail={
                        "kind": hold.kind.value,
                        "drain_id": hold.drain_id,
                        "evidence": evidence,
                    },
                )
                if transition is not None:
                    self._after_drain(transition, hold, record, source, now)

    def _after_drain(
        self,
        transition: SelectionTransition,
        hold: RecoveryHold,
        record: Mapping[str, Any],
        source: SourceProcess | None,
        now: datetime,
    ) -> None:
        """X after its drain's release, in the caller's transaction: ``source_ended`` once A
        ended; ``failed`` on a refused drain; back to waiting for a fresh authority on a
        drain that never applied. A closed X releases its slot and, superseded, its request
        returns to ``pending`` now that nothing is held for it."""
        if transition.is_open and transition.drain_id == hold.drain_id:
            if source is not None:
                ended = transition.advanced(
                    TransitionEvent.SOURCE_ENDED, now, source_process=source
                )
                self._store.update_transition(
                    ended,
                    {
                        "drain_id": hold.drain_id,
                        "evidence": "drain_applied",
                        "launch_exit": record.get("launch_exit"),
                    },
                )
                self._store.record(
                    "source_ended",
                    now,
                    epoch=self._epoch.value,
                    subject=transition.transition_id,
                    detail={"drain_id": hold.drain_id, "source_process": source.value},
                )
            elif record.get("state") == "refused":
                self._close_open(transition, TransitionClosure.FAILED, now, "drain_refused")
            else:
                waiting = transition.advanced(TransitionEvent.DRAIN_AUTHORIZED, now, drain_id=None)
                self._store.update_transition(
                    waiting,
                    {"drain_released": hold.drain_id, "evidence": record.get("reason")},
                )
                if self._slot == transition.first_task_id:
                    self._slot = None
            return
        if transition.is_open:
            return
        self._release_slot_if_free(transition)
        if transition.closure is TransitionClosure.SUPERSEDED:
            self._return_request(transition, now)

    def _supersede_authority(self, transition_id: str) -> None:
        """Section 6.6, cases 1 and 2: X's authority belongs to an earlier epoch and B's
        dispatch was never recorded, so X closes ``superseded``; its request returns to
        ``pending`` once the drain's evidence released everything."""
        with self._lock:
            transition = self._store.transition(transition_id)
            if transition is None or not transition.is_open or transition.dispatch_id is not None:
                return
            with self._store.transaction():
                self._close_open(
                    transition, TransitionClosure.SUPERSEDED, self._now(), "host_restarted"
                )

    # --- event 2b and B's dispatch ----------------------------------------------------------

    def _activate(self, transition_id: str) -> None:
        """2b: with A's exits confirmed, its rechecks (the approval's expiry, the cutoff more
        than m ahead, the target, the first task id unused), then B's first task recorded and
        dispatched, in the session authority's stages. R2 (sections 6.6 and 7.2): its
        reservation and the executor's grant of it are checked again, and a grant lost
        meanwhile is asked for again, outside the lock."""
        while True:
            self._check_closing()
            ask_grant = False
            found = self._store.transition(transition_id)
            if not _at_dispatch(found):
                return
            facts = self._launcher_facts(found, source=False)
            with self._lock:
                transition = self._store.transition(transition_id)
                if not _at_dispatch(transition):
                    return
                decision = self._decision_of(transition)
                now = self._now()
                problem = self._dispatch_problem(transition, decision, facts, now)
                if problem is not None:
                    with self._store.transaction():
                        self._close_open(
                            transition,
                            problem[0],
                            now,
                            problem[1],
                            delivery=DeliveryOutcome.NOT_RELEASED,
                        )
                    return
                # R2 (section 6.6): the first task's reservation and grant are checked again;
                # the store is not measured again, since its admission was decided before 2a.
                if facts is not None and self._first_capacity(transition, now, measured=False):
                    if self._first_granted(transition):
                        run = self._record_activation(transition, decision, now)
                        break
                    ask_grant = True
            if ask_grant:
                self._first_grant(transition_id, at_dispatch=True)
            self._sleep(DISPATCH_POLL_SECONDS)
        self._run_activation(transition_id, run)

    def _dispatch_problem(
        self,
        transition: SelectionTransition,
        decision: OperatorDecision,
        facts: LauncherFacts | None,
        now: datetime,
    ) -> tuple[TransitionClosure, str] | None:
        if _first_task(decision).execution_cutoff_at - now <= self._freeze_margin():
            return TransitionClosure.CUTOFF_PASSED, "cutoff_passed"
        if now >= decision.approval_expires_at:
            return TransitionClosure.EXPIRED, "approval_expired"
        if facts is None:
            return None  # the launcher's answer is awaited
        target = self._target_problem(transition, decision, facts)
        if target is not None:
            return target
        if self._store.task(transition.first_task_id) is not None:
            return TransitionClosure.STALE, "first_task_used"
        return None

    def _record_activation(
        self, transition: SelectionTransition, decision: OperatorDecision, now: datetime
    ) -> DispatchRun:
        """2b's transaction, under the lock: B's first task (origin ``transition``, the
        signed cutoff as its ``deadline_at``, at A's revision until the commit) and its
        dispatch id on X; the grant carries your signed decision, so the launcher verifies it
        itself before anything starts."""
        first = _first_task(decision)
        brief = decision.brief
        digest = decision.brief_sha256
        context = decision.context
        row = self._store.decision(transition.decision_id)
        if brief is None or digest is None or context is None or row is None:
            raise StorageUnavailableError(
                f"transition {transition.transition_id}'s decision is incomplete in the store"
            )
        engagement = self._store.open_engagement()
        request = (
            None if transition.request_id is None else self._store.request(transition.request_id)
        )
        data = encode_text(brief)
        # R2 (section 7.2): the dispatch id is the reservation's dispatch attempt.
        dispatch_id, reservation_id = self._attempt(first.task_id)
        deadline = first.execution_cutoff_at
        exec_token = secrets.token_urlsafe(TOKEN_BYTES)
        control_token = secrets.token_urlsafe(TOKEN_BYTES)
        # R2: the first task's worker skill as a delegation's at intake (section 6.5), and its
        # grant's worker skill fields (section 7.2); worker reports at their default.
        facts = self._launcher.worker_skill
        registered = self._store.active_worker_installation(transition.engagement_id)
        worker_skill = intake_worker_skill(facts, registered)
        grant = DispatchGrant(
            dispatch_id=dispatch_id,
            task_id=first.task_id,
            engagement_id=transition.engagement_id,
            codex_thread_id=None if engagement is None else engagement.codex_thread_id,
            session_id=transition.to_session_id,
            fresh_session=transition.fresh,
            selection_revision=transition.from_revision,
            prompt_sha256=digest,
            prompt_bytes=len(data),
            deadline_at=deadline,
            exec_token_sha256=token_digest(exec_token),
            mode=LaunchMode.PRINT,
            transition_id=transition.transition_id,
            context_sha256=context.digest(),
            decision=encode_base64(row.document),
            signature=row.signature,
            **grant_skill_fields(facts, registered, worker_skill, worker_reports=True),
        )
        timeout = (
            request.execution_timeout_seconds
            if request is not None
            else max(1, math.ceil((deadline - now).total_seconds()))
        )
        task = TaskRecord(
            task_id=first.task_id,
            status=TaskStatus.RUNNING,
            engagement_id=transition.engagement_id,
            claude_session_id=transition.to_session_id,
            selection_revision=transition.from_revision,
            origin=TaskOrigin.TRANSITION,
            prompt_sha256=digest,
            payload_sha256=sha256_hex(
                canonical_json({"decision_id": decision.decision_id, "task_id": first.task_id})
            ),
            execution_timeout_seconds=timeout,
            dispatch_state=DispatchState.COMMITTED,
            accepted_at=now,
            authorization_epoch=self._epoch.value,
            thread_hint=None if request is None else request.thread_hint,
            transition_id=transition.transition_id,
            credential_generation=None if engagement is None else engagement.credential_generation,
            dispatch_id=dispatch_id,
            deadline_at=deadline,
            brief_bytes=len(data),
            worker_skill=worker_skill,
            worker_reports_enabled=True,
        )
        recorded = transition.advanced(TransitionEvent.SOURCE_ENDED, now, dispatch_id=dispatch_id)
        with self._store.transaction():
            self._store.put_task(task)
            self._store.update_transition(
                recorded, {"dispatch_id": dispatch_id, "deadline_at": format_time(deadline)}
            )
            self._store.record(
                "transition_dispatch_recorded",
                now,
                epoch=self._epoch.value,
                subject=transition.transition_id,
                detail={
                    "dispatch_id": dispatch_id,
                    "task_id": first.task_id,
                    "deadline_at": format_time(deadline),
                },
            )
        self._slot = first.task_id
        run = DispatchRun(
            first.task_id,
            dispatch_id,
            grant,
            data,
            exec_token,
            control_token,
            exec_digest=grant.exec_token_sha256,
            control_digest=token_digest(control_token),
            reservation_id=reservation_id if grant.worker_reports is True else None,
        )
        self._live_tokens.note(run)  # R2 section 6.7: guarded while its task holds the slot
        return run

    def _run_activation(self, transition_id: str, run: DispatchRun) -> None:
        if self._announce(run) and self._open(run) and self._start(run):
            self._settle(run, self._follow(run))
        self._close_both(run, launcher_too=not self._stays_uncertain(transition_id, run))
        self._await_termination(run)
        self._conclude_activation(transition_id, run)

    def _activation_opened(self, run: DispatchRun) -> None:
        """The launcher recorded B's dispatch open: X at ``dispatch_opened`` (event 2b)."""
        transition_id = run.grant.transition_id
        if transition_id is None:
            return
        with self._lock:
            transition = self._store.transition(transition_id)
            if (
                transition is None
                or transition.event is not TransitionEvent.SOURCE_ENDED
                or transition.dispatch_id != run.dispatch_id
            ):
                return
            now = self._now()
            opened = transition.advanced(TransitionEvent.DISPATCH_OPENED, now)
            with self._store.transaction():
                self._store.update_transition(
                    opened,
                    {
                        "dispatch_id": run.dispatch_id,
                        "deadline_at": format_time(run.grant.deadline_at),
                    },
                )
                self._store.record(
                    "transition_dispatch_opened",
                    now,
                    epoch=self._epoch.value,
                    subject=transition_id,
                    detail={"dispatch_id": run.dispatch_id},
                )

    def _commit_activation(self, run: DispatchRun, admission: Mapping[str, Any]) -> None:
        """Event 3 (section 8.4 step 5): the launcher's admission record bound to X commits,
        in one transaction, the selection's next revision, X ``admitted`` then ``committed``,
        the request ``applied``, a fresh target ``available`` and the first task at the new
        revision; the input continues as the target's first task."""
        transition_id = run.grant.transition_id
        if transition_id is None:
            return
        bound = (
            admission.get("transition_id") == transition_id
            and admission.get("dispatch_id") == run.dispatch_id
            and admission.get("session_id") == run.grant.session_id
            and admission.get("context_sha256") == run.grant.context_sha256
        )
        with self._lock:
            transition = self._store.transition(transition_id)
            if (
                transition is None
                or transition.event is not TransitionEvent.DISPATCH_OPENED
                or transition.dispatch_id != run.dispatch_id
            ):
                return
            if not bound:
                LOG.error("transition %s: the admission record is not bound to it", transition_id)
                return  # concluded by the evidence: the delivery is not established for X
            now = self._now()
            revision = transition.from_revision + 1
            admitted = transition.advanced(
                TransitionEvent.ADMITTED,
                now,
                delivery=DeliveryOutcome.ADMITTED,
                target_process=TargetProcess.RUNNING,
            )
            committed = admitted.advanced(
                TransitionEvent.COMMITTED, now, revision=revision, committed_at=now
            )
            with self._store.transaction():
                self._store.update_transition(
                    admitted,
                    {
                        "dispatch_id": run.dispatch_id,
                        "provider_message_id": admission.get("provider_message_id"),
                        "prompt_id": admission.get("prompt_id"),
                    },
                )
                self._store.insert_selection(
                    SelectionRow(
                        transition.engagement_id,
                        revision,
                        transition.to_session_id,
                        transition_id,
                        now,
                    )
                )
                self._store.update_transition(committed, {"revision": revision})
                self._store.set_decision_state(transition.decision_id, "committed")
                self._commit_target(transition, now)
                self._commit_request(transition, revision, now)
                task = self._store.task(run.task_id)
                if task is not None:
                    self._store.put_task(task.with_changes(selection_revision=revision))
                self._store.record(
                    "transition_committed",
                    now,
                    epoch=self._epoch.value,
                    subject=transition_id,
                    detail={
                        "revision": revision,
                        "from_session_id": transition.from_session_id,
                        "to_session_id": transition.to_session_id,
                        "dispatch_id": run.dispatch_id,
                    },
                )

    def _commit_target(self, transition: SelectionTransition, now: datetime) -> None:
        """The committed target as a session of the engagement: a fresh one ``available``,
        an adopted one recorded."""
        found = self._store.session(transition.to_session_id)
        if found is None:
            self._store.put_session(
                ClaudeSession(
                    transition.to_session_id,
                    transition.engagement_id,
                    SessionOrigin.ADOPTED,
                    None,
                    SessionState.AVAILABLE,
                    now,
                    last_used_at=now,
                )
            )
            return
        if found.state is SessionState.RESERVED:
            self._store.put_session(replace(found, state=SessionState.AVAILABLE, last_used_at=now))
        else:
            self._store.put_session(replace(found, last_used_at=now))

    def _commit_request(
        self, transition: SelectionTransition, revision: int, now: datetime
    ) -> None:
        if transition.request_id is None:
            return
        request = self._store.request(transition.request_id)
        if request is None or request.transition_id != transition.transition_id:
            return
        if request.state is not RequestState.APPROVED:
            return
        self._store.put_request(
            request.with_state(RequestState.APPLIED, reason="committed", applied_revision=revision)
        )
        self._store.record(
            "request_applied",
            now,
            epoch=self._epoch.value,
            subject=request.request_id,
            detail={"transition_id": transition.transition_id, "revision": revision},
        )

    def _conclude_activation(
        self, transition_id: str, run: DispatchRun, *, restarted: bool = False
    ) -> None:
        """After B's dispatch closed: a committed X stays committed; otherwise X closes by the
        evidence (an abort the launcher applied, a refusal's reason, a delivery that did not
        happen), or, with the delivery unknown, waits in ``activation_uncertain`` (the slot
        kept, the reserved id reserved, nothing replayed)."""
        abort = self._abort_record(transition_id)
        with self._lock:
            transition = self._store.transition(transition_id)
            if transition is None:
                return
            if not transition.is_open:
                self._release_slot_if_free(transition)
                return
            if transition.event is TransitionEvent.UNCERTAIN:
                return
            task = self._store.task(run.task_id)
            now = self._now()
            closure, reason, delivery = activation_closure(run, task, abort, restarted=restarted)
            target = target_process(run)
            with self._store.transaction():
                if closure is not None:
                    self._close_open(
                        transition, closure, now, reason, delivery=delivery, target_process=target
                    )
                    return
                uncertain = transition.advanced(
                    TransitionEvent.UNCERTAIN,
                    now,
                    delivery=DeliveryOutcome.UNKNOWN,
                    target_process=target,
                )
                self._store.update_transition(uncertain, {"reason": reason})
                self._store.set_decision_state(transition.decision_id, "uncertain")
                hold = RecoveryHold(
                    hold_id=new_id(),
                    kind=HoldKind.ACTIVATION_UNCERTAIN,
                    opened_at=now,
                    detail=f"transition {transition_id}'s first input may have reached the "
                    "provider; nothing is committed and nothing is replayed",
                    engagement_id=transition.engagement_id,
                    task_id=run.task_id,
                    dispatch_id=run.dispatch_id,
                    transition_id=transition_id,
                    session_id=transition.to_session_id,
                )
                self._store.put_hold(hold)
                self._store.record(
                    "hold_opened",
                    now,
                    epoch=self._epoch.value,
                    subject=hold.hold_id,
                    detail={"kind": hold.kind.value, "engagement_id": transition.engagement_id},
                )

    # --- the abort (D27) and the cancellation (section 8.4 step 2) ----------------------------

    def abort_transition(self, transition_id: str) -> dict[str, Any]:
        """``POST /v2/operator/transitions/<id>/abort`` (D27), ordered by the host's lock
        against the authority (2a) and B's dispatch (2b): before the authority X closes and
        A stays selected and usable; after it, with B's dispatch never recorded, X closes at
        once and A's drain completes to its evidence; with the dispatch recorded and its
        opening unknown, nothing is decided (``dispatch_open_unknown``); once it is open the
        launcher decides (``aborted``, or ``not_applied: admitted``)."""
        with self._lock:
            transition = self._store.transition(transition_id)
            if transition is None:
                raise AuthorityError(
                    ErrorCode.TRANSITION_NOT_FOUND,
                    f"No transition with id {transition_id} is known.",
                )
            answer = self._abort_here(transition, self._now())
            if answer is not None:
                return answer
            dispatch_id = transition.dispatch_id
        launcher = self._launcher
        payload = {"transition_id": transition_id, "dispatch_id": dispatch_id, "incarnation": None}
        receipt = self._deliver(
            lambda: launcher.send(LauncherCommandKind.ABORT_TRANSITION, payload),
            launcher.resend,
            launcher.command_status,
            COMMAND_BUDGET_SECONDS,
        )
        if receipt is not None and receipt.state.is_final:
            applied = receipt.state is ReceiptState.APPLIED
            reason = receipt.reason or receipt.state.value
            delivery = receipt.detail.get("delivery")
        else:
            record = self._abort_record(transition_id)
            state = None if record is None else record.get("state")
            if record is None or state not in {"aborted", "not_applied"}:
                return {
                    "transition_id": transition_id,
                    "aborted": None,
                    "outcome": "unknown",
                    "message": "The abort was sent; its outcome is not known yet.",
                    "transition": self._transition_view(transition_id),
                }
            applied = state == "aborted"
            reason = str(record.get("reason") or state)
            delivery = record.get("delivery")
        if not applied:
            return {
                "transition_id": transition_id,
                "aborted": False,
                "not_applied": reason,
                "transition": self._transition_view(transition_id),
            }
        with self._lock:
            transition = self._store.transition(transition_id)
            if transition is not None and transition.is_open:
                with self._store.transaction():
                    self._close_open(
                        transition,
                        TransitionClosure.ABORTED,
                        self._now(),
                        "aborted_by_operator",
                        delivery=delivery_outcome(delivery),
                    )
        return {
            "transition_id": transition_id,
            "aborted": True,
            "applied": "launcher",
            "delivery": delivery_outcome(delivery).value,
            "transition": self._transition_view(transition_id),
        }

    def _abort_here(self, transition: SelectionTransition, now: datetime) -> dict[str, Any] | None:
        """The abort decided by the host alone, under the lock; ``None`` once B's dispatch is
        open, where the launcher decides."""
        transition_id = transition.transition_id
        refused: str | None = None
        if not transition.is_open or transition.event in {
            TransitionEvent.UNCERTAIN,
            TransitionEvent.ADMITTED,
        }:
            refused = transition.event.value
        elif transition.event is TransitionEvent.SOURCE_ENDED and transition.dispatch_id:
            refused = HoldKind.DISPATCH_OPEN_UNKNOWN.value
        if refused is not None:
            return {
                "transition_id": transition_id,
                "aborted": False,
                "not_applied": refused,
                "transition": transition.to_dict(),
            }
        if transition.event is TransitionEvent.DISPATCH_OPENED:
            return None
        before = is_waiting(transition)
        with self._store.transaction():
            closed = self._close_open(
                transition,
                TransitionClosure.ABORTED,
                now,
                "aborted_by_operator",
                delivery=None if before else DeliveryOutcome.NOT_RELEASED,
            )
        return {
            "transition_id": transition_id,
            "aborted": True,
            "applied": "before_authority" if before else "after_authority",
            "drain_pending": self._drain_hold_of(transition_id) is not None,
            "transition": closed.to_dict(),
        }

    def _abort_record(self, transition_id: str) -> Mapping[str, Any] | None:
        """The launcher's record of an abort of X, or ``None`` (none, or not readable)."""
        try:
            found = self._launcher.transition(transition_id)
        except LinkError:
            return None
        document = found.get("document")
        abort = document.get("abort") if isinstance(document, Mapping) else None
        return abort if isinstance(abort, Mapping) else None

    def _transition_view(self, transition_id: str) -> dict[str, Any] | None:
        found = self._store.transition(transition_id)
        return None if found is None else found.to_dict()

    def _cancel_waiting(self, decision: OperatorDecision, now: datetime) -> SelectionTransition:
        """``cancel_deferred`` (section 8.4 step 2), in the decision's transaction: X closes
        ``cancelled``, its request ``cancelled``, while X waits for its authority. After the
        authority is recorded the drain stands: refused ``transition_pending`` (the abort is
        the control)."""
        wanted = decision.transition_id
        transition = None if wanted is None else self._store.transition(wanted)
        if transition is None or transition.request_id != decision.request_id:
            raise AuthorityError(
                ErrorCode.TRANSITION_NOT_FOUND,
                f"Request {decision.request_id} has no transition {decision.transition_id}.",
            )
        if not transition.is_open:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"Transition {transition.transition_id} is already {transition.event}.",
            )
        if not is_waiting(transition):
            raise AuthorityError(
                ErrorCode.TRANSITION_PENDING,
                f"Transition {transition.transition_id} holds the authority to end its source "
                f"({transition.event}); the drain stands. Abort the transition instead.",
            )
        return self._close_open(
            transition, TransitionClosure.CANCELLED, now, "cancelled_by_operator"
        )

    # --- resolving activation_uncertain (section 8.4 step 8) ----------------------------------

    def _stays_uncertain(self, transition_id: str, run: DispatchRun) -> bool:
        """Whether B's attempt ends uncertain: X still open with nothing closing it (no abort
        the launcher applied, no refusal, a delivery neither shown not to have happened nor an
        error). Its dispatch then stays open at the launcher until you resolve it."""
        with self._lock:
            transition = self._store.transition(transition_id)
            if transition is None or not transition.is_open:
                return False
            if transition.event is TransitionEvent.UNCERTAIN:
                return True
            task = self._store.task(run.task_id)
        abort = self._abort_record(transition_id)
        closure, _, _ = activation_closure(run, task, abort, restarted=False)
        return closure is None

    def _uncertain_hold(self, hold_id: str | None) -> tuple[RecoveryHold, SelectionTransition]:
        """The open ``activation_uncertain`` hold *hold_id* and its uncertain X, or the
        refusal."""
        hold = None if hold_id is None else self._store.hold(hold_id)
        if hold is None:
            raise AuthorityError(ErrorCode.HOLD_NOT_FOUND, f"No hold with id {hold_id} is known.")
        if not hold.is_open:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"Hold {hold_id} was already released ({hold.resolution}).",
            )
        if hold.kind is not HoldKind.ACTIVATION_UNCERTAIN:
            raise AuthorityError(
                ErrorCode.DECISION_UNSUPPORTED,
                f"Hold {hold_id} is {hold.kind.value}, not an activation_uncertain hold: the "
                "recovery reconciler resolves the other holds.",
            )
        transition = (
            None if hold.transition_id is None else self._store.transition(hold.transition_id)
        )
        if transition is None or transition.event is not TransitionEvent.UNCERTAIN:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"Hold {hold_id}'s transition {hold.transition_id} is no longer uncertain.",
            )
        return hold, transition

    def _reconcile_resolution(self, decision: OperatorDecision) -> None:
        """Before the lock: X reconciled by the launcher's record of B's dispatch (section
        8.4 step 8). Only a positive record ends the uncertainty, and an admission it shows
        is one: the discard is refused. A launcher that cannot be read refuses it too, since
        nothing is decided on silence."""
        check_resolution(decision.resolution)
        with self._lock:
            _, transition = self._uncertain_hold(decision.hold_id)
        dispatch_id = transition.dispatch_id
        try:
            found = None if dispatch_id is None else self._launcher.dispatch(dispatch_id)
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                f"Transition {transition.transition_id} is reconciled by the launcher's record "
                f"first, and the launcher cannot be read ({exc}); nothing was resolved.",
            ) from None
        document = None if found is None else found.get("document")
        outcome = document.get("outcome") if isinstance(document, Mapping) else None
        if isinstance(outcome, Mapping) and (
            outcome.get("admitted") is True
            or outcome.get("delivery") == DeliveryOutcome.ADMITTED.value
        ):
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"The launcher's record shows transition {transition.transition_id}'s first "
                "prompt admitted: that record ends the uncertainty, not a discard.",
                reason="admitted",
            )

    def _discard_uncertain(self, decision: OperatorDecision, now: datetime) -> SelectionTransition:
        """``--as discard`` in the decision's transaction: the hold released by this decision,
        X closed ``discarded`` (the previous selection kept, its delivery still ``unknown``, a
        fresh target's id retired with it)."""
        hold, transition = self._uncertain_hold(decision.hold_id)
        self._store.put_hold(
            hold.released(
                now, RESOLUTION_DISCARD, evidence="discarded", decision_id=decision.decision_id
            )
        )
        self._store.record(
            "hold_released",
            now,
            epoch=self._epoch.value,
            subject=hold.hold_id,
            detail={
                "kind": hold.kind.value,
                "evidence": "discarded",
                "decision_id": decision.decision_id,
            },
        )
        return self._close_open(
            transition, TransitionClosure.DISCARDED, now, "discarded_by_operator"
        )

    def _retire_discarded(self, answer: Mapping[str, Any]) -> None:
        """After a discard: B's dispatch closed at the launcher, which retires the attempt,
        an existing target's additions moved to its quarantine (D31). A launcher that cannot
        be reached leaves the retirement recorded as pending."""
        transition = answer.get("transition")
        if not isinstance(transition, Mapping):
            return
        dispatch_id = transition.get("dispatch_id")
        if not isinstance(dispatch_id, str):
            return
        launcher = self._launcher
        payload = {"dispatch_id": dispatch_id}
        receipt = self._deliver(
            lambda: launcher.send(LauncherCommandKind.CLOSE_DISPATCH, payload),
            launcher.resend,
            launcher.command_status,
            COMMAND_BUDGET_SECONDS,
        )
        state = None if receipt is None else receipt.state.value
        with self._lock, self._store.transaction():
            self._store.record(
                "attempt_retired" if state == ReceiptState.APPLIED.value else "retirement_pending",
                self._now(),
                epoch=self._epoch.value,
                subject=str(transition.get("transition_id")),
                detail={"dispatch_id": dispatch_id, "receipt": state},
            )

    # --- section 6.6's restart cases ------------------------------------------------------

    def _previous_epoch(self, transition: SelectionTransition) -> bool:
        """Whether X's decision belongs to an earlier epoch (a host restart since)."""
        return self._decision_of(transition).authorization_epoch != self._epoch.value

    def _reconcile_previous(self, transition: SelectionTransition) -> None:
        """An X of an earlier epoch with no drain left to settle: superseded when B's
        dispatch was never recorded (cases 1 and 2, its drain already released); otherwise
        reconciled by the launcher's record of the dispatch (cases 3 and 4)."""
        if transition.dispatch_id is None:
            with self._lock, self._store.transaction():
                found = self._store.transition(transition.transition_id)
                if found is not None and found.is_open:
                    self._close_open(
                        found, TransitionClosure.SUPERSEDED, self._now(), "host_restarted"
                    )
            return
        self._resume_activation(transition)

    def _resume_activation(self, transition: SelectionTransition) -> None:
        """Cases 3 and 4: B's dispatch recorded before the restart. Never opened at the
        launcher (no record under its new lease): as case 2. Opened: followed by evidence,
        never replayed; with no start recorded the dispatch is closed at once."""
        dispatch_id = transition.dispatch_id
        if dispatch_id is None:
            return
        while not self._leased():
            self._check_closing()
            self._sleep(DISPATCH_POLL_SECONDS)
        found = self._read_dispatch(dispatch_id)
        if found is None:
            self._dispatch_never_opened(transition, dispatch_id)
            return
        document = found.get("document")
        recorded = document if isinstance(document, Mapping) else {}
        try:
            grant = DispatchGrant.from_dict(recorded.get("grant"))
        except ValueError as exc:
            raise StorageUnavailableError(
                f"the launcher's record of dispatch {dispatch_id} is not intact: {exc}"
            ) from None
        run = DispatchRun(
            transition.first_task_id,
            dispatch_id,
            grant,
            None,
            None,
            None,
            exec_digest=grant.exec_token_sha256,
            control_digest="",
            tools_maybe_open=True,
            dispatch_maybe_open=found.get("state") != "closed",
            process_possible=True,
        )
        with self._lock:
            self._slot = transition.first_task_id
            self._live_tokens.note(run)  # its exec token's digest (R2 section 6.7)
            self._reconciled_open(transition, dispatch_id)
        outcome = None
        started = isinstance(recorded.get("start"), dict)
        while not started:
            self._check_closing()
            outcome = self._never_started(run)
            if outcome is not None:
                break
            again = self._read_dispatch(dispatch_id)
            inner = None if again is None else again.get("document")
            started = isinstance(inner, Mapping) and isinstance(inner.get("start"), dict)
            if not started:
                self._sleep(DISPATCH_POLL_SECONDS)
        if started:
            outcome = self._follow(run)
        self._settle(run, outcome)
        uncertain = self._stays_uncertain(transition.transition_id, run)
        self._close_both(run, launcher_too=not uncertain)
        self._await_termination(run)
        self._conclude_activation(transition.transition_id, run, restarted=True)

    def _read_dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        while True:
            self._check_closing()
            try:
                return self._launcher.dispatch(dispatch_id)
            except LinkError:
                self._sleep(DISPATCH_POLL_SECONDS)

    def _reconciled_open(self, transition: SelectionTransition, dispatch_id: str) -> None:
        """The launcher holds B's dispatch opened: X at ``dispatch_opened`` and the first
        task ``opened``, a ``dispatch_open_unknown`` hold of it released on that record."""
        now = self._now()
        with self._store.transaction():
            found = self._store.transition(transition.transition_id)
            if found is not None and found.event is TransitionEvent.SOURCE_ENDED:
                self._store.update_transition(
                    found.advanced(TransitionEvent.DISPATCH_OPENED, now),
                    {"dispatch_id": dispatch_id, "evidence": "launcher_record"},
                )
            task = self._store.task(transition.first_task_id)
            if task is not None and task.dispatch_state is DispatchState.COMMITTED:
                self._store.put_task(task.with_changes(dispatch_state=DispatchState.OPENED))
            self._release_open_unknown(transition.first_task_id, "launcher_record_opened", now)

    def _dispatch_never_opened(self, transition: SelectionTransition, dispatch_id: str) -> None:
        """Case 3 resolved: the launcher never opened B's dispatch and, under its new lease,
        never will. The tools the executor may have opened are closed, the first task closes
        ``not_started`` (``host_restarted``) and X ``superseded`` (as case 2)."""
        executor = self._executor
        self._deliver(
            lambda: executor.send(ExecutorCommandKind.CLOSE_TOOLS, {"dispatch_id": dispatch_id}),
            executor.resend,
            executor.command_status,
            COMMAND_BUDGET_SECONDS,
        )
        with self._lock:
            now = self._now()
            with self._store.transaction():
                task = self._store.task(transition.first_task_id)
                if task is not None and not task.is_settled:
                    self._close_before_dispatch(
                        task,
                        ErrorCode.NOT_STARTED,
                        "The host service restarted before the launcher opened the dispatch "
                        "(host_restarted); nothing was started.",
                        now,
                    )
                self._release_open_unknown(transition.first_task_id, "launcher_never_opened", now)
                found = self._store.transition(transition.transition_id)
                if found is not None and found.is_open:
                    self._close_open(found, TransitionClosure.SUPERSEDED, now, "host_restarted")

    def _release_open_unknown(self, task_id: str, evidence: str, now: datetime) -> None:
        for hold in self._store.open_holds():
            if hold.kind is HoldKind.DISPATCH_OPEN_UNKNOWN and hold.task_id == task_id:
                self._store.put_hold(hold.released(now, "reconciled", evidence=evidence))
                self._store.record(
                    "hold_released",
                    now,
                    epoch=self._epoch.value,
                    subject=hold.hold_id,
                    detail={"kind": hold.kind.value, "evidence": evidence},
                )

    # --- the fence and shared steps ---------------------------------------------------------

    def fence_check(self, session_id: str, action: str) -> None:
        """Refuse *action* on *session_id* (an input, taking control, a restart) while its
        drain hold holds (D33): ``selection_held``, reason ``drain_pending``. Reads, the
        reconciliation and the exact-target recovery Stop are never fenced."""
        with self._lock:
            for hold in self._store.open_holds():
                if hold.kind is HoldKind.DRAIN_PENDING and hold.session_id == session_id:
                    raise AuthorityError(
                        ErrorCode.SELECTION_HELD,
                        f"Session {session_id} is being ended for transition "
                        f"{hold.transition_id}; {action} is refused until its drain is settled.",
                        reason=HoldKind.DRAIN_PENDING.value,
                    )

    def _close_open(
        self,
        transition: SelectionTransition,
        closure: TransitionClosure,
        now: datetime,
        reason: str,
        **changes: Any,
    ) -> SelectionTransition:
        """Close an open X at any event, in the caller's transaction: it is retired with a
        fresh target's id (kept for a superseded request, which answers again), the request
        it answered closed in the matching state, and the slot released when nothing else
        holds it."""
        keep = closure is TransitionClosure.SUPERSEDED and transition.request_id is not None
        closed = self._close_transition(
            transition, closure, now, reason, retire_target=not keep, **changes
        )
        if transition.request_id is not None:
            request = self._store.request(transition.request_id)
            if (
                request is not None
                and request.state is RequestState.APPROVED
                and request.transition_id == transition.transition_id
            ):
                if keep:
                    self._return_request(closed, now)
                else:
                    self._close_request(
                        request, REQUEST_STATES.get(closure, RequestState.FAILED), now, reason
                    )
        self._release_slot_if_free(closed)
        return closed

    def _return_request(self, transition: SelectionTransition, now: datetime) -> None:
        """A superseded X's request returns to ``pending`` only once nothing is held for X."""
        if self._drain_hold_of(transition.transition_id) is not None:
            return
        returned = return_to_pending(self._store, transition, now)
        if returned is not None:
            self._store.record(
                "request_returned",
                now,
                epoch=self._epoch.value,
                subject=returned.request_id,
                detail={
                    "transition_id": transition.transition_id,
                    "request_expires_at": format_time(returned.request_expires_at),
                },
            )

    def _release_slot_if_free(self, transition: SelectionTransition) -> None:
        """A closed X releases the slot it reserved only when nothing else holds it: A's
        drain hold, or B's dispatch until its termination is verified."""
        if transition.is_open or self._slot != transition.first_task_id:
            return
        if self._drain_hold_of(transition.transition_id) is not None:
            return
        task = self._store.task(transition.first_task_id)
        if (
            task is not None
            and task.dispatch_state.is_dispatched
            and task.termination.state is not TerminationState.VERIFIED
        ):
            return
        self._slot = None

    def _decision_of(self, transition: SelectionTransition) -> OperatorDecision:
        decision = self._recorded_decision(transition.decision_id)
        if decision is None or decision.first_task is None:
            raise StorageUnavailableError(
                f"transition {transition.transition_id}'s decision is missing from the store"
            )
        return decision

    def _freeze_margin(self) -> timedelta:
        """m: the launcher's freeze margin from its hello (section 6.6)."""
        facts = self._launcher.facts
        bound = None if facts is None else facts.document.get("time_bound")
        value = bound.get("freeze_margin_ns") if isinstance(bound, Mapping) else None
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return timedelta(microseconds=value // 1000)
        return DEFAULT_FREEZE_MARGIN


# --- helpers ---------------------------------------------------------------------------------


RESOLUTION_DISCARD = "discard"


def check_resolution(resolution: str | None) -> None:
    """The base authority's resolution of an ``activation_uncertain`` hold: ``discard`` only
    (section 8.4 step 8). The recovery reconciler, which the host runs, overrides the steps
    that call this, adding ``adopt`` and the other holds' ``release``."""
    if resolution != RESOLUTION_DISCARD:
        raise AuthorityError(
            ErrorCode.DECISION_UNSUPPORTED,
            f"Resolution {resolution!r} is not available here: this authority resolves an "
            "activation_uncertain hold as discard only; the recovery reconciler resolves the "
            "others.",
        )


def is_waiting(transition: SelectionTransition) -> bool:
    """``True`` while X waits for the authority to end A (event 2a): at ``decision_verified``,
    or back at ``drain_authorized`` with no drain after its earlier drain was shown inert."""
    return transition.event is TransitionEvent.DECISION_VERIFIED or (
        transition.event is TransitionEvent.DRAIN_AUTHORIZED and transition.drain_id is None
    )


def session_process(answer: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The live process holding a session, from the launcher's context answer for it (its
    incarnation, writer generation and whether a turn runs), or ``None``."""
    session = answer.get("session")
    process = session.get("process") if isinstance(session, Mapping) else None
    return process if isinstance(process, Mapping) else None


def context_change(signed: DecisionContext, answer: Mapping[str, Any]) -> str | None:
    """What in the launcher's context answer differs from the signed context: the Claude
    Code version, the built-in tools, the managed hooks, the output style, or a signed
    instruction piece that is no longer one of its sources; ``None`` when nothing does."""
    if answer.get("claude_code") != signed.claude_code:
        return "claude_code"
    if answer.get("builtin_tools_sha256") != signed.builtin_tools_sha256:
        return "builtin_tools"
    if answer.get("managed_hooks") != signed.managed_hooks:
        return "managed_hooks"
    if answer.get("output_style") != signed.output_style:
        return "output_style"
    listed = answer.get("instructions")
    pieces = {
        (item.get("path"), item.get("sha256"))
        for item in (listed if isinstance(listed, list) else [])
        if isinstance(item, Mapping)
    }
    if any((piece.path, piece.sha256) not in pieces for piece in signed.instructions):
        return "instructions"
    return None


def delivery_outcome(value: object) -> DeliveryOutcome:
    """A recorded delivery, ``unknown`` when it names none."""
    try:
        return DeliveryOutcome(str(value))
    except ValueError:
        return DeliveryOutcome.UNKNOWN


def target_process(run: DispatchRun) -> TargetProcess:
    """B's process as the dispatch left it."""
    if not run.process_possible:
        return TargetProcess.NOT_STARTED
    return TargetProcess.EXIT_CONFIRMED if run.launch_empty else TargetProcess.EXIT_UNKNOWN


def activation_closure(
    run: DispatchRun,
    task: TaskRecord | None,
    abort: Mapping[str, Any] | None,
    *,
    restarted: bool,
) -> tuple[TransitionClosure | None, str, DeliveryOutcome]:
    """How an X that did not commit closes, from the evidence: an abort the launcher applied;
    a refusal of B's dispatch by its reason; a delivery that did not happen (by the release
    check's code, else ``failed``; ``superseded`` for a dispatch a restart found never started).
    ``None``: the delivery is unknown, so X waits in ``activation_uncertain``."""
    delivery = None if task is None else task.delivery
    if abort is not None and abort.get("state") == "aborted":
        found = abort.get("delivery")
        return (
            TransitionClosure.ABORTED,
            "aborted_by_operator",
            delivery_outcome(found) if found is not None else delivery or DeliveryOutcome.UNKNOWN,
        )
    if run.refusal is not None:
        closure = REFUSAL_CLOSURES.get(run.refusal, TransitionClosure.FAILED)
        return closure, run.refusal, DeliveryOutcome.NOT_RELEASED
    if delivery is DeliveryOutcome.NOT_RELEASED:
        if restarted:
            return TransitionClosure.SUPERSEDED, "host_restarted", delivery
        # The release check's refusal names its code (context_changed, cutoff_passed, ...).
        code = None if task is None or task.error is None else task.error.code.value
        reason = code if code not in (None, ErrorCode.NOT_STARTED.value) else "not_released"
        return REFUSAL_CLOSURES.get(reason, TransitionClosure.FAILED), reason, delivery
    if delivery is DeliveryOutcome.PROVIDER_ERROR:
        return TransitionClosure.FAILED, "provider_error", delivery
    return None, "delivery_unknown", DeliveryOutcome.UNKNOWN


def _at_dispatch(transition: SelectionTransition | None) -> TypeGuard[SelectionTransition]:
    """``True`` for an X whose source ended and whose first task is not yet recorded."""
    return (
        transition is not None
        and transition.event is TransitionEvent.SOURCE_ENDED
        and transition.dispatch_id is None
    )


def _grant_awaited(
    transition: SelectionTransition | None, *, at_dispatch: bool
) -> TypeGuard[SelectionTransition]:
    """``True`` while X still waits where its first task's grant is asked for: before 2a, or,
    *at_dispatch*, before 2b's record (R2 section 7.2)."""
    if at_dispatch:
        return _at_dispatch(transition)
    return transition is not None and is_waiting(transition)


def _first_task(decision: OperatorDecision) -> FirstTask:
    first = decision.first_task
    if first is None:
        raise StorageUnavailableError(f"decision {decision.decision_id} names no first task")
    return first
