"""The launcher service, ``orbital-launcher serve`` in the launch sandbox (plan R1a 5.7, 6.4, 6.6,
7.4, 8.2, 8.6; D5, D8, D18, D23, D26, D28, D29, D32).

At start: placement (no protected path under the project root), its state directory (``0711``,
its own: the run user may reach the gate socket and its launch directory by name, nothing
more), its lock (a second launcher on the same state refuses to start, D8), non-dumpable
(D18), its record, a fresh epoch; then the facts it reports: the pinned Claude Code's version,
Landlock's ABI, the managed settings' digests and the qualification records that apply to them
(D32). It writes the user configuration and its MCP file, records the digests it checks before
every launch, kills every dispatch cgroup a previous incarnation left (recording what it found
and closing those dispatches by evidence), and serves ``/l1/`` under the launcher key and the
gate socket for ORBITAL's hooks.

It keeps a time bound of the host's clock from the clock stamp on every lease and command
(D29), using only exchanges made with this incarnation. A measurement that contradicts the
bound (the host's clock stepped beyond ε) replaces it at once. A discontinuity it sees itself
(the wall clock stepping, the boot and monotonic clocks diverging) invalidates the bound: new
work is held at once, and if no fresh exchange restores the bound within the freeze margin m
the process is frozen and ended (``time_bound_lost``). Commands are idempotent by id: a copy is
answered from its record and acts on nothing; a command for an earlier epoch of the launcher is
``not_applied: epoch_superseded``.

``open_dispatch`` records one task's permission. For an activation it first checks your signed
bytes itself, before anything acts on them: the must-understand rules, the signature against
its own copy of your trusted signers, the host's current authorization epoch, and the binding
of the dispatch to what you signed (section 6.4). It refuses a mode without a qualification
record that applies, except under the test profile (D32), a dispatch without a time bound or
past its deadline, and one while another dispatch's process runs (its slot is busy).

``start`` (section 8.2 step 2) carries the prompt's bytes and the dispatch's tokens. They are
checked against the dispatch (digests and size), the launch check runs (section 5.7 step 1),
the session's presence is checked and the time bound consulted; the intent is recorded
(``applying``) before anything acts. The launch itself runs on the main thread, in
:meth:`LauncherService.serve_forever`, so the thread that forks lives as long as the launcher
and the parent-death signal holds. The prompt and the tokens are never stored: the record
keeps their digests. The process's standard input is a pipe the launcher owns; the prompt's
bytes are written only after the ``SessionStart`` gate admitted the target and the launcher's
own evaluation of the release check passed (D5). Its standard output is read for ``init``,
admission (D26) and the final ``result``; R1's success rule settles the outcome, which
``GET /l1/dispatches/<id>`` reports with the response text (the record stream never carries
text). On exit the dispatch's cgroup is killed (the launch side ends with its root), the exec
service is told over the control path, and the delivery is stated from evidence only.

When the time bound reaches the deadline minus m the launcher closes new work, freezes the
process (``frozen 1``), tells the exec service to freeze and end the tools, and kills the
process, recording each point with its bounds [L, U] (``freeze_late`` when the freeze is
certainly after the cutoff). ``freeze``, ``terminate``, ``set_deadline``,
``abort_transition``, ``drain_session`` and ``revoke_drain`` are refused ``not_implemented``
and act on nothing.

``GET /l1/context`` describes what a session would load and its history head. A transcript
ORBITAL did not produce is pinned the first time it is described: that query is its
enrollment, and every later description returns the pinned head (section 6.4).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import queue
import re
import secrets
import stat
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.models.admission_record import AdmissionRecord, AdmissionSource
from orbital_core.bridges.models.decision_context import MANAGED_HOOKS, HistoryHead, HistoryKind
from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.delivery_outcome import DeliveryOutcome
from orbital_core.bridges.models.dispatch_grant import DispatchGrant, LaunchMode
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    HostClockStamp,
    LauncherCommand,
    LauncherCommandKind,
    ReceiptState,
)
from orbital_core.bridges.models.operator_decision import OperatorDecision
from orbital_core.bridges.models.time_bound import (
    KEPT_MEASUREMENTS,
    BoundedInstant,
    ExchangeMeasurement,
    TimeBound,
    from_unix_ns,
    to_unix_ns,
)
from orbital_core.bridges.models.utils import (
    canonical_json,
    format_time,
    is_epoch,
    is_uuid,
    utc_now,
)
from orbital_core.bridges.utils import (
    TOOL_ENVIRONMENT,
    ExclusiveLock,
    boot_clock_ns,
    decode_base64,
    make_non_dumpable,
)
from orbital_core.launcher.admission_tracker import (
    ADMISSION,
    MAX_LINE_BYTES,
    RESPONSE_BEFORE_RELEASE,
    SESSION_MISMATCH,
    AdmissionTracker,
    TrackerEvent,
    classify_result,
    result_summary,
)
from orbital_core.launcher.control_server import ControlServer, LauncherRefusalError
from orbital_core.launcher.exec_client import ControlError, control
from orbital_core.launcher.landlock_rules import LandlockRules, existing, interpreter_paths
from orbital_core.launcher.launch_check import (
    Baseline,
    LaunchCheckError,
    baseline,
    check_claude_args,
    check_launch,
    claude_args_from,
    write_user_configuration,
)
from orbital_core.launcher.launcher_config import LauncherConfig, PlacementError
from orbital_core.launcher.launcher_store import LauncherStore, ObjectRow
from orbital_core.launcher.process_owner import (
    CGROUP_PREFIX,
    Cgroup,
    CgroupError,
    LaunchDirectory,
    Launched,
    LaunchError,
    LaunchPlan,
    ProcessOwner,
    RunUser,
    process_cgroup,
    process_cmdline,
    process_uid,
)
from orbital_core.launcher.session_gate import (
    ALLOW,
    HOOK_SCRIPT,
    POST_TOOL_USE,
    PRE_COMPACT,
    PRE_TOOL_USE,
    SESSION_START,
    USER_PROMPT_SUBMIT,
    DispatchGate,
    GateAnswer,
    GateCall,
    GateServer,
    ReleaseFacts,
    block,
    event_detail,
)
from orbital_core.launcher.utils import (
    LAUNCHER_SERVICE,
    MAX_DECISION_BYTES,
    RELEASE,
    CheckedDecision,
    DecisionCheckError,
    ManagedSettings,
    QualificationBasis,
    QualificationError,
    QualificationRecord,
    check_signed_decision,
    claude_version,
    landlock_abi,
    load_qualification,
    read_managed_settings,
    release_copy_dir,
    transcript_head,
    transcript_path,
)

LOG = logging.getLogger(__name__)

KIND_DISPATCH = "dispatch"
KIND_TRANSITION = "transition"
KIND_EXTENSION = "extension"
KIND_SESSION = "session"
NOT_RECEIVED = "not_received"
MAX_DISPATCH_RECORDS = 500
HASH_CHUNK = 1024 * 1024

# A dispatch's states in the launcher's record.
STATE_OPEN = "open"
STATE_STARTING = "starting"
STATE_STARTED = "started"
STATE_ENDED = "ended"
STATE_CLOSED = "closed"
LIVE_STATES = (STATE_STARTING, STATE_STARTED)
# The records a lost dispatch's delivery is stated from (section 8.6).
EVIDENCE_KINDS = (
    "process_started",
    "prompt_written",
    "prompt_released",
    "response_before_release",
    "admission",
)

# What happened to the prompt's bytes (D5).
PROMPT_HELD = "held"
PROMPT_WITHHELD = "withheld"
PROMPT_WRITING = "writing"
PROMPT_WRITTEN = "written"
PROMPT_FAILED = "write_failed"
HANDED_OVER = (PROMPT_WRITING, PROMPT_WRITTEN, PROMPT_FAILED)

START_KEYS = frozenset({"dispatch_id", "prompt", "exec_token", "control_token"})
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")
LAUNCH_ARGS = (
    "-p",
    "--output-format",
    "stream-json",
    "--verbose",
    "--include-partial-messages",
    "--setting-sources",
    "user",
    "--strict-mcp-config",
    "--mcp-config",
)
MCP_CONFIGURATION: dict[str, Any] = {"mcpServers": {}}
# Variables of the launcher's own environment a launch keeps: the sandbox's proxy and its
# certificate authority (how the launch sandbox reaches Anthropic's hosts with your login's
# injection), never a credential or an endpoint of Claude Code's.
PASSED_VARIABLES = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
    }
)
SYSTEM_READ = (
    Path("/usr"),
    Path("/lib"),
    Path("/lib64"),
    Path("/bin"),
    Path("/etc"),
    Path("/proc"),
    Path("/sys"),
    Path("/dev/urandom"),
    Path("/dev/random"),
    Path("/dev/null"),
)
CGROUP_ROOT = Path("/sys/fs/cgroup")

START_WAIT_SECONDS = 40.0
WATCH_SECONDS = 0.1
# The watch acts this far ahead of U, two of its rounds: it closes and requests the freeze at
# the latest when U reaches the cutoff minus m, however its rounds fall (section 6.6).
WATCH_AHEAD_NS = 2 * int(WATCH_SECONDS * 1_000_000_000)
FREEZE_TIMEOUT_SECONDS = 2.0
KILL_TIMEOUT_SECONDS = 5.0
READER_JOIN_SECONDS = 5.0
LINK_FALLBACK_SECONDS = 10.0
SESSION_START_SECONDS = 60.0
STDERR_TAIL_BYTES = 4096
DISCONTINUITY_NS = 25_000_000
NO_SESSION_PATTERN = re.compile(r"No conversation found", re.IGNORECASE)

_Effect = Callable[[], None]
ClockSample = Callable[[], tuple[int, int, int]]


class LauncherStartError(Exception):
    """The launcher cannot start (placement, state, or its listener)."""


class _EpochSupersededError(Exception):
    """Signed bytes of an authorization epoch other than the host's current one."""


def clock_sample() -> tuple[int, int, int]:
    """The wall, monotonic and boot clocks, read together (nanoseconds)."""
    return (
        time.clock_gettime_ns(time.CLOCK_REALTIME),
        time.clock_gettime_ns(time.CLOCK_MONOTONIC),
        time.clock_gettime_ns(time.CLOCK_BOOTTIME),
    )


class SharedTimeBound:
    """The launcher's time bound as its threads share it (section 6.6): every read and change
    holds one lock. A measurement the kept ones contradict (beyond what ε and the drift allow)
    is judged by the host's own order: a newer one means the host's clock moved, and replaces
    the bound; an older one is stale, from before the move, and is dropped."""

    def __init__(self, drift_ppm: int) -> None:
        self._bound = TimeBound(drift_ppm=drift_ppm)
        self._kept: deque[ExchangeMeasurement] = deque(maxlen=KEPT_MEASUREMENTS)
        self._fresh_from_ns = 0
        self._lock = threading.Lock()

    @property
    def drift_ppm(self) -> int:
        return self._bound.drift_ppm

    def observe(self, measurement: ExchangeMeasurement) -> tuple[bool, str | None, int]:
        """Keep *measurement* if it is valid and not stale; returns whether it was kept, and
        the contradiction it showed (``time_basis_stepped`` forward, ``time_basis_diverged``
        backward, ``time_measurement_stale``) with its size in nanoseconds. A measurement made
        before the last discontinuity (:meth:`invalidate`) is never kept: only a fresh
        exchange restores the bound."""
        with self._lock:
            if not measurement.is_valid or measurement.boot_ns < self._fresh_from_ns:
                return False, None, 0
            drift = self._bound.drift_ppm
            cause: str | None = None
            size = 0
            for kept in self._kept:
                at = max(measurement.boot_ns, kept.boot_ns)
                ahead = measurement.lower_ns(at, drift) - kept.upper_ns(at, drift)
                behind = kept.lower_ns(at, drift) - measurement.upper_ns(at, drift)
                if ahead <= 0 and behind <= 0:
                    continue
                if measurement.host_sent_ns <= kept.host_sent_ns:
                    return False, "time_measurement_stale", max(ahead, behind)
                if ahead > 0:
                    cause = "time_basis_stepped"
                elif cause is None:
                    cause = "time_basis_diverged"
                size = max(size, ahead, behind)
            if cause is not None:
                self._kept.clear()
                self._bound.invalidate()
            self._kept.append(measurement)
            self._bound.add(measurement)
            return True, cause, size

    def add(self, measurement: ExchangeMeasurement) -> bool:
        return self.observe(measurement)[0]

    def invalidate(self, boot_ns: int | None = None) -> None:
        """Drop the bound. With *boot_ns*, a discontinuity seen at that boot time (a wall-clock
        step, the boot and monotonic clocks diverging): measurements made before it no longer
        count, since the boot clock may not have counted what the step shows (section 6.6)."""
        with self._lock:
            self._kept.clear()
            self._bound.invalidate()
            if boot_ns is not None:
                self._fresh_from_ns = max(self._fresh_from_ns, boot_ns)

    def available(self, boot_now_ns: int) -> bool:
        with self._lock:
            return self._bound.available(boot_now_ns)

    def upper_ns(self, boot_now_ns: int) -> int | None:
        with self._lock:
            return self._bound.upper_ns(boot_now_ns)

    def lower_ns(self, boot_now_ns: int) -> int | None:
        with self._lock:
            return self._bound.lower_ns(boot_now_ns)

    def instant(self, boot_now_ns: int) -> BoundedInstant | None:
        with self._lock:
            return self._bound.instant(boot_now_ns)

    def reached(self, deadline_ns: int, boot_now_ns: int, margin_ns: int) -> bool | None:
        with self._lock:
            return self._bound.reached(deadline_ns, boot_now_ns, margin_ns)

    def seconds_left(self, deadline_ns: int, boot_now_ns: int, margin_ns: int) -> float | None:
        with self._lock:
            return self._bound.seconds_left(deadline_ns, boot_now_ns, margin_ns)


class DispatchRun:
    """One dispatch's process as the launcher supervises it. It lives in memory only: the
    record and the dispatch's document are what survive a restart."""

    def __init__(
        self,
        grant: DispatchGrant,
        *,
        command_id: str,
        prompt: bytes,
        exec_token: str,
        control_token: str,
        basis: str | None,
        run_uid: int,
    ) -> None:
        self.grant = grant
        self.command_id = command_id
        self.prompt: bytes | None = prompt
        self.exec_token = exec_token
        self.control_token = control_token
        self.basis = basis
        self.lock = threading.RLock()
        self.gate = DispatchGate(grant, run_uid)
        self.tracker = AdmissionTracker(grant.session_id)
        self.launch_done = threading.Event()
        self.ended = threading.Event()
        self.launched: Launched | None = None
        self.cgroup: Cgroup | None = None
        self.cgroup_rel: str | None = None
        self.directory: LaunchDirectory | None = None
        self.root_cmdline: tuple[str, ...] | None = None
        self.script_binary = False
        self.started_monotonic: float | None = None
        self.link_retired = False
        self.session_started = False
        self.prompt_state = PROMPT_HELD
        self.frozen: str | None = None
        self.failure: tuple[ErrorCode, str] | None = None
        self.deadline_action = False
        self.step_cause: str | None = None
        self.lost_since: float | None = None
        self.stderr_tail: deque[bytes] = deque()
        self.stderr_size = 0
        self.exit_code: int | None = None
        self.readers: list[threading.Thread] = []
        self.checked: dict[int, tuple[str, ...]] = {}
        self.early_response = False
        self.finishing = False

    @property
    def dispatch_id(self) -> str:
        return self.grant.dispatch_id

    @property
    def live(self) -> bool:
        return not self.ended.is_set()

    def fail(self, code: ErrorCode, message: str) -> None:
        """Keep the first decisive failure (the caller holds the lock)."""
        if self.failure is None:
            self.failure = (code, message)

    def stderr_text(self) -> str:
        text = b"".join(self.stderr_tail).decode("utf-8", errors="replace").strip()
        return text if len(text) <= 1000 else "... " + text[-1000:]


class LauncherService:
    """One launcher for one launch sandbox (D8)."""

    def __init__(
        self,
        config: LauncherConfig,
        *,
        log: logging.Logger | None = None,
        boot_clock: Callable[[], int] = boot_clock_ns,
        environ: Mapping[str, str] | None = None,
        claude_args: Sequence[str] | None = None,
        clock: ClockSample | None = clock_sample,
        umask: int | None = 0o077,
        require_main_thread: bool = True,
        session_start_seconds: float = SESSION_START_SECONDS,
    ) -> None:
        self.config = config
        self.log = log or LOG
        self._boot_clock = boot_clock
        self._environ = dict(os.environ if environ is None else environ)
        self._claude_args_given = None if claude_args is None else tuple(claude_args)
        self._claude_args: tuple[str, ...] = ()
        self._clock = clock
        self._umask = umask
        self._previous_umask: int | None = None
        self._require_main_thread = require_main_thread
        self._session_start_seconds = session_start_seconds
        self._lock = ExclusiveLock(config.lock_path, "launcher")
        self._store: LauncherStore | None = None
        self._server: ControlServer | None = None
        self._gate_server: GateServer | None = None
        self._owner: ProcessOwner | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self._guard = threading.RLock()
        self._rows = threading.Lock()
        self._runs_lock = threading.Lock()
        self._runs: dict[str, DispatchRun] = {}
        self._launches: queue.Queue[DispatchRun] = queue.Queue()
        self._loop_running = threading.Event()
        self._loop_stopped = threading.Event()
        self._tasks_lock = threading.Lock()
        self._tasks: set[threading.Thread] = set()
        self._time = SharedTimeBound(config.drift_ppm)
        self._last_sample: tuple[int, int, int] | None = None
        self.epoch = secrets.token_hex(16)
        self.started_at: datetime | None = None
        self._started_boot_ns = 0
        self._claude_code: str | None = None
        self._landlock_abi: int | None = None
        self._lease: dict[str, Any] | None = None
        self._baseline: Baseline | None = None
        self._run_user: RunUser | None = None
        self._cgroup_problem: str | None = None

    # --- life cycle ------------------------------------------------------------------------

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("the launcher is not serving")
        return self._server.port

    @property
    def store(self) -> LauncherStore:
        return self._require_store()

    @property
    def time_bound(self) -> SharedTimeBound:
        return self._time

    def start(self) -> None:
        """Start everything in order; raises on the first failure, leaving nothing running."""
        try:
            self._start()
        except BaseException:
            self._close()
            raise

    def _start(self) -> None:
        config = self.config
        try:
            config.check_placement()
        except PlacementError as exc:
            raise LauncherStartError(str(exc)) from None
        try:
            self._claude_args = (
                self._claude_args_given
                if self._claude_args_given is not None
                else claude_args_from(self._environ)
            )
            check_claude_args(self._claude_args)
        except (ValueError, LaunchCheckError) as exc:
            raise LauncherStartError(f"claude_args: {exc}") from None
        if self._umask is not None:
            self._previous_umask = os.umask(self._umask)
        state = config.state_dir
        state.mkdir(mode=0o711, parents=True, exist_ok=True)
        if state.stat().st_uid != os.geteuid():
            raise LauncherStartError(f"{state} belongs to another user")
        state.chmod(0o711)
        self._lock.acquire()
        if not make_non_dumpable():
            self.log.warning("the launcher could not make itself non-dumpable (D18)")
        config.runtime_dir.mkdir(mode=0o711, exist_ok=True)
        config.runtime_dir.chmod(0o711)
        self._store = LauncherStore.open(config.store_path, release=RELEASE)
        self.started_at = utc_now()
        self._started_boot_ns = self._boot_clock()
        self._claude_code = claude_version(config.claude_bin, self._probe_environment())
        if self._claude_code is None:
            self.log.warning("the pinned Claude Code at %s reports no version", config.claude_bin)
        self._landlock_abi = landlock_abi()
        settings, settings_error = self._settings()
        records, qualification_error = self._qualification(settings)
        _write_file(config.mcp_config_path, canonical_json(MCP_CONFIGURATION) + b"\n", 0o644)
        user_error = self._write_user_configuration()
        self._owner = ProcessOwner(
            cgroup_parent=config.cgroup,
            launches_dir=config.launches_dir,
            release_dir=release_copy_dir(),
            python=sys.executable,
            launcher_instance=self._require_store().instance_id,
            log=self.log,
        )
        self._cgroup_problem = self._owner.cgroup_problem()
        swept = self._owner.sweep(KILL_TIMEOUT_SECONDS) if self._cgroup_problem is None else []
        lost = self._reconcile_previous(swept)
        self._append(
            "launcher_started",
            detail={
                "claude_code": self._claude_code,
                "landlock_abi": self._landlock_abi,
                "managed_settings_sha256": None if settings is None else settings.sha256,
                "managed_settings_error": settings_error,
                "qualified_modes": sorted({r.mode.value for r in records if r.qualified}),
                "qualification_error": qualification_error,
                "test_profile": config.test_profile,
                "claude_args": len(self._claude_args),
                "cgroup_problem": self._cgroup_problem,
                "user_configuration_error": user_error,
                "baseline": None if self._baseline is None else self._baseline.to_dict(),
            },
        )
        if swept or lost:
            self._append("leftovers_swept", detail={"cgroups": swept, "dispatches": lost})
        self._server = ControlServer(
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
        self._gate_server = GateServer(config.gate_socket_path, self._gate_call, log=self.log)
        self._gate_server.start()
        serve = threading.Thread(target=self._server.serve_forever, name="launcher-l1", daemon=True)
        watch = threading.Thread(target=self._watch, name="launcher-watch", daemon=True)
        self._threads = [serve, watch]
        serve.start()
        watch.start()
        self.log.info(
            "launcher serving /l1/ on %s:%s for %s (epoch %s%s)",
            config.bind,
            self._server.port,
            config.project_root,
            self.epoch,
            ", test profile" if config.test_profile else "",
        )

    def _write_user_configuration(self) -> str | None:
        """Write the run user's configuration and record the launch check's baseline."""
        try:
            home = self.config.run_user_home()
            written = write_user_configuration(home)
        except (OSError, ValueError) as exc:
            self.log.warning("the user configuration could not be written: %s", exc)
            self._baseline = None
            return str(exc)
        self._baseline = baseline(self.config, written)
        try:
            self._run_user = RunUser.lookup(self.config.run_user, home)
        except ValueError as exc:
            return str(exc)
        return None

    def serve_forever(self) -> None:
        """Run the launch loop on the calling thread (the main thread under
        ``orbital-launcher serve``) until :meth:`stop`: every launch forks from here."""
        self._loop_stopped.clear()
        self._loop_running.set()
        try:
            while not self._stopping.is_set():
                try:
                    run = self._launches.get(timeout=0.2)
                except queue.Empty:
                    continue
                self._launch_run(run)
        finally:
            self._loop_running.clear()
            self._drain_launches()
            self._loop_stopped.set()

    def _drain_launches(self) -> None:
        """Refuse every launch still queued: the launcher is stopping."""
        while True:
            try:
                run = self._launches.get_nowait()
            except queue.Empty:
                return
            self._launch_failed(run, LaunchError("helper", "the launcher is stopping"))

    def stop(self) -> None:
        """Stop serving and release everything (idempotent). No process outlives it: every
        dispatch cgroup is killed first."""
        self._stopping.set()
        if self._server is not None:
            self._server.shutdown()
        if self._loop_running.is_set():
            self._loop_stopped.wait(START_WAIT_SECONDS)
        self._drain_launches()
        for run in self._live_runs():
            with run.lock:
                run.gate.close("launcher_stopping")
                run.fail(ErrorCode.EXECUTION_INTERRUPTED, "The launcher stopped while it ran.")
            if run.launched is None:
                # The launch never completed: nothing was written to the process, and its
                # cgroup (if any) is killed with the refusal.
                self._launch_failed(run, LaunchError("helper", "the launcher stopped first"))
            else:
                self._kill(run, "launcher_stopping")
        for run in self._live_runs():
            run.ended.wait(KILL_TIMEOUT_SECONDS + READER_JOIN_SECONDS)
        self._join_tasks(KILL_TIMEOUT_SECONDS)
        if self._gate_server is not None:
            self._gate_server.close()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=10)
        self._threads = []
        self._close()

    def _close(self) -> None:
        self._stopping.set()
        if self._gate_server is not None:
            self._gate_server.close()
            self._gate_server = None
        if self._server is not None:
            self._server.server_close()
            self._server = None
        if self._store is not None:
            self._store.close()
            self._store = None
        self._lock.release()
        if self._previous_umask is not None:
            os.umask(self._previous_umask)
            self._previous_umask = None

    # --- facts -----------------------------------------------------------------------------

    def _probe_environment(self) -> dict[str, str]:
        """An explicit environment for ``claude --version`` (D18): no ORBITAL variable, no
        credential, updates disabled, its home the launcher's runtime directory."""
        return {
            **TOOL_ENVIRONMENT,
            "HOME": str(self.config.runtime_dir),
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_UPDATES": "1",
        }

    def _settings(self) -> tuple[ManagedSettings | None, str | None]:
        try:
            return read_managed_settings(self.config.managed_settings_path), None
        except ValueError as exc:
            return None, str(exc)

    def _qualification(
        self, settings: ManagedSettings | None
    ) -> tuple[list[QualificationRecord], str | None]:
        """The records that apply to the running version and hook settings (D32)."""
        try:
            records = load_qualification(self.config.qualification_file)
        except QualificationError as exc:
            return [], str(exc)
        hooks = None if settings is None else settings.hook_settings_sha256
        return [r for r in records if r.void_reason(self._claude_code, hooks) is None], None

    def _basis(self, mode: LaunchMode) -> str | None:
        """The qualification basis that applies to *mode* (``gate`` before ``barrier``)."""
        settings, _ = self._settings()
        records, _ = self._qualification(settings)
        bases = {r.basis for r in records if r.mode is mode and r.qualified}
        if QualificationBasis.GATE in bases:
            return QualificationBasis.GATE.value
        if QualificationBasis.BARRIER in bases:
            return QualificationBasis.BARRIER.value
        return None

    def _boot(self) -> int:
        return self._boot_clock()

    def _host_now(self) -> datetime:
        """The latest the host's clock can read now, by the time bound; the launcher's own
        clock without one."""
        upper = self._time.upper_ns(self._boot())
        return utc_now() if upper is None else from_unix_ns(upper)

    def _time_summary(self) -> dict[str, Any]:
        instant = self._time.instant(self._boot())
        return {
            "available": instant is not None,
            "bound": None if instant is None else instant.to_dict(),
            "drift_ppm": self._time.drift_ppm,
            "freeze_margin_ns": self.config.freeze_margin_ns,
        }

    def _observe(self, stamp: HostClockStamp) -> bool:
        """Keep the stamp's measurement if it is valid and was made with this incarnation.

        A newer measurement the kept ones contradict means the host's clock moved by more
        than its ε: it replaces the bound at once (``time_basis_stepped`` forward, recorded as
        the cause of a late freeze; ``time_basis_diverged`` backward), so the bound follows
        the host's time basis; an older one is stale and dropped (:class:`SharedTimeBound`)."""
        measurement = stamp.measurement
        if measurement is None or measurement.boot_ns < self._started_boot_ns:
            return False
        if measurement.boot_ns > self._boot():
            return False
        available = self._time.available(self._boot())
        kept, cause, size = self._time.observe(measurement)
        if cause is not None:
            if cause == "time_basis_stepped":
                for run in self._live_runs():
                    with run.lock:
                        run.step_cause = cause
            self._append(cause, detail={"size_ns": size, "kept": kept})
        if kept and not available and self._live_runs():
            self._append("time_bound_restored", detail={"boot_ns": measurement.boot_ns})
        return kept

    def _append(
        self,
        kind: str,
        *,
        dispatch_id: str | None = None,
        transition_id: str | None = None,
        session_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> int:
        boot = self._boot()
        return self._require_store().append(
            kind,
            launcher_epoch=self.epoch,
            at=utc_now(),
            boot_ns=boot,
            bound=self._time.instant(boot),
            dispatch_id=dispatch_id,
            transition_id=transition_id,
            session_id=session_id,
            detail=detail,
        )

    def _note(self, run: DispatchRun, kind: str, detail: Mapping[str, Any] | None = None) -> int:
        """Append a record of *run*'s dispatch."""
        return self._append(
            kind,
            dispatch_id=run.dispatch_id,
            transition_id=run.grant.transition_id,
            session_id=run.grant.session_id,
            detail=detail,
        )

    # --- /l1/hello and lease -----------------------------------------------------------------

    def hello_document(self) -> dict[str, Any]:
        store = self._require_store()
        settings, settings_error = self._settings()
        records, qualification_error = self._qualification(settings)
        return {
            "boot_ns": self._boot(),
            "service": LAUNCHER_SERVICE,
            "instance_id": store.instance_id,
            "epoch": self.epoch,
            "started_at": format_time(self.started_at or utc_now()),
            "project_root": str(self.config.project_root),
            "run_user": self.config.run_user,
            "test_profile": self.config.test_profile,
            "versions": {
                "launcher": RELEASE,
                "claude_code": self._claude_code,
                "managed_settings_sha256": None if settings is None else settings.sha256,
                "hook_settings_sha256": None if settings is None else settings.hook_settings_sha256,
                "landlock_abi": self._landlock_abi,
            },
            "managed_settings_error": settings_error,
            "qualification": [record.to_dict() for record in records],
            "qualification_error": qualification_error,
            "lease": self._lease,
            "time_bound": self._time_summary(),
            "launches": {
                "available": self._loop_running.is_set() and self._cgroup_problem is None,
                "cgroup_problem": self._cgroup_problem,
                "running": sorted(run.dispatch_id for run in self._live_runs()),
            },
            "last_command_sequence": store.last_sequence(),
            "last_record_sequence": store.last_record_sequence(),
        }

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """The host's lease: refused if it names an earlier epoch of this launcher (fenced)."""
        if document.get("receiver_epoch") != self.epoch:
            raise LauncherRefusalError(
                409,
                ErrorCode.EPOCH_SUPERSEDED,
                "The lease names another epoch of the launcher; send hello again.",
            )
        authorization_epoch = document.get("authorization_epoch")
        host_instance = document.get("host_instance_id")
        if not is_epoch(authorization_epoch) or not is_uuid(host_instance):
            raise LauncherRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A lease needs authorization_epoch and host_instance_id.",
            )
        stamp = _stamp(document.get("clock"))
        with self._guard:
            self._observe(stamp)
            previous = self._lease
            self._lease = {
                "authorization_epoch": authorization_epoch,
                "host_instance_id": host_instance,
                "at": format_time(utc_now()),
            }
            if previous is None or previous["authorization_epoch"] != authorization_epoch:
                self._append(
                    "host_epoch",
                    detail={
                        "authorization_epoch": authorization_epoch,
                        "host_instance_id": host_instance,
                        "previous": None if previous is None else previous["authorization_epoch"],
                    },
                )
        return {
            "boot_ns": self._boot(),
            "epoch": self.epoch,
            "accepted": True,
            "time_bound": self._time_summary(),
        }

    # --- /l1/commands --------------------------------------------------------------------------

    def command(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """Apply one command once; every copy is answered from its record."""
        try:
            command = LauncherCommand.from_dict(document)
            envelope = stored_envelope(command)
            canonical_json(envelope)
        except ValueError as exc:
            raise LauncherRefusalError(
                400, ErrorCode.INVALID_REQUEST, f"The command is invalid: {exc}."
            ) from None
        store = self._require_store()
        run: DispatchRun | None = None
        closed: str | None = None
        with self._guard:
            self._observe(command.clock)
            existing = store.command(command.command_id)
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
            effect: _Effect | None = None
            if command.epoch != self.epoch:
                receipt = _receipt(
                    command,
                    ReceiptState.NOT_APPLIED,
                    "epoch_superseded",
                    {"launcher_epoch": self.epoch},
                )
            elif command.kind is LauncherCommandKind.START:
                receipt, effect, run = self._begin_start(command)
            else:
                receipt, effect = self._apply(command)
            now = utc_now()
            with store.transaction():
                if effect is not None:
                    effect()
                store.insert_command(envelope, receipt.to_dict(), now)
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
            if (
                command.kind is LauncherCommandKind.CLOSE_DISPATCH
                and receipt.state is ReceiptState.APPLIED
            ):
                closed = str(command.payload.get("dispatch_id"))
            if run is not None:
                with self._runs_lock:
                    self._runs[run.dispatch_id] = run
                self._launches.put(run)
        if closed is not None:
            self._dispatch_closed(closed)
        if run is not None:
            run.launch_done.wait(START_WAIT_SECONDS)
            row = store.command(command.command_id)
            if row is not None:
                return {"boot_ns": self._boot(), "receipt": row.receipt}
        return {"boot_ns": self._boot(), "receipt": receipt.to_dict()}

    def _apply(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        if command.kind is LauncherCommandKind.OPEN_DISPATCH:
            return self._open_dispatch(command)
        if command.kind is LauncherCommandKind.CLOSE_DISPATCH:
            return self._close_dispatch(command)
        return _receipt(command, ReceiptState.REFUSED, "not_implemented"), None

    def _open_dispatch(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        store = self._require_store()
        try:
            grant = DispatchGrant.from_dict(command.payload)
        except ValueError as exc:
            return _receipt(
                command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)}
            ), None
        existing = store.get(KIND_DISPATCH, grant.dispatch_id)
        if existing is not None:
            if existing.document.get("grant") == grant.to_dict():
                detail = {
                    "dispatch_id": grant.dispatch_id,
                    "state": existing.state,
                    "opened_by": existing.document.get("command_id"),
                }
                return _receipt(command, ReceiptState.APPLIED, None, detail), None
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "dispatch_conflict",
                {"dispatch_id": grant.dispatch_id},
            ), None
        if grant.mode is not LaunchMode.PRINT:
            return _receipt(
                command, ReceiptState.REFUSED, "mode_unsupported", {"mode": grant.mode.value}
            ), None
        busy = self._busy(grant.dispatch_id)
        if busy is not None:
            return _receipt(
                command, ReceiptState.REFUSED, "slot_busy", {"running": busy.dispatch_id}
            ), None
        settings, _ = self._settings()
        records, qualification_error = self._qualification(settings)
        qualified = any(r.mode is grant.mode and r.qualified for r in records)
        if not qualified and not self.config.test_profile:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ErrorCode.RELEASE_GATE_UNQUALIFIED.value,
                {"mode": grant.mode.value, "qualification_error": qualification_error},
            ), None
        checked: CheckedDecision | None = None
        if grant.is_activation:
            try:
                checked = self._verify_activation(grant)
            except DecisionCheckError as exc:
                return _receipt(
                    command, ReceiptState.REFUSED, exc.code.value, {"message": exc.message}
                ), None
            except _EpochSupersededError as exc:
                return _receipt(
                    command, ReceiptState.NOT_APPLIED, "epoch_superseded", {"message": str(exc)}
                ), None
        boot = self._boot()
        reached = self._time.reached(
            to_unix_ns(grant.deadline_at), boot, self.config.freeze_margin_ns
        )
        if reached is None:
            return _receipt(
                command, ReceiptState.REFUSED, ErrorCode.TIME_BOUND_UNAVAILABLE.value
            ), None
        if reached:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ErrorCode.CUTOFF_PASSED.value,
                {"deadline_at": format_time(grant.deadline_at)},
            ), None
        now = utc_now()
        document = {
            "command_id": command.command_id,
            "grant": grant.to_dict(),
            "opened_at": format_time(now),
            "qualified": qualified,
            "decision_id": None if checked is None else checked.decision.decision_id,
            "signer": None if checked is None else checked.fingerprint,
        }

        def effect() -> None:
            store.put(KIND_DISPATCH, grant.dispatch_id, STATE_OPEN, document, now)
            self._append(
                "dispatch_opened",
                dispatch_id=grant.dispatch_id,
                transition_id=grant.transition_id,
                session_id=grant.session_id,
                detail={
                    "task_id": grant.task_id,
                    "mode": grant.mode.value,
                    "deadline_at": format_time(grant.deadline_at),
                    "prompt_sha256": grant.prompt_sha256,
                    "prompt_bytes": grant.prompt_bytes,
                    "decision_id": document["decision_id"],
                    "qualified": qualified,
                },
            )

        detail = {"dispatch_id": grant.dispatch_id, "state": STATE_OPEN}
        return _receipt(command, ReceiptState.APPLIED, None, detail), effect

    def _verify_activation(self, grant: DispatchGrant) -> CheckedDecision:
        """Section 6.4 at the launcher, before anything acts on the bytes."""
        try:
            raw = decode_base64(grant.decision, "the decision document", limit=MAX_DECISION_BYTES)
        except ValueError as exc:
            raise DecisionCheckError(ErrorCode.DECISION_INVALID, str(exc)) from None
        checked = check_signed_decision(
            raw,
            grant.signature or "",
            trusted_signers=self.config.trusted_signers_path,
            ssh_keygen=self.config.ssh_keygen,
            now=self._host_now(),
            skew=timedelta(seconds=self.config.clock_skew_seconds),
        )
        lease = self._lease
        epoch = checked.decision.authorization_epoch
        if lease is None or lease["authorization_epoch"] != epoch:
            raise _EpochSupersededError(
                f"the decision belongs to authorization epoch {epoch}, not the current one"
            )
        problems = binding_problems(checked.decision, grant)
        if problems:
            raise DecisionCheckError(
                ErrorCode.DECISION_MISMATCH,
                "the dispatch does not match your signed decision: " + ", ".join(problems),
            )
        return checked

    def _close_dispatch(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        store = self._require_store()
        payload = command.payload
        dispatch_id = payload.get("dispatch_id")
        if set(payload) != {"dispatch_id"} or not is_uuid(dispatch_id):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {"message": "close_dispatch carries exactly its dispatch_id"},
            ), None
        existing = store.get(KIND_DISPATCH, str(dispatch_id))
        if existing is None:
            return _receipt(
                command, ReceiptState.REFUSED, "dispatch_unknown", {"dispatch_id": dispatch_id}
            ), None
        detail = {"dispatch_id": dispatch_id, "state": STATE_CLOSED}
        if existing.state == STATE_CLOSED:
            return _receipt(command, ReceiptState.APPLIED, None, detail), None
        now = utc_now()

        def effect() -> None:
            with self._rows:
                current = store.get(KIND_DISPATCH, existing.object_id)
                document = dict(existing.document if current is None else current.document)
                document["closed_at"] = format_time(now)
                document["closed_by"] = command.command_id
                document["state_at_close"] = existing.state if current is None else current.state
                store.put(KIND_DISPATCH, existing.object_id, STATE_CLOSED, document, now)
            self._append(
                "dispatch_closed",
                dispatch_id=existing.object_id,
                transition_id=existing.document.get("grant", {}).get("transition_id"),
                detail={"command_id": command.command_id},
            )

        return _receipt(command, ReceiptState.APPLIED, None, detail), effect

    def command_status(self, command_id: str) -> dict[str, Any]:
        row = self._require_store().command(command_id)
        if row is None:
            raise LauncherRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No command with id {command_id} was received."
            )
        return {"boot_ns": self._boot(), "receipt": row.receipt}

    # --- start (section 8.2 step 2) --------------------------------------------------------------

    def _begin_start(
        self, command: LauncherCommand
    ) -> tuple[CommandReceipt, _Effect | None, DispatchRun | None]:
        """Check a ``start`` and record its intent; the launch follows on the main thread."""
        store = self._require_store()
        payload = command.payload

        def refused(
            reason: str, detail: Mapping[str, Any] | None = None
        ) -> tuple[CommandReceipt, None, None]:
            return _receipt(command, ReceiptState.REFUSED, reason, detail), None, None

        dispatch_id = payload.get("dispatch_id")
        prompt_text = payload.get("prompt")
        exec_token = payload.get("exec_token")
        control_token = payload.get("control_token")
        if (
            set(payload) != START_KEYS
            or not is_uuid(dispatch_id)
            or not isinstance(prompt_text, str)
            or not isinstance(exec_token, str)
            or not isinstance(control_token, str)
            or TOKEN_PATTERN.fullmatch(exec_token) is None
            or TOKEN_PATTERN.fullmatch(control_token) is None
        ):
            return refused(
                "invalid_payload",
                {"message": "start carries dispatch_id, prompt (base64) and both tokens"},
            )
        dispatch_id = str(dispatch_id)
        row = store.get(KIND_DISPATCH, dispatch_id)
        if row is None:
            return refused("dispatch_unknown", {"dispatch_id": dispatch_id})
        started = row.document.get("start")
        if isinstance(started, dict):
            return refused(
                ErrorCode.DISPATCH_CONSUMED.value,
                {"dispatch_id": dispatch_id, "started_by": started.get("command_id")},
            )
        if row.state != STATE_OPEN:
            return refused("dispatch_closed", {"dispatch_id": dispatch_id, "state": row.state})
        grant = DispatchGrant.from_dict(row.document["grant"])
        busy = self._busy(dispatch_id)
        if busy is not None:
            return refused("slot_busy", {"running": busy.dispatch_id})
        if not self._loop_running.is_set():
            return refused("launch_unavailable", {"message": "the launch loop is not running"})
        try:
            prompt = decode_base64(prompt_text, "the prompt", limit=grant.prompt_bytes)
        except ValueError as exc:
            return refused("prompt_mismatch", {"message": str(exc)})
        if hashlib.sha256(prompt).hexdigest() != grant.prompt_sha256 or len(prompt) != (
            grant.prompt_bytes
        ):
            return refused("prompt_mismatch", {"message": "the prompt is not the dispatch's"})
        if hashlib.sha256(exec_token.encode("ascii")).hexdigest() != grant.exec_token_sha256:
            return refused("exec_token_mismatch")
        if self._baseline is None or self._run_user is None:
            return refused(
                ErrorCode.CONFIG_CHANGED.value,
                {"message": "the user configuration was not written at the launcher's start"},
            )
        try:
            check_launch(self.config, self._baseline, self._environ, self._claude_args)
        except LaunchCheckError as exc:
            return refused(exc.code.value, {"message": exc.message})
        transcript = transcript_path(
            self._run_user.home, str(self.config.project_root), grant.session_id
        )
        if grant.fresh_session and (transcript.exists() or transcript.is_symlink()):
            return refused(
                ErrorCode.SESSION_UNAVAILABLE.value,
                {"message": "the new session's id is already in use"},
            )
        if not grant.fresh_session and (transcript.is_symlink() or not transcript.is_file()):
            return refused(
                ErrorCode.SESSION_UNAVAILABLE.value,
                {"message": f"session {grant.session_id} has no transcript"},
            )
        reached = self._time.reached(
            to_unix_ns(grant.deadline_at), self._boot(), self.config.freeze_margin_ns
        )
        if reached is None:
            return refused(ErrorCode.TIME_BOUND_UNAVAILABLE.value)
        if reached:
            return refused(
                ErrorCode.CUTOFF_PASSED.value, {"deadline_at": format_time(grant.deadline_at)}
            )
        basis = self._basis(grant.mode)
        run = DispatchRun(
            grant,
            command_id=command.command_id,
            prompt=prompt,
            exec_token=exec_token,
            control_token=control_token,
            basis=basis,
            run_uid=self._run_user.uid,
        )
        now = utc_now()
        document = {
            **row.document,
            "start": {
                "command_id": command.command_id,
                "requested_at": format_time(now),
                "basis": basis,
            },
        }

        def effect() -> None:
            with self._rows:
                store.put(KIND_DISPATCH, dispatch_id, STATE_STARTING, document, now)
            self._note(run, "dispatch_starting", {"command_id": command.command_id})

        receipt = _receipt(command, ReceiptState.APPLYING, None, {"dispatch_id": dispatch_id})
        return receipt, effect, run

    def _base_environment(self) -> dict[str, str]:
        """The part of every launch's environment that does not depend on the launch: no
        credential and no endpoint variable at all (D23)."""
        home = self._run_user.home if self._run_user is not None else self.config.run_user_home()
        environment = {
            name: value for name, value in self._environ.items() if name in PASSED_VARIABLES
        }
        environment.update(
            {
                "HOME": str(home),
                "USER": self.config.run_user,
                "LOGNAME": self.config.run_user,
                "LANG": "C.UTF-8",
                "DISABLE_AUTOUPDATER": "1",
                "DISABLE_UPDATES": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "0",
            }
        )
        return environment

    def launch_environment(self, run: DispatchRun, directory: LaunchDirectory) -> dict[str, str]:
        """The explicit environment of *run*'s process (section 5.7)."""
        return {
            **self._base_environment(),
            "PATH": f"{directory.bin_dir}:/usr/bin:/bin",
            "SHELL": str(directory.shell),
            "CLAUDE_CODE_SHELL_PREFIX": str(directory.prefix),
            "ORBITAL_EXEC_URL": self.config.exec_url,
            "ORBITAL_EXEC_TOKEN": run.exec_token,
            "ORBITAL_GATE_SOCKET": str(self.config.gate_socket_path),
            "ORBITAL_DISPATCH_ID": run.dispatch_id,
        }

    def launch_argv(self, grant: DispatchGrant, directory: LaunchDirectory) -> tuple[str, ...]:
        """Section 8.2 step 2's argument vector, through the per-launch link."""
        session = (
            ("--session-id", grant.session_id)
            if grant.fresh_session
            else (
                "--resume",
                grant.session_id,
            )
        )
        return (
            str(directory.exe),
            *self._claude_args,
            *LAUNCH_ARGS,
            str(self.config.mcp_config_path),
            *session,
        )

    def launch_rules(self, directory: LaunchDirectory, home: Path) -> LandlockRules:
        """The launch's Landlock ruleset (section 5.7): execute the per-launch link, the
        forwarding programs, the interpreter they need and its loader; write the project tree
        and the run user's session state; read those, the binary's directory, the release
        copy, the read-only configuration and the system's libraries."""
        interpreters = list(interpreter_paths(sys.executable))
        prefixes = [Path(sys.base_prefix).resolve()]
        script = script_interpreter(self.config.claude_bin)
        if script is not None:
            interpreters.extend(interpreter_paths(script))
            prefixes.append(Path(os.path.realpath(script)).parent.parent)
        resolver = Path("/etc/resolv.conf")
        read = [
            *SYSTEM_READ,
            *prefixes,
            release_copy_dir(),
            self.config.claude_bin.resolve().parent,
            self.config.mcp_config_path,
            self.config.managed_settings_path,
        ]
        if resolver.is_symlink():
            read.append(resolver.resolve().parent)
        write = [self.config.project_root, home / ".claude", home / ".claude.json"]
        return LandlockRules(
            execute=existing([directory.exe_dir, directory.bin_dir, *interpreters]),
            read=existing(read),
            write=existing([*write, Path("/dev/null")]),
        )

    # --- the launch (main thread) ---------------------------------------------------------

    def _launch_run(self, run: DispatchRun) -> None:
        owner = self._owner
        run_user = self._run_user
        grant = run.grant
        try:
            if owner is None or run_user is None or self._stopping.is_set():
                raise LaunchError("helper", "the launcher is not ready to launch")
            row = self._require_store().get(KIND_DISPATCH, grant.dispatch_id)
            if row is None or row.state != STATE_STARTING:
                raise LaunchError("binding", "the dispatch was closed before its start")
            cgroup = owner.create_cgroup(grant.dispatch_id)
            run.cgroup = cgroup
            run.cgroup_rel = _cgroup_relative(cgroup.path)
            directory = owner.prepare(grant.dispatch_id, self.config.claude_bin)
            run.directory = directory
            plan = LaunchPlan(
                grant.dispatch_id,
                self.launch_argv(grant, directory),
                self.launch_environment(run, directory),
                self.config.project_root,
                self.launch_rules(directory, run_user.home),
                run_user,
                cgroup,
            )
            run.script_binary = script_interpreter(self.config.claude_bin) is not None
            launched = owner.launch(plan, require_main_thread=self._require_main_thread)
        except LaunchError as exc:
            self._launch_failed(run, exc)
            return
        except Exception as exc:  # anything else is a failed launch, never a crash
            self.log.exception("launch of %s failed", grant.dispatch_id)
            self._launch_failed(run, LaunchError("helper", f"{type(exc).__name__}: {exc}"))
            return
        launched.directory = directory
        self._launched(run, launched, plan)

    def _launched(self, run: DispatchRun, launched: Launched, plan: LaunchPlan) -> None:
        store = self._require_store()
        run.started_monotonic = time.monotonic()
        run.root_cmdline = process_cmdline(launched.pid)
        run.launched = launched  # last: the watch reads the others once this is set
        incarnation = launched.incarnation.to_dict()
        argv_digest = hashlib.sha256(canonical_json({"argv": list(plan.argv)})).hexdigest()
        now = utc_now()
        detail = {
            "dispatch_id": run.dispatch_id,
            "process": incarnation,
            "cgroup": launched.cgroup.name,
        }
        with self._rows:
            row = store.get(KIND_DISPATCH, run.dispatch_id)
            document = dict(row.document) if row is not None else {}
            state = row.state if row is not None else STATE_STARTED
            start = dict(document.get("start") or {})
            start.update(
                {"started_at": format_time(now), "process": incarnation, "cgroup": detail["cgroup"]}
            )
            document["start"] = start
            with store.transaction():
                store.put(
                    KIND_DISPATCH,
                    run.dispatch_id,
                    STATE_STARTED if state == STATE_STARTING else state,
                    document,
                    now,
                )
                store.update_receipt(
                    run.command_id,
                    CommandReceipt(
                        run.command_id,
                        LauncherCommandKind.START.value,
                        ReceiptState.APPLIED,
                        None,
                        detail,
                    ).to_dict(),
                    now,
                )
                self._note(
                    run,
                    "process_started",
                    {
                        **incarnation,
                        "cgroup": launched.cgroup.name,
                        "argv_sha256": argv_digest,
                        "claude_args": len(self._claude_args),
                        "fresh_session": run.grant.fresh_session,
                    },
                )
        for name, target in (
            ("stdout", self._read_stdout),
            ("stderr", self._read_stderr),
            ("exit", self._wait_exit),
        ):
            thread = threading.Thread(
                target=target,
                args=(run,),
                name=f"launcher-{name}-{run.dispatch_id[:8]}",
                daemon=True,
            )
            if name != "exit":
                run.readers.append(thread)
            thread.start()
        run.launch_done.set()
        if not run.script_binary:
            self._retire_link(run, "native")
        if state == STATE_CLOSED:
            self._dispatch_closed(run.dispatch_id)

    def _launch_failed(self, run: DispatchRun, error: LaunchError) -> None:
        store = self._require_store()
        # Empty only on evidence: no cgroup was made, the kernel confirmed ``populated 0``,
        # or the cgroup could be removed (which the kernel allows only once it is empty).
        empty = True
        if run.cgroup is not None:
            killed = False
            with contextlib.suppress(CgroupError):
                killed = run.cgroup.kill(KILL_TIMEOUT_SECONDS)
            empty = run.cgroup.remove() or killed
        if run.directory is not None and self._owner is not None:
            self._owner.discard(run.directory)
        now = utc_now()
        outcome = {
            "state": "not_started",
            "error_code": ErrorCode.NOT_STARTED.value,
            "message": f"Claude Code could not be started ({error.step}): {error}",
            "response": None,
            "delivery": DeliveryOutcome.NOT_RELEASED.value,
            "exit_code": None,
            "session_id": run.grant.session_id,
            "released": False,
            "prompt_written": False,
            "admitted": False,
            "cgroup_empty": empty,
            "ended_at": format_time(now),
        }
        with self._rows:
            row = store.get(KIND_DISPATCH, run.dispatch_id)
            document = dict(row.document) if row is not None else {}
            document["outcome"] = outcome
            with store.transaction():
                store.put(KIND_DISPATCH, run.dispatch_id, _ended_state(row), document, now)
                store.update_receipt(
                    run.command_id,
                    CommandReceipt(
                        run.command_id,
                        LauncherCommandKind.START.value,
                        ReceiptState.REFUSED,
                        "launch_failed",
                        {"dispatch_id": run.dispatch_id, "step": error.step, "message": str(error)},
                    ).to_dict(),
                    now,
                )
                self._note(run, "launch_failed", {"step": error.step, "message": str(error)})
        run.prompt = None
        with self._runs_lock:
            self._runs.pop(run.dispatch_id, None)
        run.ended.set()
        run.launch_done.set()

    # --- the process's output and exit ------------------------------------------------------

    def _read_stdout(self, run: DispatchRun) -> None:
        launched = run.launched
        if launched is None or launched.process.stdout is None:
            return
        stream = launched.process.stdout
        first = True
        try:
            while True:
                line = stream.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                if first:
                    first = False
                    self._retire_link(run, "first_output")
                if not line.endswith(b"\n") and len(line) > MAX_LINE_BYTES:
                    _skip_line(stream)
                for event in run.tracker.feed(line.rstrip(b"\r\n")):
                    try:
                        self._on_output(run, event)
                    except Exception:
                        # Reading goes on whatever one record does: a stalled reader would
                        # block the process on a full pipe.
                        self.log.exception("%s: %s not recorded", run.dispatch_id, event.kind)
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError):
                stream.close()

    def _read_stderr(self, run: DispatchRun) -> None:
        launched = run.launched
        if launched is None or launched.process.stderr is None:
            return
        stream = launched.process.stderr
        try:
            while chunk := os.read(stream.fileno(), 65536):
                with run.lock:
                    run.stderr_tail.append(chunk)
                    run.stderr_size += len(chunk)
                    while run.stderr_size - len(run.stderr_tail[0]) >= STDERR_TAIL_BYTES:
                        run.stderr_size -= len(run.stderr_tail.popleft())
        except (OSError, ValueError):
            pass
        finally:
            with contextlib.suppress(OSError):
                stream.close()

    def _on_output(self, run: DispatchRun, event: TrackerEvent) -> None:
        if event.kind == ADMISSION:
            self._record_admission(run, event)
            return
        if event.kind == RESPONSE_BEFORE_RELEASE:
            # A response the gate did not release: recorded once, and the delivery is then
            # unknown, never not_released (D32). On a mode qualified only by the barrier the
            # gate may fail open, so this alone stops nothing.
            with run.lock:
                first = not run.early_response
                run.early_response = True
            if first:
                self._note(run, event.kind, event.detail)
            return
        self._note(run, event.kind, event.detail)
        if event.kind == SESSION_MISMATCH:
            # init (or a later record) names another session: R1's rule fails the result and
            # the release check refuses; the process is stopped at once.
            self._freeze_for(
                run,
                "session_mismatch",
                ErrorCode.SESSION_MISMATCH,
                "Claude Code reported another session than the dispatch's.",
                event.detail,
            )
            self._kill(run, "session_mismatch")

    def _record_admission(self, run: DispatchRun, event: TrackerEvent) -> None:
        """D26's record: a provider-originated response start to the released prompt, bound
        to the dispatch, its process incarnation and the released prompt id."""
        store = self._require_store()
        launched = run.launched
        grant = run.grant
        prompt_id = event.detail.get("prompt_id")
        message_id = event.detail.get("provider_message_id")
        if launched is None or not isinstance(prompt_id, str) or not isinstance(message_id, str):
            return
        with store.transaction():
            sequence = store.last_record_sequence() + 1
            record = AdmissionRecord(
                dispatch_id=grant.dispatch_id,
                task_id=grant.task_id,
                engagement_id=grant.engagement_id,
                codex_thread_id=grant.codex_thread_id,
                selection_revision=grant.selection_revision,
                session_id=grant.session_id,
                process=launched.incarnation,
                prompt_id=prompt_id,
                prompt_sha256=grant.prompt_sha256,
                deadline_at=grant.deadline_at,
                provider_message_id=message_id,
                source=AdmissionSource.STREAM,
                recorded_at=utc_now(),
                sequence=sequence,
                transition_id=grant.transition_id,
                context_sha256=grant.context_sha256 if grant.is_activation else None,
            )
            appended = self._note(run, "admission", record.to_dict())
            if appended != sequence:
                raise RuntimeError("the admission record's sequence is not the record's")
        self._update_row(run, admission=record.to_dict())

    def _wait_exit(self, run: DispatchRun) -> None:
        launched = run.launched
        if launched is None:
            return
        code = launched.process.wait()
        with run.lock:
            run.exit_code = code
        self._note(run, "process_exited", {"exit_code": code})
        ended = self._kill_cgroup(run)
        self._note(run, "exit_confirmed", {"populated": not ended})
        for reader in run.readers:
            reader.join(timeout=READER_JOIN_SECONDS)
        self._finish(run, ended)

    def _finish(self, run: DispatchRun, ended: bool) -> None:
        with run.lock:
            if run.finishing:
                return
            run.finishing = True
        outcome = self._outcome(run, ended)
        self._update_row(run, state=STATE_ENDED, outcome=outcome)
        self._note(
            run,
            "process_ended",
            {
                "error_code": outcome["error_code"],
                "delivery": outcome["delivery"],
                "exit_code": outcome["exit_code"],
                "cgroup_empty": ended,
            },
        )
        self._control(run, "root_ended")
        launched = run.launched
        if launched is not None and launched.process.stdin is not None:
            with contextlib.suppress(OSError):
                launched.process.stdin.close()
        if run.directory is not None and self._owner is not None:
            self._owner.discard(run.directory)
        if run.cgroup is not None and ended:
            run.cgroup.remove()
        run.prompt = None
        with self._runs_lock:
            self._runs.pop(run.dispatch_id, None)
        run.ended.set()

    def _outcome(self, run: DispatchRun, ended: bool) -> dict[str, Any]:
        """The dispatch's outcome from evidence: R1's success rule on the final ``result``
        unless a decisive failure came first, and the delivery as D32 states it."""
        tracker = run.tracker
        with run.lock:
            failure = run.failure
            stderr = run.stderr_text()
            exit_code = run.exit_code
            session_started = run.session_started
        result = tracker.result
        response: str | None = None
        if failure is not None:
            code: ErrorCode | None = failure[0]
            message: str | None = failure[1]
        elif (
            result is None
            and not session_started
            and not run.grant.fresh_session
            and NO_SESSION_PATTERN.search(stderr)
        ):
            code, message = (
                ErrorCode.SESSION_UNAVAILABLE,
                f"Claude Code cannot find session {run.grant.session_id}.",
            )
        else:
            settled = classify_result(
                session_id=run.grant.session_id,
                result=result,
                exit_code=exit_code,
                stderr_tail=stderr,
            )
            code, message, response = settled.error_code, settled.message, settled.response
        return {
            "state": "ended",
            "error_code": None if code is None else code.value,
            "message": message,
            "response": response,
            "delivery": self._delivery(run).value,
            "exit_code": exit_code,
            "session_id": run.grant.session_id,
            "released": tracker.released_prompt_id is not None,
            "prompt_id": tracker.released_prompt_id,
            "prompt_written": run.prompt_state in HANDED_OVER,
            "admitted": tracker.admitted_message_id is not None,
            "provider_message_id": tracker.admitted_message_id,
            "result": None if result is None else result_summary(result),
            "frozen": run.frozen,
            "cgroup_empty": ended,
            "ended_at": format_time(utc_now()),
        }

    def _delivery(self, run: DispatchRun) -> DeliveryOutcome:
        """D32: only a positive record of prevention is ``not_released``."""
        tracker = run.tracker
        if tracker.admitted_message_id is not None:
            return DeliveryOutcome.ADMITTED
        if run.prompt_state not in HANDED_OVER:
            return DeliveryOutcome.NOT_RELEASED
        if run.early_response:
            return DeliveryOutcome.UNKNOWN
        if tracker.released_prompt_id is not None:
            if tracker.provider_error():
                return DeliveryOutcome.PROVIDER_ERROR
            return DeliveryOutcome.UNKNOWN
        if run.basis == QualificationBasis.GATE.value:
            return DeliveryOutcome.NOT_RELEASED
        return DeliveryOutcome.UNKNOWN

    # --- the gates ------------------------------------------------------------------------------

    def _gate_call(self, call: GateCall) -> GateAnswer:
        """One hook call: the caller's dispatch from its cgroup, then the event's rule."""
        run = self._run_of(call.peer.pid)
        if run is None:
            self._append(
                "gate_unknown_caller",
                detail={"event": call.event, "pid": call.peer.pid, "uid": call.peer.uid},
            )
            return block("the caller is not a dispatch's process")
        if call.dispatch_hint is not None and call.dispatch_hint != run.dispatch_id:
            self._note(run, "gate_refused", {"event": call.event, "reason": "dispatch_id"})
            return block("the call names another dispatch")
        if call.peer.uid != run.gate.run_uid:
            self._note(run, "gate_refused", {"event": call.event, "reason": "user"})
            return block("the caller is not the run user")
        self._retire_link(run, "gate_call")
        if call.event == SESSION_START:
            return self._session_start(run, call)
        if call.event == USER_PROMPT_SUBMIT:
            return self._prompt_submit(run, call)
        if call.event in {PRE_TOOL_USE, POST_TOOL_USE}:
            with run.lock:
                allowed, detail = run.gate.tool_call(call.event, call.payload)
            self._note(run, "tool_call", {**detail, "decided_ms": _elapsed_ms(call)})
            return ALLOW if allowed else block(str(detail["reason"]))
        if call.event == PRE_COMPACT:
            with run.lock:
                allowed, detail = run.gate.compaction(call.payload)
            self._note(run, "compaction", {**detail, "decided_ms": _elapsed_ms(call)})
            return ALLOW if allowed else block(str(detail["reason"]))
        # Every other event is recorded only. ConfigChange and a working directory outside
        # the tree freeze from Phase 5 (session_gate's session and configuration changes).
        recorded = {**event_detail(call.event, call.payload), "decided_ms": _elapsed_ms(call)}
        self._note(run, "hook_event", recorded)
        return ALLOW

    def _session_start(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        with run.lock:
            verdict = run.gate.session_start(call.payload)
            if verdict.allowed:
                run.session_started = True
        if verdict.allowed:
            self._note(run, "session_start", {**verdict.detail(), "decided_ms": _elapsed_ms(call)})
            return GateAnswer(ALLOW.decision, after=lambda: self._spawn(self._write_prompt, run))
        # SessionStart cannot block a session, so the freeze is the gate (section 5.7).
        self._freeze_for(
            run,
            "session_change_unauthorized",
            ErrorCode.SESSION_CHANGE_UNAUTHORIZED,
            f"An unauthorized session change was frozen: {verdict.reason}.",
            {**verdict.detail(), "decided_ms": _elapsed_ms(call)},
        )
        return block(verdict.reason or "unauthorized session change")

    def _prompt_submit(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        with run.lock:
            verdict = run.gate.release_check(call.payload, self._release_facts(run), peer_ok=True)
            if verdict.passed and verdict.prompt_id is not None:
                run.tracker.mark_released(verdict.prompt_id)
            kind = "prompt_released" if verdict.passed else "prompt_refused"
            self._note(run, kind, {**verdict.detail(), "decided_ms": _elapsed_ms(call)})
        if verdict.passed:
            return ALLOW
        return block(f"{verdict.condition}: {verdict.reason}")

    def _release_facts(self, run: DispatchRun) -> ReleaseFacts:
        """What the release check reads from the launcher's own state (caller holds the
        run's lock)."""
        row = self._require_store().get(KIND_DISPATCH, run.dispatch_id)
        reached = self._time.reached(
            to_unix_ns(run.grant.deadline_at), self._boot(), self.config.freeze_margin_ns
        )
        tracker = run.tracker
        controls = () if run.frozen is None else (f"a freeze ({run.frozen})",)
        return ReleaseFacts(
            dispatch_open=row is not None and row.state in (STATE_STARTING, STATE_STARTED),
            process_alive=run.launched is not None and run.exit_code is None,
            time_ok=None if reached is None else not reached,
            init_session_id=None if tracker.init is None else tracker.init_session_id,
            controls=controls,
            prompt_handed_over=run.prompt_state in HANDED_OVER,
        )

    def _write_prompt(self, run: DispatchRun) -> None:
        """D5: hand the prompt's bytes over once ``SessionStart`` admitted the target and the
        launcher's own evaluation of the release check passed; recorded before they leave.

        The process can call its ``SessionStart`` hook before the launch loop has recorded
        it as started, so this waits for that first."""
        if not run.launch_done.wait(START_WAIT_SECONDS):
            return
        launched = run.launched
        with run.lock:
            if run.prompt_state != PROMPT_HELD or run.prompt is None or launched is None:
                return
            verdict = run.gate.release_check(
                None, self._release_facts(run), peer_ok=True, held_prompt=run.prompt
            )
            if not verdict.passed:
                run.prompt_state = PROMPT_WITHHELD
                run.prompt = None
                run.fail(ErrorCode.NOT_STARTED, f"The prompt was withheld: {verdict.reason}.")
                self._note(run, "prompt_withheld", verdict.detail())
                data = None
            else:
                run.prompt_state = PROMPT_WRITING
                data = run.prompt
                run.prompt = None
                self._note(run, "prompt_written", {"bytes": len(data)})
        if data is None:
            self._kill(run, "prompt_withheld")
            return
        stdin = launched.process.stdin
        try:
            if stdin is None:
                raise OSError("the process has no standard input")
            stdin.write(data)
            stdin.flush()
            stdin.close()
        except OSError as exc:
            with run.lock:
                run.prompt_state = PROMPT_FAILED
            self._note(run, "prompt_write_failed", {"error": exc.strerror or str(exc)})
            return
        with run.lock:
            run.prompt_state = PROMPT_WRITTEN

    def _run_of(self, pid: int) -> DispatchRun | None:
        """The live dispatch whose cgroup holds *pid*, or ``None``."""
        cgroup = process_cgroup(pid)
        if cgroup is None:
            return None
        for run in self._live_runs():
            if run.cgroup_rel is not None and run.cgroup_rel == cgroup:
                return run
        return None

    # --- watching -------------------------------------------------------------------------------

    def _watch(self) -> None:
        while not self._stopping.wait(WATCH_SECONDS):
            try:
                self._check_clocks()
                for run in self._live_runs():
                    self._check_run(run)
            except Exception:
                self.log.exception("the launcher's watch failed a round")

    def _check_clocks(self) -> None:
        """A discontinuity the launcher can see invalidates the time bound (section 6.6)."""
        if self._clock is None:
            return
        sample = self._clock()
        previous, self._last_sample = self._last_sample, sample
        if previous is None:
            return
        wall = (sample[0] - previous[0]) - (sample[2] - previous[2])
        suspended = (sample[2] - previous[2]) - (sample[1] - previous[1])
        kind = None
        if abs(wall) > DISCONTINUITY_NS:
            kind, delta = "wall_clock_step", wall
        elif abs(suspended) > DISCONTINUITY_NS:
            kind, delta = "clocks_diverged", suspended
        if kind is None:
            return
        with self._guard:
            self._time.invalidate(self._boot())
            self._append("time_discontinuity", detail={"kind": kind, "delta_ns": delta})

    def _check_run(self, run: DispatchRun) -> None:
        launched = run.launched
        if launched is None or run.exit_code is not None:
            return
        now = time.monotonic()
        reached = self._time.reached(
            to_unix_ns(run.grant.deadline_at),
            self._boot() + WATCH_AHEAD_NS,
            self.config.freeze_margin_ns,
        )
        if reached:
            with run.lock:
                cause = run.step_cause or "deadline"
            self._spawn_deadline(run, ErrorCode.EXECUTION_TIMEOUT, cause)
        elif reached is None:
            margin = self.config.freeze_margin_ns / 1e9
            with run.lock:
                if run.lost_since is None:
                    run.lost_since = now
                    run.gate.hold("time_bound_unavailable")
                    closed = True
                else:
                    closed = False
                lost = now - run.lost_since > margin
            if closed:
                self._note(run, "work_closed", {"cause": "time_bound_unavailable"})
            if lost:
                self._spawn_deadline(run, ErrorCode.TIME_BOUND_LOST, "time_bound_lost")
        else:
            with run.lock:
                restored = run.lost_since is not None and not run.deadline_action
                if restored:
                    run.lost_since = None
                    run.gate.hold(None)
            if restored:
                self._note(run, "work_reopened", {"cause": "time_bound_restored"})
        self._check_programs(run)
        started = run.started_monotonic or now
        if not run.link_retired and now - started > LINK_FALLBACK_SECONDS:
            self._retire_link(run, "timeout")
        with run.lock:
            missing = (
                not run.session_started
                and run.prompt_state == PROMPT_HELD
                and now - started > self._session_start_seconds
                and run.failure is None
            )
            if missing:
                run.fail(
                    ErrorCode.NOT_STARTED,
                    "No SessionStart admitted the target in time; the prompt was never written.",
                )
        if missing:
            self._note(
                run, "session_start_missing", {"ms": round(self._session_start_seconds * 1000)}
            )
            self._kill(run, "session_start_missing")

    def _check_programs(self, run: DispatchRun) -> None:
        """The backstop: freeze on any program in the dispatch's cgroup the launcher did not
        start or expect (section 5.7). The root is the process the launcher started, known by
        its pid (its title may change); a child still showing the root's command line has not
        executed its program yet and is looked at again next round."""
        cgroup = run.cgroup
        launched = run.launched
        if cgroup is None or launched is None or run.frozen is not None:
            return
        try:
            pids = cgroup.procs()
        except CgroupError:
            return
        root = process_cmdline(launched.pid)
        for pid in pids:
            if pid == launched.pid:
                continue
            argv = process_cmdline(pid)
            if not argv or argv in (root, run.root_cmdline) or run.checked.get(pid) == argv:
                continue
            run.checked[pid] = argv
            if self._expected(run, argv):
                continue
            self._freeze_for(
                run,
                "unexpected_program",
                ErrorCode.EXECUTOR_FAILED,
                "The launcher froze the process: a program it did not expect ran in its cgroup.",
                {
                    "pid": pid,
                    "uid": process_uid(pid),
                    "program": Path(argv[0]).name,
                    "argv_sha256": hashlib.sha256(canonical_json({"argv": list(argv)})).hexdigest(),
                },
            )
            return

    def _expected(self, run: DispatchRun, argv: tuple[str, ...]) -> bool:
        """ORBITAL's hook command and the launch's forwarding programs, each run by the
        launcher's interpreter with ``-I``."""
        directory = run.directory
        interpreter = os.path.realpath(sys.executable)
        scripts = {str(release_copy_dir() / HOOK_SCRIPT)}
        if directory is not None:
            scripts.update({str(directory.shell), str(directory.prefix), str(directory.git)})
        return (
            len(argv) >= 3
            and os.path.realpath(argv[0]) == interpreter
            and argv[1] == "-I"
            and argv[2] in scripts
        )

    def _spawn_deadline(self, run: DispatchRun, code: ErrorCode, cause: str) -> None:
        with run.lock:
            if run.deadline_action:
                return
            run.deadline_action = True
        self._spawn(self._deadline_action, run, code, cause)

    def _deadline_action(self, run: DispatchRun, code: ErrorCode, cause: str) -> None:
        """Section 6.6 at the deadline: close new work, freeze, tell the exec service, kill;
        each point recorded with its bounds."""
        with run.lock:
            run.gate.close(cause)
            message = (
                "Claude Code did not finish before its deadline; the launcher froze and ended "
                "its process."
                if code is ErrorCode.EXECUTION_TIMEOUT
                else "The launcher lost its time bound and froze and ended the process."
            )
            run.fail(code, message)
        self._note(run, "work_closed", {"cause": cause})
        self._freeze(run, cause)
        lower = self._time.lower_ns(self._boot())
        deadline = to_unix_ns(run.grant.deadline_at)
        if lower is not None and lower > deadline:
            self._note(run, "freeze_late", {"lateness_ns": lower - deadline, "cause": cause})
        # The exec service freezes the tools, then ends them, in that order (section 6.6).
        self._control_now(run, "freeze_tools")
        self._control_now(run, "terminate_tools")
        self._kill(run, cause)

    # --- acting on a dispatch's process ---------------------------------------------------

    def _freeze(self, run: DispatchRun, reason: str) -> bool:
        """Freeze *run*'s cgroup; ``True`` once the kernel confirms ``frozen 1``."""
        with run.lock:
            if run.frozen is not None:
                return True
            run.frozen = reason
            run.gate.close(reason)
        cgroup = run.cgroup
        self._note(run, "freeze_requested", {"reason": reason})
        try:
            confirmed = cgroup.freeze(FREEZE_TIMEOUT_SECONDS) if cgroup is not None else False
        except CgroupError:
            confirmed = False
        self._note(
            run, "freeze_confirmed" if confirmed else "freeze_unconfirmed", {"reason": reason}
        )
        self._update_row(run, frozen={"reason": reason, "confirmed": confirmed})
        self._control(run, "suspend_token")  # every freeze suspends the exec token (7.4)
        return confirmed

    def _freeze_for(
        self,
        run: DispatchRun,
        reason: str,
        code: ErrorCode,
        message: str,
        detail: Mapping[str, Any],
    ) -> bool:
        """Freeze *run* for *reason*: its failure is kept first, then the freeze (which closes
        its gates and suspends its exec token), then the record that opens *reason*."""
        with run.lock:
            run.fail(code, message)
        confirmed = self._freeze(run, reason)
        self._note(run, reason, {**detail, "frozen": confirmed})
        return confirmed

    def _kill(self, run: DispatchRun, reason: str) -> None:
        """End *run*'s process (its cgroup); the exit watcher settles it. A launch not yet
        recorded is ended through its cgroup all the same."""
        if run.cgroup is None:
            return
        self._note(run, "process_killed", {"reason": reason})
        self._kill_cgroup(run)

    def _kill_cgroup(self, run: DispatchRun) -> bool:
        cgroup = run.cgroup
        if cgroup is None:
            return True
        try:
            return cgroup.kill(KILL_TIMEOUT_SECONDS)
        except CgroupError:
            return False

    def _retire_link(self, run: DispatchRun, how: str) -> None:
        """Remove the per-launch link once the process has started (section 5.7)."""
        with run.lock:
            if run.link_retired or run.directory is None:
                return
            run.link_retired = True
            directory = run.directory
        removed = directory.remove_link()
        self._note(run, "link_removed", {"how": how, "removed": removed})

    def _control(self, run: DispatchRun, operation: str) -> None:
        """Tell the exec service over the control path, in the background (never while a
        gate answers)."""
        self._spawn(self._control_now, run, operation)

    def _control_now(self, run: DispatchRun, operation: str) -> None:
        try:
            control(self.config.exec_url, run.control_token, operation, run.dispatch_id)
        except ControlError as exc:
            self._note(run, "exec_control", {"op": operation, "ok": False, "error": str(exc)})
            return
        self._note(run, "exec_control", {"op": operation, "ok": True})

    def _dispatch_closed(self, dispatch_id: str) -> None:
        """The host closed a dispatch: a process it still has is ended."""
        with self._runs_lock:
            run = self._runs.get(dispatch_id)
        if run is None or run.launched is None:
            return
        with run.lock:
            run.gate.close("dispatch_closed")
            run.fail(
                ErrorCode.EXECUTION_CANCELLED,
                "The host closed the dispatch while its process ran; the launcher ended it.",
            )
        self._spawn(self._kill, run, "dispatch_closed")

    def _spawn(self, target: Callable[..., None], *args: Any) -> None:
        """Run *target* on its own thread; :meth:`stop` waits for it before the store
        closes."""

        def run_it() -> None:
            try:
                target(*args)
            except Exception:
                self.log.exception("a launcher task failed")
            finally:
                with self._tasks_lock:
                    self._tasks.discard(threading.current_thread())

        thread = threading.Thread(target=run_it, name="launcher-task", daemon=True)
        with self._tasks_lock:
            self._tasks.add(thread)
        thread.start()

    def _join_tasks(self, timeout: float) -> None:
        """Wait up to *timeout* seconds for the tasks :meth:`_spawn` started, and for those
        they start."""
        deadline = time.monotonic() + timeout
        while True:
            with self._tasks_lock:
                pending = [t for t in self._tasks if t is not threading.current_thread()]
            remaining = deadline - time.monotonic()
            if not pending or remaining <= 0:
                return
            pending[0].join(remaining)

    def _busy(self, other_than: str) -> DispatchRun | None:
        for run in self._live_runs():
            if run.dispatch_id != other_than:
                return run
        return None

    def _live_runs(self) -> list[DispatchRun]:
        with self._runs_lock:
            return [run for run in self._runs.values() if run.live]

    def _update_row(self, run: DispatchRun, *, state: str | None = None, **changes: Any) -> None:
        """Merge *changes* into the dispatch's document (a closed dispatch stays closed)."""
        store = self._require_store()
        now = utc_now()
        with self._rows:
            row = store.get(KIND_DISPATCH, run.dispatch_id)
            if row is None:
                return
            document = {**row.document, **changes}
            target = row.state if state is None or row.state == STATE_CLOSED else state
            store.put(KIND_DISPATCH, run.dispatch_id, target, document, now)

    def _reconcile_previous(self, swept: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Settle by evidence every dispatch a previous incarnation had started and not
        settled (section 8.6): its cgroup was killed by the sweep, so its outcome comes from
        the record alone. A ``start`` still ``applying`` is answered the same way. The
        outcome's ``cgroup_empty`` is the sweep's evidence for that dispatch's own cgroup:
        none left, or one the kernel confirmed emptied."""
        store = self._require_store()
        sweep = {str(entry.get("cgroup")): entry for entry in swept}
        found: list[dict[str, Any]] = []
        rows = store.objects(KIND_DISPATCH, states=(*LIVE_STATES, STATE_CLOSED), limit=100_000)
        for row in rows:
            start = row.document.get("start")
            if not isinstance(start, dict) or "outcome" in row.document:
                continue
            records = store.records(
                dispatch_id=row.object_id, kinds=EVIDENCE_KINDS, limit=len(EVIDENCE_KINDS) * 4
            )
            kinds = {record.kind for record in records}
            delivery = lost_delivery(kinds, start.get("basis"))
            entry = sweep.get(CGROUP_PREFIX + row.object_id)
            empty = self._cgroup_problem is None and (entry is None or entry.get("killed") is True)
            now = utc_now()
            outcome = {
                "state": "lost",
                "error_code": ErrorCode.EXECUTION_INTERRUPTED.value,
                "message": "The launcher restarted while the dispatch's process ran; no result "
                "was kept.",
                "response": None,
                "delivery": delivery.value,
                "exit_code": None,
                "session_id": row.document.get("grant", {}).get("session_id"),
                "released": "prompt_released" in kinds,
                "prompt_written": "prompt_written" in kinds,
                "admitted": "admission" in kinds,
                "swept": self._cgroup_problem is None,
                "cgroup_empty": empty,
                "ended_at": format_time(now),
            }
            state = STATE_CLOSED if row.state == STATE_CLOSED else STATE_ENDED
            with store.transaction():
                store.put(
                    KIND_DISPATCH, row.object_id, state, {**row.document, "outcome": outcome}, now
                )
                self._settle_start(start.get("command_id"), row.object_id, kinds, now)
                self._append(
                    "dispatch_lost",
                    dispatch_id=row.object_id,
                    transition_id=row.document.get("grant", {}).get("transition_id"),
                    detail={"delivery": delivery.value, "state": row.state},
                )
            found.append({"dispatch_id": row.object_id, "delivery": delivery.value})
        for command in store.commands(state=ReceiptState.APPLYING.value, limit=100_000):
            # A start whose dispatch row was settled above is already answered.
            dispatch_id = command.envelope.get("payload", {}).get("dispatch_id")
            with store.transaction():
                self._settle_start(command.command_id, str(dispatch_id), set(), utc_now())
        return found

    def _settle_start(
        self, command_id: object, dispatch_id: str, kinds: set[str], now: datetime
    ) -> None:
        """Answer a ``start`` left ``applying`` by a previous incarnation: applied if its
        process had started (and was then lost), refused otherwise."""
        store = self._require_store()
        if not isinstance(command_id, str):
            return
        command = store.command(command_id)
        if command is None or command.state != ReceiptState.APPLYING.value:
            return
        if "process_started" in kinds:
            receipt = CommandReceipt(
                command.command_id,
                command.kind,
                ReceiptState.APPLIED,
                None,
                {"dispatch_id": dispatch_id, "process_lost": True},
            )
        else:
            receipt = CommandReceipt(
                command.command_id,
                command.kind,
                ReceiptState.REFUSED,
                "launcher_restarted",
                {"dispatch_id": dispatch_id},
            )
        store.update_receipt(command.command_id, receipt.to_dict(), now)

    # --- reads ---------------------------------------------------------------------------------

    def dispatch_document(self, dispatch_id: str) -> dict[str, Any]:
        store = self._require_store()
        row = store.get(KIND_DISPATCH, dispatch_id)
        if row is None:
            raise LauncherRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No dispatch with id {dispatch_id} was opened."
            )
        records = store.records(dispatch_id=dispatch_id, limit=MAX_DISPATCH_RECORDS)
        return {
            "boot_ns": self._boot(),
            "dispatch": _public(row),
            "records": [record.to_dict() for record in records],
        }

    def transition_document(self, transition_id: str) -> dict[str, Any]:
        store = self._require_store()
        row = store.get(KIND_TRANSITION, transition_id)
        records = store.records(transition_id=transition_id, limit=MAX_DISPATCH_RECORDS)
        return {
            "boot_ns": self._boot(),
            "transition": {
                "transition_id": transition_id,
                "state": NOT_RECEIVED if row is None else row.state,
                "document": None if row is None else row.document,
            },
            "records": [record.to_dict() for record in records],
        }

    def extension_document(self, decision_id: str) -> dict[str, Any]:
        row = self._require_store().get(KIND_EXTENSION, decision_id)
        return {
            "boot_ns": self._boot(),
            "extension": {
                "decision_id": decision_id,
                "state": NOT_RECEIVED if row is None else row.state,
                "document": None if row is None else row.document,
            },
        }

    def state_document(
        self,
        *,
        after: int,
        limit: int,
        dispatch_id: str | None,
        transition_id: str | None,
        since: datetime | None,
    ) -> dict[str, Any]:
        store = self._require_store()
        records = store.records(
            after=after,
            limit=limit,
            dispatch_id=dispatch_id,
            transition_id=transition_id,
            since=since,
        )
        return {
            "boot_ns": self._boot(),
            "epoch": self.epoch,
            "records": [record.to_dict() for record in records],
            "last_sequence": store.last_record_sequence(),
        }

    def context_document(self, session_id: str | None) -> dict[str, Any]:
        """What a session would load beyond the brief and Claude Code's own system prompt,
        and, for an existing session, its history head (section 6.4)."""
        settings, _ = self._settings()
        records, _ = self._qualification(settings)
        builtin = next(
            (
                record.builtin_tools_sha256
                for record in records
                if record.mode is LaunchMode.PRINT and record.builtin_tools_sha256 is not None
            ),
            None,
        )
        return {
            "boot_ns": self._boot(),
            "claude_code": self._claude_code,
            "builtin_tools_sha256": builtin,
            "instructions": [],
            "skills": [],
            "mcp_servers": [],
            "agents": [],
            "output_style": "default",
            "managed_hooks": MANAGED_HOOKS,
            "added_context": [],
            "session": None if session_id is None else self._session_context(session_id),
        }

    def _session_context(self, session_id: str) -> dict[str, Any]:
        store = self._require_store()
        try:
            home = self.config.run_user_home()
        except ValueError as exc:
            raise LauncherRefusalError(503, ErrorCode.SESSION_UNAVAILABLE, f"{exc}.") from None
        path = transcript_path(home, str(self.config.project_root), session_id)
        with self._guard:
            row = store.get(KIND_SESSION, session_id)
            if row is not None and isinstance(row.document.get("history"), dict):
                return {
                    "session_id": session_id,
                    "present": path.is_file(),
                    "history": row.document["history"],
                }
            try:
                info: os.stat_result | None = path.lstat()
            except FileNotFoundError:
                info = None
            except OSError as exc:
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, f"The transcript cannot be read: {exc}."
                ) from None
            if info is not None and not stat.S_ISREG(info.st_mode):
                # Refused as found, never opened: a link, a FIFO or a device node (5.7).
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, "The transcript is not a regular file."
                )
            try:
                head = None if info is None else transcript_head(path)
            except (OSError, ValueError) as exc:
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, f"The transcript cannot be read: {exc}."
                ) from None
            if head is None:
                return {"session_id": session_id, "present": False, "history": None}
            history = HistoryHead(HistoryKind.PINNED_AT_ENROLLMENT, head.sha256, head.through)
            now = utc_now()
            with store.transaction():
                store.put(
                    KIND_SESSION,
                    session_id,
                    "pinned",
                    {
                        "history": history.to_dict(),
                        "pinned_at": format_time(now),
                        "bytes": head.size,
                        "entries": head.entries,
                    },
                    now,
                )
                self._append(
                    "session_enrolled",
                    session_id=session_id,
                    detail={
                        "kind": history.kind.value,
                        "sha256": head.sha256,
                        "through": head.through,
                        "bytes": head.size,
                        "entries": head.entries,
                    },
                )
        self.log.info("session %s enrolled, its history pinned (%s)", session_id, head.sha256)
        return {"session_id": session_id, "present": True, "history": history.to_dict()}

    def _require_store(self) -> LauncherStore:
        if self._store is None:
            raise RuntimeError("the launcher is not started")
        return self._store


# --- the check report (orbital-launcher check) ---------------------------------------------------


def check_report(config: LauncherConfig) -> tuple[bool, dict[str, Any]]:
    """What ``orbital-launcher check`` reports, and whether the launcher may start: the test
    profile, the record of qualification and which records apply, Landlock's ABI, the
    delegated cgroup, the owner, mode and digest of every protected path, and that none lies
    under the project root (S-LG2, D32)."""
    problems: list[str] = []
    try:
        config.check_placement()
        placement = "no protected path lies under the project root"
    except PlacementError as exc:
        placement = str(exc)
        problems.append(placement)
    probe = {
        **TOOL_ENVIRONMENT,
        "HOME": str(config.runtime_dir if config.runtime_dir.is_dir() else Path("/nonexistent")),
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_UPDATES": "1",
    }
    version = claude_version(config.claude_bin, probe)
    if version is None:
        problems.append(f"the pinned Claude Code at {config.claude_bin} reports no version")
    try:
        settings = read_managed_settings(config.managed_settings_path)
        settings_error = None
    except ValueError as exc:
        settings, settings_error = None, str(exc)
    if settings is None:
        problems.append(
            settings_error or f"there are no managed settings at {config.managed_settings_path}"
        )
    hooks = None if settings is None else settings.hook_settings_sha256
    try:
        records = load_qualification(config.qualification_file)
        qualification_error = None
    except QualificationError as exc:
        records, qualification_error = (), str(exc)
    if not config.trusted_signers_path.is_file():
        problems.append(f"there are no trusted signers at {config.trusted_signers_path}")
    try:
        home: str | None = str(config.run_user_home())
    except ValueError as exc:
        home = None
        problems.append(str(exc))
    abi = landlock_abi()
    if abi is None:
        problems.append("Landlock is not available on this kernel")
    report = {
        "service": LAUNCHER_SERVICE,
        "release": RELEASE,
        "release_copy": str(release_copy_dir()),
        "test_profile": config.test_profile,
        "project_root": str(config.project_root),
        "run_user": config.run_user,
        "run_user_home": home,
        "listener": f"{config.bind}:{config.port}",
        "exec_url": config.exec_url,
        "cgroup": _path_facts(config.cgroup),
        "allow_other_credential": config.allow_other_credential,
        "claude_code": version,
        "landlock_abi": abi,
        "managed_settings": {
            "path": str(config.managed_settings_path),
            "sha256": None if settings is None else settings.sha256,
            "hook_settings_sha256": hooks,
            "error": settings_error,
        },
        "qualification": {
            "path": str(config.qualification_file),
            "error": qualification_error,
            "records": [
                {**record.to_dict(), "void": record.void_reason(version, hooks)}
                for record in records
            ],
        },
        "protected_paths": {
            name: _path_facts(path) for name, path in config.protected_paths().items()
        },
        "placement": placement,
        "problems": problems,
    }
    return not problems, report


def binding_problems(decision: OperatorDecision, grant: DispatchGrant) -> list[str]:
    """What in an activation's dispatch differs from your signed decision (section 6.4, D28):
    the verdict and operation, the transition, engagement, thread, target, first task, the
    prompt (the brief), the deadline (never after the signed cutoff) and the context."""
    problems = []
    if decision.verdict is not DecisionVerdict.APPROVE or not decision.operation.is_transition:
        problems.append("operation")
    if decision.transition_id != grant.transition_id:
        problems.append("transition_id")
    if decision.engagement_id != grant.engagement_id:
        problems.append("engagement_id")
    source = decision.source
    if source is not None and source.codex_thread_id != grant.codex_thread_id:
        problems.append("codex_thread_id")
    target = decision.target
    if target is None or target.session_id != grant.session_id:
        problems.append("session_id")
    elif target.fresh != grant.fresh_session:
        problems.append("fresh_session")
    first = decision.first_task
    if first is None or first.task_id != grant.task_id:
        problems.append("task_id")
    elif grant.deadline_at > first.execution_cutoff_at:
        problems.append("deadline_at")
    if decision.brief_sha256 != grant.prompt_sha256 or decision.brief_bytes != grant.prompt_bytes:
        problems.append("prompt")
    context = decision.context
    if context is None or context.digest() != grant.context_sha256:
        problems.append("context")
    return problems


def stored_envelope(command: LauncherCommand) -> dict[str, Any]:
    """A command as the record keeps it: a ``start``'s prompt and tokens as digests only."""
    envelope = command.to_dict()
    if command.kind is not LauncherCommandKind.START:
        return envelope
    payload = command.payload
    envelope["payload"] = {
        "dispatch_id": payload.get("dispatch_id"),
        **{
            f"{name}_sha256": _text_digest(payload.get(name))
            for name in ("prompt", "exec_token", "control_token")
        },
        "keys": sorted(str(key) for key in payload),
    }
    return envelope


def script_interpreter(path: Path) -> str | None:
    """The interpreter a ``#!`` script names, or ``None`` for any other file."""
    try:
        with path.open("rb") as handle:
            head = handle.read(256)
    except OSError:
        return None
    if not head.startswith(b"#!"):
        return None
    line = head[2:].split(b"\n", 1)[0].strip()
    if not line:
        return None
    return line.split()[0].decode("utf-8", errors="replace")


def lost_delivery(kinds: set[str], basis: object) -> DeliveryOutcome:
    """A lost dispatch's delivery from its records (section 8.6, D32): admitted on an
    admission; not released when the bytes were never handed over, or, on a mode whose gate
    is shown failing closed, when no release and no response was recorded (its hook could not
    reach a launcher that was gone, and blocked); unknown otherwise."""
    if "admission" in kinds:
        return DeliveryOutcome.ADMITTED
    if "prompt_written" not in kinds:
        return DeliveryOutcome.NOT_RELEASED
    if "prompt_released" in kinds or "response_before_release" in kinds:
        return DeliveryOutcome.UNKNOWN
    if basis == QualificationBasis.GATE.value:
        return DeliveryOutcome.NOT_RELEASED
    return DeliveryOutcome.UNKNOWN


def _text_digest(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cgroup_relative(path: Path) -> str | None:
    """*path* as ``/proc/<pid>/cgroup`` names it (relative to the cgroup v2 root)."""
    try:
        return "/" + str(path.relative_to(CGROUP_ROOT))
    except ValueError:
        return None


def _skip_line(stream: Any) -> None:
    """Read and drop the rest of an over-long line."""
    while True:
        chunk = stream.readline(MAX_LINE_BYTES)
        if not chunk or chunk.endswith(b"\n"):
            return


def _elapsed_ms(call: GateCall) -> int:
    return int((time.monotonic() - call.received_monotonic) * 1000)


def _ended_state(row: ObjectRow | None) -> str:
    return STATE_CLOSED if row is not None and row.state == STATE_CLOSED else STATE_ENDED


def _write_file(path: Path, data: bytes, mode: int) -> None:
    """Replace *path* with *data* (owned by the launcher, *mode*)."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, mode)
    try:
        os.write(fd, data)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    temporary.replace(path)


def _receipt(
    command: LauncherCommand,
    state: ReceiptState,
    reason: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> CommandReceipt:
    return CommandReceipt(command.command_id, command.kind.value, state, reason, dict(detail or {}))


def _stamp(value: object) -> HostClockStamp:
    try:
        return HostClockStamp.from_dict(value)
    except ValueError as exc:
        raise LauncherRefusalError(
            400, ErrorCode.INVALID_REQUEST, f"The clock stamp is invalid: {exc}."
        ) from None


def _content(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """A command without its clock stamp, which every exchange renews."""
    return {key: value for key, value in envelope.items() if key != "clock"}


def _public(row: ObjectRow) -> dict[str, Any]:
    """A dispatch as ``GET /l1/dispatches/<id>`` shows it: the signed bytes stay in the
    record, named by their decision id."""
    document = dict(row.document)
    grant = dict(document.get("grant") or {})
    if grant.get("decision") is not None:
        grant["decision"] = "(signed bytes, kept)"
        grant["signature"] = "(kept)"
    document["grant"] = grant
    return {**row.to_dict(), "document": document}


def _path_facts(path: Path) -> dict[str, Any]:
    """Owner, mode and, for a regular file, the SHA-256 of a protected path."""
    facts: dict[str, Any] = {"path": str(path)}
    try:
        info = path.lstat()
    except OSError as exc:
        facts["error"] = exc.strerror or str(exc)
        return facts
    facts["uid"] = info.st_uid
    facts["gid"] = info.st_gid
    facts["mode"] = f"{stat.S_IMODE(info.st_mode):04o}"
    facts["type"] = (
        "symlink"
        if stat.S_ISLNK(info.st_mode)
        else "directory"
        if stat.S_ISDIR(info.st_mode)
        else "file"
        if stat.S_ISREG(info.st_mode)
        else "other"
    )
    if stat.S_ISREG(info.st_mode):
        digest = hashlib.sha256()
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(HASH_CHUNK):
                    digest.update(chunk)
            facts["sha256"] = digest.hexdigest()
        except OSError as exc:
            facts["error"] = exc.strerror or str(exc)
    return facts
