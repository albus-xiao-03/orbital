"""The launcher service, ``orbital-launcher serve`` in the launch sandbox (plan R1a 5.7, 6.4, 6.6,
7.4, 8.2, 8.6; D5, D8, D18, D23, D26, D28, D29, D30, D32).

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
process, recording each point with its bounds [L, U] (``freeze_late`` when the freeze's
confirmation cannot be shown before the deadline: its U past it). ``set_deadline`` (D30) moves
a running dispatch's deadline only through the extension's durable ``preparing`` record, the
exec service's prepare answer over the control path in hand before the launcher's fence (the
old deadline minus m by its bound) and the commit record; the exec service is then told of the
commit. Otherwise the extension is ``not_propagated`` and the old deadline holds; one still
preparing at a restart is ``not_propagated`` (``launcher_restarted``); the record is
``GET /l1/extensions/<decision id>`` (:mod:`deadline_keeper`). ``freeze`` and ``terminate``
are refused ``not_implemented`` and act on nothing.

``drain_session`` and ``revoke_drain`` carry out and revoke the host's authority to end a
source session (D33), each kept by its drain id. ``abort_transition`` (D27) freezes B, reads its
output to its end so far and refuses the abort when B's admission came first (``not_applied:
admitted``, B thawed after the cutoff and control rechecks); otherwise B is aborted, ended and
its delivery stated from evidence. Each is kept in its transition's record
(``GET /l1/transitions/<id>``).

``GET /l1/context`` describes what a session would load and its history head. A transcript
ORBITAL did not produce is pinned the first time it is described: that query is its
enrollment, and every later description returns the pinned head (section 6.4).

R2 (sections 7.2 and 8.1) adds the worker skill, by ``ORBITAL_WORKER_SKILL_SCOPE``.
``register_engagement`` answers with an engagement's worker plugin, which the host registers:
with ``engagement`` (the default) the launcher writes it from the release copy it runs from
into ``<state>/engagements/<E>/plugins/orbital/`` and records its per-file entries. It writes
it again with a new install id for a new release revision, and with its own install id when
its files no longer match the record, so the plugin holds exactly what was recorded, and
signed, again; never while a live run carries it. With ``external``, ``enroll_skill`` records
an installation you enrol once it lies outside the project tree, the run user can change
nothing of it and it is laid out as the plugin; with ``off`` there is no worker skill, as in
R1a. Before every launch the plugin a run carries is hashed as an exact set and compared with
its record (``skill_files_changed``). An activation carries the engagement's plugin, whose
entry your signed ``context.skills`` must list exactly (``context_changed`` when it would load
unsigned, ``skill_files_changed`` for another installation); its release binds the session to
that install id, and the session's ordinary tasks carry the plugin only while it is still the
engagement's. A run that carries it is launched with ``--plugin-dir``, the directory in its
Landlock read list. At the run's end the labels installed, selected and invoked are recorded
(``skill_evidence``, and the dispatch document's ``worker_skill``).

R3 (plan R3 6.1 to 6.6) adds the interactive process: at most one, in a terminal the launcher
owns (:mod:`interactive_owner`). ``terminal_start`` and ``set_mode`` are checked at intake as a
``start`` is (the user configuration, the launch check, the session's transcript and the worker
plugin a start carries, each refused as R1a refuses it) and recorded ``applying``; the launch
loop then starts or ends the process, one at a time, and the owner's answer is the receipt.
Claude Code runs without print mode's flags in a PTY under R1a's confinement (section 5.7,
D23): its explicit environment with the terminal's marker and ``TERM``, its Landlock rules with
``/dev/tty`` as a device, its per-launch link removed once it has started, and the backstop on
the programs in its cgroup. Its hooks reach its process gate, and a change the gate does not
authorize freezes it. ``terminal_input`` and ``terminal_resize`` go through the terminal's
arbiter, applied only within ten seconds of the host's record of them by the time bound. While
a terminal is live or queued, or the last one's cgroup is not found empty, no print dispatch
opens or starts (``slot_busy``) and no stand-in starts. A terminal's facts and its turns are
``terminal`` and ``turn`` records. At a restart the terminal a previous instance left ended
with it, and the terminal commands it left ``applying`` are answered. The hello carries the
terminal's facts, ``/l1/terminals/<id>/output`` and ``/screen`` read it, and under the test
profile ``POST /l1/test/writer`` takes its writer role.
"""

from __future__ import annotations

import array
import contextlib
import fcntl
import hashlib
import logging
import os
import queue
import re
import secrets
import stat
import subprocess
import sys
import termios
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.installation.skill_installer import (
    WORKER_INVOCATION,
    SkillSource,
    compare_installation,
    inspect_installation,
    load_source,
    render_installation,
)
from orbital_core.bridges.installation.utils import InstallationError, write_tree
from orbital_core.bridges.models.admission_record import AdmissionRecord, AdmissionSource
from orbital_core.bridges.models.decision_context import (
    MANAGED_HOOKS,
    DecisionContext,
    HistoryHead,
    HistoryKind,
    SkillEntry,
)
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
from orbital_core.bridges.models.operator_decision import DecisionOperation, OperatorDecision
from orbital_core.bridges.models.skill_installation import (
    MAX_HELLO_PLUGINS,
    PLUGIN_SCOPES,
    WORKER_SKILL,
    SkillAgent,
    SkillScope,
    WorkerPlugin,
    WorkerSkillAnswer,
    WorkerSkillFacts,
    check_absolute_path,
)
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
    new_id,
    parse_time,
    utc_now,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillScope
from orbital_core.bridges.utils import (
    TOOL_ENVIRONMENT,
    ExclusiveLock,
    boot_clock_ns,
    decode_base64,
    make_non_dumpable,
)
from orbital_core.launcher import context_inspector, deadline_keeper
from orbital_core.launcher.admission_tracker import (
    ADMISSION,
    INIT,
    MAX_LINE_BYTES,
    RESPONSE_BEFORE_RELEASE,
    SESSION_MISMATCH,
    AdmissionTracker,
    TrackerEvent,
    classify_result,
    result_summary,
)
from orbital_core.launcher.context_inspector import Derivation
from orbital_core.launcher.control_server import ControlServer, LauncherRefusalError
from orbital_core.launcher.deadline_keeper import Extension
from orbital_core.launcher.exec_client import ControlError, control
from orbital_core.launcher.history_chain import (
    KIND_SESSION,
    STATE_PINNED,
    STATE_PRESERVED,
    TrustedHead,
    adopted_document,
    history_problem,
    pinned_document,
    preserved_document,
)
from orbital_core.launcher.interactive_owner import KIND as TERMINAL_KIND
from orbital_core.launcher.interactive_owner import (
    LAUNCH_FAILED,
    SLOT_BUSY,
    Answer,
    InputCommand,
    InteractiveOwner,
    InteractiveProcess,
    ModeCommand,
    ProcessCgroup,
    ResizeCommand,
    StartCommand,
    StartedProcess,
    TerminalFacts,
    TerminalStart,
)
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
from orbital_core.launcher.launcher_store import LauncherStore, LauncherStoreError, ObjectRow
from orbital_core.launcher.monitor_endpoints import TerminalReads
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
from orbital_core.launcher.quarantine import QuarantineError, RunAs, quarantine_tail
from orbital_core.launcher.session_gate import (
    ALLOW,
    CONFIG_CHANGE,
    CONTEXT,
    DIRECTORY_EVENTS,
    HOOK_SCRIPT,
    INIT_OTHER_SESSION,
    INSTRUCTIONS_LOADED,
    POST_TOOL_USE,
    PRE_COMPACT,
    PRE_TOOL_USE,
    SESSION_START,
    SUBAGENT_EVENTS,
    TIME,
    USER_PROMPT_SUBMIT,
    DispatchGate,
    GateAnswer,
    GateCall,
    GateServer,
    ReleaseFacts,
    ReleaseVerdict,
    block,
    event_detail,
)
from orbital_core.launcher.turn_tracker import KIND as TURN_KIND
from orbital_core.launcher.turn_tracker import TurnRecord, TurnTracker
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
from orbital_core.terminals.utils import DEFAULT_TERM, MARKER_VARIABLE, new_marker

LOG = logging.getLogger(__name__)

KIND_DISPATCH = "dispatch"
KIND_TRANSITION = "transition"
KIND_DRAIN = "drain"
KIND_EXTENSION = "extension"
KIND_QUARANTINE = "quarantine"
# An id the host's reconciliation read found never opened (section 8.6): never opened after.
KIND_TOMBSTONE = "tombstone"
STATE_NEVER_OPENED = "never_opened"
# R2 (sections 7.2 and 8.1): each engagement's worker plugin, kept by engagement id, and the
# worker skill each session's latest activation released with, kept by session id.
KIND_PLUGIN = "plugin"
KIND_SESSION_SKILL = "session_skill"
STATE_RECORDED = "recorded"
STATE_BOUND = "bound"
# The directories above an engagement's plugin are the launcher's own and 0711, so the run user
# reaches the plugin by its name and lists nothing else there; the plugin is readable by the
# run user, never writable.
PLUGIN_PARENT_MODE = 0o711
PLUGIN_DIRECTORY_MODE = 0o755
PLUGIN_FILE_MODE = 0o644
MAX_SKILL_PROBLEMS = 20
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
# A close_dispatch that carries your signed adoption (section 8.4 step 8).
ADOPTION_KEYS = frozenset({"dispatch_id", "adoption", "signature"})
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
# How long the prompt gate of an activation waits for init before it compares (print mode
# emits init before the gate; within the hook's answer time).
INIT_WAIT_SECONDS = 1.5
# The deliveries after which an activation that was not admitted is a closed attempt (D31):
# its additions to an existing target are quarantined. An unknown delivery is uncertain.
CLOSED_DELIVERIES = frozenset(
    {DeliveryOutcome.NOT_RELEASED.value, DeliveryOutcome.PROVIDER_ERROR.value}
)
DRAIN_KEYS = frozenset(
    {
        "drain_id",
        "transition_id",
        "session_id",
        "incarnation",
        "writer_generation",
        "authorization_epoch",
    }
)
REVOKE_KEYS = frozenset({"drain_id", "transition_id"})
ABORT_KEYS = frozenset({"transition_id", "dispatch_id", "incarnation"})
ABORT_ABORTED = "aborted"
ABORT_NOT_APPLIED = "not_applied"
ABORT_REASON = "transition_aborted"
# After an abort's freeze, how long the launcher waits for its reader to reach the end of what
# the process wrote before it.
ABORT_DRAIN_SECONDS = 2.0
ABORT_DRAIN_POLL_SECONDS = 0.02
# A drain record's states (GET /l1/transitions/<id>, document.drains).
DRAIN_APPLYING = "applying"
DRAIN_APPLIED = "applied"
DRAIN_NOT_APPLIED = "not_applied"
DRAIN_REVOKED = "revoked"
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
# The test profile's session stand-ins (IT-13c (f), (g)) and its hold of a command's application.
STANDIN_ARG = "--orbital-standin"
TEST_SESSION_KEYS = frozenset({"session_id", "op"})
TEST_SESSION_OPS = frozenset({"start", "restart", "takeover", "input", "stop"})
STANDIN_INPUT = b"an ordinary input from the fixture\n"
HOLD_POLL_SECONDS = 0.1
# R3 (plan R3 6.1, 6.6): the interactive process's command, R1a's without print mode's flags;
# the commands the launch loop applies to it; how long after the host recorded it a terminal
# command may still apply; the device its terminal is; the test profile's writer change.
TERMINAL_ARGS = LAUNCH_ARGS[LAUNCH_ARGS.index("--setting-sources") :]
TERMINAL_OPS = frozenset({LauncherCommandKind.TERMINAL_START, LauncherCommandKind.SET_MODE})
WINDOW_NS = 10_000_000_000
WINDOW_PASSED = "window_passed"
TERMINAL_DEVICE = Path("/dev/tty")
TEST_WRITER_KEYS = frozenset({"terminal_id"})

_Effect = Callable[[], None]


@dataclass(frozen=True, slots=True)
class _Prepared:
    """What an activation's start derived before its launch."""

    context: DecisionContext
    derivation: Derivation
    system_prompt: str | None
    trusted: TrustedHead | None


@dataclass(frozen=True, slots=True)
class _LaunchPlugin:
    """The worker plugin a run carries (R2 section 8.1): the launcher's record, and the
    ``SKILL.md`` text its check before the launch read."""

    record: WorkerPlugin
    skill_text: str


@dataclass(slots=True)
class _TerminalOp:
    """A ``terminal_start`` or ``set_mode`` for the launch loop: its command, the request
    parsed at intake, the worker plugin a start carries, and *done*, set once its receipt is
    recorded."""

    command: LauncherCommand
    request: StartCommand | ModeCommand
    plugin: _LaunchPlugin | None
    done: threading.Event = field(default_factory=threading.Event)


@dataclass(slots=True)
class _TerminalLaunch:
    """What the launcher keeps of the live terminal's launch for R1a's confinement (section
    5.7): its launch directory, whose per-launch link it removes once the process has started;
    the process it started (its pid, its command line then, and when); and the programs the
    backstop has looked at."""

    terminal_id: str
    exec_dispatch_id: str
    session_id: str
    directory: LaunchDirectory
    pid: int
    started: float
    root_cmdline: tuple[str, ...] | None
    link_retired: bool = False
    checked: dict[int, tuple[str, ...]] = field(default_factory=dict)


class ExecIdentity(Protocol):
    """What a launch's environment names of the process's executor dispatch (section 7.4): a
    dispatch's run, or a terminal's start, whose dispatch is its executor dispatch."""

    @property
    def exec_token(self) -> str: ...

    @property
    def dispatch_id(self) -> str: ...


class _TerminalCgroups:
    """The interactive owner's cgroups (plan R3 6.1): R1a's, each named by its terminal's id,
    made and found under the process owner's parent."""

    def __init__(self, owner: ProcessOwner) -> None:
        self._owner = owner

    def create(self, name: str) -> Cgroup:
        return self._owner.create_cgroup(name)

    def find(self, name: str) -> Cgroup:
        return Cgroup(self._owner.cgroup_parent / (CGROUP_PREFIX + name))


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
        plugin: _LaunchPlugin | None = None,
    ) -> None:
        self.grant = grant
        self.command_id = command_id
        self.prompt: bytes | None = prompt
        self.exec_token = exec_token
        self.control_token = control_token
        self.basis = basis
        self.lock = threading.RLock()
        # R2 section 8.1: the worker plugin the run carries, and where the session's transcript
        # ended when it was launched (the run's skill expansions are read from there).
        self.plugin = plugin
        self.transcript_offset = 0
        self.gate = DispatchGate(
            grant, run_uid, plugin_dir=None if plugin is None else plugin.record.plugin_dir
        )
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
        # The bounds when the kernel confirmed the first freeze (``freeze_late``, section 6.6).
        self.freeze_instant: BoundedInstant | None = None
        self.failure: tuple[ErrorCode, str] | None = None
        self.deadline_action = False
        # The deadline enforced (section 6.6): the grant's until an extension's commit record
        # moves it, before the fence (D30); the extension preparing now, one at a time.
        self.deadline_ns = to_unix_ns(grant.deadline_at)
        self.extending: str | None = None
        self.step_cause: str | None = None
        self.lost_since: float | None = None
        self.stderr_tail: deque[bytes] = deque()
        self.stderr_size = 0
        self.exit_code: int | None = None
        self.readers: list[threading.Thread] = []
        self.checked: dict[int, tuple[str, ...]] = {}
        self.early_response = False
        self.finishing = False
        # An activation's signed context, its derivation at the start, the signed pieces it
        # receives as text, and an existing target's trusted head at the start.
        self.context: DecisionContext | None = None
        self.derivation: Derivation | None = None
        self.system_prompt: str | None = None
        self.trusted: TrustedHead | None = None
        # A difference found after the release (context_changed_after_release), and whether
        # the launcher recorded the admission or applied an abort.
        self.context_refused: str | None = None
        self.admission_recorded = False
        self.aborted = False
        # An abort's freeze while it decides (the kernel's only: gates and token untouched).
        self.held: str | None = None
        # The start-up allowance passed with no response (section 8.4 step 5), and an existing
        # session a rejected native /resume named, its additions quarantined at the end (D31).
        self.allowance_passed = False
        self.resumed_other: str | None = None
        # The output reader's progress, read after a freeze: complete lines handled, and
        # whether it waits for more (plain values, written by the reader alone).
        self.stdout_lines = 0
        self.stdout_waiting = False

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


class StandIn:
    """The test profile's live process for a session (plan R1a 11.2, IT-13c (f) and (g)): R3's
    terminal stands here as the fake CLI's persistent mode, launched on the main loop in a
    cgroup of its own, as the run user. Its incarnation and writer generation are what a drain
    of the session must name: ``takeover`` advances the generation of the same process,
    ``restart`` starts a new incarnation."""

    def __init__(self, session_id: str, writer_generation: int) -> None:
        self.standin_id = new_id()
        self.session_id = session_id
        self.writer_generation = writer_generation
        self.launched: Launched | None = None
        self.directory: LaunchDirectory | None = None
        self.error: str | None = None
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.ended = False
        self.exit_confirmed: bool | None = None

    @property
    def live(self) -> bool:
        return self.launched is not None and not self.ended

    def facts(self) -> dict[str, Any]:
        """The session's process as ``/l1/context?session=`` reports it."""
        incarnation = None if self.launched is None else self.launched.incarnation.to_dict()
        return {
            "turn_running": False,
            "standin": True,
            "standin_id": self.standin_id,
            "incarnation": incarnation,
            "writer_generation": self.writer_generation,
        }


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
        self._runs_lock = threading.Lock()
        self._runs: dict[str, DispatchRun] = {}
        self._launches: queue.Queue[DispatchRun | StandIn | _TerminalOp] = queue.Queue()
        self._standins: dict[str, StandIn] = {}
        self._generations: dict[str, int] = {}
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
        # R2 section 8.1: the worker skill's sources in the release copy, read at the start.
        self._worker_skill: SkillSource | None = None
        self._worker_skill_problem: str | None = "the launcher has not started"
        # R3 (plan R3 6.1): the interactive owner and its reads, made at the start; the terminal
        # start or end queued for the launch loop; the live terminal's launch; the terminal whose
        # start carried an engagement's plugin, with that engagement's id.
        self._terminals: InteractiveOwner | None = None
        self._terminal_reads: TerminalReads | None = None
        self._terminal_op: _TerminalOp | None = None
        self._terminal_launch: _TerminalLaunch | None = None
        self._terminal_plugin: tuple[str, str] | None = None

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
        self._worker_skill, self._worker_skill_problem = _load_worker_skill()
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
        self._start_terminals(self._owner, swept)
        lost = self._reconcile_previous(swept)
        self._reconcile_extensions()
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
                "worker_skill_scope": config.worker_skill_scope.value,
                "worker_skill_revision": (
                    None if self._worker_skill is None else self._worker_skill.revision
                ),
                "worker_skill_problem": self._worker_skill_problem,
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
                    item = self._launches.get(timeout=0.2)
                except queue.Empty:
                    continue
                if isinstance(item, StandIn):
                    self._launch_standin(item)
                elif isinstance(item, _TerminalOp):
                    self._run_terminal_op(item)
                else:
                    self._launch_run(item)
        finally:
            self._loop_running.clear()
            self._drain_launches()
            self._loop_stopped.set()

    def _drain_launches(self) -> None:
        """Refuse every launch still queued: the launcher is stopping."""
        while True:
            try:
                item = self._launches.get_nowait()
            except queue.Empty:
                return
            if isinstance(item, StandIn):
                item.error = "the launcher is stopping"
                item.ready.set()
            elif isinstance(item, _TerminalOp):
                stopping = LaunchError("helper", "the launcher is stopping")
                self._finish_terminal_op(item, self._terminal_launch_failed(stopping))
            else:
                self._launch_failed(item, LaunchError("helper", "the launcher is stopping"))

    def stop(self) -> None:
        """Stop serving and release everything (idempotent). No process outlives it: every
        dispatch cgroup is killed first, and the terminal's process ended."""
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
        terminals = self._terminals
        if terminals is not None and not terminals.stop():
            self.log.warning("the terminal's process could not be confirmed ended")
        with self._runs_lock:
            standins = list(self._standins.values())
        for standin in standins:
            self._end_standin(standin, "launcher_stopping")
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
            "store": store.condition(),
            "worker_skill": self._worker_skill_facts().to_dict(),
            # R3 (plan R3 6.1): the live terminal's facts, else the last one's, else null.
            "terminal": self._terminal_facts(),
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
        store = self._require_store()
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
            "store": store.probe(),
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
        op: _TerminalOp | None = None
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
            elif command.kind in TERMINAL_OPS:
                receipt, op = self._begin_terminal(command)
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
            if op is not None:
                # The slot is the op's from here: intake refuses another until it is done.
                self._terminal_op = op
                self._launches.put(op)
        if closed is not None:
            self._dispatch_closed(closed)
        if run is not None:
            run.launch_done.wait(START_WAIT_SECONDS)
        if op is not None:
            op.done.wait(START_WAIT_SECONDS)
        if run is not None or op is not None:
            row = store.command(command.command_id)
            if row is not None:
                return {"boot_ns": self._boot(), "receipt": row.receipt}
        return {"boot_ns": self._boot(), "receipt": receipt.to_dict()}

    def _apply(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        if command.kind is LauncherCommandKind.OPEN_DISPATCH:
            return self._open_dispatch(command)
        if command.kind is LauncherCommandKind.CLOSE_DISPATCH:
            return self._close_dispatch(command)
        if command.kind is LauncherCommandKind.DRAIN_SESSION:
            return self._drain_session(command)
        if command.kind is LauncherCommandKind.REVOKE_DRAIN:
            return self._revoke_drain(command)
        if command.kind is LauncherCommandKind.ABORT_TRANSITION:
            return self._abort_transition(command)
        if command.kind is LauncherCommandKind.SET_DEADLINE:
            return self._set_deadline(command)
        if command.kind is LauncherCommandKind.REGISTER_ENGAGEMENT:
            return self._register_engagement(command)
        if command.kind is LauncherCommandKind.ENROLL_SKILL:
            return self._enroll_skill(command)
        if command.kind is LauncherCommandKind.TERMINAL_INPUT:
            return self._terminal_input(command), None
        if command.kind is LauncherCommandKind.TERMINAL_RESIZE:
            return self._terminal_resize(command), None
        return _receipt(command, ReceiptState.REFUSED, "not_implemented"), None

    def _open_dispatch(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        store = self._require_store()
        try:
            grant = DispatchGrant.from_dict(command.payload)
        except ValueError as exc:
            return _receipt(
                command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)}
            ), None
        if store.get(KIND_TOMBSTONE, grant.dispatch_id) is not None:
            # The host reconciled this id as never opened (section 8.6): an opening still in
            # flight then is refused, so no dispatch opens behind the host's back.
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "dispatch_tombstoned",
                {"dispatch_id": grant.dispatch_id},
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
        holder = self._terminal_holder()
        if holder is not None:
            # No print dispatch opens while an interactive process holds the slot (plan R3 6.1).
            return _receipt(command, ReceiptState.REFUSED, "slot_busy", holder), None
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
            if grant.transition_id is not None:
                self._transition_update(grant.transition_id, now, dispatch_id=grant.dispatch_id)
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
        if set(payload) == ADOPTION_KEYS and is_uuid(dispatch_id):
            return self._close_adopted(command, str(dispatch_id))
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
            with store.transaction():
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
            self._retire_unresolved(existing)

        return _receipt(command, ReceiptState.APPLIED, None, detail), effect

    def _close_adopted(
        self, command: LauncherCommand, dispatch_id: str
    ) -> tuple[CommandReceipt, _Effect | None]:
        """``close_dispatch`` with your signed adoption (section 8.4 step 8, ``--as adopt``):
        an activation left uncertain closes without quarantine, and its session's trusted
        head is re-pinned at the transcript as it now is, what the attempt may have added
        included, as the decision you signed shows it. Refused with nothing changed unless
        the signature verifies, the decision is of the current authorization epoch and
        selects exactly that session at exactly the transcript's current head, and the
        attempt is an activation whose process ended unadmitted, its delivery unknown. Once
        closed, a repeat is applied only if the session holds the head adopted."""
        store = self._require_store()
        existing = store.get(KIND_DISPATCH, dispatch_id)
        if existing is None:
            return _receipt(
                command, ReceiptState.REFUSED, "dispatch_unknown", {"dispatch_id": dispatch_id}
            ), None
        payload = command.payload
        try:
            raw = decode_base64(payload.get("adoption"), "the adoption", limit=MAX_DECISION_BYTES)
            checked = check_signed_decision(
                raw,
                str(payload.get("signature") or ""),
                trusted_signers=self.config.trusted_signers_path,
                ssh_keygen=self.config.ssh_keygen,
                now=self._host_now(),
                skew=timedelta(seconds=self.config.clock_skew_seconds),
            )
            grant = DispatchGrant.from_dict(existing.document.get("grant"))
        except DecisionCheckError as exc:
            return _refused(command, exc.code, exc.message), None
        except ValueError as exc:
            return _refused(command, ErrorCode.DECISION_INVALID, str(exc)), None
        decision = checked.decision
        lease = self._lease
        if lease is None or lease["authorization_epoch"] != decision.authorization_epoch:
            return _refused(
                command,
                ErrorCode.EPOCH_SUPERSEDED,
                f"the adoption belongs to authorization epoch {decision.authorization_epoch}, "
                "not the current one",
            ), None
        problem = adoption_problem(decision, grant, existing.document)
        if problem is not None:
            return _refused(command, ErrorCode.DECISION_MISMATCH, problem), None
        with self._runs_lock:
            run = self._runs.get(dispatch_id)
        if (run is not None and run.live) or self._session_process(grant.session_id):
            return _refused(
                command, ErrorCode.SESSION_UNAVAILABLE, "a process still holds the session"
            ), None
        try:
            home = self.config.run_user_home()
            head = transcript_head(
                transcript_path(home, str(self.config.project_root), grant.session_id)
            )
        except (OSError, ValueError) as exc:
            return _refused(
                command, ErrorCode.SESSION_UNAVAILABLE, f"the transcript cannot be read: {exc}"
            ), None
        signed = decision.context.history if decision.context is not None else None
        if (
            head is None
            or signed is None
            or (head.sha256, head.through) != (signed.sha256, signed.through)
        ):
            return _refused(
                command,
                ErrorCode.HISTORY_MISMATCH,
                "the transcript is not at the head your adoption pins",
            ), None
        detail = {
            "dispatch_id": dispatch_id,
            "state": STATE_CLOSED,
            "adopted_by": decision.decision_id,
        }
        if existing.state == STATE_CLOSED:
            trusted = TrustedHead.from_row(store.get(KIND_SESSION, grant.session_id))
            if (
                trusted is not None
                and trusted.covers(head)
                and trusted.history.kind is HistoryKind.PINNED_AT_ENROLLMENT
            ):
                return _receipt(command, ReceiptState.APPLIED, None, detail), None
            return _refused(
                command,
                ErrorCode.HISTORY_MISMATCH,
                "the attempt was closed before, what it added not adopted",
            ), None
        now = utc_now()

        def effect() -> None:
            with store.transaction():
                current = store.get(KIND_DISPATCH, existing.object_id)
                document = dict(existing.document if current is None else current.document)
                document["closed_at"] = format_time(now)
                document["closed_by"] = command.command_id
                document["state_at_close"] = existing.state if current is None else current.state
                document["adopted_by"] = decision.decision_id
                store.put(KIND_DISPATCH, existing.object_id, STATE_CLOSED, document, now)
                previous = store.get(KIND_SESSION, grant.session_id)
                pinned = adopted_document(previous, head, dispatch_id, decision.decision_id, now)
                store.put(KIND_SESSION, grant.session_id, STATE_PINNED, pinned, now)
            self._append(
                "dispatch_closed",
                dispatch_id=dispatch_id,
                transition_id=grant.transition_id,
                detail={"command_id": command.command_id, "adopted_by": decision.decision_id},
            )
            self._append(
                "session_adopted",
                dispatch_id=dispatch_id,
                transition_id=grant.transition_id,
                session_id=grant.session_id,
                detail={
                    "decision_id": decision.decision_id,
                    "kind": HistoryKind.PINNED_AT_ENROLLMENT.value,
                    "sha256": head.sha256,
                    "through": head.through,
                    "bytes": head.size,
                    "entries": head.entries,
                },
            )
            self.log.info(
                "session %s adopted as it is (decision %s, attempt %s)",
                grant.session_id,
                decision.decision_id,
                dispatch_id,
            )

        return _receipt(command, ReceiptState.APPLIED, None, detail), effect

    # --- A's drain (section 8.4 step 2a, D33) -----------------------------------------------

    def _drain_session(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        """End the source session's process for a transition the host authorized. In print
        mode no process of the session runs between its tasks (section 8.4 step 3): the drain
        applies at once with the launch side's exit ``none_live``, unless a dispatch of the
        session is running (``stale_fence``: the host's authority came before that turn ended)
        or the drain belongs to an earlier authorization epoch (``epoch_superseded``). The
        drain's record is kept by its id, so a copy under another command id is answered from
        it."""
        store = self._require_store()
        payload = command.payload
        drain_id = payload.get("drain_id")
        transition_id = payload.get("transition_id")
        session_id = payload.get("session_id")
        epoch = payload.get("authorization_epoch")
        incarnation = payload.get("incarnation")
        generation = payload.get("writer_generation")
        if (
            set(payload) != DRAIN_KEYS
            or not is_uuid(drain_id)
            or not is_uuid(transition_id)
            or not is_uuid(session_id)
            or not is_epoch(epoch)
            or (incarnation is not None and not isinstance(incarnation, Mapping))
            or (
                generation is not None
                and (isinstance(generation, bool) or not isinstance(generation, int))
            )
        ):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {
                    "message": "drain_session carries the drain, transition and session ids, the "
                    "incarnation, the writer generation and the authorization epoch"
                },
            ), None
        existing = store.get(KIND_DRAIN, str(drain_id))
        if existing is not None:
            if existing.document.get("transition_id") != transition_id:
                return _receipt(
                    command, ReceiptState.REFUSED, "drain_conflict", {"drain_id": drain_id}
                ), None
            return _drain_receipt(command, existing.document), None
        now = utc_now()
        record: dict[str, Any] = {
            "drain_id": drain_id,
            "transition_id": transition_id,
            "session_id": session_id,
            "state": DRAIN_APPLIED,
            "reason": None,
            "launch_exit": "none_live",
            "incarnation": incarnation,
            "writer_generation": generation,
            "authorization_epoch": epoch,
            "command_id": command.command_id,
            "begun_at": format_time(now),
            "ended_at": format_time(now),
        }
        lease = self._lease
        running = [
            run.dispatch_id for run in self._live_runs() if run.grant.session_id == session_id
        ]
        standin = self._standin_of(str(session_id))
        if lease is None or lease["authorization_epoch"] != epoch:
            record.update(state=DRAIN_NOT_APPLIED, reason="epoch_superseded", launch_exit=None)
        elif running:
            record.update(
                state=DRAIN_NOT_APPLIED, reason="stale_fence", launch_exit=None, running=running[0]
            )
        elif standin is not None:
            facts = standin.facts()
            if (incarnation, generation) != (facts["incarnation"], facts["writer_generation"]):
                # Another incarnation or writer holds the session now (a restart, a takeover):
                # the host's authority came before it.
                record.update(
                    state=DRAIN_NOT_APPLIED,
                    reason="stale_fence",
                    launch_exit=None,
                    standin=standin.standin_id,
                )
            else:
                record.update(
                    state=DRAIN_APPLYING,
                    launch_exit=None,
                    ended_at=None,
                    standin=standin.standin_id,
                )
        elif incarnation is not None:
            # The process the host's authority named no longer runs here.
            record.update(state=DRAIN_NOT_APPLIED, reason="stale_fence", launch_exit=None)

        def effect() -> None:
            self._put_drain(record, now, begun=True)
            if standin is not None and record["state"] == DRAIN_APPLYING:
                self._spawn(self._apply_drain, dict(record), standin, command.command_id)

        return _drain_receipt(command, record), effect

    def _revoke_drain(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        """Revoke a drain by its id (section 6.6, case 1). A drain never received is recorded
        ``revoked`` for good, so every later copy of it is refused by its id; a drain already
        recorded keeps its record, which answers."""
        store = self._require_store()
        payload = command.payload
        drain_id = payload.get("drain_id")
        transition_id = payload.get("transition_id")
        if set(payload) != REVOKE_KEYS or not is_uuid(drain_id) or not is_uuid(transition_id):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {"message": "revoke_drain carries exactly the drain's and the transition's ids"},
            ), None
        existing = store.get(KIND_DRAIN, str(drain_id))
        if existing is not None:
            if existing.document.get("transition_id") != transition_id:
                return _receipt(
                    command, ReceiptState.REFUSED, "drain_conflict", {"drain_id": drain_id}
                ), None
            return _drain_receipt(command, existing.document, revoking=True), None
        now = utc_now()
        record: dict[str, Any] = {
            "drain_id": drain_id,
            "transition_id": transition_id,
            "session_id": None,
            "state": DRAIN_REVOKED,
            "reason": "drain_revoked",
            "launch_exit": None,
            "incarnation": None,
            "writer_generation": None,
            "authorization_epoch": None,
            "command_id": command.command_id,
            "begun_at": None,
            "ended_at": format_time(now),
        }

        def effect() -> None:
            self._put_drain(record, now, begun=False)

        return _drain_receipt(command, record, revoking=True), effect

    def _apply_drain(self, record: dict[str, Any], standin: StandIn, command_id: str) -> None:
        """A drain of a live stand-in, after its ``drain_begun`` record: held while the test
        profile's hold names it, then the process ended by its cgroup and the drain recorded
        ``applied``, the launch side's exit confirmed only on the kernel's ``populated 0``."""
        drain_id = str(record["drain_id"])
        while self._held(LauncherCommandKind.DRAIN_SESSION.value, drain_id):
            if self._stopping.wait(HOLD_POLL_SECONDS):
                return  # the drain stays applying; the next start settles it by the sweep
        confirmed = self._end_standin(standin, "drain")
        now = utc_now()
        done = {
            **record,
            "state": DRAIN_APPLIED,
            "launch_exit": "exit_confirmed" if confirmed else "exit_unknown",
            "ended_at": format_time(now),
        }
        store = self._require_store()
        with store.transaction():
            self._put_drain(done, now, begun=False)
            store.update_receipt(command_id, _drain_applied_receipt(command_id, done), now)

    # --- extensions (section 6.6, D30; deadline_keeper) ---------------------------------------

    def _set_deadline(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        """``set_deadline``: a live dispatch's deadline extended only through the extension's
        durable ``preparing`` record, the exec service's prepare answer before the launcher's
        fence, and the commit record (:mod:`deadline_keeper`). A copy under another command id
        is answered from the extension's record, by its decision id."""
        store = self._require_store()
        try:
            extension = Extension.from_payload(command.payload)
        except ValueError as exc:
            return _receipt(
                command, ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)}
            ), None
        existing = store.get(KIND_EXTENSION, extension.decision_id)
        if existing is not None:
            if not extension.same_as(existing.document):
                return _receipt(
                    command,
                    ReceiptState.REFUSED,
                    "extension_conflict",
                    {"decision_id": extension.decision_id},
                ), None
            return deadline_keeper.receipt(command.command_id, existing.document), None
        with self._runs_lock:
            run = self._runs.get(extension.dispatch_id)
        boot = self._boot()
        reason: str | None = None
        if run is None or not run.live or run.launched is None:
            # Past the fence (its deadline action began, the run since ended or not):
            # ``deadline_reached``; otherwise the dispatch is simply not running.
            acted = self._deadline_acted(extension.dispatch_id, run)
            reason = "deadline_reached" if acted else "not_running"
        else:
            with run.lock:
                if run.extending is not None:
                    reason = ErrorCode.EXTENSION_PENDING.value
                elif extension.old_ns != run.deadline_ns:
                    reason = "deadline_mismatch"
                else:
                    reached = self._time.reached(
                        run.deadline_ns, boot + WATCH_AHEAD_NS, self.config.freeze_margin_ns
                    )
                    if reached is None:
                        reason = ErrorCode.TIME_BOUND_UNAVAILABLE.value
                    elif reached or run.deadline_action:
                        reason = "deadline_reached"
                    else:
                        run.extending = extension.decision_id
        now = utc_now()
        state = deadline_keeper.PREPARING if reason is None else deadline_keeper.REFUSED
        record = extension.record(command.command_id, state, reason, self._time.instant(boot), now)

        def effect() -> None:
            store.put(KIND_EXTENSION, extension.decision_id, state, dict(record), now)
            self._append(
                "extension_received" if reason is None else "extension_refused",
                dispatch_id=extension.dispatch_id,
                detail={**extension.fields(), "reason": reason},
            )
            if run is not None and reason is None:
                self._spawn(self._extend, run, extension, command.command_id)

        return deadline_keeper.receipt(command.command_id, record), effect

    def _deadline_acted(self, dispatch_id: str, run: DispatchRun | None) -> bool:
        """Whether *dispatch_id*'s deadline action began: its run's flag while the run is
        known, else its records (new work closed or the freeze requested for the deadline)."""
        if run is not None:
            with run.lock:
                if run.deadline_action:
                    return True
        records = self._require_store().records(
            dispatch_id=dispatch_id, kinds=("work_closed", "freeze_requested"), limit=50
        )
        return any(
            (record.detail.get("cause") or record.detail.get("reason")) == "deadline"
            for record in records
        )

    def _extend(self, run: DispatchRun, extension: Extension, command_id: str) -> None:
        """After the ``preparing`` record: the prepare over the control path, then, under the
        run's lock, the commit record and the new effective deadline only with the exec
        service's answer in hand still before the fence, else ``not_propagated``; then the
        commit notice. Whatever fails, the run is no longer marked as extending (its deadline
        moved only with a durable commit record; a record left ``preparing`` becomes
        ``not_propagated`` at the next start)."""
        try:
            self._prepare_and_commit(run, extension, command_id)
        finally:
            with run.lock:
                if run.extending == extension.decision_id:
                    run.extending = None

    def _prepare_and_commit(self, run: DispatchRun, extension: Extension, command_id: str) -> None:
        store = self._require_store()
        with store.transaction():
            # Waits out the command's transaction: the preparing record is committed before
            # anything is sent, or (that transaction undone) nothing is sent at all.
            row = store.get(KIND_EXTENSION, extension.decision_id)
        if row is None or row.state != deadline_keeper.PREPARING:
            with run.lock:
                if run.extending == extension.decision_id:
                    run.extending = None
            return
        margin = self.config.freeze_margin_ns
        left = self._time.seconds_left(run.deadline_ns, self._boot() + WATCH_AHEAD_NS, margin)
        timeout = deadline_keeper.prepare_timeout(left)
        answer: dict[str, Any] | None = None
        # Whole milliseconds: the store's canonical JSON takes no floats.
        prepare: dict[str, Any] = {"timeout_ms": None if timeout is None else int(timeout * 1000)}
        reason: str | None = None
        if timeout is None:
            reason = "fence_reached"
        else:
            try:
                answer = deadline_keeper.exchange(
                    self.config.exec_url,
                    run.control_token,
                    deadline_keeper.PREPARE,
                    extension,
                    timeout=timeout,
                    fault=self._control_fault(deadline_keeper.PREPARE),
                )
            except ControlError as exc:
                reason = "prepare_unanswered"
                prepare["error"] = str(exc)
        if answer is not None:
            prepare.update(prepared=answer.get("prepared"), reason=answer.get("reason"))
            if answer.get("prepared") is not True:
                reason = f"prepare_refused:{answer.get('reason') or 'unknown'}"
        boot = self._boot()
        now = utc_now()
        with run.lock:
            committed = False
            if reason is None:
                reached = self._time.reached(run.deadline_ns, boot + WATCH_AHEAD_NS, margin)
                if (
                    run.deadline_action
                    or reached is not False
                    or run.deadline_ns != extension.old_ns
                ):
                    reason = "fence_reached"
                else:
                    committed = True
            state = deadline_keeper.APPLIED if committed else deadline_keeper.NOT_PROPAGATED
            instant = self._time.instant(boot)
            row = store.get(KIND_EXTENSION, extension.decision_id)
            record = {
                **(row.document if row is not None else {}),
                "state": state,
                "reason": reason,
                "prepare": prepare,
                "committed": None if not committed or instant is None else instant.to_dict(),
                "decided_at": format_time(now),
            }
            # The commit record is durable before the run works past the old deadline.
            with store.transaction():
                store.put(KIND_EXTENSION, extension.decision_id, state, record, now)
                store.update_receipt(
                    command_id, deadline_keeper.receipt(command_id, record).to_dict(), now
                )
            if committed:
                run.deadline_ns = extension.new_ns
            run.extending = None
        self._note(
            run,
            "extension_applied" if committed else "extension_not_propagated",
            {**extension.fields(), "reason": reason},
        )
        if committed:
            self._update_row(run, effective_deadline_at=format_time(extension.new_deadline))
            self._notify_commit(run, extension)

    def _notify_commit(self, run: DispatchRun, extension: Extension) -> None:
        """The commit notice over the control path; its fate is kept in the record (the exec
        service works past the old deadline only with it in hand before its own fence)."""
        notice: dict[str, Any]
        try:
            answer = deadline_keeper.exchange(
                self.config.exec_url,
                run.control_token,
                deadline_keeper.COMMIT,
                extension,
                fault=self._control_fault(deadline_keeper.COMMIT),
            )
        except ControlError as exc:
            notice = {"delivered": False, "error": str(exc)}
        else:
            notice = {
                "delivered": True,
                "adopted": answer.get("adopted"),
                "reason": answer.get("reason"),
            }
        store = self._require_store()
        now = utc_now()
        with store.transaction():
            row = store.get(KIND_EXTENSION, extension.decision_id)
            if row is not None:
                notice["at"] = format_time(now)
                store.put(
                    KIND_EXTENSION,
                    extension.decision_id,
                    row.state,
                    {**row.document, "notice": notice},
                    now,
                )
        self._note(run, "extension_notice", {"decision_id": extension.decision_id, **notice})

    def _control_fault(self, operation: str) -> str | None:
        """The test profile's loss of an extension message (its hold file names the operation
        and ``drop`` or ``drop_answer``; IT-15b's fixtures)."""
        path = self.config.test_hold_path
        if not self.config.test_profile or path is None:
            return None
        try:
            words = path.read_text(encoding="utf-8").split()
        except OSError:
            return None
        if len(words) == 2 and words[0] == operation and words[1] in deadline_keeper.FAULTS:
            return words[1]
        return None

    def _reconcile_extensions(self) -> None:
        """At start: an extension still ``preparing`` wrote no commit, and its run ended with
        the previous incarnation: ``not_propagated`` (``launcher_restarted``), its command's
        receipt with it."""
        store = self._require_store()
        now = utc_now()
        for row in store.objects(KIND_EXTENSION, states=(deadline_keeper.PREPARING,)):
            record = {
                **row.document,
                "state": deadline_keeper.NOT_PROPAGATED,
                "reason": "launcher_restarted",
                "decided_at": format_time(now),
            }
            command_id = str(record.get("command_id"))
            with store.transaction():
                store.put(
                    KIND_EXTENSION, row.object_id, deadline_keeper.NOT_PROPAGATED, record, now
                )
                if store.command(command_id) is not None:
                    store.update_receipt(
                        command_id, deadline_keeper.receipt(command_id, record).to_dict(), now
                    )
            self._append(
                "extension_not_propagated",
                dispatch_id=str(record.get("dispatch_id")),
                detail={"decision_id": row.object_id, "reason": "launcher_restarted"},
            )

    def _held(self, kind: str, object_id: str) -> bool:
        """The test profile's hold (``ORBITAL_LAUNCHER_TEST_HOLD``): ``True`` while its file
        exists and names *kind* and, when it names ids, *object_id*."""
        path = self.config.test_hold_path
        if not self.config.test_profile or path is None:
            return False
        try:
            words = path.read_text(encoding="utf-8").split()
        except FileNotFoundError:
            return False
        except OSError as exc:
            self.log.warning("the test hold %s cannot be read: %s", path, exc)
            return False
        return bool(words) and words[0] == kind and (len(words) == 1 or object_id in words[1:])

    def _put_drain(self, record: Mapping[str, Any], now: datetime, *, begun: bool) -> None:
        """Record a drain by its id and in its transition's record (inside the command's
        transaction)."""
        store = self._require_store()
        drain_id = str(record["drain_id"])
        transition_id = str(record["transition_id"])
        session_id = record.get("session_id")
        store.put(KIND_DRAIN, drain_id, str(record["state"]), dict(record), now)
        self._transition_update(transition_id, now, drain=record)
        detail = {
            "drain_id": drain_id,
            "state": record["state"],
            "reason": record.get("reason"),
            "launch_exit": record.get("launch_exit"),
        }
        if begun:
            self._append(
                "drain_begun",
                transition_id=transition_id,
                session_id=session_id if isinstance(session_id, str) else None,
                detail={"drain_id": drain_id, "command_id": record.get("command_id")},
            )
        self._append(
            f"drain_{record['state']}",
            transition_id=transition_id,
            session_id=session_id if isinstance(session_id, str) else None,
            detail=detail,
        )

    def _abort_transition(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        """D27 at the launcher, once B's dispatch is open. B is frozen (the kernel confirms)
        and its output read to its end so far: an admission recorded first refuses the abort
        (``not_applied: admitted``, never turned into a Stop) and B is thawed after the cutoff
        and control rechecks. Otherwise B is aborted: its gates closed, the exec service told
        to freeze and end its tools, its process ended, and the delivery stated from evidence
        (D32: ``not_released`` only when the bytes were never written or a fail-closed gate
        withheld them). The abort's record is kept with its transition, so every later copy,
        under any command id, is answered from it."""
        store = self._require_store()
        payload = command.payload
        transition_id = payload.get("transition_id")
        dispatch_id = payload.get("dispatch_id")
        incarnation = payload.get("incarnation")
        if (
            set(payload) != ABORT_KEYS
            or not is_uuid(transition_id)
            or not is_uuid(dispatch_id)
            or (incarnation is not None and not isinstance(incarnation, Mapping))
        ):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {
                    "message": "abort_transition carries the transition's and the dispatch's ids "
                    "and B's incarnation"
                },
            ), None
        transition_id, dispatch_id = str(transition_id), str(dispatch_id)
        found = self._abort_of(transition_id)
        if found is not None:
            return _abort_receipt(command, found), None
        row = store.get(KIND_DISPATCH, dispatch_id)
        grant = None if row is None else row.document.get("grant")
        if row is None or not isinstance(grant, Mapping):
            return _receipt(
                command, ReceiptState.REFUSED, "dispatch_unknown", {"dispatch_id": dispatch_id}
            ), None
        if grant.get("transition_id") != transition_id:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "transition_mismatch",
                {"message": f"dispatch {dispatch_id} is not transition {transition_id}'s"},
            ), None
        with self._runs_lock:
            run = self._runs.get(dispatch_id)
        if run is not None and run.live:
            record = self._abort_run(run, incarnation)
        else:
            record = _abort_settled(row)
        now = utc_now()
        record = {
            **record,
            "transition_id": transition_id,
            "dispatch_id": dispatch_id,
            "command_id": command.command_id,
            "at": format_time(now),
        }

        def effect() -> None:
            self._transition_update(transition_id, now, abort=record)
            self._append(
                f"abort_{record['state']}",
                dispatch_id=dispatch_id,
                transition_id=transition_id,
                detail={
                    "reason": record["reason"],
                    "delivery": record.get("delivery"),
                    "command_id": command.command_id,
                },
            )
            if run is not None and run.live:
                if record["state"] == ABORT_ABORTED:
                    self._spawn(self._end_aborted, run)
                elif record.get("reason") == "admitted":
                    # Refused after the hold was requested, confirmed or not: a
                    # freeze the kernel did not confirm in time still completes.
                    self._spawn(self._after_refused_abort, run)

        return _abort_receipt(command, record), effect

    def _abort_of(self, transition_id: str) -> Mapping[str, Any] | None:
        """The abort recorded for a transition, or ``None``."""
        row = self._require_store().get(KIND_TRANSITION, transition_id)
        found = None if row is None else row.document.get("abort")
        return found if isinstance(found, Mapping) else None

    def _abort_run(self, run: DispatchRun, incarnation: Mapping[str, Any] | None) -> dict[str, Any]:
        """Decide the abort of a live run (see :meth:`_abort_transition`); the record."""
        launched = run.launched
        if (
            incarnation is not None
            and launched is not None
            and dict(incarnation) != launched.incarnation.to_dict()
        ):
            return {"state": ABORT_NOT_APPLIED, "reason": "stale_fence", "delivery": None}
        with run.lock:
            if run.prompt_state not in HANDED_OVER:
                # Nothing was written: the gates close before the bytes can leave.
                self._mark_aborted(run)
                early = True
            else:
                early = False
        if early:
            self._note(run, "abort_before_write", {})
            return {
                "state": ABORT_ABORTED,
                "reason": "aborted_by_operator",
                "delivery": DeliveryOutcome.NOT_RELEASED.value,
            }
        held = self._hold(run)
        drained = self._drain_stdout(run)
        with run.lock:
            admitted = run.admission_recorded
            if not admitted:
                self._mark_aborted(run)
        if admitted:
            self._note(run, "abort_refused", {"held": held, "drained": drained})
            return {
                "state": ABORT_NOT_APPLIED,
                "reason": "admitted",
                "delivery": DeliveryOutcome.ADMITTED.value,
                "held": held,
            }
        self._freeze(run, ABORT_REASON)
        delivery = self._delivery(run)
        self._note(
            run, "abort_applied", {"held": held, "drained": drained, "delivery": delivery.value}
        )
        return {
            "state": ABORT_ABORTED,
            "reason": "aborted_by_operator",
            "delivery": delivery.value,
            "held": held,
        }

    def _mark_aborted(self, run: DispatchRun) -> None:
        """The caller holds the run's lock."""
        run.aborted = True
        run.gate.close(ABORT_REASON)
        run.fail(
            ErrorCode.EXECUTION_CANCELLED,
            "You aborted the transition before its target's admission; the launcher ended it.",
        )

    def _hold(self, run: DispatchRun) -> bool:
        """An abort's freeze while it decides: the kernel's alone (``True`` once it confirms
        ``frozen 1``); gates and exec token are left as they are, for a thaw."""
        cgroup = run.cgroup
        with run.lock:
            run.held = ABORT_REASON
        self._note(run, "abort_hold_requested", {})
        try:
            confirmed = cgroup.freeze(FREEZE_TIMEOUT_SECONDS) if cgroup is not None else False
        except CgroupError:
            confirmed = False
        self._note(run, "abort_hold_confirmed" if confirmed else "abort_hold_unconfirmed", {})
        return confirmed

    def _drain_stdout(self, run: DispatchRun) -> bool:
        """After a freeze: wait until the reader has handled every complete line the process
        wrote before it (nothing left in the pipe, the reader waiting for more, no line handled
        between two checks). ``False`` when that is not seen within the bound."""
        launched = run.launched
        stream = None if launched is None else launched.process.stdout
        if stream is None:
            return True
        deadline = time.monotonic() + ABORT_DRAIN_SECONDS
        last = -1
        while time.monotonic() < deadline:
            try:
                pending = _pipe_pending(stream.fileno())
            except (OSError, ValueError):
                return True  # closed: the reader reached the end
            seen = run.stdout_lines
            if pending == 0 and run.stdout_waiting and seen == last:
                return True
            last = seen
            time.sleep(ABORT_DRAIN_POLL_SECONDS)
        return False

    def _end_aborted(self, run: DispatchRun) -> None:
        """An aborted B: the exec service freezes, then ends its tools, then its process is
        ended (section 6.6's order)."""
        self._control_now(run, "freeze_tools")
        self._control_now(run, "terminate_tools")
        self._kill(run, ABORT_REASON)

    def _after_refused_abort(self, run: DispatchRun) -> None:
        """B's admission came first: thawed once the cutoff and control rechecks pass, whether
        or not the kernel confirmed the abort's hold (D27). A cutoff reached (or the time
        bound lost) during the freeze ends B; another freeze recorded meanwhile keeps it
        frozen for its own path. The test profile's hold, naming ``abort_transition``, keeps
        B frozen before the rechecks (IT-13b (d))."""
        held_id = run.grant.transition_id or run.grant.dispatch_id
        while self._held(LauncherCommandKind.ABORT_TRANSITION.value, held_id):
            if self._stopping.wait(HOLD_POLL_SECONDS):
                return  # B stays frozen; the launcher is stopping
        reached = self._time.reached(run.deadline_ns, self._boot(), self.config.freeze_margin_ns)
        with run.lock:
            run.held = None
            other = run.frozen
        if other is not None:
            self._note(run, "abort_hold_kept", {"frozen": other})
            return
        if reached is None:
            self._spawn_deadline(run, ErrorCode.TIME_BOUND_LOST, "time_bound_lost")
            return
        if reached:
            self._spawn_deadline(run, ErrorCode.EXECUTION_TIMEOUT, "deadline")
            return
        cgroup = run.cgroup
        try:
            if cgroup is not None:
                cgroup.thaw()
        except CgroupError as exc:
            self._note(run, "abort_thaw_failed", {"error": str(exc)})
            return
        self._note(run, "abort_hold_released", {})

    def _transition_update(
        self,
        transition_id: str,
        now: datetime,
        *,
        dispatch_id: str | None = None,
        drain: Mapping[str, Any] | None = None,
        abort: Mapping[str, Any] | None = None,
    ) -> None:
        """Merge into a transition's record: its dispatch, a drain by its id, its abort."""
        store = self._require_store()
        with store.transaction():
            row = store.get(KIND_TRANSITION, transition_id)
            document: dict[str, Any] = {
                "transition_id": transition_id,
                "drains": {},
                "abort": None,
                "dispatch_id": None,
            }
            if row is not None:
                document.update(row.document)
            drains = dict(document.get("drains") or {})
            if drain is not None:
                drains[str(drain["drain_id"])] = dict(drain)
            document["drains"] = drains
            if dispatch_id is not None:
                document["dispatch_id"] = dispatch_id
            if abort is not None:
                document["abort"] = dict(abort)
            found = document.get("abort")
            if isinstance(found, Mapping):
                state = f"abort_{found.get('state')}"
            elif document.get("dispatch_id") is not None:
                state = "dispatch_opened"
            else:
                state = "drain_recorded"
            store.put(KIND_TRANSITION, transition_id, state, document, now)

    def command_status(self, command_id: str) -> dict[str, Any]:
        row = self._require_store().command(command_id)
        if row is None:
            raise LauncherRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No command with id {command_id} was received."
            )
        return {"boot_ns": self._boot(), "receipt": row.receipt}

    # --- the worker skill (R2 sections 7.2 and 8.1) -------------------------------------------

    def _register_engagement(
        self, command: LauncherCommand
    ) -> tuple[CommandReceipt, _Effect | None]:
        """``register_engagement {"engagement_id"}`` (section 7.2): the engagement's worker
        plugin as the launcher's scope gives it, which the host registers.

        * ``engagement``: the plugin written from the release copy (:meth:`_engagement_plugin`).
        * ``external``: the installation you enrolled while its files match their record
          (otherwise ``skill_files_changed``: enrol it again), none while nothing is enrolled.
        * ``off``: none.
        """
        payload = command.payload
        engagement_id = payload.get("engagement_id")
        if set(payload) != {"engagement_id"} or not is_uuid(engagement_id):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {"message": "register_engagement carries exactly its engagement_id"},
            ), None
        eid = str(engagement_id)
        scope = self.config.worker_skill_scope
        if scope is WorkerSkillScope.OFF:
            return self._skill_answer(command, eid, None), None
        record = self._plugin_record(eid)
        if scope is WorkerSkillScope.ENGAGEMENT:
            return self._engagement_plugin(command, eid, record)
        if record is None:
            return self._skill_answer(command, eid, None), None
        _, problems = compare_installation(
            Path(record.plugin_dir), SkillAgent.CLAUDE, record.entry()
        )
        if problems:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                ErrorCode.SKILL_FILES_CHANGED.value,
                {
                    "engagement_id": eid,
                    "install_id": record.install_id,
                    "plugin_dir": record.plugin_dir,
                    "problems": problems[:MAX_SKILL_PROBLEMS],
                },
            ), None
        return self._skill_answer(command, eid, record), None

    def _engagement_plugin(
        self, command: LauncherCommand, engagement_id: str, record: WorkerPlugin | None
    ) -> tuple[CommandReceipt, _Effect | None]:
        """Scope ``engagement``: *record* while its files match it and its revision is the
        release copy's. Otherwise the plugin is written from the release copy, read back and
        recorded: with a new install id the first time (``new``), for another revision
        (``revision_changed``) or another state directory (``moved``); with its own install id
        when its files changed (``restored``), so it holds exactly the recorded entries, which
        your signed decisions list, again. Never while a live run carries it."""
        source = self._worker_skill
        if source is None:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "skill_unavailable",
                {"message": self._worker_skill_problem},
            ), None
        target = self.config.plugin_dir(engagement_id)
        problems: list[str] = []
        if record is None:
            reason, install_id = "new", new_id()
        elif record.revision != source.revision:
            reason, install_id = "revision_changed", new_id()
        elif Path(record.plugin_dir) != target:
            reason, install_id = "moved", new_id()
        else:
            _, problems = compare_installation(target, SkillAgent.CLAUDE, record.entry())
            if not problems:
                return self._skill_answer(command, engagement_id, record), None
            reason, install_id = "restored", record.install_id
        if self._plugin_in_use(engagement_id):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "plugin_in_use",
                {
                    "engagement_id": engagement_id,
                    "message": "a live run carries the engagement's plugin; it is not rewritten",
                    "problems": problems[:MAX_SKILL_PROBLEMS],
                },
            ), None
        rendered = render_installation(
            SkillAgent.CLAUDE,
            source,
            install_id=install_id,
            engagement_id=engagement_id,
            scope=SkillScope.ENGAGEMENT,
        )
        if record is not None and reason == "restored" and rendered.entry() != record.entry():
            # Not expected: one revision renders the same bytes for one install id.
            reason = "revision_changed"
            rendered = render_installation(
                SkillAgent.CLAUDE,
                source,
                install_id=new_id(),
                engagement_id=engagement_id,
                scope=SkillScope.ENGAGEMENT,
            )
        now = utc_now()
        try:
            # The record first: one that cannot be made (a state directory path the record
            # refuses) is refused before anything is written.
            plugin = (
                record
                if record is not None and reason == "restored"
                else WorkerPlugin(
                    engagement_id=engagement_id,
                    scope=SkillScope.ENGAGEMENT,
                    skill=WORKER_SKILL,
                    revision=source.revision,
                    install_id=rendered.manifest.install_id,
                    plugin_dir=str(target),
                    files=rendered.manifest.files,
                    invocation=WORKER_INVOCATION,
                    recorded_at=now,
                )
            )
        except ValueError as exc:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "write_failed",
                {"message": f"the plugin at {target} cannot be recorded ({exc})"},
            ), None
        try:
            self._plugin_parents(target)
            write_tree(
                target,
                rendered.tree(),
                directory_mode=PLUGIN_DIRECTORY_MODE,
                file_mode=PLUGIN_FILE_MODE,
            )
        except (OSError, InstallationError) as exc:
            return _receipt(
                command, ReceiptState.REFUSED, "write_failed", {"message": str(exc)}
            ), None
        _, unlike = compare_installation(target, SkillAgent.CLAUDE, rendered.entry())
        if unlike:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "write_failed",
                {
                    "message": f"{target} does not read back as written",
                    "problems": unlike[:MAX_SKILL_PROBLEMS],
                },
            ), None
        replaced = None if record is None or record.install_id == plugin.install_id else record
        detail = {
            "engagement_id": engagement_id,
            "reason": reason,
            "install_id": plugin.install_id,
            "revision": plugin.revision,
            "plugin_dir": plugin.plugin_dir,
            "replaced": None if replaced is None else replaced.install_id,
            "problems": problems[:MAX_SKILL_PROBLEMS],
        }
        store = self._require_store()

        def effect() -> None:
            document = {"plugin": plugin.to_dict(), "written": detail}
            store.put(KIND_PLUGIN, engagement_id, STATE_RECORDED, document, now)
            self._append("plugin_written", detail=detail)

        return self._skill_answer(command, engagement_id, plugin), effect

    def _enroll_skill(self, command: LauncherCommand) -> tuple[CommandReceipt, _Effect | None]:
        """``enroll_skill {"engagement_id", "path"}`` (section 8.1, ``orbital-control skills
        enroll``): with scope ``external``, the installation at *path* in the launch sandbox
        becomes the engagement's worker plugin. It must lie outside the project tree and the
        launcher's state (:meth:`_enrolment_problem`), be laid out as the plugin with a manifest
        written for enrolment or for this engagement, and the run user must be unable to change
        any of it (:meth:`_run_user_may_change`); the launcher hashes it itself. An install id
        the engagement's record holds with other per-file entries is refused: an install id
        names one set of files (D4). Refusals: ``scope_not_external``,
        ``installation_in_project``, ``invalid_installation``, ``installation_writable``."""
        payload = command.payload
        engagement_id = payload.get("engagement_id")
        text = payload.get("path")
        if (
            set(payload) != {"engagement_id", "path"}
            or not is_uuid(engagement_id)
            or not isinstance(text, str)
        ):
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_payload",
                {"message": "enroll_skill carries exactly engagement_id and path"},
            ), None
        eid = str(engagement_id)
        scope = self.config.worker_skill_scope
        if scope is not WorkerSkillScope.EXTERNAL:
            return _receipt(
                command, ReceiptState.REFUSED, "scope_not_external", {"scope": scope.value}
            ), None
        path = Path(text)
        problem = self._enrolment_problem(text)
        if problem is not None:
            return _receipt(
                command, ReceiptState.REFUSED, problem[0], {"path": text, "message": problem[1]}
            ), None
        copy = inspect_installation(path, SkillAgent.CLAUDE)
        manifest = copy.manifest
        problems = list(copy.problems)
        if manifest is not None:
            if manifest.scope is not SkillScope.EXTERNAL:
                problems.append(f"its manifest's scope is {manifest.scope.value}, not external")
            if manifest.engagement_id not in (None, eid):
                problems.append(f"it was written for engagement {manifest.engagement_id}")
        if manifest is None or problems:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_installation",
                {
                    "path": text,
                    "problems": problems[:MAX_SKILL_PROBLEMS]
                    or ["it is not an installation of the worker plugin"],
                },
            ), None
        reach = self._run_user_may_change(path)
        if reach is not None:
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "installation_writable",
                {"path": text, "message": reach},
            ), None
        record = self._plugin_record(eid)
        if record is not None and record.plugin_dir == text and record.entry() == manifest.entry():
            return self._skill_answer(command, eid, record), None
        if (
            record is not None
            and record.install_id == manifest.install_id
            and record.entry() != manifest.entry()
        ):
            # An install id is one-time (D4): it names one set of files, so a session bound to
            # it can never come to carry others.
            return _receipt(
                command,
                ReceiptState.REFUSED,
                "invalid_installation",
                {
                    "path": text,
                    "problems": [
                        f"install id {manifest.install_id} is recorded with other per-file "
                        "entries; an install id names one set of files, so enrol other files "
                        "as a new installation (skills install --agent claude --target DIR "
                        "into a new DIR)"
                    ],
                },
            ), None
        now = utc_now()
        plugin = WorkerPlugin(
            engagement_id=eid,
            scope=SkillScope.EXTERNAL,
            skill=manifest.skill,
            revision=manifest.revision,
            install_id=manifest.install_id,
            plugin_dir=text,
            files=manifest.files,
            invocation=WORKER_INVOCATION,
            recorded_at=now,
        )
        detail = {
            "engagement_id": eid,
            "reason": "enrolled",
            "install_id": plugin.install_id,
            "revision": plugin.revision,
            "plugin_dir": text,
            "replaced": None if record is None else record.install_id,
        }
        store = self._require_store()

        def effect() -> None:
            document = {"plugin": plugin.to_dict(), "written": detail}
            store.put(KIND_PLUGIN, eid, STATE_RECORDED, document, now)
            self._append("plugin_enrolled", detail=detail)

        return self._skill_answer(command, eid, plugin), effect

    def _enrolment_problem(self, text: str) -> tuple[str, str] | None:
        """Why the path *text* cannot hold an enrolled installation, before it is read: not an
        absolute, normalized path to a directory reached through no symbolic link, or inside
        the project tree, which the agent can change, or the launcher's state."""
        try:
            check_absolute_path(text, "path")
        except ValueError as exc:
            return "invalid_installation", str(exc)
        if os.path.realpath(text) != text:
            return "invalid_installation", f"{text} is reached through a symbolic link"
        path = Path(text)
        try:
            info = path.lstat()
        except OSError as exc:
            return "invalid_installation", f"{text} cannot be read ({exc.strerror})"
        if not stat.S_ISDIR(info.st_mode):
            return "invalid_installation", f"{text} is not a directory"
        project = Path(os.path.realpath(self.config.project_root))
        if path == project or project in path.parents:
            return "installation_in_project", f"{text} lies in the project tree"
        state = Path(os.path.realpath(self.config.state_dir))
        if path == state or state in path.parents:
            return "invalid_installation", f"{text} lies in the launcher's state directory"
        return None

    def _run_user_may_change(self, path: Path) -> str | None:
        """Where the run user could change the installation at *path* (section 8.1: "the agent
        can change it"), or ``None``: an entry it owns, or one it may write by one of its groups
        or as anyone, from *path* up to ``/`` and everything under *path*. A sticky directory
        above *path* is safe while the run user owns neither it nor the entry below it. Access
        control lists are not read."""
        run_user = self._run_user
        if run_user is None:
            return "the run user is not known, so what it may change cannot be checked"
        uid = run_user.uid
        groups = set(os.getgrouplist(run_user.name, run_user.gid))

        def may_write(info: os.stat_result) -> bool:
            if info.st_uid == uid:
                return True
            if info.st_gid in groups and info.st_mode & stat.S_IWGRP:
                return True
            return bool(info.st_mode & stat.S_IWOTH)

        try:
            below = path
            for directory in path.parents:
                info = directory.lstat()
                if may_write(info):
                    sticky = bool(info.st_mode & stat.S_ISVTX)
                    if info.st_uid == uid or not sticky or below.lstat().st_uid == uid:
                        return f"the run user may change {directory}"
                below = directory
            entries = [path]
            for walked, names, files in os.walk(path, followlinks=False):
                entries.extend(Path(walked) / name for name in (*names, *files))
            for entry in entries:
                if may_write(entry.lstat()):
                    return f"the run user may change {entry}"
        except OSError as exc:
            return f"{exc.filename} cannot be checked ({exc.strerror})"
        return None

    def _plugin_record(self, engagement_id: str) -> WorkerPlugin | None:
        """The worker plugin recorded for *engagement_id* as the launcher's scope applies it:
        ``None`` under scope ``off``, without a record, or for a record of the other scope."""
        scope = PLUGIN_SCOPES.get(self.config.worker_skill_scope)
        if scope is None:
            return None
        plugin = _plugin_of(self._require_store().get(KIND_PLUGIN, engagement_id))
        return plugin if plugin is not None and plugin.scope is scope else None

    def _plugin_parents(self, target: Path) -> None:
        """Create the directories above an engagement's plugin, the launcher's own and
        ``0711``: the run user reaches the plugin by its name and lists nothing else there."""
        for directory in (target.parent.parent.parent, target.parent.parent, target.parent):
            with contextlib.suppress(FileExistsError):
                directory.mkdir(mode=PLUGIN_PARENT_MODE)
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise OSError(f"{directory} is not a directory of the launcher's own")
            directory.chmod(PLUGIN_PARENT_MODE)

    def _plugin_in_use(self, engagement_id: str) -> bool:
        """Whether a live run or the live terminal carries *engagement_id*'s plugin, or a
        queued terminal start will."""
        if any(
            run.plugin is not None and run.plugin.record.engagement_id == engagement_id
            for run in self._live_runs()
        ):
            return True
        pending = self._terminal_op
        if (
            pending is not None
            and pending.plugin is not None
            and pending.plugin.record.engagement_id == engagement_id
        ):
            return True
        carried = self._terminal_plugin
        terminals = self._terminals
        live = None if terminals is None else terminals.live
        return live is not None and carried == (live.terminal_id, engagement_id)

    def _skill_answer(
        self, command: LauncherCommand, engagement_id: str, plugin: WorkerPlugin | None
    ) -> CommandReceipt:
        """An applied answer naming *plugin*, or none, under the launcher's scope."""
        answer = WorkerSkillAnswer(engagement_id, self.config.worker_skill_scope, plugin)
        return _receipt(command, ReceiptState.APPLIED, None, answer.to_dict())

    def _worker_skill_facts(self) -> WorkerSkillFacts:
        """The hello's ``worker_skill`` (section 7.2): the scope, the release copy's revision
        or why it cannot be rendered, the invocation, and the newest plugin records."""
        rows = self._require_store().objects(KIND_PLUGIN, limit=MAX_HELLO_PLUGINS)
        plugins = tuple(plugin for plugin in map(_plugin_of, rows) if plugin is not None)
        source = self._worker_skill
        return WorkerSkillFacts(
            scope=self.config.worker_skill_scope,
            release_revision=None if source is None else source.revision,
            invocation=WORKER_INVOCATION,
            plugins=plugins,
            problem=(self._worker_skill_problem or "unknown") if source is None else None,
        )

    def _launch_plugin(self, grant: DispatchGrant) -> _LaunchPlugin | None:
        """Section 8.1's check before every launch: the worker plugin the run carries, hashed
        as an exact set and compared with its record. An activation carries the engagement's
        plugin, if one applies. An ordinary task carries the one its session's activation
        released with (:meth:`_bind_session_skill`), only while the engagement's record is still
        that one (the same signed entry, per-file entries included, at the same directory), and
        none when the activation carried none (or ran before R2). Nothing under scope ``off``.
        Raises :class:`DecisionCheckError` (``skill_files_changed``)."""
        if self.config.worker_skill_scope is WorkerSkillScope.OFF:
            return None
        record = self._plugin_record(grant.engagement_id)
        if not grant.is_activation:
            row = self._require_store().get(KIND_SESSION_SKILL, grant.session_id)
            bound = _bound_plugin(grant.session_id, row)
            if bound is None:
                return None
            entry, plugin_dir = bound
            if record is None or record.entry() != entry or record.plugin_dir != plugin_dir:
                if record is None:
                    current = "none"
                elif record.install_id != entry.install_id:
                    current = f"install id {record.install_id}"
                elif record.plugin_dir != plugin_dir:
                    current = f"the same install id at {record.plugin_dir}"
                else:
                    current = "the same install id with other per-file entries"
                raise DecisionCheckError(
                    ErrorCode.SKILL_FILES_CHANGED,
                    f"session {grant.session_id}'s activation carried the worker skill install "
                    f"id {entry.install_id} at {plugin_dir}, and the engagement's plugin is now "
                    f"{current}; a new decision selecting the session adopts it",
                )
        if record is None:
            return None
        return self._checked_plugin(record)

    def _checked_plugin(self, record: WorkerPlugin) -> _LaunchPlugin:
        """*record*'s plugin hashed as an exact set and compared with the record (section
        8.1); raises :class:`DecisionCheckError` (``skill_files_changed``)."""
        copy, problems = compare_installation(
            Path(record.plugin_dir), SkillAgent.CLAUDE, record.entry()
        )
        if problems or copy.skill_text is None:
            found = "; ".join(problems[:5]) or "its SKILL.md cannot be read"
            raise DecisionCheckError(
                ErrorCode.SKILL_FILES_CHANGED,
                f"the worker plugin at {record.plugin_dir} is not as recorded: {found}",
            )
        return _LaunchPlugin(record, copy.skill_text)

    def _bind_released_session(self, run: DispatchRun) -> str | None:
        """For an activation whose prompt passed the release check (the caller holds the run's
        lock), :meth:`_bind_session_skill` before the release is marked; why the binding could
        not be written, or ``None``. Nothing under scope ``off``, and nothing for an ordinary
        task, whose session is bound already."""
        if not run.grant.is_activation or self.config.worker_skill_scope is WorkerSkillScope.OFF:
            return None
        try:
            self._bind_session_skill(run)
        except LauncherStoreError as exc:
            return f"the session's worker skill binding cannot be recorded ({exc})"
        return None

    def _bind_session_skill(self, run: DispatchRun) -> None:
        """An activation's prompt passed the release check (the caller holds the run's lock and
        marks the release next): its session's ordinary tasks carry the worker plugin it
        carried, and only while the engagement's record is still that one, its whole signed
        entry (install id, revision and per-file entries) at the same directory (section 8.1:
        "bound to the signed activation"); none when it carried none. A write that fails
        raises (:class:`LauncherStoreError`), and the prompt is refused, never released
        unbound (:meth:`_bind_released_session`)."""
        store = self._require_store()
        grant = run.grant
        plugin = None if run.plugin is None else run.plugin.record
        row = store.get(KIND_DISPATCH, grant.dispatch_id)
        now = utc_now()
        document = {
            "session_id": grant.session_id,
            "engagement_id": grant.engagement_id,
            "install_id": None if plugin is None else plugin.install_id,
            "revision": None if plugin is None else plugin.revision,
            "entry": None if plugin is None else plugin.entry().to_dict(),
            "plugin_dir": None if plugin is None else plugin.plugin_dir,
            "dispatch_id": grant.dispatch_id,
            "decision_id": None if row is None else row.document.get("decision_id"),
            "bound_at": format_time(now),
        }
        store.put(KIND_SESSION_SKILL, grant.session_id, STATE_BOUND, document, now)

    def _skill_evidence(self, run: DispatchRun) -> dict[str, Any] | None:
        """The worker skill's evidence of a run that carried the plugin, once its process
        ended (section 8.1): *installed* (its check before the launch passed), *selected* and
        *invoked* (:func:`context_inspector.skill_labels`), the plugin files a Read returned and
        the Skill calls the gate recorded."""
        plugin = run.plugin
        if plugin is None:
            return None
        with run.lock:
            calls = [dict(call) for call in run.gate.skill_calls]
            reads = sorted(set(run.gate.plugin_reads))
        expansions: list[context_inspector.SkillExpansion] = []
        problem: str | None = "the run user is not known"
        if self._run_user is not None:
            path = transcript_path(
                self._run_user.home, str(self.config.project_root), run.grant.session_id
            )
            expansions, problem = context_inspector.skill_expansions(path, run.transcript_offset)
        record = plugin.record
        labels = context_inspector.skill_labels(
            record.plugin_dir, plugin.skill_text, expansions, calls
        )
        return {
            "install_id": record.install_id,
            "revision": record.revision,
            "scope": record.scope.value,
            "plugin_dir": record.plugin_dir,
            "installed": context_inspector.VERIFIED,
            "selected": labels["selected"],
            "invoked": labels["invoked"],
            "expansions": len(expansions),
            "transcript_problem": problem,
            "skill_calls": calls,
            "files_read": reads,
        }

    def _context_skills(self, engagement_id: str | None) -> tuple[list[dict[str, Any]], list[str]]:
        """``GET /l1/context``'s ``skills`` for *engagement_id* (section 8.1): its worker
        plugin as the launcher hashes it now, or nothing and what differs from its record."""
        if engagement_id is None:
            return [], []
        record = self._plugin_record(engagement_id)
        if record is None:
            return [], []
        _, problems = compare_installation(
            Path(record.plugin_dir), SkillAgent.CLAUDE, record.entry()
        )
        if problems:
            return [], problems[:MAX_SKILL_PROBLEMS]
        return [record.entry().to_dict()], []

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
        if grant.transition_id is not None and self._abort_of(grant.transition_id) is not None:
            return refused(ABORT_REASON, {"transition_id": grant.transition_id})
        busy = self._busy(dispatch_id)
        if busy is not None:
            return refused("slot_busy", {"running": busy.dispatch_id})
        holder = self._terminal_holder()
        if holder is not None:
            return refused("slot_busy", holder)
        if self._standin_of(grant.session_id) is not None:
            return refused(
                ErrorCode.SESSION_UNAVAILABLE.value,
                {"message": "a live process of the session holds it"},
            )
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
        try:
            plugin = self._launch_plugin(grant)
        except DecisionCheckError as exc:
            return refused(exc.code.value, {"message": exc.message})
        prepared: _Prepared | None = None
        if grant.is_activation:
            try:
                prepared = self._prepare_activation(
                    row, grant, transcript, self._run_user.home, plugin
                )
            except DecisionCheckError as exc:
                return refused(exc.code.value, {"message": exc.message})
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
            plugin=plugin,
        )
        if prepared is not None:
            run.context = prepared.context
            run.derivation = prepared.derivation
            run.system_prompt = prepared.system_prompt
            run.trusted = prepared.trusted
        if plugin is not None and not grant.fresh_session:
            with contextlib.suppress(OSError):
                run.transcript_offset = transcript.stat().st_size
        now = utc_now()
        start: dict[str, Any] = {
            "command_id": command.command_id,
            "requested_at": format_time(now),
            "basis": basis,
        }
        if plugin is not None:
            start["worker_plugin"] = {
                "install_id": plugin.record.install_id,
                "revision": plugin.record.revision,
                "scope": plugin.record.scope.value,
                "plugin_dir": plugin.record.plugin_dir,
            }
        document = {**row.document, "start": start}

        def effect() -> None:
            with store.transaction():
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

    def launch_environment(self, run: ExecIdentity, directory: LaunchDirectory) -> dict[str, str]:
        """The explicit environment of *run*'s process (section 5.7): a dispatch's run, or a
        terminal's start, whose executor dispatch's token and id it carries."""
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

    def _prepare_activation(
        self,
        row: ObjectRow,
        grant: DispatchGrant,
        transcript: Path,
        home: Path,
        plugin: _LaunchPlugin | None = None,
    ) -> _Prepared:
        """Section 6.4's steps before an activation's launch: your signed context from the bytes
        the dispatch was opened with, its skills exactly the worker plugin the run carries (R2,
        :func:`_check_signed_skill`), the derivation, no shadowed name, nothing that would load
        unsigned, the signed pieces as one launch argument, and for an existing target its
        transcript at the signed history, the launcher's latest trusted head. Raises
        :class:`DecisionCheckError` with the refusal's code."""
        try:
            raw = decode_base64(
                str(row.document["grant"]["decision"]), "the decision", limit=MAX_DECISION_BYTES
            )
            context = OperatorDecision.from_bytes(raw).context
        except (KeyError, TypeError, ValueError) as exc:
            raise DecisionCheckError(ErrorCode.DECISION_INVALID, f"{exc}") from None
        if context is None:
            raise DecisionCheckError(ErrorCode.DECISION_INVALID, "the decision signs no context")
        _check_signed_skill(context, None if plugin is None else plugin.record)
        derivation = context_inspector.derive(self.config.project_root, home)
        shadowed = context_inspector.shadowed(derivation, context)
        if shadowed:
            raise DecisionCheckError(ErrorCode.CONTEXT_SHADOWED, "; ".join(shadowed[:5]))
        unsigned = context_inspector.unsigned(derivation, context)
        if unsigned:
            raise DecisionCheckError(ErrorCode.CONTEXT_CHANGED, "; ".join(unsigned[:5]))
        try:
            text = context_inspector.system_prompt(context)
        except ValueError as exc:
            raise DecisionCheckError(ErrorCode.CONTEXT_CHANGED, str(exc)) from None
        trusted: TrustedHead | None = None
        if not grant.fresh_session:
            trusted = TrustedHead.from_row(
                self._require_store().get(KIND_SESSION, grant.session_id)
            )
            if context.history is None:
                raise DecisionCheckError(
                    ErrorCode.HISTORY_MISMATCH, "the decision signs no history for the session"
                )
            problem = history_problem(transcript, context.history, trusted)
            if problem is not None:
                raise DecisionCheckError(ErrorCode.HISTORY_MISMATCH, problem)
        return _Prepared(context, derivation, text, trusted)

    def launch_argv(
        self,
        grant: DispatchGrant,
        directory: LaunchDirectory,
        system_prompt: str | None = None,
        plugin_dir: str | None = None,
    ) -> tuple[str, ...]:
        """Section 8.2 step 2's argument vector, through the per-launch link; an activation's
        signed instruction pieces as ``--append-system-prompt``, and the worker plugin the run
        carries as ``--plugin-dir`` (R2 section 8.1)."""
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
            *(() if system_prompt is None else ("--append-system-prompt", system_prompt)),
            *(() if plugin_dir is None else ("--plugin-dir", plugin_dir)),
            *session,
        )

    def launch_rules(
        self, directory: LaunchDirectory, home: Path, plugin_dir: str | None = None
    ) -> LandlockRules:
        """The launch's Landlock ruleset (section 5.7): execute the per-launch link, the
        forwarding programs, the interpreter they need and its loader; write the project tree
        and the run user's session state; read those, the binary's directory, the release
        copy, the read-only configuration, the system's libraries and the worker plugin the
        run carries (R2 section 8.1)."""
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
            *(() if plugin_dir is None else (Path(plugin_dir),)),
        ]
        if resolver.is_symlink():
            read.append(resolver.resolve().parent)
        write = [self.config.project_root, home / ".claude", home / ".claude.json"]
        return LandlockRules(
            execute=existing([directory.exe_dir, directory.bin_dir, *interpreters]),
            read=existing(read),
            write=existing([*write, Path("/dev/null")]),
        )

    def terminal_launch_argv(
        self, start: TerminalStart, directory: LaunchDirectory, plugin_dir: str | None = None
    ) -> tuple[str, ...]:
        """Plan R3 6.1's command for a terminal's process, through the per-launch link: R1a's
        flags without print mode's, the worker plugin it carries as ``--plugin-dir``, and its
        session (``--session-id`` for a new one, otherwise ``--resume``)."""
        session = ("--session-id" if start.fresh else "--resume", start.claude_session_id)
        return (
            str(directory.exe),
            *self._claude_args,
            *TERMINAL_ARGS,
            str(self.config.mcp_config_path),
            *(() if plugin_dir is None else ("--plugin-dir", plugin_dir)),
            *session,
        )

    def terminal_launch_environment(
        self, start: TerminalStart, directory: LaunchDirectory
    ) -> dict[str, str]:
        """A terminal's process's explicit environment (section 5.7): R1a's, with its executor
        dispatch's token and id, the marker its process tree is found by, and the terminal type
        the screen model emulates."""
        return {
            **self.launch_environment(start, directory),
            MARKER_VARIABLE: new_marker(),
            "TERM": DEFAULT_TERM,
        }

    def terminal_launch_rules(
        self, directory: LaunchDirectory, home: Path, plugin_dir: str | None = None
    ) -> LandlockRules:
        """:meth:`launch_rules` for a terminal's process, with its terminal (``/dev/tty``) as a
        device it may read, write and control (plan R3 6.1)."""
        rules = self.launch_rules(directory, home, plugin_dir)
        return replace(rules, devices=existing([TERMINAL_DEVICE]))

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
            plugin_dir = None if run.plugin is None else run.plugin.record.plugin_dir
            plan = LaunchPlan(
                grant.dispatch_id,
                self.launch_argv(grant, directory, run.system_prompt, plugin_dir),
                self.launch_environment(run, directory),
                self.config.project_root,
                self.launch_rules(directory, run_user.home, plugin_dir),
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
        with store.transaction():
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
        with store.transaction():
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
                run.stdout_waiting = True
                line = stream.readline(MAX_LINE_BYTES + 1)
                run.stdout_waiting = False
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
                run.stdout_lines += 1
        except (OSError, ValueError):
            pass
        finally:
            run.stdout_waiting = True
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
        if event.kind == INIT and run.grant.is_activation:
            self._note(run, event.kind, event.detail)
            self._check_init(run)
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
        if grant.is_activation:
            # In print mode admission is reported only after init arrived and matched (8.2).
            self._check_init(run)
            with run.lock:
                refused = run.context_refused
            if refused is not None:
                self._note(run, "admission_withheld", {"reason": refused})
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
        with run.lock:
            run.admission_recorded = True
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
        try:
            evidence = self._skill_evidence(run)
        except Exception:  # the evidence never keeps a run from ending
            self.log.exception("the worker skill's evidence of %s failed", run.dispatch_id)
            evidence = None
        if evidence is None:
            self._update_row(run, state=STATE_ENDED, outcome=outcome)
        else:
            self._update_row(run, state=STATE_ENDED, outcome=outcome, worker_skill=evidence)
            self._note(run, "skill_evidence", evidence)
        self._after_turn(run, outcome, ended)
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

    def _after_turn(self, run: DispatchRun, outcome: Mapping[str, Any], ended: bool) -> None:
        """Once the process has ended: the history chain appends the session's head after a
        turn ORBITAL ran, unless the turn is an activation that was not admitted. A closed
        attempt on an existing target (aborted, or its prompt shown not delivered) has what it
        appended quarantined (D31); one whose delivery is unknown is left for your resolution.
        A fresh target never admitted gets no head here: the host retires its id, never
        resumed."""
        if not ended or run.launched is None or self._run_user is None:
            return
        grant = run.grant
        with run.lock:
            other = run.resumed_other
        if other is not None:
            self._quarantine_beyond(
                other,
                grant.dispatch_id,
                TrustedHead.from_row(self._require_store().get(KIND_SESSION, other)),
                lambda kind, detail: self._note(run, kind, detail),
                named=True,
            )
        transcript = transcript_path(
            self._run_user.home, str(self.config.project_root), grant.session_id
        )
        with run.lock:
            admitted = run.admission_recorded and run.context_refused is None
            aborted = run.aborted
        if grant.is_activation and not admitted:
            if not grant.fresh_session and (
                aborted or outcome.get("delivery") in CLOSED_DELIVERIES
            ):
                self._quarantine(run, transcript)
            return
        self._preserve(run, transcript)

    def _preserve(self, run: DispatchRun, transcript: Path) -> None:
        """Append the session's head to its chain as ``preserved``."""
        try:
            head = transcript_head(transcript)
        except (OSError, ValueError) as exc:
            self._note(run, "history_unrecorded", {"reason": str(exc)})
            return
        if head is None:
            self._note(run, "history_unrecorded", {"reason": "no complete transcript entry"})
            return
        store = self._require_store()
        session_id = run.grant.session_id
        now = utc_now()
        with store.transaction():
            previous = store.get(KIND_SESSION, session_id)
            document = preserved_document(previous, head, run.dispatch_id, now)
            store.put(KIND_SESSION, session_id, STATE_PRESERVED, document, now)
            self._note(
                run,
                "history_preserved",
                {
                    "sha256": head.sha256,
                    "through": head.through,
                    "bytes": head.size,
                    "entries": head.entries,
                    "link": document["link"],
                },
            )

    def _quarantine(self, run: DispatchRun, transcript: Path) -> None:
        """Move what a closed attempt appended to an existing target beyond its trusted head
        into the launcher's quarantine, leaving the transcript at the head (D31)."""
        trusted = run.trusted
        run_user = self._run_user
        grant = run.grant
        if trusted is None or run_user is None:
            self._note(run, "quarantine_failed", {"reason": "no trusted head was read at start"})
            return
        self._quarantine_beyond(
            grant.session_id,
            grant.dispatch_id,
            trusted,
            lambda kind, detail: self._note(run, kind, detail),
            transcript=transcript,
        )

    def _quarantine_beyond(
        self,
        session_id: str,
        dispatch_id: str,
        trusted: TrustedHead | None,
        note: Callable[[str, dict[str, Any]], object],
        *,
        transcript: Path | None = None,
        named: bool = False,
    ) -> None:
        """Move what dispatch *dispatch_id* appended to session *session_id*'s transcript beyond
        its trusted head into the launcher's quarantine, leaving the transcript at the head
        (D31). *named* records the session in each record's detail."""
        run_user = self._run_user
        extra = {"session_id": session_id} if named else {}
        if trusted is None or run_user is None:
            note(
                "quarantine_failed",
                {**extra, "reason": "no trusted head of the session is recorded"},
            )
            return
        path = transcript or transcript_path(
            run_user.home, str(self.config.project_root), session_id
        )
        name = f"{session_id}-{dispatch_id}"
        try:
            record = quarantine_tail(
                path,
                head_bytes=trusted.size,
                head_sha256=trusted.history.sha256,
                directory=self.config.quarantine_dir,
                name=name,
                run_as=RunAs(run_user.uid, run_user.gid),
            )
        except QuarantineError as exc:
            note("quarantine_failed", {**extra, "reason": exc.reason})
            return
        now = utc_now()
        store = self._require_store()
        with store.transaction():
            if record["quarantine"] is not None:
                store.put(
                    KIND_QUARANTINE,
                    name,
                    "kept",
                    {**record, "session_id": session_id, "dispatch_id": dispatch_id},
                    now,
                )
            note("quarantined" if record["quarantine"] else "quarantine_empty", {**record, **extra})

    def _retire_unresolved(self, row: ObjectRow) -> None:
        """D31 at the close of an activation left uncertain (closed only once you resolve it,
        ``--as discard``): on an existing target never admitted, what the attempt appended
        beyond the session's trusted head is quarantined. An attempt already settled by its
        own end (aborted, or its prompt shown not delivered) was quarantined then; a fresh
        target's id is retired by the host."""
        document = row.document
        try:
            grant = DispatchGrant.from_dict(document.get("grant"))
        except ValueError:
            return
        outcome = document.get("outcome")
        outcome = outcome if isinstance(outcome, Mapping) else {}
        if (
            not grant.is_activation
            or grant.fresh_session
            or outcome.get("admitted") is True
            or outcome.get("delivery") != DeliveryOutcome.UNKNOWN.value
        ):
            return
        with self._runs_lock:
            run = self._runs.get(grant.dispatch_id)
        if run is not None and run.live:
            return  # its own end decides
        if grant.transition_id is not None:
            abort = self._abort_of(grant.transition_id)
            if abort is not None and abort.get("state") == ABORT_ABORTED:
                return
        store = self._require_store()
        if store.get(KIND_QUARANTINE, f"{grant.session_id}-{grant.dispatch_id}") is not None:
            return
        self._quarantine_beyond(
            grant.session_id,
            grant.dispatch_id,
            TrustedHead.from_row(store.get(KIND_SESSION, grant.session_id)),
            lambda kind, detail: self._append(
                kind,
                dispatch_id=grant.dispatch_id,
                transition_id=grant.transition_id,
                session_id=grant.session_id,
                detail=detail,
            ),
            named=True,
        )

    def _outcome(self, run: DispatchRun, ended: bool) -> dict[str, Any]:
        """The dispatch's outcome from evidence: R1's success rule on the final ``result``
        unless a decisive failure came first, and the delivery as D32 states it. A response
        start read after an activation's context was refused is withheld, never admitted
        (section 6.4 step 3): the outcome then reports no admission and no message id."""
        tracker = run.tracker
        with run.lock:
            failure = run.failure
            stderr = run.stderr_text()
            exit_code = run.exit_code
            session_started = run.session_started
            refused = run.context_refused
        admitted = tracker.admitted_message_id if refused is None else None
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
            "admitted": admitted is not None,
            "provider_message_id": admitted,
            "result": None if result is None else result_summary(result),
            "frozen": run.frozen,
            "cgroup_empty": ended,
            "ended_at": format_time(utc_now()),
        }

    def _delivery(self, run: DispatchRun) -> DeliveryOutcome:
        """D32: only a positive record of prevention is ``not_released``."""
        tracker = run.tracker
        if tracker.admitted_message_id is not None and run.context_refused is None:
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
        """One hook call: the caller's dispatch from its cgroup (or the live terminal's
        process, :meth:`_terminal_gate_call`), then the event's rule."""
        run = self._run_of(call.peer.pid)
        if run is None:
            process = self._terminal_of(call.peer.pid)
            if process is not None:
                return self._terminal_gate_call(process, call)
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
        if call.event == INSTRUCTIONS_LOADED:
            return self._instructions_loaded(run, call)
        if call.event == CONFIG_CHANGE:
            return self._config_change(run, call)
        if call.event in DIRECTORY_EVENTS:
            return self._working_directory(run, call)
        if call.event in SUBAGENT_EVENTS:
            with run.lock:
                detail = run.gate.subagent(call.event, call.payload)
            self._note(run, "subagent", {**detail, "decided_ms": _elapsed_ms(call)})
            return ALLOW
        # Every other event is recorded only.
        recorded = {**event_detail(call.event, call.payload), "decided_ms": _elapsed_ms(call)}
        self._note(run, "hook_event", recorded)
        return ALLOW

    def _config_change(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        """Section 5.7: a configuration change during the session freezes the process and
        opens ``config_changed`` (the host holds the selection); the answer blocks the change
        where the CLI lets a hook block it."""
        with run.lock:
            detail = run.gate.config_change(call.payload)
        self._freeze_for(
            run,
            "config_changed",
            ErrorCode.CONFIG_CHANGED,
            "Claude Code's configuration changed during the task; the launcher froze it.",
            {**detail, "decided_ms": _elapsed_ms(call)},
        )
        return block("a configuration change during the session is not authorized")

    def _working_directory(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        """Section 5.7: a working directory outside the project tree freezes the process;
        inside it, the event is recorded."""
        with run.lock:
            allowed, detail = run.gate.working_directory(
                call.event, call.payload, self.config.project_root
            )
        detail = {**detail, "decided_ms": _elapsed_ms(call)}
        if allowed:
            self._note(run, "working_directory", detail)
            return ALLOW
        self._freeze_for(
            run,
            "cwd_outside_tree",
            ErrorCode.CONTEXT_CHANGED,
            "Claude Code's working directory left the project tree; the launcher froze it.",
            detail,
        )
        return block(str(detail["reason"]))

    def _session_start(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        with run.lock:
            verdict = run.gate.session_start(call.payload)
            if verdict.allowed:
                run.session_started = True
        if verdict.allowed:
            self._note(run, "session_start", {**verdict.detail(), "decided_ms": _elapsed_ms(call)})
            return GateAnswer(ALLOW.decision, after=lambda: self._spawn(self._write_prompt, run))
        # SessionStart cannot block a session, so the freeze is the gate (section 5.7). A
        # rejected native /resume of an existing session keeps that session's id; what the
        # process appended to its transcript is quarantined once the process ended (D31).
        other = verdict.session_id
        if (
            verdict.source == "resume"
            and other is not None
            and other != run.grant.session_id
            and TrustedHead.from_row(self._require_store().get(KIND_SESSION, other)) is not None
        ):
            with run.lock:
                run.resumed_other = other
        self._freeze_for(
            run,
            "session_change_unauthorized",
            ErrorCode.SESSION_CHANGE_UNAUTHORIZED,
            f"An unauthorized session change was frozen: {verdict.reason}.",
            {**verdict.detail(), "decided_ms": _elapsed_ms(call)},
        )
        return block(verdict.reason or "unauthorized session change")

    def _prompt_submit(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        if run.grant.is_activation:
            # Print mode emits init before the gate: it is waited for and compared (8.2).
            run.tracker.wait_init(INIT_WAIT_SECONDS)
        with run.lock:
            verdict = run.gate.release_check(call.payload, self._release_facts(run), peer_ok=True)
            if verdict.passed and verdict.prompt_id is not None:
                problem = self._bind_released_session(run)
                if problem is None:
                    run.tracker.mark_released(verdict.prompt_id)
                else:
                    # Never released unbound: the release is withdrawn and refused as any other.
                    verdict = run.gate.withdraw_release(verdict, problem)
            if not verdict.passed and run.grant.is_activation:
                # The refusal's code closes the activation (section 8.4 step 4).
                run.fail(_refusal_code(run, verdict), f"The prompt was refused: {verdict.reason}.")
            kind = "prompt_released" if verdict.passed else "prompt_refused"
            self._note(run, kind, {**verdict.detail(), "decided_ms": _elapsed_ms(call)})
        if verdict.passed:
            return ALLOW
        return block(f"{verdict.condition}: {verdict.reason}")

    def _release_facts(self, run: DispatchRun) -> ReleaseFacts:
        """What the release check reads from the launcher's own state (caller holds the
        run's lock)."""
        row = self._require_store().get(KIND_DISPATCH, run.dispatch_id)
        reached = self._time.reached(run.deadline_ns, self._boot(), self.config.freeze_margin_ns)
        tracker = run.tracker
        controls = () if run.frozen is None else (f"a freeze ({run.frozen})",)
        return ReleaseFacts(
            dispatch_open=row is not None and row.state in (STATE_STARTING, STATE_STARTED),
            process_alive=run.launched is not None and run.exit_code is None,
            time_ok=None if reached is None else not reached,
            init_session_id=None if tracker.init is None else tracker.init_session_id,
            controls=controls,
            prompt_handed_over=run.prompt_state in HANDED_OVER,
            context_problems=tuple(self._context_problems(run)) if run.grant.is_activation else (),
        )

    def _context_problems(self, run: DispatchRun) -> list[str]:
        """Section 6.4 steps 2 to 4 for an activation (the caller holds the run's lock):
        every derived file unchanged, every file the session reports it loaded a signed piece,
        and init within your signed context."""
        context, derivation = run.context, run.derivation
        if context is None or derivation is None:
            return ["the activation's context was not derived at its start"]
        found = [
            f"{path} changed after the launch"
            for path in context_inspector.changed_files(derivation)
        ]
        found.extend(context_inspector.loaded_problems(run.gate.loaded, context))
        if run.gate.loaded_dropped:
            found.append("the session reported more instruction files than the launcher keeps")
        found.extend(
            context_inspector.init_problems(
                run.tracker.init_lists, derivation, context, run.gate.plugin_dir
            )
        )
        if run.context_refused is not None:
            found.append(run.context_refused)
        return found

    def _instructions_loaded(self, run: DispatchRun, call: GateCall) -> GateAnswer:
        """Record the file the session reports it loaded, with its digest now; for an
        activation after the release, a file that is not a signed piece freezes the process
        (``context_changed_after_release``)."""
        path = call.payload.get("file_path")
        digest = None
        if isinstance(path, str) and path.startswith("/"):
            digest = context_inspector.file_sha256(Path(path), context_inspector.MAX_PIECE_BYTES)
        with run.lock:
            record = run.gate.instructions_loaded(call.payload, digest)
            context = run.context
            problems = (
                context_inspector.loaded_problems([record], context) if context is not None else []
            )
        self._note(
            run,
            "instructions_loaded",
            {**record, "problems": problems[:3], "decided_ms": _elapsed_ms(call)},
        )
        if run.grant.is_activation and problems and record["after_release"]:
            self._spawn(self._context_after_release, run, problems[0])
        return ALLOW

    def _check_init(self, run: DispatchRun) -> None:
        """init of an activation: compared with your signed context. Before the release the
        prompt gate refuses on a difference; after it the process is frozen."""
        with run.lock:
            context, derivation = run.context, run.derivation
            released = run.gate.released is not None
            if context is None or derivation is None:
                return
            problems = context_inspector.init_problems(
                run.tracker.init_lists, derivation, context, run.gate.plugin_dir
            )
        if problems and released:
            self._context_after_release(run, problems[0])

    def _context_after_release(self, run: DispatchRun, reason: str) -> None:
        """A difference after the release (section 6.4 step 3): the process is frozen at once
        and ended, the dispatch fails ``context_changed_after_release``, nothing is admitted."""
        with run.lock:
            if run.context_refused is not None:
                return
            run.context_refused = reason
        self._freeze_for(
            run,
            "context_changed_after_release",
            ErrorCode.CONTEXT_CHANGED_AFTER_RELEASE,
            f"The session's context changed after its prompt was released: {reason}.",
            {"reason": reason},
        )
        self._kill(run, "context_changed_after_release")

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
                run.fail(_refusal_code(run, verdict), f"The prompt was withheld: {verdict.reason}.")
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

    # --- the terminal's gate calls (plan R3 6.2, 6.3) ---------------------------------------

    def _terminal_of(self, pid: int) -> InteractiveProcess | None:
        """The live terminal's process when its cgroup holds *pid*, or ``None``."""
        terminals = self._terminals
        process = None if terminals is None else terminals.live
        if process is None or not isinstance(process.cgroup, Cgroup):
            return None
        found = process_cgroup(pid)
        if found is None or found != _cgroup_relative(process.cgroup.path):
            return None
        return process

    def _terminal_gate_call(self, process: InteractiveProcess, call: GateCall) -> GateAnswer:
        """One hook call of the live terminal's process: R1a's checks of the caller (a
        dispatch hint names its executor dispatch; the caller is the run user), then the
        event's rule on its process gate, under its lock. The launcher acts as it does for a
        dispatch's process: an unauthorized session change, a configuration change or a
        working directory outside the project tree freezes it."""
        start, gate = process.start, process.gate
        if call.dispatch_hint is not None and call.dispatch_hint != start.exec_dispatch_id:
            refused = {"event": call.event, "reason": "dispatch_id"}
            self._note_terminal(process, "gate_refused", refused)
            return block("the call names another dispatch")
        if call.peer.uid != gate.run_uid:
            self._note_terminal(process, "gate_refused", {"event": call.event, "reason": "user"})
            return block("the caller is not the run user")
        self._retire_terminal_link(process.terminal_id, "gate_call")
        if call.event == SESSION_START:
            return self._terminal_session_start(process, call)
        if call.event == USER_PROMPT_SUBMIT:
            with process.lock:
                verdict = gate.prompt_submit(call.payload, process.gate_facts(), peer_ok=True)
            kind = "prompt_released" if verdict.passed else "prompt_refused"
            released = {**verdict.detail(), "decided_ms": _elapsed_ms(call)}
            self._note_terminal(process, kind, released)
            if verdict.passed:
                return ALLOW
            return block(f"{verdict.condition}: {verdict.reason}")
        if call.event in {PRE_TOOL_USE, POST_TOOL_USE}:
            with process.lock:
                allowed, detail = gate.tool_call(call.event, call.payload)
            self._note_terminal(process, "tool_call", {**detail, "decided_ms": _elapsed_ms(call)})
            return ALLOW if allowed else block(str(detail["reason"]))
        if call.event == PRE_COMPACT:
            with process.lock:
                reached = self._terminal_deadline_reached(gate.deadline_dispatch())
                allowed, detail = gate.compaction(call.payload, deadline_reached=reached)
            kind = "compaction" if allowed else "compaction_refused"
            self._note_terminal(process, kind, {**detail, "decided_ms": _elapsed_ms(call)})
            return ALLOW if allowed else block(str(detail["reason"]))
        if call.event == INSTRUCTIONS_LOADED:
            path = call.payload.get("file_path")
            digest = None
            if isinstance(path, str) and path.startswith("/"):
                digest = context_inspector.file_sha256(
                    Path(path), context_inspector.MAX_PIECE_BYTES
                )
            with process.lock:
                record = gate.instructions_loaded(call.payload, digest)
            loaded = {**record, "decided_ms": _elapsed_ms(call)}
            self._note_terminal(process, "instructions_loaded", loaded)
            return ALLOW
        if call.event == CONFIG_CHANGE:
            with process.lock:
                detail = gate.config_change(call.payload)
            changed = {**detail, "decided_ms": _elapsed_ms(call)}
            self._freeze_terminal(process, "config_changed", changed)
            return block("a configuration change during the session is not authorized")
        if call.event in DIRECTORY_EVENTS:
            with process.lock:
                allowed, detail = gate.working_directory(
                    call.event, call.payload, self.config.project_root
                )
            detail = {**detail, "decided_ms": _elapsed_ms(call)}
            if allowed:
                self._note_terminal(process, "working_directory", detail)
                return ALLOW
            self._freeze_terminal(process, "cwd_outside_tree", detail)
            return block(str(detail["reason"]))
        if call.event in SUBAGENT_EVENTS:
            with process.lock:
                detail = gate.subagent(call.event, call.payload)
            self._note_terminal(process, "subagent", {**detail, "decided_ms": _elapsed_ms(call)})
            return ALLOW
        # Every other event is recorded only.
        recorded = {**event_detail(call.event, call.payload), "decided_ms": _elapsed_ms(call)}
        self._note_terminal(process, "hook_event", recorded)
        return ALLOW

    def _terminal_session_start(self, process: InteractiveProcess, call: GateCall) -> GateAnswer:
        """R1a's start gate on the terminal's process (section 5.7): ``SessionStart`` cannot
        block a session, so an unauthorized change is frozen."""
        with process.lock:
            verdict = process.gate.session_start(call.payload)
        detail = {**verdict.detail(), "decided_ms": _elapsed_ms(call)}
        if verdict.allowed:
            self._note_terminal(process, "session_start", detail)
            return ALLOW
        self._freeze_terminal(process, "session_change_unauthorized", detail)
        return block(verdict.reason or "unauthorized session change")

    def _terminal_deadline_reached(self, dispatch_id: str | None) -> bool | None:
        """Whether the deadline of *dispatch_id*, the dispatch the process gate names
        (:meth:`ProcessGate.deadline_dispatch`), is reached by the time bound less the freeze
        margin: its effective deadline once an extension set one, otherwise its granted one.
        ``False`` when none applies, ``None`` without a time bound, and ``True`` for a
        dispatch whose deadline the launcher cannot read."""
        if dispatch_id is None:
            return False
        row = self._require_store().get(KIND_DISPATCH, dispatch_id)
        document: Mapping[str, Any] = {} if row is None else row.document
        effective = document.get("effective_deadline_at")
        grant = document.get("grant")
        try:
            if isinstance(effective, str):
                deadline = parse_time(effective, "effective_deadline_at")
            elif isinstance(grant, dict):
                deadline = DispatchGrant.from_dict(grant).deadline_at
            else:
                return True
        except (TypeError, ValueError):
            return True
        return self._time.reached(to_unix_ns(deadline), self._boot(), self.config.freeze_margin_ns)

    def _note_terminal(
        self, process: InteractiveProcess, kind: str, detail: Mapping[str, Any]
    ) -> int:
        """Append a record of the terminal's process: by its session, with the terminal and its
        executor dispatch in the detail (no dispatch of the host's names it)."""
        start = process.start
        return self._append(
            kind,
            session_id=start.claude_session_id,
            detail={
                "terminal_id": process.terminal_id,
                "exec_dispatch_id": start.exec_dispatch_id,
                **detail,
            },
        )

    def _freeze_terminal(
        self, process: InteractiveProcess, reason: str, detail: Mapping[str, Any]
    ) -> bool:
        """Freeze the terminal's process for *reason*, as R1a freezes a dispatch's (section
        5.7): new work closed at its gate, its cgroup frozen, then the record that opens
        *reason*; ``True`` once the kernel confirms ``frozen 1``. Unlike a dispatch's freeze,
        it suspends no exec token over the control path."""
        with process.lock:
            process.gate.close(reason)
        cgroup = process.cgroup
        confirmed = False
        if isinstance(cgroup, Cgroup):
            with contextlib.suppress(CgroupError):
                confirmed = cgroup.freeze(FREEZE_TIMEOUT_SECONDS)
        self._note_terminal(process, reason, {**detail, "frozen": confirmed})
        return confirmed

    # --- watching -------------------------------------------------------------------------------

    def _watch(self) -> None:
        while not self._stopping.wait(WATCH_SECONDS):
            try:
                self._check_clocks()
                for run in self._live_runs():
                    self._check_run(run)
                self._check_terminal()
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
        with run.lock:
            deadline_ns = run.deadline_ns
        reached = self._time.reached(
            deadline_ns,
            self._boot() + WATCH_AHEAD_NS,
            self.config.freeze_margin_ns,
        )
        if reached:
            with run.lock:
                cause = run.step_cause or "deadline"
            self._spawn_deadline(run, ErrorCode.EXECUTION_TIMEOUT, cause, deadline_ns)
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
        self._check_allowance(run, now)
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

    def _check_allowance(self, run: DispatchRun, now: float) -> None:
        """Section 8.4 step 5: an activation whose first prompt was handed over with no
        response within the start-up allowance (120 s in print mode, counted from the
        process's start) is frozen and ended; its delivery stays ``unknown``, so the host
        holds it uncertain and nothing is replayed."""
        if not run.grant.is_activation:
            return
        allowance = self.config.activation_allowance_seconds
        started = run.started_monotonic
        with run.lock:
            if (
                started is None
                or now - started < allowance
                or run.prompt_state not in HANDED_OVER
                or run.admission_recorded
                or run.tracker.result is not None
                or run.allowance_passed
                or run.frozen is not None
                or run.held is not None
                or run.deadline_action
                or run.aborted
            ):
                return
            run.allowance_passed = True
            run.gate.close("startup_allowance")
            run.fail(
                ErrorCode.OUTCOME_UNKNOWN,
                f"No response to the first prompt within the start-up allowance "
                f"({allowance:g} s); the launcher froze and ended the process. The prompt may "
                "have reached the provider: its delivery is unknown.",
            )
        # Journal details carry integers only: the allowance in milliseconds.
        self._note(run, "startup_allowance_passed", {"ms": round(allowance * 1000)})
        self._spawn(self._end_unanswered, run)

    def _end_unanswered(self, run: DispatchRun) -> None:
        """The start-up allowance passed: B frozen (the kernel confirms), the exec service told
        to freeze and end its tools, then its process ended (section 6.6's order)."""
        self._freeze(run, "startup_allowance")
        self._control_now(run, "freeze_tools")
        self._control_now(run, "terminate_tools")
        self._kill(run, "startup_allowance")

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
        return _expected_program(run.directory, argv)

    def _check_terminal(self) -> None:
        """R1a's watch over the live terminal's process (section 5.7): its per-launch link
        removed by the fallback time at the latest, and the backstop on its programs."""
        terminals = self._terminals
        with self._runs_lock:
            launch = self._terminal_launch
        process = None if terminals is None else terminals.live
        if launch is None or process is None or process.terminal_id != launch.terminal_id:
            return
        if not launch.link_retired and time.monotonic() - launch.started > LINK_FALLBACK_SECONDS:
            self._retire_terminal_link(launch.terminal_id, "timeout")
        self._check_terminal_programs(process, launch)

    def _check_terminal_programs(
        self, process: InteractiveProcess, launch: _TerminalLaunch
    ) -> None:
        """The backstop on the terminal's process, as on a dispatch's (section 5.7): a program
        in its cgroup the launcher did not start or expect freezes it. The root is the process
        the launcher started, known by its pid; a child still showing the root's command line
        has not executed its program yet and is looked at again next round. Once new work is
        closed (the process frozen or ending) nothing is left to check."""
        cgroup = process.cgroup
        with process.lock:
            stopped = process.gate.stopped
        if stopped is not None or not isinstance(cgroup, Cgroup):
            return
        try:
            pids = cgroup.procs()
        except CgroupError:
            return
        root = process_cmdline(launch.pid)
        for pid in pids:
            if pid == launch.pid:
                continue
            argv = process_cmdline(pid)
            if not argv or argv in (root, launch.root_cmdline) or launch.checked.get(pid) == argv:
                continue
            launch.checked[pid] = argv
            if _expected_program(launch.directory, argv):
                continue
            self._freeze_terminal(
                process,
                "unexpected_program",
                {
                    "pid": pid,
                    "uid": process_uid(pid),
                    "program": Path(argv[0]).name,
                    "argv_sha256": hashlib.sha256(canonical_json({"argv": list(argv)})).hexdigest(),
                },
            )
            return

    def _spawn_deadline(
        self, run: DispatchRun, code: ErrorCode, cause: str, deadline_ns: int | None = None
    ) -> None:
        """Begin the deadline action once. For the deadline itself (*deadline_ns*, the one the
        watch found reached), only while it is still the effective one: an extension committed
        in between, under the same lock, wins (D30)."""
        with run.lock:
            if run.deadline_action:
                return
            if deadline_ns is not None and run.deadline_ns != deadline_ns:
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
        confirmed = self._freeze(run, cause)
        with run.lock:
            deadline = run.deadline_ns
            instant = run.freeze_instant
        if confirmed and instant is not None and instant.upper_ns > deadline:
            # A confirmation that cannot be shown before the deadline (section 6.6): its bound's
            # U - deadline is the most it can be late, L - deadline (at least 0) the least.
            # A freeze confirmed earlier, for another cause, is judged at its own instant.
            self._note(
                run,
                "freeze_late",
                {
                    "lateness_ns": instant.upper_ns - deadline,
                    "min_lateness_ns": max(0, instant.lower_ns - deadline),
                    "cause": cause,
                },
            )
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
        if confirmed:
            instant = self._time.instant(self._boot())
            with run.lock:
                run.freeze_instant = instant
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
        with store.transaction():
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
        for row in store.objects(KIND_DRAIN, states=(DRAIN_APPLYING,), limit=100_000):
            # A stand-in's drain the previous incarnation left applying: its process was in
            # the cgroup the sweep killed, so the drain applied, its exit as the sweep shows.
            entry = sweep.get(CGROUP_PREFIX + str(row.document.get("standin")))
            empty = self._cgroup_problem is None and (entry is None or entry.get("killed") is True)
            now = utc_now()
            done = {
                **row.document,
                "state": DRAIN_APPLIED,
                "launch_exit": "exit_confirmed" if empty else "exit_unknown",
                "ended_at": format_time(now),
                "settled_by": "launcher_restart",
            }
            with store.transaction():
                self._put_drain(done, now, begun=False)
                command_id = row.document.get("command_id")
                if isinstance(command_id, str) and store.command(command_id) is not None:
                    store.update_receipt(command_id, _drain_applied_receipt(command_id, done), now)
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

    def dispatch_document(self, dispatch_id: str, *, reconcile: bool = False) -> dict[str, Any]:
        """``GET /l1/dispatches/<id>``. With *reconcile*, the host's reconciliation read
        (section 8.6): under the command guard, so no opening interleaves, an id never opened
        is tombstoned in the same transaction and answered ``never_opened``; an opening of it
        still in flight is refused from then on. A plain read never writes: it shows a
        tombstone that exists, and answers 404 for an id it does not know."""
        store = self._require_store()
        row: ObjectRow | None
        if reconcile:
            now = utc_now()
            with self._guard, store.transaction():
                row, created = store.read_or_tombstone(
                    KIND_DISPATCH,
                    dispatch_id,
                    tombstone_kind=KIND_TOMBSTONE,
                    state=STATE_NEVER_OPENED,
                    document={"dispatch_id": dispatch_id, "tombstoned_at": format_time(now)},
                    at=now,
                )
                if created:
                    self._append("dispatch_tombstoned", dispatch_id=dispatch_id)
        else:
            row = store.get(KIND_DISPATCH, dispatch_id) or store.get(KIND_TOMBSTONE, dispatch_id)
        if row is None:
            raise LauncherRefusalError(
                404, ErrorCode.INVALID_REQUEST, f"No dispatch with id {dispatch_id} was opened."
            )
        records = store.records(dispatch_id=dispatch_id, limit=MAX_DISPATCH_RECORDS)
        if row.kind == KIND_TOMBSTONE:
            # Never opened: the tombstone and its record, no grant to show.
            return {
                "boot_ns": self._boot(),
                "dispatch": row.to_dict(),
                "records": [record.to_dict() for record in records],
            }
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

    def context_document(
        self, session_id: str | None, *, as_is: bool = False, engagement_id: str | None = None
    ) -> dict[str, Any]:
        """What a session would load beyond the brief and Claude Code's own system prompt,
        and, for an existing session, its history head (section 6.4); *as_is*, the head of
        its transcript as it is, for an adoption's document (:meth:`_session_as_is`). With
        *engagement_id*, its worker plugin's entry as hashed now (``skills``) or what differs
        from its record (``skill_problems``; R2 section 8.1)."""
        session: dict[str, Any] | None = None
        if session_id is not None and as_is:
            session = self._session_as_is(session_id)
        elif session_id is not None:
            session = self._session_context(session_id)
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
        try:
            home: Path | None = (
                self._run_user.home if self._run_user is not None else self.config.run_user_home()
            )
        except ValueError:
            home = None
        derivation = context_inspector.derive(self.config.project_root, home)
        skills, skill_problems = self._context_skills(engagement_id)
        return {
            "boot_ns": self._boot(),
            "claude_code": self._claude_code,
            "builtin_tools_sha256": builtin,
            "instructions": [piece.to_dict() for piece in derivation.pieces],
            "derivation": derivation.to_dict(),
            "skills": skills,
            "skill_problems": skill_problems,
            "mcp_servers": [],
            "agents": [],
            "output_style": "default",
            "managed_hooks": MANAGED_HOOKS,
            "added_context": [],
            "session": session,
        }

    def _session_as_is(self, session_id: str) -> dict[str, Any]:
        """Session *session_id*'s transcript as it is, for an adoption's document (section
        8.4 step 8): its head as ``pinned_at_enrollment``, what an attempt left uncertain may
        have added included, beside the trusted head the record holds. A read only: nothing
        is pinned until your signed adoption reaches the launcher (``close_dispatch``)."""
        store = self._require_store()
        try:
            home = self.config.run_user_home()
        except ValueError as exc:
            raise LauncherRefusalError(503, ErrorCode.SESSION_UNAVAILABLE, f"{exc}.") from None
        path = transcript_path(home, str(self.config.project_root), session_id)
        process = self._session_process(session_id)
        with self._guard:
            trusted = TrustedHead.from_row(store.get(KIND_SESSION, session_id))
            try:
                info: os.stat_result | None = path.lstat()
            except FileNotFoundError:
                info = None
            except OSError as exc:
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, f"The transcript cannot be read: {exc}."
                ) from None
            if info is not None and not stat.S_ISREG(info.st_mode):
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, "The transcript is not a regular file."
                )
            try:
                head = None if info is None else transcript_head(path)
            except (OSError, ValueError) as exc:
                raise LauncherRefusalError(
                    503, ErrorCode.SESSION_UNAVAILABLE, f"The transcript cannot be read: {exc}."
                ) from None
        history = (
            None
            if head is None
            else HistoryHead(HistoryKind.PINNED_AT_ENROLLMENT, head.sha256, head.through)
        )
        return {
            "session_id": session_id,
            "present": head is not None,
            "history": None if history is None else history.to_dict(),
            "trusted": None if trusted is None else trusted.history.to_dict(),
            "process": process,
            "as_is": True,
        }

    def _session_context(self, session_id: str) -> dict[str, Any]:
        store = self._require_store()
        try:
            home = self.config.run_user_home()
        except ValueError as exc:
            raise LauncherRefusalError(503, ErrorCode.SESSION_UNAVAILABLE, f"{exc}.") from None
        path = transcript_path(home, str(self.config.project_root), session_id)
        process = self._session_process(session_id)
        with self._guard:
            row = store.get(KIND_SESSION, session_id)
            if row is not None and isinstance(row.document.get("history"), dict):
                return {
                    "session_id": session_id,
                    "present": path.is_file(),
                    "history": row.document["history"],
                    "process": process,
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
                return {
                    "session_id": session_id,
                    "present": False,
                    "history": None,
                    "process": process,
                }
            history = HistoryHead(HistoryKind.PINNED_AT_ENROLLMENT, head.sha256, head.through)
            now = utc_now()
            with store.transaction():
                store.put(KIND_SESSION, session_id, STATE_PINNED, pinned_document(head, now), now)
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
        return {
            "session_id": session_id,
            "present": True,
            "history": history.to_dict(),
            "process": process,
        }

    def _session_process(self, session_id: str) -> dict[str, Any] | None:
        """The live process of *session_id* the launcher supervises (a dispatch's run, or the
        test profile's stand-in), or ``None``: in print mode a session has a process only while
        a turn runs."""
        for run in self._live_runs():
            if run.grant.session_id == session_id:
                launched = run.launched
                return {
                    "turn_running": True,
                    "dispatch_id": run.dispatch_id,
                    "incarnation": None if launched is None else launched.incarnation.to_dict(),
                }
        standin = self._standin_of(session_id)
        return None if standin is None else standin.facts()

    # --- the test profile's session stand-ins (IT-13c (f), (g)) ----------------------------

    def test_session(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /l1/test/session``, under the test profile only: ``start`` a live stand-in
        process for a session, ``restart`` it (a new incarnation), ``takeover`` (a new writer
        generation of the same process), send it an ordinary ``input`` (one fixed line on its
        standard input, which the fake CLI counts) or ``stop`` it. The answer is the session's
        process as ``/l1/context`` reports it."""
        if not self.config.test_profile:
            raise LauncherRefusalError(404, ErrorCode.INVALID_REQUEST, "There is no such route.")
        session_id = document.get("session_id")
        op = document.get("op")
        if (
            set(document) != TEST_SESSION_KEYS
            or not is_uuid(session_id)
            or op not in TEST_SESSION_OPS
        ):
            raise LauncherRefusalError(
                400,
                ErrorCode.INVALID_REQUEST,
                "A stand-in takes session_id and op (start, restart, takeover, input or stop).",
            )
        session = str(session_id)
        current = self._standin_of(session)
        if op in {"takeover", "input"} and current is None:
            raise LauncherRefusalError(
                409, ErrorCode.INVALID_REQUEST, f"No stand-in of session {session} runs."
            )
        if op == "input" and current is not None:
            self._write_standin(current)
            return {"session_id": session, "process": current.facts()}
        if op == "takeover" and current is not None:
            with self._runs_lock:
                current.writer_generation += 1
                self._generations[session] = current.writer_generation
            self._append("standin_takeover", session_id=session, detail=current.facts())
            return {"session_id": session, "process": current.facts()}
        if current is not None and op in {"restart", "stop"}:
            self._end_standin(current, str(op))
        if op == "stop":
            return {"session_id": session, "process": None}
        if current is not None and op == "start":
            raise LauncherRefusalError(
                409, ErrorCode.INVALID_REQUEST, f"A stand-in of session {session} already runs."
            )
        if any(run.grant.session_id == session for run in self._live_runs()):
            raise LauncherRefusalError(
                409, ErrorCode.SESSION_UNAVAILABLE, f"A turn of session {session} runs."
            )
        with self._guard:
            # Under the guard, as a terminal's intake: neither starts while the other holds the
            # slot (plan R3 6.1).
            holder = self._terminal_holder()
            if holder is not None:
                if holder["terminal"] is not None:
                    message = f"Terminal {holder['terminal']} holds the slot."
                else:
                    message = f"The terminal command {holder['pending']} holds the slot."
                raise LauncherRefusalError(409, ErrorCode.SESSION_UNAVAILABLE, message)
            with self._runs_lock:
                generation = self._generations.get(session, 0) + 1
                self._generations[session] = generation
                standin = StandIn(session, generation)
                self._standins[session] = standin
        self._launches.put(standin)
        if not standin.ready.wait(START_WAIT_SECONDS) or standin.launched is None:
            with self._runs_lock:
                if self._standins.get(session) is standin:
                    del self._standins[session]
            raise LauncherRefusalError(
                409,
                ErrorCode.SESSION_UNAVAILABLE,
                f"The stand-in of session {session} did not start: {standin.error}",
            )
        return {"session_id": session, "process": standin.facts()}

    def _write_standin(self, standin: StandIn) -> None:
        """One ordinary input to a live stand-in: :data:`STANDIN_INPUT` on its standard input,
        recorded (``standin_input``)."""
        launched = standin.launched
        stream = None if launched is None else launched.process.stdin
        try:
            if stream is None:
                raise OSError("the stand-in has no standard input")
            with standin.lock:
                if standin.ended:
                    raise OSError("the stand-in has ended")
                stream.write(STANDIN_INPUT)
                stream.flush()
        except OSError as exc:
            raise LauncherRefusalError(
                409,
                ErrorCode.SESSION_UNAVAILABLE,
                f"The stand-in of session {standin.session_id} took no input: {exc}",
            ) from None
        self._append(
            "standin_input",
            session_id=standin.session_id,
            detail={"standin_id": standin.standin_id, "bytes": len(STANDIN_INPUT)},
        )

    def _standin_of(self, session_id: str) -> StandIn | None:
        """The live stand-in of *session_id*, if any."""
        with self._runs_lock:
            standin = self._standins.get(session_id)
        return standin if standin is not None and standin.live else None

    def _launch_standin(self, standin: StandIn) -> None:
        """Start a stand-in on the main loop: the fake CLI's persistent mode through its own
        per-launch link, in its own cgroup, under the launch's Landlock rules, as the run
        user."""
        owner = self._owner
        run_user = self._run_user
        cgroup: Cgroup | None = None
        try:
            if owner is None or run_user is None or self._stopping.is_set():
                raise LaunchError("helper", "the launcher is not ready to launch")
            cgroup = owner.create_cgroup(standin.standin_id)
            directory = owner.prepare(standin.standin_id, self.config.claude_bin)
            standin.directory = directory
            plan = LaunchPlan(
                standin.standin_id,
                (str(directory.exe), STANDIN_ARG, standin.session_id),
                {**self._base_environment(), "PATH": f"{directory.bin_dir}:/usr/bin:/bin"},
                self.config.project_root,
                self.launch_rules(directory, run_user.home),
                run_user,
                cgroup,
            )
            launched = owner.launch(plan, require_main_thread=self._require_main_thread)
            launched.directory = directory
            standin.launched = launched
            self._append(
                "standin_started",
                session_id=standin.session_id,
                detail={**standin.facts(), "cgroup": cgroup.name},
            )
        except Exception as exc:  # a stand-in that cannot start is refused, never a crash
            standin.error = f"{type(exc).__name__}: {exc}"
            self.log.warning("the stand-in of %s did not start: %s", standin.session_id, exc)
            if cgroup is not None:
                cgroup.remove()
            if owner is not None and standin.directory is not None:
                owner.discard(standin.directory)
        finally:
            standin.ready.set()

    def _end_standin(self, standin: StandIn, reason: str) -> bool:
        """End a stand-in by its cgroup (once); ``True`` when the kernel confirmed it empty."""
        with standin.lock:
            if standin.exit_confirmed is not None:
                return standin.exit_confirmed
            with self._runs_lock:
                standin.ended = True
                if self._standins.get(standin.session_id) is standin:
                    del self._standins[standin.session_id]
            launched = standin.launched
            if launched is None:
                standin.exit_confirmed = True
                return True
            try:
                confirmed = launched.cgroup.kill(KILL_TIMEOUT_SECONDS)
            except (CgroupError, OSError) as exc:
                self.log.warning("the stand-in's cgroup could not be killed: %s", exc)
                confirmed = False
            with contextlib.suppress(subprocess.TimeoutExpired):
                launched.process.wait(KILL_TIMEOUT_SECONDS)
            for stream in (
                launched.process.stdin,
                launched.process.stdout,
                launched.process.stderr,
            ):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
            if confirmed:
                launched.cgroup.remove()
            if self._owner is not None and standin.directory is not None:
                self._owner.discard(standin.directory)
            standin.exit_confirmed = confirmed
            self._append(
                "standin_ended",
                session_id=standin.session_id,
                detail={
                    "standin_id": standin.standin_id,
                    "reason": reason,
                    "exit_confirmed": confirmed,
                    "incarnation": launched.incarnation.to_dict(),
                    "writer_generation": standin.writer_generation,
                },
            )
            return confirmed

    # --- R3: the interactive process (plan R3 6.1 to 6.6) ------------------------------------

    def _start_terminals(self, owner: ProcessOwner, swept: list[dict[str, Any]]) -> None:
        """The interactive side at the start, after the sweep and before R1a's reconciliation:
        the owner over the launcher's store and record; the terminals and turns the previous
        instance left, ended by the sweep's evidence (a terminal's cgroup emptied when the
        sweep found none of it or the kernel confirmed it emptied, not emptied otherwise,
        unknown when no sweep ran); then the terminal commands it left ``applying``. Without a
        run user (its configuration failed at the start) the owner holds the launcher's own
        user, which nothing reads: every start is then refused ``config_changed``."""
        store = self._require_store()
        tracker = TurnTracker(store, self._publish_turn)
        run_uid = os.geteuid() if self._run_user is None else self._run_user.uid
        terminals = InteractiveOwner(
            store,
            tracker,
            self._publish_terminal,
            cgroups=_TerminalCgroups(owner),
            run_uid=run_uid,
            window=self._terminal_window,
        )
        sweep = {str(entry.get("cgroup")): entry for entry in swept}
        swept_all = self._cgroup_problem is None

        def emptied(terminal_id: str) -> bool | None:
            if not swept_all:
                return None
            entry = sweep.get(CGROUP_PREFIX + terminal_id)
            return entry is None or entry.get("killed") is True or entry.get("removed") is True

        reconciled = terminals.reconcile(emptied)
        self._terminals = terminals
        self._terminal_reads = TerminalReads(terminals)
        self._settle_terminal_commands(reconciled.terminals)

    def _settle_terminal_commands(self, ended: Sequence[TerminalFacts]) -> None:
        """Answer each ``terminal_start`` and ``set_mode`` the previous instance left
        ``applying``: no process outlives the launcher. A start is ``applied`` with
        ``process_lost`` when the reconciliation ended its terminal with a process (the
        terminal of its executor dispatch: each start carries its own), and ``refused:
        launcher_restarted`` otherwise; a headless ``set_mode`` is ``applied``. They are
        answered first: R1a's reconciliation answers every command still ``applying`` as a
        ``start``."""
        store = self._require_store()
        by_dispatch = {facts.exec_dispatch_id: facts for facts in ended}
        last = self._terminal_facts()
        kinds = {kind.value for kind in TERMINAL_OPS}
        for row in store.commands(state=ReceiptState.APPLYING.value, limit=100_000):
            if row.kind not in kinds:
                continue
            payload = row.envelope.get("payload")
            start = payload.get("start") if isinstance(payload, dict) else None
            state = ReceiptState.APPLIED
            reason: str | None = None
            detail: dict[str, Any] = {"terminal": last}
            if isinstance(start, dict):
                facts = by_dispatch.get(str(start.get("exec_dispatch_id")))
                if facts is not None and facts.process is not None:
                    detail = {"terminal": facts.to_dict(), "process_lost": True}
                else:
                    state, reason = ReceiptState.REFUSED, "launcher_restarted"
                    detail = {"terminal": last if facts is None else facts.to_dict()}
            receipt = CommandReceipt(row.command_id, row.kind, state, reason, detail)
            with store.transaction():
                store.update_receipt(row.command_id, receipt.to_dict(), utc_now())

    def _publish_terminal(self, facts: TerminalFacts) -> int:
        """A terminal's facts as a ``terminal`` record, by its session (plan R3 6.1). The owner
        calls it inside its store's transaction, from any thread, a PTY reader's included: it
        takes no lock of the launcher's own."""
        return self._append(
            TERMINAL_KIND, session_id=facts.claude_session_id, detail=facts.to_dict()
        )

    def _publish_turn(self, record: TurnRecord) -> int:
        """A turn's record as a ``turn`` record (plan R3 6.4), each time the tracker changes
        it."""
        return self._append(TURN_KIND, detail=record.to_dict())

    def _terminal_window(self, recorded_at: datetime) -> str | None:
        """Why a terminal command the host recorded at *recorded_at* may no longer apply (plan
        R3 6.6): ten seconds may have passed by the latest reading of the host's clock the
        time bound allows, or there is no time bound. ``None`` while it may apply."""
        reached = self._time.reached(to_unix_ns(recorded_at) + WINDOW_NS, self._boot(), 0)
        return None if reached is False else WINDOW_PASSED

    def _terminal_facts(self) -> dict[str, Any] | None:
        """The live terminal's facts, else the last terminal's, else ``None``."""
        terminals = self._terminals
        facts = None if terminals is None else terminals.facts()
        return None if facts is None else facts.to_dict()

    def _require_terminals(self) -> InteractiveOwner:
        if self._terminals is None:
            raise RuntimeError("the launcher is not started")
        return self._terminals

    def _terminal_holder(self) -> dict[str, Any] | None:
        """What holds the slot on the interactive side, as a refusal names it: the live
        terminal, or the last one while its cgroup is not found empty (R1a D12: nothing starts
        until it is), and a terminal start or end queued; ``None`` when nothing does."""
        terminals = self._terminals
        pending = self._terminal_op
        terminal: str | None = None
        if terminals is not None:
            live = terminals.live
            if live is not None:
                terminal = live.terminal_id
            else:
                facts = terminals.facts()
                if facts is not None and facts.cgroup_empty is False:
                    terminal = facts.terminal_id
        if terminal is None and pending is None:
            return None
        return {
            "terminal": terminal,
            "pending": None if pending is None else pending.command.command_id,
        }

    def _begin_terminal(
        self, command: LauncherCommand
    ) -> tuple[CommandReceipt, _TerminalOp | None]:
        """Check a ``terminal_start`` or ``set_mode`` at intake, under the guard (plan R3 6.1);
        the first refusal that applies answers: the payload; the launch loop; the slot (a
        print run or a stand-in live, another terminal command queued); the owner's fence; for
        a start, R1a's checks in R1a's order and the worker plugin it carries. Otherwise its
        intent is recorded (``applying``) and the launch loop applies it."""

        def answer(
            state: ReceiptState, reason: str, detail: Mapping[str, Any]
        ) -> tuple[CommandReceipt, None]:
            return _receipt(command, state, reason, detail), None

        request: StartCommand | ModeCommand
        try:
            if command.kind is LauncherCommandKind.SET_MODE:
                request = ModeCommand.from_dict(command.payload)
            else:
                request = StartCommand.from_dict(command.payload)
        except (TypeError, ValueError) as exc:
            return answer(ReceiptState.REFUSED, "invalid_payload", {"message": str(exc)})
        terminals = self._terminals
        if terminals is None or not self._loop_running.is_set():
            return answer(
                ReceiptState.REFUSED,
                "launch_unavailable",
                {"message": "the launch loop is not running"},
            )
        runs = self._live_runs()
        with self._runs_lock:
            standins = [standin for standin in self._standins.values() if standin.live]
        if runs:
            return answer(ReceiptState.NOT_APPLIED, SLOT_BUSY, {"running": runs[0].dispatch_id})
        if standins:
            running = {"running": standins[0].standin_id}
            return answer(ReceiptState.NOT_APPLIED, SLOT_BUSY, running)
        pending = self._terminal_op
        if pending is not None:
            queued = {"pending": pending.command.command_id}
            return answer(ReceiptState.NOT_APPLIED, SLOT_BUSY, queued)
        fenced = terminals.check(request.seen)
        if fenced is not None:
            return answer(ReceiptState.NOT_APPLIED, fenced, {"terminal": self._terminal_facts()})
        start = request.start
        plugin: _LaunchPlugin | None = None
        if start is not None:
            problem = self._terminal_problem(start)
            if problem is not None:
                return answer(ReceiptState.REFUSED, problem[0], {"message": problem[1]})
            record = self._plugin_record(start.engagement_id)
            try:
                plugin = None if record is None else self._checked_plugin(record)
            except DecisionCheckError as exc:
                return answer(ReceiptState.REFUSED, exc.code.value, {"message": exc.message})
        receipt = _receipt(
            command, ReceiptState.APPLYING, None, {"terminal": self._terminal_facts()}
        )
        return receipt, _TerminalOp(command, request, plugin)

    def _terminal_problem(self, start: TerminalStart) -> tuple[str, str] | None:
        """R1a's checks before a launch, in R1a's order, for a terminal's start: the user
        configuration written at the start, the launch check, and the session's transcript (a
        new session's id unused, a resumed one's transcript a regular file). The refusal's
        reason and message, or ``None``."""
        if self._baseline is None or self._run_user is None:
            return (
                ErrorCode.CONFIG_CHANGED.value,
                "the user configuration was not written at the launcher's start",
            )
        try:
            check_launch(self.config, self._baseline, self._environ, self._claude_args)
        except LaunchCheckError as exc:
            return exc.code.value, exc.message
        session = start.claude_session_id
        transcript = transcript_path(self._run_user.home, str(self.config.project_root), session)
        if start.fresh and (transcript.exists() or transcript.is_symlink()):
            return ErrorCode.SESSION_UNAVAILABLE.value, "the new session's id is already in use"
        if not start.fresh and (transcript.is_symlink() or not transcript.is_file()):
            return ErrorCode.SESSION_UNAVAILABLE.value, f"session {session} has no transcript"
        return None

    def _run_terminal_op(self, op: _TerminalOp) -> None:
        """A queued ``terminal_start`` or ``set_mode`` on the launch loop: the owner starts or
        ends the terminal (its fence checked again), a start through a closure made for this
        command, and the owner's answer is the receipt. Anything else raised is
        ``launch_failed`` (``helper``), as for a dispatch's launch."""
        terminals = self._terminals
        request = op.request
        start = request.start

        def start_process(slave: int, cgroup: ProcessCgroup) -> StartedProcess:
            if start is None:
                raise LaunchError("helper", "a headless set_mode starts no process")
            return self._start_terminal(start, op.plugin, slave, cgroup)

        try:
            if terminals is None or self._stopping.is_set():
                raise LaunchError("helper", "the launcher is not ready to launch")
            if isinstance(request, ModeCommand):
                answer = terminals.mode(request, start_process)
            else:
                answer = terminals.start(request.seen, request.start, start_process)
        except LaunchError as exc:
            answer = self._terminal_launch_failed(exc)
        except Exception as exc:  # anything else is a failed launch, never a crash
            self.log.exception("terminal command %s failed", op.command.command_id)
            failed = LaunchError("helper", f"{type(exc).__name__}: {exc}")
            answer = self._terminal_launch_failed(failed)
        self._finish_terminal_op(op, answer)

    def _terminal_launch_failed(self, error: LaunchError) -> Answer:
        """``launch_failed`` naming the step, with the terminal's facts."""
        detail = {"step": error.step, "message": error.message, "terminal": self._terminal_facts()}
        return Answer(ReceiptState.REFUSED, LAUNCH_FAILED, detail)

    def _finish_terminal_op(self, op: _TerminalOp, answer: Answer) -> None:
        """Record *op*'s answer as its command's receipt, then free the slot it held (for an
        applied start, noting the plugin the new terminal carries); its requester answers from
        the record. A receipt that cannot be recorded stays ``applying`` until a restart
        answers it."""
        command = op.command
        receipt = answer.receipt(command.command_id, command.kind.value)
        try:
            store = self._require_store()
            with store.transaction():
                store.update_receipt(command.command_id, receipt.to_dict(), utc_now())
        except Exception:  # the slot is freed all the same
            self.log.exception(
                "the receipt of terminal command %s was not recorded", command.command_id
            )
        finally:
            with self._guard:
                terminal = answer.detail.get("terminal")
                if answer.state is ReceiptState.APPLIED:
                    self._terminal_plugin = (
                        (str(terminal["terminal_id"]), op.plugin.record.engagement_id)
                        if op.plugin is not None and isinstance(terminal, dict)
                        else None
                    )
                if self._terminal_op is op:
                    self._terminal_op = None
            op.done.set()

    def _start_terminal(
        self,
        start: TerminalStart,
        plugin: _LaunchPlugin | None,
        slave: int,
        cgroup: ProcessCgroup,
    ) -> StartedProcess:
        """The owner's start of a terminal's process (plan R3 6.1), on the launch loop: through
        its own per-launch link (by its executor dispatch), in *cgroup*, with *slave* as its
        terminal, under R1a's confinement (section 5.7) as the run user, who first accepts the
        project's trust dialog in its ``~/.claude.json``. A native binary's link is removed at
        once, a script's at the process's first hook call or by the fallback time. Raises
        ``LaunchError`` once what it made is removed; the owner clears the cgroup."""
        owner = self._owner
        run_user = self._run_user
        if owner is None or run_user is None or self._stopping.is_set():
            raise LaunchError("helper", "the launcher is not ready to launch")
        if not isinstance(cgroup, Cgroup):
            raise LaunchError("helper", "the terminal's cgroup is not one of the launcher's")
        directory = owner.prepare(start.exec_dispatch_id, self.config.claude_bin)
        plugin_dir = None if plugin is None else plugin.record.plugin_dir
        try:
            plan = LaunchPlan(
                start.exec_dispatch_id,
                self.terminal_launch_argv(start, directory, plugin_dir),
                self.terminal_launch_environment(start, directory),
                self.config.project_root,
                self.terminal_launch_rules(directory, run_user.home, plugin_dir),
                run_user,
                cgroup,
                terminal_fd=slave,
                trust_file=run_user.home / ".claude.json",
            )
            launched = owner.launch(plan, require_main_thread=self._require_main_thread)
        except LaunchError:
            owner.discard(directory)
            raise
        except Exception as exc:  # anything else is a failed launch, never a crash
            self.log.exception("the terminal launch of %s failed", start.exec_dispatch_id)
            owner.discard(directory)
            raise LaunchError("helper", f"{type(exc).__name__}: {exc}") from None
        launched.directory = directory
        launch = _TerminalLaunch(
            cgroup.name.removeprefix(CGROUP_PREFIX),
            start.exec_dispatch_id,
            start.claude_session_id,
            directory,
            launched.pid,
            launched.started_monotonic,
            process_cmdline(launched.pid),
        )
        with self._runs_lock:
            self._terminal_launch = launch
        if script_interpreter(self.config.claude_bin) is None:
            try:
                self._retire_terminal_link(launch.terminal_id, "native")
            except Exception as exc:  # the owner then clears the cgroup: nothing runs on
                self._release_terminal(owner, directory)
                raise LaunchError("helper", f"the link was not removed: {exc}") from None
        return StartedProcess(
            launched.process,
            launched.incarnation,
            plan.argv,
            lambda: self._release_terminal(owner, directory),
        )

    def _release_terminal(self, owner: ProcessOwner, directory: LaunchDirectory) -> None:
        """What a terminal's launch left, once its process has ended (or did not start): its
        launch directory removed, and the launch no longer watched."""
        with self._runs_lock:
            launch = self._terminal_launch
            if launch is not None and launch.directory is directory:
                self._terminal_launch = None
        owner.discard(directory)

    def _retire_terminal_link(self, terminal_id: str, how: str) -> None:
        """Remove the terminal's per-launch link once its process has started (section 5.7),
        once, and record it (``link_removed``)."""
        with self._runs_lock:
            launch = self._terminal_launch
            if launch is None or launch.terminal_id != terminal_id or launch.link_retired:
                return
            launch.link_retired = True
        removed = launch.directory.remove_link()
        self._append(
            "link_removed",
            session_id=launch.session_id,
            detail={
                "terminal_id": terminal_id,
                "exec_dispatch_id": launch.exec_dispatch_id,
                "how": how,
                "removed": removed,
            },
        )

    def _terminal_input(self, command: LauncherCommand) -> CommandReceipt:
        """``terminal_input`` (plan R3 6.6), under the guard: its bytes through the fenced
        terminal's arbiter, whose write bound bounds the hold; the arbiter's answer is the
        receipt."""
        try:
            request = InputCommand.from_dict(command.payload)
        except (TypeError, ValueError) as exc:
            detail = {"message": str(exc)}
            return _receipt(command, ReceiptState.REFUSED, "invalid_payload", detail)
        answer = self._require_terminals().input(command.command_id, request)
        return answer.receipt(command.command_id, command.kind.value)

    def _terminal_resize(self, command: LauncherCommand) -> CommandReceipt:
        """``terminal_resize`` (plan R3 6.6), under the guard: the window size through the
        fenced terminal's arbiter, checked and recorded as input is."""
        try:
            request = ResizeCommand.from_dict(command.payload)
        except (TypeError, ValueError) as exc:
            detail = {"message": str(exc)}
            return _receipt(command, ReceiptState.REFUSED, "invalid_payload", detail)
        answer = self._require_terminals().resize(command.command_id, request)
        return answer.receipt(command.command_id, command.kind.value)

    def terminal_output(self, terminal_id: str, offset: int, wait_seconds: float) -> dict[str, Any]:
        """``GET /l1/terminals/<id>/output`` (plan R3 6.1): the terminal's output from
        *offset*, after waiting up to *wait_seconds* for it; never under the guard, which the
        wait would hold."""
        document = self._require_reads().output(terminal_id, offset, wait_seconds)
        return {"boot_ns": self._boot(), **document}

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]:
        """``GET /l1/terminals/<id>/screen`` (plan R3 6.1): the terminal's screen snapshot."""
        return {"boot_ns": self._boot(), **self._require_reads().screen(terminal_id)}

    def test_writer(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /l1/test/writer``, under the test profile only (as ``/l1/test/session``): you
        take the live terminal's writer role at once, a new operator dispatch current at its
        gate (plan R3 6.3). The answer is the terminal's facts after the change; a terminal
        that is not live, or whose gate refuses, is ``409 terminal_unavailable``, as is a
        launcher not yet started."""
        if not self.config.test_profile:
            raise LauncherRefusalError(404, ErrorCode.INVALID_REQUEST, "There is no such route.")
        terminal_id = document.get("terminal_id")
        if set(document) != TEST_WRITER_KEYS or not is_uuid(terminal_id):
            raise LauncherRefusalError(
                400, ErrorCode.INVALID_REQUEST, "A writer change takes terminal_id alone."
            )
        with self._guard:
            terminals = self._terminals
            if terminals is None:
                raise LauncherRefusalError(
                    409, ErrorCode.TERMINAL_UNAVAILABLE, "The launcher is not started."
                )
            try:
                facts = terminals.take_control(str(terminal_id), new_id())
            except ValueError as exc:
                raise LauncherRefusalError(
                    409, ErrorCode.TERMINAL_UNAVAILABLE, f"The writer did not change: {exc}."
                ) from None
        return {"boot_ns": self._boot(), "terminal": facts.to_dict()}

    def _require_reads(self) -> TerminalReads:
        reads = self._terminal_reads
        if reads is None:
            raise LauncherRefusalError(404, ErrorCode.INVALID_REQUEST, "There is no such terminal.")
        return reads

    def _require_store(self) -> LauncherStore:
        if self._store is None:
            raise RuntimeError("the launcher is not started")
        return self._store


# --- the check report (orbital-launcher check) ---------------------------------------------------


def check_report(config: LauncherConfig) -> tuple[bool, dict[str, Any]]:
    """What ``orbital-launcher check`` reports, and whether it finds no problem: the test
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
    the verdict and operation, the transition, engagement, thread, selection revision, target,
    first task, the prompt (the brief), the deadline (never after the signed cutoff) and the
    context."""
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
    if source is not None and source.selection_revision != grant.selection_revision:
        problems.append("selection_revision")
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
    """A command as the record keeps it: a ``start``'s prompt and tokens as digests only; a
    terminal start's tokens (``terminal_start``, an interactive ``set_mode``) as
    ``exec_token_sha256`` and ``control_token_sha256``; a ``terminal_input``'s bytes as
    ``data_sha256``, their wire text's digest. It runs before the payload is checked, so it
    never raises, and a copy digests alike."""
    envelope = command.to_dict()
    payload = command.payload
    if command.kind is LauncherCommandKind.START:
        envelope["payload"] = {
            "dispatch_id": payload.get("dispatch_id"),
            **{
                f"{name}_sha256": _text_digest(payload.get(name))
                for name in ("prompt", "exec_token", "control_token")
            },
            "keys": sorted(str(key) for key in payload),
        }
    elif command.kind in TERMINAL_OPS and isinstance(payload.get("start"), dict):
        start = dict(payload["start"])
        for name in ("exec_token", "control_token"):
            if name in start:
                start[f"{name}_sha256"] = _text_digest(start.pop(name))
        envelope["payload"] = {**payload, "start": start}
    elif command.kind is LauncherCommandKind.TERMINAL_INPUT and "data" in payload:
        kept = {key: value for key, value in payload.items() if key != "data"}
        envelope["payload"] = {**kept, "data_sha256": _text_digest(payload["data"])}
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


def _expected_program(directory: LaunchDirectory | None, argv: tuple[str, ...]) -> bool:
    """ORBITAL's hook command and a launch's forwarding programs (those of *directory*), each
    run by the launcher's interpreter with ``-I`` (section 5.7)."""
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


def _refusal_code(run: DispatchRun, verdict: ReleaseVerdict) -> ErrorCode:
    """The code a refused release closes the dispatch with. A refusal because ``init``
    reports another session is ``session_mismatch`` (sections 6.5 and 8.2), the code the
    tracker's reading of that ``init`` gives, so the two never close it differently. An
    activation refused for a difference from your signed context is ``context_changed``,
    and one refused for a cutoff within the freeze margin ``cutoff_passed`` (section 8.4
    step 4). Any other refusal is ``not_started``."""
    if (CONTEXT, INIT_OTHER_SESSION) in verdict.failures:
        return ErrorCode.SESSION_MISMATCH
    if run.grant.is_activation:
        failed = {name for name, _ in verdict.failures}
        if CONTEXT in failed:
            return ErrorCode.CONTEXT_CHANGED
        if TIME in failed:
            return ErrorCode.CUTOFF_PASSED
    return ErrorCode.NOT_STARTED


def _abort_receipt(command: LauncherCommand, record: Mapping[str, Any]) -> CommandReceipt:
    """An abort's receipt from its record: ``applied`` once aborted, else ``not_applied`` with
    its reason (``admitted``, ``stale_fence``)."""
    detail = {
        "delivery": record.get("delivery"),
        "dispatch_id": record.get("dispatch_id"),
        "at": record.get("at"),
    }
    if record.get("state") == ABORT_ABORTED:
        return _receipt(command, ReceiptState.APPLIED, None, detail)
    return _receipt(command, ReceiptState.NOT_APPLIED, str(record.get("reason")), detail)


def _abort_settled(row: ObjectRow) -> dict[str, Any]:
    """The abort of a dispatch with no live run here, from its record: one that was admitted
    refuses it; one that never started, or ended without admission, is aborted with the
    delivery its outcome states (``not_released`` when it never started)."""
    outcome = row.document.get("outcome")
    if isinstance(outcome, Mapping):
        if outcome.get("admitted") is True or outcome.get("delivery") == "admitted":
            return {
                "state": ABORT_NOT_APPLIED,
                "reason": "admitted",
                "delivery": DeliveryOutcome.ADMITTED.value,
            }
        delivery = outcome.get("delivery")
        return {
            "state": ABORT_ABORTED,
            "reason": "aborted_by_operator",
            "delivery": delivery if isinstance(delivery, str) else DeliveryOutcome.UNKNOWN.value,
        }
    started = isinstance(row.document.get("start"), Mapping)
    return {
        "state": ABORT_ABORTED,
        "reason": "aborted_by_operator",
        "delivery": (DeliveryOutcome.UNKNOWN if started else DeliveryOutcome.NOT_RELEASED).value,
    }


def _pipe_pending(fd: int) -> int:
    """Bytes waiting in a pipe (``FIONREAD``)."""
    buffer = array.array("i", [0])
    fcntl.ioctl(fd, termios.FIONREAD, buffer, True)
    return int(buffer[0])


def _drain_receipt(
    command: LauncherCommand, record: Mapping[str, Any], *, revoking: bool = False
) -> CommandReceipt:
    """A drain command's answer from the drain's record: ``applied`` with the launch side's
    exit; ``revoked`` for a revocation that found nothing; for a drain, ``not_applied`` with the
    record's reason (``drain_revoked`` once revoked)."""
    state = record.get("state")
    detail = {
        "drain_id": record.get("drain_id"),
        "transition_id": record.get("transition_id"),
        "state": state,
        "reason": record.get("reason"),
        "launch_exit": record.get("launch_exit"),
    }
    if state == DRAIN_APPLIED:
        return _receipt(command, ReceiptState.APPLIED, None, detail)
    if state == DRAIN_APPLYING:
        return _receipt(command, ReceiptState.APPLYING, None, detail)
    if state == DRAIN_REVOKED:
        if revoking:
            return _receipt(command, ReceiptState.REVOKED, None, detail)
        return _receipt(command, ReceiptState.NOT_APPLIED, "drain_revoked", detail)
    if revoking:
        return _receipt(command, ReceiptState.APPLIED, None, detail)
    return _receipt(command, ReceiptState.NOT_APPLIED, str(record.get("reason")), detail)


def _drain_applied_receipt(command_id: str, record: Mapping[str, Any]) -> dict[str, Any]:
    """The final receipt of a drain applied after its ``applying`` answer."""
    detail = {
        "drain_id": record.get("drain_id"),
        "transition_id": record.get("transition_id"),
        "state": record.get("state"),
        "reason": record.get("reason"),
        "launch_exit": record.get("launch_exit"),
    }
    return CommandReceipt(
        command_id, LauncherCommandKind.DRAIN_SESSION.value, ReceiptState.APPLIED, None, detail
    ).to_dict()


def adoption_problem(
    decision: OperatorDecision, grant: DispatchGrant, document: Mapping[str, Any]
) -> str | None:
    """Why your signed *decision* does not adopt the uncertain attempt of *grant* (section
    8.4 step 8), or ``None``; *document* is the attempt's dispatch record."""
    if (
        decision.operation is not DecisionOperation.SELECT_EXISTING
        or decision.verdict is not DecisionVerdict.APPROVE
    ):
        return "the decision is not an approved selection of an existing session"
    target = decision.target
    if target is None or target.fresh or target.session_id != grant.session_id:
        return "the decision does not select the attempt's session"
    history = None if decision.context is None else decision.context.history
    if history is None or history.kind is not HistoryKind.PINNED_AT_ENROLLMENT:
        return "the decision pins no history of the transcript as it is"
    if not grant.is_activation:
        return "the dispatch is not an activation"
    outcome = document.get("outcome")
    if not isinstance(outcome, Mapping):
        return "the attempt has no recorded outcome"
    if outcome.get("admitted") is True or outcome.get("delivery") != DeliveryOutcome.UNKNOWN:
        return "the attempt's delivery is not unknown"
    return None


def _refused(command: LauncherCommand, code: ErrorCode, message: str) -> CommandReceipt:
    """A refusal receipt with the code as its reason."""
    return _receipt(command, ReceiptState.REFUSED, code.value, {"message": message})


def _load_worker_skill() -> tuple[SkillSource | None, str | None]:
    """The worker skill's sources in the release copy the launcher runs from (R2 section 8.1),
    or why they cannot be rendered."""
    try:
        return load_source(WORKER_SKILL), None
    except InstallationError as exc:
        return None, exc.message


def _plugin_of(row: ObjectRow | None) -> WorkerPlugin | None:
    """The worker plugin a ``plugin`` record holds; ``None`` for none or for a record that
    cannot be read (logged)."""
    if row is None:
        return None
    try:
        return WorkerPlugin.from_dict(row.document.get("plugin"))
    except ValueError:
        LOG.warning("the plugin record of engagement %s cannot be read", row.object_id)
        return None


def _bound_plugin(session_id: str, row: ObjectRow | None) -> tuple[SkillEntry, str] | None:
    """The worker plugin a session's activation released with (``session_skill``): its signed
    entry and directory; ``None`` when the session has no binding (scope ``off``, or released
    before R2) or its activation carried none. A binding that names a plugin and cannot be read
    raises :class:`DecisionCheckError` (``skill_files_changed``): nothing is launched on it."""
    if row is None or row.document.get("install_id") is None:
        return None
    try:
        entry = SkillEntry.from_dict(row.document.get("entry"))
        plugin_dir = row.document.get("plugin_dir")
        if not isinstance(plugin_dir, str) or not plugin_dir:
            raise ValueError("plugin_dir must be a non-empty string")
    except ValueError as exc:
        raise DecisionCheckError(
            ErrorCode.SKILL_FILES_CHANGED,
            f"session {session_id}'s worker skill binding cannot be read ({exc}); a new "
            "decision selecting the session binds it again",
        ) from None
    return entry, plugin_dir


def _check_signed_skill(context: DecisionContext, plugin: WorkerPlugin | None) -> None:
    """An activation's signed ``context.skills`` against the worker plugin the run would carry
    (R2 section 8.1): exactly that plugin's entry, or nothing when none applies. Raises
    :class:`DecisionCheckError`: ``context_changed`` for a plugin that would load unsigned or a
    signed skill nothing would load, ``skill_files_changed`` for another installation."""
    skills = context.skills
    if plugin is None:
        if skills:
            raise DecisionCheckError(
                ErrorCode.CONTEXT_CHANGED,
                f"the decision signs the skill install id {skills[0].install_id}, and no worker "
                "plugin of the engagement applies",
            )
        return
    if not skills:
        raise DecisionCheckError(
            ErrorCode.CONTEXT_CHANGED,
            f"the engagement's worker plugin (install id {plugin.install_id}) would load and is "
            "not signed",
        )
    if len(skills) > 1:
        raise DecisionCheckError(
            ErrorCode.CONTEXT_CHANGED,
            f"the decision signs {len(skills)} skills; only the engagement's worker skill loads",
        )
    if skills[0] != plugin.entry():
        raise DecisionCheckError(
            ErrorCode.SKILL_FILES_CHANGED,
            f"the decision signs the worker skill install id {skills[0].install_id} (revision "
            f"{skills[0].revision}); the engagement's plugin is install id {plugin.install_id} "
            f"(revision {plugin.revision})",
        )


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
