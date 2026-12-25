"""The launcher's turn records: one for each prompt the process gate lets through (plan R3 6.3,
6.4).

A turn is one prompt of the interactive Claude Code process and the work it sets off. A task
turn runs under a task's dispatch: the delegated prompt, which R1a's release check let through
against the task's digest (plan R1a 8.2). Your turn runs under the operator dispatch: a prompt
you typed while you held the writer role. The process gate opens the turn's record when it
allows the prompt's ``UserPromptSubmit``, before the prompt reaches the model, so every record
names the prompt id Claude Code reported in that hook.

A record holds the turn's id, its kind, its task (a task turn's only), its dispatch, its
terminal, the prompt id, its state, when it opened and when it ended, and why it ended when
its end was not established. The id is the launcher's, and the host's and the executor's turn
records use the same id. It is derived, never drawn: a task turn's from its dispatch alone,
since a task's dispatch lets one prompt through, and your turn's from the operator dispatch
and the prompt id. So an open that repeats an earlier one finds the record that one made, and
a task's dispatch never has two turns.

States (:class:`TurnState`): ``open`` until the turn's model side has ended, ``ending`` until
its tool effects have ceased too, then ``ended``; ``unknown`` when the turn's process ended,
or the launcher restarted, before its end was established. ``ended`` and ``unknown`` are
final. The evidence of plan R3 6.4 establishes the ends; without it a turn ends here only
with its process (:meth:`TurnTracker.process_ended`) or at the launcher's next start
(:meth:`TurnTracker.mark_unknown`).

The records are documents of the kind ``turn`` in the launcher's store of current documents,
in their state. Each change is appended to the launcher's record, its state stream, in the
same transaction, by the callable the owner gives, so the host's turn rows follow the
launcher's.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Final, Protocol, Self

from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    optional_time,
    read_enum,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    utc_now,
)

KIND: Final = "turn"
"""The kind of the turn records in the launcher's store, and of their entries in its record."""
PROCESS_ENDED: Final = "process_ended"
"""Why a turn is ``unknown`` when its process ended before the turn's end was established."""
LAUNCHER_RESTARTED: Final = "launcher_restarted"
"""Why a turn is ``unknown`` when the launcher restarted before the turn's end was
established."""
LIST_LIMIT: Final = 100_000
"""The most records one listing reads: more turns than a launcher ever has open."""

_REASON: Final = re.compile(r"[a-z][a-z0-9_]*")


class TurnKind(StrEnum):
    """Whose prompt a turn answers (plan R3 6.3).

    * ``task``: a task's delegated prompt, under the task's dispatch.
    * ``operator``: a prompt you typed while you held the writer role, under the operator
      dispatch.
    """

    TASK = "task"
    OPERATOR = "operator"


class TurnState(StrEnum):
    """Where a turn is (plan R3 6.4).

    * ``open``: the gate let its prompt through, and its model side has not ended.
    * ``ending``: its model side has ended; its tool effects have not ceased yet.
    * ``ended``: its model side has ended and its tool effects have ceased.
    * ``unknown``: its process ended, or the launcher restarted, before its end was
      established, so nothing tells how it ended.
    """

    OPEN = "open"
    ENDING = "ending"
    ENDED = "ended"
    UNKNOWN = "unknown"


LIVE: Final = frozenset({TurnState.OPEN, TurnState.ENDING})
"""The states of a turn that has not ended."""
FINAL: Final = frozenset({TurnState.ENDED, TurnState.UNKNOWN})
"""The states a turn never leaves."""
NEXT: Final[Mapping[TurnState, frozenset[TurnState]]] = {
    TurnState.OPEN: frozenset({TurnState.ENDING, TurnState.ENDED, TurnState.UNKNOWN}),
    TurnState.ENDING: frozenset({TurnState.ENDED, TurnState.UNKNOWN}),
    TurnState.ENDED: frozenset(),
    TurnState.UNKNOWN: frozenset(),
}
"""The states a turn in each state may change to."""
_LIVE_VALUES: Final = (TurnState.OPEN.value, TurnState.ENDING.value)


def turn_id_for(kind: TurnKind, dispatch_id: str, prompt_id: str) -> str:
    """The id of the turn of *kind* that *prompt_id* opens under *dispatch_id*, a UUID of
    version 5 in the dispatch's namespace: from the dispatch alone for a task turn, since a
    task's dispatch lets one prompt through, and from the dispatch and the prompt for your
    turn."""
    if not isinstance(kind, TurnKind):
        raise ValueError("turn.kind must be a TurnKind")
    check_uuid(dispatch_id, "turn.dispatch_id")
    _check_prompt_id(prompt_id)
    name = "task" if kind is TurnKind.TASK else f"operator:{prompt_id}"
    return str(uuid.uuid5(uuid.UUID(dispatch_id), name))


def _check_prompt_id(value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("turn.prompt_id must be a non-blank string")


@dataclass(frozen=True, slots=True)
class TurnRecord:
    """One turn's record (plan R3 6.4), as stored and as appended to the launcher's record.

    ``task_id`` is set exactly for a task turn. ``prompt_id`` is the id Claude Code's
    ``UserPromptSubmit`` gave the prompt the gate let through. ``ended_at`` is set exactly once
    the turn is ``ended`` or ``unknown``, and is never before ``opened_at``. ``reason`` says
    why the turn's end was not established: every ``unknown`` turn has one, an ``ended`` turn
    may have one, and a turn that has not ended has none.
    """

    turn_id: str
    kind: TurnKind
    task_id: str | None
    dispatch_id: str
    terminal_id: str
    prompt_id: str
    state: TurnState
    opened_at: datetime
    ended_at: datetime | None = None
    reason: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "turn_id",
            "kind",
            "task_id",
            "dispatch_id",
            "terminal_id",
            "prompt_id",
            "state",
            "opened_at",
            "ended_at",
            "reason",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.turn_id, "turn.turn_id")
        if not isinstance(self.kind, TurnKind):
            raise ValueError("turn.kind must be a TurnKind")
        if self.kind is TurnKind.TASK:
            check_uuid(self.task_id, "turn.task_id")
        elif self.task_id is not None:
            raise ValueError("only a task turn has a task")
        check_uuid(self.dispatch_id, "turn.dispatch_id")
        check_uuid(self.terminal_id, "turn.terminal_id")
        _check_prompt_id(self.prompt_id)
        if not isinstance(self.state, TurnState):
            raise ValueError("turn.state must be a TurnState")
        check_time(self.opened_at, "turn.opened_at")
        check_time(self.ended_at, "turn.ended_at", optional=True)
        if self.reason is not None and (
            not isinstance(self.reason, str) or not _REASON.fullmatch(self.reason)
        ):
            raise ValueError("turn.reason must be a snake_case reason or None")
        self._check_end()

    def _check_end(self) -> None:
        if self.state not in FINAL:
            if self.ended_at is not None or self.reason is not None:
                raise ValueError("a turn that has not ended has no end time and no reason")
            return
        if self.ended_at is None:
            raise ValueError(f"an {self.state} turn has its end time")
        if self.ended_at < self.opened_at:
            raise ValueError("a turn does not end before it opened")
        if self.state is TurnState.UNKNOWN and self.reason is None:
            raise ValueError("an unknown turn has its reason")

    @property
    def live(self) -> bool:
        """``True`` while the turn has not ended (``open`` or ``ending``)."""
        return self.state in LIVE

    def same_turn(self, other: TurnRecord) -> bool:
        """``True`` if *other* names the same turn: the same id, kind, task, dispatch,
        terminal and prompt."""
        return (
            self.turn_id,
            self.kind,
            self.task_id,
            self.dispatch_id,
            self.terminal_id,
            self.prompt_id,
        ) == (
            other.turn_id,
            other.kind,
            other.task_id,
            other.dispatch_id,
            other.terminal_id,
            other.prompt_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Stored form, and the detail of the record's entry in the launcher's record."""
        return {
            "turn_id": self.turn_id,
            "kind": self.kind.value,
            "task_id": self.task_id,
            "dispatch_id": self.dispatch_id,
            "terminal_id": self.terminal_id,
            "prompt_id": self.prompt_id,
            "state": self.state.value,
            "opened_at": format_time(self.opened_at),
            "ended_at": optional_time(self.ended_at),
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the stored form."""
        what = "turn"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            turn_id=read_uuid(document, "turn_id", what),
            kind=read_enum(document, "kind", TurnKind, what),
            task_id=read_optional_uuid(document, "task_id", what),
            dispatch_id=read_uuid(document, "dispatch_id", what),
            terminal_id=read_uuid(document, "terminal_id", what),
            prompt_id=read_text(document, "prompt_id", what),
            state=read_enum(document, "state", TurnState, what),
            opened_at=read_time(document, "opened_at", what),
            ended_at=read_optional_time(document, "ended_at", what),
            reason=read_optional_str(document, "reason", what),
        )


class TurnError(ValueError):
    """A turn change the record refuses: a turn it does not hold, a change the turn's state
    does not allow, or an open naming a recorded turn with other facts."""


class StoredTurn(Protocol):
    """A turn's document as the launcher's store returns it."""

    @property
    def document(self) -> Mapping[str, Any]: ...


class TurnStore(Protocol):
    """The launcher's store of current documents, as the tracker uses it: documents kept by
    kind and id with their state, written in transactions that nested calls join."""

    def transaction(self) -> AbstractContextManager[object]: ...

    def get(self, kind: str, object_id: str) -> StoredTurn | None: ...

    def put(
        self, kind: str, object_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> object: ...

    def insert(
        self, kind: str, object_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> bool: ...

    def objects(
        self, kind: str, *, states: Sequence[str] = (), limit: int = 500
    ) -> Sequence[StoredTurn]: ...


class TurnTracker:
    """The launcher's turns, kept in its store of current documents. It holds no state of its
    own: every read goes to the store, and every change is one transaction, which also appends
    the changed record to the launcher's record through *publish*."""

    def __init__(
        self,
        store: TurnStore,
        publish: Callable[[TurnRecord], object],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._publish = publish
        self._clock = clock

    def turn(self, turn_id: str) -> TurnRecord | None:
        """The turn's record, if the launcher holds one."""
        row = self._store.get(KIND, turn_id)
        return None if row is None else TurnRecord.from_dict(row.document)

    def live(
        self, *, dispatch_id: str | None = None, terminal_id: str | None = None
    ) -> list[TurnRecord]:
        """The turns that have not ended (``open`` or ``ending``), the earliest opened first;
        only *dispatch_id*'s, or *terminal_id*'s, when given."""
        rows = self._store.objects(KIND, states=_LIVE_VALUES, limit=LIST_LIMIT)
        found = [
            record
            for record in (TurnRecord.from_dict(row.document) for row in rows)
            if (dispatch_id is None or record.dispatch_id == dispatch_id)
            and (terminal_id is None or record.terminal_id == terminal_id)
        ]
        return sorted(found, key=lambda record: (record.opened_at, record.turn_id))

    def open(
        self,
        kind: TurnKind,
        dispatch_id: str,
        terminal_id: str,
        prompt_id: str,
        *,
        task_id: str | None = None,
    ) -> tuple[TurnRecord, bool]:
        """Open the turn of the prompt *prompt_id* that the gate let through under
        *dispatch_id*, for the process of *terminal_id*, before the prompt reaches the model.

        The record, and whether this call opened it. An open that repeats an earlier one (the
        same dispatch and prompt, or for a task turn the same dispatch) gets that turn's
        record, whatever its state, if it names the same turn; otherwise it is refused
        (:class:`TurnError`), so a task's dispatch never opens a second turn.
        """
        record = TurnRecord(
            turn_id=turn_id_for(kind, dispatch_id, prompt_id),
            kind=kind,
            task_id=task_id,
            dispatch_id=dispatch_id,
            terminal_id=terminal_id,
            prompt_id=prompt_id,
            state=TurnState.OPEN,
            opened_at=self._clock(),
        )
        with self._store.transaction():
            if self._store.insert(
                KIND, record.turn_id, record.state.value, record.to_dict(), record.opened_at
            ):
                self._publish(record)
                return record, True
            existing = self.turn(record.turn_id)
        if existing is None:
            raise RuntimeError(f"turn {record.turn_id} could not be recorded")
        if not existing.same_turn(record):
            raise TurnError(
                f"turn {record.turn_id} is recorded for prompt {existing.prompt_id!r} on "
                f"terminal {existing.terminal_id}"
            )
        return existing, False

    def end(self, turn_id: str, state: TurnState, *, reason: str | None = None) -> TurnRecord:
        """Change the turn to *state* (``ending``, ``ended`` or ``unknown``), with the
        *reason* its end was not established. The record as it now is.

        A change to the state the turn is in already changes nothing, and its first reason
        stays. A change its state does not allow, or of a turn the launcher does not hold, is
        refused (:class:`TurnError`). The end time is the clock's, and never before the turn
        opened.
        """
        if not isinstance(state, TurnState) or state is TurnState.OPEN:
            raise ValueError("a turn changes to ending, ended or unknown")
        with self._store.transaction():
            current = self.turn(turn_id)
            if current is None:
                raise TurnError(f"turn {turn_id} is not recorded")
            if current.state is state:
                return current
            if state not in NEXT[current.state]:
                raise TurnError(f"turn {turn_id} is {current.state} and cannot become {state}")
            at = self._clock()
            changed = replace(
                current,
                state=state,
                ended_at=max(at, current.opened_at) if state in FINAL else None,
                reason=reason,
            )
            self._store.put(KIND, turn_id, changed.state.value, changed.to_dict(), at)
            self._publish(changed)
        return changed

    def process_ended(self, terminal_id: str) -> list[TurnRecord]:
        """The process of *terminal_id* has ended: each of its turns that has not ended
        becomes ``unknown`` (``process_ended``), since nothing established its end. The turns
        changed, the earliest opened first."""
        check_uuid(terminal_id, "turn.terminal_id")
        with self._store.transaction():
            return [
                self.end(record.turn_id, TurnState.UNKNOWN, reason=PROCESS_ENDED)
                for record in self.live(terminal_id=terminal_id)
            ]

    def mark_unknown(self) -> list[TurnRecord]:
        """At the launcher's start, before its gate answers: each turn that has not ended
        belonged to a process that ended with the launcher's previous run, and becomes
        ``unknown`` (``launcher_restarted``). The turns changed, the earliest opened first."""
        with self._store.transaction():
            return [
                self.end(record.turn_id, TurnState.UNKNOWN, reason=LAUNCHER_RESTARTED)
                for record in self.live()
            ]
