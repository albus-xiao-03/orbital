"""One terminal as the host publishes it: its PTY, process, writer, status and the controls
offered now (plan R3 5, 6.1, 6.5, 6.6, 6.7).

A terminal is one PTY of an agent: the Claude process's, which the launcher owns, or the Codex
terminal's, which the relay owns. Its id is chosen by its owner when the PTY starts and is
never reused, so a cursor or an offset never crosses PTYs; ``label`` is its display name.
The host publishes which commands it offers for the terminal now; the app never derives them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.selection_transition import SourceProcess
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_enum,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)
from orbital_core.host.messages.command_request import CommandName, StopTargetKind
from orbital_core.host.messages.hello import Agent
from orbital_core.terminals.utils import check_window_size


class WriterOwner(StrEnum):
    """Who may write into a terminal (plan R3 6.6).

    * ``codex``: Codex, through the launcher's delivery; the operator watches.
    * ``human``: the operator, who took control; Codex-originated input is refused.
    * ``none``: nobody, after a Release, or while a Stop fences the terminal's input.
    """

    CODEX = "codex"
    HUMAN = "human"
    NONE = "none"


class TerminalStatus(StrEnum):
    """What a terminal is doing, shown beside its pane with ``reason``.

    * ``starting``: the process is starting in its PTY.
    * ``not_ready``: the process runs, but its readiness is not positively established.
    * ``ready``: idle, its input prompt empty.
    * ``turn_running``: a turn (a task's or the operator's) is in progress.
    * ``frozen``: the launcher froze the process (a native session change, the deadline).
    * ``off_selection``: the process speaks for another session than the selected one.
    * ``ending``: the process is being ended (a switch, a Stop, the deadline).
    * ``ended``: the process exited.
    * ``unavailable``: no process can be shown or started now.
    * ``detached``: the PTY's owner no longer serves it.
    * ``connection_lost``: the host lost its link to the PTY's owner.
    * ``no_process``: the PTY's process is gone and nothing replaced it yet.
    """

    STARTING = "starting"
    NOT_READY = "not_ready"
    READY = "ready"
    TURN_RUNNING = "turn_running"
    FROZEN = "frozen"
    OFF_SELECTION = "off_selection"
    ENDING = "ending"
    ENDED = "ended"
    UNAVAILABLE = "unavailable"
    DETACHED = "detached"
    CONNECTION_LOST = "connection_lost"
    NO_PROCESS = "no_process"


class TerminalRole(StrEnum):
    """A Claude terminal's place in the selection (plan R3 6.5).

    * ``selected``: the selected session's terminal, labelled "selected".
    * ``activating``: B's terminal during a switch, "activating — not yet selected".
    * ``history``: A's terminal after a committed switch, its output kept.
    * ``none``: no part in the selection (the Codex terminal, for instance).
    """

    SELECTED = "selected"
    ACTIVATING = "activating"
    HISTORY = "history"
    NONE = "none"


class SwitchNote(StrEnum):
    """A's pane during and after an authorized switch (plan R3 6.5, step 2).

    * ``ending_for_switch``: A's process is ending for the switch, its exits shown per side
      as they are confirmed.
    * ``ended_for_switch``: A's process ended for the switch; this stays shown whatever
      happens to B.
    """

    ENDING_FOR_SWITCH = "ending_for_switch"
    ENDED_FOR_SWITCH = "ended_for_switch"


class HoldingKind(StrEnum):
    """What holds a terminal's slot after its turn: a tool process or an enrolled server."""

    TOOL = "tool"
    SERVER = "server"


@dataclass(frozen=True, slots=True)
class Writer:
    """A terminal's writer record, the input arbiter's (plan R3 6.6).

    ``generation`` increases at every change of owner, so a command carrying an older
    generation is refused; ``label`` names the owner for display (R4 adds the device);
    ``since`` is when the owner took the role.
    """

    owner: WriterOwner
    generation: int
    label: str
    since: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = ("owner", "generation", "label", "since")

    def __post_init__(self) -> None:
        if not isinstance(self.owner, WriterOwner):
            raise ValueError("writer.owner must be a WriterOwner")
        check_non_negative_int(self.generation, "writer.generation")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("writer.label must be a non-blank string")
        check_time(self.since, "writer.since")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "owner": self.owner.value,
            "generation": self.generation,
            "label": self.label,
            "since": format_time(self.since),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "writer"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            owner=read_enum(document, "owner", WriterOwner, what),
            generation=read_int(document, "generation", what),
            label=read_str(document, "label", what),
            since=read_time(document, "since", what),
        )


@dataclass(frozen=True, slots=True)
class SideExits:
    """A switch's ended process, side by side: the Claude process (the launcher) and its
    turn's tools (the exec service)."""

    claude: SourceProcess
    tools: SourceProcess

    REQUIRED: ClassVar[tuple[str, ...]] = ("claude", "tools")

    def __post_init__(self) -> None:
        for name in self.REQUIRED:
            if not isinstance(getattr(self, name), SourceProcess):
                raise ValueError(f"exits.{name} must be a SourceProcess")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"claude": self.claude.value, "tools": self.tools.value}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "exits"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            read_enum(document, "claude", SourceProcess, what),
            read_enum(document, "tools", SourceProcess, what),
        )


@dataclass(frozen=True, slots=True)
class HoldingProcess:
    """A process that holds the terminal's slot after its turn (plan R3 6.4, D24): a tool
    process still running, or an enrolled server, with the turn it served."""

    pid: int
    name: str
    kind: HoldingKind
    turn_id: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("pid", "name", "kind", "turn_id")

    def __post_init__(self) -> None:
        if isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid < 1:
            raise ValueError("holding.pid must be a positive integer")
        if not isinstance(self.name, str):
            raise ValueError("holding.name must be a string")
        if not isinstance(self.kind, HoldingKind):
            raise ValueError("holding.kind must be a HoldingKind")
        check_uuid(self.turn_id, "holding.turn_id", optional=True)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "pid": self.pid,
            "name": self.name,
            "kind": self.kind.value,
            "turn_id": self.turn_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "holding"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            pid=read_int(document, "pid", what),
            name=read_str(document, "name", what),
            kind=read_enum(document, "kind", HoldingKind, what),
            turn_id=read_optional_uuid(document, "turn_id", what),
        )


@dataclass(frozen=True, slots=True)
class Offers:
    """The commands the host offers for a terminal now, from the tables of plan R3 6.5 and
    6.7, and the kind of target a Stop offered here takes (set exactly when ``claude.stop``
    is offered)."""

    commands: tuple[CommandName, ...]
    stop_target: StopTargetKind | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("commands", "stop_target")

    def __post_init__(self) -> None:
        if not isinstance(self.commands, tuple) or not all(
            isinstance(item, CommandName) for item in self.commands
        ):
            raise ValueError("offers.commands must be a tuple of CommandName")
        if len(set(self.commands)) != len(self.commands):
            raise ValueError("offers.commands must be distinct")
        if self.stop_target is not None and not isinstance(self.stop_target, StopTargetKind):
            raise ValueError("offers.stop_target must be a StopTargetKind or None")
        if (CommandName.CLAUDE_STOP in self.commands) != (self.stop_target is not None):
            raise ValueError("offers.stop_target is set exactly when a Stop is offered")

    def offers(self, command: CommandName) -> bool:
        """``True`` if *command* is offered for this terminal now."""
        return command in self.commands

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "commands": [item.value for item in self.commands],
            "stop_target": None if self.stop_target is None else self.stop_target.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "offers"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        commands = []
        for item in read_list(document, "commands", what):
            try:
                commands.append(CommandName(item))
            except ValueError:
                raise ValueError(f"offers.commands {item!r} is not a known command") from None
        return cls(
            tuple(commands),
            read_optional_enum(document, "stop_target", StopTargetKind, what),
        )


@dataclass(frozen=True, slots=True)
class TerminalState:
    """A terminal in the snapshot's ``terminals`` and in ``terminal`` status items.

    For the Claude terminal: ``claude_session_id`` is the session its process speaks for,
    ``control_generation`` the launcher's count of control actions on the process incarnation
    (a Stop's intent, a takeover, a hand-back, a release, a freeze, a thaw; abort and
    ``process`` Stops carry it), ``task_id`` the task whose turn it runs, ``mode`` the
    engagement's execution mode and ``release_qualified`` whether its prompt release is
    qualified (R1a D32; no Deliver otherwise). For the Codex terminal those are ``None`` and
    ``codex_thread_id`` is the thread it shows.

    ``role``, ``transition_id``, ``switch_note`` and ``exits`` follow a switch (plan R3 6.5).
    ``holding`` lists what holds the slot after a turn. ``earliest_offset`` and
    ``next_offset`` bound the bytes ``GET /m1/terminals/<id>/output`` can return now.
    """

    terminal_id: str
    label: str
    agent: Agent
    sandbox: str | None
    process: ProcessIncarnation | None
    claude_session_id: str | None
    codex_thread_id: str | None
    writer: Writer
    control_generation: int | None
    task_id: str | None
    mode: ExecutionMode | None
    status: TerminalStatus
    reason: str | None
    role: TerminalRole
    transition_id: str | None
    switch_note: SwitchNote | None
    exits: SideExits | None
    holding: tuple[HoldingProcess, ...]
    release_qualified: bool | None
    rows: int
    cols: int
    earliest_offset: int
    next_offset: int
    offers: Offers

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "terminal_id",
        "label",
        "agent",
        "sandbox",
        "process",
        "claude_session_id",
        "codex_thread_id",
        "writer",
        "control_generation",
        "task_id",
        "mode",
        "status",
        "reason",
        "role",
        "transition_id",
        "switch_note",
        "exits",
        "holding",
        "release_qualified",
        "rows",
        "cols",
        "earliest_offset",
        "next_offset",
        "offers",
    )

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "terminal.terminal_id")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("terminal.label must be a non-blank string")
        if not isinstance(self.agent, Agent):
            raise ValueError("terminal.agent must be an Agent")
        if self.sandbox is not None and (
            not isinstance(self.sandbox, str) or not self.sandbox.strip()
        ):
            raise ValueError("terminal.sandbox must be a non-blank string or None")
        if self.process is not None and not isinstance(self.process, ProcessIncarnation):
            raise ValueError("terminal.process must be a ProcessIncarnation or None")
        for name in ("claude_session_id", "codex_thread_id", "task_id", "transition_id"):
            check_uuid(getattr(self, name), f"terminal.{name}", optional=True)
        if not isinstance(self.writer, Writer):
            raise ValueError("terminal.writer must be a Writer")
        if self.control_generation is not None:
            check_non_negative_int(self.control_generation, "terminal.control_generation")
        if self.mode is not None and not isinstance(self.mode, ExecutionMode):
            raise ValueError("terminal.mode must be an ExecutionMode or None")
        if not isinstance(self.status, TerminalStatus):
            raise ValueError("terminal.status must be a TerminalStatus")
        if self.reason is not None and not isinstance(self.reason, str):
            raise ValueError("terminal.reason must be a string or None")
        if not isinstance(self.role, TerminalRole):
            raise ValueError("terminal.role must be a TerminalRole")
        if self.switch_note is not None and not isinstance(self.switch_note, SwitchNote):
            raise ValueError("terminal.switch_note must be a SwitchNote or None")
        if self.exits is not None and not isinstance(self.exits, SideExits):
            raise ValueError("terminal.exits must be SideExits or None")
        if not isinstance(self.holding, tuple) or not all(
            isinstance(item, HoldingProcess) for item in self.holding
        ):
            raise ValueError("terminal.holding must be a tuple of HoldingProcess")
        if self.release_qualified is not None and not isinstance(self.release_qualified, bool):
            raise ValueError("terminal.release_qualified must be a boolean or None")
        for name in ("rows", "cols"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"terminal.{name} must be an integer")
        check_window_size(self.rows, self.cols)
        check_non_negative_int(self.earliest_offset, "terminal.earliest_offset")
        check_non_negative_int(self.next_offset, "terminal.next_offset")
        if self.earliest_offset > self.next_offset:
            raise ValueError("terminal.earliest_offset must not be after next_offset")
        if not isinstance(self.offers, Offers):
            raise ValueError("terminal.offers must be Offers")
        self._check_agent()
        if (self.switch_note is None) != (self.exits is None):
            raise ValueError("terminal.exits are shown exactly with a switch note")
        needs_transition = self.switch_note is not None or self.role is TerminalRole.ACTIVATING
        if needs_transition and self.transition_id is None:
            raise ValueError("an activating or switching terminal names its transition")

    def _check_agent(self) -> None:
        if self.agent is Agent.CLAUDE:
            if self.codex_thread_id is not None:
                raise ValueError("a Claude terminal shows no Codex thread")
            return
        claude_only = {
            "claude_session_id": self.claude_session_id,
            "control_generation": self.control_generation,
            "task_id": self.task_id,
            "mode": self.mode,
            "release_qualified": self.release_qualified,
            "transition_id": self.transition_id,
            "switch_note": self.switch_note,
        }
        for name, value in claude_only.items():
            if value is not None:
                raise ValueError(f"terminal.{name} is the Claude terminal's only")
        if self.role is not TerminalRole.NONE:
            raise ValueError("the Codex terminal has no part in the selection (role none)")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "terminal_id": self.terminal_id,
            "label": self.label,
            "agent": self.agent.value,
            "sandbox": self.sandbox,
            "process": None if self.process is None else self.process.to_dict(),
            "claude_session_id": self.claude_session_id,
            "codex_thread_id": self.codex_thread_id,
            "writer": self.writer.to_dict(),
            "control_generation": self.control_generation,
            "task_id": self.task_id,
            "mode": None if self.mode is None else self.mode.value,
            "status": self.status.value,
            "reason": self.reason,
            "role": self.role.value,
            "transition_id": self.transition_id,
            "switch_note": None if self.switch_note is None else self.switch_note.value,
            "exits": None if self.exits is None else self.exits.to_dict(),
            "holding": [item.to_dict() for item in self.holding],
            "release_qualified": self.release_qualified,
            "rows": self.rows,
            "cols": self.cols,
            "earliest_offset": self.earliest_offset,
            "next_offset": self.next_offset,
            "offers": self.offers.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "terminal"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        process = read_optional_object(document, "process", what)
        exits = read_optional_object(document, "exits", what)
        qualified = document["release_qualified"]
        if qualified is not None and not isinstance(qualified, bool):
            raise ValueError("terminal.release_qualified must be true, false or null")
        return cls(
            terminal_id=read_uuid(document, "terminal_id", what),
            label=read_str(document, "label", what),
            agent=read_enum(document, "agent", Agent, what),
            sandbox=read_optional_str(document, "sandbox", what),
            process=None if process is None else ProcessIncarnation.from_dict(process),
            claude_session_id=read_optional_uuid(document, "claude_session_id", what),
            codex_thread_id=read_optional_uuid(document, "codex_thread_id", what),
            writer=Writer.from_dict(read_object(document, "writer", what)),
            control_generation=read_optional_int(document, "control_generation", what),
            task_id=read_optional_uuid(document, "task_id", what),
            mode=read_optional_enum(document, "mode", ExecutionMode, what),
            status=read_enum(document, "status", TerminalStatus, what),
            reason=read_optional_str(document, "reason", what),
            role=read_enum(document, "role", TerminalRole, what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            switch_note=read_optional_enum(document, "switch_note", SwitchNote, what),
            exits=None if exits is None else SideExits.from_dict(exits),
            holding=tuple(
                HoldingProcess.from_dict(item) for item in read_list(document, "holding", what)
            ),
            release_qualified=qualified,
            rows=read_int(document, "rows", what),
            cols=read_int(document, "cols", what),
            earliest_offset=read_int(document, "earliest_offset", what),
            next_offset=read_int(document, "next_offset", what),
            offers=Offers.from_dict(read_object(document, "offers", what)),
        )
