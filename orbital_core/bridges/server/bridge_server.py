"""The executor, ``orbital-bridge serve``, on the worker side (plan R1a 5.3, 7.4, 8.2, 8.6; D8,
D17, D18, D25, D29).

R1's bridge server ran Claude Code from its own HTTP routes; the launcher runs Claude Code now,
in the launch sandbox (section 5.7), and the host serves R1's routes (section 7.7). What runs
here is the executor of Claude Code's tool commands, one per worker sandbox user (D8):

- ``/x1/`` for the host's executor link, under the executor key (:mod:`.request_handler`):
  hello, the host's lease, the host's tool commands, their receipts and the executor's state,
  and from R2 the replies the host delivers (``deliver_reply``) and their receipts, and the
  capacity reservations it asks for (``reserve_capacity``, ``cancel_reservation``) with the
  outbox's free capacity, and from R3 (section 6.2) each interactive Claude Code process's
  dispatch (``open_process``, ``close_process``) and the executor's record of it
  (``GET /x1/processes``, :mod:`.monitor_endpoints`);
- ``/e1/``, the exec service, under each dispatch's own tokens (:mod:`.exec_service`): the
  commands the launcher's exec client sends, and its control operations;
- the worker socket (R2 sections 6.4, 7.3; :mod:`.worker_server`), where ``orbital-report``
  reports for its task and fetches and acknowledges the replies to its questions, under the
  task's capability and from a command of the task;
- a watch: the executor's clocks and time bound, each dispatch's deadline and leftover grace,
  each reporting window's cutoff, and the orphans it inherits as a subreaper.

Every fact the executor states lives in its store (``executor.sqlite3``), written before the
answer that depends on it; its evidence stream is the host's to read (``GET /x1/state``), and
from R2 the worker's events too: the control events with the state, the milestones at
``GET /x1/progress``. At start the executor sweeps what an earlier incarnation left (its
dispatch cgroups killed, every dispatch it had stated ``lost``, every reporting window it left
open closed ``executor_restarted``, and from R3 every interactive process's dispatch it left
open ``lost`` and its worker credential closed) before it answers anyone, under a new epoch,
and notes its outbox's newest sequence then: every event the epoch writes is numbered above
it.

R2's layout: the ``orbital-report`` shim is written to ``<state>/bin`` at start. When the
commands run as another user than the executor, the state directory is ``0711`` and ``bin/``
``0755``, so they reach the shim and the worker socket (``0666``; the worker server closes
every connection of another user) without listing or creating anything there. Every other
file stays ``0600``.
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import shlex
import shutil
import stat
import sys
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.executor.claude_code_executor import ClaudeCodeExecutor
from orbital_core.bridges.executor.process_inspector import KnownPrograms, ProcessInspector
from orbital_core.bridges.executor.process_runner import ProcessRunner
from orbital_core.bridges.executor.utils.claude_code_executor import ToolUser
from orbital_core.bridges.executor.utils.process_runner import (
    boot_id,
    parent_pid,
    set_child_subreaper,
    start_ticks,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.models.event_page import DEFAULT_PAGE_EVENTS
from orbital_core.bridges.models.executor_command import (
    CapacityReservation,
    DeliverReply,
    ExecutorCommand,
    ExecutorCommandKind,
    OpenProcess,
    ProcessRefusal,
)
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    HostClockStamp,
    ReceiptState,
)
from orbital_core.bridges.models.utils import (
    canonical_json,
    format_time,
    is_epoch,
    is_uuid,
    read_uuid,
    require_exact_keys,
    utc_now,
)
from orbital_core.bridges.reports.capability_registry import (
    CapabilityRegistry,
    CloseReason,
    TimeBoundUnavailableError,
)
from orbital_core.bridges.reports.peer_attribution import PeerAttribution
from orbital_core.bridges.reports.report_outbox import ReportOutbox, ReportStore, ReportStoreError
from orbital_core.bridges.server.errors import ExecutorRefusalError, ExecutorStartError
from orbital_core.bridges.server.exec_service import ExecServer
from orbital_core.bridges.server.executor_store_schema import ExecutorStoreError
from orbital_core.bridges.server.monitor_endpoints import ProcessReads
from orbital_core.bridges.server.request_handler import ExecutorLinkServer
from orbital_core.bridges.server.scope_lock import LockHeldError, ScopeLock
from orbital_core.bridges.server.server_config import ServerConfig
from orbital_core.bridges.server.task_registry import (
    PROCESS_CLOSED,
    PROCESS_LOST,
    PROCESS_OPEN,
    PROCESS_STATES,
    TaskRegistry,
    process_fields,
    process_record,
)
from orbital_core.bridges.server.task_supervisor import (
    LIVE_STATES,
    ClockSample,
    TaskSupervisor,
)
from orbital_core.bridges.server.tool_tree import ToolTrees
from orbital_core.bridges.server.utils import (
    EXECUTOR_SERVICE,
    RELEASE,
    ProfileReport,
    SharedTimeBound,
    clock_sample,
    profile_report,
)
from orbital_core.bridges.server.worker_server import WorkerServer, WorkerService
from orbital_core.bridges.utils import boot_clock_ns, make_non_dumpable

LOG = logging.getLogger("orbital_core.bridges.server")

WATCH_SECONDS = 0.1
SWEEP_TIMEOUT_SECONDS = 5.0
JOIN_SECONDS = 10.0

SHIM_NAME = "orbital-report"
"""The helper's command in ``<state>/bin``, first on each command's ``PATH`` (R2 section
6.4)."""

SHIM_MODE = 0o755
"""``<state>/bin`` and the shim: the tool user runs it; only the executor's user writes."""

SHARED_STATE_MODE = 0o711
"""The state directory when the commands run as another user: they traverse it to the
worker socket and the shim, and can neither list it nor create anything in it."""


def release_dir() -> Path:
    """The directory the running release is imported from (the pre-exec helper imports from it
    too)."""
    return Path(__file__).resolve().parents[3]


class BridgeServer:
    """One executor for one worker sandbox user (D8).

    :meth:`start` takes the executor's locks, opens its store, sweeps what an earlier
    incarnation left and starts serving ``/x1/`` and ``/e1/``; :meth:`serve_forever` blocks
    until :meth:`request_stop` or :meth:`stop`; :meth:`stop` ends every dispatch's tools first,
    so nothing outlives the executor's supervision.
    """

    def __init__(
        self,
        config: ServerConfig,
        *,
        log: logging.Logger | None = None,
        boot_clock: Callable[[], int] = boot_clock_ns,
        clock: ClockSample | None = clock_sample,
        subreaper: bool = True,
        scope: str | None = None,
        python: str | None = None,
        release: Path | None = None,
        umask: int | None = 0o077,
    ) -> None:
        self.config = config
        self.log = log or LOG
        self._boot_clock = boot_clock
        self._clock = clock
        self._want_subreaper = subreaper
        self._python = python or sys.executable
        self._release = release or release_dir()
        self._umask = umask
        self._previous_umask: int | None = None
        self._scope = ScopeLock(config.state_dir, scope=scope)
        self._registry: TaskRegistry | None = None
        self._supervisor: TaskSupervisor | None = None
        self._trees: ToolTrees | None = None
        self._link_server: ExecutorLinkServer | None = None
        self._exec_server: ExecServer | None = None
        self._worker_server: WorkerServer | None = None
        self._report_store: ReportStore | None = None
        self._outbox: ReportOutbox | None = None
        self._reports: CapabilityRegistry | None = None
        self._serving: list[ExecutorLinkServer | ExecServer | WorkerServer] = []
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._stop_requested = threading.Event()
        self._stop_lock = threading.Lock()
        self._stopped = False
        self._guard = threading.RLock()
        self._time = SharedTimeBound(config.drift_ppm)
        self.epoch = secrets.token_hex(16)
        self._epoch_start_seq = 0
        self.started_at: datetime | None = None
        self._started_boot_ns = 0
        self._lease: dict[str, Any] | None = None
        self._profile = ProfileReport((), {})
        self._subreaper = False
        self._cgroup_problem: str | None = None
        self._shell: str | None = None

    # --- life cycle ----------------------------------------------------------------------------

    @property
    def port(self) -> int:
        """The port of ``/x1/``."""
        if self._link_server is None:
            raise RuntimeError("the executor is not serving")
        return self._link_server.port

    @property
    def exec_port(self) -> int:
        """The port of ``/e1/``."""
        if self._exec_server is None:
            raise RuntimeError("the executor is not serving")
        return self._exec_server.port

    @property
    def worker_socket(self) -> Path:
        """The worker socket's path (R2 section 7.3)."""
        if self._worker_server is None:
            raise RuntimeError("the executor is not serving")
        return self._worker_server.socket_path

    @property
    def reports(self) -> CapabilityRegistry:
        """The capabilities and reporting windows (R2 section 6.4)."""
        if self._reports is None:
            raise RuntimeError("the executor is not serving")
        return self._reports

    @property
    def registry(self) -> TaskRegistry:
        return self._require_registry()

    @property
    def supervisor(self) -> TaskSupervisor:
        return self._require_supervisor()

    @property
    def time_bound(self) -> SharedTimeBound:
        return self._time

    @property
    def profile(self) -> ProfileReport:
        return self._profile

    def start(self) -> None:
        """Start everything in order; raises on the first failure, leaving nothing running."""
        try:
            self._start()
        except BaseException:
            self._abort()
            raise

    def _start(self) -> None:
        config = self.config
        if self._umask is not None:
            self._previous_umask = os.umask(self._umask)
        state = config.state_dir
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if state.stat().st_uid != os.geteuid():
            raise ExecutorStartError(f"{state} belongs to another user")
        state.chmod(0o700)
        if not config.workdir.is_dir():
            raise ExecutorStartError(f"the project root {config.workdir} is not a directory")
        try:
            self._scope.acquire()
        except LockHeldError as exc:
            raise ExecutorStartError(str(exc)) from None
        if not make_non_dumpable():
            self.log.warning("the executor could not make itself non-dumpable (D18)")
        self._subreaper = self._want_subreaper and set_child_subreaper()
        if self._want_subreaper and not self._subreaper:
            self.log.warning("the executor could not become a subreaper (D17)")
        registry = TaskRegistry.open(config.store_path, release=RELEASE)
        self._registry = registry
        # R2: the reports layer's own connection to the record the registry migrated.
        try:
            report_store = ReportStore.open(config.store_path)
        except ReportStoreError as exc:
            raise ExecutorStartError(str(exc)) from None
        self._report_store = report_store
        outbox = ReportOutbox(report_store)
        self._outbox = outbox
        reports = CapabilityRegistry(
            outbox,
            config.report_bounds,
            instance_id=registry.instance_id,
            epoch=self.epoch,
            cutoff=self._report_cutoff,
            key_texts=config.key_texts,
            token_digests=self._live_token_digests,
        )
        self._reports = reports
        try:
            # Their tokens died with the process that held them.
            windows_closed = reports.startup()
        except ReportStoreError as exc:
            raise ExecutorStartError(
                f"the reporting windows an earlier executor left open cannot be closed ({exc})"
            ) from None
        try:
            # R3: so did each interactive process's worker credential; its dispatch is marked
            # lost once the supervisor runs (below).
            credentials_closed = reports.startup_processes()
        except ReportStoreError as exc:
            raise ExecutorStartError(
                f"the process credentials an earlier executor left open cannot be closed ({exc})"
            ) from None
        try:
            # R2 L427: every event this epoch writes is numbered above it, so the host reads
            # a store restored from a copy on from here (the closures above wrote no event).
            self._epoch_start_seq = outbox.latest_seq()
        except ReportStoreError as exc:
            raise ExecutorStartError(f"the outbox cannot be read ({exc})") from None
        boot: str | None = None
        with contextlib.suppress(OSError):
            boot = boot_id()
        attribution = PeerAttribution(
            report_store,
            boot_id=boot or "unknown",
            executor_pid=os.getpid(),
            parent_of=parent_pid,
            start_of=start_ticks,
        )
        self.started_at = utc_now()
        self._started_boot_ns = self._boot()
        self._scope.record_owner(
            instance_id=registry.instance_id, epoch=self.epoch, started_at=self.started_at
        )
        self._profile = profile_report(
            exec_user=config.exec_user, tool_user=config.tool_user, cgroup=config.cgroup
        )
        if not self._profile.holds:
            level = logging.INFO if config.test_profile else logging.WARNING
            self.log.log(
                level,
                "the worker profile does not hold%s: %s",
                " (test profile)" if config.test_profile else "; tools are refused",
                "; ".join(self._profile.problems),
            )
        try:
            user = ToolUser.lookup(config.tool_user)
        except ValueError as exc:
            raise ExecutorStartError(str(exc)) from None
        if config.tool_home is not None:
            user = ToolUser(user.name, user.uid, user.gid, user.groups, config.tool_home)
        if not user.is_executor:
            state.chmod(SHARED_STATE_MODE)
        socket_path = config.worker_socket_path
        if config.worker_socket is not None:
            _check_socket_directory(socket_path.parent)
        self._write_shim()
        try:
            shell = shutil.which(config.worker_shell, path=config.tool_path)
        except ValueError:
            shell = None
        if shell is None:
            raise ExecutorStartError(
                f"the worker shell {config.worker_shell!r} is not on {config.tool_path}"
            )
        self._shell = shell
        runner = ProcessRunner(python=self._python, release_dir=self._release)
        trees = ToolTrees(
            config.cgroup,
            children=runner.children,
            children_lock=runner.lock,
            subreaper=self._subreaper,
        )
        self._trees = trees
        self._cgroup_problem = trees.problem()
        swept = trees.sweep(SWEEP_TIMEOUT_SECONDS) if self._cgroup_problem is None else []
        executor = ClaudeCodeExecutor(
            runner=runner,
            user=user,
            workdir=config.workdir,
            tool_path=config.tool_path,
            shell=shell,
            log=self.log,
        )
        supervisor = TaskSupervisor(
            config=config,
            registry=registry,
            trees=trees,
            executor=executor,
            time_bound=self._time,
            epoch=self.epoch,
            profile=self._profile,
            boot_clock=self._boot_clock,
            clock=self._clock,
            log=self.log,
            inspector=ProcessInspector(
                KnownPrograms(config.tool_path),
                tool_uid=user.uid,
                tool_path=config.tool_path,
                config_dir=user.home / ".claude",
            ),
            reports=reports,
            attribution=attribution,
        )
        self._supervisor = supervisor
        lost = supervisor.reconcile(swept)
        self._lose_processes(credentials_closed)
        self._append(
            "executor_started",
            detail={
                "release": RELEASE,
                "pid": os.getpid(),
                "boot_id": boot,
                "project_root": str(config.workdir),
                "exec_user": config.exec_user,
                "tool_user": config.tool_user,
                "shell": shell,
                "test_profile": config.test_profile,
                "profile": self._profile.to_dict(),
                "cgroup": None if config.cgroup is None else str(config.cgroup),
                "cgroup_problem": self._cgroup_problem,
                "subreaper": self._subreaper,
                "worker_socket": str(socket_path),
                "report_windows_closed": windows_closed,
            },
        )
        if swept or lost:
            self._append("leftovers_swept", detail={"cgroups": swept, "dispatches": lost})
        self._link_server = ExecutorLinkServer(
            (config.bind, config.port),
            self,
            log=self.log,
            max_request_bytes=config.max_request_bytes,
            socket_timeout_seconds=config.socket_timeout_seconds,
            authenticator=MessageAuthenticator(
                config.key,
                clock_skew_seconds=config.clock_skew_seconds,
                nonce_cache=NonceCache(ttl_seconds=2 * config.clock_skew_seconds),
            ),
        )
        self._exec_server = ExecServer(
            (config.exec_bind, config.exec_port),
            supervisor,
            boot_clock=self._boot_clock,
            log=self.log,
            max_request_bytes=config.max_request_bytes,
            socket_timeout_seconds=config.socket_timeout_seconds,
        )
        try:
            worker_server = WorkerServer(
                socket_path,
                WorkerService(
                    reports,
                    attribution,
                    supervisor.report_facts,
                    max_waiters=config.report_bounds.max_waiters,
                ),
                attribution,
                allowed_uids={user.uid, os.geteuid()},
                log=self.log,
                socket_timeout_seconds=config.socket_timeout_seconds,
            )
        except OSError as exc:
            raise ExecutorStartError(
                f"the worker socket {socket_path} cannot be served ({exc})"
            ) from None
        self._worker_server = worker_server
        reports.start()
        servers: tuple[tuple[str, ExecutorLinkServer | ExecServer | WorkerServer], ...] = (
            ("executor-x1", self._link_server),
            ("executor-e1", self._exec_server),
            ("executor-worker", worker_server),
        )
        for name, server in servers:
            thread = threading.Thread(target=server.serve_forever, name=name, daemon=True)
            self._threads.append(thread)
            self._serving.append(server)
            thread.start()
        watch = threading.Thread(target=self._watch, name="executor-watch", daemon=True)
        self._threads.append(watch)
        watch.start()
        self.log.info(
            "executor serving /x1/ on %s:%s, /e1/ on %s:%s and the worker socket at %s "
            "for %s (epoch %s%s)",
            config.bind,
            self._link_server.port,
            config.exec_bind,
            self._exec_server.port,
            socket_path,
            config.workdir,
            self.epoch,
            ", test profile" if config.test_profile else "",
        )

    def serve_forever(self) -> None:
        """Block until :meth:`request_stop` (then stop) or :meth:`stop`."""
        while not self._stopping.is_set():
            if self._stop_requested.wait(0.5):
                self.stop()
                return

    def request_stop(self) -> None:
        """Ask :meth:`serve_forever` to stop the executor (safe from a signal handler)."""
        self._stop_requested.set()

    def stop(self) -> None:
        """Stop serving and release everything (idempotent): new commands and reports are
        refused first, then every live dispatch's tools are ended, then the host's link
        closes."""
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
        self._stopping.set()
        if self._exec_server is not None and self._exec_server in self._serving:
            self._exec_server.shutdown()
        if self._worker_server is not None and self._worker_server in self._serving:
            self._worker_server.shutdown()
        if self._supervisor is not None:
            live = self._supervisor.live_ids()
            self._supervisor.stop()
            with contextlib.suppress(Exception):
                self._append("executor_stopped", detail={"dispatches_ended": live})
        if self._link_server is not None and self._link_server in self._serving:
            self._link_server.shutdown()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=JOIN_SECONDS)
        self._threads = []
        self._close()

    def _abort(self) -> None:
        """Undo a start that failed part of the way (nothing was served yet, or what was is
        shut down)."""
        self._stopping.set()
        for server in self._serving:
            server.shutdown()
        if self._supervisor is not None:
            self._supervisor.stop()
        for thread in self._threads:
            thread.join(timeout=JOIN_SECONDS)
        self._threads = []
        self._close()

    def _close(self) -> None:
        self._stopping.set()
        self._serving = []
        for server in (self._exec_server, self._worker_server, self._link_server):
            if server is not None:
                server.server_close()
        self._exec_server = None
        self._worker_server = None
        self._link_server = None
        if self._reports is not None:
            # Windows still closing are closed at the next start (executor_restarted).
            self._reports.stop()
        self._outbox = None
        if self._report_store is not None:
            self._report_store.close()
            self._report_store = None
        if self._registry is not None:
            self._registry.close()
            self._registry = None
        self._scope.release()
        if self._previous_umask is not None:
            os.umask(self._previous_umask)
            self._previous_umask = None

    def _write_shim(self) -> Path:
        """``<state>/bin/orbital-report``, written when absent or different (R2 section 6.4).
        The executor's interpreter runs isolated (``-I``): a command's working directory or
        environment cannot put another ``orbital_core`` first."""
        directory = self.config.shim_dir
        try:
            directory.mkdir(mode=SHIM_MODE, exist_ok=True)
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise ExecutorStartError(f"{directory} is not a directory of the executor's user")
            directory.chmod(SHIM_MODE)
            shim = directory / SHIM_NAME
            text = shim_text(self._python, self._release)
            if _current_shim(shim) != text:
                _replace(shim, text.encode("utf-8"), SHIM_MODE)
        except OSError as exc:
            raise ExecutorStartError(
                f"the orbital-report shim cannot be written in {directory} ({exc})"
            ) from None
        return shim

    def _watch(self) -> None:
        supervisor = self._require_supervisor()
        while not self._stopping.wait(WATCH_SECONDS):
            try:
                supervisor.watch_round()
            except Exception:
                if self._stopping.is_set():
                    return
                self.log.exception("a round of the executor's watch failed")

    # --- facts ---------------------------------------------------------------------------------

    def _boot(self) -> int:
        return self._boot_clock()

    def _time_summary(self) -> dict[str, Any]:
        instant = self._time.instant(self._boot())
        return {
            "available": instant is not None,
            "bound": None if instant is None else instant.to_dict(),
            "drift_ppm": self._time.drift_ppm,
            "freeze_margin_ns": self.config.freeze_margin_ns,
        }

    def _observe(self, stamp: HostClockStamp) -> bool:
        """Keep the stamp's measurement if it is valid and was made with this incarnation (the
        launcher's rule, section 6.6): a newer measurement the kept ones contradict replaces
        the bound (``time_basis_stepped`` forward, ``time_basis_diverged`` backward); an older
        one is stale and dropped."""
        measurement = stamp.measurement
        if measurement is None or measurement.boot_ns < self._started_boot_ns:
            return False
        boot = self._boot()
        if measurement.boot_ns > boot:
            return False
        available = self._time.available(boot)
        kept, cause, size = self._time.observe(measurement)
        if cause is not None:
            self._append(cause, detail={"size_ns": size, "kept": kept})
        if kept and not available and self._require_supervisor().live_ids():
            self._append("time_bound_restored", detail={"boot_ns": measurement.boot_ns})
        return kept

    def _append(
        self, kind: str, *, dispatch_id: str | None = None, detail: Mapping[str, Any] | None = None
    ) -> int:
        return self._require_supervisor().append(kind, dispatch_id=dispatch_id, detail=detail)

    def _report_cutoff(self, dispatch_id: str) -> CloseReason | None:
        """The capability registry's hook at each admission instant: the supervisor's
        cutoff, once it runs (before, nothing is served), raising its
        :class:`TimeBoundUnavailableError` while the deadline cannot be judged."""
        supervisor = self._supervisor
        return None if supervisor is None else supervisor.report_cutoff(dispatch_id)

    def _live_token_digests(self) -> list[str]:
        """The capability registry's credential guard's hook (R2 section 6.6): the exec and
        exec control token digests of the live dispatches, as ``open_tools`` recorded them,
        and from R3 those of each open interactive process's dispatch (``open_process``).
        Raises :class:`ReportStoreError` when the record cannot be read, so the report
        waiting for them is refused whole (``503``)."""
        registry = self._registry
        if registry is None:
            return []
        try:
            rows = registry.dispatches(states=LIVE_STATES)
            rows += registry.process_dispatches(states=(PROCESS_OPEN,))
        except ExecutorStoreError as exc:
            raise ReportStoreError(str(exc)) from None
        return [
            digest for row in rows for digest in (row.exec_token_sha256, row.control_token_sha256)
        ]

    def _lose_processes(self, credentials_closed: list[str]) -> None:
        """At start, once the supervisor runs (R3 section 6.2): every interactive process's
        dispatch an earlier executor process left open is ``lost``, its row and the record
        ``process_lost`` written together. Its worker credential died with that process:
        :meth:`CapabilityRegistry.startup_processes` closed it just before
        (*credentials_closed* names those), unless that process stopped before writing it or
        after closing it. Its exec token serves no command from now on, as R1a refuses an
        earlier incarnation's dispatch."""
        registry = self._require_registry()
        closed = set(credentials_closed)
        now = utc_now()
        for row in registry.process_dispatches(states=(PROCESS_OPEN,)):
            with registry.transaction():
                registry.set_process_state(row, PROCESS_LOST, now, lost_cause="executor_restarted")
                self._append(
                    "process_lost",
                    dispatch_id=row.dispatch_id,
                    detail={
                        "cause": "executor_restarted",
                        "credential_closed": row.dispatch_id in closed,
                    },
                )

    # --- /x1/hello and lease ---------------------------------------------------------------------

    def hello_document(self) -> dict[str, Any]:
        registry = self._require_registry()
        supervisor = self._require_supervisor()
        config = self.config
        open_ok = (self._profile.holds or config.test_profile) and self._cgroup_problem is None
        return {
            "boot_ns": self._boot(),
            "service": EXECUTOR_SERVICE,
            "instance_id": registry.instance_id,
            "epoch": self.epoch,
            "started_at": format_time(self.started_at or utc_now()),
            "project_root": str(config.workdir),
            "versions": {"executor": RELEASE},
            "test_profile": config.test_profile,
            "profile": self._profile.to_dict(),
            "users": {"exec_user": config.exec_user, "tool_user": config.tool_user},
            "cgroup": {
                "path": None if config.cgroup is None else str(config.cgroup),
                "problem": self._cgroup_problem,
                "kernel": self._trees is not None and self._trees.kernel,
            },
            "subreaper": self._subreaper,
            "shell": self._shell,
            "lease": self._lease,
            "time_bound": self._time_summary(),
            "tools": {
                "available": open_ok and not supervisor.foreign_running,
                "dispatches": supervisor.live_ids(),
            },
            "claude_processes": supervisor.claude_processes(),
            "last_command_sequence": registry.last_sequence(),
            "last_record_sequence": registry.last_record_sequence(),
            "store": registry.condition(),
        }

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """The host's lease: refused if it names an earlier epoch of this executor (fenced)."""
        if document.get("receiver_epoch") != self.epoch:
            raise ExecutorRefusalError(
                409,
                ErrorCode.EPOCH_SUPERSEDED,
                "The lease names another epoch of the executor; send hello again.",
            )
        authorization_epoch = document.get("authorization_epoch")
        host_instance = document.get("host_instance_id")
        if not is_epoch(authorization_epoch) or not is_uuid(host_instance):
            raise ExecutorRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A lease needs authorization_epoch and host_instance_id.",
            )
        stamp = _stamp(document.get("clock"))
        registry = self._require_registry()
        with self._guard:
            self._observe(stamp)
            previous = self._lease
            if previous is None or previous["authorization_epoch"] != authorization_epoch:
                # Recorded before it is held: a lease whose epoch the record cannot show is
                # refused (storage_unavailable), the earlier one kept.
                self._append(
                    "host_epoch",
                    detail={
                        "authorization_epoch": authorization_epoch,
                        "host_instance_id": host_instance,
                        "previous": None if previous is None else previous["authorization_epoch"],
                    },
                )
            self._lease = {
                "authorization_epoch": authorization_epoch,
                "host_instance_id": host_instance,
                "at": format_time(utc_now()),
            }
        return {
            "boot_ns": self._boot(),
            "epoch": self.epoch,
            "accepted": True,
            "time_bound": self._time_summary(),
            # Section 8.6, disk pressure: whether the record can be written, probed.
            "store": registry.probe(),
        }

    # --- /x1/commands ----------------------------------------------------------------------------

    def command(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """Apply one command once; every copy is answered from its record.

        Commands are applied one at a time; each one's effect (a dispatch's record, its tree)
        is written by the supervisor before its receipt is recorded and answered. A copy of a
        command with other content is answered from the record, and the conflict recorded. The
        record keeps a reply's digest and size, never its body (R2 section 6.6). Every answer
        also carries the outbox's free capacity after the command (``outbox_free``, R2 section
        7.2)."""
        try:
            command = ExecutorCommand.from_dict(document)
            envelope = command.to_dict()
            canonical_json(envelope)
            recorded = command.recorded()
        except ValueError as exc:
            raise ExecutorRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"The command is invalid: {exc}."
            ) from None
        registry = self._require_registry()
        with self._guard:
            self._observe(command.clock)
            existing = registry.command(command.command_id)
            if existing is not None:
                if _content(existing.envelope) != _content(recorded):
                    self.log.warning(
                        "command %s was received again with other content; its record answers",
                        command.command_id,
                    )
                    self._append(
                        "command_conflict",
                        detail={"command_id": command.command_id, "kind": command.kind.value},
                    )
                return {
                    "boot_ns": self._boot(),
                    "receipt": existing.receipt,
                    "outbox_free": self._outbox_free(),
                }
            if command.epoch != self.epoch:
                receipt = _receipt(
                    command,
                    ReceiptState.NOT_APPLIED,
                    "epoch_superseded",
                    {"executor_epoch": self.epoch},
                )
            else:
                receipt = self._apply(command)
            with registry.transaction():
                registry.insert_command(recorded, receipt.to_dict(), utc_now())
                self._append(
                    "command",
                    detail={
                        "command_id": command.command_id,
                        "sequence": command.sequence,
                        "kind": command.kind.value,
                        "state": receipt.state.value,
                        "reason": receipt.reason,
                    },
                )
            free = self._outbox_free()
        return {"boot_ns": self._boot(), "receipt": receipt.to_dict(), "outbox_free": free}

    def _apply(self, command: ExecutorCommand) -> CommandReceipt:
        supervisor = self._require_supervisor()
        kind = command.kind
        if kind is ExecutorCommandKind.OPEN_TOOLS:
            if self._names_process(command.payload):
                # R3: the id is an interactive process's dispatch, which the supervisor
                # never reads; it would meet the record's key.
                return _receipt(
                    command,
                    ReceiptState.REFUSED,
                    "dispatch_conflict",
                    {"dispatch_id": command.payload["dispatch_id"]},
                )
            state, reason, detail = supervisor.open_tools(command.command_id, command.payload)
        elif kind is ExecutorCommandKind.FREEZE_TOOLS:
            state, reason, detail = supervisor.freeze_tools(command.payload)
        elif kind is ExecutorCommandKind.TERMINATE_TOOLS:
            state, reason, detail = supervisor.terminate_tools(command.payload)
        elif kind is ExecutorCommandKind.CLOSE_TOOLS:
            state, reason, detail = supervisor.close_tools(command.payload)
        elif kind in (ExecutorCommandKind.DEADLINE_PREPARE, ExecutorCommandKind.DEADLINE_COMMIT):
            state, reason, detail = supervisor.extension_command(kind.value, command.payload)
        elif kind is ExecutorCommandKind.DELIVER_REPLY:
            return self._deliver_reply(command)
        elif kind in (
            ExecutorCommandKind.RESERVE_CAPACITY,
            ExecutorCommandKind.CANCEL_RESERVATION,
        ):
            return self._reservation_command(command)
        elif kind is ExecutorCommandKind.OPEN_PROCESS:
            return self._open_process(command)
        elif kind is ExecutorCommandKind.CLOSE_PROCESS:
            return self._close_process(command)
        else:  # pragma: no cover - every kind is handled
            return _receipt(command, ReceiptState.REFUSED, "not_implemented", {"kind": kind.value})
        return _receipt(command, ReceiptState(state), reason, detail)

    def _deliver_reply(self, command: ExecutorCommand) -> CommandReceipt:
        """``deliver_reply`` (R2 sections 6.2, 7.2): judged and, while its task's window is
        open, stored by the capability registry (:meth:`CapabilityRegistry.deliver`). A record
        that fails, or a window whose cutoff cannot be judged now (the time bound gone but not
        yet lost: ``503 time_bound_unavailable``), refuses the command whole: nothing was
        applied and nothing is recorded, so the host may send the same command again."""
        try:
            reply = DeliverReply.from_dict(command.payload)
        except ValueError as exc:
            return _receipt(command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)})
        try:
            delivery = self.reports.deliver(command.command_id, reply)
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the reply could not be stored ({exc})") from exc
        except TimeBoundUnavailableError as exc:
            raise ExecutorRefusalError(
                503,
                ErrorCode.TIME_BOUND_UNAVAILABLE,
                "The executor has no time bound now, so the task's reporting window cannot be "
                "judged; nothing was applied, and the same command may be sent again.",
            ) from exc
        reason = None if delivery.reason is None else delivery.reason.value
        return _receipt(command, delivery.state, reason, delivery.detail)

    def _reservation_command(self, command: ExecutorCommand) -> CommandReceipt:
        """``reserve_capacity`` and ``cancel_reservation`` (R2 sections 6.6, 7.2): judged and
        stored by the capability registry (:meth:`CapabilityRegistry.reserve`,
        :meth:`CapabilityRegistry.cancel_reservation`) before the answer. A record that fails
        refuses the command whole: nothing was stored and nothing is recorded, so the host may
        send the same command again."""
        try:
            reservation = CapacityReservation.from_dict(command.payload)
        except ValueError as exc:
            return _receipt(command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)})
        try:
            if command.kind is ExecutorCommandKind.RESERVE_CAPACITY:
                outcome = self.reports.reserve(command.command_id, reservation)
            else:
                outcome = self.reports.cancel_reservation(command.command_id, reservation)
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the reservation could not be stored ({exc})") from exc
        reason = None if outcome.reason is None else outcome.reason.value
        return _receipt(command, outcome.state, reason, outcome.detail)

    def _names_process(self, payload: Mapping[str, Any]) -> bool:
        """Whether *payload*'s ``dispatch_id`` names an interactive process's dispatch (R3
        section 6.2), which the supervisor never sees: its accessors return task dispatches
        only."""
        dispatch_id = payload.get("dispatch_id")
        if not isinstance(dispatch_id, str):
            return False
        return self._require_registry().process_dispatch(dispatch_id) is not None

    def _open_process(self, command: ExecutorCommand) -> CommandReceipt:
        """``open_process`` (R3 section 6.2): the one dispatch of an interactive Claude Code
        process, which serves all its turns under the exec token and exec control token whose
        digests it names; idempotent by its dispatch id too. Before anything is written:

        - a dispatch by that id with other fields, or a task's: ``dispatch_conflict``;
        - the same fields for one closed or lost: ``dispatch_lost``, with its record;
        - the same fields for one open: ``applied``, with its record, its worker credential
          issued if a failed write left it missing;
        - a digest that another dispatch holds: ``token_reused``.

        Otherwise its row (``open``) and the record ``process_opened`` are written together,
        then the capability registry issues its worker credential, the digest stored before
        the receipt (:meth:`CapabilityRegistry.issue_process`). A credential that cannot be
        stored refuses the command whole (``503 storage_unavailable``, no receipt), so the
        host sends it again and the copy issues it; should the executor stop first, its next
        start finds the dispatch open and marks it lost."""
        try:
            opened = OpenProcess.from_dict(command.payload)
        except ValueError as exc:
            return _receipt(command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)})
        registry = self._require_registry()
        dispatch_id = opened.dispatch_id
        row = registry.process_dispatch(dispatch_id)
        if row is None:
            if registry.dispatch(dispatch_id) is not None:
                return _receipt(
                    command,
                    ReceiptState.REFUSED,
                    ProcessRefusal.DISPATCH_CONFLICT.value,
                    {"dispatch_id": dispatch_id},
                )
            if registry.token_in_use(opened.exec_token_sha256, opened.control_token_sha256):
                return _receipt(command, ReceiptState.REFUSED, ProcessRefusal.TOKEN_REUSED.value)
            with registry.transaction():
                registry.insert_process_dispatch(
                    opened, command_id=command.command_id, at=utc_now()
                )
                self._append(
                    "process_opened",
                    dispatch_id=dispatch_id,
                    detail={"session_id": opened.session_id},
                )
        elif process_fields(row) != opened:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ProcessRefusal.DISPATCH_CONFLICT.value,
                {"dispatch_id": dispatch_id},
            )
        elif row.state != PROCESS_OPEN:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ProcessRefusal.DISPATCH_LOST.value,
                process_record(row).to_dict(),
            )
        self._issue_process(dispatch_id)
        return _receipt(command, ReceiptState.APPLIED, None, self._process_record(dispatch_id))

    def _issue_process(self, dispatch_id: str) -> None:
        """The open process dispatch's worker credential, issued once
        (:meth:`CapabilityRegistry.issue_process`); a write that fails refuses the command
        whole."""
        try:
            held = self.reports.issue_process(dispatch_id)
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the process credential could not be stored ({exc})") from exc
        if not held:
            # A close_process whose row write failed closed it; its copy closes the row.
            self.log.warning(
                "process dispatch %s is open, but its worker credential is closed", dispatch_id
            )

    def _close_process(self, command: ExecutorCommand) -> CommandReceipt:
        """``close_process`` (R3 section 6.2): the interactive process's dispatch closed, its
        worker credential first (:meth:`CapabilityRegistry.close_process`), then its row and
        the record ``process_closed`` together; ``applied`` with its record, for a dispatch
        closed already too, and a lost one is closed as well. No interactive process's
        dispatch by that id (none, or a task's): ``dispatch_unknown``. A write that fails
        refuses the command whole (``503 storage_unavailable``, no receipt), so the host sends
        it again; should the executor stop between the two writes, its next start marks the
        dispatch lost and the copy closes it."""
        try:
            require_exact_keys(command.payload, frozenset({"dispatch_id"}), "close_process")
            dispatch_id = read_uuid(command.payload, "dispatch_id", "close_process")
        except ValueError as exc:
            return _receipt(command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)})
        registry = self._require_registry()
        row = registry.process_dispatch(dispatch_id)
        if row is None:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ProcessRefusal.DISPATCH_UNKNOWN.value,
                {"dispatch_id": dispatch_id},
            )
        if row.state != PROCESS_CLOSED:
            try:
                credential_closed = self.reports.close_process(dispatch_id)
            except ReportStoreError as exc:
                raise ExecutorStoreError(
                    f"the process credential could not be closed ({exc})"
                ) from exc
            with registry.transaction():
                registry.set_process_state(
                    row, PROCESS_CLOSED, utc_now(), closed_by=command.command_id
                )
                self._append(
                    "process_closed",
                    dispatch_id=dispatch_id,
                    detail={
                        "previous_state": PROCESS_STATES[row.state].value,
                        "credential_closed": credential_closed,
                    },
                )
        return _receipt(command, ReceiptState.APPLIED, None, self._process_record(dispatch_id))

    def _process_record(self, dispatch_id: str) -> dict[str, Any]:
        """The executor's record of a process dispatch as stored: a process command's receipt
        detail."""
        row = self._require_registry().process_dispatch(dispatch_id)
        if row is None:  # pragma: no cover - a process dispatch's row is never removed
            raise ExecutorStoreError(f"the process dispatch {dispatch_id} has no row")
        return process_record(row).to_dict()

    def _outbox_free(self) -> int | None:
        """The outbox's free capacity now, for a command's answer (R2 section 7.2); ``None``,
        logged, when the record cannot be read, so the answer still goes out."""
        try:
            return self.reports.outbox_free()
        except ReportStoreError as exc:
            self.log.warning("the outbox's free capacity could not be read (%s)", exc)
            return None

    def reply_receipt(self, reply_id: str) -> dict[str, Any]:
        """``GET /x1/replies/<reply_id>`` (R2 section 7.2): the executor's receipt for a
        reply, never its body; ``404 reply_not_found`` when none is stored."""
        try:
            stored = self.reports.replies.find(reply_id)
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the reply could not be read ({exc})") from exc
        if stored is None:
            raise ExecutorRefusalError(
                404, ErrorCode.REPLY_NOT_FOUND, f"No reply with id {reply_id} is stored."
            )
        return {"boot_ns": self._boot(), "receipt": stored.receipt().to_dict()}

    def reservation_document(self, reservation_id: str) -> dict[str, Any]:
        """``GET /x1/reservations/<reservation_id>`` (R2 sections 6.6, 7.2): the executor's
        record of the reservation, ``null`` when none is stored (a ``404`` would be ambiguous
        with an executor without the route), and the outbox's free capacity."""
        try:
            stored = self.reports.reservations.find(reservation_id)
            free = self.reports.outbox_free()
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the reservation could not be read ({exc})") from exc
        return {
            "boot_ns": self._boot(),
            "reservation": None if stored is None else stored.to_dict(),
            "outbox_free": free,
        }

    def processes_document(self) -> dict[str, Any]:
        """``GET /x1/processes`` (R3 section 6.2): the interactive processes' dispatches not
        closed (:meth:`.monitor_endpoints.ProcessReads.processes_document`)."""
        return ProcessReads(self._require_registry(), boot=self._boot).processes_document()

    def process_document(self, dispatch_id: str) -> dict[str, Any]:
        """``GET /x1/processes/<dispatch_id>`` (R3 section 6.2): the executor's record of
        that interactive process's dispatch, ``null`` when there is none."""
        reads = ProcessReads(self._require_registry(), boot=self._boot)
        return reads.process_document(dispatch_id)

    def command_status(self, command_id: str) -> dict[str, Any]:
        row = self._require_registry().command(command_id)
        if row is None:
            raise ExecutorRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No command with id {command_id} was received."
            )
        return {"boot_ns": self._boot(), "receipt": row.receipt}

    # --- /x1/state -------------------------------------------------------------------------------

    def state_document(
        self,
        *,
        after: int,
        limit: int,
        dispatch_id: str | None,
        dispatches: int,
        events_after: int | None = None,
        events_limit: int = DEFAULT_PAGE_EVENTS,
        wait: int = 0,
    ) -> dict[str, Any]:
        """Each dispatch's tool tree now, and the evidence stream after *after*. With
        *events_after* (R2 section 6.2), also the control events after it, waited for up to
        *wait* seconds; the tool trees are read once the wait ends."""
        events: dict[str, Any] = {}
        if events_after is not None:
            events = self._events(EventClass.CONTROL, events_after, events_limit, wait)
        registry = self._require_registry()
        supervisor = self._require_supervisor()
        records = registry.records(after=after, limit=limit, dispatch_id=dispatch_id)
        return {
            "boot_ns": self._boot(),
            "instance_id": registry.instance_id,
            "epoch": self.epoch,
            "time_bound": self._time_summary(),
            "dispatches": supervisor.documents(dispatch_id, limit=dispatches),
            "records": [record.to_dict() for record in records],
            "last_record_sequence": registry.last_record_sequence(),
            **events,
        }

    def progress_document(self, *, after: int, limit: int, wait: int) -> dict[str, Any]:
        """``/x1/progress``: the milestones after *after* (R2 section 6.2's progress stream),
        waited for up to *wait* seconds."""
        events = self._events(EventClass.PROGRESS, after, limit, wait)
        registry = self._require_registry()
        return {
            "boot_ns": self._boot(),
            "instance_id": registry.instance_id,
            "epoch": self.epoch,
            **events,
        }

    def _events(self, event_class: EventClass, after: int, limit: int, wait: int) -> dict[str, Any]:
        """A page of *event_class*'s events after *after*, the outbox's newest sequence, and
        the one this epoch began at (``epoch_start_seq``): every event this process wrote is
        above it, so the host reads a store restored from a copy on from there (R2 L427).

        The read first marks that class's events up to *after* ingested: the host commits a
        page before it asks for the next. Only the progress share counts what is not
        ingested, so a mark that cannot be written is logged and the page still served. A
        control read then releases the reservations of the streams the cursor has passed (R2
        section 6.6). The wait holds no lock; it returns at the first event after *after*, or
        when it ends (an empty page: the stream's heartbeat). A control read's wait also
        ends once a window's final notice is written after the read began: its release
        needs no new event, so the host, reading again at once, has it released by that read
        rather than by the one after the wait. A cursor beyond the outbox's
        newest sequence was never given by this outbox (it was restored from a copy, or is
        another store's): the read then marks and releases nothing and answers at once."""
        outbox = self._require_outbox()
        # Taken before anything is released: a notice given after it ends the wait.
        notices = outbox.notices() if event_class is EventClass.CONTROL else None
        try:
            if after <= outbox.latest_seq():
                try:
                    outbox.mark_ingested(event_class, after)
                except ReportStoreError as exc:
                    self.log.warning(
                        "the outbox could not mark the %s events up to %d ingested (%s)",
                        event_class.value,
                        after,
                        exc,
                    )
                if event_class is EventClass.CONTROL:
                    self._release_delivered(after)
                if wait > 0:
                    outbox.wait(event_class, after, wait, notices)
            page = outbox.page(event_class, after, limit)
            latest = outbox.latest_seq()
        except ReportStoreError as exc:
            raise ExecutorStoreError(f"the outbox could not be read ({exc})") from exc
        return {
            "events": [event.to_dict() for event in page],
            "latest_executor_seq": latest,
            "epoch_start_seq": self._epoch_start_seq,
        }

    def _release_delivered(self, after: int) -> None:
        """Release the reservations of the streams the host's control cursor *after* has
        passed (R2 section 6.6). A release that cannot be written is logged and the page
        still served; the next read releases them."""
        try:
            self.reports.release_delivered(after)
        except ReportStoreError as exc:
            self.log.warning(
                "the reservations of the streams read up to %d could not be released (%s)",
                after,
                exc,
            )

    def _require_registry(self) -> TaskRegistry:
        if self._registry is None:
            raise ExecutorRefusalError(
                503, ErrorCode.EXECUTOR_UNAVAILABLE, "The executor's store is not open."
            )
        return self._registry

    def _require_outbox(self) -> ReportOutbox:
        if self._outbox is None:
            raise ExecutorRefusalError(
                503, ErrorCode.EXECUTOR_UNAVAILABLE, "The executor's store is not open."
            )
        return self._outbox

    def _require_supervisor(self) -> TaskSupervisor:
        if self._supervisor is None:
            raise ExecutorRefusalError(
                503, ErrorCode.EXECUTOR_UNAVAILABLE, "The executor is not running."
            )
        return self._supervisor


def _receipt(
    command: ExecutorCommand,
    state: ReceiptState,
    reason: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> CommandReceipt:
    return CommandReceipt(command.command_id, command.kind.value, state, reason, dict(detail or {}))


def _stamp(value: object) -> HostClockStamp:
    try:
        return HostClockStamp.from_dict(value)
    except ValueError as exc:
        raise ExecutorRefusalError(
            400, ErrorCode.INVALID_REQUEST, f"The clock stamp is invalid: {exc}."
        ) from None


def shim_text(python: str, release: Path) -> str:
    """The ``orbital-report`` shim: ``#!/bin/sh``, then ``exec <python> -I -c <code> "$@"``,
    where the code puts *release* (the directory ``orbital_core`` is imported from) first on
    ``sys.path`` and runs ``orbital_core.bridges.worker`` as ``__main__``."""
    code = (
        "import runpy, sys; "
        f"sys.path.insert(0, {str(release)!r}); "
        "runpy.run_module('orbital_core.bridges.worker', run_name='__main__', alter_sys=True)"
    )
    return f'#!/bin/sh\nexec {shlex.quote(python)} -I -c {shlex.quote(code)} "$@"\n'


def _current_shim(path: Path) -> str | None:
    """The shim's text if it is a regular file of the executor's user with its mode, else
    ``None`` (it is written again)."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != SHIM_MODE
    ):
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _replace(path: Path, data: bytes, mode: int) -> None:
    """Write *data* to *path* whole, with *mode*: a new file beside it, synced, renamed over
    it."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        temporary.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise


def _check_socket_directory(directory: Path) -> None:
    """Another worker socket path (``ORBITAL_WORKER_SOCKET``): its directory must be the
    executor user's and writable by no one else, so no one else can create or replace the
    socket."""
    try:
        info = directory.stat()
    except OSError as exc:
        raise ExecutorStartError(
            f"the worker socket's directory {directory} cannot be read ({exc.strerror})"
        ) from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ExecutorStartError(
            f"the worker socket's directory {directory} must be a directory of the executor's "
            "user that no one else can write"
        )


def _content(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """A command without its clock stamp, which every exchange renews."""
    return {key: value for key, value in envelope.items() if key != "clock"}


__all__ = ["BridgeServer", "release_dir", "shim_text"]
