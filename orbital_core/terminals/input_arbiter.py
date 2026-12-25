"""The only way into a terminal's input: the writer check, the fence recheck and the write
ledger (plan R3 6.6, 6.10).

One ``InputArbiter`` per PTY keeps the terminal's writer and the values its fence names.
Immediately before it writes a command, and again before each chunk, it rechecks the
command's whole fence and that the command's sender holds the writer role at the fence's
generation: a difference is ``stale_fence``, a fenced process that has ended
``target_ended``. Before the first byte it records the write's intent in the write ledger,
after each chunk the bytes the PTY accepted, and at the end the result. Bytes the PTY did
not accept are discarded and reported, never written again, so no byte is reported written
that the PTY did not accept. Refused and discarded bytes are counted per sender.

A change of writer takes effect at once: it never waits for a write in progress, which stops
before its next chunk. Writes and resizes apply one at a time.

The terminal's own answers to the program's queries (the cursor position, the device
attributes) are written through :meth:`InputArbiter.reply`, between two writes and never
inside one, so an answer never lands inside a pasted batch. They are not input: no writer,
no fence and no ledger entry.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol, Self

from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.utils import utc_now
from orbital_core.terminals.pty_session import PtySessionError
from orbital_core.terminals.screen_model import WINDOW_TOO_LARGE, window_fits
from orbital_core.terminals.terminal_fence import STALE_FENCE, TARGET_ENDED, TerminalFence
from orbital_core.terminals.write_ledger import (
    WriteEntry,
    WriteKind,
    WriteLedger,
    WriteResult,
    resize_payload,
)
from orbital_core.terminals.writer_state import WriterOwner, WriterState

MAX_BATCH: Final = 256 * 1024
"""The most bytes one command writes; the host refuses more before committing it."""
WRITE_CHUNK: Final = 4096
"""The bytes written between two rechecks, and between two records of the bytes accepted."""
WRITE_SECONDS: Final = 5.0
"""How long a command's bytes may wait for the program to read them; the rest is discarded."""
INPUT_TOO_LARGE: Final = "input_too_large"
"""The reason a command of more than ``MAX_BATCH`` bytes is refused with."""
NOT_ACCEPTED: Final = "not_accepted"
"""The reason bytes the PTY did not accept in time are discarded with."""


class TerminalInput(Protocol):
    """A PTY's input side, as its owner gives it to the arbiter (a ``PtySession``, or the
    owner's wrapper of one)."""

    @property
    def running(self) -> bool: ...

    def write(self, data: bytes, timeout: float = ...) -> int: ...

    def resize(self, rows: int, columns: int) -> None: ...


@dataclass(frozen=True, slots=True)
class WriteOutcome:
    """What became of a command's write: its result, its counts and why it stopped.

    ``recorded`` is ``False`` for a command refused before its intent was recorded, of which
    nothing was written. ``discarded_bytes`` is ``None`` when the result is ``unknown``.
    """

    command_id: str
    kind: WriteKind
    result: WriteResult
    total_bytes: int
    accepted_bytes: int
    discarded_bytes: int | None
    reason: str | None
    recorded: bool

    @classmethod
    def of(cls, entry: WriteEntry) -> Self:
        """The outcome *entry* records; ``unknown`` while it has no result, since only a
        failure between its intent and its result leaves it so."""
        return cls(
            command_id=entry.command_id,
            kind=entry.kind,
            result=WriteResult.UNKNOWN if entry.result is None else entry.result,
            total_bytes=entry.total_bytes,
            accepted_bytes=entry.accepted_bytes,
            discarded_bytes=entry.discarded_bytes,
            reason=entry.reason,
            recorded=True,
        )


class InputArbiter:
    """One PTY's writer, and the only way to write into the PTY (plan R3 6.6)."""

    def __init__(
        self,
        terminal: TerminalInput,
        ledger: WriteLedger,
        *,
        claude_session_id: str,
        terminal_id: str,
        process: ProcessIncarnation,
        selection_revision: int,
        writer: WriterState,
        clock: Callable[[], datetime] = utc_now,
        chunk: int = WRITE_CHUNK,
        seconds: float = WRITE_SECONDS,
    ) -> None:
        if not isinstance(writer, WriterState):
            raise ValueError("writer must be a WriterState")
        if chunk < 1 or seconds < 0:
            raise ValueError("a chunk holds at least one byte, and the wait is not negative")
        TerminalFence(
            claude_session_id, terminal_id, process, selection_revision, writer.generation
        )
        self._terminal = terminal
        self._ledger = ledger
        self._session = claude_session_id
        self._terminal_id = terminal_id
        self._process = process
        self._revision = selection_revision
        self._writer = writer
        self._clock = clock
        self._chunk = chunk
        self._seconds = seconds
        self._state = threading.Lock()
        """Guards the writer and the counts; never held while writing."""
        self._writes = threading.Lock()
        """Makes the writes and resizes one at a time."""
        self._refused: dict[WriterOwner, int] = dict.fromkeys(WriterOwner, 0)

    @property
    def terminal_id(self) -> str:
        return self._terminal_id

    @property
    def writer(self) -> WriterState:
        with self._state:
            return self._writer

    def fence(self) -> TerminalFence:
        """The fence a command for this terminal must carry now."""
        with self._state:
            return self._current()

    def refused_bytes(self) -> dict[WriterOwner, int]:
        """The bytes refused or discarded so far, per sender."""
        with self._state:
            return dict(self._refused)

    def change_writer(self, owner: WriterOwner, *, label: str | None = None) -> WriterState:
        """Give the writer role to *owner* at once: the generation grows by one, and a write
        in progress stops before its next chunk. The new writer."""
        with self._state:
            self._writer = self._writer.changed(owner, self._clock(), label=label)
            return self._writer

    def write(
        self,
        command_id: str,
        fence: TerminalFence,
        data: bytes,
        *,
        source: WriterOwner = WriterOwner.HUMAN,
        admit: Callable[[], str | None] | None = None,
    ) -> WriteOutcome:
        """Write *data*, the bytes of the command *command_id*, which *source* sent with
        *fence*.

        A copy of a command the ledger holds is answered from its entry and writes nothing.
        *admit*, when given, is asked first, immediately before the write, and a reason it
        returns refuses the command (the ten-second window, for instance).
        """
        if not isinstance(data, bytes) or not data:
            raise ValueError("a write has at least one byte")
        with self._writes:
            recorded = self._ledger.entry(command_id)
            if recorded is not None:
                return WriteOutcome.of(recorded)
            reason = INPUT_TOO_LARGE if len(data) > MAX_BATCH else None
            reason = reason or self._admission(fence, source, admit)
            if reason is not None:
                return self._refuse(command_id, WriteKind.INPUT, len(data), reason, source)
            entry, fresh = self._ledger.begin(
                command_id, self._terminal_id, WriteKind.INPUT, fence.writer_generation, data
            )
            if not fresh:
                return WriteOutcome.of(entry)
            accepted = 0
            deadline = time.monotonic() + self._seconds
            while accepted < len(data):
                reason = self._refusal(fence, source)
                if reason is not None:
                    break
                chunk = data[accepted : accepted + self._chunk]
                try:
                    written = self._terminal.write(chunk, max(deadline - time.monotonic(), 0.0))
                except PtySessionError:
                    reason = TARGET_ENDED
                    break
                accepted += written
                if written < len(chunk):
                    reason = NOT_ACCEPTED
                    break
                if accepted < len(data):
                    entry = self._ledger.progress(entry, accepted)
            entry = self._ledger.finish(entry, accepted, reason)
            self._count(source, entry.discarded_bytes or 0)
            return WriteOutcome.of(entry)

    def resize(
        self,
        command_id: str,
        fence: TerminalFence,
        rows: int,
        columns: int,
        *,
        source: WriterOwner = WriterOwner.HUMAN,
        admit: Callable[[], str | None] | None = None,
    ) -> WriteOutcome:
        """Set the window size to *rows* by *columns* for the command *command_id*, checked
        and recorded as :meth:`write` checks and records bytes. A size beyond the screen
        model's bounds is refused ``window_too_large``."""
        with self._writes:
            recorded = self._ledger.entry(command_id)
            if recorded is not None:
                return WriteOutcome.of(recorded)
            reason = None if window_fits(rows, columns) else WINDOW_TOO_LARGE
            reason = reason or self._admission(fence, source, admit)
            if reason is not None:
                return self._refuse(command_id, WriteKind.RESIZE, 0, reason, source)
            entry, fresh = self._ledger.begin(
                command_id,
                self._terminal_id,
                WriteKind.RESIZE,
                fence.writer_generation,
                resize_payload(rows, columns),
            )
            if not fresh:
                return WriteOutcome.of(entry)
            reason = self._refusal(fence, source)
            if reason is None:
                try:
                    self._terminal.resize(rows, columns)
                except PtySessionError:
                    reason = TARGET_ENDED
            return WriteOutcome.of(self._ledger.finish(entry, 0, reason))

    def reply(self, data: bytes, timeout: float) -> bool:
        """Write *data*, the terminal's own answer to a query of the program's, whole within
        *timeout* seconds, between two writes and never inside one: ``False`` when the program
        has ended or the PTY did not take all of it (the rest is discarded)."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("an answer has at least one byte")
        if timeout < 0:
            raise ValueError("the wait is not negative")
        with self._writes:
            if not self._terminal.running:
                return False
            try:
                return self._terminal.write(data, timeout) == len(data)
            except PtySessionError:
                return False

    def _current(self) -> TerminalFence:
        return TerminalFence(
            self._session, self._terminal_id, self._process, self._revision, self._writer.generation
        )

    def _admission(
        self, fence: TerminalFence, source: WriterOwner, admit: Callable[[], str | None] | None
    ) -> str | None:
        reason = None if admit is None else admit()
        return reason if reason is not None else self._refusal(fence, source)

    def _refusal(self, fence: TerminalFence, source: WriterOwner) -> str | None:
        """Why the command *source* sent with *fence* cannot be written now, or ``None``. The
        writer the sender saw must still hold the role: another owner at the fenced
        generation is a stale fence too."""
        with self._state:
            current = self._current()
            holder = self._writer.owner
        reason = fence.check(current, ended=not self._terminal.running)
        if reason is None and holder is not source:
            reason = STALE_FENCE
        return reason

    def _refuse(
        self, command_id: str, kind: WriteKind, total: int, reason: str, source: WriterOwner
    ) -> WriteOutcome:
        self._count(source, total)
        return WriteOutcome(command_id, kind, WriteResult.REFUSED, total, 0, total, reason, False)

    def _count(self, source: WriterOwner, count: int) -> None:
        if count:
            with self._state:
                self._refused[source] += count
