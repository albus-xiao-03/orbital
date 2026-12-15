"""The executor's supervision of each dispatch's tools (plan R1a 5.3, 5.5, 6.6, 6.7, 7.4, 8.2
steps 5 and 6, 8.6; D17, D18, D25, D29).

A dispatch's tools exist only between the host's ``open_tools``, which names the dispatch, its
deadline and the digests of its exec and control tokens, and the end of every process its
commands started:

- **Commands.** Each ``POST /e1/run`` under the exec token is checked against the dispatch
  (open, its token neither suspended nor closed, not frozen) and against the executor's own
  time bound: without one nothing starts (``time_bound_unavailable``), and once U(t) reaches
  the deadline minus m new work is closed (``cutoff_passed``). The command is registered in
  the record before it runs, in its own cgroup leaf, as the tool user.
- **The control path.** The launcher reaches the exec service directly with the dispatch's
  control token: ``suspend_token`` (a gate froze the process: later commands are refused),
  ``freeze_tools`` (the kernel's ``frozen 1``), ``terminate_tools``, ``root_ended``, and an
  extension's ``deadline_prepare`` and ``deadline_commit``. It works while the host is
  unreachable.
- **Extensions (D30).** Each dispatch keeps the ``deadline_at`` it was opened with and its
  effective deadline. ``deadline_prepare`` (the launcher's control path, or the host's executor
  link: the same message by either, idempotent by decision id) is recorded ``prepared`` only for
  a live dispatch whose effective deadline is the one replaced, before the exec service's own
  fence; a prepared extension changes nothing. ``deadline_commit`` moves the effective deadline
  only for a prepared extension and only before that fence and before the deadline action has
  begun; a later notice is recorded ``commit_late`` and revives nothing. So the exec service
  works past the old deadline only with the commit notice in hand before its fence.
- **Leftovers (D17).** When the root ends (``root_ended``, or the host's ``close_tools``), the
  token closes. Processes still running are leftovers: the dispatch is ``draining`` until the
  earlier of the leftover grace after the root's end and the deadline (frozen first at the
  deadline), when the executor ends them: SIGTERM, then the kill after 5 s.
- **Termination.** Every process ended is the kernel's ``populated 0`` under the protected
  profile, else evidence from the sessions. Confirmed: ``verified`` with its time; not
  confirmed after the kill: ``leftover_running``, which stays until it is.
- **The time bound.** A discontinuity the executor sees invalidates its bound: new work closes
  at once; if no exchange with the host restores it within m, the dispatch's tools are frozen
  and ended (``time_bound_lost``).
- **The deadline, on the exec service's own bound (section 6.6).** When U(t) reaches the
  effective deadline minus m, it acts with no message from anyone: new work closes, the
  dispatch's tools are frozen (the kernel's ``frozen 1``), then ended (SIGTERM unless frozen,
  5 s, the kill). A freeze confirmed when U is already past the deadline (one that cannot be
  shown on time) is recorded ``freeze_late`` with its lateness.
- **Reports (R2 sections 6.2, 6.4, 6.6, 12).** For a dispatch whose ``open_tools`` says
  ``worker_reports``, the capability is issued and persisted before the receipt, and the
  capacity reservation ``open_tools`` names, which must be granted to the task for this very
  dispatch (else ``reservation_missing``), is bound to it in the same transaction. Its
  reporting window closes at the root's end (the launcher's ``root_ended``, or the host's
  ``close_tools``) and at the effective deadline, on the time bound with no margin: each
  watch round for every open window, whatever the tools' state, and at each report's
  admission (:meth:`TaskSupervisor.report_cutoff`). A lost time bound (the tools frozen
  for it, or no bound for longer than m) closes it too, for good; a bound only gone
  closes nothing, and what the window cannot judge meanwhile is refused for now
  (``time_bound_unavailable``). Each command gets, added after R1a's allowlist, the shim
  directory first on
  ``PATH`` and its task's ``ORBITAL_TASK_ID``, so that without a capability the helper
  still names the task and exits 4 (section 6.4); while its dispatch's window is open,
  also ``ORBITAL_WORKER_SOCKET`` and ``ORBITAL_WORKER_TOKEN``, and such a command is
  anchored to its dispatch as soon as it starts.

Every change is written to the dispatch's record before it acts (intent before effect); the
record's points carry the bound [L, U] on the host's clock.
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import math
import signal
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.executor.claude_code_executor import ClaudeCodeExecutor, OutputSink
from orbital_core.bridges.executor.process_inspector import (
    ClaudeProcess,
    ProcessInspector,
    session_files,
)
from orbital_core.bridges.executor.process_output import ENDED_TERMINATED, ProcessOutput
from orbital_core.bridges.executor.process_runner import RunningTool, StartError, ToolSpec
from orbital_core.bridges.executor.utils.claude_code_executor import ToolRequest
from orbital_core.bridges.executor.utils.process_runner import (
    HelperFailure,
    all_pids,
    send_signal,
    session_of,
    signal_group,
    start_ticks,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.executor_command import ReservationRefusal
from orbital_core.bridges.models.task_record import Termination, TerminationState
from orbital_core.bridges.models.time_bound import NS_PER_SECOND, to_unix_ns
from orbital_core.bridges.models.utils import (
    format_time,
    new_id,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_optional_uuid,
    read_sha256,
    read_time,
    read_uuid,
    require_exact_keys,
    utc_now,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode
from orbital_core.bridges.reports.capability_registry import (
    CapabilityRegistry,
    CloseReason,
    TimeBoundUnavailableError,
)
from orbital_core.bridges.reports.peer_attribution import PeerAttribution, PendingStart
from orbital_core.bridges.reports.report_outbox import ReportStoreError
from orbital_core.bridges.server.errors import ExecutorRefusalError
from orbital_core.bridges.server.executor_store_schema import (
    DispatchRow,
    ExecutorStoreError,
    ToolRow,
)
from orbital_core.bridges.server.server_config import ServerConfig
from orbital_core.bridges.server.task_registry import TaskRegistry
from orbital_core.bridges.server.tool_tree import CgroupError, ToolTree, ToolTrees
from orbital_core.bridges.server.utils import (
    ProfileReport,
    SharedTimeBound,
    discontinuity,
    token_sha256,
)

LOG = logging.getLogger(__name__)

# A dispatch's states in the executor's record.
OPEN = "open"
DRAINING = "draining"
ENDING = "ending"
ENDED = "ended"
CLOSED = "closed"
LEFTOVER_RUNNING = "leftover_running"
LOST = "lost"
LIVE_STATES = (OPEN, DRAINING, ENDING, LEFTOVER_RUNNING)

# The exec token's states.
EXEC_ACTIVE = "active"
EXEC_SUSPENDED = "suspended"
EXEC_CLOSED = "closed"

# A tool command's states in the record.
TOOL_STARTING = "starting"
TOOL_RUNNING = "running"
TOOL_EXITED = "exited"
TOOL_FAILED = "failed"
TOOL_LOST = "lost"

OPEN_KEYS = frozenset(
    {
        "dispatch_id",
        "task_id",
        "session_id",
        "exec_token_sha256",
        "control_token_sha256",
        "deadline_at",
    }
)
REPORT_KEYS = frozenset(
    {
        "worker_reports",
        "worker_skill",
        "engagement_skill_install_id",
        "selection_revision",
        "reservation_id",
    }
)
"""R2's ``open_tools`` keys, all five or none (section 7.2; ``selection_revision`` for
``whoami``, section 7.3; ``reservation_id``, the stream's capacity reservation, section 6.6)."""
EXTENSION_OPERATIONS = frozenset({"deadline_prepare", "deadline_commit"})
CONTROL_OPERATIONS = (
    frozenset({"suspend_token", "freeze_tools", "terminate_tools", "root_ended"})
    | EXTENSION_OPERATIONS
)
EXTENSION_KEYS = frozenset({"dispatch_id", "decision_id", "old_deadline", "new_deadline"})
# An extension's states in a dispatch's record (D30).
EXTENSION_PREPARED = "prepared"
EXTENSION_COMMITTED = "committed"
EXTENSION_LATE = "commit_late"
FREEZE_TIMEOUT_SECONDS = 1.0
TERM_SECONDS = 5.0
KILL_TIMEOUT_SECONDS = 5.0
POLL_SECONDS = 0.05
# Two rounds of the executor's watch (``bridge_server.WATCH_SECONDS``, 0.1 s).
WATCH_AHEAD_NS = 200_000_000
JOIN_SECONDS = 15.0
# How often the watch looks for Claude Code processes (section 8.5).
INSPECT_SECONDS = 1.0

ClockSample = Callable[[], tuple[int, int, int]]
# A host command's answer: its receipt state, reason and detail.
Outcome = tuple[str, str | None, dict[str, Any]]


@dataclass(frozen=True, slots=True)
class ReportGrant:
    """R2's part of ``open_tools``: whether the task's commands may report, how the worker
    skill reaches the session, the engagement plugin's install id, the selection revision
    the dispatch runs under, and the capacity reservation its stream holds (section 6.6):
    named exactly when the task reports, since only then does the dispatch have a stream."""

    worker_reports: bool
    worker_skill: WorkerSkillMode
    engagement_skill_install_id: str | None
    selection_revision: int
    reservation_id: str | None

    @classmethod
    def parse(cls, payload: Mapping[str, Any]) -> ReportGrant:
        what = "open_tools"
        revision = read_int(payload, "selection_revision", what)
        if revision < 0:
            raise ValueError("open_tools.selection_revision must be at least 0")
        reports = read_bool(payload, "worker_reports", what)
        reservation_id = read_optional_uuid(payload, "reservation_id", what)
        if reports != (reservation_id is not None):
            raise ValueError(
                "open_tools.reservation_id names the stream's reservation exactly when "
                "worker_reports is true"
            )
        return cls(
            reports,
            read_enum(payload, "worker_skill", WorkerSkillMode, what),
            read_optional_uuid(payload, "engagement_skill_install_id", what),
            revision,
            reservation_id,
        )

    def fields(self) -> dict[str, Any]:
        return {
            "worker_reports": self.worker_reports,
            "worker_skill": self.worker_skill.value,
            "engagement_skill_install_id": self.engagement_skill_install_id,
            "selection_revision": self.selection_revision,
            "reservation_id": self.reservation_id,
        }


@dataclass(frozen=True, slots=True)
class PreparedTool:
    """A command registered for a dispatch and about to start."""

    dispatch: DispatchTools
    request: ToolRequest
    tool_id: str
    ordinal: int
    leaf: Path | None


class DispatchTools:
    """One dispatch's tools as this incarnation of the executor supervises them. Its record is
    :meth:`document`; the processes are the tree's."""

    def __init__(
        self,
        *,
        dispatch_id: str,
        task_id: str,
        session_id: str,
        deadline_at: datetime,
        exec_digest: str,
        control_digest: str,
        command_id: str,
        tree: ToolTree,
        opened_at: datetime,
        reporting: ReportGrant | None = None,
    ) -> None:
        self.dispatch_id = dispatch_id
        # R2's part of open_tools; None for R1a's six keys.
        self.reporting = reporting
        self.task_id = task_id
        self.session_id = session_id
        self.deadline_at = deadline_at
        self.deadline_ns = to_unix_ns(deadline_at)
        # The deadline enforced: open_tools' until a commit notice moves it in time (D30).
        # One pair, replaced whole, so that a reader without the lock (``whoami``'s
        # facts) never sees half of a move.
        self.effective: tuple[int, datetime] = (self.deadline_ns, deadline_at)
        self.extensions: dict[str, dict[str, Any]] = {}
        self.deadline_begun = False
        self.exec_digest = exec_digest
        self.control_digest = control_digest
        self.command_id = command_id
        self.tree = tree
        self.opened_at = opened_at
        self.lock = threading.RLock()
        self.state = OPEN
        self.token = EXEC_ACTIVE
        self.frozen: str | None = None
        self.work_closed: str | None = None
        self.root_ended_at: datetime | None = None
        self.closed_at: datetime | None = None
        self.ended_at: datetime | None = None
        self.leftover_pids: list[int] = []
        self.leftovers_ended = 0
        self.termination = Termination()
        self.running: dict[str, RunningTool] = {}
        self.starting = 0
        self.terminating = False
        self.lost_since: float | None = None
        self.end_at: float | None = None
        self.next_kill: float | None = None
        # Section 8.5's evidence: the Claude Code processes seen in the tree (and session
        # files written while the dispatch was open), and foreign runs seen meanwhile.
        self.nested: list[dict[str, Any]] = []
        self.nested_keys: set[tuple[int, int | None]] = set()
        self.sessions_seen: set[str] = set()
        self.foreign_seen: list[dict[str, Any]] = []

    @property
    def live(self) -> bool:
        return self.state in LIVE_STATES

    @property
    def effective_ns(self) -> int:
        """The deadline enforced, on the Unix clock in nanoseconds."""
        return self.effective[0]

    @property
    def effective_at(self) -> datetime:
        """The deadline enforced."""
        return self.effective[1]

    def grant(self) -> dict[str, Any]:
        """What ``open_tools`` said, to compare a copy of it."""
        grant = {
            "dispatch_id": self.dispatch_id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "exec_token_sha256": self.exec_digest,
            "control_token_sha256": self.control_digest,
            "deadline_at": format_time(self.deadline_at),
        }
        if self.reporting is not None:
            grant.update(self.reporting.fields())
        return grant

    def document(self) -> dict[str, Any]:
        """The dispatch's record (tokens as digests only)."""
        return {
            **self.grant(),
            "command_id": self.command_id,
            "state": self.state,
            "token": self.token,
            "frozen": self.frozen,
            "work_closed": self.work_closed,
            "opened_at": format_time(self.opened_at),
            "root_ended_at": optional_time(self.root_ended_at),
            "closed_at": optional_time(self.closed_at),
            "ended_at": optional_time(self.ended_at),
            "leftover_pids": list(self.leftover_pids),
            "termination": self.termination.to_dict(),
            "cgroup": None if self.tree.cgroup is None else self.tree.cgroup.name,
            "evidence": "kernel" if self.tree.kernel else "sessions",
            "effective_deadline_at": format_time(self.effective_at),
            "deadline_begun": self.deadline_begun,
            "extensions": [dict(record) for record in self.extensions.values()],
            "nested": [dict(entry) for entry in self.nested],
            "foreign_seen": [dict(entry) for entry in self.foreign_seen],
        }


class TaskSupervisor:
    """Applies the host's tool commands and the launcher's control operations, runs the exec
    service's commands, and watches each dispatch to its end."""

    def __init__(
        self,
        *,
        config: ServerConfig,
        registry: TaskRegistry,
        trees: ToolTrees,
        executor: ClaudeCodeExecutor,
        time_bound: SharedTimeBound,
        epoch: str,
        profile: ProfileReport,
        boot_clock: Callable[[], int],
        clock: ClockSample | None,
        log: logging.Logger | None = None,
        inspector: ProcessInspector | None = None,
        reports: CapabilityRegistry | None = None,
        attribution: PeerAttribution | None = None,
    ) -> None:
        self.config = config
        # R2's reporting: capabilities and windows, and the commands' anchors. Without
        # them (R1a's executor) nothing of R2 happens.
        self.reports = reports
        self.attribution = attribution
        self.registry = registry
        self.trees = trees
        self.executor = executor
        self.time = time_bound
        self.epoch = epoch
        self.profile = profile
        self._boot = boot_clock
        self._clock = clock
        self._last_sample: tuple[int, int, int] | None = None
        self.log = log or LOG
        self._dispatches: dict[str, DispatchTools] = {}
        self._lock = threading.Lock()
        self._tasks: set[threading.Thread] = set()
        self._tasks_lock = threading.Lock()
        self._stopping = threading.Event()
        self.inspector = inspector
        self._inspect_next = 0.0
        self._foreign: tuple[ClaudeProcess, ...] = ()
        self._foreign_keys: set[tuple[int, int | None]] = set()
        self._other: tuple[ClaudeProcess, ...] = ()

    # --- the record ----------------------------------------------------------------------------

    def append(
        self,
        kind: str,
        *,
        dispatch: DispatchTools | None = None,
        dispatch_id: str | None = None,
        tool_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> int:
        """Append one entry, with the bound [L, U] on the host's clock where one exists."""
        boot = self._boot()
        return self.registry.append(
            kind,
            executor_epoch=self.epoch,
            at=utc_now(),
            boot_ns=boot,
            bound=self.time.instant(boot),
            dispatch_id=dispatch.dispatch_id if dispatch is not None else dispatch_id,
            tool_id=tool_id,
            detail=detail,
        )

    def _save(self, dispatch: DispatchTools) -> None:
        """Write the dispatch's record (call with its lock held)."""
        self.registry.update_dispatch(
            dispatch.dispatch_id, dispatch.state, dispatch.document(), utc_now()
        )

    # --- start-up ------------------------------------------------------------------------------

    def reconcile(self, swept: list[dict[str, Any]]) -> list[str]:
        """At start, after the sweep: every dispatch an earlier incarnation left live is
        ``lost``, its tools ended (by the sweep, or here by their sessions) and their
        termination stated from what remains. Returns the dispatches found."""
        killed = {str(entry.get("cgroup")): bool(entry.get("killed")) for entry in swept}
        now = utc_now()
        sessions: dict[str, set[int]] = {}
        for tool in self.registry.tools_in((TOOL_STARTING, TOOL_RUNNING)):
            pid = tool.document.get("pid")
            ticks = tool.document.get("start_ticks")
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                now_ticks = start_ticks(pid)
                if now_ticks is not None and now_ticks == ticks:
                    signal_group(pid, signal.SIGKILL)
                # Its session is the command's unless another process now has its pid.
                if now_ticks is None or now_ticks == ticks:
                    sessions.setdefault(tool.dispatch_id, set()).add(pid)
            self.registry.update_tool(tool.tool_id, TOOL_LOST, tool.document, now)
        found = []
        for row in self.registry.dispatches(states=LIVE_STATES):
            document = dict(row.document)
            cgroup = document.get("cgroup")
            if isinstance(cgroup, str):
                ended = killed.get(cgroup, True)
            else:
                ended = _sessions_ended(sessions.get(row.dispatch_id, set()))
            termination = (
                Termination(TerminationState.VERIFIED, now)
                if ended
                else Termination(TerminationState.UNVERIFIED)
            )
            document.update(
                {
                    "state": LOST,
                    "token": EXEC_CLOSED,
                    "work_closed": document.get("work_closed") or "executor_restarted",
                    "ended_at": format_time(now) if ended else None,
                    "termination": termination.to_dict(),
                }
            )
            self.registry.update_dispatch(row.dispatch_id, LOST, document, now)
            self.append(
                "dispatch_lost",
                dispatch_id=row.dispatch_id,
                detail={
                    "previous_state": row.state,
                    "termination": termination.state.value,
                    "cause": "executor_restarted",
                },
            )
            found.append(row.dispatch_id)
        return found

    # --- the host's commands (/x1/commands) -----------------------------------------------------

    def open_tools(self, command_id: str, payload: Mapping[str, Any]) -> Outcome:
        """``open_tools``: the dispatch's permission to run tools, persisted before the answer."""
        try:
            reports = bool(REPORT_KEYS & set(payload))
            keys = OPEN_KEYS | REPORT_KEYS if reports else OPEN_KEYS
            require_exact_keys(payload, keys, "open_tools")
            what = "open_tools"
            dispatch_id = read_uuid(payload, "dispatch_id", what)
            task_id = read_uuid(payload, "task_id", what)
            session_id = read_uuid(payload, "session_id", what)
            exec_digest = read_sha256(payload, "exec_token_sha256", what)
            control_digest = read_sha256(payload, "control_token_sha256", what)
            deadline_at = read_time(payload, "deadline_at", what)
            reporting = ReportGrant.parse(payload) if reports else None
        except ValueError as exc:
            return "refused", "invalid_payload", {"message": str(exc)}
        grant = {
            "dispatch_id": dispatch_id,
            "task_id": task_id,
            "session_id": session_id,
            "exec_token_sha256": exec_digest,
            "control_token_sha256": control_digest,
            "deadline_at": format_time(deadline_at),
        }
        if reporting is not None:
            grant.update(reporting.fields())
        with self._lock:
            existing = self._dispatches.get(dispatch_id)
            stored = self.registry.dispatch(dispatch_id) if existing is None else None
            if existing is not None or stored is not None:
                return self._reopened(dispatch_id, grant, existing, stored)
            refusal = self._open_refusal(exec_digest, control_digest, deadline_at)
            if refusal is None:
                refusal = self._reservation_refusal(dispatch_id, task_id, reporting)
            if refusal is not None:
                return refusal
            now = utc_now()
            try:
                tree = self.trees.create(dispatch_id)
            except (CgroupError, OSError) as exc:
                self.append(
                    "dispatch_refused",
                    dispatch_id=dispatch_id,
                    detail={"reason": "cgroup_failed", "error": str(exc)},
                )
                return "refused", "cgroup_failed", {"error": str(exc)}
            dispatch = DispatchTools(
                dispatch_id=dispatch_id,
                task_id=task_id,
                session_id=session_id,
                deadline_at=deadline_at,
                exec_digest=exec_digest,
                control_digest=control_digest,
                command_id=command_id,
                tree=tree,
                opened_at=now,
                reporting=reporting,
            )
            try:
                self.registry.insert_dispatch(
                    dispatch_id,
                    OPEN,
                    exec_token_sha256=exec_digest,
                    control_token_sha256=control_digest,
                    document=dispatch.document(),
                    at=now,
                )
            except ExecutorStoreError:
                with contextlib.suppress(CgroupError, OSError):
                    tree.remove()
                raise
            self._dispatches[dispatch_id] = dispatch
        self.append(
            "dispatch_opened",
            dispatch=dispatch,
            detail={
                "task_id": task_id,
                "session_id": session_id,
                "deadline_at": format_time(deadline_at),
                "cgroup": dispatch.document()["cgroup"],
                "evidence": dispatch.document()["evidence"],
            },
        )
        self._issue_capability(dispatch)
        return "applied", None, self._summary(dispatch)

    def _reopened(
        self,
        dispatch_id: str,
        grant: Mapping[str, Any],
        existing: DispatchTools | None,
        stored: DispatchRow | None,
    ) -> Outcome:
        """A second ``open_tools`` for a dispatch: the same grant is answered with its state;
        another is a conflict; one from before this incarnation is lost."""
        if existing is not None:
            if existing.grant() != dict(grant):
                return "refused", "dispatch_conflict", {"dispatch_id": dispatch_id}
            # A copy after a capability write that failed: issued now (idempotent).
            self._issue_capability(existing)
            return "applied", None, self._summary(existing)
        state = stored.state if stored is not None else LOST
        return "refused", "dispatch_lost", {"dispatch_id": dispatch_id, "state": state}

    def _open_refusal(
        self, exec_digest: str, control_digest: str, deadline_at: datetime
    ) -> Outcome | None:
        if exec_digest == control_digest:
            return "refused", "invalid_payload", {"message": "the two tokens must differ"}
        if not self.profile.holds and not self.config.test_profile:
            return "refused", "profile_violation", {"problems": list(self.profile.problems)}
        if self._foreign:
            # A Claude Code process of the tool user outside every tree (section 8.5), under
            # the test profile too: detection is what this profile still checks.
            return (
                "refused",
                "profile_violation",
                {"foreign_run": [found.to_dict() for found in self._foreign]},
            )
        problem = self.trees.problem()
        if problem is not None:
            return "refused", "cgroup_unavailable", {"problem": problem}
        reached = self.time.reached(
            to_unix_ns(deadline_at), self._boot(), self.config.freeze_margin_ns
        )
        if reached is None:
            return "refused", ErrorCode.TIME_BOUND_UNAVAILABLE.value, {}
        if reached:
            return "refused", ErrorCode.CUTOFF_PASSED.value, {}
        if self.registry.token_in_use(exec_digest, control_digest):
            return "refused", "token_reused", {}
        return None

    def _issue_capability(self, dispatch: DispatchTools) -> None:
        """The dispatch's capability, issued and persisted before ``open_tools`` is
        receipted when its task reports (R2 section 6.4), its capacity reservation bound to
        the dispatch in the same transaction (section 6.6). A write that fails refuses the
        command whole (``storage_unavailable``, no receipt), so the host sends it again and
        the copy issues it (idempotent)."""
        reporting = dispatch.reporting
        if self.reports is None or reporting is None or not reporting.worker_reports:
            return
        try:
            self.reports.issue(
                dispatch.dispatch_id,
                dispatch.task_id,
                reservation_id=reporting.reservation_id,
                command_id=dispatch.command_id,
            )
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the capability could not be stored: {exc}") from exc

    def _reservation_refusal(
        self, dispatch_id: str, task_id: str, reporting: ReportGrant | None
    ) -> Outcome | None:
        """R2's ``open_tools`` of a reporting task names its capacity reservation (sections
        6.6, 7.2): one granted to the task for this very dispatch, which the capability's
        issue binds. Any other (unknown; cancelled, bound or released; another task's or
        another attempt's) is ``reservation_missing``, with the reservation as stored
        (``null`` when unknown), and nothing is opened."""
        if self.reports is None or reporting is None or reporting.reservation_id is None:
            return None
        try:
            bindable, stored = self.reports.bindable(reporting.reservation_id, task_id, dispatch_id)
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the reservation could not be read: {exc}") from exc
        if bindable:
            return None
        return (
            "refused",
            ReservationRefusal.RESERVATION_MISSING.value,
            {
                "reservation_id": reporting.reservation_id,
                "reservation": None if stored is None else stored.to_dict(),
            },
        )

    def freeze_tools(self, payload: Mapping[str, Any]) -> Outcome:
        """``freeze_tools``: the dispatch's tools frozen (the kernel's ``frozen 1``)."""
        dispatch, outcome = self._named(payload)
        if dispatch is None:
            return outcome
        confirmed = self._freeze(dispatch, "host_freeze")
        return "applied", None, {**self._summary(dispatch), "freeze_confirmed": confirmed}

    def terminate_tools(self, payload: Mapping[str, Any]) -> Outcome:
        """``terminate_tools``: every tool ended (SIGTERM, 5 s, the kill; at once when
        frozen), in the background."""
        dispatch, outcome = self._named(payload)
        if dispatch is None:
            return outcome
        self._spawn(self._terminate, dispatch, "host_terminate")
        return "applied", None, self._summary(dispatch)

    def close_tools(self, payload: Mapping[str, Any]) -> Outcome:
        """``close_tools``: the dispatch is over; its token closes, and what its tools left is
        ended at the leftover grace (D17)."""
        dispatch, outcome = self._named(payload)
        if dispatch is None:
            return outcome
        with dispatch.lock:
            if dispatch.closed_at is None:
                dispatch.closed_at = utc_now()
                if dispatch.state == ENDED:
                    dispatch.state = CLOSED
                self._save(dispatch)
        self._root_ended(dispatch, "close_tools")
        self.append("dispatch_closed", dispatch=dispatch, detail={"state": dispatch.state})
        return "applied", None, self._summary(dispatch)

    def _named(self, payload: Mapping[str, Any]) -> tuple[DispatchTools | None, Outcome]:
        try:
            require_exact_keys(payload, frozenset({"dispatch_id"}), "the command")
            dispatch_id = read_uuid(payload, "dispatch_id", "the command")
        except ValueError as exc:
            return None, ("refused", "invalid_payload", {"message": str(exc)})
        with self._lock:
            dispatch = self._dispatches.get(dispatch_id)
        if dispatch is not None:
            return dispatch, ("applied", None, {})
        stored = self.registry.dispatch(dispatch_id)
        if stored is None:
            return None, ("refused", "dispatch_unknown", {"dispatch_id": dispatch_id})
        # A dispatch an earlier incarnation had: its tools were ended at this one's start.
        return None, ("applied", None, _stored_summary(stored))

    # --- extensions (section 6.6, D30) ----------------------------------------------------------

    def extension_command(self, operation: str, payload: Mapping[str, Any]) -> Outcome:
        """The host's copy of ``deadline_prepare`` or ``deadline_commit`` over the executor
        link: ``applied`` when the extension is prepared or adopted, else ``refused`` with the
        reason. The same message as the launcher's, by decision id."""
        try:
            extension = _Extension.parse(payload)
        except ValueError as exc:
            return "refused", "invalid_payload", {"message": str(exc)}
        with self._lock:
            dispatch = self._dispatches.get(extension.dispatch_id)
        if dispatch is None:
            stored = self.registry.dispatch(extension.dispatch_id)
            if stored is None:
                return "refused", "dispatch_unknown", {"dispatch_id": extension.dispatch_id}
            # An earlier incarnation's dispatch: its tools ended at this one's start, and its
            # record keeps what it held (prepared or committed) for reconciliation by id.
            return "refused", "dispatch_lost", _stored_extension(stored, extension.decision_id)
        answer = self._extend(dispatch, operation, extension, "host")
        if answer["adopted" if operation == "deadline_commit" else "prepared"]:
            return "applied", None, answer
        return "refused", str(answer["reason"]), answer

    def _extend(
        self, dispatch: DispatchTools, operation: str, extension: _Extension, via: str
    ) -> dict[str, Any]:
        if operation == "deadline_prepare":
            return self._prepare_extension(dispatch, extension, via)
        return self._commit_extension(dispatch, extension, via)

    def _prepare_extension(
        self, dispatch: DispatchTools, extension: _Extension, via: str
    ) -> dict[str, Any]:
        """Record the extension prepared, before this service's fence; it changes nothing."""
        decision_id = extension.decision_id
        boot = self._boot()
        with dispatch.lock:
            known = dispatch.extensions.get(decision_id)
            if known is not None:
                if not extension.same_as(known):
                    reason: str | None = "extension_conflict"
                else:
                    # Prepared before (or committed since): a copy has no second effect.
                    return self._extension_answer(dispatch, decision_id, prepared=True)
            elif dispatch.state not in (OPEN, DRAINING):
                reason = "dispatch_ended"
            elif extension.old_ns != dispatch.effective_ns:
                reason = "deadline_mismatch"
            else:
                reached = self.time.reached(
                    dispatch.effective_ns, boot + WATCH_AHEAD_NS, self.config.freeze_margin_ns
                )
                if reached is None:
                    reason = ErrorCode.TIME_BOUND_UNAVAILABLE.value
                elif reached or dispatch.deadline_begun:
                    reason = "deadline_reached"
                else:
                    reason = None
                    instant = self.time.instant(boot)
                    dispatch.extensions[decision_id] = {
                        **extension.fields(),
                        "state": EXTENSION_PREPARED,
                        "prepared_via": via,
                        "prepared_at": format_time(utc_now()),
                        "prepared": None if instant is None else instant.to_dict(),
                        "committed_via": None,
                        "committed_at": None,
                        "committed": None,
                        "late": None,
                    }
                    self._save(dispatch)
        if reason is not None:
            self.append(
                "deadline_prepare_refused",
                dispatch=dispatch,
                detail={"decision_id": decision_id, "reason": reason, "via": via},
            )
            return self._extension_answer(dispatch, decision_id, prepared=False, reason=reason)
        self.append(
            "deadline_prepared",
            dispatch=dispatch,
            detail={**extension.fields(), "via": via},
        )
        return self._extension_answer(dispatch, decision_id, prepared=True)

    def _commit_extension(
        self, dispatch: DispatchTools, extension: _Extension, via: str
    ) -> dict[str, Any]:
        """Adopt a prepared extension's deadline, only before this service's fence and before
        its deadline action began; a later notice is recorded and revives nothing."""
        decision_id = extension.decision_id
        boot = self._boot()
        with dispatch.lock:
            known = dispatch.extensions.get(decision_id)
            if known is None:
                reason: str | None = "not_prepared"
            elif not extension.same_as(known):
                reason = "extension_conflict"
            elif known["state"] == EXTENSION_COMMITTED:
                return self._extension_answer(dispatch, decision_id, adopted=True)
            elif known["state"] == EXTENSION_LATE:
                return self._extension_answer(
                    dispatch, decision_id, adopted=False, reason="deadline_reached"
                )
            else:
                reached = self.time.reached(
                    dispatch.effective_ns, boot + WATCH_AHEAD_NS, self.config.freeze_margin_ns
                )
                instant = self.time.instant(boot)
                late = (
                    dispatch.deadline_begun
                    or dispatch.frozen is not None
                    or dispatch.state not in (OPEN, DRAINING)
                    or reached is not False
                )
                stamp = {
                    "via": via,
                    "at": format_time(utc_now()),
                    "bound": None if instant is None else instant.to_dict(),
                }
                if late:
                    reason = "deadline_reached"
                    known["state"] = EXTENSION_LATE
                    known["late"] = {
                        **stamp,
                        "cause": "time_bound_unavailable" if reached is None else "fence_passed",
                    }
                else:
                    reason = None
                    known.update(
                        state=EXTENSION_COMMITTED,
                        committed_via=via,
                        committed_at=stamp["at"],
                        committed=stamp["bound"],
                    )
                    dispatch.effective = (extension.new_ns, extension.new_deadline)
                self._save(dispatch)
                kind = "deadline_commit_late" if late else "deadline_committed"
                detail = {**extension.fields(), "via": via}
                if late:
                    detail["cause"] = known["late"]["cause"]
        if known is None or reason in ("not_prepared", "extension_conflict"):
            self.append(
                "deadline_commit_refused",
                dispatch=dispatch,
                detail={"decision_id": decision_id, "reason": reason, "via": via},
            )
            return self._extension_answer(dispatch, decision_id, adopted=False, reason=reason)
        self.append(kind, dispatch=dispatch, detail=detail)
        return self._extension_answer(dispatch, decision_id, adopted=reason is None, reason=reason)

    def _extension_answer(
        self,
        dispatch: DispatchTools,
        decision_id: str,
        *,
        prepared: bool | None = None,
        adopted: bool | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        with dispatch.lock:
            record = dispatch.extensions.get(decision_id)
            answer: dict[str, Any] = {
                "decision_id": decision_id,
                "state": None if record is None else record["state"],
                "reason": reason,
                "effective_deadline_at": format_time(dispatch.effective_at),
            }
        if prepared is not None:
            answer["prepared"] = prepared
        if adopted is not None:
            answer["adopted"] = adopted
        return answer

    # --- the control path (/e1/control) -------------------------------------------------------

    def control(
        self,
        token: str,
        operation: str,
        dispatch_id: str,
        fields: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One operation of the launcher's, under the dispatch's control token; an extension's
        operations carry *fields* (decision id, old and new deadline)."""
        if operation not in CONTROL_OPERATIONS:
            raise ExecutorRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"Unknown control operation {operation!r}."
            )
        extension: _Extension | None = None
        if operation in EXTENSION_OPERATIONS:
            try:
                extension = _Extension.parse({**(fields or {}), "dispatch_id": dispatch_id})
            except ValueError as exc:
                raise ExecutorRefusalError(
                    400, ErrorCode.INVALID_REQUEST, f"The extension is invalid: {exc}."
                ) from None
        elif fields:
            raise ExecutorRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"{operation} carries no other fields."
            )
        digest = token_sha256(token)
        with self._lock:
            dispatch = next(
                (item for item in self._dispatches.values() if item.control_digest == digest),
                None,
            )
        if dispatch is None:
            stored = self.registry.dispatch_by_control_token(digest)
            if stored is None or stored.dispatch_id != dispatch_id:
                raise ExecutorRefusalError(
                    401, ErrorCode.UNAUTHORIZED, "The control token names no dispatch here."
                )
            return {"op": operation, "applied": False, "dispatch": _stored_summary(stored)}
        if dispatch.dispatch_id != dispatch_id:
            raise ExecutorRefusalError(
                401, ErrorCode.UNAUTHORIZED, "The control token belongs to another dispatch."
            )
        detail: dict[str, Any] = {}
        if extension is not None:
            answer = self._extend(dispatch, operation, extension, "control")
            self.append(
                "control",
                dispatch=dispatch,
                detail={"op": operation, "decision_id": extension.decision_id, **answer},
            )
            return {"op": operation, "applied": True, **answer, "dispatch": self._summary(dispatch)}
        if operation == "suspend_token":
            self._suspend(dispatch, "launcher_suspend")
        elif operation == "freeze_tools":
            detail["freeze_confirmed"] = self._freeze(dispatch, "launcher_freeze")
        elif operation == "terminate_tools":
            self._spawn(self._terminate, dispatch, "launcher_terminate")
        else:
            self._root_ended(dispatch, "root_ended")
        self.append("control", dispatch=dispatch, detail={"op": operation, **detail})
        return {"op": operation, "applied": True, **detail, "dispatch": self._summary(dispatch)}

    # --- the exec service's commands (/e1/run) -------------------------------------------------

    def authorize(self, token: str, dispatch_id: str | None) -> DispatchTools:
        """The open dispatch *token* authorizes; raises :class:`ExecutorRefusalError`."""
        digest = token_sha256(token)
        with self._lock:
            dispatch = next(
                (item for item in self._dispatches.values() if item.exec_digest == digest), None
            )
        if dispatch is None:
            raise ExecutorRefusalError(
                401, ErrorCode.UNAUTHORIZED, "The exec token names no open dispatch here."
            )
        if dispatch_id is not None and dispatch_id != dispatch.dispatch_id:
            raise ExecutorRefusalError(
                401, ErrorCode.UNAUTHORIZED, "The exec token belongs to another dispatch."
            )
        with dispatch.lock:
            self._runnable(dispatch)
        return dispatch

    def _runnable(self, dispatch: DispatchTools) -> None:
        """Refuse a new command unless the dispatch may start one now (lock held)."""
        if dispatch.state != OPEN or dispatch.token == EXEC_CLOSED:
            raise ExecutorRefusalError(
                401, ErrorCode.UNAUTHORIZED, "The dispatch's tools are closed."
            )
        if dispatch.token == EXEC_SUSPENDED or dispatch.frozen is not None:
            raise ExecutorRefusalError(
                401,
                ErrorCode.UNAUTHORIZED,
                "The exec token is suspended: the dispatch was frozen.",
            )
        reached = self.time.reached(
            dispatch.effective_ns, self._boot(), self.config.freeze_margin_ns
        )
        if reached is None or dispatch.work_closed == "time_bound_unavailable":
            raise ExecutorRefusalError(
                503,
                ErrorCode.TIME_BOUND_UNAVAILABLE,
                "The exec service has no time bound on the host's clock; it starts nothing.",
            )
        if reached or dispatch.work_closed == "deadline":
            self._close_work(dispatch, "deadline")
            raise ExecutorRefusalError(
                409, ErrorCode.CUTOFF_PASSED, "The dispatch's cutoff is reached; no new command."
            )

    def prepare(self, dispatch: DispatchTools, request: ToolRequest) -> PreparedTool:
        """Register a command before it runs (intent before effect), with its leaf; raises
        :class:`ExecutorRefusalError`."""
        tool_id = new_id()
        with dispatch.lock:
            self._runnable(dispatch)
            dispatch.starting += 1
        document = {
            "command_sha256": request.digest(),
            "form": "argv" if request.argv is not None else "shell",
            "program": request.program(self.executor.shell),
            "cwd_given": request.cwd is not None,
            "variables": sorted(request.env),
        }
        registered = False
        try:
            ordinal = self.registry.insert_tool(
                tool_id, dispatch.dispatch_id, TOOL_STARTING, document, utc_now()
            )
            registered = True
            leaf = dispatch.tree.leaf(tool_id, ordinal)
        except (ExecutorStoreError, CgroupError, OSError) as exc:
            with dispatch.lock:
                dispatch.starting -= 1
            if registered:
                self.registry.update_tool(
                    tool_id, TOOL_FAILED, {**document, "error": str(exc)}, utc_now()
                )
            self.log.error("a command for %s could not be prepared: %s", dispatch.dispatch_id, exc)
            raise ExecutorRefusalError(
                503, ErrorCode.EXECUTOR_UNAVAILABLE, "The exec service cannot run the command now."
            ) from None
        self.append(
            "tool_registered",
            dispatch=dispatch,
            tool_id=tool_id,
            detail={"ordinal": ordinal, **document},
        )
        return PreparedTool(dispatch, request, tool_id, ordinal, leaf)

    def execute(self, prepared: PreparedTool, sink: OutputSink) -> ProcessOutput | HelperFailure:
        """Run a prepared command, relaying its output to *sink*; its outcome, or the helper's
        failure when no program ran."""
        dispatch = prepared.dispatch
        tool_id = prepared.tool_id
        row = self.registry.tool(tool_id)
        document = {} if row is None else dict(row.document)
        spec, reporting = self._spec(prepared)
        # A command that may report is anchored; a speaker reaching the executor waits for
        # its registration while it is pending.
        attribution = self.attribution if reporting else None
        pending = None if attribution is None else attribution.pending_start()
        try:
            running = self.executor.runner.start(spec)
        except StartError as exc:
            if attribution is not None and pending is not None:
                attribution.release(pending)
            with dispatch.lock:
                dispatch.starting -= 1
            failure = exc.failure
            detail = {"step": failure.step, "error": failure.error, "errno": failure.error_number}
            self.registry.update_tool(tool_id, TOOL_FAILED, {**document, **detail}, utc_now())
            self.append("tool_start_failed", dispatch=dispatch, tool_id=tool_id, detail=detail)
            return failure
        except BaseException:
            if attribution is not None and pending is not None:
                attribution.release(pending)
            raise
        if attribution is not None and pending is not None:
            self._anchor(attribution, pending, prepared, running)
        with dispatch.lock:
            dispatch.starting -= 1
            dispatch.running[tool_id] = running
            dispatch.tree.track(tool_id, running.pid)
            late = dispatch.terminating or dispatch.frozen is not None or dispatch.state != OPEN
        facts = {"pid": running.pid, "start_ticks": running.start_ticks}
        document.update(facts)
        self.registry.update_tool(tool_id, TOOL_RUNNING, document, utc_now())
        self.append("tool_started", dispatch=dispatch, tool_id=tool_id, detail=facts)

        def end_tool() -> None:
            dispatch.tree.kill_tool(tool_id, KILL_TIMEOUT_SECONDS)

        def ended_by() -> str | None:
            return ENDED_TERMINATED if late or dispatch.terminating else None

        if late:
            end_tool()
        else:
            try:
                sink.started(tool_id)
            except (OSError, ValueError):
                end_tool()
        output = self.executor.relay(running, sink, end_tool=end_tool, ended_by=ended_by)
        with dispatch.lock:
            dispatch.running.pop(tool_id, None)
        document.update(output.to_dict())
        self.registry.update_tool(tool_id, TOOL_EXITED, document, utc_now())
        self.append("tool_ended", dispatch=dispatch, tool_id=tool_id, detail=output.to_dict())
        return output

    def _spec(self, prepared: PreparedTool) -> tuple[ToolSpec, bool]:
        """How the command runs: R1a's spec, with R2's variables added after R1a's allowlist
        so a request cannot carry its own (section 6.4): the shim directory first on ``PATH``
        and the task id on every command, so that without a capability the helper still
        names the task and exits 4; while the dispatch's window is open, also the worker
        socket and the capability. Also whether the command may report."""
        spec = self.executor.spec(prepared.request, prepared.leaf)
        if self.reports is None:
            return spec, False
        environment = dict(spec.environment)
        environment["PATH"] = f"{self.config.shim_dir}:{environment['PATH']}"
        dispatch = prepared.dispatch
        environment["ORBITAL_TASK_ID"] = dispatch.task_id
        token = self.reports.token(dispatch.dispatch_id)
        if token is not None:
            environment.update(
                {
                    "ORBITAL_WORKER_SOCKET": str(self.config.worker_socket_path),
                    "ORBITAL_WORKER_TOKEN": token,
                }
            )
        return dataclasses.replace(spec, environment=environment), token is not None

    def _anchor(
        self,
        attribution: PeerAttribution,
        pending: PendingStart,
        prepared: PreparedTool,
        running: RunningTool,
    ) -> None:
        """Anchor the started command to its dispatch at once. Without its
        start time (it already ended), nothing could match it: the pending start is released."""
        if running.start_ticks is None:
            attribution.release(pending)
            return
        attribution.register(
            pending,
            pid=running.pid,
            start_time=running.start_ticks,
            task_id=prepared.dispatch.task_id,
            dispatch_id=prepared.dispatch.dispatch_id,
            tool_id=prepared.tool_id,
        )

    # --- freezing, the root's end and termination ---------------------------------------------

    def _suspend(self, dispatch: DispatchTools, cause: str) -> None:
        with dispatch.lock:
            if dispatch.token != EXEC_ACTIVE:
                return
            dispatch.token = EXEC_SUSPENDED
            self._save(dispatch)
        self.append("token_suspended", dispatch=dispatch, detail={"cause": cause})

    def _close_work(self, dispatch: DispatchTools, cause: str) -> None:
        """Close new work (the closure point, recorded once per cause)."""
        with dispatch.lock:
            if dispatch.work_closed == cause:
                return
            dispatch.work_closed = cause
            self._save(dispatch)
        self.append("work_closed", dispatch=dispatch, detail={"cause": cause})

    def _freeze(self, dispatch: DispatchTools, cause: str) -> bool:
        """Freeze the dispatch's tools and suspend its token; ``True`` once confirmed."""
        with dispatch.lock:
            first = dispatch.frozen is None
            if first:
                dispatch.frozen = cause
            if dispatch.token == EXEC_ACTIVE:
                dispatch.token = EXEC_SUSPENDED
            if dispatch.work_closed is None:
                dispatch.work_closed = cause
            self._save(dispatch)
        if first:
            self.append("freeze_requested", dispatch=dispatch, detail={"cause": cause})
        try:
            confirmed = dispatch.tree.freeze(FREEZE_TIMEOUT_SECONDS)
        except (CgroupError, OSError) as exc:
            self.append("freeze_failed", dispatch=dispatch, detail={"error": str(exc)})
            return False
        if first:
            self.append(
                "freeze_confirmed" if confirmed else "freeze_unconfirmed",
                dispatch=dispatch,
                detail={"cause": cause, "evidence": dispatch.document()["evidence"]},
            )
            if confirmed:
                self._check_late(dispatch, cause)
        return confirmed

    def _check_late(self, dispatch: DispatchTools, cause: str) -> None:
        """The tools' first freeze, confirmed when U is already past the effective deadline,
        cannot be shown on time: ``freeze_late``, with the lateness the bound allows (at most
        U - deadline, at least L - deadline) (section 6.6). Without a bound nothing is stated
        here: the confirmation's own record has no bound, so its timeliness is unknown."""
        instant = self.time.instant(self._boot())
        with dispatch.lock:
            deadline_ns = dispatch.effective_ns
            deadline_at = dispatch.effective_at
        if instant is None or instant.upper_ns <= deadline_ns:
            return
        self.append(
            "freeze_late",
            dispatch=dispatch,
            detail={
                "cause": cause,
                "deadline_at": format_time(deadline_at),
                "lateness_ns": instant.upper_ns - deadline_ns,
                "min_lateness_ns": max(0, instant.lower_ns - deadline_ns),
            },
        )

    def _deadline_action(self, dispatch: DispatchTools, deadline_ns: int) -> None:
        """Section 6.6 at the deadline, on this service's own bound with no message:
        new work is closed (already), the tools are frozen, then ended."""
        with dispatch.lock:
            live = dispatch.state in (OPEN, DRAINING) and dispatch.effective_ns == deadline_ns
        if not live:
            return
        self._freeze(dispatch, "deadline")
        self._terminate(dispatch, "deadline")

    def _root_ended(self, dispatch: DispatchTools, how: str) -> None:
        """The root ended (or the host closed the dispatch): the reporting window closes
        (R2), the token closes, and what the tools left may run until the leftover grace
        (D17). The window closes whatever the tools' state, after a termination too."""
        self._close_window(
            dispatch.dispatch_id,
            CloseReason.ROOT_ENDED if how == "root_ended" else CloseReason.CLOSED,
        )
        with dispatch.lock:
            first = dispatch.root_ended_at is None
            if first:
                dispatch.root_ended_at = utc_now()
            dispatch.token = EXEC_CLOSED
            if dispatch.state != OPEN:
                self._save(dispatch)
                return
            if not dispatch.running and not dispatch.starting and not dispatch.tree.populated():
                self._verified(dispatch, 0)
                self._save(dispatch)
                ended = True
            else:
                dispatch.state = DRAINING
                dispatch.leftover_pids = dispatch.tree.pids()
                dispatch.end_at = time.monotonic() + self.config.leftover_grace_seconds
                self._save(dispatch)
                ended = False
        if ended:
            self.append("termination_verified", dispatch=dispatch, detail={"leftovers": 0})
            self._remove_tree(dispatch)
        elif first:
            self.append(
                "leftovers_draining",
                dispatch=dispatch,
                detail={
                    "how": how,
                    "pids": len(dispatch.leftover_pids),
                    "grace_ms": round(self.config.leftover_grace_seconds * 1000),
                },
            )

    def _terminate(self, dispatch: DispatchTools, cause: str) -> None:
        """End every tool of the dispatch: SIGTERM (unless frozen), then the kill after 5 s;
        then state the termination from what remains (D17)."""
        with dispatch.lock:
            if dispatch.terminating or dispatch.state in (ENDED, CLOSED, LOST):
                return
            dispatch.terminating = True
            leftovers = dispatch.state == DRAINING
            dispatch.state = ENDING
            dispatch.token = EXEC_CLOSED
            if dispatch.work_closed is None:
                dispatch.work_closed = cause
            frozen = dispatch.frozen is not None
            self._save(dispatch)
        tree = dispatch.tree
        pids = tree.pids()
        self.append(
            "tools_ending",
            dispatch=dispatch,
            detail={"cause": cause, "pids": len(pids), "frozen": frozen, "leftovers": leftovers},
        )
        if pids and not frozen:
            counts = tree.signal(signal.SIGTERM)
            self.append(
                "tools_signalled", dispatch=dispatch, detail={"signal": "SIGTERM", **counts}
            )
            # Wait up to 5 s for what was signalled; when no signal was sent (each process
            # gone, or the signal refused), the kill follows at once.
            deadline = time.monotonic() + (TERM_SECONDS if counts.get("sent") else 0.0)
            while tree.populated() and time.monotonic() < deadline:
                time.sleep(POLL_SECONDS)
        if tree.populated():
            confirmed = tree.kill(KILL_TIMEOUT_SECONDS)
            self.append("tools_killed", dispatch=dispatch, detail={"confirmed": confirmed})
        remaining = tree.pids() if tree.populated() else []
        with dispatch.lock:
            if remaining:
                dispatch.state = LEFTOVER_RUNNING
                dispatch.leftover_pids = remaining
                dispatch.termination = Termination(TerminationState.UNVERIFIED)
                dispatch.next_kill = time.monotonic() + KILL_TIMEOUT_SECONDS
            else:
                self._verified(dispatch, len(pids) if leftovers else 0)
            self._save(dispatch)
        if remaining:
            self.append("leftover_running", dispatch=dispatch, detail={"pids": remaining})
            return
        self.append(
            "termination_verified",
            dispatch=dispatch,
            detail={"cause": cause, "leftovers_ended": dispatch.leftovers_ended},
        )
        self._remove_tree(dispatch)

    def _verified(self, dispatch: DispatchTools, leftovers_ended: int) -> None:
        """Every process ended (lock held)."""
        now = utc_now()
        dispatch.leftovers_ended = leftovers_ended
        dispatch.termination = Termination(TerminationState.VERIFIED, now, leftovers_ended)
        dispatch.ended_at = now
        dispatch.leftover_pids = []
        dispatch.end_at = None
        dispatch.state = CLOSED if dispatch.closed_at is not None else ENDED

    def _remove_tree(self, dispatch: DispatchTools) -> None:
        with contextlib.suppress(CgroupError, OSError):
            dispatch.tree.remove()
        if self.attribution is not None:
            # Every process ended: its anchors can no longer attribute anyone.
            self.attribution.forget_dispatch(dispatch.dispatch_id)

    # --- the watch ----------------------------------------------------------------------------

    def watch_round(self) -> None:
        """One round of the executor's watch: its clocks, each live dispatch's time, leftovers
        and termination, each open reporting window's deadline (R2), the orphans it
        inherited, and each second the Claude Code processes of the sandbox (section 8.5).
        """
        self._check_clocks()
        with self._lock:
            live = [dispatch for dispatch in self._dispatches.values() if dispatch.live]
        for dispatch in live:
            self._check_time(dispatch)
            self._check_end(dispatch)
        self._check_windows()
        with contextlib.suppress(OSError):
            self.trees.reap()
        if self.inspector is not None and time.monotonic() >= self._inspect_next:
            self._inspect_next = time.monotonic() + INSPECT_SECONDS
            self._inspect(self.inspector, live)

    def _check_clocks(self) -> None:
        """A discontinuity the executor sees invalidates its time bound (section 6.6)."""
        if self._clock is None:
            return
        sample = self._clock()
        previous, self._last_sample = self._last_sample, sample
        if previous is None:
            return
        found = discontinuity(previous, sample)
        if found is None:
            return
        self.time.invalidate(self._boot())
        self.append("time_discontinuity", detail={"kind": found[0], "delta_ns": found[1]})

    def _check_time(self, dispatch: DispatchTools) -> None:
        if dispatch.state not in (OPEN, DRAINING):
            return
        now = time.monotonic()
        with dispatch.lock:
            deadline_ns = dispatch.effective_ns
        # Two watch rounds ahead of U: the closure comes at the latest when U reaches the
        # cutoff minus m, however the rounds fall (section 6.6).
        reached = self.time.reached(
            deadline_ns, self._boot() + WATCH_AHEAD_NS, self.config.freeze_margin_ns
        )
        if reached is None:
            with dispatch.lock:
                if dispatch.lost_since is None:
                    dispatch.lost_since = now
                lost = now - dispatch.lost_since > self.config.freeze_margin_ns / NS_PER_SECOND
                busy = bool(dispatch.running) or dispatch.starting > 0
            if dispatch.work_closed is None:
                self._close_work(dispatch, "time_bound_unavailable")
            if lost and dispatch.frozen is None and (busy or dispatch.tree.populated()):
                self._freeze(dispatch, "time_bound_lost")
                self._spawn(self._terminate, dispatch, "time_bound_lost")
            return
        if reached:
            with dispatch.lock:
                dispatch.lost_since = None
                if dispatch.effective_ns != deadline_ns:
                    return  # a commit notice moved the deadline in time, meanwhile
                begin = not dispatch.deadline_begun
                if begin:
                    dispatch.deadline_begun = True
                    self._save(dispatch)
            self._close_work(dispatch, "deadline")
            if begin:
                self._spawn(self._deadline_action, dispatch, deadline_ns)
            return
        with dispatch.lock:
            dispatch.lost_since = None
            reopened = dispatch.work_closed == "time_bound_unavailable" and dispatch.frozen is None
            if reopened:
                dispatch.work_closed = None
                self._save(dispatch)
        if reopened:
            self.append("work_reopened", dispatch=dispatch, detail={"cause": "time_bound_restored"})

    def _check_end(self, dispatch: DispatchTools) -> None:
        if dispatch.state == DRAINING:
            due = dispatch.end_at is not None and time.monotonic() >= dispatch.end_at
            if due:
                self._spawn(self._terminate, dispatch, "leftover_grace")
                return
        if dispatch.state not in (DRAINING, LEFTOVER_RUNNING):
            return
        with dispatch.lock:
            busy = bool(dispatch.running) or dispatch.starting > 0 or dispatch.terminating
            if dispatch.state == LEFTOVER_RUNNING:
                busy = bool(dispatch.running)
            populated = dispatch.tree.populated()
            retry = (
                populated
                and dispatch.state == LEFTOVER_RUNNING
                and dispatch.next_kill is not None
                and time.monotonic() >= dispatch.next_kill
            )
            if retry:
                dispatch.next_kill = time.monotonic() + KILL_TIMEOUT_SECONDS
            if busy or populated:
                if retry:
                    # Bounded termination keeps trying while the slot stays taken.
                    with contextlib.suppress(CgroupError, OSError):
                        dispatch.tree.kill(0.0)
                return
            late = dispatch.state == LEFTOVER_RUNNING
            ended = len(dispatch.leftover_pids) if late else 0
            # A last look for session files before the end is recorded: one a copy wrote
            # since the last inspection is still reported (section 8.5), whatever its timing.
            final = (
                [] if self.inspector is None else self._session_entries(self.inspector, dispatch)
            )
            dispatch.nested.extend(final)
            self._verified(dispatch, ended)
            dispatch.terminating = False
            self._save(dispatch)
        for entry in final:
            self.append("nested_run", dispatch=dispatch, detail=entry)
        self.append(
            "termination_verified",
            dispatch=dispatch,
            detail={"late": late, "leftovers_ended": dispatch.leftovers_ended},
        )
        self._remove_tree(dispatch)

    # --- detection (section 8.5) ---------------------------------------------------------------

    def _inspect(self, inspector: ProcessInspector, live: list[DispatchTools]) -> None:
        """Detection supplements prevention, and all of it is agent-writable evidence: a
        Claude Code process in a dispatch's tree is ``nested_run`` (a contained copy, never
        prevented; the slot stays held while it runs, as one of the tree's processes), and so
        is a session file written in the tool user's configuration directory while the
        dispatch is open; one of the tool user's outside every tree is ``foreign_run`` (the
        profile does not hold: new dispatches are refused while it runs, and the host holds
        ``profile_violation``); another user's is listed only."""

        def trees() -> dict[str, list[int]]:
            return {dispatch.dispatch_id: dispatch.tree.pids() for dispatch in live}

        try:
            # The inspector reads the trees after it lists the processes, and again for one it
            # finds outside every tree.
            inspection = inspector.inspect(trees)
        except OSError as exc:
            self.log.warning("the Claude Code inspection failed: %s", exc)
            return
        new_foreign = [found for found in inspection.foreign if found.key not in self._foreign_keys]
        self._foreign_keys.update(found.key for found in new_foreign)
        self._foreign, self._other = inspection.foreign, inspection.other
        for found in new_foreign:
            self.append("foreign_run", detail=found.to_dict())
        for dispatch in live:
            entries = [
                {**found.to_dict(), "contained": True}
                for found in inspection.nested.get(dispatch.dispatch_id, ())
                if found.key not in dispatch.nested_keys
            ]
            entries.extend(self._session_entries(inspector, dispatch))
            with dispatch.lock:
                for found in inspection.nested.get(dispatch.dispatch_id, ()):
                    dispatch.nested_keys.add(found.key)
                dispatch.nested.extend(entries)
                dispatch.foreign_seen.extend(found.to_dict() for found in new_foreign)
                if entries or new_foreign:
                    self._save(dispatch)
            for entry in entries:
                self.append("nested_run", dispatch=dispatch, detail=entry)

    def _session_entries(
        self, inspector: ProcessInspector, dispatch: DispatchTools
    ) -> list[dict[str, Any]]:
        """The session files written in the tool user's configuration directory since the
        dispatch opened that were not reported yet (one root holds the slot at a time)."""
        if inspector.config_dir is None:
            return []
        found = session_files(inspector.config_dir, to_unix_ns(dispatch.opened_at))
        if not found:
            return []
        entries = []
        for item in found:
            session_id = str(item["session_id"])
            if session_id in dispatch.sessions_seen:
                continue
            dispatch.sessions_seen.add(session_id)
            entries.append(
                {"how": "session_file", "sessions": [session_id], "pid": None, "contained": True}
            )
        return entries

    def claude_processes(self) -> dict[str, Any]:
        """What the last inspection found outside the dispatches' trees, and the programs it
        recognises (``hello``)."""
        inspector = self.inspector
        return {
            "inspected": inspector is not None,
            "programs": [] if inspector is None else inspector.programs.facts(),
            "foreign": [found.to_dict() for found in self._foreign],
            "other": [found.to_dict() for found in self._other],
        }

    @property
    def foreign_running(self) -> bool:
        """Whether the last inspection saw a foreign run."""
        return bool(self._foreign)

    # --- reports (R2 sections 6.2, 6.4, 7.3) -----------------------------------------------

    def _close_window(self, dispatch_id: str, reason: CloseReason) -> None:
        """The reporting cutoff for the dispatch; the first reason stays."""
        if self.reports is not None:
            self.reports.close(dispatch_id, reason)

    def _check_windows(self) -> None:
        """Each open window against its dispatch's effective deadline, two rounds ahead as
        R1a's closure, with no margin, whatever the tools' state. R1a's
        own deadline check acts at the deadline minus m, and only for open or draining tools.
        A window whose time bound is gone but not yet lost is left open (:meth:`_cutoff`)."""
        if self.reports is None:
            return
        boot = self._boot() + WATCH_AHEAD_NS
        for dispatch_id in self.reports.open_dispatches():
            try:
                reason = self._cutoff(dispatch_id, boot)
            except TimeBoundUnavailableError:
                continue
            if reason is not None:
                self.reports.close(dispatch_id, reason)

    def report_cutoff(self, dispatch_id: str) -> CloseReason | None:
        """The capability registry's hook for each report (steps 5 and 7 of its admission:
        before its window is judged, and at its admission instant): the cutoff judged now,
        with no margin, so a report is never admitted past the deadline between two watch
        rounds, nor while the deadline cannot be judged (:class:`TimeBoundUnavailableError`,
        raised by :meth:`_cutoff`). Called outside the registry's lock."""
        return self._cutoff(dispatch_id, self._boot())

    def _cutoff(self, dispatch_id: str, boot_ns: int) -> CloseReason | None:
        """``time_bound_lost`` once the bound is lost (R1a section 6.6): the dispatch's
        tools frozen for it, or no bound for longer than m since the watch first saw it gone
        (the window does not reopen); ``deadline`` once U(*boot_ns*) reaches the effective
        deadline; else ``None``. While the bound is gone but not yet lost, the deadline
        cannot be judged and the host's next exchange may still restore the bound:
        :class:`TimeBoundUnavailableError`, and nothing closes."""
        with self._lock:
            dispatch = self._dispatches.get(dispatch_id)
        if dispatch is None:
            return None
        with dispatch.lock:
            deadline_ns = dispatch.effective_ns
            frozen, lost_since = dispatch.frozen, dispatch.lost_since
        if frozen == "time_bound_lost":
            return CloseReason.TIME_BOUND_LOST
        reached = self.time.reached(deadline_ns, boot_ns, 0)
        if reached is None:
            margin = self.config.freeze_margin_ns / NS_PER_SECOND
            if lost_since is not None and time.monotonic() - lost_since > margin:
                return CloseReason.TIME_BOUND_LOST
            raise TimeBoundUnavailableError(
                f"dispatch {dispatch_id}: the executor has no time bound now"
            )
        return CloseReason.DEADLINE if reached else None

    def report_facts(self, dispatch_id: str) -> dict[str, Any] | None:
        """What ``whoami`` says of the dispatch (section 7.3), ``None`` when this process
        does not know it: the task, the Claude session, the selection revision, the
        effective deadline and the whole seconds left until it on the time bound (``None``
        without a bound). Read without the dispatch's lock: the root's end closes the
        window, then saves the dispatch under that lock, where a write that meets a busy
        store waits out the store's timeout, and ``whoami`` must show the cutoff meanwhile."""
        with self._lock:
            dispatch = self._dispatches.get(dispatch_id)
        if dispatch is None:
            return None
        deadline_ns, deadline_at = dispatch.effective
        left = self.time.seconds_left(deadline_ns, self._boot(), 0)
        reporting = dispatch.reporting
        return {
            "task_id": dispatch.task_id,
            "claude_session_id": dispatch.session_id,
            "selection_revision": None if reporting is None else reporting.selection_revision,
            "deadline_at": format_time(deadline_at),
            "remaining_execution_seconds": None if left is None else max(0, math.floor(left)),
        }

    def _reports_document(self, dispatch_id: str) -> dict[str, Any]:
        """``reports`` in the dispatch's document, with R2's reporting."""
        if self.reports is None:
            return {}
        try:
            return {"reports": self.reports.reports_document(dispatch_id)}
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the dispatch's reports could not be read: {exc}") from exc

    # --- what the host reads ----------------------------------------------------------------

    def _summary(self, dispatch: DispatchTools) -> dict[str, Any]:
        """A dispatch's state as a receipt or a control answer gives it."""
        with dispatch.lock:
            return {
                "dispatch_id": dispatch.dispatch_id,
                "state": dispatch.state,
                "token": dispatch.token,
                "frozen": dispatch.frozen,
                "work_closed": dispatch.work_closed,
                "termination": dispatch.termination.to_dict(),
                "effective_deadline_at": format_time(dispatch.effective_at),
            }

    def live_ids(self) -> list[str]:
        """The dispatches whose tools this incarnation still supervises."""
        with self._lock:
            return sorted(item.dispatch_id for item in self._dispatches.values() if item.live)

    def documents(self, dispatch_id: str | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
        """Each dispatch's document with its tool tree now (``GET /x1/state``): one, or this
        incarnation's live ones and the most recently changed."""
        if dispatch_id is not None:
            found = self.document(dispatch_id)
            return [] if found is None else [found]
        with self._lock:
            live = [item.dispatch_id for item in self._dispatches.values() if item.live]
        recent = [row.dispatch_id for row in self.registry.dispatches(limit=limit)]
        ordered = list(dict.fromkeys([*live, *recent]))[:limit]
        return [doc for doc in (self.document(item) for item in ordered) if doc is not None]

    def document(self, dispatch_id: str) -> dict[str, Any] | None:
        """One dispatch's document with its tool tree (counts of started, running, ended and
        reaped commands; the cgroup's state and the live processes)."""
        with self._lock:
            dispatch = self._dispatches.get(dispatch_id)
        tools = self.registry.tools(dispatch_id)
        if dispatch is None:
            stored = self.registry.dispatch(dispatch_id)
            if stored is None:
                return None
            return {
                **stored.document,
                "tools": _tool_counts(tools, None),
                "processes": None,
                **self._reports_document(dispatch_id),
            }
        with dispatch.lock:
            document = dispatch.document()
            live = dispatch.live
        alive = None
        if live:
            alive = {tool.tool_id for tool in tools if dispatch.tree.tool_pids(tool.tool_id)}
        return {
            **document,
            "tools": _tool_counts(tools, alive),
            "processes": dispatch.tree.facts() if live else None,
            **self._reports_document(dispatch_id),
        }

    # --- threads ------------------------------------------------------------------------------

    def _spawn(self, target: Callable[..., None], *args: Any) -> None:
        """Run *target* on its own thread; :meth:`stop` waits for it."""

        def run_it() -> None:
            try:
                target(*args)
            except Exception:
                self.log.exception("an executor task failed")
            finally:
                with self._tasks_lock:
                    self._tasks.discard(threading.current_thread())

        thread = threading.Thread(target=run_it, name="executor-task", daemon=True)
        with self._tasks_lock:
            self._tasks.add(thread)
        thread.start()

    def stop(self) -> None:
        """At the executor's stop: end every live dispatch's tools (nothing outlives the
        executor's supervision), then wait for the tasks."""
        self._stopping.set()
        with self._lock:
            live = [dispatch for dispatch in self._dispatches.values() if dispatch.live]
        for dispatch in live:
            self._terminate(dispatch, "executor_stopping")
        deadline = time.monotonic() + JOIN_SECONDS
        while True:
            with self._tasks_lock:
                pending = [task for task in self._tasks if task is not threading.current_thread()]
            remaining = deadline - time.monotonic()
            if not pending or remaining <= 0:
                return
            pending[0].join(remaining)


def _tool_counts(tools: list[ToolRow], alive: set[str] | None) -> dict[str, int]:
    """``started`` (the program ran), ``running`` (its process too), ``ended`` (its process
    exited) and ``reaped`` (it exited and nothing it started is left; *alive* names the
    commands with a process left, ``None`` once the tree is gone)."""
    finished = (TOOL_EXITED, TOOL_LOST)
    return {
        "started": sum(tool.state in (TOOL_RUNNING, *finished) for tool in tools),
        "running": sum(tool.state == TOOL_RUNNING for tool in tools),
        "ended": sum(tool.state in finished for tool in tools),
        "reaped": sum(
            tool.state in finished and (alive is None or tool.tool_id not in alive)
            for tool in tools
        ),
        "failed": sum(tool.state == TOOL_FAILED for tool in tools),
    }


@dataclass(frozen=True, slots=True)
class _Extension:
    """An extension message: the decision, the dispatch, the deadline replaced and the new
    one (D30)."""

    dispatch_id: str
    decision_id: str
    old_deadline: datetime
    new_deadline: datetime

    @property
    def old_ns(self) -> int:
        return to_unix_ns(self.old_deadline)

    @property
    def new_ns(self) -> int:
        return to_unix_ns(self.new_deadline)

    @classmethod
    def parse(cls, payload: Mapping[str, Any]) -> _Extension:
        what = "the extension"
        require_exact_keys(payload, EXTENSION_KEYS, what)
        extension = cls(
            read_uuid(payload, "dispatch_id", what),
            read_uuid(payload, "decision_id", what),
            read_time(payload, "old_deadline", what),
            read_time(payload, "new_deadline", what),
        )
        if extension.new_deadline <= extension.old_deadline:
            raise ValueError("the new deadline must be later than the one it replaces")
        return extension

    def fields(self) -> dict[str, str]:
        return {
            "decision_id": self.decision_id,
            "old_deadline": format_time(self.old_deadline),
            "new_deadline": format_time(self.new_deadline),
        }

    def same_as(self, record: Mapping[str, Any]) -> bool:
        return record.get("old_deadline") == format_time(self.old_deadline) and record.get(
            "new_deadline"
        ) == format_time(self.new_deadline)


def _stored_extension(row: DispatchRow, decision_id: str) -> dict[str, Any]:
    """What an earlier incarnation's record holds for an extension (prepared, committed or
    nothing), for the host's reconciliation by decision id."""
    found = row.document.get("extensions")
    records = [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []
    record = next((item for item in records if item.get("decision_id") == decision_id), None)
    return {
        "decision_id": decision_id,
        "state": None if record is None else record.get("state"),
        "dispatch": _stored_summary(row),
        "effective_deadline_at": row.document.get("effective_deadline_at")
        or row.document.get("deadline_at"),
    }


def _stored_summary(row: DispatchRow) -> dict[str, Any]:
    document = row.document
    return {
        "dispatch_id": row.dispatch_id,
        "state": row.state,
        "token": document.get("token"),
        "frozen": document.get("frozen"),
        "work_closed": document.get("work_closed"),
        "termination": document.get("termination"),
    }


def _sessions_ended(sessions: set[int]) -> bool:
    """Whether no process of *sessions* is left (after killing what was found)."""
    if not sessions:
        return True
    members = [pid for pid in all_pids() if session_of(pid) in sessions]
    for pid in members:
        send_signal(pid, signal.SIGKILL)
    deadline = time.monotonic() + KILL_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not [pid for pid in all_pids() if session_of(pid) in sessions]:
            return True
        time.sleep(POLL_SECONDS)
    return False
