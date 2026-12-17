"""The structured path's calls on thread C: ``/r1/rpc``'s allow-list, each turn and interrupt
sent once (plan R3 6.10, 7.1, 7.2, 12.5; R3-03).

``/r1/rpc`` forwards six methods (R3 7.1), on the relay's own connection, and refuses every
other method before anything reaches Codex:

- reads, answered as the app-server answers them: ``thread/read`` and ``thread/turns/list`` of
  thread C or one of C's subagent threads, ``account/read`` and ``account/rateLimits/read``;
- writes, each applied once per request id: ``turn/start`` on thread C, carrying the request id
  as ``clientUserMessageId`` (R3 7.2), and ``turn/interrupt`` of a turn of C or of a subagent
  thread, reported to the board first, so that a server request its turn leaves is resolved
  ``interrupted``, and withdrawn from it when the app-server refuses the interrupt or
  nothing was sent.

Each method takes only the parameters named in :data:`PARAMETERS`, from Codex 0.172.0's
schema. ``turn/start`` takes ``threadId`` and ``input``: no approval, reviewer, sandbox,
working-directory or model override reaches Codex through ``/r1``, so the policy in force stays
the one you set in the TUI or in Codex's configuration, which the probe records from
``thread/resume``. A thread outside C's (or, for ``turn/start``, any thread but C) is
refused ``thread_change_refused``; an omitted ``threadId`` is C.

A write is recorded ``intended`` under its request id before it is sent; then, once:
``applied`` when the app-server answers it (with the turn's id for ``turn/start``);
``not_applied`` when the app-server refuses it (``app_server_refused``, with its JSON-RPC code,
never its message) or when the connection had ended before anything was sent
(``connection_ended``); ``application_unknown`` when the send failed part-way or no answer came
in time. A retry with the same request id and payload returns the recorded outcome; another
payload, or a request id an answer used, is ``request_id_conflict``. While the relay's
connection is down a write is refused ``relay_unreachable`` with nothing recorded, so its
request id can still apply once later.

After a crash, :meth:`ThreadAttachment.reconcile` settles the writes it left ``intended``, whose
ids the relay reads at its start, from ``thread/read`` with its turns: a turn whose user
message carries the request id as its ``clientId`` was ``applied`` (an **Assumption** for the
genuine Codex, which no logged-out run can check: its schema has both fields); any other turn,
and every interrupt, is ``application_unknown`` ("delivery unknown") and is never sent again
(R3 6.10).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import is_uuid, utc_now
from orbital_core.codex.app_server_link import (
    REQUEST_TIMEOUT_SECONDS,
    AppServerLinkError,
    StaleConnectionError,
    canonical_digest,
)
from orbital_core.codex.approval_guard import APPLICATION_UNKNOWN, APPLIED, INTENDED, NOT_APPLIED
from orbital_core.codex.relay_request_handler import RelayRefusalError
from orbital_core.codex.relay_store import (
    CommandRecord,
    RecordExistsError,
    RelayStore,
    RelayStoreError,
)

LOG = logging.getLogger(__name__)

TURN_START = "turn/start"
TURN_INTERRUPT = "turn/interrupt"
THREAD_READ = "thread/read"
THREAD_TURNS_LIST = "thread/turns/list"
ACCOUNT_READ = "account/read"
RATE_LIMITS_READ = "account/rateLimits/read"

PARAMETERS: Mapping[str, frozenset[str]] = {
    TURN_START: frozenset({"threadId", "input"}),
    TURN_INTERRUPT: frozenset({"threadId", "turnId"}),
    THREAD_READ: frozenset({"threadId", "includeTurns"}),
    THREAD_TURNS_LIST: frozenset({"threadId", "cursor", "itemsView", "limit", "sortDirection"}),
    ACCOUNT_READ: frozenset({"refreshToken"}),
    RATE_LIMITS_READ: frozenset(),
}
"""The allow-list (R3 7.1): each method ``/r1/rpc`` forwards, and the parameters it passes."""

WRITES = frozenset({TURN_START, TURN_INTERRUPT})
THREAD_SCOPED = frozenset({TURN_START, TURN_INTERRUPT, THREAD_READ, THREAD_TURNS_LIST})
BODY_FIELDS = frozenset({"method", "params", "request_id"})

APP_SERVER_REFUSED = "app_server_refused"
CONNECTION_ENDED = "connection_ended"
MAX_TEXT = 256
MAX_SHOWN = 64


class RpcLink(Protocol):
    """The relay's own connection, as the attachment uses it."""

    @property
    def connected(self) -> bool: ...

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> dict[str, Any]: ...


class ThreadScope(Protocol):
    """Thread C and the subagent threads seen under it (``tui_proxy.ThreadLock``)."""

    def allows(self, thread_id: object) -> bool: ...


class InterruptBoard(Protocol):
    """The board, told of an interrupt before it is sent, and of one that did not happen."""

    def interrupt_requested(self, thread_id: str, turn_id: str) -> None: ...

    def interrupt_withdrawn(self, thread_id: str, turn_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class RpcCall:
    """One checked call on ``/r1/rpc``: its method, the parameters sent to Codex (``threadId``
    filled in), and a write's request id."""

    method: str
    params: dict[str, Any]
    request_id: str | None

    @property
    def payload_digest(self) -> str:
        """What a retry of a write must repeat: its method and parameters."""
        return canonical_digest({"method": self.method, "params": self.params})


class ThreadAttachment:
    """The structured path on thread C, through the relay's own connection."""

    def __init__(
        self,
        store: RelayStore,
        link: RpcLink,
        scope: ThreadScope,
        board: InterruptBoard,
        codex_thread_id: str,
        *,
        clock: Callable[[], datetime] = utc_now,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._store = store
        self._link = link
        self._scope = scope
        self._board = board
        self._thread = codex_thread_id
        self._clock = clock
        self._timeout = timeout_seconds

    def call(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Run one ``/r1/rpc`` call: ``{"result": ...}``, or ``{"rpc_error": {"code",
        "message"}}`` when the app-server refuses a read, or ``{"command": ...}`` for a write.
        Raises :class:`RelayRefusalError`."""
        call = self.parse(body)
        if call.request_id is not None:
            return {"command": self._write(call).to_dict()}
        return self._read(call)

    def parse(self, body: Mapping[str, Any]) -> RpcCall:
        """Check *body* against the allow-list (raises :class:`RelayRefusalError`)."""
        unknown = sorted(set(body) - BODY_FIELDS)
        if unknown:
            raise _invalid(
                f"An rpc call has method, params and request_id, not {_listed(unknown)}."
            )
        method = body.get("method")
        if not isinstance(method, str) or method not in PARAMETERS:
            raise _invalid(
                f"{_shown(method)} is not on the relay's allow-list ({_listed(PARAMETERS)})."
            )
        raw = body.get("params")
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise _invalid("params must be a JSON object.")
        extra = sorted(set(raw) - PARAMETERS[method])
        if extra:
            allowed = _listed(PARAMETERS[method]) or "no parameters"
            raise _invalid(f"{method} through the relay takes {allowed}, not {_listed(extra)}.")
        request_id = body.get("request_id")
        if method in WRITES:
            if not is_uuid(request_id):
                raise _invalid(f"{method} carries a request_id, a canonical UUID.")
        elif request_id is not None:
            raise _invalid(f"{method} is a read and carries no request_id.")
        params = dict(raw)
        if method in THREAD_SCOPED:
            thread = params.setdefault("threadId", self._thread)
            if method == TURN_START and thread != self._thread:
                raise _thread_refused(thread, "the structured path starts turns on thread C only")
            if not self._scope.allows(thread):
                raise _thread_refused(thread, "it is neither thread C nor one of its subagents")
        if method == TURN_START:
            entries = params.get("input")
            if (
                not isinstance(entries, list)
                or not entries
                or not all(isinstance(e, dict) for e in entries)
            ):
                raise _invalid("turn/start's input is a non-empty list of input objects.")
        if method == TURN_INTERRUPT:
            turn = params.get("turnId")
            if not isinstance(turn, str) or not turn or len(turn) > MAX_TEXT:
                raise _invalid("turn/interrupt names its turnId.")
        return RpcCall(method, params, None if request_id is None else str(request_id))

    def command(self, request_id: str) -> CommandRecord | None:
        """The outcome recorded for *request_id* (raises :class:`RelayRefusalError`)."""
        try:
            return self._store.command(request_id)
        except RelayStoreError as exc:
            raise _storage(f"The relay cannot read its store ({exc}).") from None

    def reconcile(
        self, thread_document: Mapping[str, Any] | None, request_ids: Iterable[str]
    ) -> list[CommandRecord]:
        """Settle the writes among *request_ids* still ``intended`` (R3 6.10), from
        *thread_document* (``thread/read`` with its turns); the settled commands. Nothing is
        sent again. *request_ids* are what an earlier life left: a write of this life is
        ``intended`` while it is sent, and only its sender settles it."""
        settled: list[CommandRecord] = []
        for request_id in request_ids:
            command = self._store.command(request_id)
            if command is None or command.state != INTENDED or command.action not in WRITES:
                continue
            turn = None
            if command.action == TURN_START and thread_document is not None:
                turn = _turn_with_client_id(thread_document, command.request_id)
            state = APPLICATION_UNKNOWN if turn is None else APPLIED
            result = None if turn is None else {"turn_id": turn}
            self._store.settle_command(command.request_id, state, self._clock(), result=result)
            found = self._store.command(command.request_id)
            if found is not None:
                settled.append(found)
            LOG.info("%s %s reconciled: %s", command.action, command.request_id, state)
        return settled

    # --- internals -------------------------------------------------------------------------

    def _read(self, call: RpcCall) -> dict[str, Any]:
        params = None if call.method == RATE_LIMITS_READ else call.params
        try:
            result = self._link.request(call.method, params, timeout_seconds=self._timeout)
        except StaleConnectionError:
            raise _unreachable() from None
        except AppServerLinkError as exc:
            if exc.code is None:
                raise RelayRefusalError(
                    503,
                    ErrorCode.RELAY_UNREACHABLE,
                    f"Codex's app-server did not answer {call.method} ({exc}).",
                ) from None
            return {"rpc_error": {"code": exc.code, "message": str(exc)}}
        return {"result": result}

    def _write(self, call: RpcCall) -> CommandRecord:
        request_id = _known(call.request_id)
        existing = self.command(request_id)
        if existing is not None:
            return _repeated(existing, call)
        if not self._link.connected:
            raise _unreachable()
        try:
            self._store.insert_command(request_id, call.method, call.payload_digest, self._clock())
        except RecordExistsError:
            return _repeated(self._recorded(request_id), call)  # recorded meanwhile
        except RelayStoreError as exc:
            raise _storage(f"The relay cannot record the command ({exc}).") from None
        params = dict(call.params)
        interrupt: tuple[str, str] | None = None
        if call.method == TURN_START:
            params["clientUserMessageId"] = request_id
        else:
            interrupt = (str(params["threadId"]), str(params["turnId"]))
            self._board.interrupt_requested(*interrupt)
        try:
            answer = self._link.request(call.method, params, timeout_seconds=self._timeout)
        except StaleConnectionError:
            self._withdraw(interrupt)  # nothing was sent
            return self._settle(request_id, NOT_APPLIED, CONNECTION_ENDED, None)
        except AppServerLinkError as exc:
            if exc.code is not None:
                self._withdraw(interrupt)  # refused: the turn goes on
                LOG.warning("%s %s refused (JSON-RPC %s)", call.method, request_id, exc.code)
                return self._settle(
                    request_id, NOT_APPLIED, APP_SERVER_REFUSED, {"rpc_error_code": exc.code}
                )
            # An interrupt stays reported: it may have reached Codex
            LOG.warning("%s %s may or may not have been applied: %s", call.method, request_id, exc)
            return self._settle(request_id, APPLICATION_UNKNOWN, None, None)
        result: dict[str, Any] = {}
        if call.method == TURN_START:
            turn = answer.get("turn")
            turn_id = turn.get("id") if isinstance(turn, dict) else None
            result = {"turn_id": turn_id if isinstance(turn_id, str) else None}
        LOG.info("%s %s applied", call.method, request_id)
        return self._settle(request_id, APPLIED, None, result)

    def _withdraw(self, interrupt: tuple[str, str] | None) -> None:
        if interrupt is not None:
            self._board.interrupt_withdrawn(*interrupt)

    def _settle(
        self, request_id: str, state: str, reason: str | None, result: dict[str, Any] | None
    ) -> CommandRecord:
        try:
            self._store.settle_command(
                request_id, state, self._clock(), reason=reason, result=result
            )
        except RelayStoreError:
            LOG.exception("cannot record the outcome of %s (%s)", request_id, state)
        return self._recorded(request_id)

    def _recorded(self, request_id: str) -> CommandRecord:
        found = self.command(request_id)
        if found is None:
            raise _storage("The relay cannot read the command it recorded.")
        return found


def _repeated(existing: CommandRecord, call: RpcCall) -> CommandRecord:
    """A retry returns the recorded outcome; another command under the same id is refused."""
    if existing.action != call.method or existing.payload_digest != call.payload_digest:
        raise RelayRefusalError(
            409,
            ErrorCode.REQUEST_ID_CONFLICT,
            "This request id was used before for another command.",
        )
    return existing


def _turn_with_client_id(thread_document: Mapping[str, Any], request_id: str) -> str | None:
    """The id of the turn whose user message carries *request_id* as its ``clientId``."""
    turns = thread_document.get("turns")
    if not isinstance(turns, list):
        return None
    for turn in turns:
        if not isinstance(turn, dict) or not isinstance(turn.get("id"), str):
            continue
        for item in turn.get("items") or []:
            if (
                isinstance(item, dict)
                and item.get("type") == "userMessage"
                and item.get("clientId") == request_id
            ):
                return str(turn["id"])
    return None


def _known(request_id: str | None) -> str:
    if request_id is None:
        raise ValueError("a write carries a request id")
    return request_id


def _invalid(message: str) -> RelayRefusalError:
    return RelayRefusalError(400, ErrorCode.INVALID_REQUEST, message)


def _storage(message: str) -> RelayRefusalError:
    return RelayRefusalError(503, ErrorCode.STORAGE_UNAVAILABLE, message)


def _unreachable() -> RelayRefusalError:
    return RelayRefusalError(
        503,
        ErrorCode.RELAY_UNREACHABLE,
        "The relay's connection to Codex's app-server is down; nothing was sent.",
    )


def _thread_refused(thread: object, why: str) -> RelayRefusalError:
    return RelayRefusalError(
        409,
        ErrorCode.THREAD_CHANGE_REFUSED,
        f"ORBITAL keeps the structured path on thread C: {_shown(thread)} is refused, as {why}.",
    )


def _shown(value: object) -> str:
    text = repr(value)
    return text if len(text) <= MAX_SHOWN else text[: MAX_SHOWN - 1] + "…"


def _listed(names: Iterable[object]) -> str:
    return ", ".join(sorted(str(name) for name in names))
