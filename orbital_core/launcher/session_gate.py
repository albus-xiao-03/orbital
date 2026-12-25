"""The session gates: the launcher's side of ORBITAL's hooks (plan R1a 5.7, 8.2; D5, D26, D28).

:class:`GateServer` listens on the launcher's local socket (``<state>/run/gate.sock``), which
:mod:`orbital_core.launcher.hook_command` reaches. Each connection carries one line and gets
one line back. The caller is identified by its peer credentials (``SO_PEERCRED``), never by
what it sends: the launcher finds the dispatch, or R3's interactive process, whose cgroup
holds the caller's pid, so only a process of a dispatch's own incarnation, or of that
process, can pass a gate. Answering never waits on the network; whatever a decision needs
beyond the launcher's own state (suspending the exec token at the exec service) runs after
the answer.

:class:`DispatchGate` holds one dispatch's gate state and its rules (the start and prompt
gates, an activation's context, configuration and working-directory changes):

- ``SessionStart`` records ``session_id``, ``source`` and ``transcript_path``. It is allowed
  only for the dispatch's target with the expected source (``startup`` for a creation,
  ``resume`` otherwise) or ``compact`` for the same id. Anything else is unauthorized: the
  launcher freezes the process, suspends its exec token and records
  ``session_change_unauthorized``, retiring a new id. ``SessionStart`` cannot block, so the
  freeze is the gate.
- ``UserPromptSubmit`` releases the prompt only when the release check passes (section 8.2,
  step 3): binding, process, session, prompt, context, time and control, each from the
  launcher's own records. Its ``prompt_id`` is recorded as the released prompt. Otherwise
  the gate refuses with the first condition that failed (exit 2). For an activation the
  context condition is the context inspector's comparison with your signed context, which the
  launcher evaluates and passes in (``ReleaseFacts.context_problems``).
- ``InstructionsLoaded`` records each instruction file the session reports it loaded, with
  the digest the launcher read when the hook arrived: the comparison's evidence that a file
  the managed settings exclude was loaded anyway.
- ``PreToolUse`` and ``PostToolUse`` record each call (tool, ``tool_use_id``, the input's
  digest, the prompt id) and block once new work is closed or for another session. R2 (section
  8.1) adds two facts of the worker skill's evidence: a ``Skill`` call's skill name (the
  input's ``skill``, else ``command`` or ``name``; the keys are K1's assumption until F-1 or T-0
  runs), and for a ``Read`` inside the run's worker plugin the file's path in the plugin.
  ``PreCompact`` blocks outside the authorized session or once new work is closed.
- ``ConfigChange``: any change of Claude Code's configuration during the session is
  unauthorized; it closes new work and the launcher freezes the process (``config_changed``,
  which the host holds). The answer blocks the change where the CLI lets a hook block it.
- ``CwdChanged`` and ``WorktreeCreate``: a working directory outside the project tree (the
  payload's ``cwd``, and the worktree's or new directory's path where the CLI sends one) closes
  new work and the launcher freezes the process (``cwd_outside_tree``); so a linked worktree
  must live inside the project tree, as Claude Code's own under ``.claude/worktrees/`` do.
  Inside it they are recorded.
- ``SubagentStart`` and ``SubagentStop`` are recorded, with whether they name the dispatch's
  session: the caller is a process of the dispatch's cgroup, so a subagent they report runs
  inside the supervised process. The other events are recorded only.

:class:`ProcessGate` holds the gate state and rules of R3's interactive Claude Code process,
which runs in the launcher's PTY and outlives the dispatches it serves (plan R3 6.2, 6.3).
Its hooks are the same session gates, applied to the process: R1a's start gate and its rules
for tool calls, instructions, configuration and working-directory changes and subagents. Its
prompt and compaction gates follow the dispatch current at the launcher:

- none (between turns): every prompt and every compaction is refused;
- a task's dispatch: R1a's release check on that dispatch admits the task's prompt, by its
  digest, and ``PreCompact`` is allowed until the task's deadline;
- the operator dispatch: your prompts, while you hold the terminal's writer role at the
  dispatch's generation, and they may start with ``/``, since your commands are yours;
  ``PreCompact`` is allowed, but not once the deadline of a task's turn you inherited is
  reached.

Every prompt the gate admits names its prompt id and opens its turn
(:mod:`orbital_core.launcher.turn_tracker`), ``task`` or ``operator``. Take Control makes the
operator dispatch current at once, and a task's turn still live continues under it as the
inherited turn, which keeps the task's deadline. Hand back or Release closes the operator
dispatch only once the inherited turn and your turns have ended. Another session's prompts
and compactions are refused, as for a dispatch.

Every rule reads the launcher's records, never the agent's word: a hook's payload is
evidence of what the CLI reports, compared with what the launcher holds.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import socket
import stat
import struct
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

from orbital_core.bridges.models.dispatch_grant import DispatchGrant, LaunchMode
from orbital_core.bridges.models.utils import check_non_negative_int, check_time, check_uuid
from orbital_core.launcher.turn_tracker import TurnKind, TurnRecord, TurnTracker
from orbital_core.terminals.writer_state import WriterOwner, WriterState

LOG = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
HOOK_SCRIPT = PurePosixPath("orbital_core/launcher/hook_command.py")
HOOK_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 2.0
MAX_REQUEST_BYTES = 16 * 1024 * 1024
MAX_CONNECTIONS = 32
MAX_SUN_PATH = 107
SOCKET_MODE = 0o666

SESSION_START = "SessionStart"
USER_PROMPT_SUBMIT = "UserPromptSubmit"
PRE_TOOL_USE = "PreToolUse"
POST_TOOL_USE = "PostToolUse"
PRE_COMPACT = "PreCompact"
INSTRUCTIONS_LOADED = "InstructionsLoaded"
CONFIG_CHANGE = "ConfigChange"
CWD_CHANGED = "CwdChanged"
WORKTREE_CREATE = "WorktreeCreate"
SUBAGENT_START = "SubagentStart"
SUBAGENT_STOP = "SubagentStop"
RECORDED_EVENTS = frozenset(
    {
        INSTRUCTIONS_LOADED,
        "SessionEnd",
        "Stop",
        "StopFailure",
        SUBAGENT_START,
        SUBAGENT_STOP,
        "Notification",
    }
)
TOOL_EVENTS = frozenset({PRE_TOOL_USE, POST_TOOL_USE})
DIRECTORY_EVENTS = frozenset({CWD_CHANGED, WORKTREE_CREATE})
EVENTS = (
    frozenset({SESSION_START, USER_PROMPT_SUBMIT, PRE_COMPACT, CONFIG_CHANGE})
    | TOOL_EVENTS
    | DIRECTORY_EVENTS
    | RECORDED_EVENTS
)
# The payload's fields that can name a working directory: ``cwd`` is every hook's; the others
# are read only where the CLI sends them.
DIRECTORY_FIELDS = ("cwd", "new_cwd", "worktree_path", "path")
SUBAGENT_EVENTS = frozenset({SUBAGENT_START, SUBAGENT_STOP})

SOURCE_STARTUP = "startup"
SOURCE_RESUME = "resume"
SOURCE_COMPACT = "compact"

# A prompt's first line the pinned CLI would interpret locally (section 8.2 step 3: a ``/``
# command; Phase F's F-1 lists any other prefix).
RESERVED_PREFIXES = ("/",)

# The release check's conditions, in the order they are evaluated (section 8.2, step 3).
BINDING = "binding"
PROCESS = "process"
SESSION = "session"
PROMPT = "prompt"
CONTEXT = "context"
TIME = "time"
CONTROL = "control"
CONDITIONS = (BINDING, PROCESS, SESSION, PROMPT, CONTEXT, TIME, CONTROL)
# The release check's reason when ``init`` names another session (a ``context``
# condition): the dispatch then fails ``session_mismatch``, as when the tracker reads it.
INIT_OTHER_SESSION = "init reports another session"
# How many InstructionsLoaded records one dispatch keeps; past them the context check fails.
MAX_LOADED = 256
# R2 section 8.1: the tools whose calls are the worker skill's evidence, the Skill tool's input
# keys that may name the skill (K1's assumption), and how many of each one dispatch keeps.
SKILL_TOOL = "Skill"
READ_TOOL = "Read"
SKILL_INPUT_KEYS = ("skill", "command", "name")
MAX_SKILL_NAME = 200
MAX_SKILL_CALLS = 64
MAX_PLUGIN_READS = 64
# R3 section 6.3: why the process gate refused a compaction, as the launcher records the
# refusal (``compaction_refused``).
WORK_CLOSED = "work_closed"
OTHER_SESSION = "other_session"
BETWEEN_TURNS = "between_turns"
NO_TIME_BOUND = "no_time_bound"
DEADLINE_REACHED = "deadline_reached"
# Why the process gate refuses, on ``binding``, a prompt that met every condition: its turn
# could not be recorded, or the turn its id names has already ended.
TURN_NOT_RECORDED = "the prompt's turn could not be recorded"
TURN_ENDED = "the prompt's turn has already ended"


class Decision(StrEnum):
    ALLOW = "allow"
    BLOCK = "block"


@dataclass(frozen=True, slots=True)
class PeerCredentials:
    """The connecting process, as the kernel reports it (``SO_PEERCRED``)."""

    pid: int
    uid: int
    gid: int


@dataclass(frozen=True, slots=True)
class GateCall:
    """One hook call as the gate server received it."""

    event: str
    dispatch_hint: str | None
    payload: dict[str, Any]
    peer: PeerCredentials
    received_monotonic: float


@dataclass(frozen=True, slots=True)
class GateAnswer:
    """The gate's answer; *after* runs once the answer has been sent (never before)."""

    decision: Decision
    reason: str | None = None
    output: dict[str, Any] | None = None
    after: Callable[[], None] | None = None

    def line(self) -> bytes:
        document = {
            "v": PROTOCOL_VERSION,
            "decision": self.decision.value,
            "reason": self.reason,
            "output": self.output,
        }
        return json.dumps(document, separators=(",", ":")).encode("utf-8") + b"\n"


ALLOW = GateAnswer(Decision.ALLOW)


def block(reason: str, after: Callable[[], None] | None = None) -> GateAnswer:
    return GateAnswer(Decision.BLOCK, reason, None, after)


# --- the rules ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StartVerdict:
    """The start gate's verdict on one ``SessionStart``."""

    allowed: bool
    session_id: str | None
    source: str | None
    transcript_name: str | None
    reason: str | None = None
    retired_id: str | None = None

    def detail(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "source": self.source,
            "transcript": self.transcript_name,
            "allowed": self.allowed,
            "reason": self.reason,
            "retired_id": self.retired_id,
        }


@dataclass(frozen=True, slots=True)
class ReleaseVerdict:
    """The release check's verdict: the conditions that failed, in order, with reasons."""

    failures: tuple[tuple[str, str], ...]
    prompt_id: str | None
    prompt_sha256: str | None

    @property
    def passed(self) -> bool:
        return not self.failures

    @property
    def condition(self) -> str | None:
        return self.failures[0][0] if self.failures else None

    @property
    def reason(self) -> str | None:
        return self.failures[0][1] if self.failures else None

    def detail(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "condition": self.condition,
            "failed": [name for name, _ in self.failures],
            "reason": self.reason,
            "prompt_id": self.prompt_id,
            "prompt_sha256": self.prompt_sha256,
        }


@dataclass(frozen=True, slots=True)
class ReleaseFacts:
    """What the release check reads from the launcher's own records besides the gate's."""

    dispatch_open: bool
    process_alive: bool
    time_ok: bool | None
    init_session_id: str | None
    controls: tuple[str, ...] = ()
    prompt_handed_over: bool = True
    context_problems: tuple[str, ...] = ()


@dataclass(slots=True)
class DispatchGate:
    """One dispatch's gate state and rules (thread-safe through the caller's lock)."""

    grant: DispatchGrant
    run_uid: int
    started: dict[str, Any] | None = None
    unauthorized: list[dict[str, Any]] = field(default_factory=list)
    released: dict[str, Any] | None = None
    refusals: int = 0
    closed: str | None = None
    held: str | None = None
    loaded: list[dict[str, Any]] = field(default_factory=list)
    loaded_dropped: int = 0
    # R2 section 8.1: the worker plugin the run carries (``--plugin-dir``), the Skill calls
    # PreToolUse reported, and the plugin's files a Read returned (PostToolUse).
    plugin_dir: str | None = None
    skill_calls: list[dict[str, Any]] = field(default_factory=list)
    plugin_reads: list[str] = field(default_factory=list)

    @property
    def target(self) -> str:
        return self.grant.session_id

    @property
    def expected_source(self) -> str:
        return SOURCE_STARTUP if self.grant.fresh_session else SOURCE_RESUME

    def close(self, reason: str) -> bool:
        """Close new work for good (the first reason is kept); ``True`` if this call closed
        it."""
        if self.closed is not None:
            return False
        self.closed = reason
        return True

    def hold(self, reason: str | None) -> None:
        """Hold new work while *reason* lasts (a lost time bound), or release the hold with
        ``None``; unlike :meth:`close`, a hold can end."""
        self.held = reason

    @property
    def stopped(self) -> str | None:
        """Why new work is refused now, or ``None``."""
        return self.closed or self.held

    # --- SessionStart --------------------------------------------------------------------------

    def session_start(self, payload: Mapping[str, Any]) -> StartVerdict:
        """Section 5.7's start gate; an unauthorized start is recorded and closes new work."""
        session_id = _text(payload.get("session_id"))
        source = _text(payload.get("source"))
        transcript = _transcript_name(payload.get("transcript_path"))
        if session_id is None or source is None:
            reason = "the SessionStart payload names no session or no source"
        elif session_id != self.target:
            reason = f"session {session_id} is not the dispatch's target"
        elif source not in {self.expected_source, SOURCE_COMPACT}:
            reason = f"source {source!r} is not the expected {self.expected_source!r}"
        elif transcript is not None and transcript != f"{self.target}.jsonl":
            reason = "the transcript path does not name the target session"
        else:
            verdict = StartVerdict(True, session_id, source, transcript)
            if self.started is None:
                self.started = verdict.detail()
            return verdict
        retired = session_id if session_id is not None and session_id != self.target else None
        verdict = StartVerdict(False, session_id, source, transcript, reason, retired)
        self.unauthorized.append(verdict.detail())
        self.close("session_change_unauthorized")
        return verdict

    # --- UserPromptSubmit ----------------------------------------------------------------------

    def release_check(
        self,
        payload: Mapping[str, Any] | None,
        facts: ReleaseFacts,
        *,
        peer_ok: bool,
        held_prompt: bytes | None = None,
    ) -> ReleaseVerdict:
        """Section 8.2 step 3. With *payload* ``None`` it is the launcher's own evaluation
        before it writes the bytes (D5): *held_prompt* stands for the hook's prompt, and the
        hook's own session fields are not yet there to compare."""
        failures: list[tuple[str, str]] = []
        grant = self.grant
        if not facts.dispatch_open:
            failures.append((BINDING, "the dispatch is not open at the launcher"))
        if self.released is not None and payload is not None:
            failures.append((BINDING, "this dispatch's prompt was already released"))
        if not peer_ok:
            failures.append((PROCESS, "the caller is not the dispatch's process"))
        elif not facts.process_alive:
            failures.append((PROCESS, "the dispatch's process is not running"))
        failures.extend(self._session_failures(payload))
        prompt_id: str | None = None
        digest: str | None = None
        if payload is None:
            prompt = held_prompt
        else:
            text = payload.get("prompt")
            prompt = text.encode("utf-8") if isinstance(text, str) else None
            prompt_id = _text(payload.get("prompt_id"))
            if prompt_id is None:
                failures.append((PROMPT, "the hook names no prompt id"))
            if not facts.prompt_handed_over:
                failures.append((PROMPT, "the launcher has not handed the prompt over"))
        if prompt is None:
            failures.append((PROMPT, "there is no prompt to compare"))
        else:
            digest = hashlib.sha256(prompt).hexdigest()
            if digest != grant.prompt_sha256 or len(prompt) != grant.prompt_bytes:
                failures.append((PROMPT, "the prompt's digest is not the dispatch's"))
            elif reserved_prefix(prompt.decode("utf-8", errors="replace")):
                failures.append((PROMPT, "the prompt's first line is a local command"))
        if facts.init_session_id is not None and facts.init_session_id != self.target:
            failures.append((CONTEXT, INIT_OTHER_SESSION))
        if grant.is_activation:
            failures.extend((CONTEXT, problem) for problem in facts.context_problems)
        if facts.time_ok is None:
            failures.append((TIME, "the launcher has no time bound"))
        elif not facts.time_ok:
            failures.append((TIME, "the cutoff is within the freeze margin"))
        if self.stopped is not None:
            failures.append((CONTROL, f"new work is closed ({self.stopped})"))
        failures.extend((CONTROL, f"{name} is recorded") for name in facts.controls)
        verdict = ReleaseVerdict(tuple(failures), prompt_id, digest)
        if payload is not None:
            if verdict.passed:
                self.released = {"prompt_id": prompt_id, "prompt_sha256": digest}
            else:
                self.refusals += 1
        return verdict

    def withdraw_release(self, verdict: ReleaseVerdict, reason: str) -> ReleaseVerdict:
        """A release *verdict* passed, but what must be recorded with it could not be (the
        session's worker skill binding, R2 section 8.1): the release is withdrawn and counted as
        a refusal, and the verdict comes back refused on ``binding`` with *reason*, so the
        caller refuses the prompt as it refuses any other."""
        self.released = None
        self.refusals += 1
        return ReleaseVerdict(
            ((BINDING, reason), *verdict.failures), verdict.prompt_id, verdict.prompt_sha256
        )

    def _session_failures(self, payload: Mapping[str, Any] | None) -> list[tuple[str, str]]:
        failures = []
        started = self.started
        if started is None or started.get("session_id") != self.target:
            failures.append((SESSION, "no SessionStart admitted the target"))
        if self.unauthorized:
            failures.append((SESSION, "an unauthorized session change is recorded"))
        if payload is not None:
            if _text(payload.get("session_id")) != self.target:
                failures.append((SESSION, "the hook names another session"))
            transcript = _transcript_name(payload.get("transcript_path"))
            if transcript != f"{self.target}.jsonl":
                failures.append((SESSION, "the transcript path does not name the target"))
        return failures

    # --- InstructionsLoaded ----------------------------------------------------------------------

    def instructions_loaded(self, payload: Mapping[str, Any], sha256: str | None) -> dict[str, Any]:
        """Record one ``InstructionsLoaded``: the file the session reports it loaded and its
        digest as the launcher read it when the hook arrived (*sha256*, ``None`` when it could
        not be read), never its text."""
        record: dict[str, Any] = {
            "path": _text(payload.get("file_path")),
            "sha256": sha256,
            "session_id": _text(payload.get("session_id")),
            "after_release": self.released is not None,
        }
        for name in ("memory_type", "load_reason"):
            value = payload.get(name)
            record[name] = value if isinstance(value, str) and len(value) <= 64 else None
        if len(self.loaded) < MAX_LOADED:
            self.loaded.append(record)
        else:
            self.loaded_dropped += 1
        return record

    # --- tool calls and compaction ---------------------------------------------------------------

    def tool_call(self, event: str, payload: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
        """Whether a tool call may proceed, and its record (never its input or output, apart
        from a ``Skill`` call's skill name and the plugin file a ``Read`` names)."""
        tool_input = payload.get("tool_input")
        detail: dict[str, Any] = {
            "event": event,
            "tool": _text(payload.get("tool_name")),
            "tool_use_id": _text(payload.get("tool_use_id")),
            "input_sha256": None if tool_input is None else _digest(tool_input),
            "prompt_id": _text(payload.get("prompt_id")),
            "session_id": _text(payload.get("session_id")),
        }
        if isinstance(tool_input, Mapping):
            if detail["tool"] == SKILL_TOOL:
                detail["skill"] = _skill_name(tool_input)
            elif detail["tool"] == READ_TOOL and self.plugin_dir is not None:
                detail["plugin_file"] = _plugin_file(tool_input.get("file_path"), self.plugin_dir)
        reason = None
        if self.stopped is not None:
            reason = f"new work is closed ({self.stopped})"
        elif detail["session_id"] != self.target:
            reason = "the call belongs to another session"
        detail["allowed"] = reason is None
        detail["reason"] = reason
        skill = detail.get("skill")
        if event == PRE_TOOL_USE and skill is not None and len(self.skill_calls) < MAX_SKILL_CALLS:
            self.skill_calls.append(
                {"skill": skill, "tool_use_id": detail["tool_use_id"], "allowed": reason is None}
            )
        plugin_file = detail.get("plugin_file")
        if (
            event == POST_TOOL_USE
            and plugin_file is not None
            and len(self.plugin_reads) < MAX_PLUGIN_READS
        ):
            self.plugin_reads.append(plugin_file)
        return reason is None, detail

    # --- ConfigChange, CwdChanged, WorktreeCreate ----------------------------------------------

    def config_change(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Section 5.7: a configuration change during the session is never authorized; it
        closes new work (the launcher freezes the process). The record, never the file."""
        file_path = payload.get("file_path")
        detail: dict[str, Any] = {
            "session_id": _text(payload.get("session_id")),
            "source": _short(payload.get("source")),
            "file_sha256": None if not isinstance(file_path, str) else _digest(file_path),
            "allowed": False,
            "reason": "a configuration change during the session",
        }
        self.close("config_changed")
        return detail

    def working_directory(
        self, event: str, payload: Mapping[str, Any], project_root: Path
    ) -> tuple[bool, dict[str, Any]]:
        """Section 5.7: a working directory outside the project tree closes new work (the
        launcher freezes the process); inside it, the event is recorded. Each field is
        resolved, so a link inside the tree that leads out of it is outside."""
        outside = [
            name
            for name in DIRECTORY_FIELDS
            if isinstance(payload.get(name), str) and not _inside(str(payload[name]), project_root)
        ]
        detail = {
            **event_detail(event, payload),
            "outside": outside,
            "allowed": not outside,
            "reason": f"{', '.join(outside)} outside the project tree" if outside else None,
        }
        if outside:
            self.close("cwd_outside_tree")
        return not outside, detail

    def subagent(self, event: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """A subagent's start or stop: recorded with whether it names the dispatch's session
        (its tools are the tool rule's: another session's are blocked)."""
        detail = event_detail(event, payload)
        detail["under_session"] = detail["session_id"] == self.target
        return detail

    def compaction(self, payload: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
        session_id = _text(payload.get("session_id"))
        reason = None
        if self.stopped is not None:
            reason = f"new work is closed ({self.stopped})"
        elif session_id != self.target:
            reason = "compaction outside the authorized session"
        detail = {
            "session_id": session_id,
            "trigger": _text(payload.get("trigger")),
            "allowed": reason is None,
            "reason": reason,
        }
        return reason is None, detail


# --- the process gate (R3) ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OperatorDispatch:
    """The operator dispatch (plan R3 6.3): the launcher's permission for your turns in the
    terminal ``terminal_id`` while you hold its writer role at ``writer_generation``. It has
    no deadline of its own; ``opened_at`` is when it was made current."""

    dispatch_id: str
    terminal_id: str
    writer_generation: int
    opened_at: datetime

    def __post_init__(self) -> None:
        check_uuid(self.dispatch_id, "operator_dispatch.dispatch_id")
        check_uuid(self.terminal_id, "operator_dispatch.terminal_id")
        check_non_negative_int(self.writer_generation, "operator_dispatch.writer_generation")
        check_time(self.opened_at, "operator_dispatch.opened_at")


@dataclass(frozen=True, slots=True)
class InheritedTurn:
    """A task's turn that continues under the operator dispatch after Take Control (plan R3
    6.3): its record stays the task's, and the task's deadline applies to it until it ends."""

    turn_id: str
    task_id: str
    dispatch_id: str


@dataclass(frozen=True, slots=True)
class ProcessFacts:
    """What the process gate reads from the launcher's own records besides its own: whether
    the process runs, its terminal's writer now, and what is recorded against the process (a
    freeze). Under a task's dispatch R1a's release check reads *release* alone, that
    dispatch's facts."""

    process_alive: bool
    writer: WriterState
    controls: tuple[str, ...] = ()
    release: ReleaseFacts | None = None


@dataclass(frozen=True, slots=True)
class PromptVerdict:
    """The process gate's verdict on one ``UserPromptSubmit``: the release check's verdict,
    the dispatch it was evaluated under (``None`` between turns) and the kind of turn that
    dispatch opens, and when it passed, the prompt's turn and whether this prompt opened it."""

    release: ReleaseVerdict
    dispatch_id: str | None
    kind: TurnKind | None
    turn: TurnRecord | None = None
    opened: bool = False

    @property
    def passed(self) -> bool:
        return self.release.passed

    @property
    def condition(self) -> str | None:
        return self.release.condition

    @property
    def reason(self) -> str | None:
        return self.release.reason

    def detail(self) -> dict[str, Any]:
        return {
            **self.release.detail(),
            "dispatch_id": self.dispatch_id,
            "kind": None if self.kind is None else self.kind.value,
            "turn_id": None if self.turn is None else self.turn.turn_id,
            "opened": self.opened,
        }


class ProcessGateError(ValueError):
    """A change of the process gate's dispatch that its state does not allow."""


@dataclass(slots=True)
class ProcessGate:
    """The gate state and rules of R3's interactive Claude Code process in the terminal
    ``terminal_id``, for the selected session ``target`` (thread-safe through the caller's
    lock).

    ``current`` is the dispatch the gate admits prompts under: ``None`` between turns, a
    task's (its :class:`DispatchGate`, on which R1a's release check runs), or the operator
    dispatch. ``inherited`` is the task's turn that continues under the operator dispatch
    after Take Control, and ``closing`` marks an operator dispatch that Hand back or Release
    closes once the turns have ended. The turns are the tracker's records; the gate keeps none
    of its own. The process, not a dispatch, holds the admitted start, the unauthorized
    changes and the closure of new work, and the current task's gate is given them before
    each use.
    """

    target: str
    fresh_session: bool
    terminal_id: str
    run_uid: int
    tracker: TurnTracker
    current: DispatchGate | OperatorDispatch | None = None
    inherited: InheritedTurn | None = None
    closing: bool = False
    started: dict[str, Any] | None = None
    unauthorized: list[dict[str, Any]] = field(default_factory=list)
    refusals: int = 0
    closed: str | None = None
    loaded: list[dict[str, Any]] = field(default_factory=list)
    loaded_dropped: int = 0

    def __post_init__(self) -> None:
        check_uuid(self.target, "process_gate.target")
        check_uuid(self.terminal_id, "process_gate.terminal_id")
        if not isinstance(self.fresh_session, bool):
            raise ValueError("process_gate.fresh_session must be a boolean")
        check_non_negative_int(self.run_uid, "process_gate.run_uid")

    @property
    def expected_source(self) -> str:
        return SOURCE_STARTUP if self.fresh_session else SOURCE_RESUME

    @property
    def stopped(self) -> str | None:
        """Why new work is refused now, or ``None``."""
        return self.closed

    @property
    def current_dispatch_id(self) -> str | None:
        """The current dispatch's id, or ``None`` between turns."""
        current = self.current
        if isinstance(current, DispatchGate):
            return current.grant.dispatch_id
        return None if current is None else current.dispatch_id

    def close(self, reason: str) -> bool:
        """Close new work for good, for the process and its current task's dispatch (the first
        reason is kept); ``True`` if this call closed it."""
        first = self.closed is None
        if first:
            self.closed = reason
        self._task()
        return first

    # --- the dispatches ------------------------------------------------------------------------

    def open_task(self, grant: DispatchGrant) -> DispatchGate:
        """Make a task's dispatch current (plan R3 6.3: the host does when it admits the
        task), only between turns: with no dispatch current and no turn of the terminal live.
        The dispatch's gate, on which R1a's release check admits the task's prompt."""
        if grant.session_id != self.target:
            raise ProcessGateError("the grant names another session")
        if grant.mode is not LaunchMode.TERMINAL:
            raise ProcessGateError("the grant is not for the terminal")
        if self.current is not None:
            raise ProcessGateError("a dispatch is current")
        if self.tracker.live(terminal_id=self.terminal_id):
            raise ProcessGateError("a turn of the terminal has not ended")
        gate = DispatchGate(grant, self.run_uid)
        self.current = gate
        self._task()
        return gate

    def close_task(self, dispatch_id: str) -> DispatchGate | None:
        """The host closed the task's dispatch *dispatch_id* (it settled the task): no
        dispatch is current any more. Its gate, or ``None`` when it is not the current
        dispatch (Take Control replaced it)."""
        current = self.current
        if not isinstance(current, DispatchGate) or current.grant.dispatch_id != dispatch_id:
            return None
        self.current = None
        return current

    def take_control(self, operator: OperatorDispatch) -> InheritedTurn | None:
        """Take Control (plan R3 6.3): make the operator dispatch current at once. A task's
        turn still live under the current task's dispatch continues under it as the
        inherited turn, which keeps the task's deadline. The inherited turn, or ``None``; a
        repeat with the same operator dispatch changes nothing."""
        if operator.terminal_id != self.terminal_id:
            raise ProcessGateError("the operator dispatch names another terminal")
        current = self.current
        if isinstance(current, OperatorDispatch):
            if current != operator:
                raise ProcessGateError("another operator dispatch is current")
            return self._inherited()
        inherited = None
        if isinstance(current, DispatchGate):
            grant = current.grant
            live = self.tracker.live(dispatch_id=grant.dispatch_id, terminal_id=self.terminal_id)
            if live:
                inherited = InheritedTurn(live[0].turn_id, grant.task_id, grant.dispatch_id)
        self.current = operator
        self.inherited = inherited
        self.closing = False
        return inherited

    def hand_back(self, dispatch_id: str) -> OperatorDispatch | None:
        """Hand back or Release (plan R3 6.3): close the operator dispatch *dispatch_id* once
        the inherited turn and every turn of yours have ended. With none live it closes now and
        is returned. Otherwise it stays current, marked closing, which refuses its new prompts,
        and :meth:`settle` closes it at the last turn's end."""
        current = self.current
        if not isinstance(current, OperatorDispatch) or current.dispatch_id != dispatch_id:
            raise ProcessGateError("the operator dispatch is not current")
        self.closing = True
        return self.settle()

    def settle(self) -> OperatorDispatch | None:
        """Apply the turn ends the tracker holds (call it after a turn's end, or the
        process's): an inherited turn that has ended is no longer inherited, and an operator
        dispatch marked closing closes once no turn of the terminal is live. The operator
        dispatch this closed, or ``None``."""
        self._inherited()
        current = self.current
        if not isinstance(current, OperatorDispatch) or not self.closing:
            return None
        if self.tracker.live(terminal_id=self.terminal_id):
            return None
        self.current = None
        self.closing = False
        return current

    def deadline_dispatch(self) -> str | None:
        """The dispatch whose deadline applies to the process now: the current task's, or the
        inherited turn's task's until that turn ends; ``None`` when none does (between turns,
        or your turns alone). The deadline is the launcher's for that dispatch, extensions
        included."""
        current = self.current
        if isinstance(current, DispatchGate):
            return current.grant.dispatch_id
        inherited = self._inherited()
        return None if inherited is None else inherited.dispatch_id

    def _inherited(self) -> InheritedTurn | None:
        """The inherited turn while it has not ended; one that has is dropped."""
        inherited = self.inherited
        if inherited is None:
            return None
        turn = self.tracker.turn(inherited.turn_id)
        if turn is None or not turn.live:
            self.inherited = None
            return None
        return inherited

    def _task(self) -> DispatchGate | None:
        """The current task's gate, given the process's admitted start, unauthorized changes
        and closure first, or ``None`` when no task's dispatch is current."""
        current = self.current
        if not isinstance(current, DispatchGate):
            return None
        current.started = self.started
        current.unauthorized = self.unauthorized
        if self.closed is not None:
            current.close(self.closed)
        return current

    # --- SessionStart --------------------------------------------------------------------------

    def session_start(self, payload: Mapping[str, Any]) -> StartVerdict:
        """The start gate for the process, R1a's (plan R1a 5.7): its target with the start's
        expected source (``startup`` for a new session, ``resume`` otherwise) or ``compact``.
        Anything else is unauthorized: recorded, and it closes new work (the launcher freezes
        the process)."""
        session_id = _text(payload.get("session_id"))
        source = _text(payload.get("source"))
        transcript = _transcript_name(payload.get("transcript_path"))
        if session_id is None or source is None:
            reason = "the SessionStart payload names no session or no source"
        elif session_id != self.target:
            reason = f"session {session_id} is not the process's target"
        elif source not in {self.expected_source, SOURCE_COMPACT}:
            reason = f"source {source!r} is not the expected {self.expected_source!r}"
        elif transcript is not None and transcript != f"{self.target}.jsonl":
            reason = "the transcript path does not name the target session"
        else:
            verdict = StartVerdict(True, session_id, source, transcript)
            if self.started is None:
                self.started = verdict.detail()
            return verdict
        retired = session_id if session_id is not None and session_id != self.target else None
        verdict = StartVerdict(False, session_id, source, transcript, reason, retired)
        self.unauthorized.append(verdict.detail())
        self.close("session_change_unauthorized")
        return verdict

    # --- UserPromptSubmit ----------------------------------------------------------------------

    def prompt_submit(
        self, payload: Mapping[str, Any], facts: ProcessFacts, *, peer_ok: bool
    ) -> PromptVerdict:
        """The prompt gate (plan R3 6.3). Under a task's dispatch, R1a's release check on that
        dispatch; under the operator dispatch, your prompt while you hold the writer role at
        the dispatch's generation; between turns, none. The hook must name the prompt's id. A
        prompt that passes opens its turn, ``task`` or ``operator``, before the answer; one
        whose turn cannot be recorded is refused on ``binding``."""
        task = self._task()
        if task is not None:
            return self._task_prompt(task, payload, facts, peer_ok=peer_ok)
        current = self.current
        operator = current if isinstance(current, OperatorDispatch) else None
        failures, prompt_id, digest = self._prompt_failures(
            payload, facts, operator, peer_ok=peer_ok
        )
        turn: TurnRecord | None = None
        opened = False
        if not failures and operator is not None:
            opening = self._open(TurnKind.OPERATOR, operator.dispatch_id, prompt_id)
            if isinstance(opening, str):
                failures.append((BINDING, opening))
            else:
                turn, opened = opening
        verdict = ReleaseVerdict(tuple(failures), prompt_id, digest)
        if not verdict.passed:
            self.refusals += 1
            turn, opened = None, False
        return PromptVerdict(
            verdict,
            None if operator is None else operator.dispatch_id,
            None if operator is None else TurnKind.OPERATOR,
            turn,
            opened,
        )

    def _task_prompt(
        self, task: DispatchGate, payload: Mapping[str, Any], facts: ProcessFacts, *, peer_ok: bool
    ) -> PromptVerdict:
        """A prompt under a task's dispatch: R1a's release check on it, then the task's turn;
        a release whose turn cannot be recorded is withdrawn."""
        if facts.release is None:
            raise ValueError("a task's dispatch is current: its release facts are needed")
        grant = task.grant
        verdict = task.release_check(payload, facts.release, peer_ok=peer_ok)
        turn: TurnRecord | None = None
        opened = False
        if verdict.passed:
            opening = self._open(
                TurnKind.TASK, grant.dispatch_id, verdict.prompt_id, task_id=grant.task_id
            )
            if isinstance(opening, str):
                verdict = task.withdraw_release(verdict, opening)
            else:
                turn, opened = opening
        if not verdict.passed:
            self.refusals += 1
        return PromptVerdict(verdict, grant.dispatch_id, TurnKind.TASK, turn, opened)

    def _prompt_failures(
        self,
        payload: Mapping[str, Any],
        facts: ProcessFacts,
        operator: OperatorDispatch | None,
        *,
        peer_ok: bool,
    ) -> tuple[list[tuple[str, str]], str | None, str | None]:
        """A prompt's failed conditions with no task's dispatch current, in R1a's order, with
        the prompt's id and digest. Your prompt may start with ``/``: your commands are
        yours."""
        failures: list[tuple[str, str]] = []
        if operator is None:
            failures.append((BINDING, "no dispatch is current (between turns)"))
        else:
            if self.closing:
                failures.append((BINDING, "the operator dispatch is closing"))
            if not facts.writer.holds(WriterOwner.HUMAN, operator.writer_generation):
                failures.append((BINDING, "the writer is not you at the dispatch's generation"))
        if not peer_ok:
            failures.append((PROCESS, "the caller is not the terminal's process"))
        elif not facts.process_alive:
            failures.append((PROCESS, "the terminal's process is not running"))
        failures.extend(self._session_failures(payload))
        prompt_id = _text(payload.get("prompt_id"))
        text = payload.get("prompt")
        digest = None
        if isinstance(text, str):
            digest = hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()
        if prompt_id is None:
            failures.append((PROMPT, "the hook names no prompt id"))
        if digest is None:
            failures.append((PROMPT, "the hook carries no prompt"))
        if self.stopped is not None:
            failures.append((CONTROL, f"new work is closed ({self.stopped})"))
        failures.extend((CONTROL, f"{name} is recorded") for name in facts.controls)
        return failures, prompt_id, digest

    def _session_failures(self, payload: Mapping[str, Any]) -> list[tuple[str, str]]:
        """R1a's session condition, on the process's records."""
        failures = []
        started = self.started
        if started is None or started.get("session_id") != self.target:
            failures.append((SESSION, "no SessionStart admitted the target"))
        if self.unauthorized:
            failures.append((SESSION, "an unauthorized session change is recorded"))
        if _text(payload.get("session_id")) != self.target:
            failures.append((SESSION, "the hook names another session"))
        if _transcript_name(payload.get("transcript_path")) != f"{self.target}.jsonl":
            failures.append((SESSION, "the transcript path does not name the target"))
        return failures

    def _open(
        self, kind: TurnKind, dispatch_id: str, prompt_id: str | None, *, task_id: str | None = None
    ) -> tuple[TurnRecord, bool] | str:
        """Open the turn of a prompt the gate lets through: the turn and whether this call
        opened it, or why it cannot be (the record could not be made, or names an ended
        turn)."""
        if prompt_id is None:
            return TURN_NOT_RECORDED
        try:
            turn, opened = self.tracker.open(
                kind, dispatch_id, self.terminal_id, prompt_id, task_id=task_id
            )
        except Exception:
            LOG.exception("gate: the turn of a prompt could not be recorded")
            return TURN_NOT_RECORDED
        return (turn, opened) if turn.live else TURN_ENDED

    # --- PreCompact ----------------------------------------------------------------------------

    def compaction(
        self, payload: Mapping[str, Any], *, deadline_reached: bool | None
    ) -> tuple[bool, dict[str, Any]]:
        """The ``PreCompact`` gate (plan R3 6.2, 6.3): refused once new work is closed, for
        another session, and between turns; under a task's dispatch allowed until the task's
        deadline; under the operator dispatch allowed, but not once the deadline of the
        inherited turn's task is reached. *deadline_reached* is the launcher's reading of the
        deadline :meth:`deadline_dispatch` names (``None`` without a time bound), read only
        when one applies. The record says why a compaction was refused (``code``)."""
        session_id = _text(payload.get("session_id"))
        current = self.current
        task = self._task()
        deadline = self.deadline_dispatch()
        code: str | None = None
        reason: str | None = None
        if self.stopped is not None:
            code, reason = WORK_CLOSED, f"new work is closed ({self.stopped})"
        elif session_id != self.target:
            code, reason = OTHER_SESSION, "compaction outside the authorized session"
        elif current is None:
            code, reason = BETWEEN_TURNS, "no dispatch is current (between turns)"
        elif task is not None and task.stopped is not None:
            code, reason = WORK_CLOSED, f"new work is closed ({task.stopped})"
        elif deadline is not None and deadline_reached is None:
            code, reason = NO_TIME_BOUND, "the launcher has no time bound"
        elif deadline is not None and deadline_reached:
            code, reason = DEADLINE_REACHED, "the task's deadline is reached"
        detail = {
            "session_id": session_id,
            "trigger": _text(payload.get("trigger")),
            "dispatch_id": self.current_dispatch_id,
            "deadline_dispatch": deadline,
            "allowed": code is None,
            "reason": reason,
            "code": code,
        }
        return code is None, detail

    # --- tool calls, InstructionsLoaded, ConfigChange, directories, subagents ------------------

    def tool_call(self, event: str, payload: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
        """R1a's tool rule on the process: each call is recorded (never its input), and blocked
        once new work is closed or when it belongs to another session. Under a task's dispatch
        that dispatch's gate records it, with R2's evidence of the worker skill."""
        task = self._task()
        if task is not None:
            return task.tool_call(event, payload)
        tool_input = payload.get("tool_input")
        detail: dict[str, Any] = {
            "event": event,
            "tool": _text(payload.get("tool_name")),
            "tool_use_id": _text(payload.get("tool_use_id")),
            "input_sha256": None if tool_input is None else _digest(tool_input),
            "prompt_id": _text(payload.get("prompt_id")),
            "session_id": _text(payload.get("session_id")),
        }
        reason = None
        if self.stopped is not None:
            reason = f"new work is closed ({self.stopped})"
        elif detail["session_id"] != self.target:
            reason = "the call belongs to another session"
        detail["allowed"] = reason is None
        detail["reason"] = reason
        return reason is None, detail

    def instructions_loaded(self, payload: Mapping[str, Any], sha256: str | None) -> dict[str, Any]:
        """Record one ``InstructionsLoaded`` of the process: the file the session reports it
        loaded, the digest the launcher read when the hook arrived (*sha256*), never its text,
        and the dispatch current then."""
        record: dict[str, Any] = {
            "path": _text(payload.get("file_path")),
            "sha256": sha256,
            "session_id": _text(payload.get("session_id")),
            "dispatch_id": self.current_dispatch_id,
        }
        for name in ("memory_type", "load_reason"):
            value = payload.get(name)
            record[name] = value if isinstance(value, str) and len(value) <= 64 else None
        if len(self.loaded) < MAX_LOADED:
            self.loaded.append(record)
        else:
            self.loaded_dropped += 1
        return record

    def config_change(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """R1a's rule: a configuration change during the session is never authorized; it closes
        new work for the process (the launcher freezes it). The record, never the file."""
        file_path = payload.get("file_path")
        detail: dict[str, Any] = {
            "session_id": _text(payload.get("session_id")),
            "source": _short(payload.get("source")),
            "file_sha256": None if not isinstance(file_path, str) else _digest(file_path),
            "allowed": False,
            "reason": "a configuration change during the session",
        }
        self.close("config_changed")
        return detail

    def working_directory(
        self, event: str, payload: Mapping[str, Any], project_root: Path
    ) -> tuple[bool, dict[str, Any]]:
        """R1a's rule: a working directory outside the project tree closes new work for the
        process (the launcher freezes it); inside it, the event is recorded."""
        outside = [
            name
            for name in DIRECTORY_FIELDS
            if isinstance(payload.get(name), str) and not _inside(str(payload[name]), project_root)
        ]
        detail = {
            **event_detail(event, payload),
            "outside": outside,
            "allowed": not outside,
            "reason": f"{', '.join(outside)} outside the project tree" if outside else None,
        }
        if outside:
            self.close("cwd_outside_tree")
        return not outside, detail

    def subagent(self, event: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """A subagent's start or stop: recorded with whether it names the process's session."""
        detail = event_detail(event, payload)
        detail["under_session"] = detail["session_id"] == self.target
        return detail


def reserved_prefix(prompt: str) -> bool:
    """``True`` when the prompt's first line is something the pinned CLI interprets locally."""
    first = prompt.split("\n", 1)[0].lstrip(" \t\r﻿")
    return first.startswith(RESERVED_PREFIXES)


def event_detail(event: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """The record of an event the gates only record: ids, names and digests, never text."""
    detail: dict[str, Any] = {
        "event": event,
        "session_id": _text(payload.get("session_id")),
        "prompt_id": _text(payload.get("prompt_id")),
    }
    for name in ("agent_id", "agent_type", "source", "reason", "trigger", "matcher", "error"):
        value = payload.get(name)
        if isinstance(value, str) and len(value) <= 200:
            detail[name] = value
    cwd = payload.get("cwd")
    if isinstance(cwd, str):
        detail["cwd_sha256"] = hashlib.sha256(cwd.encode("utf-8")).hexdigest()
    return detail


def _short(value: object) -> str | None:
    """A short name from a payload (at most 200 characters), else ``None``."""
    return value if isinstance(value, str) and len(value) <= 200 else None


def _skill_name(tool_input: Mapping[str, Any]) -> str | None:
    """The skill a ``Skill`` call names: its input's first non-blank ``skill``, ``command`` or
    ``name``, cut to :data:`MAX_SKILL_NAME` characters (the keys are K1's assumption)."""
    for key in SKILL_INPUT_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:MAX_SKILL_NAME]
    return None


def _plugin_file(value: object, plugin_dir: str) -> str | None:
    """The path, relative to *plugin_dir*, of the absolute file path *value* when it lies inside
    the plugin directory once normalized; ``None`` otherwise."""
    if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
        return None
    root = os.path.normpath(plugin_dir)
    path = os.path.normpath(value)
    if not path.startswith(root + "/"):
        return None
    return path[len(root) + 1 :][:4096]


def _inside(directory: str, project_root: Path) -> bool:
    """Whether *directory* (absolute) lies in the project tree once resolved."""
    path = Path(directory)
    if not path.is_absolute():
        return False
    try:
        resolved = path.resolve()
        root = project_root.resolve()
    except (OSError, RuntimeError):
        return False
    return resolved == root or root in resolved.parents


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _transcript_name(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return PurePosixPath(value).name


def _digest(value: object) -> str:
    """SHA-256 of *value*'s canonical JSON (sorted keys, no spaces)."""
    try:
        text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        text = repr(value)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the managed hook settings ------------------------------------------------------------------


def hook_command(python: Path, release_dir: Path, event: str) -> dict[str, Any]:
    """One managed exec-form hook calling :mod:`hook_command` for *event*."""
    return {
        "type": "command",
        "command": str(python),
        "args": ["-I", str(release_dir / HOOK_SCRIPT), event],
        "timeout": HOOK_TIMEOUT_SECONDS,
        "onFailure": "block",
    }


def managed_hooks(python: Path, release_dir: Path) -> dict[str, Any]:
    """The managed settings' ``hooks``: ORBITAL's hook for every event the gates read."""
    hooks: dict[str, Any] = {}
    for event in sorted(EVENTS):
        entry: dict[str, Any] = {"hooks": [hook_command(python, release_dir, event)]}
        if event in TOOL_EVENTS:
            entry["matcher"] = "*"
        hooks[event] = [entry]
    return hooks


def managed_settings_document(
    *,
    python: Path,
    release_dir: Path,
    project_root: Path,
    shell: str,
    prefix: str,
    credential_file: Path | None = None,
) -> dict[str, Any]:
    """The managed settings section 5.7 describes, for you to install
    (``/etc/claude-code/managed-settings.json``) and for the test harness. *shell* and
    *prefix* are the forwarding programs' paths. The file tools are denied every top-level
    directory but the one holding the project tree, and the credential file."""
    holding = project_root.parts[1] if len(project_root.parts) > 1 else None
    deny = [
        f"{tool}(//{part}/**)"
        for tool in ("Read", "Edit", "Write")
        for part in ("etc", "home", "root", "var", "tmp", "usr", "opt", "proc", "sys", "srv")
        if part != holding
    ]
    if credential_file is not None:
        deny += [f"{tool}(/{credential_file})" for tool in ("Read", "Edit", "Write")]
    return {
        "allowManagedHooksOnly": True,
        "allowManagedPermissionRulesOnly": True,
        "allowManagedMcpServersOnly": True,
        "allowedMcpServers": [],
        "permissions": {
            "disableBypassPermissionsMode": "disable",
            "deny": deny,
        },
        "disableRemoteControl": True,
        "autoMemoryEnabled": False,
        "claudeMdExcludes": [
            f"{project_root}/**/CLAUDE.md",
            f"{project_root}/**/CLAUDE.local.md",
        ],
        "env": {
            "SHELL": shell,
            "CLAUDE_CODE_SHELL_PREFIX": prefix,
            "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "0",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_UPDATES": "1",
            "ANTHROPIC_API_KEY": "",
            "ANTHROPIC_AUTH_TOKEN": "",
            "ANTHROPIC_BASE_URL": "",
            "CLAUDE_CODE_OAUTH_TOKEN": "",
            "CLAUDE_CODE_USE_BEDROCK": "",
            "CLAUDE_CODE_USE_VERTEX": "",
            "CLAUDE_CODE_USE_FOUNDRY": "",
        },
        "hooks": managed_hooks(python, release_dir),
    }


# --- the gate server ------------------------------------------------------------------------------


class GateServer:
    """The launcher's local gate socket: one line in, one line out, per connection."""

    def __init__(
        self,
        path: Path,
        handler: Callable[[GateCall], GateAnswer],
        *,
        log: logging.Logger | None = None,
        max_request_bytes: int = MAX_REQUEST_BYTES,
        read_timeout: float = READ_TIMEOUT_SECONDS,
    ) -> None:
        self.path = path
        self._handler = handler
        self.log = log or LOG
        self._max = max_request_bytes
        self._read_timeout = read_timeout
        self._socket: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._closing = threading.Event()

    def start(self) -> None:
        """Bind (replacing a stale socket file), allow connections, serve in a thread."""
        _remove_stale(self.path)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            _bind(server, self.path)
            self.path.chmod(SOCKET_MODE)
            server.listen(MAX_CONNECTIONS)
            server.settimeout(0.25)
        except BaseException:
            server.close()
            raise
        self._socket = server
        self._thread = threading.Thread(target=self._serve, name="launcher-gate", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closing.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        with contextlib.suppress(FileNotFoundError):
            info = self.path.lstat()
            if stat.S_ISSOCK(info.st_mode):
                self.path.unlink()

    def _serve(self) -> None:
        server = self._socket
        if server is None:
            return
        while not self._closing.is_set():
            try:
                connection, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._closing.is_set():
                    return
                time.sleep(0.05)
                continue
            if not self._slots.acquire(blocking=False):
                connection.close()
                self.log.warning("gate: too many connections; one was closed unanswered")
                continue
            threading.Thread(
                target=self._handle, args=(connection,), name="launcher-gate-call", daemon=True
            ).start()

    def _handle(self, connection: socket.socket) -> None:
        received = time.monotonic()
        answer: GateAnswer | None = None
        try:
            with connection:
                peer = peer_credentials(connection)
                try:
                    call = self._read(connection, peer, received)
                except ValueError as exc:
                    answer = block(f"unreadable gate call: {exc}")
                else:
                    try:
                        answer = self._handler(call)
                    except Exception:
                        self.log.exception("gate: the handler failed; the call is blocked")
                        answer = block("the launcher could not evaluate the gate")
                with contextlib.suppress(OSError):
                    connection.settimeout(self._read_timeout)
                    connection.sendall(answer.line())
        except OSError as exc:
            self.log.warning("gate: a call failed (%s)", exc)
        finally:
            self._slots.release()
        if answer is not None and answer.after is not None:
            try:
                answer.after()
            except Exception:
                self.log.exception("gate: an action after the answer failed")

    def _read(self, connection: socket.socket, peer: PeerCredentials, received: float) -> GateCall:
        deadline = received + self._read_timeout
        data = bytearray()
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ValueError("no full line in time")
            connection.settimeout(left)
            try:
                chunk = connection.recv(65536)
            except TimeoutError:
                raise ValueError("no full line in time") from None
            if not chunk:
                raise ValueError("the connection closed before a full line")
            data += chunk
            end = data.find(b"\n")
            if end >= 0:
                break
            if len(data) > self._max:
                raise ValueError("the call is too large")
        try:
            document = json.loads(bytes(data[:end]).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("the call is not JSON") from None
        if not isinstance(document, dict) or document.get("v") != PROTOCOL_VERSION:
            raise ValueError("the call is not a version 1 gate call")
        event = document.get("event")
        payload = document.get("payload")
        hint = document.get("dispatch_id")
        if not isinstance(event, str) or event not in EVENTS:
            raise ValueError("the call names no known event")
        if not isinstance(payload, dict):
            raise ValueError("the call has no payload object")
        if hint is not None and not isinstance(hint, str):
            raise ValueError("the call's dispatch id is malformed")
        return GateCall(event, hint, payload, peer, received)


def peer_credentials(connection: socket.socket) -> PeerCredentials:
    """The connecting process's pid, uid and gid (``SO_PEERCRED``)."""
    size = struct.calcsize("3i")
    raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size)
    pid, uid, gid = struct.unpack("3i", raw)
    return PeerCredentials(pid, uid, gid)


def _bind(server: socket.socket, path: Path) -> None:
    """Bind *server* at *path*; a path longer than ``sun_path`` holds is bound through an
    ``O_PATH`` descriptor of its directory."""
    if len(os.fsencode(path)) <= MAX_SUN_PATH:
        server.bind(str(path))
        return
    directory_fd = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        server.bind(f"/proc/self/fd/{directory_fd}/{path.name}")
    finally:
        os.close(directory_fd)


def _remove_stale(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode):
        raise OSError(f"{path} exists and is not a socket")
    path.unlink()
