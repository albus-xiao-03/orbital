"""The monitor's command ledger (plan R3 sections 6.10 and 9.2; D5).

Every operator command the monitor accepts is one row of ``monitor_commands``, keyed by the
request id the app chose (a canonical UUID). Its digest is the SHA-256 of ``{action, payload,
fence}`` as :func:`encode_command` writes it: a copy with the same digest is answered with the
row and acts on nothing; the same id with another digest is refused
(``409 request_id_conflict``).

A command is recorded and settled in one ``BEGIN IMMEDIATE`` transaction: the row is inserted
``queued``, its fence is checked against the host's current view, and it becomes ``denied``
(with a reason) or ``committed``, or stays ``queued`` under a hold (below); a committed
command's link commands are recorded in the same transaction, so commitment and the durable
intent to send stay one fact. A link that fails between the check and its record refuses the
record (:class:`RecordRefusedError`): the transaction rolls back whole, the link's rows with it,
and a second one records the command ``denied`` with the link's reason. The ``POST`` is
answered at commitment and never waits on an endpoint. A sender thread per endpoint then sends
the committed rows in commitment order, under their recorded command ids, and records each
answer with the new state: ``applied`` or ``not_applied`` (with a reason). A committed row
without an answer is sent again each :data:`RETRY_SECONDS` and holds back its endpoint's later
committed rows. After :data:`UNKNOWN_AFTER_SECONDS` it becomes ``application_unknown``: it holds
nothing back and is never sent again, so an endpoint that never received it cannot apply it
late. Only its endpoint's record is asked about it, less and less often, and only an answer
from that record settles it. A route that raises while sending or asking has given no answer.
States only move forward, and a final state (``denied``, ``applied``, ``not_applied``) never
changes.

A route holds a command its endpoint cannot take now (:class:`Hold`): terminal input, paste and
resize recorded while their endpoint's link is down are never committed (R3 section 6.10). The
row stays ``queued``, holds nothing back and is never sent, and once the hold's seconds have
passed since the host recorded it, its endpoint's sender denies it ``window_passed``, even if
the link came back meanwhile: keystrokes are never typed late.

When the host starts, a ``queued`` row becomes ``denied`` (``window_passed``), since its window
cannot be honoured across a restart, and a committed one past the bound becomes
``application_unknown``, before the monitor serves. Input, paste and composer text are never
stored: the row keeps the digest and the payload's size, the fence and what its route names as
the non-secret parameters. Every row is kept for the store's life.

Each phase registers the command kinds it offers, and a kind's route also builds its own parts
of the outcome. A route names its kind's one endpoint (a :class:`CommandRoute`), or, as a
:class:`RoutedByRequest`, the endpoints its kind is applied at and each request's own (a
terminal's input goes to the component that runs that terminal). A kind that is not offered is
refused before anything is recorded (``400 invalid_request``, reason ``command_not_offered``),
so its request id stays usable.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol, runtime_checkable

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import format_time, parse_time, utc_now
from orbital_core.host.authority_store import (
    AuthorityStore,
    MonitorCommandRow,
    StorageUnavailableError,
)
from orbital_core.host.messages.command_outcome import (
    COMMITTED_STATES,
    FINAL_STATES,
    CommandOutcome,
    CommandState,
    Commitment,
    Endpoint,
    HistoryEntry,
)
from orbital_core.host.messages.command_request import CommandName, CommandRequest, Fence
from orbital_core.host.messages.snapshot import RECENT_FINAL_COMMANDS

LOG = logging.getLogger(__name__)

UNKNOWN_AFTER_SECONDS = 30.0
"""How long a committed command waits for its endpoint's answer before it is shown as
``application_unknown`` (a bound of this design; the plan names none)."""

RETRY_SECONDS = 1.0
"""How long a sender waits before it sends an unanswered committed command again, and before
its first question about an ``application_unknown`` one."""

QUERY_MAX_SECONDS = 60.0
"""The longest wait between two questions about an ``application_unknown`` command: the wait
doubles from :data:`RETRY_SECONDS` up to this."""

WINDOW_PASSED = "window_passed"
"""The reason a ``queued`` command is denied with: one found at the host's start, and a held one
once its hold has ended (R3 section 6.10)."""

SECOND_COMMAND = "executor"
"""The name a request's second link command id is derived with: ``uuid5(request_id,
"executor")``."""

OUTCOME_PARTS = frozenset(
    {
        "stop",
        "abort",
        "extension",
        "delivery",
        "refused_bytes",
        "discarded_writes",
        "relay",
        "turn_id",
        "document",
    }
)
"""The parts of a command's outcome that its kind's route builds (:meth:`RouteSteps.parts`)."""

NON_FINAL_STATES = tuple(state.value for state in CommandState if state not in FINAL_STATES)
_REASON = re.compile(r"[a-z][a-z0-9_]*")


class CommandRefusedError(Exception):
    """A command refused before anything was recorded: the request's HTTP answer."""

    def __init__(
        self, status: int, code: ErrorCode, message: str, *, reason: str | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.reason = reason


class CommandEncodingError(ValueError):
    """A request the ledger cannot digest; the message is the refusal's."""


@dataclass(frozen=True, slots=True)
class RouteAnswer:
    """An endpoint's answer to a command, read from its record: applied, or not applied with
    a snake_case *reason*; *result* is what the endpoint answered, kept in the row."""

    applied: bool
    reason: str | None = None
    result: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.applied and self.reason is not None:
            raise ValueError("an applied command has no reason")
        if not self.applied and (
            not isinstance(self.reason, str) or _REASON.fullmatch(self.reason) is None
        ):
            raise ValueError("a command not applied has a snake_case reason")


@dataclass(frozen=True, slots=True)
class RouteRecord:
    """What a committed request became, recorded in its commitment transaction: the ids of its
    link commands (its request id, then, for a second command at the executor,
    ``uuid5(request_id, "executor")``) and the transition it is bound to, if any (Phase 7's
    Stop)."""

    command_ids: tuple[str, ...]
    transition_id: str | None = None


@dataclass(frozen=True, slots=True)
class Hold:
    """A route's answer that keeps a command ``queued`` as its endpoint cannot take it now (R3
    section 6.10: terminal input, paste and resize recorded while their endpoint's link is down
    are never committed). Its endpoint's sender denies it ``window_passed`` once *seconds* (a
    finite number above zero) have passed since the host recorded it. *reason* (snake_case)
    says why it is held: the row keeps it, and the outcome shows only ``queued``."""

    seconds: float
    reason: str

    def __post_init__(self) -> None:
        if (
            isinstance(self.seconds, bool)
            or not isinstance(self.seconds, int | float)
            or not 0 < self.seconds < math.inf
        ):
            raise ValueError("a hold lasts a finite number of seconds above zero")
        if not isinstance(self.reason, str) or _REASON.fullmatch(self.reason) is None:
            raise ValueError("a hold has a snake_case reason")


class RecordRefusedError(Exception):
    """A link refused to record a request's link command after the route's check let it
    through: another exchange marked the link failed in between. A route's
    :meth:`RouteSteps.record` raises it; the commitment transaction rolls back whole, the
    link's rows with it, and the ledger records the request ``denied`` with *reason*
    (snake_case) in a second transaction."""

    def __init__(self, reason: str) -> None:
        if not isinstance(reason, str) or _REASON.fullmatch(reason) is None:
            raise ValueError("a refused record has a snake_case reason")
        super().__init__(reason)
        self.reason = reason


class RouteSteps(Protocol):
    """How one command kind is checked, recorded, sent, asked about and shown, wherever it is
    applied; the phase that offers the kind registers its route."""

    def check(self, request: CommandRequest) -> str | Hold | None:
        """The snake_case reason the command is denied, from the host's current view (its
        fence, the writer, the target), a :class:`Hold` to keep it ``queued`` while its
        endpoint cannot take it, or ``None`` to commit it. Runs in the commitment
        transaction."""
        ...

    def record(self, request: CommandRequest, at: datetime) -> RouteRecord:
        """Record the link commands the request becomes, in the commitment transaction. A
        link that refuses one raises :class:`RecordRefusedError`."""
        ...

    def kept(self, request: CommandRequest) -> Mapping[str, Any]:
        """The parameters the row keeps: never input, paste or composer text."""
        ...

    def send(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Send a committed command, or send it again under its recorded ids (the endpoint
        deduplicates them), and return the endpoint's answer; ``None`` when there is none. A
        raise counts as no answer: the ledger logs it and the bound still applies."""
        ...

    def query(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Ask the endpoint's record about an ``application_unknown`` command, by its request
        id, without sending it again; ``None`` while the record holds no answer. A raise counts
        as no answer: the ledger logs it and asks again after the next wait."""
        ...

    def parts(self, row: MonitorCommandRow) -> Mapping[str, Any]:
        """The kind's own parts of the command's outcome, keys of :data:`OUTCOME_PARTS`,
        built from the row alone (its document keeps the endpoint's answer)."""
        ...


class CommandRoute(RouteSteps, Protocol):
    """The route of a kind applied at one endpoint."""

    @property
    def endpoint(self) -> Endpoint:
        """Where the command is applied."""
        ...


@runtime_checkable
class RoutedByRequest(RouteSteps, Protocol):
    """The route of a kind applied at more than one endpoint, each request at its own (a
    terminal's input at the component that runs that terminal)."""

    @property
    def endpoints(self) -> frozenset[Endpoint]:
        """Every endpoint a request of the kind can be applied at; the ledger starts a sender
        for each."""
        ...

    def endpoint_for(self, request: CommandRequest) -> Endpoint:
        """Where *request* is applied, one of :attr:`endpoints`. Asked once for each new
        request, in its commitment transaction, before :meth:`kept`, :meth:`check` and
        :meth:`record`; never for a copy."""
        ...


def encode_command(document: Mapping[str, Any]) -> bytes:
    """*document* as the ledger digests it: sorted keys, no spaces, UTF-8, an integer as an
    integer and any other number in its shortest round-trip spelling. Unlike the canonical
    JSON that signatures use, a number with a fraction is accepted, since an answer passed
    through to Codex may hold one; the app never recomputes this digest. Raises
    :class:`CommandEncodingError` for a lone surrogate, or a number beyond a double's
    range."""
    try:
        text = json.dumps(
            document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except ValueError:
        raise CommandEncodingError(
            "The command holds a number beyond the range of a double."
        ) from None
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise CommandEncodingError(
            "The command holds text that is not valid Unicode (a lone surrogate)."
        ) from None


def payload_of(request: CommandRequest) -> dict[str, Any]:
    """What a request asks for, beside its action and its fence: its task and its args (its
    version and request id are not digested)."""
    return {"task_id": request.task_id, "args": request.args.to_dict()}


def payload_digest(request: CommandRequest) -> tuple[str, int]:
    """The request's digest (the SHA-256 of ``{action, payload, fence}`` as
    :func:`encode_command` writes it) and its payload's size in bytes, as encoded. Raises
    :class:`CommandEncodingError`."""
    payload = payload_of(request)
    document = {
        "action": request.command.value,
        "payload": payload,
        "fence": None if request.fence is None else request.fence.to_dict(),
    }
    return hashlib.sha256(encode_command(document)).hexdigest(), len(encode_command(payload))


def outcome_of(row: MonitorCommandRow, parts: Mapping[str, Any] | None = None) -> CommandOutcome:
    """A row as the monitor serves it (``CommandOutcome``), with its kind's own *parts*
    (:meth:`RouteSteps.parts`); a part not given is absent."""
    extra = dict(parts or {})
    unknown = set(extra) - OUTCOME_PARTS
    if unknown:
        raise ValueError(f"a route built parts no command outcome has: {sorted(unknown)}")
    document = row.document
    history = tuple(HistoryEntry.from_dict(item) for item in document["history"])
    state = CommandState(row.state)
    committed = None
    if state in COMMITTED_STATES:
        if row.committed_at is None:
            raise StorageUnavailableError(f"monitor command {row.request_id} has no commitment")
        fence = document.get("fence")
        committed = Commitment(
            action=row.action,
            payload_sha256=row.payload_digest,
            fence=None if fence is None else Fence.from_dict(fence),
            at=row.committed_at,
        )
    return CommandOutcome(
        request_id=row.request_id,
        command=CommandName(row.action),
        state=state,
        reason=row.reason,
        history=history,
        endpoint=Endpoint(row.endpoint),
        committed=committed,
        stop=extra.get("stop"),
        abort=extra.get("abort"),
        extension=extra.get("extension"),
        delivery=extra.get("delivery"),
        refused_bytes=extra.get("refused_bytes"),
        discarded_writes=tuple(extra.get("discarded_writes", ())),
        relay=extra.get("relay"),
        turn_id=extra.get("turn_id"),
        document=extra.get("document"),
    )


class CommandLedger:
    """The ledger over the authority store; see the module's text."""

    def __init__(
        self,
        store: AuthorityStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        unknown_after: float = UNKNOWN_AFTER_SECONDS,
        retry_seconds: float = RETRY_SECONDS,
        query_max_seconds: float = QUERY_MAX_SECONDS,
    ) -> None:
        self._store = store
        self._clock = clock
        self._monotonic = monotonic
        self._unknown_after = unknown_after
        self._retry = retry_seconds
        self._query_max = query_max_seconds
        self._routes: dict[CommandName, CommandRoute | RoutedByRequest] = {}
        self._listeners: list[Callable[[tuple[str, ...]], None]] = []
        self._condition = threading.Condition()
        self._version = 0
        self._stopping = False
        self._threads: list[threading.Thread] = []
        # Per endpoint, each application_unknown row's next question: (when, the wait after).
        # Each endpoint's map is touched only by that endpoint's sender.
        self._questions: dict[Endpoint, dict[str, tuple[float, float]]] = {}

    # --- configuration --------------------------------------------------------------------

    def register(self, command: CommandName, route: CommandRoute | RoutedByRequest) -> None:
        """Offer *command* through *route*; before :meth:`start` (each phase registers the
        kinds it offers, and a unit test a test-only route for one of the names). A
        :class:`RoutedByRequest` names one or more endpoints, each an :class:`Endpoint`."""
        if self._threads:
            raise RuntimeError("register command routes before the ledger starts")
        if command in self._routes:
            raise ValueError(f"the command {command} is registered already")
        if isinstance(route, RoutedByRequest) and (
            not route.endpoints
            or not all(isinstance(endpoint, Endpoint) for endpoint in route.endpoints)
        ):
            raise ValueError(f"the route of {command} names no endpoint, or one not an Endpoint")
        self._routes[command] = route

    def offered(self) -> tuple[CommandName, ...]:
        """The command kinds offered, in registration order (hello's capabilities)."""
        return tuple(self._routes)

    def add_listener(self, callback: Callable[[tuple[str, ...]], None]) -> None:
        """Call *callback* with the request ids of every committed change (the channel
        hub)."""
        self._listeners.append(callback)

    # --- lifecycle ------------------------------------------------------------------------

    def settle_at_start(self) -> int:
        """Settle what a restart leaves: a ``queued`` row is denied (``window_passed``), and a
        committed one past the bound becomes ``application_unknown``. Before the monitor
        serves; returns the number of rows changed."""
        now = self._clock()
        changed: list[str] = []
        unknown = 0
        with self._store.transaction():
            for row in self._store.monitor_commands_in((CommandState.QUEUED.value,)):
                if self._advance(row, CommandState.DENIED, WINDOW_PASSED, now):
                    changed.append(row.request_id)
            for row in self._store.monitor_commands_in((CommandState.COMMITTED.value,)):
                if self._past_bound(row, now) and self._advance(
                    row, CommandState.APPLICATION_UNKNOWN, None, now
                ):
                    changed.append(row.request_id)
                    unknown += 1
            if changed:
                self._store.after_commit(functools.partial(self._changed, tuple(changed)))
        if unknown:
            LOG.warning(
                "%d monitor command(s) committed before the restart had no answer within %g s; "
                "each stays application_unknown until its endpoint's record answers",
                unknown,
                self._unknown_after,
            )
        return len(changed)

    def start(self) -> None:
        """Start one sender thread per endpoint a registered route names."""
        if self._threads:
            raise RuntimeError("the ledger has started already")
        endpoints: set[Endpoint] = set()
        for route in self._routes.values():
            endpoints |= _endpoints(route)
        for endpoint in sorted(endpoints):
            thread = threading.Thread(
                target=self._send_loop,
                args=(endpoint,),
                name=f"orbital-host-commands-{endpoint.value}",
                daemon=True,
            )
            self._threads.append(thread)
        for thread in self._threads:
            thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the senders; a row they leave unsettled is sent or asked about again after
        the next start."""
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
        for thread in self._threads:
            thread.join(timeout)

    # --- the requests ---------------------------------------------------------------------

    def submit(self, request: CommandRequest) -> tuple[CommandOutcome, bool]:
        """Record *request*, or find its copy: the outcome, and whether this request created
        the row (``202``) or found it (``200``). Raises :class:`CommandRefusedError` for a
        refusal that records nothing, and ``StorageUnavailableError`` when the store fails,
        in which case nothing was recorded. Called outside any store transaction, so a record
        a link refuses rolls back whole before the request is recorded denied."""
        route = self._routes.get(request.command)
        if route is None:
            raise CommandRefusedError(
                400,
                ErrorCode.INVALID_REQUEST,
                f"The command {request.command} is not offered by this host.",
                reason="command_not_offered",
            )
        try:
            digest, size = payload_digest(request)
        except CommandEncodingError as exc:
            raise CommandRefusedError(400, ErrorCode.INVALID_REQUEST, str(exc)) from None
        now = self._clock()
        row: MonitorCommandRow | None = None
        try:
            with self._store.transaction():
                found = self._store.monitor_command(request.request_id)
                if found is not None:
                    return self._copy(found, digest), False
                row = MonitorCommandRow(
                    request_id=request.request_id,
                    action=request.command.value,
                    payload_digest=digest,
                    endpoint=_endpoint_for(route, request).value,
                    state=CommandState.QUEUED.value,
                    reason=None,
                    task_id=request.task_id,
                    transition_id=None,
                    recorded_at=now,
                    committed_at=None,
                    updated_at=now,
                    document={
                        "fence": None if request.fence is None else request.fence.to_dict(),
                        "parameters": dict(route.kept(request)),
                        "payload_bytes": size,
                        "link_command_ids": [],
                        "answer": None,
                        "history": [_entry(CommandState.QUEUED, now, None)],
                    },
                    final_seq=None,
                )
                self._store.insert_monitor_command(row)
                verdict = route.check(request)
                if isinstance(verdict, Hold):
                    self._hold(row, verdict)
                elif verdict is not None:
                    if not isinstance(verdict, str) or _REASON.fullmatch(verdict) is None:
                        raise RuntimeError("a command route denies with a snake_case reason")
                    self._advance(row, CommandState.DENIED, verdict, now)
                else:
                    record = route.record(request, now)
                    _check_command_ids(request.request_id, tuple(record.command_ids))
                    self._advance(
                        row,
                        CommandState.COMMITTED,
                        None,
                        now,
                        link_command_ids=list(record.command_ids),
                        transition_id=record.transition_id,
                    )
                # The answer is built here, before the commit: a failed read after the commit
                # would fail a POST whose command is committed and may be sent.
                outcome = self._stored_outcome(request.request_id)
                self._store.after_commit(functools.partial(self._changed, (request.request_id,)))
            return outcome, True
        except RecordRefusedError as refused:
            if row is None:  # raised before the row was built: no link refused a record
                raise
            return self._record_refused(row, refused.reason)

    def _copy(self, found: MonitorCommandRow, digest: str) -> CommandOutcome:
        """The answer to a request whose id names *found*: its outcome when the digests agree (a
        copy acts on nothing), else ``409 request_id_conflict``."""
        if found.payload_digest != digest:
            raise CommandRefusedError(
                409,
                ErrorCode.REQUEST_ID_CONFLICT,
                f"The request id {found.request_id} names another command.",
            )
        return self._outcome(found)

    def _hold(self, row: MonitorCommandRow, hold: Hold) -> None:
        """Keep *row* ``queued`` under *hold*, in the caller's transaction: its document gains
        ``hold``, with its end (``until``: when the host recorded the row, plus the hold's
        seconds) and its reason; its state and its history stay as they are."""
        until = format_time(row.recorded_at + timedelta(seconds=hold.seconds))
        document = {**row.document, "hold": {"until": until, "reason": hold.reason}}
        self._store.advance_monitor_command(
            row.request_id,
            (CommandState.QUEUED.value,),
            state=CommandState.QUEUED.value,
            reason=None,
            at=row.recorded_at,
            document=document,
        )

    def _record_refused(self, row: MonitorCommandRow, reason: str) -> tuple[CommandOutcome, bool]:
        """Record *row*, whose commitment transaction rolled back as a link refused its record,
        ``denied`` with *reason*, at the endpoint and the time that transaction used. A row
        recorded under its request id meanwhile answers it, as it answers any copy."""
        with self._store.transaction():
            found = self._store.monitor_command(row.request_id)
            if found is not None:
                return self._copy(found, row.payload_digest), False
            self._store.insert_monitor_command(row)
            self._advance(row, CommandState.DENIED, reason, row.recorded_at)
            outcome = self._stored_outcome(row.request_id)
            self._store.after_commit(functools.partial(self._changed, (row.request_id,)))
        return outcome, True

    def _stored_outcome(self, request_id: str) -> CommandOutcome:
        """The outcome of the row kept under *request_id*, read in the caller's transaction."""
        stored = self._store.monitor_command(request_id)
        if stored is None:
            raise StorageUnavailableError(f"monitor command {request_id} was not kept")
        return self._outcome(stored)

    def outcome(self, request_id: str) -> CommandOutcome | None:
        """The command recorded under *request_id*; ``None`` when this host has no record of
        it, which never means that nothing was applied (a restored store)."""
        row = self._store.monitor_command(request_id)
        return None if row is None else self._outcome(row)

    def snapshot_commands(self) -> tuple[CommandOutcome, ...]:
        """Every command not final, in the order recorded (a committed one's commitment order; a
        held one is ``queued``), then the :data:`RECENT_FINAL_COMMANDS` most recently final
        ones, in the order they became final."""
        with self._store.reading():
            open_rows = self._store.monitor_commands_in(NON_FINAL_STATES)
            final_rows = self._store.recent_final_monitor_commands(RECENT_FINAL_COMMANDS)
        return tuple(self._outcome(row) for row in (*open_rows, *reversed(final_rows)))

    def _outcome(self, row: MonitorCommandRow) -> CommandOutcome:
        route = self._routes.get(CommandName(row.action))
        return outcome_of(row, None if route is None else route.parts(row))

    # --- sending --------------------------------------------------------------------------

    def _send_loop(self, endpoint: Endpoint) -> None:
        while True:
            with self._condition:
                if self._stopping:
                    return
                seen = self._version
            try:
                delay = self._send_pass(endpoint)
            except StorageUnavailableError as exc:
                LOG.warning("the %s command sender cannot read the store: %s", endpoint, exc)
                delay = self._retry
            except Exception:  # a sender must outlive one failed pass
                LOG.exception("a pass of the %s command sender failed", endpoint)
                delay = self._retry
            with self._condition:
                if self._stopping:
                    return
                if self._version == seen:
                    self._condition.wait(delay)

    def _send_pass(self, endpoint: Endpoint) -> float | None:
        """One pass over *endpoint*'s rows that are not final, in the order recorded: the
        seconds until the next send, question or end of a hold is due, or ``None`` to wait for
        a change. A held ``queued`` row is denied ``window_passed`` once its hold has ended; it
        holds nothing back. A committed row is sent (again); one without an answer holds back
        the committed rows after it until it is answered, or past the bound and
        ``application_unknown``. An ``application_unknown`` row is only asked about, when its
        question is due; it holds nothing back."""
        rows = self._store.monitor_commands_in(NON_FINAL_STATES, endpoint=endpoint.value)
        questions = self._questions.setdefault(endpoint, {})
        for request_id in set(questions) - {row.request_id for row in rows}:
            del questions[request_id]
        due: float | None = None
        holding = False
        for row in rows:
            if row.state == CommandState.QUEUED.value:
                hold = row.document.get("hold")
                if hold is not None:  # a submit leaves no other queued row
                    now = self._clock()
                    until = parse_time(hold["until"], "a hold's end")
                    if now < until:
                        due = _sooner(due, (until - now).total_seconds())
                    else:
                        self._end_hold(row, now)
                continue
            route = self._routes.get(CommandName(row.action))
            if route is None:
                continue
            if row.state == CommandState.COMMITTED.value:
                if holding:
                    continue
                answer = self._answer(route.send, row, "send")
                now = self._clock()
                if answer is not None:
                    self._settle(row, answer, now)
                elif not self._past_bound(row, now):
                    holding = True
                    due = _sooner(due, self._retry)
                elif self._become_unknown(row, now):
                    questions[row.request_id] = (self._monotonic() + self._retry, self._retry)
                    due = _sooner(due, self._retry)
                continue
            mono = self._monotonic()
            next_at, wait = questions.get(row.request_id, (mono, self._retry))
            if mono < next_at:
                due = _sooner(due, next_at - mono)
                continue
            answer = self._answer(route.query, row, "ask about")
            if answer is not None:
                questions.pop(row.request_id, None)
                self._settle(row, answer, self._clock())
                continue
            questions[row.request_id] = (mono + wait, min(wait * 2, self._query_max))
            due = _sooner(due, wait)
        return due

    def _answer(
        self,
        call: Callable[[MonitorCommandRow], RouteAnswer | None],
        row: MonitorCommandRow,
        verb: str,
    ) -> RouteAnswer | None:
        """*call*'s answer about *row*. A route that raises has given no answer, so the row's
        bound and its wait still apply and the pass goes on to the next rows; a store that
        cannot be read ends the pass."""
        try:
            return call(row)
        except StorageUnavailableError:
            raise
        except Exception:  # a route's failure is no answer, never a stalled endpoint
            LOG.exception(
                "the %s command sender failed to %s monitor command %s",
                row.endpoint,
                verb,
                row.request_id,
            )
            return None

    def _settle(self, row: MonitorCommandRow, answer: RouteAnswer, now: datetime) -> None:
        state = CommandState.APPLIED if answer.applied else CommandState.NOT_APPLIED
        with self._store.transaction():
            moved = self._advance(row, state, answer.reason, now, answer=answer.result)
            if moved:
                self._store.after_commit(functools.partial(self._changed, (row.request_id,)))
        if moved and row.state == CommandState.APPLICATION_UNKNOWN.value:
            LOG.info(
                "monitor command %s, unknown until now, is %s by its %s's record",
                row.request_id,
                state.value,
                row.endpoint,
            )

    def _become_unknown(self, row: MonitorCommandRow, now: datetime) -> bool:
        with self._store.transaction():
            moved = self._advance(row, CommandState.APPLICATION_UNKNOWN, None, now)
            if moved:
                self._store.after_commit(functools.partial(self._changed, (row.request_id,)))
        if moved:
            LOG.warning(
                "monitor command %s (%s) had no answer from the %s within %g s; it stays "
                "application_unknown until the %s's record answers",
                row.request_id,
                row.action,
                row.endpoint,
                self._unknown_after,
                row.endpoint,
            )
        return moved

    def _end_hold(self, row: MonitorCommandRow, now: datetime) -> None:
        """Deny the held *row* ``window_passed``: its hold has ended, so it is never applied."""
        with self._store.transaction():
            moved = self._advance(row, CommandState.DENIED, WINDOW_PASSED, now)
            if moved:
                self._store.after_commit(functools.partial(self._changed, (row.request_id,)))
        if moved:
            LOG.warning(
                "monitor command %s (%s) was held (%s) until its window passed; it is denied "
                "and never applied",
                row.request_id,
                row.action,
                row.document["hold"]["reason"],
            )

    # --- rows -----------------------------------------------------------------------------

    def _advance(
        self,
        row: MonitorCommandRow,
        state: CommandState,
        reason: str | None,
        at: datetime,
        *,
        link_command_ids: list[str] | None = None,
        transition_id: str | None = None,
        answer: Mapping[str, Any] | None = None,
    ) -> bool:
        """Move *row* to *state* (in the caller's transaction) if it is still in the state it
        was read in, and say whether it moved."""
        current = self._store.monitor_command(row.request_id)
        if current is None or current.state != row.state:
            return False
        document = dict(current.document)
        document["history"] = [*document["history"], _entry(state, at, reason)]
        if link_command_ids is not None:
            document["link_command_ids"] = link_command_ids
        if answer is not None:
            document["answer"] = dict(answer)
        return self._store.advance_monitor_command(
            row.request_id,
            (row.state,),
            state=state.value,
            reason=reason,
            at=at,
            document=document,
            committed_at=at if state is CommandState.COMMITTED else None,
            transition_id=transition_id,
        )

    def _past_bound(self, row: MonitorCommandRow, now: datetime) -> bool:
        committed = row.committed_at or row.recorded_at
        return (now - committed).total_seconds() >= self._unknown_after

    def _changed(self, request_ids: tuple[str, ...]) -> None:
        with self._condition:
            self._version += 1
            self._condition.notify_all()
        for callback in list(self._listeners):
            try:
                callback(request_ids)
            except Exception:  # the change has committed; a listener cannot undo it
                LOG.exception("a command ledger listener failed")


def _check_command_ids(request_id: str, ids: tuple[str, ...]) -> None:
    """A request's link commands take its request id, then, for a second one, the id derived
    from it (plan R3 section 6.10)."""
    second = str(uuid.uuid5(uuid.UUID(request_id), SECOND_COMMAND))
    if ids not in ((request_id,), (request_id, second)):
        raise RuntimeError(
            "a command's link commands take its request id, then uuid5(request_id, 'executor')"
        )


def _endpoints(route: CommandRoute | RoutedByRequest) -> frozenset[Endpoint]:
    """Every endpoint *route* names."""
    if isinstance(route, RoutedByRequest):
        return frozenset(route.endpoints)
    return frozenset({route.endpoint})


def _endpoint_for(route: CommandRoute | RoutedByRequest, request: CommandRequest) -> Endpoint:
    """Where *request* is applied: its route's one endpoint, or the one a request-routed route
    names for it, which must be among the route's endpoints."""
    if not isinstance(route, RoutedByRequest):
        return route.endpoint
    endpoint = route.endpoint_for(request)
    if not isinstance(endpoint, Endpoint) or endpoint not in route.endpoints:
        raise RuntimeError(
            f"the route of {request.command} named {endpoint!r}, not one of its endpoints"
        )
    return endpoint


def _sooner(due: float | None, seconds: float) -> float:
    return seconds if due is None else min(due, seconds)


def _entry(state: CommandState, at: datetime, reason: str | None) -> dict[str, Any]:
    return {"state": state.value, "at": format_time(at), "reason": reason}
