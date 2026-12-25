"""The launcher's turn records as the host keeps them: its ``turns`` rows (R3 sections 6.3 and
6.4).

The launcher opens a turn's record when its process gate lets a prompt through, before the
prompt reaches the model, and appends the record to its own record, its state stream, each
time the record changes. The host reads those entries by their kind, ``turn``, as it reads the
launcher's other records, with a strict reader of its own (:func:`read_turn`), so it imports
nothing of the launcher. A turn's id is the launcher's, and the host's row has the same id.

:func:`apply_turns` applies such entries to the host's rows, in the caller's transaction:

* a turn the host does not hold is recorded in the state its record gives, with the record's
  facts as the row's columns and the record itself as the row's document;
* a turn the host holds only moves on (:data:`NEXT`): a record that would not move it on
  changes nothing, so entries read again apply once;
* an entry the host cannot apply is an integrity problem of the launcher's link: it is logged
  and kept as a notice, once, and it never makes a second row or raises. Its record cannot be
  read; or it names a turn the host holds with other facts; or it names a dispatch's prompt
  that another turn holds; or it is a task turn whose task the host does not hold, or does
  not hold under that dispatch.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from orbital_core.bridges.models.utils import (
    check_time,
    read_enum,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)
from orbital_core.host.authority_store import AuthorityStore, TurnRow

KIND: Final = "turn"
"""The kind of the launcher's turn records in its record, and of the notices the host keeps of
those it cannot apply."""

LOG = logging.getLogger(__name__)

_REASON: Final = re.compile(r"[a-z][a-z0-9_]*")


class TurnKind(StrEnum):
    """Whose prompt a turn answers (R3 section 6.3).

    * ``task``: a task's delegated prompt, under the task's dispatch.
    * ``operator``: a prompt you typed while you held the writer role, under the operator
      dispatch.
    """

    TASK = "task"
    OPERATOR = "operator"


class TurnState(StrEnum):
    """Where a turn is (R3 section 6.4).

    * ``open``: its prompt was let through, and its model side has not ended.
    * ``ending``: its model side has ended; its tool effects have not ceased yet.
    * ``ended``: its model side has ended and its tool effects have ceased.
    * ``unknown``: its process ended, or the launcher restarted, before its end was
      established.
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
"""The states a turn in each state may move on to."""
KEYS: Final = frozenset(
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
"""The keys of a turn record, exactly."""


@dataclass(frozen=True, slots=True)
class LauncherTurn:
    """One of the launcher's turn records, as :func:`read_turn` read it (R3 section 6.4): the
    turn's id, kind, task (a task turn's only), dispatch, terminal and prompt, its state, when
    it opened and ended, and why its end was not established."""

    turn_id: str
    kind: TurnKind
    task_id: str | None
    dispatch_id: str
    terminal_id: str
    prompt_id: str
    state: TurnState
    opened_at: datetime
    ended_at: datetime | None
    reason: str | None

    def names(self, row: TurnRow) -> bool:
        """``True`` if *row* is this turn as the host holds it: the same id, kind, task,
        dispatch, terminal, prompt and open time."""
        return (
            self.turn_id,
            self.kind.value,
            self.task_id,
            self.dispatch_id,
            self.terminal_id,
            self.prompt_id,
            self.opened_at,
        ) == (
            row.turn_id,
            row.kind,
            row.task_id,
            row.dispatch_id,
            row.terminal_id,
            row.prompt_id,
            row.opened_at,
        )


def read_turn(value: object) -> LauncherTurn:
    """Strictly read the detail of a ``turn`` record: exactly its ten keys, by the rules the
    launcher writes it by. A task turn names its task, and only a task turn does; the prompt id
    is not blank; the end time is given exactly in the final states, and never before the
    open; a reason is snake_case, every ``unknown`` turn has one, and a turn that has not ended
    has none. ``ValueError`` for anything else."""
    what = "turn"
    document = require_object(value, what)
    require_exact_keys(document, KEYS, what)
    turn = LauncherTurn(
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
    if (turn.kind is TurnKind.TASK) != (turn.task_id is not None):
        raise ValueError(f"{what}.task_id is given exactly for a task turn")
    if turn.reason is not None and _REASON.fullmatch(turn.reason) is None:
        raise ValueError(f"{what}.reason must be a snake_case reason")
    if turn.state not in FINAL:
        if turn.ended_at is not None or turn.reason is not None:
            raise ValueError(f"a {what} that has not ended has no end time and no reason")
    elif turn.ended_at is None:
        raise ValueError(f"an {turn.state} {what} has its end time")
    elif turn.ended_at < turn.opened_at:
        raise ValueError(f"a {what} does not end before it opened")
    elif turn.state is TurnState.UNKNOWN and turn.reason is None:
        raise ValueError(f"an unknown {what} has its reason")
    return turn


@dataclass(frozen=True, slots=True)
class TurnProblem:
    """An entry :func:`apply_turns` could not apply: its sequence in the launcher's record
    (``None`` when it gives none) and why."""

    sequence: int | None
    problem: str


@dataclass(frozen=True, slots=True)
class AppliedTurns:
    """What :func:`apply_turns` did with the entries it was given, each in their order: the
    records it recorded new turns from, the records it moved turns on with, how many records
    changed nothing, and the entries it could not apply."""

    recorded: tuple[LauncherTurn, ...] = ()
    advanced: tuple[LauncherTurn, ...] = ()
    unchanged: int = 0
    problems: tuple[TurnProblem, ...] = ()


def apply_turns(
    store: AuthorityStore,
    records: Iterable[Mapping[str, Any]],
    at: datetime,
    *,
    link: str,
    record_instance: str,
) -> AppliedTurns:
    """Apply the launcher's ``turn`` record entries *records*, whole and in their order, to the
    host's turns at *at*, in the caller's transaction (or in one of its own); entries of
    another kind are passed over.

    A turn the host does not hold is recorded from its record: the record's facts as the
    row's columns, the record as its document, and no result yet. A turn the host holds moves
    on by a record whose state :data:`NEXT` allows from the row's: the row takes the record's
    state and the record as its document, and its end time once; any other record of it
    changes nothing. An entry that cannot be applied changes no turn: it is logged and kept as
    a notice of *link* in the launcher's record *record_instance*, once, since an entry read
    again is the same notice.

    Nothing in an entry raises. A failure of the store does, and the transaction rolls back.
    """
    check_time(at, "at")
    for name, text in (("link", link), ("record_instance", record_instance)):
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{name} must be a non-blank string")
    recorded: list[LauncherTurn] = []
    advanced: list[LauncherTurn] = []
    problems: list[TurnProblem] = []
    unchanged = 0
    with store.transaction():
        for entry in records:
            if not isinstance(entry, Mapping):
                LOG.warning("the launcher's record gave a turn entry that is not an object")
                problems.append(TurnProblem(None, "the entry is not an object"))
                continue
            if entry.get("kind") != KIND:
                continue
            try:
                detail = require_object(entry.get("detail"), "turn")
                turn = read_turn(detail)
            except ValueError as exc:
                problem: str | None = f"its record cannot be read ({exc})"
            else:
                problem = None
                row = store.turn(turn.turn_id)
                if row is None:
                    problem = _refusal(store, turn)
                    if problem is None:
                        store.insert_turn(_new_row(turn, detail, at))
                        recorded.append(turn)
                elif not turn.names(row):
                    problem = f"turn {turn.turn_id} is held with other facts"
                elif turn.state in NEXT[TurnState(row.state)] and store.advance_turn(
                    turn.turn_id,
                    (row.state,),
                    state=turn.state.value,
                    at=at,
                    document=dict(detail),
                    ended_at=turn.ended_at,
                ):
                    advanced.append(turn)
                else:
                    unchanged += 1
            if problem is not None:
                problems.append(_keep(store, entry, problem, at, link, record_instance))
    return AppliedTurns(tuple(recorded), tuple(advanced), unchanged, tuple(problems))


def _refusal(store: AuthorityStore, turn: LauncherTurn) -> str | None:
    """Why a turn the host does not hold cannot be recorded, if it cannot: its dispatch's
    prompt is another turn's, or it is a task turn of a task the host does not hold, or does
    not hold under that dispatch."""
    other = store.turn_of_prompt(turn.dispatch_id, turn.prompt_id)
    if other is not None:
        return (
            f"turn {turn.turn_id} names prompt {turn.prompt_id!r} of dispatch "
            f"{turn.dispatch_id}, which turn {other.turn_id} holds"
        )
    if turn.task_id is None:
        return None
    task = store.task(turn.task_id)
    if task is None:
        return f"turn {turn.turn_id} names task {turn.task_id}, which the host does not hold"
    if turn.dispatch_id not in (task.dispatch_id, *task.earlier_dispatch_ids):
        return (
            f"turn {turn.turn_id} names dispatch {turn.dispatch_id}, which is not one of "
            f"task {turn.task_id}'s"
        )
    return None


def _new_row(turn: LauncherTurn, document: Mapping[str, Any], at: datetime) -> TurnRow:
    """The host's row of a turn it does not hold yet, from the turn's record."""
    return TurnRow(
        turn_id=turn.turn_id,
        kind=turn.kind.value,
        task_id=turn.task_id,
        dispatch_id=turn.dispatch_id,
        terminal_id=turn.terminal_id,
        prompt_id=turn.prompt_id,
        state=turn.state.value,
        result_sha256=None,
        result=None,
        opened_at=turn.opened_at,
        ended_at=turn.ended_at,
        updated_at=at,
        document=dict(document),
    )


def _keep(
    store: AuthorityStore,
    entry: Mapping[str, Any],
    problem: str,
    at: datetime,
    link: str,
    record_instance: str,
) -> TurnProblem:
    """Keep *entry* as a notice and log *problem*, once; an entry with no sequence cannot be
    kept, and is logged each time."""
    found = entry.get("sequence")
    sequence = (
        found if isinstance(found, int) and not isinstance(found, bool) and found >= 1 else None
    )
    if sequence is None:
        LOG.warning("the launcher's record gave a turn entry with no sequence: %s", problem)
    elif store.insert_notice(
        link=link,
        record_instance=record_instance,
        record_sequence=sequence,
        kind=KIND,
        dispatch_id=_text(entry.get("dispatch_id")),
        transition_id=_text(entry.get("transition_id")),
        at=at,
        document=dict(entry),
    ):
        LOG.warning("the launcher's turn record %d was not applied: %s", sequence, problem)
    return TurnProblem(sequence, problem)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None
