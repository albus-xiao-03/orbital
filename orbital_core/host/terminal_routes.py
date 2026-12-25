"""The monitor's terminal commands and the engagement's execution mode (plan R3 sections 6.1,
6.2, 6.6 and 6.10, D9 and D11): the routes by which the command ledger checks, records, sends
and asks about ``terminal.input``, ``terminal.resize``, ``terminal.restart`` and
``engagement.set_mode``.

**Where a command is applied.** Your input and a resize go to the component that runs the
terminal: the relay when its terminals (the TUI's current launch and the one before it) hold
the terminal id, else the launcher, which runs Claude's. A restart goes to the launcher. A mode
change goes to the launcher when it starts or ends Claude's process, else to the host itself.
Each submit reads the launcher's and the relay's terminals once (when the ledger asks where the
request is applied; a restart, when it is checked) and checks and records the request against
that one view, so a view replaced in between can never put one terminal's input on the other
component's sender.

**Checks**, before commitment, so a denial records nothing at a link:

- Claude's terminal: the fence must be the terminal's exactly (``stale_fence``, or
  ``target_ended`` for a fence that names the terminal and its process once its run is over),
  the fenced writer generation must be held by you (``stale_fence``), and input naming a task
  must find that task's turn live on the terminal (``stale_turn``). The Codex terminal takes no
  fence (``stale_fence``) and no task (``stale_turn``).
- More than :data:`MAX_INPUT_BYTES` of input is ``input_too_large``; a window beyond the screen
  model's bound is ``window_too_large``.
- While the endpoint's link is down or has had no hello, input and a resize are held (R3
  section 6.10): never committed, and denied ``window_passed`` once
  :data:`INPUT_WINDOW_SECONDS` have passed since the host recorded them, even if the link came
  back meanwhile.
- A restart and a mode change check their own fence against the open engagement, its selection
  and the launcher's terminals (``stale_fence``; a restart in headless mode too, since it is
  offered only in interactive mode), then an open transition or hold of the engagement
  (``transition_pending``), then a task the host dispatched and has not settled or a live turn
  of the live terminal (``slot_busy``). A start also needs the selected session ``available``
  (``session_unavailable``) and the launcher's and the executor's links up with a hello
  (``launcher_unreachable``, ``executor_unreachable``); an end needs the launcher's link.

**Records**, in the ledger's commitment transaction. Input and a resize for Claude's terminal
are recorded at the launcher's link under the request id (the link keeps the input's digest and
size, never its bytes). For the Codex terminal nothing is recorded at a link: the relay records
the command itself when it receives it, and refuses one recorded by the host more than 10 s
before. A start records the executor's ``open_process`` under ``uuid5(request_id, "executor")``
(the process's dispatch, with its tokens' digests) and then the launcher's ``terminal_start``,
or ``set_mode`` with the start, under the request id; an end records the launcher's
``set_mode`` (headless). A mode change sets the engagement's mode in every case (D9): a start
the launcher refuses leaves it interactive with no process, which nothing starts again but you,
with ``terminal.restart`` (D11).

**Sends.** The commands a record built (with your input's bytes and a start's tokens) stay in
this process's memory only, until a final answer or, once older than :data:`BUILT_SECONDS`, the
next record. A request with none in memory, after the host restarted, is only asked about: its
bytes and tokens are never sent again. A start sends the executor's command first, so the
process's tokens are known before the process exists; a refusal there ends the request
``not_applied`` with the executor's reason, and the launcher's command is never sent.

**A start's session** is the selection's and is never fresh: a session is selected only once it
has run a turn, so it has history to resume.
"""

from __future__ import annotations

import abc
import dataclasses
import logging
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, ClassVar, Final, TypeVar

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.executor_command import (
    ExecutorCommand,
    ExecutorCommandKind,
    OpenProcess,
)
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    LauncherCommand,
    LauncherCommandKind,
    ReceiptState,
)
from orbital_core.bridges.models.session_state import SessionState
from orbital_core.bridges.models.utils import format_time, new_id
from orbital_core.bridges.utils import encode_base64
from orbital_core.host.authority_store import AuthorityStore, MonitorCommandRow, SelectionRow
from orbital_core.host.codex_link import (
    TERMINAL_INPUT_ACTION,
    TERMINAL_RESIZE_ACTION,
    CodexLink,
    RelayCommand,
    RelayTerminals,
    read_relay_command,
)
from orbital_core.host.command_ledger import (
    SECOND_COMMAND,
    CommandRoute,
    Hold,
    RecordRefusedError,
    RouteAnswer,
    RoutedByRequest,
    RouteRecord,
)
from orbital_core.host.executor_link import ExecutorLink
from orbital_core.host.launcher_link import (
    CheckedLink,
    LauncherLink,
    LauncherTerminal,
    LauncherTerminals,
)
from orbital_core.host.messages.command_outcome import (
    CommandState,
    DeliveryCounts,
    Endpoint,
    RelayCommandState,
    RelayOutcome,
)
from orbital_core.host.messages.command_request import (
    CommandName,
    CommandRequest,
    Fence,
    SetModeArgs,
    TerminalInputArgs,
    TerminalResizeArgs,
    TerminalRestartArgs,
)
from orbital_core.host.turn_evidence import LIVE, TurnKind
from orbital_core.host.utils import LinkError, LinkRefusedError, token_digest
from orbital_core.terminals.screen_model import WINDOW_TOO_LARGE, window_fits
from orbital_core.terminals.terminal_fence import STALE_FENCE, TerminalFence
from orbital_core.terminals.utils import DEFAULT_COLUMNS, DEFAULT_ROWS
from orbital_core.terminals.writer_state import WriterOwner

LOG = logging.getLogger(__name__)

MAX_INPUT_BYTES: Final = 256 * 1024
"""The most bytes one input carries (R3 section 6.6), as the input arbiter bounds a batch."""
INPUT_WINDOW_SECONDS: Final = 10.0
"""How long input or a resize recorded while its endpoint's link is down is held before it is
denied ``window_passed`` (R3 section 6.10)."""
BUILT_SECONDS: Final = 60.0
"""How long a route keeps the commands it built for a request without a final answer: by then
the ledger has made the request ``application_unknown`` and only asks about it."""
LIVE_TURNS_READ: Final = 100
"""How many of a terminal's most recent turns are read for its live ones."""
TOKEN_BYTES: Final = 32
"""The random bytes of a start's exec token and of its control token (43 URL-safe characters
each)."""

STALE_TURN: Final = "stale_turn"
"""The reason input naming a task is refused with when that task's turn is not live on the
terminal (R3 section 6.6)."""
INPUT_TOO_LARGE: Final = "input_too_large"
"""The reason input of more than :data:`MAX_INPUT_BYTES` is refused with."""
SLOT_BUSY: Final = "slot_busy"
"""The reason a start or an end is refused with while a turn or a dispatched task holds the
slot (R3 section 5.4)."""

_WRITE_ENDPOINTS: Final = frozenset({Endpoint.LAUNCHER, Endpoint.RELAY})
_MODE_ENDPOINTS: Final = frozenset({Endpoint.LAUNCHER, Endpoint.HOST})
_RESTART_KINDS: Final = frozenset({LauncherCommandKind.TERMINAL_START.value})
_MODE_KINDS: Final = frozenset({LauncherCommandKind.SET_MODE.value})
_LIVE_TURNS: Final = frozenset(state.value for state in LIVE)
_REFUSED_RECEIPTS: Final = frozenset({ReceiptState.NOT_APPLIED, ReceiptState.REFUSED})
_REFUSED_ROWS: Final = frozenset({CommandState.DENIED.value, CommandState.NOT_APPLIED.value})
_DEFINITE_REFUSALS: Final = {
    400: ErrorCode.INVALID_REQUEST.value,
    409: ErrorCode.REQUEST_ID_CONFLICT.value,
}
_REASON: Final = re.compile(r"[a-z][a-z0-9_]*")

_T = TypeVar("_T")


class _Plan(Enum):
    """What a mode change does at its endpoint."""

    START = "start"
    """The launcher starts the selected session's process."""
    END = "end"
    """The launcher ends the live process."""
    HOST = "host"
    """Nothing starts or ends: the host sets the mode."""


@dataclass(frozen=True, slots=True)
class _View:
    """The launcher's and the relay's terminals as one submit reads them, and a mode change's
    plan once found."""

    request_id: str
    launcher: LauncherTerminals | None
    relay: RelayTerminals | None
    plan: _Plan | None = None

    @property
    def live(self) -> LauncherTerminal | None:
        """The launcher's live terminal, if any."""
        return None if self.launcher is None else self.launcher.live


@dataclass(frozen=True, slots=True)
class _RelayInput:
    """Input for the Codex terminal, as the relay is sent it."""

    terminal_id: str
    data: bytes = field(repr=False)
    recorded_at: datetime
    pending_version: int | None

    def post(self, codex: CodexLink, request_id: str) -> RelayCommand:
        return codex.terminal_input(
            self.terminal_id,
            request_id=request_id,
            data=self.data,
            recorded_at=self.recorded_at,
            pending_version=self.pending_version,
        )


@dataclass(frozen=True, slots=True)
class _RelayResize:
    """A resize of the Codex terminal, as the relay is sent it."""

    terminal_id: str
    rows: int
    cols: int
    recorded_at: datetime

    def post(self, codex: CodexLink, request_id: str) -> RelayCommand:
        return codex.terminal_resize(
            self.terminal_id,
            request_id=request_id,
            rows=self.rows,
            cols=self.cols,
            recorded_at=self.recorded_at,
        )


@dataclass(frozen=True, slots=True)
class _Built:
    """The commands one request's record built, kept in memory only, with when (on the
    monotonic clock)."""

    at: float
    launcher: LauncherCommand | None = field(default=None, repr=False)
    executor: ExecutorCommand | None = None
    relay: _RelayInput | _RelayResize | None = None


class _Context:
    """What the four routes share: the store, the links, the terminals' views, the view of the
    submit in progress and the commands built for requests not yet answered. Submits are
    serialized by the store's transaction; the lock guards the view and the built commands
    against the endpoints' senders, and is never held over a link's exchange or a store
    transaction."""

    def __init__(
        self,
        store: AuthorityStore,
        launcher: LauncherLink,
        codex: CodexLink,
        executor: ExecutorLink,
        launcher_terminals: Callable[[], LauncherTerminals | None],
        relay_terminals: Callable[[], RelayTerminals | None],
        monotonic: Callable[[], float],
    ) -> None:
        self.store = store
        self.launcher = launcher
        self.codex = codex
        self.executor = executor
        self.monotonic = monotonic
        self._launcher_terminals = launcher_terminals
        self._relay_terminals = relay_terminals
        self._lock = threading.Lock()
        self._view: _View | None = None
        self._built: dict[str, _Built] = {}

    # --- the view of one submit -----------------------------------------------------------

    def view(self, request_id: str, *, fresh: bool) -> _View:
        """The view of the submit of *request_id*: read now when *fresh* (the submit's first
        call) or when the view held is another request's, else the one held."""
        if not fresh:
            with self._lock:
                held = self._view
            if held is not None and held.request_id == request_id:
                return held
        view = _View(request_id, self._launcher_terminals(), self._relay_terminals())
        with self._lock:
            self._view = view
        return view

    def planned(self, request_id: str, args: SetModeArgs, *, fresh: bool) -> tuple[_View, _Plan]:
        """The view of a mode change's submit and its plan, found from that view and the
        store at the first call of the submit and kept with the view."""
        view = self.view(request_id, fresh=fresh)
        if view.plan is not None:
            return view, view.plan
        plan = self._plan(view, args)
        planned = dataclasses.replace(view, plan=plan)
        with self._lock:
            if self._view is view:
                self._view = planned
        return planned, plan

    def _plan(self, view: _View, args: SetModeArgs) -> _Plan:
        """Headless while a terminal is live ends it; interactive from headless with a session
        selected and no terminal live starts one; anything else (no session, the same mode
        again, nothing to end, a live terminal kept) only sets the mode. A request for another
        engagement than the open one is denied, so its plan is only a label."""
        engagement = self.store.open_engagement()
        if engagement is None or engagement.engagement_id != args.engagement_id:
            return _Plan.HOST
        if args.mode is ExecutionMode.HEADLESS:
            return _Plan.END if view.live is not None else _Plan.HOST
        if (
            self.store.execution_mode(args.engagement_id) is ExecutionMode.HEADLESS
            and self.store.current_selection(args.engagement_id) is not None
            and view.live is None
        ):
            return _Plan.START
        return _Plan.HOST

    # --- built commands -------------------------------------------------------------------

    def keep(self, request_id: str, built: _Built) -> None:
        """Keep *built* for *request_id*, after dropping what is older than
        :data:`BUILT_SECONDS`."""
        with self._lock:
            self._purge(built.at)
            self._built[request_id] = built

    def purge(self) -> None:
        """Drop the commands built more than :data:`BUILT_SECONDS` ago."""
        now = self.monotonic()
        with self._lock:
            self._purge(now)

    def _purge(self, now: float) -> None:
        for request_id in [
            key for key, kept in self._built.items() if now - kept.at > BUILT_SECONDS
        ]:
            del self._built[request_id]

    def built(self, request_id: str) -> _Built | None:
        """The commands built for *request_id*, if still in memory."""
        with self._lock:
            return self._built.get(request_id)

    def settled(self, request_id: str, answer: RouteAnswer | None) -> RouteAnswer | None:
        """Pass *answer* on, dropping the request's built commands once it is final."""
        if answer is not None:
            with self._lock:
                self._built.pop(request_id, None)
        return answer

    # --- checks ---------------------------------------------------------------------------

    def live_turns(self, terminal_id: str) -> list[Any]:
        """The live turns among the terminal's :data:`LIVE_TURNS_READ` most recent."""
        return [
            turn
            for turn in self.store.turns_of_terminal(terminal_id, LIVE_TURNS_READ)
            if turn.state in _LIVE_TURNS
        ]

    def claude_problem(self, view: _View, request: CommandRequest, terminal_id: str) -> str | None:
        """Why input or a resize for Claude's terminal *terminal_id* is refused, from *view*:
        its fence against the terminal's, the writer, and the task's turn."""
        if request.fence is None:
            return STALE_FENCE
        held = None if view.launcher is None else view.launcher.terminal(terminal_id)
        current = None if held is None else held.fence()
        if held is None or current is None:
            return STALE_FENCE
        fence = _terminal_fence(request.fence)
        problem = fence.check(current, ended=held.over)
        if problem is not None:
            return problem
        if not held.writer.holds(WriterOwner.HUMAN, fence.writer_generation):
            return STALE_FENCE
        if request.task_id is not None and not any(
            turn.kind == TurnKind.TASK.value and turn.task_id == request.task_id
            for turn in self.live_turns(terminal_id)
        ):
            return STALE_TURN
        return None

    def quiet_problem(self, engagement_id: str, view: _View) -> str | None:
        """Why a start, an end or a mode change waits: an open transition or hold of the
        engagement (or of none), then a task dispatched and not settled or a live turn of the
        live terminal."""
        if self.store.open_transition(engagement_id) is not None or any(
            hold.engagement_id is None or hold.engagement_id == engagement_id
            for hold in self.store.open_holds()
        ):
            return ErrorCode.TRANSITION_PENDING.value
        if self.store.dispatched_tasks():
            return SLOT_BUSY
        live = view.live
        if live is not None and self.live_turns(live.terminal_id):
            return SLOT_BUSY
        return None

    def start_problem(self, selection: SelectionRow) -> str | None:
        """Why a start of the selected session's process is refused: the session not
        available, or a link down."""
        session = self.store.session(selection.session_id)
        if session is None or session.state is not SessionState.AVAILABLE:
            return ErrorCode.SESSION_UNAVAILABLE.value
        if _unreachable(self.launcher):
            return ErrorCode.LAUNCHER_UNREACHABLE.value
        if _unreachable(self.executor):
            return ErrorCode.EXECUTOR_UNREACHABLE.value
        return None

    # --- starts ---------------------------------------------------------------------------

    def record_start(
        self,
        request_id: str,
        kind: LauncherCommandKind,
        payload: Callable[[dict[str, Any]], dict[str, Any]],
        view: _View,
        engagement_id: str,
        selection: SelectionRow,
    ) -> RouteRecord:
        """Record a start of the selected session's process: the executor's ``open_process``
        under the request's second id, then the launcher's *kind*, whose payload is *payload*
        applied to the start."""
        dispatch_id = new_id()
        exec_token, control_token = _tokens()
        rows, cols = _window(view)
        start = {
            "claude_session_id": selection.session_id,
            "fresh": False,
            "selection_revision": selection.revision,
            "engagement_id": engagement_id,
            "exec_dispatch_id": dispatch_id,
            "exec_token": exec_token,
            "control_token": control_token,
            "rows": rows,
            "cols": cols,
        }
        process = OpenProcess(
            dispatch_id=dispatch_id,
            session_id=selection.session_id,
            exec_token_sha256=token_digest(exec_token),
            control_token_sha256=token_digest(control_token),
        )
        second = _second_id(request_id)
        try:
            opened = self.executor.record(
                ExecutorCommandKind.OPEN_PROCESS, process.to_dict(), command_id=second
            )
        except LinkError as exc:
            raise RecordRefusedError(ErrorCode.EXECUTOR_UNREACHABLE.value) from exc
        try:
            started = self.launcher.record(kind, payload(start), command_id=request_id)
        except LinkError as exc:
            raise RecordRefusedError(ErrorCode.LAUNCHER_UNREACHABLE.value) from exc
        self.keep(request_id, _Built(self.monotonic(), launcher=started, executor=opened))
        return RouteRecord((request_id, second))

    def send_start(self, row: MonitorCommandRow, kinds: frozenset[str]) -> RouteAnswer | None:
        """Send a start: the executor's command, then, once it applied, the launcher's, whose
        receipt (of one of *kinds*) is the answer. The executor's refusal is the answer, and the
        launcher's command is then never sent."""
        built = self.built(row.request_id)
        opened = None if built is None else built.executor
        started = None if built is None else built.launcher
        if opened is None or started is None:
            return self.query_start(row, kinds)
        receipt = self.executor.resend(opened)
        if receipt is None:
            return None
        self.executor.process_answer(receipt, opened.payload)
        if receipt.state is not ReceiptState.APPLIED:
            return self.settled(row.request_id, _receipt_answer(receipt))
        receipt = self.launcher.resend(started)
        if receipt is None:
            return None
        return self.settled(row.request_id, _launcher_answer(receipt, kinds))

    def query_start(self, row: MonitorCommandRow, kinds: frozenset[str]) -> RouteAnswer | None:
        """Ask about a start: the executor's receipt first, whose refusal is the answer, then
        the launcher's (of one of *kinds*)."""
        ids = _link_ids(row)
        if len(ids) > 1:
            receipt = self.executor.command_status(ids[1])
            if receipt is not None and receipt.state is not ReceiptState.APPLIED:
                return _receipt_answer(receipt)
        receipt = self.launcher.command_status(row.request_id)
        return None if receipt is None else _launcher_answer(receipt, kinds)


class TerminalRoutes:
    """The routes of the terminal commands and of the mode change, sharing one view per submit
    and the commands built for requests not yet answered.

    *launcher_terminals* and *relay_terminals* give the launcher's and the relay's terminals as
    their followers last read them (``None`` before a first read: no terminal known there).
    *monotonic* times the built commands.
    """

    def __init__(
        self,
        store: AuthorityStore,
        launcher: LauncherLink,
        codex: CodexLink,
        executor: ExecutorLink,
        launcher_terminals: Callable[[], LauncherTerminals | None],
        relay_terminals: Callable[[], RelayTerminals | None],
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        context = _Context(
            store, launcher, codex, executor, launcher_terminals, relay_terminals, monotonic
        )
        self.input = TerminalInputRoute(context)
        self.resize = TerminalResizeRoute(context)
        self.restart = TerminalRestartRoute(context)
        self.set_mode = SetModeRoute(context)

    def routes(self) -> dict[CommandName, CommandRoute | RoutedByRequest]:
        """Each command kind's route, for the ledger's ``register``."""
        return {
            CommandName.TERMINAL_INPUT: self.input,
            CommandName.TERMINAL_RESIZE: self.resize,
            CommandName.TERMINAL_RESTART: self.restart,
            CommandName.ENGAGEMENT_SET_MODE: self.set_mode,
        }


class _WriteRoute(abc.ABC):
    """What input and a resize share (R3 sections 6.6 and 6.10): applied at the launcher for
    Claude's terminal and at the relay for the Codex terminal."""

    ACTION: ClassVar[str]
    KIND: ClassVar[LauncherCommandKind]

    def __init__(self, context: _Context) -> None:
        self._context = context

    @property
    def endpoints(self) -> frozenset[Endpoint]:
        """The launcher, which runs Claude's terminal, and the relay, which runs Codex's."""
        return _WRITE_ENDPOINTS

    def endpoint_for(self, request: CommandRequest) -> Endpoint:
        """The relay when its terminals hold the request's terminal, else the launcher, from
        the view this call reads for the submit."""
        view = self._context.view(request.request_id, fresh=True)
        return _write_endpoint(view, self._terminal_id(request))

    def check(self, request: CommandRequest) -> str | Hold | None:
        """The checks of the module's docstring, against the submit's view."""
        context = self._context
        view = context.view(request.request_id, fresh=False)
        terminal_id = self._terminal_id(request)
        if _write_endpoint(view, terminal_id) is Endpoint.RELAY:
            problem = _codex_problem(request) or self._size_problem(request)
            if problem is not None:
                return problem
            if _unreachable(context.codex):
                return Hold(INPUT_WINDOW_SECONDS, ErrorCode.RELAY_UNREACHABLE.value)
            return None
        problem = context.claude_problem(view, request, terminal_id) or self._size_problem(request)
        if problem is not None:
            return problem
        if _unreachable(context.launcher):
            return Hold(INPUT_WINDOW_SECONDS, ErrorCode.LAUNCHER_UNREACHABLE.value)
        return None

    def record(self, request: CommandRequest, at: datetime) -> RouteRecord:
        """At the launcher: its command under the request id, with the fence and *at*. At the
        relay: nothing, the body kept in memory."""
        context = self._context
        view = context.view(request.request_id, fresh=False)
        if _write_endpoint(view, self._terminal_id(request)) is Endpoint.RELAY:
            context.keep(
                request.request_id, _Built(context.monotonic(), relay=self._relay(request, at))
            )
            return RouteRecord((request.request_id,))
        if request.fence is None:
            raise RuntimeError("a command for Claude's terminal is recorded only with its fence")
        payload = {"fence": _terminal_fence(request.fence).to_dict(), **self._payload(request, at)}
        try:
            command = context.launcher.record(self.KIND, payload, command_id=request.request_id)
        except LinkError as exc:
            raise RecordRefusedError(ErrorCode.LAUNCHER_UNREACHABLE.value) from exc
        context.keep(request.request_id, _Built(context.monotonic(), launcher=command))
        return RouteRecord((request.request_id,))

    def send(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Send the command built for *row*; with none in memory, only ask about it."""
        context = self._context
        built = context.built(row.request_id)
        if row.endpoint == Endpoint.RELAY.value:
            write = None if built is None else built.relay
            if write is None:
                return self.query(row)
            return context.settled(row.request_id, self._post(write, row.request_id))
        command = None if built is None else built.launcher
        if command is None:
            return self.query(row)
        receipt = context.launcher.resend(command)
        if receipt is None:
            return None
        return context.settled(row.request_id, _launcher_answer(receipt, {self.KIND.value}))

    def query(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Ask the endpoint's record about *row*, by its request id."""
        context = self._context
        if row.endpoint == Endpoint.RELAY.value:
            record = context.codex.command(row.request_id)
            if record is None:
                return None
            if record.action != self.ACTION:
                return RouteAnswer(False, ErrorCode.REQUEST_ID_CONFLICT.value)
            return _relay_answer(record)
        receipt = context.launcher.command_status(row.request_id)
        return None if receipt is None else _launcher_answer(receipt, {self.KIND.value})

    def _post(self, write: _RelayInput | _RelayResize, request_id: str) -> RouteAnswer | None:
        """POST *write* to the relay. Its final record is the answer; a refusal of the request
        itself (a body it cannot take, or another command under the id) is ``not_applied``;
        anything else is no answer yet."""
        try:
            record = write.post(self._context.codex, request_id)
        except LinkRefusedError as refused:
            fallback = _DEFINITE_REFUSALS.get(refused.status)
            if fallback is None:
                return None
            code = refused.code
            reason = code if code is not None and _REASON.fullmatch(code) else fallback
            LOG.warning(
                "the relay refused %s %s (%s, %s); it is not applied",
                self.ACTION,
                request_id,
                refused.status,
                reason,
            )
            return RouteAnswer(False, reason)
        except LinkError:
            return None
        return _relay_answer(record)

    @abc.abstractmethod
    def _terminal_id(self, request: CommandRequest) -> str:
        """The terminal the request names."""

    @abc.abstractmethod
    def _size_problem(self, request: CommandRequest) -> str | None:
        """Why the request's size is refused, if it is."""

    @abc.abstractmethod
    def _payload(self, request: CommandRequest, at: datetime) -> dict[str, Any]:
        """The launcher command's payload beside its fence."""

    @abc.abstractmethod
    def _relay(self, request: CommandRequest, at: datetime) -> _RelayInput | _RelayResize:
        """The relay command's body, kept in memory."""


class TerminalInputRoute(_WriteRoute):
    """``terminal.input`` (R3 section 6.6): your bytes for a terminal, through its input
    arbiter. Its outcome counts the bytes refused (a denial, or the endpoint's refusal), the
    bytes the launcher delivered and discarded, and the relay's record."""

    ACTION = TERMINAL_INPUT_ACTION
    KIND = LauncherCommandKind.TERMINAL_INPUT

    def kept(self, request: CommandRequest) -> Mapping[str, Any]:
        """The terminal, the input's size and the pending version: never the bytes."""
        args = _args_of(request, TerminalInputArgs)
        return {
            "terminal_id": args.terminal_id,
            "data_bytes": len(args.data),
            "pending_version": args.pending_version,
        }

    def parts(self, row: MonitorCommandRow) -> Mapping[str, Any]:
        """``refused_bytes`` when denied or not applied; ``delivery`` from the launcher's
        answer; ``relay`` from the relay's record. A part whose facts the row does not hold in
        their form is absent."""
        found: dict[str, Any] = {}
        if row.state in _REFUSED_ROWS:
            size = _count(row.document.get("parameters"), "data_bytes")
            if size is not None:
                found["refused_bytes"] = size
        answer = row.document.get("answer")
        if row.endpoint == Endpoint.RELAY.value:
            relay = _relay_part(answer)
            if relay is not None:
                found["relay"] = relay
        else:
            delivery = _delivery_part(answer)
            if delivery is not None:
                found["delivery"] = delivery
        return found

    def _terminal_id(self, request: CommandRequest) -> str:
        return _args_of(request, TerminalInputArgs).terminal_id

    def _size_problem(self, request: CommandRequest) -> str | None:
        data = _args_of(request, TerminalInputArgs).data
        return INPUT_TOO_LARGE if len(data) > MAX_INPUT_BYTES else None

    def _payload(self, request: CommandRequest, at: datetime) -> dict[str, Any]:
        args = _args_of(request, TerminalInputArgs)
        return {"data": encode_base64(args.data), "recorded_at": format_time(at)}

    def _relay(self, request: CommandRequest, at: datetime) -> _RelayInput:
        args = _args_of(request, TerminalInputArgs)
        return _RelayInput(args.terminal_id, args.data, at, args.pending_version)


class TerminalResizeRoute(_WriteRoute):
    """``terminal.resize`` (R3 section 6.6): your window size for a terminal. Its outcome
    carries the relay's record."""

    ACTION = TERMINAL_RESIZE_ACTION
    KIND = LauncherCommandKind.TERMINAL_RESIZE

    def kept(self, request: CommandRequest) -> Mapping[str, Any]:
        """The terminal and the window."""
        return _args_of(request, TerminalResizeArgs).to_dict()

    def parts(self, row: MonitorCommandRow) -> Mapping[str, Any]:
        """``relay`` from the relay's record."""
        if row.endpoint != Endpoint.RELAY.value:
            return {}
        relay = _relay_part(row.document.get("answer"))
        return {} if relay is None else {"relay": relay}

    def _terminal_id(self, request: CommandRequest) -> str:
        return _args_of(request, TerminalResizeArgs).terminal_id

    def _size_problem(self, request: CommandRequest) -> str | None:
        args = _args_of(request, TerminalResizeArgs)
        return None if window_fits(args.rows, args.cols) else WINDOW_TOO_LARGE

    def _payload(self, request: CommandRequest, at: datetime) -> dict[str, Any]:
        args = _args_of(request, TerminalResizeArgs)
        return {"rows": args.rows, "cols": args.cols, "recorded_at": format_time(at)}

    def _relay(self, request: CommandRequest, at: datetime) -> _RelayResize:
        args = _args_of(request, TerminalResizeArgs)
        return _RelayResize(args.terminal_id, args.rows, args.cols, at)


class TerminalRestartRoute:
    """``terminal.restart`` (R3 D11): start the selected session's process again, replacing the
    live one. Offered only in interactive mode; its own arguments are its fence."""

    def __init__(self, context: _Context) -> None:
        self._context = context

    @property
    def endpoint(self) -> Endpoint:
        """The launcher."""
        return Endpoint.LAUNCHER

    def kept(self, request: CommandRequest) -> Mapping[str, Any]:
        """The arguments: the session, revision, terminal and generation you saw."""
        return _args_of(request, TerminalRestartArgs).to_dict()

    def check(self, request: CommandRequest) -> str | None:
        """The fence (the open engagement in interactive mode, its selection, the terminal you
        saw), then the slot and the transitions, then the start's needs. Reads the submit's
        view."""
        context = self._context
        args = _args_of(request, TerminalRestartArgs)
        view = context.view(request.request_id, fresh=True)
        found = self._target(args)
        if found is None:
            return STALE_FENCE
        engagement_id, selection = found
        return (
            _seen_problem(view.launcher, args.terminal_id, args.writer_generation)
            or context.quiet_problem(engagement_id, view)
            or context.start_problem(selection)
        )

    def record(self, request: CommandRequest, at: datetime) -> RouteRecord:
        """The executor's ``open_process``, then the launcher's ``terminal_start`` with the
        terminal you saw."""
        context = self._context
        context.purge()
        args = _args_of(request, TerminalRestartArgs)
        found = self._target(args)
        if found is None:
            raise RuntimeError("a restart is recorded only once its fence is checked")
        engagement_id, selection = found
        seen = _seen(args.terminal_id, args.writer_generation)
        return context.record_start(
            request.request_id,
            LauncherCommandKind.TERMINAL_START,
            lambda start: {"seen": seen, "start": start},
            context.view(request.request_id, fresh=False),
            engagement_id,
            selection,
        )

    def send(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Send the start (see the module)."""
        return self._context.send_start(row, _RESTART_KINDS)

    def query(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Ask about the start."""
        return self._context.query_start(row, _RESTART_KINDS)

    def parts(self, row: MonitorCommandRow) -> Mapping[str, Any]:
        """None."""
        return {}

    def _target(self, args: TerminalRestartArgs) -> tuple[str, SelectionRow] | None:
        """The open engagement and its selection, when the engagement is in interactive mode
        and its selection is the one *args* names; else ``None``."""
        store = self._context.store
        engagement = store.open_engagement()
        if engagement is None:
            return None
        engagement_id = engagement.engagement_id
        if store.execution_mode(engagement_id) is not ExecutionMode.INTERACTIVE:
            return None
        selection = store.current_selection(engagement_id)
        if selection is None or (selection.session_id, selection.revision) != (
            args.claude_session_id,
            args.selection_revision,
        ):
            return None
        return engagement_id, selection


class SetModeRoute:
    """``engagement.set_mode`` (R3 D9): the engagement's execution mode, with the start or the
    end of Claude's process it needs (see the module)."""

    def __init__(self, context: _Context) -> None:
        self._context = context

    @property
    def endpoints(self) -> frozenset[Endpoint]:
        """The launcher, which starts and ends the process, and the host."""
        return _MODE_ENDPOINTS

    def endpoint_for(self, request: CommandRequest) -> Endpoint:
        """The launcher for a start or an end, else the host, from the view and the plan this
        call reads for the submit."""
        args = _args_of(request, SetModeArgs)
        _, plan = self._context.planned(request.request_id, args, fresh=True)
        return Endpoint.HOST if plan is _Plan.HOST else Endpoint.LAUNCHER

    def kept(self, request: CommandRequest) -> Mapping[str, Any]:
        """The arguments: the engagement, the mode, and the session, revision, terminal and
        generation you saw."""
        return _args_of(request, SetModeArgs).to_dict()

    def check(self, request: CommandRequest) -> str | None:
        """The fence (the open engagement, its selection exactly, the terminal you saw), then
        the slot and the transitions, then a start's or an end's needs."""
        context = self._context
        args = _args_of(request, SetModeArgs)
        view, plan = context.planned(request.request_id, args, fresh=False)
        store = context.store
        engagement = store.open_engagement()
        if engagement is None or engagement.engagement_id != args.engagement_id:
            return STALE_FENCE
        selection = store.current_selection(args.engagement_id)
        expected = (None, None) if selection is None else (selection.session_id, selection.revision)
        if (args.claude_session_id, args.selection_revision) != expected:
            return STALE_FENCE
        problem = _seen_problem(
            view.launcher, args.terminal_id, args.writer_generation
        ) or context.quiet_problem(args.engagement_id, view)
        if problem is not None:
            return problem
        if plan is _Plan.START and selection is not None:
            return context.start_problem(selection)
        if plan is _Plan.END and _unreachable(context.launcher):
            return ErrorCode.LAUNCHER_UNREACHABLE.value
        return None

    def record(self, request: CommandRequest, at: datetime) -> RouteRecord:
        """A start (the executor's ``open_process``, then the launcher's ``set_mode`` with the
        start) or an end (the launcher's ``set_mode``, headless), then the mode, in every
        case."""
        context = self._context
        context.purge()
        args = _args_of(request, SetModeArgs)
        view, plan = context.planned(request.request_id, args, fresh=False)
        seen = _seen(args.terminal_id, args.writer_generation)
        recorded = RouteRecord((request.request_id,))
        if plan is _Plan.START:
            selection = context.store.current_selection(args.engagement_id)
            if selection is None:
                raise RuntimeError("a start is recorded only for a selected session")
            recorded = context.record_start(
                request.request_id,
                LauncherCommandKind.SET_MODE,
                lambda start: {
                    "mode": ExecutionMode.INTERACTIVE.value,
                    "seen": seen,
                    "start": start,
                },
                view,
                args.engagement_id,
                selection,
            )
        elif plan is _Plan.END:
            payload = {"mode": ExecutionMode.HEADLESS.value, "seen": seen}
            try:
                command = context.launcher.record(
                    LauncherCommandKind.SET_MODE, payload, command_id=request.request_id
                )
            except LinkError as exc:
                raise RecordRefusedError(ErrorCode.LAUNCHER_UNREACHABLE.value) from exc
            context.keep(request.request_id, _Built(context.monotonic(), launcher=command))
        context.store.set_execution_mode(args.engagement_id, args.mode, request.request_id, at)
        return recorded

    def send(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """The host's own answer (the mode is set at commitment), or the start's or the end's
        at the launcher."""
        context = self._context
        if row.endpoint == Endpoint.HOST.value:
            return _host_answer(row)
        if len(_link_ids(row)) > 1:
            return context.send_start(row, _MODE_KINDS)
        built = context.built(row.request_id)
        command = None if built is None else built.launcher
        if command is None:
            return self.query(row)
        receipt = context.launcher.resend(command)
        if receipt is None:
            return None
        return context.settled(row.request_id, _launcher_answer(receipt, _MODE_KINDS))

    def query(self, row: MonitorCommandRow) -> RouteAnswer | None:
        """Ask the endpoint's record about *row*."""
        context = self._context
        if row.endpoint == Endpoint.HOST.value:
            return _host_answer(row)
        if len(_link_ids(row)) > 1:
            return context.query_start(row, _MODE_KINDS)
        receipt = context.launcher.command_status(row.request_id)
        return None if receipt is None else _launcher_answer(receipt, _MODE_KINDS)

    def parts(self, row: MonitorCommandRow) -> Mapping[str, Any]:
        """None."""
        return {}


# --- helpers ------------------------------------------------------------------------------


def _args_of(request: CommandRequest, kind: type[_T]) -> _T:
    """The request's arguments, which must be *kind*'s: a route registered for another
    command is a programming error."""
    args = request.args
    if not isinstance(args, kind):
        raise TypeError(f"{request.command} does not carry {kind.__name__}")
    return args


def _write_endpoint(view: _View, terminal_id: str) -> Endpoint:
    """The relay when its terminals hold *terminal_id*, else the launcher."""
    if view.relay is not None and view.relay.terminal(terminal_id) is not None:
        return Endpoint.RELAY
    return Endpoint.LAUNCHER


def _codex_problem(request: CommandRequest) -> str | None:
    """The Codex terminal takes no fence and is no task's."""
    if request.fence is not None:
        return STALE_FENCE
    if request.task_id is not None:
        return STALE_TURN
    return None


def _seen_problem(
    terminals: LauncherTerminals | None, terminal_id: str | None, generation: int | None
) -> str | None:
    """``stale_fence`` unless the terminal you saw is the launcher's live one at its writer's
    generation, or, with none live, none or the last terminal at its last writer's
    generation: the launcher's own rule for a start or an end."""
    shown = (terminal_id, generation)
    live = None if terminals is None else terminals.live
    if live is not None:
        return None if shown == (live.terminal_id, live.writer.generation) else STALE_FENCE
    if terminal_id is None:
        return None
    last = None if terminals is None else terminals.last_ended
    if last is None or shown != (last.terminal_id, last.writer.generation):
        return STALE_FENCE
    return None


def _seen(terminal_id: str | None, generation: int | None) -> dict[str, Any]:
    """The terminal you saw, as the launcher's start and end take it."""
    return {"terminal_id": terminal_id, "writer_generation": generation}


def _terminal_fence(fence: Fence) -> TerminalFence:
    return TerminalFence(
        fence.claude_session_id,
        fence.terminal_id,
        fence.process,
        fence.selection_revision,
        fence.writer_generation,
    )


def _unreachable(link: CheckedLink) -> bool:
    """A link down (no answer for 10 s, a failed exchange, an integrity failure) or without a
    hello: nothing can be recorded at it."""
    return not link.up or link.facts is None


def _tokens() -> tuple[str, str]:
    """A new exec token and a new control token, different from each other."""
    exec_token = secrets.token_urlsafe(TOKEN_BYTES)
    control_token = secrets.token_urlsafe(TOKEN_BYTES)
    while control_token == exec_token:
        control_token = secrets.token_urlsafe(TOKEN_BYTES)
    return exec_token, control_token


def _window(view: _View) -> tuple[int, int]:
    """A start's window: the live terminal's, else the last terminal's, else the default."""
    terminals = view.launcher
    if terminals is not None:
        for terminal in (terminals.live, terminals.last_ended):
            if terminal is not None and window_fits(terminal.rows, terminal.cols):
                return terminal.rows, terminal.cols
    return DEFAULT_ROWS, DEFAULT_COLUMNS


def _second_id(request_id: str) -> str:
    """The id of a request's second link command, the executor's."""
    return str(uuid.uuid5(uuid.UUID(request_id), SECOND_COMMAND))


def _link_ids(row: MonitorCommandRow) -> list[str]:
    ids = row.document.get("link_command_ids")
    return [item for item in ids if isinstance(item, str)] if isinstance(ids, list) else []


def _receipt_answer(receipt: CommandReceipt) -> RouteAnswer | None:
    """A component's receipt as an answer: applied, or not applied with its reason; ``None``
    while it is not final, or final without a verdict."""
    if receipt.state is ReceiptState.APPLIED:
        return RouteAnswer(True, None, receipt.to_dict())
    if receipt.state in _REFUSED_RECEIPTS:
        return RouteAnswer(False, receipt.reason, receipt.to_dict())
    return None


def _launcher_answer(
    receipt: CommandReceipt, kinds: frozenset[str] | set[str]
) -> RouteAnswer | None:
    """The launcher's receipt as an answer. A receipt of another kind of command under the
    request id means that command holds the id there, so this one was never applied."""
    if receipt.kind not in kinds:
        return RouteAnswer(False, ErrorCode.REQUEST_ID_CONFLICT.value, receipt.to_dict())
    return _receipt_answer(receipt)


def _relay_answer(record: RelayCommand) -> RouteAnswer | None:
    """The relay's record as an answer: applied or not applied; ``None`` while ``intended``,
    or ``application_unknown``."""
    if record.state is RelayCommandState.APPLIED:
        return RouteAnswer(True, None, record.to_dict())
    if record.state is RelayCommandState.NOT_APPLIED:
        return RouteAnswer(False, record.reason, record.to_dict())
    return None


def _host_answer(row: MonitorCommandRow) -> RouteAnswer:
    """A mode change applied by the host itself, at commitment."""
    return RouteAnswer(True, None, {"mode": row.document["parameters"]["mode"]})


def _count(document: object, key: str) -> int | None:
    if not isinstance(document, Mapping):
        return None
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _delivery_part(answer: object) -> DeliveryCounts | None:
    """The bytes the launcher's answer says the PTY accepted and discarded, of the total."""
    detail = answer.get("detail") if isinstance(answer, Mapping) else None
    accepted = _count(detail, "accepted_bytes")
    discarded = _count(detail, "discarded_bytes")
    total = _count(detail, "total_bytes")
    if accepted is None or discarded is None or total is None:
        return None
    try:
        return DeliveryCounts(
            delivered_bytes=accepted, total_bytes=total, discarded_bytes=discarded, submitted=False
        )
    except ValueError:
        return None


def _relay_part(answer: object) -> RelayOutcome | None:
    """The relay's record kept as the answer, as the outcome carries it."""
    if answer is None:
        return None
    try:
        return read_relay_command(answer).outcome
    except ValueError:
        return None
