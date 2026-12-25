"""The launcher's interactive Claude Code process (plan R3 6.1-6.3, D11, D12).

The launcher holds at most one, for the selected session (D11), and starts it only on an
explicit fenced action of yours: switching interactive mode on (``set_mode``) or
``terminal_start``. Nothing starts it again by itself. ``InteractiveOwner`` holds it and
applies the launcher's four terminal commands.

- **Start**, on the launcher's main thread, which the parent-death signal follows: a process
  the start replaces is ended first (below) and its end confirmed. Then the process's own
  cgroup is made and a PTY opened at the start's window size; the launcher's callable starts
  the process in that cgroup under R1a's confinement, with the PTY's slave as its controlling
  terminal; the slave is closed, and ``PtySession.adopt`` takes the master. The process's
  parts are its ``ScreenModel``, fed under the output ring's lock; its ``InputArbiter`` over
  the write ledger, with Codex its writer at generation 0; its ``TerminalReplies``, which write
  the model's answers to the program's queries; and its ``ProcessGate`` for the hooks.
- **Fences.** A start or an end carries what you saw (``SeenTerminal``): the terminal shown
  and its writer's generation, or neither. Input and resize carry the whole fence, which the
  arbiter checks again immediately before writing, and the host's record of them must be at
  most ten seconds old (*window*).
- **End.** Mode off, the process a restart replaces and the launcher's own stop end the
  process by D12's sequence: ``SIGTERM`` through its pidfd, the grace (5 s), then its cgroup
  killed and found empty. An end not confirmed so is ``end_unconfirmed``, and nothing starts
  until that cgroup is found empty: a later start or end kills it again first. A start or an
  end is refused ``slot_busy`` while a turn of the terminal is live or a task's dispatch is
  current at its gate.
- **Exit.** When the process exits, ended or by itself, its cgroup's leftovers are killed and
  the cgroup removed once found empty, the replies stop, the gate closes new work, and the
  terminal's live turns become ``unknown``.
- **Facts.** Each change of the terminal's run, writer or size is one store transaction that
  keeps the terminal's document (kind ``terminal``) and appends its facts to the launcher's
  record (*publish*), from which the host reads them. The exec and control tokens are never
  in them, nor the bytes typed.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, ClassVar, Final, Protocol, Self

from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.launcher_command import CommandReceipt, ReceiptState
from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    new_id,
    read_bool,
    read_enum,
    read_int,
    read_object,
    read_optional_int,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    utc_now,
)
from orbital_core.bridges.utils import decode_base64, encode_base64
from orbital_core.launcher.process_owner import LaunchError
from orbital_core.launcher.session_gate import (
    DispatchGate,
    OperatorDispatch,
    ProcessFacts,
    ProcessGate,
)
from orbital_core.launcher.turn_tracker import TurnRecord, TurnTracker
from orbital_core.terminals.input_arbiter import InputArbiter, WriteOutcome
from orbital_core.terminals.output_ring import DEFAULT_CAPACITY, OutputRing
from orbital_core.terminals.pty_session import STOP_GRACE_SECONDS, PtySession, PtySessionError
from orbital_core.terminals.screen_model import ScreenModel, window_fits
from orbital_core.terminals.screen_snapshot import Snapshot, take_snapshot
from orbital_core.terminals.terminal_fence import STALE_FENCE, TARGET_ENDED, TerminalFence
from orbital_core.terminals.terminal_replies import TerminalReplies
from orbital_core.terminals.terminal_status import EndReason, RunState, TerminalRun
from orbital_core.terminals.utils import set_window_size
from orbital_core.terminals.write_ledger import DocumentStore, WriteEntry, WriteLedger, WriteResult
from orbital_core.terminals.writer_state import WriterOwner, WriterState

LOG = logging.getLogger(__name__)

KIND: Final = "terminal"
"""The kind of a terminal's document in the launcher's store, and of its facts' entries in the
launcher's record."""
LIST_LIMIT: Final = 100_000
KILL_SECONDS: Final = 5.0
"""How long a cgroup's kill waits for the kernel to find it empty (D12)."""
SETTLE_SECONDS: Final = 15.0
"""How long an end waits, once the process has been signalled, for its exit to be settled."""
REPLY_STOP_SECONDS: Final = 2.0
TOKEN: Final = re.compile(r"[A-Za-z0-9_-]{32,128}")
"""An exec or control token's form, as R1a's start checks it."""

SLOT_BUSY: Final = "slot_busy"
END_UNCONFIRMED: Final = "end_unconfirmed"
LAUNCH_FAILED: Final = "launch_failed"
PROCESS_ENDED: Final = "process_ended"
STEP_TERMINAL: Final = "terminal"
STEP_HELPER: Final = "helper"
STEP_ADOPT: Final = "adopt"
STEP_RECORD: Final = "record"

_OPEN_STATES: Final = (RunState.STARTING.value, RunState.RUNNING.value)
_WITH_PROCESS: Final = frozenset({RunState.RUNNING, RunState.EXITED})
_OWNERS: Final = frozenset(owner.value for owner in WriterOwner)


def _check_size(rows: object, cols: object, what: str) -> None:
    for name, value in (("rows", rows), ("cols", cols)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{what}.{name} must be a positive integer")


def _check_revision(value: object, what: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{what}.selection_revision must be an integer of at least 1")


def _message(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


# --- the commands' payloads --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeenTerminal:
    """The terminal you saw when you started or ended the process, with its writer's
    generation; neither when no terminal was shown."""

    terminal_id: str | None
    writer_generation: int | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"terminal_id", "writer_generation"})

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "seen.terminal_id", optional=True)
        if self.writer_generation is not None:
            check_non_negative_int(self.writer_generation, "seen.writer_generation")
        if (self.terminal_id is None) != (self.writer_generation is None):
            raise ValueError("seen.writer_generation is set exactly with seen.terminal_id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"terminal_id": self.terminal_id, "writer_generation": self.writer_generation}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "seen"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_optional_uuid(document, "terminal_id", what),
            read_optional_int(document, "writer_generation", what),
        )


@dataclass(frozen=True, slots=True)
class TerminalStart:
    """What a start needs, which the host fills from its own state once it has checked your
    fence: the session (``fresh`` starts it with ``--session-id``, otherwise ``--resume``) and
    the selection's revision; the engagement whose worker plugin the process carries; the
    process's executor dispatch with its exec and control tokens (R1a section 7.4), which go to
    its shims and its control path and never into a record; and the window size."""

    claude_session_id: str
    fresh: bool
    selection_revision: int
    engagement_id: str
    exec_dispatch_id: str
    exec_token: str = field(repr=False)
    control_token: str = field(repr=False)
    rows: int
    cols: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "claude_session_id",
            "fresh",
            "selection_revision",
            "engagement_id",
            "exec_dispatch_id",
            "exec_token",
            "control_token",
            "rows",
            "cols",
        }
    )

    def __post_init__(self) -> None:
        what = "start"
        check_uuid(self.claude_session_id, f"{what}.claude_session_id")
        if not isinstance(self.fresh, bool):
            raise ValueError(f"{what}.fresh must be true or false")
        _check_revision(self.selection_revision, what)
        check_uuid(self.engagement_id, f"{what}.engagement_id")
        check_uuid(self.exec_dispatch_id, f"{what}.exec_dispatch_id")
        for name in ("exec_token", "control_token"):
            token = getattr(self, name)
            if not isinstance(token, str) or TOKEN.fullmatch(token) is None:
                raise ValueError(f"{what}.{name} must be a token")
        if self.exec_token == self.control_token:
            raise ValueError(f"{what}.exec_token and {what}.control_token must differ")
        _check_size(self.rows, self.cols, what)
        if not window_fits(self.rows, self.cols):
            raise ValueError(f"{what}'s window is beyond the screen model's bounds")

    @property
    def dispatch_id(self) -> str:
        """The process's executor dispatch, by the name R1a's launch environment reads."""
        return self.exec_dispatch_id

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the command's payload, which holds the tokens."""
        return {
            "claude_session_id": self.claude_session_id,
            "fresh": self.fresh,
            "selection_revision": self.selection_revision,
            "engagement_id": self.engagement_id,
            "exec_dispatch_id": self.exec_dispatch_id,
            "exec_token": self.exec_token,
            "control_token": self.control_token,
            "rows": self.rows,
            "cols": self.cols,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "start"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            claude_session_id=read_uuid(document, "claude_session_id", what),
            fresh=read_bool(document, "fresh", what),
            selection_revision=read_int(document, "selection_revision", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            exec_dispatch_id=read_uuid(document, "exec_dispatch_id", what),
            exec_token=read_str(document, "exec_token", what),
            control_token=read_str(document, "control_token", what),
            rows=read_int(document, "rows", what),
            cols=read_int(document, "cols", what),
        )


@dataclass(frozen=True, slots=True)
class StartCommand:
    """``terminal_start``'s payload (``terminal.restart``): the terminal you saw, which the
    start replaces, and the start."""

    seen: SeenTerminal
    start: TerminalStart

    KEYS: ClassVar[frozenset[str]] = frozenset({"seen", "start"})

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"seen": self.seen.to_dict(), "start": self.start.to_dict()}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "payload"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            SeenTerminal.from_dict(read_object(document, "seen", what)),
            TerminalStart.from_dict(read_object(document, "start", what)),
        )


@dataclass(frozen=True, slots=True)
class ModeCommand:
    """``set_mode``'s payload: ``interactive`` with the start of the selected session's
    process, or ``headless`` without one, which ends the live process; either with the
    terminal you saw."""

    mode: ExecutionMode
    seen: SeenTerminal
    start: TerminalStart | None

    INTERACTIVE_KEYS: ClassVar[frozenset[str]] = frozenset({"mode", "seen", "start"})
    HEADLESS_KEYS: ClassVar[frozenset[str]] = frozenset({"mode", "seen"})

    def __post_init__(self) -> None:
        if not isinstance(self.mode, ExecutionMode):
            raise ValueError("payload.mode must be an ExecutionMode")
        if (self.start is not None) != (self.mode is ExecutionMode.INTERACTIVE):
            raise ValueError("payload.start is set exactly for interactive mode")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        document: dict[str, Any] = {"mode": self.mode.value, "seen": self.seen.to_dict()}
        if self.start is not None:
            document["start"] = self.start.to_dict()
        return document

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "payload"
        document = require_object(value, what)
        interactive = document.get("mode") == ExecutionMode.INTERACTIVE.value
        keys = cls.INTERACTIVE_KEYS if interactive else cls.HEADLESS_KEYS
        require_exact_keys(document, keys, what)
        start = None
        if interactive:
            start = TerminalStart.from_dict(read_object(document, "start", what))
        return cls(
            read_enum(document, "mode", ExecutionMode, what),
            SeenTerminal.from_dict(read_object(document, "seen", what)),
            start,
        )


@dataclass(frozen=True, slots=True)
class InputCommand:
    """``terminal_input``'s payload: the bytes you typed or pasted (standard base64 on the
    wire), the fence you sent them with, and when the host recorded them."""

    fence: TerminalFence
    data: bytes = field(repr=False)
    recorded_at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"fence", "data", "recorded_at"})

    def __post_init__(self) -> None:
        if not isinstance(self.fence, TerminalFence):
            raise ValueError("payload.fence must be a TerminalFence")
        if not isinstance(self.data, bytes) or not self.data:
            raise ValueError("payload.data must hold at least one byte")
        check_time(self.recorded_at, "payload.recorded_at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "fence": self.fence.to_dict(),
            "data": encode_base64(self.data),
            "recorded_at": format_time(self.recorded_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "payload"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            TerminalFence.from_dict(read_object(document, "fence", what)),
            decode_base64(document["data"], f"{what}.data"),
            read_time(document, "recorded_at", what),
        )


@dataclass(frozen=True, slots=True)
class ResizeCommand:
    """``terminal_resize``'s payload: the window size, the fence you sent it with, and when
    the host recorded it. The screen model's bound is the arbiter's check."""

    fence: TerminalFence
    rows: int
    cols: int
    recorded_at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"fence", "rows", "cols", "recorded_at"})

    def __post_init__(self) -> None:
        if not isinstance(self.fence, TerminalFence):
            raise ValueError("payload.fence must be a TerminalFence")
        _check_size(self.rows, self.cols, "payload")
        check_time(self.recorded_at, "payload.recorded_at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "fence": self.fence.to_dict(),
            "rows": self.rows,
            "cols": self.cols,
            "recorded_at": format_time(self.recorded_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "payload"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            TerminalFence.from_dict(read_object(document, "fence", what)),
            read_int(document, "rows", what),
            read_int(document, "cols", what),
            read_time(document, "recorded_at", what),
        )


# --- answers -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Answer:
    """The owner's answer to one command: its receipt's state, the reason a refusal names,
    and the detail."""

    state: ReceiptState
    reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def receipt(self, command_id: str, kind: str) -> CommandReceipt:
        """The command's receipt."""
        return CommandReceipt(command_id, kind, self.state, self.reason, dict(self.detail))


def answer_of(outcome: WriteOutcome) -> Answer:
    """A write's answer (plan R3 6.6): ``applied`` and ``partial`` are applied, with the bytes
    the PTY accepted and the rest discarded, and a partial write's reason; ``refused`` is not
    applied, with its reason; ``unknown`` is ``application_unknown``, never written again."""
    detail: dict[str, Any] = {
        "accepted_bytes": outcome.accepted_bytes,
        "discarded_bytes": outcome.discarded_bytes,
        "total_bytes": outcome.total_bytes,
    }
    if outcome.result is WriteResult.APPLIED:
        return Answer(ReceiptState.APPLIED, None, detail)
    if outcome.result is WriteResult.PARTIAL:
        return Answer(ReceiptState.APPLIED, None, {**detail, "discard_reason": outcome.reason})
    if outcome.result is WriteResult.REFUSED:
        return Answer(ReceiptState.NOT_APPLIED, outcome.reason, detail)
    return Answer(ReceiptState.APPLICATION_UNKNOWN, None, detail)


# --- facts -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AnswerCounts:
    """The terminal's answers to its program's queries: queued by the screen model, written
    whole, dropped (with 64 waiting, or once the writer stopped) and failed."""

    queued: int
    written: int
    dropped: int
    failed: int

    KEYS: ClassVar[frozenset[str]] = frozenset({"queued", "written", "dropped", "failed"})

    def __post_init__(self) -> None:
        for name in ("queued", "written", "dropped", "failed"):
            check_non_negative_int(getattr(self, name), f"answers.{name}")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "queued": self.queued,
            "written": self.written,
            "dropped": self.dropped,
            "failed": self.failed,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "answers"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_int(document, "queued", what),
            read_int(document, "written", what),
            read_int(document, "dropped", what),
            read_int(document, "failed", what),
        )


@dataclass(frozen=True, slots=True)
class SnapshotCounts:
    """The screen snapshots taken, and how many gave up each step to stay within the cap: the
    oldest scrollback rows, then the screens' attributes, then their text (given up only with
    the attributes)."""

    taken: int
    scrollback_trimmed: int
    attributes_dropped: int
    text_dropped: int

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"taken", "scrollback_trimmed", "attributes_dropped", "text_dropped"}
    )

    def __post_init__(self) -> None:
        for name in ("taken", "scrollback_trimmed", "attributes_dropped", "text_dropped"):
            check_non_negative_int(getattr(self, name), f"snapshots.{name}")
        if max(self.scrollback_trimmed, self.attributes_dropped) > self.taken:
            raise ValueError("snapshots: no step is counted more often than snapshots were taken")
        if self.text_dropped > self.attributes_dropped:
            raise ValueError("snapshots: the text is given up only with the attributes")

    def counted(self, snapshot: Snapshot) -> SnapshotCounts:
        """These counts with *snapshot* added."""
        return SnapshotCounts(
            taken=self.taken + 1,
            scrollback_trimmed=self.scrollback_trimmed + int(snapshot.scrollback_dropped > 0),
            attributes_dropped=self.attributes_dropped + int(snapshot.attributes_dropped),
            text_dropped=self.text_dropped + int(snapshot.text_dropped),
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "taken": self.taken,
            "scrollback_trimmed": self.scrollback_trimmed,
            "attributes_dropped": self.attributes_dropped,
            "text_dropped": self.text_dropped,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "snapshots"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_int(document, "taken", what),
            read_int(document, "scrollback_trimmed", what),
            read_int(document, "attributes_dropped", what),
            read_int(document, "text_dropped", what),
        )


NO_SNAPSHOTS: Final = SnapshotCounts(0, 0, 0, 0)


@dataclass(frozen=True, slots=True)
class ScreenFacts:
    """What the screen model consumed without keeping (sequences, strings and combining marks
    it could not place), whether it failed (then it has had no output since, and no screen is
    served), and the snapshots taken of it."""

    unhandled: int
    strings: int
    dropped_marks: int
    failed: bool
    snapshots: SnapshotCounts

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"unhandled", "strings", "dropped_marks", "failed", "snapshots"}
    )

    def __post_init__(self) -> None:
        for name in ("unhandled", "strings", "dropped_marks"):
            check_non_negative_int(getattr(self, name), f"screen.{name}")
        if not isinstance(self.failed, bool):
            raise ValueError("screen.failed must be true or false")
        if not isinstance(self.snapshots, SnapshotCounts):
            raise ValueError("screen.snapshots must be SnapshotCounts")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "unhandled": self.unhandled,
            "strings": self.strings,
            "dropped_marks": self.dropped_marks,
            "failed": self.failed,
            "snapshots": self.snapshots.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "screen"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            read_int(document, "unhandled", what),
            read_int(document, "strings", what),
            read_int(document, "dropped_marks", what),
            read_bool(document, "failed", what),
            SnapshotCounts.from_dict(read_object(document, "snapshots", what)),
        )


@dataclass(frozen=True, slots=True)
class TerminalFacts:
    """The launcher's facts about one terminal, which the host reads from the launcher's
    record: the terminal and its executor dispatch, the session and selection it was started
    for, its process's incarnation (none while starting, nor for a start that failed before
    the process existed), its writer, its run, its window size, whether its cgroup was found
    empty once the run ended (``None`` while it runs, or when not observed), the bytes refused
    or discarded per sender, its answers' counts, and its screen model's."""

    terminal_id: str
    exec_dispatch_id: str
    claude_session_id: str
    selection_revision: int
    fresh: bool
    process: ProcessIncarnation | None
    writer: WriterState
    run: TerminalRun
    rows: int
    cols: int
    cgroup_empty: bool | None
    refused_bytes: Mapping[str, int]
    answers: AnswerCounts
    screen: ScreenFacts

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "terminal_id",
            "exec_dispatch_id",
            "claude_session_id",
            "selection_revision",
            "fresh",
            "process",
            "writer",
            "run",
            "rows",
            "cols",
            "cgroup_empty",
            "refused_bytes",
            "answers",
            "screen",
        }
    )

    def __post_init__(self) -> None:
        what = "terminal"
        for name in ("terminal_id", "exec_dispatch_id", "claude_session_id"):
            check_uuid(getattr(self, name), f"{what}.{name}")
        _check_revision(self.selection_revision, what)
        if not isinstance(self.fresh, bool):
            raise ValueError(f"{what}.fresh must be true or false")
        if self.process is not None and not isinstance(self.process, ProcessIncarnation):
            raise ValueError(f"{what}.process must be a ProcessIncarnation or None")
        if not isinstance(self.writer, WriterState):
            raise ValueError(f"{what}.writer must be a WriterState")
        if not isinstance(self.run, TerminalRun):
            raise ValueError(f"{what}.run must be a TerminalRun")
        state = self.run.state
        if state is RunState.STARTING and self.process is not None:
            raise ValueError("a starting terminal has no process yet")
        if state in _WITH_PROCESS and self.process is None:
            raise ValueError(f"a terminal whose run is {state} has its process")
        _check_size(self.rows, self.cols, what)
        if not window_fits(self.rows, self.cols):
            raise ValueError(f"{what}'s window is beyond the screen model's bounds")
        if self.cgroup_empty is not None and (
            not isinstance(self.cgroup_empty, bool) or not state.is_final
        ):
            raise ValueError(f"{what}.cgroup_empty is a boolean, known once the run is over")
        if not isinstance(self.refused_bytes, Mapping) or set(self.refused_bytes) != _OWNERS:
            raise ValueError(f"{what}.refused_bytes counts each writer owner's bytes")
        for owner, count in self.refused_bytes.items():
            check_non_negative_int(count, f"{what}.refused_bytes.{owner}")
        if not isinstance(self.answers, AnswerCounts):
            raise ValueError(f"{what}.answers must be AnswerCounts")
        if not isinstance(self.screen, ScreenFacts):
            raise ValueError(f"{what}.screen must be ScreenFacts")

    def fence(self) -> TerminalFence | None:
        """The fence a command for this terminal carries now; ``None`` without a process."""
        if self.process is None:
            return None
        return TerminalFence(
            self.claude_session_id,
            self.terminal_id,
            self.process,
            self.selection_revision,
            self.writer.generation,
        )

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "terminal_id": self.terminal_id,
            "exec_dispatch_id": self.exec_dispatch_id,
            "claude_session_id": self.claude_session_id,
            "selection_revision": self.selection_revision,
            "fresh": self.fresh,
            "process": None if self.process is None else self.process.to_dict(),
            "writer": self.writer.to_dict(),
            "run": self.run.to_dict(),
            "rows": self.rows,
            "cols": self.cols,
            "cgroup_empty": self.cgroup_empty,
            "refused_bytes": dict(self.refused_bytes),
            "answers": self.answers.to_dict(),
            "screen": self.screen.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "terminal"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        process = document["process"]
        empty = document["cgroup_empty"]
        if empty is not None and not isinstance(empty, bool):
            raise ValueError(f"{what}.cgroup_empty must be true, false or null")
        refused = read_object(document, "refused_bytes", what)
        return cls(
            terminal_id=read_uuid(document, "terminal_id", what),
            exec_dispatch_id=read_uuid(document, "exec_dispatch_id", what),
            claude_session_id=read_uuid(document, "claude_session_id", what),
            selection_revision=read_int(document, "selection_revision", what),
            fresh=read_bool(document, "fresh", what),
            process=None if process is None else ProcessIncarnation.from_dict(process),
            writer=WriterState.from_dict(read_object(document, "writer", what)),
            run=TerminalRun.from_dict(read_object(document, "run", what)),
            rows=read_int(document, "rows", what),
            cols=read_int(document, "cols", what),
            cgroup_empty=empty,
            refused_bytes={str(key): read_int(refused, key, what) for key in refused},
            answers=AnswerCounts.from_dict(read_object(document, "answers", what)),
            screen=ScreenFacts.from_dict(read_object(document, "screen", what)),
        )


def _facts(
    terminal_id: str,
    start: TerminalStart,
    run: TerminalRun,
    writer: WriterState,
    *,
    process: ProcessIncarnation | None = None,
    cgroup_empty: bool | None = None,
) -> TerminalFacts:
    """The facts of a terminal that has no parts: one starting, or whose start failed."""
    return TerminalFacts(
        terminal_id=terminal_id,
        exec_dispatch_id=start.exec_dispatch_id,
        claude_session_id=start.claude_session_id,
        selection_revision=start.selection_revision,
        fresh=start.fresh,
        process=process,
        writer=writer,
        run=run,
        rows=start.rows,
        cols=start.cols,
        cgroup_empty=cgroup_empty,
        refused_bytes=dict.fromkeys(sorted(_OWNERS), 0),
        answers=AnswerCounts(0, 0, 0, 0),
        screen=ScreenFacts(0, 0, 0, False, NO_SNAPSHOTS),
    )


@dataclass(frozen=True, slots=True)
class ScreenRead:
    """The screen at a ring offset: the snapshot rebuilds it in a fresh terminal of ``rows``
    by ``cols``, and every byte from ``offset`` on is in the ring or reported as a gap (D10)."""

    snapshot: Snapshot
    offset: int
    rows: int
    cols: int


@dataclass(frozen=True, slots=True)
class Reconciled:
    """What the launcher's start found its previous instance left: the terminals that ended
    with it, the write entries whose outcome is unknown, and the turns made ``unknown``."""

    terminals: tuple[TerminalFacts, ...]
    entries: tuple[WriteEntry, ...]
    turns: tuple[TurnRecord, ...]


# --- the process -------------------------------------------------------------------------


class ProcessCgroup(Protocol):
    """The process's own cgroup, as the owner uses it (R1a's ``Cgroup``)."""

    @property
    def name(self) -> str: ...

    def kill(self, timeout: float = ...) -> bool: ...

    def remove(self) -> bool: ...


class TerminalCgroups(Protocol):
    """The launcher's cgroups for terminals' processes (R1a's process owner), named by the
    terminal: ``create`` makes a fresh one, raising ``LaunchError`` (``cgroup``); ``find``
    names one that may no longer exist, which a kill then finds empty."""

    def create(self, name: str) -> ProcessCgroup: ...

    def find(self, name: str) -> ProcessCgroup: ...


@dataclass(frozen=True, slots=True)
class StartedProcess:
    """A process the launcher started for a terminal: its handle and incarnation, its argument
    vector, and *release*, which removes what its launch left (the launch directory) once it
    has ended."""

    process: subprocess.Popen[bytes]
    incarnation: ProcessIncarnation
    argv: tuple[str, ...]
    release: Callable[[], None]


StartProcess = Callable[[int, ProcessCgroup], StartedProcess]
"""The launcher's start of a terminal's process in the given cgroup, with the given PTY slave
as its standard input, output and error and its controlling terminal. It raises
``LaunchError`` naming the step that failed, once it has removed what else it made (the
launch directory); the owner clears the cgroup."""


class OwnerStore(DocumentStore, Protocol):
    """The launcher's store of current documents, as the owner uses it: the write ledger's
    documents and the terminals', written in transactions that nested calls join."""

    def transaction(self) -> AbstractContextManager[object]: ...


def _clear(cgroup: ProcessCgroup) -> bool:
    """Kill whatever is left in *cgroup* and remove it; whether it was found empty: the kernel
    confirmed it, or let it be removed, which it allows only once it is empty."""
    killed = False
    try:
        killed = cgroup.kill(KILL_SECONDS)
    except OSError:
        LOG.exception("the terminal's cgroup %s could not be killed", cgroup.name)
    try:
        removed = cgroup.remove()
    except OSError:
        LOG.exception("the terminal's cgroup %s could not be removed", cgroup.name)
        removed = False
    return removed or killed


def _release(started: StartedProcess) -> None:
    try:
        started.release()
    except Exception:  # what a launch left never keeps a terminal from ending
        LOG.exception("the launch of process %s left files behind", started.process.pid)


class _Port:
    """The arbiter's way into the PTY: the session's writes, and a resize that sets the PTY's
    window and the screen model's together under the output ring's lock, between two chunks
    of output. The session is attached once adopted; until then the port is not running."""

    def __init__(self, model: ScreenModel) -> None:
        self._model = model
        self.session: PtySession | None = None

    @property
    def running(self) -> bool:
        session = self.session
        return session is not None and session.running

    def write(self, data: bytes, timeout: float = 5.0) -> int:
        return self._session().write(data, timeout)

    def resize(self, rows: int, columns: int) -> None:
        session = self._session()
        with session.ring.locked():
            session.resize(rows, columns)
            self._model.resize(rows, columns)

    def _session(self) -> PtySession:
        session = self.session
        if session is None:
            raise PtySessionError("the terminal is not running")
        return session


class InteractiveProcess:
    """One interactive process and its parts (see the module). ``lock`` guards its run, its
    end and its gate, whose rules run under it; ``done`` is set once its exit is settled."""

    def __init__(
        self,
        start: TerminalStart,
        terminal_id: str,
        started: StartedProcess,
        cgroup: ProcessCgroup,
        model: ScreenModel,
        port: _Port,
        arbiter: InputArbiter,
        replies: TerminalReplies,
        gate: ProcessGate,
        *,
        since: datetime,
    ) -> None:
        self.start = start
        self.terminal_id = terminal_id
        self.started = started
        self.cgroup = cgroup
        self.model = model
        self.arbiter = arbiter
        self.replies = replies
        self.gate = gate
        self.lock = threading.RLock()
        self.done = threading.Event()
        self.session: PtySession | None = None
        self._port = port
        self._run = TerminalRun(RunState.RUNNING, since)
        self._ending: EndReason | None = None
        self._failed_step: str | None = None
        self._cgroup_empty: bool | None = None
        self._snapshots = NO_SNAPSHOTS
        """The snapshots taken of the model, kept under the ring's lock as the model is."""

    @property
    def incarnation(self) -> ProcessIncarnation:
        return self.started.incarnation

    @property
    def run(self) -> TerminalRun:
        with self.lock:
            return self._run

    @property
    def ending(self) -> EndReason | None:
        """Why the owner is ending the process, once it is."""
        with self.lock:
            return self._ending

    @property
    def cgroup_empty(self) -> bool | None:
        with self.lock:
            return self._cgroup_empty

    @property
    def running(self) -> bool:
        return self._port.running

    @property
    def ring(self) -> OutputRing:
        return self._session().ring

    @property
    def size(self) -> tuple[int, int]:
        """The screen model's window size, as ``(rows, columns)``, read between two chunks."""
        session = self.session
        if session is None:
            return self.model.rows, self.model.columns
        with session.ring.locked():
            return self.model.rows, self.model.columns

    def attach(self, session: PtySession, since: datetime) -> None:
        """The session that adopted the process; the run is ``running`` from *since*."""
        with self.lock:
            self.session = session
            self._port.session = session
            self._run = TerminalRun(RunState.RUNNING, since)

    def kill_cgroup(self) -> bool:
        """Kill every process in the process's cgroup; whether the kernel found it empty."""
        try:
            return self.cgroup.kill(KILL_SECONDS)
        except OSError:
            LOG.exception("the cgroup of terminal %s could not be killed", self.terminal_id)
            return False

    def begin_end(self, reason: EndReason) -> None:
        """The owner ends the process for *reason*, unless it has ended by itself already: the
        gate closes new work at once."""
        with self.lock:
            if self._ending is None and self.running:
                self._ending = reason
            self.gate.close(reason.value)

    def fail_start(self, step: str) -> None:
        """The start failed at *step* after the process was adopted: the gate closes new work,
        and its exit records the failure."""
        with self.lock:
            self._failed_step = step
            self.gate.close(LAUNCH_FAILED)

    def confirm_empty(self) -> None:
        """Its cgroup, not found empty when it exited, has been found empty since."""
        with self.lock:
            self._cgroup_empty = True

    def settle_exit(self, status: int, at: datetime, *, cgroup_empty: bool) -> None:
        """The process exited with *status* (``Popen.returncode``): ``ended`` for the owner's
        reason, ``start_failed`` for a start that failed late, else ``exited``."""
        with self.lock:
            since = max(at, self._run.since)
            if self._failed_step is not None:
                self._run = TerminalRun(RunState.START_FAILED, since, step=self._failed_step)
            else:
                self._run = TerminalRun.from_returncode(status, since, reason=self._ending)
            self._cgroup_empty = cgroup_empty

    def gate_facts(self) -> ProcessFacts:
        """What the gate reads from the launcher's records at a prompt."""
        return ProcessFacts(process_alive=self.running, writer=self.arbiter.writer)

    def screen(self) -> ScreenRead | None:
        """The model's snapshot with the ring's end, taken together under the ring's lock;
        ``None`` once the model has failed, since its screen no longer matches the bytes. Each
        snapshot is counted there, with each step it gave up to stay within its cap."""
        session = self._session()
        with session.ring.locked():
            if session.listener_failed:
                return None
            snapshot = take_snapshot(self.model)
            self._snapshots = self._snapshots.counted(snapshot)
            return ScreenRead(snapshot, session.ring.end, self.model.rows, self.model.columns)

    def facts(self) -> TerminalFacts:
        """The terminal's facts now."""
        with self.lock:
            run, empty, session = self._run, self._cgroup_empty, self.session
        if session is None:
            counters, failed = self.model.counters(), False
            rows, cols = self.model.rows, self.model.columns
            snapshots = self._snapshots
        else:
            with session.ring.locked():
                counters, failed = self.model.counters(), session.listener_failed
                rows, cols = self.model.rows, self.model.columns
                snapshots = self._snapshots
        replies = self.replies.counts()
        refused = self.arbiter.refused_bytes()
        return TerminalFacts(
            terminal_id=self.terminal_id,
            exec_dispatch_id=self.start.exec_dispatch_id,
            claude_session_id=self.start.claude_session_id,
            selection_revision=self.start.selection_revision,
            fresh=self.start.fresh,
            process=self.started.incarnation,
            writer=self.arbiter.writer,
            run=run,
            rows=rows,
            cols=cols,
            cgroup_empty=empty,
            refused_bytes={owner.value: refused[owner] for owner in WriterOwner},
            answers=AnswerCounts(
                queued=counters.answers,
                written=replies.written,
                dropped=counters.dropped_answers + replies.dropped,
                failed=replies.failed,
            ),
            screen=ScreenFacts(
                unhandled=counters.unhandled,
                strings=counters.strings,
                dropped_marks=counters.dropped_marks,
                failed=failed,
                snapshots=snapshots,
            ),
        )

    def _session(self) -> PtySession:
        session = self.session
        if session is None:
            raise PtySessionError("the terminal has no session yet")
        return session


# --- the owner ---------------------------------------------------------------------------


class InteractiveOwner:
    """The launcher's interactive process: at most one live, and the last that ended (see the
    module). Starts and ends run on the launcher's main thread, one at a time; input and
    resize may come from any thread.

    *store* keeps the terminals' documents and the write ledger's. *publish* appends a
    terminal's facts to the launcher's record inside the store's transaction; a process's
    reader thread calls it while a start or an end may wait for that process, so it takes no
    lock of the launcher's own. *cgroups* makes and finds the processes' cgroups; *run_uid* is
    the user Claude Code runs as; *window* says why a command the host recorded at the given
    time is too old to apply, or ``None``.

    Locks: a process's ``lock`` may be held while the owner's own is taken, never the other
    way round."""

    def __init__(
        self,
        store: OwnerStore,
        tracker: TurnTracker,
        publish: Callable[[TerminalFacts], object],
        *,
        cgroups: TerminalCgroups,
        run_uid: int,
        window: Callable[[datetime], str | None],
        clock: Callable[[], datetime] = utc_now,
        capacity: int = DEFAULT_CAPACITY,
        grace: float = STOP_GRACE_SECONDS,
    ) -> None:
        check_non_negative_int(run_uid, "owner.run_uid")
        if grace < 0:
            raise ValueError("the grace must not be negative")
        self._store = store
        self._tracker = tracker
        self._publish = publish
        self._cgroups = cgroups
        self._run_uid = run_uid
        self._window = window
        self._clock = clock
        self._capacity = capacity
        self._grace = grace
        self._ledger = WriteLedger(store, clock=clock)
        self._lock = threading.Lock()
        self._live: InteractiveProcess | None = None
        self._last: InteractiveProcess | None = None
        self._last_facts: TerminalFacts | None = None

    # --- reads -------------------------------------------------------------------------------

    @property
    def live(self) -> InteractiveProcess | None:
        """The live process, if any."""
        with self._lock:
            return self._live

    def terminal(self, terminal_id: str) -> InteractiveProcess | None:
        """The live terminal or the last that ended, by id: their output stays readable."""
        with self._lock:
            for process in (self._live, self._last):
                if process is not None and process.terminal_id == terminal_id:
                    return process
        return None

    def facts(self) -> TerminalFacts | None:
        """The live terminal's facts, else the last terminal's, else ``None``."""
        with self._lock:
            live, last = self._live, self._last_facts
        return live.facts() if live is not None else last

    def check(self, seen: SeenTerminal) -> str | None:
        """Why a start or an end fenced with *seen* cannot apply now, or ``None``.

        - With a live terminal, *seen* must name it at its writer's generation, else
          ``stale_fence``; then a start (which replaces it) or an end is ``slot_busy`` while a
          turn of the terminal is live or a task's dispatch is current at its gate.
        - With none, *seen* may be empty, or name the last terminal at its last writer's
          generation: a start then follows that ended terminal, and an end finds nothing left
          to end. Anything else is ``stale_fence``.
        """
        with self._lock:
            live, last = self._live, self._last_facts
        shown = (seen.terminal_id, seen.writer_generation)
        if live is not None:
            if shown != (live.terminal_id, live.arbiter.writer.generation):
                return STALE_FENCE
            return SLOT_BUSY if self._busy(live) else None
        if seen.terminal_id is None:
            return None
        if last is None or shown != (last.terminal_id, last.writer.generation):
            return STALE_FENCE
        return None

    # --- starts and ends (the launcher's main thread) --------------------------------------

    def mode(self, command: ModeCommand, start_process: StartProcess) -> Answer:
        """``set_mode``: interactive starts the selected session's process, headless ends the
        live one (``mode_off``)."""
        if command.start is None:
            return self.end(command.seen, EndReason.MODE_OFF)
        return self.start(command.seen, command.start, start_process)

    def start(
        self, seen: SeenTerminal, start: TerminalStart, start_process: StartProcess
    ) -> Answer:
        """Start the selected session's process (see the module), checked again here since
        other commands may have changed the terminal since intake. A live process it replaces
        ends first (``restart``); while that end, or an earlier one, cannot be confirmed,
        nothing starts (``end_unconfirmed``)."""
        reason = self.check(seen)
        if reason is not None:
            return self._refusal(reason)
        replaced: TerminalFacts | None = None
        live = self.live
        if live is not None:
            if not self._end(live, EndReason.RESTART):
                return self._unconfirmed(live.facts())
            replaced = live.facts()
        elif not self._cleared():
            return self._unconfirmed(self.facts())
        return self._open(start, replaced, start_process)

    def end(self, seen: SeenTerminal, reason: EndReason) -> Answer:
        """End the live process for *reason* by D12's sequence, fenced by *seen*. With none
        live, nothing is left to end once the last one's end is confirmed; the detail holds
        the terminal's facts."""
        refusal = self.check(seen)
        if refusal is not None:
            return self._refusal(refusal)
        live = self.live
        if live is None:
            if not self._cleared():
                return self._unconfirmed(self.facts())
            last = self.facts()
            return Answer(
                ReceiptState.APPLIED, None, {"terminal": None if last is None else last.to_dict()}
            )
        if not self._end(live, reason):
            return self._unconfirmed(live.facts())
        return Answer(ReceiptState.APPLIED, None, {"terminal": live.facts().to_dict()})

    def stop(self) -> bool:
        """The launcher stops: its live process ends by D12's sequence (``launcher_stopping``).
        Whether no process is left: every end confirmed."""
        live = self.live
        if live is not None:
            return self._end(live, EndReason.LAUNCHER_STOPPING)
        return self._cleared()

    def take_control(self, terminal_id: str, dispatch_id: str) -> TerminalFacts:
        """You take the live terminal's writer role at once, and the operator dispatch
        *dispatch_id* becomes current at its gate (plan R3 6.3; in Phase 2 only the launcher's
        test operation asks for it). The terminal's facts after the change. Raises
        ``ValueError`` when the terminal is not live, or the gate refuses the dispatch
        (``ProcessGateError``), and nothing changes then."""
        live = self.live
        if live is None or live.terminal_id != terminal_id:
            raise ValueError(f"terminal {terminal_id} is not live")
        with live.lock:
            generation = live.arbiter.writer.generation + 1
            operator = OperatorDispatch(dispatch_id, terminal_id, generation, self._clock())
            live.gate.take_control(operator)
            live.arbiter.change_writer(WriterOwner.HUMAN)
            facts = live.facts()
            try:
                self._record(facts)
            except Exception:  # the change stands; the terminal's next record carries it
                LOG.exception("terminal %s's new writer could not be recorded", terminal_id)
        return facts

    def reconcile(self, swept: Callable[[str], bool | None]) -> Reconciled:
        """At the launcher's start, once its sweep has killed what its previous instance left
        and before anything is applied: each terminal left starting or running ended with that
        instance (``launcher_restarted``: no PTY outlives the launcher), its cgroup as the
        sweep found it (*swept*, by the terminal's id: emptied or none left, not emptied, or
        ``None`` without a sweep); each write entry without its result becomes ``unknown``,
        and each live turn ``unknown``. The last terminal's facts are kept: a start may name
        it, and a cgroup of it not found empty is cleared before anything starts."""
        if self.live is not None:
            raise RuntimeError("the owner reconciles before any start")
        at = self._clock()
        ended: list[TerminalFacts] = []
        with self._store.transaction():
            for row in self._store.objects(KIND, states=_OPEN_STATES, limit=LIST_LIMIT):
                facts = TerminalFacts.from_dict(row.document)
                run = TerminalRun(
                    RunState.ENDED,
                    max(at, facts.run.since),
                    reason=EndReason.LAUNCHER_RESTARTED,
                )
                changed = replace(facts, run=run, cgroup_empty=swept(facts.terminal_id))
                self._store.put(KIND, changed.terminal_id, run.state.value, changed.to_dict(), at)
                self._publish(changed)
                ended.append(changed)
        entries = self._ledger.mark_unknown()
        turns = self._tracker.mark_unknown()
        latest = self._store.objects(KIND, limit=1)
        with self._lock:
            self._last = None
            self._last_facts = TerminalFacts.from_dict(latest[0].document) if latest else None
        return Reconciled(tuple(ended), tuple(entries), tuple(turns))

    # --- input and resize --------------------------------------------------------------------

    def input(self, command_id: str, command: InputCommand) -> Answer:
        """Write *command*'s bytes through the fenced terminal's arbiter (plan R3 6.6): a copy
        is answered from the write ledger, and the host's record must be at most ten seconds
        old."""
        target = self._target(command.fence)
        if target is None:
            return self._unrouted(command_id, command.fence, len(command.data))
        outcome = target.arbiter.write(
            command_id,
            command.fence,
            command.data,
            source=WriterOwner.HUMAN,
            admit=lambda: self._window(command.recorded_at),
        )
        return answer_of(outcome)

    def resize(self, command_id: str, command: ResizeCommand) -> Answer:
        """Set the fenced terminal's window size through its arbiter, checked and recorded as
        input is; a resize that changed the size is published with the terminal's facts."""
        target = self._target(command.fence)
        if target is None:
            return self._unrouted(command_id, command.fence, 0)
        before = target.size
        outcome = target.arbiter.resize(
            command_id,
            command.fence,
            command.rows,
            command.cols,
            source=WriterOwner.HUMAN,
            admit=lambda: self._window(command.recorded_at),
        )
        if outcome.result is WriteResult.APPLIED and target.size != before:
            try:
                self._record(target.facts())
            except Exception:  # the resize applied; the next change publishes the size
                LOG.exception("terminal %s's new size could not be recorded", target.terminal_id)
        return answer_of(outcome)

    # --- internals ---------------------------------------------------------------------------

    def _busy(self, process: InteractiveProcess) -> bool:
        """A turn of the terminal is live, or a task's dispatch is current at its gate."""
        if self._tracker.live(terminal_id=process.terminal_id):
            return True
        with process.lock:
            return isinstance(process.gate.current, DispatchGate)

    def _refusal(self, reason: str) -> Answer:
        facts = self.facts()
        detail = {"terminal": None if facts is None else facts.to_dict()}
        return Answer(ReceiptState.NOT_APPLIED, reason, detail)

    def _unconfirmed(self, facts: TerminalFacts | None) -> Answer:
        detail = {"terminal": None if facts is None else facts.to_dict()}
        return Answer(ReceiptState.REFUSED, END_UNCONFIRMED, detail)

    def _cleared(self) -> bool:
        """Whether nothing of the last terminal is left (D12): a cgroup of it not found empty
        when it ended is killed again here, and once found empty the terminal's facts say so
        and are recorded."""
        with self._lock:
            last, facts = self._last, self._last_facts
        if facts is None or facts.cgroup_empty is not False:
            return True
        if not _clear(self._cgroups.find(facts.terminal_id)):
            LOG.warning("terminal %s's cgroup is still not empty", facts.terminal_id)
            return False
        if last is not None and last.terminal_id == facts.terminal_id:
            last.confirm_empty()
            facts = last.facts()
        else:
            facts = replace(facts, cgroup_empty=True)
        with self._lock:
            if self._last_facts is not None and self._last_facts.terminal_id == facts.terminal_id:
                self._last_facts = facts
        try:
            self._record(facts)
        except Exception:  # found empty all the same; the record is the host's view of it
            LOG.exception("terminal %s's emptied cgroup could not be recorded", facts.terminal_id)
        return True

    def _end(self, process: InteractiveProcess, reason: EndReason) -> bool:
        """D12: ``SIGTERM`` through the pidfd, the grace, then the cgroup killed (the PTY
        session's end of an adopted program), and on the exit its leftovers killed and the
        cgroup found empty. Whether the exit is settled with the cgroup found empty."""
        process.begin_end(reason)
        session = process.session
        if session is not None:
            session.terminate(self._grace)
        if not process.done.wait(self._grace + SETTLE_SECONDS):
            LOG.warning("terminal %s did not end", process.terminal_id)
            return False
        return process.cgroup_empty is True

    def _open(
        self, start: TerminalStart, replaced: TerminalFacts | None, start_process: StartProcess
    ) -> Answer:
        """The start's steps (see the module). A failed step is ``launch_failed`` naming it,
        once what the start made is removed and its cgroup cleared."""
        terminal_id = new_id()
        now = self._clock()
        writer = WriterState.initial(now)
        try:
            self._record(_facts(terminal_id, start, TerminalRun(RunState.STARTING, now), writer))
        except Exception as exc:  # nothing is made before the start is recorded
            LOG.exception("terminal %s could not be recorded starting", terminal_id)
            detail = {"step": STEP_RECORD, "message": _message(exc), "terminal": None}
            return Answer(ReceiptState.REFUSED, LAUNCH_FAILED, detail)
        try:
            cgroup = self._cgroups.create(terminal_id)
        except LaunchError as exc:
            return self._failed(terminal_id, start, writer, exc.step, exc.message)
        except Exception as exc:
            LOG.exception("terminal %s's cgroup could not be made", terminal_id)
            return self._failed(terminal_id, start, writer, STEP_HELPER, _message(exc))
        try:
            master, slave = os.openpty()
        except OSError as exc:
            message = f"no terminal: {exc}"
            return self._failed(terminal_id, start, writer, STEP_TERMINAL, message, cgroup=cgroup)
        try:
            try:
                set_window_size(master, start.rows, start.cols)
            except OSError as exc:
                raise LaunchError(STEP_TERMINAL, f"the window size was refused: {exc}") from None
            started = start_process(slave, cgroup)
        except LaunchError as exc:
            os.close(master)
            return self._failed(terminal_id, start, writer, exc.step, exc.message, cgroup=cgroup)
        except Exception as exc:  # anything else is a failed start, never a crash
            LOG.exception("terminal %s's process could not be started", terminal_id)
            os.close(master)
            message = _message(exc)
            return self._failed(terminal_id, start, writer, STEP_HELPER, message, cgroup=cgroup)
        finally:
            os.close(slave)
        try:
            process = self._assemble(terminal_id, start, started, cgroup, writer, now)
        except Exception as exc:
            LOG.exception("terminal %s's parts could not be made", terminal_id)
            empty = self._abandon(started, cgroup, master)
            return self._failed(
                terminal_id,
                start,
                writer,
                STEP_ADOPT,
                _message(exc),
                process=started.incarnation,
                cgroup=cgroup,
                empty=empty,
            )
        return self._adopt(process, master, replaced)

    def _assemble(
        self,
        terminal_id: str,
        start: TerminalStart,
        started: StartedProcess,
        cgroup: ProcessCgroup,
        writer: WriterState,
        now: datetime,
    ) -> InteractiveProcess:
        """The process's parts, its replies' writer started; the session comes next."""
        model = ScreenModel(start.rows, start.cols)
        port = _Port(model)
        arbiter = InputArbiter(
            port,
            self._ledger,
            claude_session_id=start.claude_session_id,
            terminal_id=terminal_id,
            process=started.incarnation,
            selection_revision=start.selection_revision,
            writer=writer,
            clock=self._clock,
        )
        replies = TerminalReplies(arbiter, name=terminal_id[:8])
        gate = ProcessGate(
            target=start.claude_session_id,
            fresh_session=start.fresh,
            terminal_id=terminal_id,
            run_uid=self._run_uid,
            tracker=self._tracker,
        )
        process = InteractiveProcess(
            start, terminal_id, started, cgroup, model, port, arbiter, replies, gate, since=now
        )
        replies.start()
        return process

    def _adopt(
        self, process: InteractiveProcess, master: int, replaced: TerminalFacts | None
    ) -> Answer:
        """Adopt the started process and make it live. Its exit, which the session's reader
        may report at once, waits on the process's lock until it is recorded running."""
        start, started = process.start, process.started
        model, replies = process.model, process.replies

        def listener(chunk: bytes) -> None:
            model.feed(chunk)
            answers = model.take_answers()
            if answers:
                replies.offer(answers)

        failure: str | None = None
        with process.lock:
            try:
                session = PtySession.adopt(
                    started.process,
                    master,
                    argv=started.argv,
                    start_time=started.incarnation.start_ticks,
                    rows=start.rows,
                    columns=start.cols,
                    kill=process.kill_cgroup,
                    capacity=self._capacity,
                    on_exit=lambda status: self._exited(process, status),
                    listener=listener,
                )
            except Exception as exc:  # adopt takes nothing when it fails
                LOG.exception("terminal %s's process could not be adopted", process.terminal_id)
                replies.stop(REPLY_STOP_SECONDS)
                empty = self._abandon(started, process.cgroup, master)
                return self._failed(
                    process.terminal_id,
                    start,
                    process.arbiter.writer,
                    STEP_ADOPT,
                    _message(exc),
                    process=started.incarnation,
                    cgroup=process.cgroup,
                    empty=empty,
                )
            process.attach(session, self._clock())
            facts = process.facts()
            try:
                self._record(facts)
            except Exception as exc:
                LOG.exception("terminal %s could not be recorded running", process.terminal_id)
                process.fail_start(STEP_RECORD)
                failure = _message(exc)
            with self._lock:
                self._live = process
        if failure is not None:
            return self._unrecorded(process, failure)
        detail = {
            "terminal": facts.to_dict(),
            "replaced": None if replaced is None else replaced.to_dict(),
        }
        return Answer(ReceiptState.APPLIED, None, detail)

    def _unrecorded(self, process: InteractiveProcess, message: str) -> Answer:
        """A started process that could not be recorded running ends by D12's sequence, and
        the slot stays held until its exit is settled (``start_failed``, step ``record``)."""
        session = process.session
        if session is not None:
            session.terminate(self._grace)
        if not process.done.wait(self._grace + SETTLE_SECONDS):
            LOG.warning("terminal %s did not end", process.terminal_id)
        detail = {"step": STEP_RECORD, "message": message, "terminal": process.facts().to_dict()}
        return Answer(ReceiptState.REFUSED, LAUNCH_FAILED, detail)

    def _abandon(self, started: StartedProcess, cgroup: ProcessCgroup, master: int) -> bool:
        """End a started process the owner could not take: its cgroup killed, the process
        reaped (killed by its pid if the cgroup could not: an unreaped child keeps its pid),
        the cgroup removed once empty and its launch released. Whether the cgroup was found
        empty."""
        with contextlib.suppress(OSError):
            os.close(master)
        empty = _clear(cgroup)
        try:
            started.process.wait(KILL_SECONDS)
        except subprocess.TimeoutExpired:
            started.process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                started.process.wait(KILL_SECONDS)
            empty = _clear(cgroup)
        _release(started)
        return empty

    def _failed(
        self,
        terminal_id: str,
        start: TerminalStart,
        writer: WriterState,
        step: str,
        message: str,
        *,
        process: ProcessIncarnation | None = None,
        cgroup: ProcessCgroup | None = None,
        empty: bool | None = None,
    ) -> Answer:
        """A start that failed at *step*: its cgroup, if made, cleared (unless *empty* says how
        it was found already), and the start recorded ``start_failed`` as the last terminal."""
        if cgroup is not None and empty is None:
            empty = _clear(cgroup)
        run = TerminalRun(RunState.START_FAILED, self._clock(), step=step)
        facts = _facts(terminal_id, start, run, writer, process=process, cgroup_empty=empty)
        with self._lock:
            self._last = None
            self._last_facts = facts
        try:
            self._record(facts)
        except Exception:  # the answer carries the facts all the same
            LOG.exception("terminal %s's failed start could not be recorded", terminal_id)
        detail = {"step": step, "message": message, "terminal": facts.to_dict()}
        return Answer(ReceiptState.REFUSED, LAUNCH_FAILED, detail)

    def _exited(self, process: InteractiveProcess, status: int) -> None:
        """The process has ended, on its PTY reader's thread once the session ended: its
        cgroup's leftovers killed and the cgroup removed once empty, its launch released, its
        replies stopped, its gate closed, its live turns ``unknown``, and its facts recorded.
        The slot is free then."""
        try:
            with process.lock:
                empty = _clear(process.cgroup)
                _release(process.started)
                process.replies.stop(REPLY_STOP_SECONDS)
                process.gate.close(PROCESS_ENDED)
                try:
                    self._tracker.process_ended(process.terminal_id)
                    process.gate.settle()
                except Exception:
                    LOG.exception("terminal %s's turns could not be closed", process.terminal_id)
                process.settle_exit(status, self._clock(), cgroup_empty=empty)
                facts = process.facts()
                with self._lock:
                    if self._live is process:
                        self._live = None
                    self._last = process
                    self._last_facts = facts
                try:
                    self._record(facts)
                except Exception:
                    LOG.exception("terminal %s's end could not be recorded", process.terminal_id)
        finally:
            process.done.set()

    def _record(self, facts: TerminalFacts) -> None:
        """Keep *facts* as the terminal's document and append them to the launcher's record, in
        one transaction."""
        with self._store.transaction():
            self._store.put(
                KIND, facts.terminal_id, facts.run.state.value, facts.to_dict(), self._clock()
            )
            self._publish(facts)

    def _target(self, fence: TerminalFence) -> InteractiveProcess | None:
        with self._lock:
            for process in (self._live, self._last):
                if process is not None and process.terminal_id == fence.terminal_id:
                    return process
        return None

    def _unrouted(self, command_id: str, fence: TerminalFence, total: int) -> Answer:
        """A command for no terminal the owner holds parts of: a copy gets its recorded
        outcome; the last terminal, named with its process, has ended (after a launcher
        restart, or a start that failed); any other is stale. Nothing is recorded."""
        entry = self._ledger.entry(command_id)
        if entry is not None:
            return answer_of(WriteOutcome.of(entry))
        with self._lock:
            last = self._last_facts
        named = last is not None and (fence.terminal_id, fence.process) == (
            last.terminal_id,
            last.process,
        )
        detail = {"accepted_bytes": 0, "discarded_bytes": total, "total_bytes": total}
        return Answer(ReceiptState.NOT_APPLIED, TARGET_ENDED if named else STALE_FENCE, detail)
