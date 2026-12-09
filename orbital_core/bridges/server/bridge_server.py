"""The executor, ``orbital-bridge serve``, on the worker side (plan R1a 5.3, 7.4, 8.2, 8.6; D8,
D17, D18, D25, D29).

R1's bridge server ran Claude Code from its own HTTP routes; the launcher runs Claude Code now,
in the launch sandbox (section 5.7), and the host serves R1's routes (section 7.7). What runs
here is the executor of Claude Code's tool commands, one per worker sandbox user (D8):

- ``/x1/`` for the host's executor link, under the executor key (:mod:`.request_handler`):
  hello, the host's lease, the host's tool commands, their receipts and the executor's state;
- ``/e1/``, the exec service, under each dispatch's own tokens (:mod:`.exec_service`): the
  commands the launcher's exec client sends, and its control operations;
- a watch: the executor's clocks and time bound, each dispatch's deadline and leftover grace,
  and the orphans it inherits as a subreaper.

Every fact the executor states lives in its store (``executor.sqlite3``), written before the
answer that depends on it; its evidence stream is the host's to read (``GET /x1/state``). At
start the executor sweeps what an earlier incarnation left (its dispatch cgroups killed, every
dispatch it had stated ``lost``) before it answers anyone, under a new epoch.
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import shutil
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
from orbital_core.bridges.executor.utils.process_runner import boot_id, set_child_subreaper
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.executor_command import ExecutorCommand, ExecutorCommandKind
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
    utc_now,
)
from orbital_core.bridges.server.errors import ExecutorRefusalError, ExecutorStartError
from orbital_core.bridges.server.exec_service import ExecServer
from orbital_core.bridges.server.request_handler import ExecutorLinkServer
from orbital_core.bridges.server.scope_lock import LockHeldError, ScopeLock
from orbital_core.bridges.server.server_config import ServerConfig
from orbital_core.bridges.server.task_registry import TaskRegistry
from orbital_core.bridges.server.task_supervisor import ClockSample, TaskSupervisor
from orbital_core.bridges.server.tool_tree import ToolTrees
from orbital_core.bridges.server.utils import (
    EXECUTOR_SERVICE,
    RELEASE,
    ProfileReport,
    SharedTimeBound,
    clock_sample,
    profile_report,
)
from orbital_core.bridges.utils import boot_clock_ns, make_non_dumpable

LOG = logging.getLogger("orbital_core.bridges.server")

WATCH_SECONDS = 0.1
SWEEP_TIMEOUT_SECONDS = 5.0
JOIN_SECONDS = 10.0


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
        self._serving: list[ExecutorLinkServer | ExecServer] = []
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._stop_requested = threading.Event()
        self._stop_lock = threading.Lock()
        self._stopped = False
        self._guard = threading.RLock()
        self._time = SharedTimeBound(config.drift_ppm)
        self.epoch = secrets.token_hex(16)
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
        )
        self._supervisor = supervisor
        lost = supervisor.reconcile(swept)
        boot: str | None = None
        with contextlib.suppress(OSError):
            boot = boot_id()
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
        for name, server in (
            ("executor-x1", self._link_server),
            ("executor-e1", self._exec_server),
        ):
            thread = threading.Thread(target=server.serve_forever, name=name, daemon=True)
            self._threads.append(thread)
            self._serving.append(server)
            thread.start()
        watch = threading.Thread(target=self._watch, name="executor-watch", daemon=True)
        self._threads.append(watch)
        watch.start()
        self.log.info(
            "executor serving /x1/ on %s:%s and /e1/ on %s:%s for %s (epoch %s%s)",
            config.bind,
            self._link_server.port,
            config.exec_bind,
            self._exec_server.port,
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
        """Stop serving and release everything (idempotent): new commands are refused first,
        then every live dispatch's tools are ended, then the host's link closes."""
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
        self._stopping.set()
        if self._exec_server is not None and self._exec_server in self._serving:
            self._exec_server.shutdown()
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
        for server in (self._exec_server, self._link_server):
            if server is not None:
                server.server_close()
        self._exec_server = None
        self._link_server = None
        if self._registry is not None:
            self._registry.close()
            self._registry = None
        self._scope.release()
        if self._previous_umask is not None:
            os.umask(self._previous_umask)
            self._previous_umask = None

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

    def _append(self, kind: str, *, detail: Mapping[str, Any] | None = None) -> int:
        return self._require_supervisor().append(kind, detail=detail)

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
        command with other content is answered from the record, and the conflict recorded."""
        try:
            command = ExecutorCommand.from_dict(document)
            envelope = command.to_dict()
            canonical_json(envelope)
        except ValueError as exc:
            raise ExecutorRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"The command is invalid: {exc}."
            ) from None
        registry = self._require_registry()
        with self._guard:
            self._observe(command.clock)
            existing = registry.command(command.command_id)
            if existing is not None:
                if _content(existing.envelope) != _content(envelope):
                    self.log.warning(
                        "command %s was received again with other content; its record answers",
                        command.command_id,
                    )
                    self._append(
                        "command_conflict",
                        detail={"command_id": command.command_id, "kind": command.kind.value},
                    )
                return {"boot_ns": self._boot(), "receipt": existing.receipt}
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
                registry.insert_command(envelope, receipt.to_dict(), utc_now())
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
        return {"boot_ns": self._boot(), "receipt": receipt.to_dict()}

    def _apply(self, command: ExecutorCommand) -> CommandReceipt:
        supervisor = self._require_supervisor()
        kind = command.kind
        if kind is ExecutorCommandKind.OPEN_TOOLS:
            state, reason, detail = supervisor.open_tools(command.command_id, command.payload)
        elif kind is ExecutorCommandKind.FREEZE_TOOLS:
            state, reason, detail = supervisor.freeze_tools(command.payload)
        elif kind is ExecutorCommandKind.TERMINATE_TOOLS:
            state, reason, detail = supervisor.terminate_tools(command.payload)
        elif kind is ExecutorCommandKind.CLOSE_TOOLS:
            state, reason, detail = supervisor.close_tools(command.payload)
        elif kind in (ExecutorCommandKind.DEADLINE_PREPARE, ExecutorCommandKind.DEADLINE_COMMIT):
            state, reason, detail = supervisor.extension_command(kind.value, command.payload)
        else:
            # deliver_reply is R2's (section 7.4).
            return _receipt(command, ReceiptState.REFUSED, "not_implemented", {"kind": kind.value})
        return _receipt(command, ReceiptState(state), reason, detail)

    def command_status(self, command_id: str) -> dict[str, Any]:
        row = self._require_registry().command(command_id)
        if row is None:
            raise ExecutorRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No command with id {command_id} was received."
            )
        return {"boot_ns": self._boot(), "receipt": row.receipt}

    # --- /x1/state -------------------------------------------------------------------------------

    def state_document(
        self, *, after: int, limit: int, dispatch_id: str | None, dispatches: int
    ) -> dict[str, Any]:
        """Each dispatch's tool tree now, and the evidence stream after *after*."""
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
        }

    def _require_registry(self) -> TaskRegistry:
        if self._registry is None:
            raise ExecutorRefusalError(
                503, ErrorCode.EXECUTOR_UNAVAILABLE, "The executor's store is not open."
            )
        return self._registry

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


def _content(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """A command without its clock stamp, which every exchange renews."""
    return {key: value for key, value in envelope.items() if key != "clock"}


__all__ = ["BridgeServer", "release_dir"]
