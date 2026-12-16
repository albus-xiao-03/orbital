"""The host's recovery (R1a section 8.6): what an earlier epoch, a lost answer or a component's
restart left unsettled is reconciled from the launcher's record, never replayed.

* :func:`reconcile` is section 8.6's table for one unacknowledged command N (its dispatch D),
  one function of what the host can establish, its rows in their order (UT-REC drives each).
  No row re-sends N, silence establishes nothing, and a dispatch the host holds an admission
  notice for is never ``not_started``.
* :class:`ReconcilingAuthority` is the session authority the host service runs: the same
  authority, with the table applied where the host loses an answer or restarts.

  - A lost answer to ``open_dispatch``: ``dispatch_open_unknown`` holds, with the slot kept,
    while the host asks the launcher for D by its id with the reconciliation read (``GET
    /l1/dispatches/<id>?reconcile=1``) until it answers. Open: the dispatch proceeds. Never
    opened: the read tombstoned D at the launcher in the same transaction, so an opening still
    in flight is refused, and the task fails ``not_started`` (``dispatch_never_opened``), its
    slot released. The host takes section 8.6's first choice there and never retries under a
    new id: a new attempt is a new task.
  - An outcome the launcher lost at its restart (no result kept): rows 2 to 4, by the evidence
    its record kept (the admission, the prompt written or released, its cgroup).
  - A host start, after the transitions: every ordinary task the previous epoch left
    dispatched and unsettled is carried again from the launcher's record of D, and every
    settled one whose termination was never verified is followed to it. An opened dispatch
    that never started is closed, its closure confirmed: its tokens went with that epoch.
  - Record integrity: the launcher link refuses a record whose instance changed or whose
    sequence went backwards, and a component reporting a command the host has no record of
    (a restored host store, row 6); each opens one ``integrity_failure`` hold, which blocks
    everything until you resolve it, with the component's facts kept in the timeline. After a
    detected restore of the host store a superseded decision never returns to ``pending``
    (section 6.6): its request closes ``unknown`` and the attempt's ids are retired; and a
    reply to a task accepted before this start, whose id neither the host nor the executor
    holds, is refused ``reply_outcome_unknown`` (R2 section 6.3).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Any, ClassVar

from orbital_core.bridges.models.decision_context import HistoryKind
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_grant import DispatchGrant
from orbital_core.bridges.models.dispatch_state import DispatchState
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.executor_command import ExecutorCommandKind
from orbital_core.bridges.models.hold_kind import HoldKind
from orbital_core.bridges.models.launcher_command import LauncherCommandKind, ReceiptState
from orbital_core.bridges.models.operator_decision import (
    DecisionOperation,
    DecisionSource,
    DecisionTarget,
    FirstTask,
    OperatorDecision,
)
from orbital_core.bridges.models.outcome_class import OutcomeClass
from orbital_core.bridges.models.recovery_hold import RecoveryHold
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.selection_transition import SelectionTransition
from orbital_core.bridges.models.session_request import SessionRequest
from orbital_core.bridges.models.task_record import (
    ExtensionOutcome,
    TaskRecord,
    Termination,
    TerminationState,
)
from orbital_core.bridges.models.transition_event import TransitionClosure, TransitionEvent
from orbital_core.bridges.models.utils import (
    encode_text,
    format_time,
    is_uuid,
    new_task_id,
    sha256_hex,
)
from orbital_core.bridges.utils import encode_base64
from orbital_core.host.authority_store import CommandRow, StorageUnavailableError
from orbital_core.host.decision_verifier import DecisionRefusedError, Replay
from orbital_core.host.launcher_link import CheckedLink
from orbital_core.host.session_authority import (
    DEFAULT_PURPOSE,
    MAX_BRIEF_BYTES,
    SessionAuthority,
    _Applied,
    _approval_time,
    _cutoff_time,
    _decision_answer,
    _included_instructions,
    _order_optional_text,
    _order_text,
    context_from_launcher,
)
from orbital_core.host.transition_coordinator import REQUEST_STATES, RESOLUTION_DISCARD
from orbital_core.host.utils import (
    COMMAND_BUDGET_SECONDS,
    DISPATCH_POLL_SECONDS,
    AuthorityError,
    DispatchRun,
    HeldError,
    LinkError,
    StoppingError,
)

LOG = logging.getLogger("orbital.host.recovery")

# The launcher's answer for a dispatch id its reconciliation read tombstoned (section 8.6).
NEVER_OPENED = "never_opened"
# Section 6.6's restore rule: why a superseded request closes ``unknown``.
RESTORE_DETECTED = "restore_detected"
# The outcome the launcher states for a dispatch it lost at its restart (no result kept).
LOST = "lost"
ENDED_STATES = frozenset({"ended", "closed"})
# The dispatcher key of the one thread that carries a start's reconciliation.
RECONCILER = "reconcile"
# How long a start waits for the launcher's lease before it holds what it cannot read.
LEASE_WAIT_SECONDS = 5.0
# A receipt that leaves a command's effect possible (``None``: the answer was lost).
POSSIBLE_RECEIPTS = frozenset({None, "applied", "applying"})
# Your resolutions of a hold besides ``discard`` (section 8.4 step 8).
RESOLUTION_RELEASE = "release"
RESOLUTION_ADOPT = "adopt"
ADOPTION_NOTE = (
    "This history is the transcript as it is now, including whatever the uncertain attempt may "
    "have added: nothing verified that addition, and adopting it pins it as found."
)


class _RecordNotIntactError(Exception):
    """Ends the follow of a dispatch: the launcher's record was found not intact."""


class Row(IntEnum):
    """Section 8.6's table, in its order; a :class:`Verdict` names the row that decided."""

    APPLIED = 1  # the launcher reports N applied: its outcome, as reported
    NEVER_LEFT = 2  # closed, never started, never handed over, or (D32) never released
    MAY_HAVE_LEFT = 3  # released, or handed over on a barrier-only mode; no response
    TURN_HAPPENED = 4  # a response to N's prompt (its admission) is recorded
    UNAVAILABLE = 5  # the record is unavailable, or D cannot be closed
    UNKNOWN_TO_HOST = 6  # a command or sequence the host has no record of
    ACTIVATION = 7  # an activation in progress: section 8.4 steps 5 and 6


class Step(StrEnum):
    """What the host does next for D."""

    SETTLE = "settle"  # the outcome is established: settle it as the verdict says
    FOLLOW = "follow"  # D's process may run: follow its record to the outcome
    CLOSE = "close"  # D is open and never started: close it, confirmed, then settle (row 2)
    HOLD = "hold"  # nothing is established: hold, and ask again
    COORDINATOR = "coordinator"  # the transition coordinator carries it (row 7)


@dataclass(frozen=True, slots=True)
class Evidence:
    """What the host can establish about dispatch D of an unacknowledged command N.

    *record* is the launcher's record of D (its dispatch document, or its tombstone), or
    ``None`` when it is unavailable: no answer, or a record whose instance changed or whose
    sequence went backwards. *admission_notice*: the host holds an admission notice for D (or
    recorded the task admitted). *unknown_to_host*: a component reported a command or a
    sequence the host has no record of. *activation*: D is the first dispatch of a transition
    still open. *closable*: ``False`` when D could not be closed.
    """

    record: Mapping[str, Any] | None
    admission_notice: bool = False
    unknown_to_host: bool = False
    activation: bool = False
    closable: bool = True


@dataclass(frozen=True, slots=True)
class Verdict:
    """One row's result. *row* is ``None`` while nothing is decided yet (a step to take
    first); *code*, *outcome_class* and *delivery* are what the task settles with; *hold* the
    hold it opens. No row re-sends N (:attr:`RESEND`)."""

    row: Row | None
    step: Step
    outcome_class: OutcomeClass | None = None
    code: ErrorCode | None = None
    delivery: DeliveryOutcome | None = None
    hold: HoldKind | None = None

    RESEND: ClassVar[bool] = False


UNAVAILABLE = Verdict(
    Row.UNAVAILABLE,
    Step.HOLD,
    OutcomeClass.UNKNOWN,
    ErrorCode.OUTCOME_UNKNOWN,
    DeliveryOutcome.UNKNOWN,
    HoldKind.OUTCOME_UNKNOWN,
)
NEVER_LEFT = Verdict(
    Row.NEVER_LEFT,
    Step.SETTLE,
    OutcomeClass.CONFIRMED_FAILURE,
    ErrorCode.NOT_STARTED,
    DeliveryOutcome.NOT_RELEASED,
)


def reconcile(evidence: Evidence) -> Verdict:
    """Section 8.6's table for dispatch D: the first row that applies decides."""
    if evidence.unknown_to_host:
        return Verdict(Row.UNKNOWN_TO_HOST, Step.HOLD, hold=HoldKind.INTEGRITY_FAILURE)
    if evidence.activation:
        return Verdict(Row.ACTIVATION, Step.COORDINATOR)
    record = evidence.record
    if record is None or not evidence.closable:
        return UNAVAILABLE
    state = record.get("state")
    found = record.get("document")
    document: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    outcome = document.get("outcome")
    if isinstance(outcome, Mapping):
        return outcome_verdict(outcome, admission_notice=evidence.admission_notice)
    if not isinstance(document.get("start"), Mapping):
        if evidence.admission_notice:
            # An admission the host holds for a dispatch whose record shows no start: the
            # record is not intact (section 8.6, record integrity).
            return UNAVAILABLE
        if state == NEVER_OPENED or state == "closed":
            return NEVER_LEFT
        return Verdict(None, Step.CLOSE)
    if state in ENDED_STATES:
        return UNAVAILABLE  # started and ended, yet no outcome kept: not intact
    return Verdict(None, Step.FOLLOW)


def outcome_verdict(outcome: Mapping[str, Any], *, admission_notice: bool) -> Verdict:
    """The rows for an ended dispatch's outcome. One the launcher saw to its end is used as
    reported (row 1; R1's success rule applies when it settles). One it lost at its restart,
    with no result kept, is judged by the evidence its record kept (rows 2 to 4): the
    delivery as the launcher stated it from that record (D32), the host's admission notice,
    and its cgroup as the restart's sweep left it."""
    if outcome.get("state") != LOST:
        return Verdict(Row.APPLIED, Step.SETTLE)
    try:
        delivery = DeliveryOutcome(str(outcome.get("delivery")))
    except ValueError:
        delivery = DeliveryOutcome.UNKNOWN
    if admission_notice or delivery is DeliveryOutcome.ADMITTED or outcome.get("admitted") is True:
        if outcome.get("cgroup_empty") is True:
            return Verdict(
                Row.TURN_HAPPENED,
                Step.SETTLE,
                OutcomeClass.CONFIRMED_EXIT,
                ErrorCode.EXECUTION_INTERRUPTED,
                DeliveryOutcome.ADMITTED,
            )
        return Verdict(
            Row.TURN_HAPPENED,
            Step.SETTLE,
            OutcomeClass.UNKNOWN,
            ErrorCode.OUTCOME_UNKNOWN,
            DeliveryOutcome.ADMITTED,
            HoldKind.ORPHAN_RUNNING,
        )
    if delivery is DeliveryOutcome.NOT_RELEASED:
        return NEVER_LEFT
    return Verdict(
        Row.MAY_HAVE_LEFT,
        Step.SETTLE,
        OutcomeClass.UNKNOWN,
        ErrorCode.OUTCOME_UNKNOWN,
        DeliveryOutcome.UNKNOWN,
        HoldKind.OUTCOME_UNKNOWN,
    )


def judged_outcome(outcome: Mapping[str, Any], verdict: Verdict) -> dict[str, Any]:
    """A lost dispatch's outcome as the verdict states it, for the settlement: its code and
    delivery replaced, the launcher's message kept with what the record established."""
    message = outcome.get("message")
    said = message if isinstance(message, str) and message.strip() else "The dispatch was lost."
    if verdict.row is Row.NEVER_LEFT:
        found = (
            "Its record shows the prompt never left (delivery not_released): no turn happened, "
            "and nothing was started (not_started)."
        )
    elif verdict.row is Row.MAY_HAVE_LEFT:
        found = (
            "Its record shows the prompt released, or handed over on a mode qualified only by "
            "the barrier, with no response: the provider may have taken it, so the outcome is "
            "unknown."
        )
    elif verdict.outcome_class is OutcomeClass.CONFIRMED_EXIT:
        found = "A turn happened (its admission is recorded); the process is confirmed gone."
    else:
        found = (
            "A turn happened (its admission is recorded), and the launcher could not confirm "
            "the process gone: the outcome is unknown."
        )
    code = verdict.code if verdict.code is not None else ErrorCode.OUTCOME_UNKNOWN
    delivery = verdict.delivery if verdict.delivery is not None else DeliveryOutcome.UNKNOWN
    return {
        **outcome,
        "error_code": code.value,
        "message": f"{said} {found}",
        "delivery": delivery.value,
        "reconciled_row": None if verdict.row is None else int(verdict.row),
    }


def _not_intact_why(found: Mapping[str, Any]) -> str:
    """Why a record the reconciliation read is not intact (row 5 of :func:`reconcile`)."""
    inner = found.get("document")
    document: Mapping[str, Any] = inner if isinstance(inner, Mapping) else {}
    if not isinstance(document.get("start"), Mapping):
        return "it shows no start, though the host holds the dispatch's admission"
    return "it shows the dispatch ended with no outcome kept"


def tools_left_open(commands: Sequence[CommandRow], dispatch_id: str) -> bool:
    """From the host's own record of the commands it sent for *dispatch_id*: whether the
    executor may hold its tools open (``open_tools`` sent and not refused, no ``close_tools``
    shown applied)."""
    opened = closed = False
    for row in commands:
        if row.link != "executor" or _payload_dispatch(row) != dispatch_id:
            continue
        state = None if row.receipt is None else row.receipt.get("state")
        if row.kind == ExecutorCommandKind.OPEN_TOOLS.value and state in POSSIBLE_RECEIPTS:
            opened = True
        elif row.kind == ExecutorCommandKind.CLOSE_TOOLS.value and state == "applied":
            closed = True
    return opened and not closed


def _payload_dispatch(row: CommandRow) -> str | None:
    payload = row.document.get("payload")
    found = payload.get("dispatch_id") if isinstance(payload, Mapping) else None
    return found if isinstance(found, str) else None


def resolutions_for(kind: HoldKind) -> frozenset[str]:
    """The resolutions you may sign for a hold of *kind* (section 8.4 step 8): ``discard`` or
    ``adopt`` for an uncertain activation, none for A's drain hold (released only by its
    evidence, D33), and ``release`` for every other kind: your decision lifting the hold, the
    record keeping what was established."""
    if kind is HoldKind.ACTIVATION_UNCERTAIN:
        return frozenset({RESOLUTION_DISCARD, RESOLUTION_ADOPT})
    if kind is HoldKind.DRAIN_PENDING:
        return frozenset()
    return frozenset({RESOLUTION_RELEASE})


def _refusal_code(reason: str | None) -> ErrorCode:
    """A component's refusal reason as an error code (``decision_mismatch`` otherwise)."""
    try:
        return ErrorCode(reason or "")
    except ValueError:
        return ErrorCode.DECISION_MISMATCH


class ReconcilingAuthority(SessionAuthority):
    """The session authority with section 8.6's reconciliation (see the module's text)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._started_at = self._now()
        # Set when a component reported a command the host has no record of (row 6): the
        # host's store was restored, and section 6.6's restore rule applies.
        self._restore_detected = False
        # Set on a thread while it follows a dispatch's record (:meth:`_follow`).
        self._following = threading.local()
        self._launcher.on_integrity = self._link_integrity
        self._executor.on_integrity = self._link_integrity
        self._relay.on_integrity = self._link_integrity

    @property
    def restore_detected(self) -> bool:
        """Whether a restore of the host's store was detected since this start (row 6)."""
        return self._restore_detected

    def _reply_may_be_lost(self, task: TaskRecord) -> bool:
        """R2 section 6.3: once a restore of the host's store was detected, a reply to a task
        accepted before this start may have been recorded and lost with it; a task accepted
        since keeps every reply it was sent."""
        return self._restore_detected and task.accepted_at < self._started_at

    # --- record integrity (section 8.6) -------------------------------------------------

    def _link_integrity(
        self, link: str, problem: str, facts: Mapping[str, Any], unknown_to_host: bool
    ) -> None:
        """A link found its component's record not intact: one ``integrity_failure`` hold for
        it (no engagement: nothing is admitted anywhere until you resolve it), and the
        component's facts kept in the timeline as evidence."""
        if unknown_to_host:
            self._restore_detected = True
        now = self._now()
        with self._lock:
            for hold in self._store.open_holds():
                if hold.kind is HoldKind.INTEGRITY_FAILURE and hold.detail == problem:
                    return
            with self._store.transaction():
                self._store.record(
                    "link_integrity_failure",
                    now,
                    epoch=self._epoch.value,
                    subject=link,
                    detail={
                        "problem": problem,
                        "row": int(Row.UNKNOWN_TO_HOST) if unknown_to_host else None,
                        "facts": {
                            key: facts.get(key)
                            for key in (
                                "instance_id",
                                "epoch",
                                "started_at",
                                "last_command_sequence",
                                "last_record_sequence",
                            )
                        },
                    },
                )
        self.open_hold(HoldKind.INTEGRITY_FAILURE, problem)
        if unknown_to_host:
            self._restore_returned_requests()

    def _enforcement_summary(self) -> dict[str, Any]:
        summary = super()._enforcement_summary()
        summary["launcher"]["gate_refusals_since_start"] = self._store.notice_count(
            "gate_refused", since=self._started_at
        )
        summary["launcher"]["store"] = self._launcher.store_condition
        summary.setdefault("host", {})["store"] = self._store.condition()
        return summary

    def _executor_summary(self) -> dict[str, Any]:
        summary = super()._executor_summary()
        summary["store"] = self._executor.store_condition
        return summary

    # --- disk pressure (section 8.6) ----------------------------------------------------

    def _storage_problem(self) -> str | None:
        """The first store that cannot be written (the host's own, then the launcher's
        and the executor's as each last said), as a sentence; ``None`` while each one
        can be."""
        for name, condition in (
            ("host", self._store.condition()),
            ("launcher", self._launcher.store_condition),
            ("executor", self._executor.store_condition),
        ):
            if condition is not None and condition.get("writable") is False:
                return (
                    f"The {name}'s store cannot be written (since {condition.get('since')}: "
                    f"{condition.get('detail')})"
                )
        return None

    def _require_links(self, *, bound: bool, task_id: str | None) -> None:
        """Section 8.1 step 7, then section 8.6's disk pressure: nothing is taken in while
        a store cannot be written (``storage_unavailable``)."""
        super()._require_links(bound=bound, task_id=task_id)
        problem = self._storage_problem()
        if problem is not None:
            raise AuthorityError(
                ErrorCode.STORAGE_UNAVAILABLE, f"{problem}; nothing was taken in.", task_id=task_id
            )

    def _commit_wait(self, task: TaskRecord) -> str | None:
        """No dispatch while a store cannot be written: the commitment waits
        (``storage``), recording nothing, and goes on once every store can be written
        again."""
        found = super()._commit_wait(task)
        if found is None and self._storage_problem() is not None:
            return "storage"
        return found

    def _commit(self, task_id: str) -> DispatchRun | None:
        """The commitment, waiting out a store that failed under it: the transaction was
        refused whole, so it is tried again (every recheck first) once it can be."""
        while True:
            try:
                return super()._commit(task_id)
            except StorageUnavailableError as exc:
                LOG.warning("the commitment of task %s waits for the store: %s", task_id, exc)
                self._sleep(DISPATCH_POLL_SECONDS)

    def _host_quiescent(self, transition: SelectionTransition) -> bool:
        """An approved change waits as well while a store cannot be written: nothing is
        recorded for it meanwhile, and it goes on (or closes by its own rechecks) once
        every store can be."""
        return super()._host_quiescent(transition) and self._storage_problem() is None

    # --- a lost answer to open_dispatch (section 8.6, dispatch opening) ------------------

    def _open(self, run: DispatchRun) -> bool:
        try:
            return super()._open(run)
        except HeldError:
            pass  # the answer was not obtained; the base opened dispatch_open_unknown
        run.holds.add(HoldKind.DISPATCH_OPEN_UNKNOWN.value)
        found = self._reconciliation_read(run.dispatch_id)
        now = self._now()
        if found.get("state") == NEVER_OPENED:
            with self._lock, self._store.transaction():
                self._release_open_unknown(run.task_id, "launcher_never_opened", now)
            run.dispatch_maybe_open = False
            run.refusal = "dispatch_never_opened"
            self._not_started(
                run,
                ErrorCode.NOT_STARTED,
                f"The launcher never opened dispatch {run.dispatch_id} (dispatch_never_opened): "
                "its id is tombstoned there, and nothing was started.",
                "dispatch_never_opened",
            )
            return False
        with self._lock, self._store.transaction():
            self._release_open_unknown(run.task_id, "launcher_record_opened", now)
        self._update_task(run, dispatch_state=DispatchState.OPENED)
        self._note(
            run,
            "dispatch_opened",
            {"deadline_at": format_time(run.grant.deadline_at), "evidence": "launcher_record"},
        )
        if run.grant.is_activation:
            self._activation_opened(run)
        return True

    def _reconciliation_read(self, dispatch_id: str) -> dict[str, Any]:
        """``GET /l1/dispatches/<id>?reconcile=1`` until the launcher answers: silence never
        establishes anything (section 8.6). A record found not intact answers nothing
        either: the dispatch stays held (``dispatch_open_unknown``, its slot kept) for the
        next start's reconciliation, after your resolution."""
        while True:
            self._check_closing()
            if self._launcher.record_unavailable:
                raise HeldError
            try:
                return self._launcher.reconcile_dispatch(dispatch_id)
            except LinkError:
                self._sleep(DISPATCH_POLL_SECONDS)

    # --- a record found not intact (section 8.6, record integrity; row 5) ---------------

    def _follow(self, run: DispatchRun) -> dict[str, Any] | None:
        """The base's follow of D's record to its process's end, ended as soon as the
        launcher's record is found not intact (its instance changed or its sequence went
        back): it is unavailable then, and nothing it shows afterwards decides D. D's
        outcome is unknown (:meth:`_unavailable`)."""
        problem = self._record_problem()
        if problem is None:
            self._following.active = True
            try:
                return super()._follow(run)
            except _RecordNotIntactError as exc:
                problem = str(exc)
            finally:
                self._following.active = False
        return self._unavailable(run, problem)

    def _check_closing(self) -> None:
        """The base's (the host stops), and on a thread following a dispatch's record, that
        record found not intact: the follow ends there (:meth:`_follow`)."""
        super()._check_closing()
        if getattr(self._following, "active", False):
            problem = self._record_problem()
            if problem is not None:
                raise _RecordNotIntactError(problem)

    def _record_problem(self) -> str | None:
        """Why the launcher's record is unavailable (not intact), if it is."""
        problem = self._launcher.integrity_problem
        return problem if problem is not None and self._launcher.record_unavailable else None

    def _unavailable(self, run: DispatchRun, why: str) -> dict[str, Any]:
        """Section 8.6's fifth row as the outcome the base settles: unknown, the delivery as
        the host recorded it (``admitted`` once it was, so never ``not_started``), and nothing
        shown ended: the process is taken as possible, and the one ``outcome_unknown`` hold
        (the termination step's ``orphan_running`` folded into it) keeps the slot until your
        release."""
        run.process_possible = True
        run.holds.add(HoldKind.ORPHAN_RUNNING.value)  # the outcome_unknown hold says it
        return {
            "error_code": ErrorCode.OUTCOME_UNKNOWN.value,
            "message": f"The launcher's record of dispatch {run.dispatch_id} is unavailable "
            f"({why}); the outcome is unknown.",
            "delivery": DeliveryOutcome.UNKNOWN.value,
            "cgroup_empty": None,
        }

    def _task_admitted(self, task: TaskRecord) -> bool:
        """The host recorded the task's dispatch admitted, or holds its admission notice."""
        return (
            task.delivery is DeliveryOutcome.ADMITTED
            or self._store.admission_notice(str(task.dispatch_id)) is not None
        )

    # --- an outcome the launcher lost (rows 2 to 4) ------------------------------------

    def _settle(self, run: DispatchRun, outcome: dict[str, Any] | None) -> None:
        if outcome is not None:
            verdict = outcome_verdict(outcome, admission_notice=self._admitted(run))
            if verdict.row is not Row.APPLIED:
                if verdict.hold is HoldKind.ORPHAN_RUNNING:
                    run.holds.add(HoldKind.OUTCOME_UNKNOWN.value)  # the orphan hold says it
                outcome = judged_outcome(outcome, verdict)
        super()._settle(run, outcome)

    def _admitted(self, run: DispatchRun) -> bool:
        """The host recorded the dispatch admitted, or holds its admission notice."""
        return run.admitted or self._store.admission_notice(run.dispatch_id) is not None

    # --- an extension decided after its dispatch ended (section 6.6) --------------------

    def _carry_extension(self, decision_id: str) -> None:
        """The base's, then each side's facts for the extension once more if its outcome came
        after the task settled: the settlement and the termination refresh only the extensions
        already decided, and a restart can end the process while the launcher's record is
        still asked by the decision id."""
        super()._carry_extension(decision_id)
        row = self._store.extension(decision_id)
        if row is None or row.outcome == ExtensionOutcome.SENT.value:
            return
        task = self._store.task(row.task_id)
        if task is None or not task.is_settled:
            return  # its settlement and its termination refresh them
        try:
            found = self._launcher.dispatch(row.dispatch_id)
        except LinkError:
            return  # unreadable records change nothing
        document = found.get("document") if isinstance(found, Mapping) else None
        try:
            grant = DispatchGrant.from_dict(
                document.get("grant") if isinstance(document, Mapping) else None
            )
        except ValueError:
            return
        self._refresh_enforcement(
            DispatchRun(
                task.task_id,
                row.dispatch_id,
                grant,
                None,
                None,
                None,
                exec_digest=grant.exec_token_sha256,
                control_digest="",
            )
        )

    # --- a host start (sections 6.6 and 8.6) --------------------------------------------

    def resume_transitions(self) -> None:
        super().resume_transitions()
        self.reconcile_dispatches()

    def reconcile_dispatches(self) -> None:
        """Every ordinary task an earlier epoch left dispatched and unsettled, and every
        settled one whose termination was never verified, carried again from the launcher's
        record, one at a time on one thread; the slot is the first one's from now (a task
        taken in meanwhile waits at its commitment)."""
        pending = [
            task.task_id
            for task in self._store.tasks_to_reconcile()
            if not self._carried_by_coordinator(task)
        ]
        if not pending:
            return
        with self._lock:
            self._slot = pending[0]
        with self._dispatch_lock:
            if self._closing.is_set() or RECONCILER in self._dispatchers:
                return
            thread = threading.Thread(
                target=self._reconcile_all,
                args=(pending,),
                name="orbital-host-reconcile",
                daemon=True,
            )
            self._dispatchers[RECONCILER] = thread
        thread.start()

    def _carried_by_coordinator(self, task: TaskRecord) -> bool:
        """A transition's first task while its transition is open: the coordinator's (section
        8.4 steps 5 and 6, by transition id; row 7)."""
        if task.transition_id is None:
            return False
        transition = self._store.transition(task.transition_id)
        return transition is not None and transition.is_open

    def _reconcile_all(self, task_ids: list[str]) -> None:
        try:
            for task_id in task_ids:
                self._reconcile_task(task_id)
        except StoppingError:
            LOG.info("the reconciliation stopped; its tasks stay as recorded")
        except StorageUnavailableError as exc:
            LOG.warning("the store failed during the reconciliation: %s", exc)
        except Exception:
            LOG.exception("the reconciliation failed")
        finally:
            with self._dispatch_lock:
                self._dispatchers.pop(RECONCILER, None)

    def _reconcile_task(self, task_id: str) -> None:
        task = self._store.task(task_id)
        if task is None or task.dispatch_id is None:
            return
        with self._lock:
            self._slot = task_id
        found = self._read_held(task)
        commands = self._store.commands_for(task.dispatch_id)
        tools = tools_left_open(commands, task.dispatch_id)
        if found is None:
            self._settle_unavailable(task, tools, self._record_problem() or "not intact")
            return
        if found.get("state") == NEVER_OPENED:
            if self._task_admitted(task):
                # Whatever a record shows, an admitted dispatch is never not_started.
                self._settle_unavailable(
                    task, tools, "it has no trace of the dispatch, whose admission the host holds"
                )
                return
            self._settle_never_opened(task, tools)
            return
        run = self._rebuilt(task, found, tools)
        if not task.is_settled:
            verdict = reconcile(Evidence(found, admission_notice=run.admitted))
            outcome: dict[str, Any] | None = None
            if verdict.step is Step.CLOSE or (
                verdict.step is Step.SETTLE and verdict.row is Row.NEVER_LEFT
            ):
                outcome = self._closed_unstarted(run)
            elif verdict.step is Step.HOLD:
                outcome = self._unavailable(run, _not_intact_why(found))
            if outcome is None:
                outcome = self._follow(run)
            self._settle(run, outcome)
        self._close_both(run)
        self._await_termination(run)

    def _read_held(self, task: TaskRecord) -> dict[str, Any] | None:
        """The launcher's record of the task's dispatch under this epoch's lease, the
        reconciliation read tombstoning an id never opened. While the launcher cannot be
        read the task is held (``dispatch_open_unknown`` while its opening was never
        answered, ``outcome_unknown`` once it was opened), its slot kept, and asked again;
        the hold is released on the answer. ``None`` once the record is found not intact:
        it is unavailable (row 5), and the hold stays."""
        dispatch_id = str(task.dispatch_id)
        hold: RecoveryHold | None = None
        waited = 0.0
        while True:
            self._check_closing()
            if self._record_problem() is not None:
                return None
            if self._leased():
                try:
                    found = self._launcher.reconcile_dispatch(dispatch_id)
                except LinkError:
                    pass
                else:
                    if hold is not None:
                        self._release_reconciled(hold, "launcher_record")
                    return found
            if hold is None and waited >= LEASE_WAIT_SECONDS:
                kind = (
                    HoldKind.DISPATCH_OPEN_UNKNOWN
                    if task.dispatch_state is DispatchState.COMMITTED
                    else HoldKind.OUTCOME_UNKNOWN
                )
                hold = self.open_hold(
                    kind,
                    f"the launcher's record of dispatch {dispatch_id} cannot be read since the "
                    "host restarted",
                    engagement_id=task.engagement_id,
                    task_id=task.task_id,
                    session_id=task.claude_session_id,
                )
            self._sleep(DISPATCH_POLL_SECONDS)
            waited += DISPATCH_POLL_SECONDS

    def _release_reconciled(self, hold: RecoveryHold, evidence: str) -> None:
        now = self._now()
        with self._lock, self._store.transaction():
            current = self._store.hold(hold.hold_id)
            if current is None or not current.is_open:
                return
            self._store.put_hold(current.released(now, "reconciled", evidence=evidence))
            self._store.record(
                "hold_released",
                now,
                epoch=self._epoch.value,
                subject=hold.hold_id,
                detail={"kind": hold.kind.value, "evidence": evidence},
            )

    def _rebuilt(self, task: TaskRecord, found: Mapping[str, Any], tools: bool) -> DispatchRun:
        """The dispatch as the launcher's record and the host's own show it: never its prompt
        or tokens (gone with the earlier epoch), so it is never started again."""
        dispatch_id = str(task.dispatch_id)
        inner = found.get("document")
        document: Mapping[str, Any] = inner if isinstance(inner, Mapping) else {}
        try:
            grant = DispatchGrant.from_dict(document.get("grant"))
        except ValueError as exc:
            raise StorageUnavailableError(
                f"the launcher's record of dispatch {dispatch_id} is not intact: {exc}"
            ) from None
        # The task's open holds: one the wait for the record released opens again if needed.
        known = {
            hold.kind.value for hold in self._store.holds_of_task(task.task_id) if hold.is_open
        }
        outcome = document.get("outcome")
        run = DispatchRun(
            task.task_id,
            dispatch_id,
            grant,
            None,
            None,
            None,
            exec_digest=grant.exec_token_sha256,
            control_digest="",
            tools_maybe_open=tools,
            dispatch_maybe_open=found.get("state") != "closed",
            # An admitted dispatch's process ran, whatever the record shows of its start.
            process_possible=isinstance(document.get("start"), Mapping)
            or self._task_admitted(task),
            running=task.dispatch_state is DispatchState.RUNNING,
            admitted=self._task_admitted(task),
            holds=known,
        )
        self._live_tokens.note(run)  # its exec token's digest (R2 section 6.7)
        # Settled before the restart: its cgroup as the outcome showed it; started with no
        # outcome kept, nothing shows it empty.
        if isinstance(outcome, Mapping):
            run.launch_empty = outcome.get("cgroup_empty") is True
        else:
            run.launch_empty = not run.process_possible
        return run

    def _closed_unstarted(self, run: DispatchRun) -> dict[str, Any] | None:
        """An opened dispatch the earlier epoch never started: closed now, and only on the
        launcher's record that it closed with no start does the task fail ``not_started``
        (row 2). ``None`` when the record shows a start after all: it is followed."""
        while True:
            self._check_closing()
            problem = self._record_problem()
            if problem is not None:
                return self._unavailable(run, problem)
            found = self._never_started(run)
            if found is not None:
                found["message"] = (
                    "The host service restarted after the dispatch was opened and before it "
                    "started (host_restarted); the launcher closed it with no process started."
                )
                return found
            try:
                again = self._launcher.dispatch(run.dispatch_id)
            except LinkError:
                again = None
            inner = None if again is None else again.get("document")
            if isinstance(inner, Mapping) and isinstance(inner.get("start"), Mapping):
                run.process_possible = True
                return None
            self._sleep(DISPATCH_POLL_SECONDS)

    def _settle_never_opened(self, task: TaskRecord, tools: bool) -> None:
        """The launcher never opened the task's dispatch and, its id tombstoned, never will:
        the tools the executor may hold are closed, and the task fails ``not_started``
        (``host_restarted``) with nothing to terminate; its slot is released."""
        dispatch_id = str(task.dispatch_id)
        if tools:
            self._close_tools(dispatch_id)
        code = ErrorCode.NOT_STARTED
        message = (
            "The host service restarted before the launcher opened the dispatch "
            "(host_restarted); its id is tombstoned there, and nothing was started."
        )
        now = self._now()
        with self._lock:
            current = self._store.task(task.task_id)
            with self._store.transaction():
                if current is not None and not current.is_settled:
                    settled = current.with_changes(
                        status=code.category,
                        error=ErrorDetail(code, message),
                        outcome_class=OutcomeClass.CONFIRMED_FAILURE,
                        delivery=DeliveryOutcome.NOT_RELEASED,
                        dispatch_state=DispatchState.SETTLED,
                        settled_at=now,
                        termination=Termination(TerminationState.VERIFIED, now, 0),
                    )
                    self._store.put_task(settled)
                    self._store.clear_task_prompt(task.task_id)
                    self._store.record(
                        "task_settled",
                        now,
                        epoch=self._epoch.value,
                        subject=task.task_id,
                        detail={
                            "dispatch_id": dispatch_id,
                            "status": settled.status.value,
                            "code": code.value,
                            "reason": "host_restarted",
                            "outcome_class": OutcomeClass.CONFIRMED_FAILURE.value,
                            "delivery": DeliveryOutcome.NOT_RELEASED.value,
                            "evidence": "launcher_never_opened",
                        },
                    )
                elif current is not None and current.termination.state is TerminationState.PENDING:
                    self._store.put_task(
                        current.with_changes(
                            termination=Termination(TerminationState.VERIFIED, now, 0)
                        )
                    )
                self._release_open_unknown(task.task_id, "launcher_never_opened", now)
            if self._slot == task.task_id:
                self._slot = None

    def _close_tools(self, dispatch_id: str) -> None:
        executor = self._executor
        self._deliver(
            lambda: executor.send(ExecutorCommandKind.CLOSE_TOOLS, {"dispatch_id": dispatch_id}),
            executor.resend,
            executor.command_status,
            COMMAND_BUDGET_SECONDS,
        )

    def _settle_unavailable(self, task: TaskRecord, tools: bool, why: str) -> None:
        """Section 8.6's fifth row at a start, with no record to rebuild the dispatch from:
        the launcher's record is not intact, or has no trace of a dispatch whose admission
        the host holds (never ``not_started``, whatever a record shows). The tools the
        executor may hold are closed; an unsettled task settles ``unknown``, its delivery
        as the host recorded it; and one hold keeps the slot until your release, since
        nothing shows the process ended: ``outcome_unknown``, or ``orphan_running`` for a
        task settled before the restart."""
        dispatch_id = str(task.dispatch_id)
        if tools:
            self._close_tools(dispatch_id)
        admitted = self._task_admitted(task)
        code = ErrorCode.OUTCOME_UNKNOWN
        message = (
            f"The launcher's record of dispatch {dispatch_id} is unavailable ({why}); the "
            "outcome is unknown."
        )
        kind = HoldKind.OUTCOME_UNKNOWN
        now = self._now()
        with self._lock:
            current = self._store.task(task.task_id)
            if current is None:
                return
            if current.is_settled:
                kind = HoldKind.ORPHAN_RUNNING
            else:
                delivery = DeliveryOutcome.ADMITTED if admitted else DeliveryOutcome.UNKNOWN
                settled = current.with_changes(
                    status=code.category,
                    error=ErrorDetail(code, message),
                    outcome_class=OutcomeClass.UNKNOWN,
                    delivery=delivery,
                    dispatch_state=DispatchState.SETTLED,
                    settled_at=now,
                )
                with self._store.transaction():
                    self._store.put_task(settled)
                    self._store.record(
                        "task_settled",
                        now,
                        epoch=self._epoch.value,
                        subject=task.task_id,
                        detail={
                            "dispatch_id": dispatch_id,
                            "status": settled.status.value,
                            "code": code.value,
                            "outcome_class": OutcomeClass.UNKNOWN.value,
                            "delivery": delivery.value,
                            "evidence": "launcher_record_unavailable",
                        },
                    )
            open_kinds = {
                hold.kind for hold in self._store.holds_of_task(task.task_id) if hold.is_open
            }
        if open_kinds & {kind, HoldKind.OUTCOME_UNKNOWN, HoldKind.DISPATCH_OPEN_UNKNOWN}:
            return  # the hold the wait for the record opened says it
        detail = (
            f"the launcher's record of dispatch {dispatch_id} is unavailable ({why})"
            if kind is HoldKind.OUTCOME_UNKNOWN
            else f"the launcher's record of dispatch {dispatch_id} is unavailable ({why}): "
            "nothing shows its process ended"
        )
        self.open_hold(
            kind,
            detail,
            engagement_id=task.engagement_id,
            task_id=task.task_id,
            session_id=task.claude_session_id,
        )

    # --- section 6.6's restore rule -------------------------------------------------------

    def _return_request(self, transition: SelectionTransition, now: datetime) -> None:
        """A superseded decision's request returns to ``pending`` (the base), except after a
        detected restore of the host store: the restored store cannot show whether it was
        applied, so its outcome is unknown; the request closes ``unknown`` (a creation's
        reserved session id retired with it), and the attempt's dispatch and first-task ids
        are retired for good; an existing target keeps its id."""
        if not self._restore_detected:
            super()._return_request(transition, now)
            return
        if transition.request_id is not None:
            request = self._store.request(transition.request_id)
            if request is not None and request.state is RequestState.APPROVED:
                self._close_request(request, RequestState.UNKNOWN, now, RESTORE_DETECTED)
        self._retire_attempt(transition, None, now)

    def _restore_returned_requests(self) -> None:
        """Section 6.6's restore rule for the requests this epoch's start returned to
        ``pending``: the start supersedes a decision still at event 1 as the epoch begins
        (``begin_epoch``), before the links' first hello can detect a restore (section 8.6:
        the superseded requests return to ``pending`` only when the links are reconciled
        without one). Once one is detected, each such request still pending as it was
        returned closes ``unknown`` instead, its attempt's first-task id retired, and a
        creation's reserved session id with it; an existing target keeps its id, and Codex
        proposes again. At a start this runs at the first hello, before any server takes
        anything."""
        now = self._now()
        with self._lock:
            for entry in self._store.timeline_of("decision_superseded", self._epoch.value):
                request_id = entry.detail.get("request_id")
                request = self._store.request(request_id) if isinstance(request_id, str) else None
                if (
                    request is None
                    or request.state is not RequestState.PENDING
                    or not request.superseded_decision_ids
                    or request.superseded_decision_ids[-1] != entry.subject
                ):
                    continue
                transition_id = entry.detail.get("transition_id")
                transition = (
                    self._store.transition(transition_id)
                    if isinstance(transition_id, str)
                    else None
                )
                with self._store.transaction():
                    self._close_request(request, RequestState.UNKNOWN, now, RESTORE_DETECTED)
                    self._retire_attempt(transition, request, now)

    def _retire_attempt(
        self,
        transition: SelectionTransition | None,
        request: SessionRequest | None,
        now: datetime,
    ) -> None:
        """The restore rule's retirements, in the caller's transaction: the attempt's
        dispatch and first-task ids for good, and the outcome recorded ``unknown``."""
        first_task = None if transition is None else transition.first_task_id
        if first_task is None and request is not None:
            first_task = request.first_task_id
        dispatch = None if transition is None else transition.dispatch_id
        for retired, kind in ((dispatch, "dispatch"), (first_task, "task")):
            if retired is not None and not self._store.is_retired(retired):
                self._store.retire(retired, kind, RESTORE_DETECTED, now)
        subject = (
            (request.request_id if request is not None else None)
            or (None if transition is None else transition.request_id)
            or (None if transition is None else transition.transition_id)
        )
        self._store.record(
            "request_outcome_unknown",
            now,
            epoch=self._epoch.value,
            subject=subject,
            detail={
                "transition_id": None if transition is None else transition.transition_id,
                "reason": RESTORE_DETECTED,
            },
        )

    # --- your resolutions (section 8.4 step 8) ------------------------------------------

    def _resolvable(self, hold_id: str | None, resolution: str | None) -> RecoveryHold:
        """The open hold *hold_id*, if *resolution* is one its kind takes (call it under the
        lock); an uncertain activation's transition must still be uncertain."""
        hold = None if hold_id is None else self._store.hold(hold_id)
        if hold is None:
            raise AuthorityError(ErrorCode.HOLD_NOT_FOUND, f"No hold with id {hold_id} is known.")
        if not hold.is_open:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"Hold {hold_id} was already released ({hold.resolution}).",
            )
        allowed = resolutions_for(hold.kind)
        if resolution not in allowed:
            taken = (
                "it is released only by its evidence (D33)"
                if not allowed
                else "it is resolved as " + " or ".join(sorted(allowed))
            )
            raise AuthorityError(
                ErrorCode.DECISION_UNSUPPORTED, f"Hold {hold_id} is {hold.kind.value}: {taken}."
            )
        if hold.kind is HoldKind.ACTIVATION_UNCERTAIN:
            self._uncertain_hold(hold_id)
        return hold

    def _issue_resolve(
        self, order: Mapping[str, Any], decision_id: str, decided_by: str
    ) -> dict[str, Any]:
        """``recover_resolve``'s document: ``discard`` (the base), ``release``, or for
        ``adopt`` the adoption's own ``select_existing`` document (:meth:`_issue_adoption`)."""
        hold_id = _order_text(order, "hold_id")
        resolution = _order_text(order, "resolution")
        if not is_uuid(hold_id):
            raise AuthorityError(ErrorCode.INVALID_REQUEST, "hold_id must be a canonical UUID.")
        with self._lock:
            hold = self._resolvable(hold_id, resolution)
        if resolution == RESOLUTION_DISCARD:
            return super()._issue_resolve(order, decision_id, decided_by)
        if resolution == RESOLUTION_ADOPT:
            return self._issue_adoption(order, decision_id, decided_by, hold)
        with self._lock:
            now = self._now()
            hold = self._resolvable(hold_id, resolution)
            engagement = self._require_engagement(hold.engagement_id)
            return self._render(
                OperatorDecision(
                    decision_id=decision_id,
                    operation=DecisionOperation.RECOVER_RESOLVE,
                    verdict=DecisionVerdict.APPROVE,
                    engagement_id=engagement.engagement_id,
                    authorization_epoch=self._epoch.value,
                    approval_expires_at=_approval_time(order, now, None),
                    decided_by=decided_by,
                    decided_at=now,
                    hold_id=hold_id,
                    resolution=resolution,
                ),
                now,
            )

    def _issue_adoption(
        self,
        order: Mapping[str, Any],
        decision_id: str,
        decided_by: str,
        hold: RecoveryHold,
    ) -> dict[str, Any]:
        """``--as adopt`` (section 8.4 step 8): a new decision and a new transition adopting
        the uncertain transition's target with the first input you give, its ``history`` the
        transcript as it is (any unverified addition included), described by the launcher
        without recording. The document shows the hold it resolves and that note, outside the
        signed bytes; nothing changes until you sign it."""
        with self._lock:
            _, transition = self._uncertain_hold(hold.hold_id)
        session_id = transition.to_session_id
        brief = _order_text(order, "brief")
        brief_bytes = encode_text(brief)
        if len(brief_bytes) > MAX_BRIEF_BYTES:
            raise AuthorityError(
                ErrorCode.PAYLOAD_TOO_LARGE, f"The brief exceeds {MAX_BRIEF_BYTES} bytes."
            )
        purpose = _order_optional_text(order, "purpose")
        included = _included_instructions(order.get("instructions"))
        # R2 section 8.1: the worker skill registered first, as for every document.
        engagement_id = self._prepare_document(transition.engagement_id)
        try:
            answer = self._launcher.context(session_id, as_is=True, engagement=engagement_id)
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                f"The launcher could not describe the session's transcript as it is: {exc}.",
            ) from None
        context, sources = context_from_launcher(answer, session_id, included)
        session = answer.get("session")
        if isinstance(session, Mapping) and session.get("process") is not None:
            raise AuthorityError(
                ErrorCode.SESSION_UNAVAILABLE,
                f"A process still holds session {session_id}; it can be adopted once it ended.",
            )
        with self._lock:
            now = self._now()
            hold, transition = self._uncertain_hold(hold.hold_id)
            engagement = self._require_engagement(transition.engagement_id)
            eid = engagement.engagement_id
            others = [held for held in self._open_holds(eid) if held.hold_id != hold.hold_id]
            if others:
                raise AuthorityError(
                    ErrorCode.SELECTION_HELD,
                    f"Hold {others[0].hold_id} ({others[0].kind.value}) is open too; resolve "
                    "it first.",
                )
            selection = self._store.current_selection(eid)
            known = self._store.session(session_id)
            if purpose is None:
                purpose = known.purpose if known is not None and known.purpose else DEFAULT_PURPOSE
            self._require_synchronized()
            context = self._with_worker_skill(context, eid)
            cutoff = _cutoff_time(order, now)
            decision = OperatorDecision(
                decision_id=decision_id,
                operation=DecisionOperation.SELECT_EXISTING,
                verdict=DecisionVerdict.APPROVE,
                engagement_id=eid,
                authorization_epoch=self._epoch.value,
                approval_expires_at=_approval_time(order, now, cutoff),
                decided_by=decided_by,
                decided_at=now,
                transition_id=self._fresh_transition_id(),
                source=DecisionSource(
                    engagement.codex_thread_id,
                    None if selection is None else selection.session_id,
                    0 if selection is None else selection.revision,
                ),
                target=DecisionTarget(False, session_id),
                purpose=purpose,
                brief=brief,
                brief_sha256=sha256_hex(brief_bytes),
                brief_bytes=len(brief_bytes),
                context=context,
                first_task=FirstTask(new_task_id(), cutoff),
            )
            rendered = self._render(decision, now)
        rendered["instruction_sources"] = sources
        rendered["worker_skill"] = self._worker_skill_view(answer, context.skills)
        rendered["resolves"] = {
            "hold_id": hold.hold_id,
            "kind": hold.kind.value,
            "transition_id": transition.transition_id,
            "dispatch_id": transition.dispatch_id,
            "trusted_history": session.get("trusted") if isinstance(session, Mapping) else None,
        }
        rendered["history_note"] = ADOPTION_NOTE
        return rendered

    def _reconcile_resolution(self, decision: OperatorDecision) -> None:
        """Before the lock: ``discard`` reconciled by the launcher's record (the base);
        ``release`` asks nothing (it is your decision, not evidence); ``adopt`` is signed as
        the adoption's own document, never as a ``recover_resolve``."""
        if decision.resolution == RESOLUTION_DISCARD:
            super()._reconcile_resolution(decision)
            return
        if decision.resolution == RESOLUTION_ADOPT:
            raise AuthorityError(
                ErrorCode.DECISION_UNSUPPORTED,
                "An adoption is signed as its own select_existing document "
                "(recover resolve --as adopt), not as a recover_resolve.",
            )
        with self._lock:
            self._resolvable(decision.hold_id, decision.resolution)

    def _apply_resolve(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """``discard`` (the base) or ``release``: the hold released by your decision. A hold
        that keeps the slot frees it when its task holds it and nothing else does: the task's
        termination, if still pending, is recorded ``unverified`` (nothing confirmed it)."""
        if decision.resolution == RESOLUTION_DISCARD:
            return super()._apply_resolve(decision, now)
        hold = self._resolvable(decision.hold_id, decision.resolution)
        released = hold.released(
            now,
            RESOLUTION_RELEASE,
            evidence="released_by_operator",
            decision_id=decision.decision_id,
        )
        self._store.put_hold(released)
        self._store.record(
            "hold_released",
            now,
            epoch=self._epoch.value,
            subject=hold.hold_id,
            detail={
                "kind": hold.kind.value,
                "evidence": "released_by_operator",
                "decision_id": decision.decision_id,
            },
        )
        stored = _decision_answer(decision, "released")
        stored["hold"] = released.to_dict()
        stored["slot_freed"] = self._slot_freed_by(hold, decision, now)
        return _Applied(stored, stored, "released")

    def _slot_freed_by(self, hold: RecoveryHold, decision: OperatorDecision, now: datetime) -> bool:
        """Whether releasing *hold* frees the root slot (in the decision's transaction; the
        slot itself is freed once it committed): a keeps_slot hold of the task that holds it,
        with no other such hold and no drain hold of its transition left."""
        task_id = hold.task_id
        if not hold.kind.keeps_slot or task_id is None or self._slot != task_id:
            return False
        for other in self._store.open_holds():
            if other.hold_id != hold.hold_id and other.kind.keeps_slot and other.task_id == task_id:
                return False
        if hold.transition_id is not None and self._drain_hold_of(hold.transition_id):
            return False
        task = self._store.task(task_id)
        if task is not None and task.termination.state is TerminationState.PENDING:
            self._store.put_task(
                task.with_changes(
                    termination=Termination(
                        TerminationState.UNVERIFIED, None, task.termination.leftovers_ended
                    )
                )
            )
            self._store.record(
                "termination_unverified",
                now,
                epoch=self._epoch.value,
                subject=task_id,
                detail={"hold_id": hold.hold_id, "decision_id": decision.decision_id},
            )
        return True

    def apply_decision(
        self,
        raw: bytes,
        signature: str,
        *,
        only: DecisionOperation | None = None,
    ) -> dict[str, Any]:
        """The base, with your resolutions' effects outside the lock: an adoption is first
        reconciled by the launcher's record and applied there (its signed bytes re-pin the
        session's history and close the uncertain attempt), and a release frees the slot it
        held and rebases a link whose integrity failure it resolved."""
        adoption = self._adoption_of(raw, signature)
        if adoption is not None:
            try:
                self._adopt_at_launcher(raw, signature, *adoption)
            except AuthorityError as exc:
                self._record_refusal(raw, exc.code)
                raise
        answer = super().apply_decision(raw, signature, only=only)
        if (
            answer.get("operation") == DecisionOperation.RECOVER_RESOLVE.value
            and answer.get("state") == "released"
        ):
            self._after_release(answer)
        return answer

    def _adoption_of(
        self, raw: bytes, signature: str
    ) -> tuple[RecoveryHold, SelectionTransition] | None:
        """The hold and uncertain transition a signed ``select_existing`` adopts, or ``None``
        (not one, not verified, or a replay: the base answers those). The signature is
        checked here only for a document that would adopt."""
        try:
            parsed = OperatorDecision.from_bytes(raw)
        except ValueError:
            return None
        with self._lock:
            found = self._adopted_hold(parsed)
        if found is None:
            return None
        try:
            first = self._verifier.authenticate(
                raw, signature, store=self._store, epoch=self._epoch.value, now=self._now()
            )
        except DecisionRefusedError:
            return None
        return None if isinstance(first, Replay) else found

    def _adopted_hold(
        self, decision: OperatorDecision
    ) -> tuple[RecoveryHold, SelectionTransition] | None:
        """The open ``activation_uncertain`` hold whose transition, still uncertain, targets
        the session *decision* selects with a history pinned as found (call it under the
        lock)."""
        target = decision.target
        history = None if decision.context is None else decision.context.history
        if (
            decision.operation is not DecisionOperation.SELECT_EXISTING
            or target is None
            or target.fresh
            or history is None
            or history.kind is not HistoryKind.PINNED_AT_ENROLLMENT
        ):
            return None
        for hold in self._store.open_holds():
            if hold.kind is not HoldKind.ACTIVATION_UNCERTAIN or hold.transition_id is None:
                continue
            transition = self._store.transition(hold.transition_id)
            if (
                transition is not None
                and transition.is_open
                and transition.event is TransitionEvent.UNCERTAIN
                and transition.to_session_id == target.session_id
                and transition.engagement_id == decision.engagement_id
            ):
                return hold, transition
        return None

    def _adopt_at_launcher(
        self,
        raw: bytes,
        signature: str,
        hold: RecoveryHold,
        transition: SelectionTransition,
    ) -> None:
        """Before the lock: X reconciled by the launcher's record of B's dispatch (an admission
        ends the uncertainty: refused), then your signed adoption given to the launcher, which
        verifies it, closes the attempt without quarantine and re-pins the session at the
        transcript as it is. Nothing is applied unless the launcher confirms it."""
        dispatch_id = transition.dispatch_id
        if dispatch_id is None:
            raise AuthorityError(
                ErrorCode.STALE_DECISION,
                f"Transition {transition.transition_id} recorded no dispatch to adopt.",
            )
        launcher = self._launcher
        try:
            found = launcher.dispatch(dispatch_id)
        except LinkError as exc:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                f"Transition {transition.transition_id} is reconciled by the launcher's record "
                f"first, and the launcher cannot be read ({exc}); nothing was adopted.",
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
                "prompt admitted: that record ends the uncertainty, not an adoption.",
                reason="admitted",
            )
        payload = {
            "dispatch_id": dispatch_id,
            "adoption": encode_base64(raw),
            "signature": signature,
        }
        receipt = self._deliver(
            lambda: launcher.send(LauncherCommandKind.CLOSE_DISPATCH, payload),
            launcher.resend,
            launcher.command_status,
            COMMAND_BUDGET_SECONDS,
        )
        if receipt is None:
            raise AuthorityError(
                ErrorCode.LAUNCHER_UNREACHABLE,
                "The launcher did not confirm the adoption; nothing was applied here (send the "
                "same document again).",
            )
        if receipt.state is not ReceiptState.APPLIED:
            message = receipt.detail.get("message")
            raise AuthorityError(
                _refusal_code(receipt.reason),
                f"The launcher refused the adoption ({receipt.reason}): {message}.",
            )
        LOG.info("hold %s: the launcher adopted dispatch %s's session", hold.hold_id, dispatch_id)

    def _apply_select(self, decision: OperatorDecision, now: datetime) -> _Applied:
        """The base; for an adoption the launcher has confirmed, first in the same
        transaction: the hold released (``adopted``) and X closed ``discarded``, its fresh
        target's id kept, since it is the session you adopt."""
        found = self._adopted_hold(decision)
        if found is None:
            return super()._apply_select(decision, now)
        hold, transition = found
        self._store.put_hold(
            hold.released(
                now, RESOLUTION_ADOPT, evidence="adopted", decision_id=decision.decision_id
            )
        )
        self._store.record(
            "hold_released",
            now,
            epoch=self._epoch.value,
            subject=hold.hold_id,
            detail={
                "kind": hold.kind.value,
                "evidence": "adopted",
                "decision_id": decision.decision_id,
            },
        )
        reason = "adopted_by_operator"
        closed = self._close_transition(
            transition, TransitionClosure.DISCARDED, now, reason, retire_target=False
        )
        if transition.request_id is not None:
            request = self._store.request(transition.request_id)
            if (
                request is not None
                and request.state is RequestState.APPROVED
                and request.transition_id == transition.transition_id
            ):
                ended = request.with_state(
                    REQUEST_STATES.get(TransitionClosure.DISCARDED, RequestState.FAILED),
                    reason=reason,
                )
                self._store.put_request(ended)
                self._store.record(
                    "request_closed",
                    now,
                    epoch=self._epoch.value,
                    subject=request.request_id,
                    detail={"state": ended.state.value, "reason": reason},
                )
        self._release_slot_if_free(closed)
        applied = super()._apply_select(decision, now)
        applied.stored["adopted"] = {
            "hold_id": hold.hold_id,
            "transition_id": transition.transition_id,
            "dispatch_id": transition.dispatch_id,
        }
        return applied

    def _after_release(self, answer: Mapping[str, Any]) -> None:
        """After a release committed: the slot freed if the release freed it, and a link whose
        integrity failure the hold recorded rebased (its component's record as it now is
        becomes the host's baseline). A rebase that fails leaves the link failed, and its
        next hello opens the hold again."""
        hold = answer.get("hold")
        if not isinstance(hold, Mapping):
            return
        task_id = hold.get("task_id")
        if answer.get("slot_freed") is True:
            with self._lock:
                if self._slot == task_id:
                    self._slot = None
        if hold.get("kind") != HoldKind.INTEGRITY_FAILURE.value:
            return
        for link in (self._launcher, self._executor, self._relay):
            if isinstance(link, CheckedLink) and link.integrity_problem == hold.get("detail"):
                try:
                    link.rebase()
                except LinkError as exc:
                    LOG.warning("the %s link could not be rebased: %s", link.name, exc)
                    continue
                with self._lock, self._store.transaction():
                    self._store.record(
                        "link_rebased",
                        self._now(),
                        epoch=self._epoch.value,
                        subject=link.name,
                        detail={"hold_id": hold.get("hold_id")},
                    )
