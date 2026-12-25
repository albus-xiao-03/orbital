"""The host service's link to the relay (``/r1/``, relay key; plan R1a sections 5.7, 8.1).

The relay records, from its own app-server connection on thread C, every mutating command
C's model emitted (an attestation). Before it takes its lock for an intake, the host asks the
relay for the attestation of the request's content digest, waiting at most 5 s; after intake
it reports the consumption by attestation id, idempotently, so the relay's ledger shows it
consumed. Silence is never an attestation.

At every hello the relay's newest ledger entries are compared with the host's record (section
8.6, row 6): an attestation the relay records consumed that the host holds no use of was
consumed by an intake a restored host store no longer holds. The link then refuses every
exchange and the host opens ``integrity_failure`` (:class:`CheckedLink`). The relay's record
is otherwise evidence only: it keeps no record sequence the host relies on.

From R3 (sections 6.1, 6.6 and 6.10) it also serves the Codex terminal, the relay's TUI. It
sends your input and resizes to it (:meth:`CodexLink.terminal_input`,
:meth:`CodexLink.terminal_resize`), which the relay records as commands, refusals too, so that
the outcome query answers them (:meth:`CodexLink.command`); it reads a terminal's output and
screen without holding up commands (:meth:`CheckedLink.long_read`); and it reads the relay's
terminals every second (:class:`RelayTerminalFollower`). It reads the relay's terminals and
its records of commands strictly, without the relay's code (:func:`read_relay_terminals`,
:func:`read_relay_command`).
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.models.attestation import Attestation
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    format_time,
    is_epoch,
    is_uuid,
    parse_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_sha256,
    read_str,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    utc_now,
)
from orbital_core.bridges.utils import (
    CONSUME,
    RELAY_ATTESTATIONS_PATH,
    RELAY_COMMANDS_PATH,
    RELAY_PREFIX,
    RELAY_TERMINALS_PATH,
    TERMINAL_INPUT,
    TERMINAL_OUTPUT,
    TERMINAL_RESIZE,
    TERMINAL_SCREEN,
    encode_base64,
    join_path,
)
from orbital_core.host.authority_store import AttestationUse, AuthorityStore
from orbital_core.host.launcher_link import (
    FOLLOW_INTERVAL_SECONDS,
    CheckedLink,
    TerminalReadRefusedError,
)
from orbital_core.host.messages.command_outcome import RelayCommandState, RelayOutcome
from orbital_core.host.utils import (
    HostClock,
    LinkClient,
    LinkError,
    LinkFacts,
    LinkRefusedError,
    LinkReply,
    error_code,
)
from orbital_core.terminals.screen_model import window_fits
from orbital_core.terminals.writer_state import WriterOwner, WriterState

ATTESTATION_WAIT_SECONDS = 5.0
# How many of the relay's newest ledger entries each hello compares with the host's record.
LEDGER_CHECKED = 100
# R3 (section 6.1): how long the relay holds a read of a terminal's output at most.
MAX_TERMINAL_WAIT_SECONDS = 10.0
# R3 (section 6.10): the relay's actions for your input and your resizes, in its commands.
TERMINAL_INPUT_ACTION = "terminal_input"
TERMINAL_RESIZE_ACTION = "terminal_resize"

LOG = logging.getLogger(__name__)


class CodexLink(CheckedLink):
    """Hello with the relay, attestations by digest, and consumption reports; the relay's
    consumptions checked at every hello; and from R3 the Codex terminal's commands, their
    outcomes and its reads (see the module's text)."""

    RECORD_CHECKED = False

    def __init__(self, client: LinkClient, clock: HostClock, store: AuthorityStore) -> None:
        super().__init__("relay", RELAY_PREFIX, client, clock, store)

    def hello(self) -> LinkFacts:
        facts = super().hello()
        self._check_consumed(facts)
        return facts

    def rebase(self) -> LinkFacts:
        """Your resolution of the relay's integrity failure: besides the base, each
        consumption the relay records that the host has no use of is kept as the relay
        reported it (marked reported, so it is never reported back), and the next hello
        compares only later ones."""
        facts = super().rebase()
        now = utc_now()
        unknown = self._unknown_consumptions()
        with self._store.transaction():
            for entry in unknown:
                self._store.insert_attestation_use(_acknowledged(entry, now))
                self._store.mark_attestation_reported(str(entry["attestation_id"]), now)
        return facts

    def _check_consumed(self, facts: LinkFacts) -> None:
        """Row 6 for the relay: every consumption in its newest entries is one the host
        recorded. A ledger that cannot be read fails the hello (the link stays down)."""
        for entry in self._unknown_consumptions():
            self._fail(
                f"the relay records attestation {entry['attestation_id']} consumed by "
                f"{entry.get('bound_kind')} {entry['consumed_by']}, which the host has no "
                "record of (a restored host store)",
                {**facts.document, "attestation": entry},
                unknown_to_host=True,
            )

    def _unknown_consumptions(self) -> list[dict[str, Any]]:
        """The relay's newest ledger entries consumed with no use the host recorded."""
        query = urlencode({"limit": LEDGER_CHECKED})
        reply = self.exchange("GET", f"{RELAY_ATTESTATIONS_PATH}?{query}")
        entries = reply.document.get("attestations")
        if reply.status != 200 or not isinstance(entries, list):
            raise LinkError("the relay did not list its attestations")
        return [
            entry
            for entry in entries
            if isinstance(entry, dict)
            and isinstance(entry.get("attestation_id"), str)
            and isinstance(entry.get("consumed_by"), str)
            and self._store.attestation_use(entry["attestation_id"]) is None
        ]

    @property
    def codex_thread_id(self) -> str | None:
        """The thread the relay's app-server serves, from its hello."""
        value = self.facts.document.get("codex_thread_id") if self.facts else None
        return value if isinstance(value, str) else None

    def attestation(
        self, codex_thread_id: str, digest: str, wait_seconds: float = ATTESTATION_WAIT_SECONDS
    ) -> Attestation | None:
        """The unconsumed attestation of *digest* on *codex_thread_id*, waiting at most
        *wait_seconds* for the relay to observe it; ``None`` when there is none."""
        query = urlencode(
            {"thread": codex_thread_id, "digest": digest, "wait_ms": int(wait_seconds * 1000)}
        )
        reply = self.exchange(
            "GET",
            f"{RELAY_ATTESTATIONS_PATH}?{query}",
            timeout_seconds=self.client.timeout_seconds + wait_seconds,
        )
        if reply.status != 200:
            raise LinkError(f"the relay refused the attestation query ({reply.status})")
        found = reply.document.get("attestation")
        return None if found is None else Attestation.from_dict(found)

    def attestations(self, codex_thread_id: str | None = None) -> list[dict[str, Any]]:
        """The relay's ledger, for the operator (ids, digests and times; never text)."""
        path = RELAY_ATTESTATIONS_PATH
        if codex_thread_id is not None:
            path += "?" + urlencode({"thread": codex_thread_id})
        reply = self.exchange("GET", path)
        entries = reply.document.get("attestations")
        if reply.status != 200 or not isinstance(entries, list):
            raise LinkError("the relay did not list its attestations")
        return [entry for entry in entries if isinstance(entry, dict)]

    def report_consumed(self, attestation_id: str, bound_kind: str, bound_id: str) -> int:
        """Tell the relay an attestation was consumed; the relay's status.

        ``200``: recorded (also for a repeat). ``404`` (the relay does not know it) and ``409``
        (the relay records another consumer) are final: a retry cannot change them.
        """
        reply = self.exchange(
            "POST",
            join_path(RELAY_ATTESTATIONS_PATH, attestation_id, CONSUME),
            {"bound_kind": bound_kind, "bound_id": bound_id},
        )
        return reply.status

    def terminals(self) -> RelayTerminals:
        """``GET /r1/terminals`` (R3 section 6.1): the relay's TUI as terminals, its current
        launch and the one before it, with what their status derives from, read strictly
        (:func:`read_relay_terminals`). A refusal raises :class:`LinkRefusedError`, an answer
        not in the document's form :class:`LinkError`."""
        reply = self.exchange("GET", RELAY_TERMINALS_PATH)
        if reply.status != 200:
            raise LinkRefusedError(
                f"the relay refused its terminals ({reply.status})",
                reply.status,
                error_code(reply.document),
            )
        try:
            return read_relay_terminals(reply.document)
        except ValueError as exc:
            raise LinkError(f"the relay's terminals are not in their form: {exc}") from exc

    def terminal_input(
        self,
        terminal_id: str,
        *,
        request_id: str,
        data: bytes,
        recorded_at: datetime,
        pending_version: int | None = None,
    ) -> RelayCommand:
        """``POST /r1/terminals/<id>/input`` (R3 section 6.6): your *data* for the Codex
        terminal *terminal_id*, under *request_id*, recorded by the host at *recorded_at*,
        with the version of the pending set it was given against (``None`` for none). The
        relay records the command, a refusal too, and answers its record
        (:class:`RelayCommand`): ``applied`` with the bytes accepted and discarded, or
        ``not_applied`` with the reason, such as ``window_passed`` ten seconds after
        *recorded_at*, or ``target_ended``; a copy answers the first one's record. A refusal of
        the request raises :class:`LinkRefusedError` (``409 request_id_conflict`` for a request
        id used for another command, ``503 storage_unavailable`` when the relay recorded
        nothing); a lost answer raises :class:`LinkError`, after which :meth:`command` tells
        whether the relay recorded it."""
        if not isinstance(data, bytes) or not data:
            raise ValueError("a terminal's input has at least one byte")
        body = {
            "request_id": request_id,
            "data": encode_base64(data),
            "recorded_at": format_time(recorded_at),
            "pending_version": pending_version,
        }
        return self._terminal_command(terminal_id, TERMINAL_INPUT, TERMINAL_INPUT_ACTION, body)

    def terminal_resize(
        self,
        terminal_id: str,
        *,
        request_id: str,
        rows: int,
        cols: int,
        recorded_at: datetime,
        pending_version: int | None = None,
    ) -> RelayCommand:
        """``POST /r1/terminals/<id>/resize`` (R3 section 6.6): your window of *rows* by
        *cols* for the Codex terminal *terminal_id*, sent and answered as
        :meth:`terminal_input` is; the record's result is the window, and a resize that applied
        holds for the TUI's next launches too."""
        check_non_negative_int(rows, "rows")
        check_non_negative_int(cols, "cols")
        body = {
            "request_id": request_id,
            "rows": rows,
            "cols": cols,
            "recorded_at": format_time(recorded_at),
            "pending_version": pending_version,
        }
        return self._terminal_command(terminal_id, TERMINAL_RESIZE, TERMINAL_RESIZE_ACTION, body)

    def command(self, request_id: str) -> RelayCommand | None:
        """``GET /r1/commands/<id>`` (R3 section 6.10): the relay's record of the command
        *request_id*, a terminal command's or an answer's; ``None`` when the relay recorded
        none under it (``404 request_not_found``). Any other refusal raises
        :class:`LinkRefusedError`, an answer not in the record's form :class:`LinkError`."""
        if not is_uuid(request_id):
            raise ValueError("a request id is a canonical UUID")
        reply = self.exchange("GET", join_path(RELAY_COMMANDS_PATH, request_id))
        code = error_code(reply.document)
        if reply.status == 404 and code == ErrorCode.REQUEST_NOT_FOUND.value:
            return None
        if reply.status != 200:
            raise LinkRefusedError(
                f"the relay refused the outcome query of {request_id} ({reply.status})",
                reply.status,
                code,
            )
        return _command_of(reply, request_id, None)

    def terminal_output(
        self, terminal_id: str, offset: int, wait_seconds: float = 0.0
    ) -> dict[str, Any]:
        """``GET /r1/terminals/<id>/output?offset=&wait_ms=`` (R3 section 6.1): the Codex
        terminal's output from *offset*, the relay waiting up to *wait_seconds* (at most 10)
        for a byte at or after it, as a long read (:meth:`CheckedLink.long_read`). A refusal
        raises :class:`TerminalReadRefusedError` with the relay's status, code and message:
        ``410 cursor_expired`` for an expired offset once its screen model failed (the message
        names the offset to read on from), ``400 invalid_request`` for an offset past the
        output's end, ``404`` for a terminal the relay does not hold (it holds its current
        launch and the one before)."""
        check_non_negative_int(offset, "offset")
        wait = min(max(wait_seconds, 0.0), MAX_TERMINAL_WAIT_SECONDS)
        path = join_path(RELAY_TERMINALS_PATH, terminal_id, TERMINAL_OUTPUT)
        query = urlencode({"offset": str(offset), "wait_ms": str(int(wait * 1000))})
        return self._terminal_read(f"{path}?{query}", terminal_id, "output", wait)

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]:
        """``GET /r1/terminals/<id>/screen`` (R3 section 6.1): the Codex terminal's screen
        snapshot and the offset it reproduces, as a long read the relay does not hold; ``409
        terminal_unavailable`` once its screen model failed."""
        path = join_path(RELAY_TERMINALS_PATH, terminal_id, TERMINAL_SCREEN)
        return self._terminal_read(path, terminal_id, "screen", 0.0)

    def _terminal_read(self, path: str, terminal_id: str, what: str, wait: float) -> dict[str, Any]:
        reply = self.long_read(path, wait_seconds=wait)
        if reply.status != 200:
            raise TerminalReadRefusedError.of(
                f"the relay refused terminal {terminal_id}'s {what} ({reply.status})", reply
            )
        if reply.document.get("terminal_id") != terminal_id:
            raise LinkError(f"the relay answered for another terminal than {terminal_id}")
        return reply.document

    def _terminal_command(
        self, terminal_id: str, segment: str, action: str, body: dict[str, Any]
    ) -> RelayCommand:
        """POST a terminal command's *body* and read the relay's record of it."""
        request_id = body["request_id"]
        if not is_uuid(request_id):
            raise ValueError("a terminal command's request id is a canonical UUID")
        version = body["pending_version"]
        if version is not None:
            check_non_negative_int(version, "pending_version")
        reply = self.exchange("POST", join_path(RELAY_TERMINALS_PATH, terminal_id, segment), body)
        if reply.status != 200:
            raise LinkRefusedError(
                f"the relay refused {action} {request_id} ({reply.status})",
                reply.status,
                error_code(reply.document),
            )
        return _command_of(reply, request_id, action)


def _acknowledged(entry: dict[str, Any], now: datetime) -> AttestationUse:
    """A consumption the relay reported and you acknowledged, as the relay recorded it."""
    consumed = entry.get("consumed_at")
    try:
        at = parse_time(consumed, "consumed_at") if isinstance(consumed, str) else now
    except ValueError:
        at = now
    return AttestationUse(
        attestation_id=str(entry["attestation_id"]),
        codex_thread_id=str(entry.get("codex_thread_id") or ""),
        content_digest=str(entry.get("content_digest") or ""),
        bound_kind=str(entry.get("bound_kind") or "unknown"),
        bound_id=str(entry["consumed_by"]),
        session_id=None,
        selection_revision=None,
        consumed_at=at,
        reported_at=None,
    )


def _command_of(reply: LinkReply, request_id: str, action: str | None) -> RelayCommand:
    """The relay's record in *reply*, which must be the command *request_id*'s (and of
    *action*, when one is given)."""
    try:
        command = read_relay_command(reply.document.get("command"))
    except ValueError as exc:
        raise LinkError(f"the relay's record of {request_id} is not in its form: {exc}") from exc
    if command.request_id != request_id or (action is not None and command.action != action):
        raise LinkError(f"the relay answered with another command than {request_id}")
    return command


# --- the relay's terminals and its records of commands (R3 sections 6.1, 6.6, 6.10) -------------


class LaunchState(StrEnum):
    """A launch of the relay's TUI: ``running`` until the relay records its end, then
    ``exited`` (it ended by itself) or ``stopped`` (the relay ended it)."""

    RUNNING = "running"
    EXITED = "exited"
    STOPPED = "stopped"


# Who writes to the relay's TUI: its own user, or the probe while it holds the handoff.
RELAY_WRITERS = frozenset({"tui", "probe"})
# The relay keeps its TUI's current launch and the one before it.
MAX_LAUNCHES = 2
_DOCUMENT_KEYS = frozenset(
    {"boot_ns", "epoch", "writer", "restarts", "launches", "app_server", "terminals"}
)
_APP_SERVER_KEYS = frozenset({"running", "connected"})
_LAUNCH_KEYS = frozenset(
    {
        "terminal_id",
        "launch",
        "pid",
        "start_time",
        "started_at",
        "state",
        "exit_status",
        "ended_at",
        "writer",
        "rows",
        "cols",
        "earliest_offset",
        "next_offset",
        "refused_bytes",
        "answers",
        "screen",
    }
)
_OWNERS = frozenset(owner.value for owner in WriterOwner)
_ANSWER_KEYS = frozenset({"queued", "written", "dropped", "failed", "attached"})
_SCREEN_KEYS = frozenset({"unhandled", "strings", "dropped_marks", "failed", "snapshots"})
_SNAPSHOT_KEYS = frozenset({"taken", "scrollback_trimmed", "attributes_dropped", "text_dropped"})
_COMMAND_KEYS = frozenset(
    {
        "request_id",
        "action",
        "payload_digest",
        "recorded_at",
        "state",
        "reason",
        "result",
        "updated_at",
    }
)
# A reason's form in the host's command outcomes (snake case), which the relay's reasons have.
_REASON = re.compile(r"[a-z][a-z0-9_]*")


@dataclass(frozen=True, slots=True)
class RelayTerminal:
    """One launch of the relay's TUI as the relay states it (:func:`read_relay_launch`): its
    id and number, its process (pid and start time), when it started, its state, its exit
    status and when it ended (both ``None`` while it runs; the status also when not known),
    its writer, its window, the offsets of its output the relay still holds, the bytes refused
    per writer owner, its answers' counts and its screen model's."""

    terminal_id: str
    launch: int
    pid: int
    start_time: int | None
    started_at: datetime
    state: LaunchState
    exit_status: int | None
    ended_at: datetime | None
    writer: WriterState
    rows: int
    cols: int
    earliest_offset: int
    next_offset: int
    refused_bytes: Mapping[str, int]
    answers: Mapping[str, int]
    screen: Mapping[str, Any]

    @property
    def running(self) -> bool:
        """Whether the relay has not recorded its end."""
        return self.state is LaunchState.RUNNING

    def to_dict(self) -> dict[str, Any]:
        """The launch's wire form, as the relay writes it."""
        return {
            "terminal_id": self.terminal_id,
            "launch": self.launch,
            "pid": self.pid,
            "start_time": self.start_time,
            "started_at": format_time(self.started_at),
            "state": self.state.value,
            "exit_status": self.exit_status,
            "ended_at": None if self.ended_at is None else format_time(self.ended_at),
            "writer": self.writer.to_dict(),
            "rows": self.rows,
            "cols": self.cols,
            "earliest_offset": self.earliest_offset,
            "next_offset": self.next_offset,
            "refused_bytes": dict(self.refused_bytes),
            "answers": dict(self.answers),
            "screen": {**self.screen, "snapshots": dict(self.screen["snapshots"])},
        }


@dataclass(frozen=True, slots=True)
class RelayTerminals:
    """The relay's terminals as one read of ``/r1/terminals`` gave them
    (:func:`read_relay_terminals`), replaced whole at the next: the relay's boot clock and
    epoch, who writes to its TUI (``tui``, or ``probe`` while the probe holds the handoff),
    whether a TUI that ends starts again, how many launches there were, whether the app-server
    runs and the relay is connected to it, and the current launch (running, or just ended) and
    the one before it, the current first."""

    boot_ns: int
    epoch: str
    writer: str
    restarts: bool
    launches: int
    app_server_running: bool
    app_server_connected: bool
    terminals: tuple[RelayTerminal, ...]

    def terminal(self, terminal_id: str) -> RelayTerminal | None:
        """The current or the previous launch, if *terminal_id* names one of them."""
        for found in self.terminals:
            if found.terminal_id == terminal_id:
                return found
        return None

    def to_dict(self) -> dict[str, Any]:
        """The document's wire form, as the relay writes it."""
        return {
            "boot_ns": self.boot_ns,
            "epoch": self.epoch,
            "writer": self.writer,
            "restarts": self.restarts,
            "launches": self.launches,
            "app_server": {
                "running": self.app_server_running,
                "connected": self.app_server_connected,
            },
            "terminals": [found.to_dict() for found in self.terminals],
        }


@dataclass(frozen=True, slots=True)
class RelayCommand:
    """A command as the relay recorded it (:func:`read_relay_command`): its request id, its
    action and its payload's digest, when the relay recorded it and when the record last
    changed, its state (``intended`` until its effect is known, then ``applied``,
    ``not_applied`` with its reason, or ``application_unknown``) and its result, the ids and
    counts the relay kept: a terminal command's byte counts or its window, an answer's
    occurrence, a started turn's id. :attr:`outcome` is the record as the host's command
    outcome carries it."""

    request_id: str
    action: str
    payload_digest: str
    recorded_at: datetime
    state: RelayCommandState
    reason: str | None
    result: Mapping[str, Any] | None
    updated_at: datetime

    @property
    def outcome(self) -> RelayOutcome:
        """The record as the host's command outcome carries it, with a result only for a
        command applied or refused: an answer whose application is unknown keeps its
        occurrence in the record alone."""
        settled = self.state in (RelayCommandState.APPLIED, RelayCommandState.NOT_APPLIED)
        result = dict(self.result) if settled and self.result is not None else None
        return RelayOutcome(outcome=self.state, reason=self.reason, result=result)

    def to_dict(self) -> dict[str, Any]:
        """The record's wire form, as the relay writes it."""
        return {
            "request_id": self.request_id,
            "action": self.action,
            "payload_digest": self.payload_digest,
            "recorded_at": format_time(self.recorded_at),
            "state": self.state.value,
            "reason": self.reason,
            "result": None if self.result is None else dict(self.result),
            "updated_at": format_time(self.updated_at),
        }


def read_relay_terminals(value: object) -> RelayTerminals:
    """The relay's terminals document, read strictly: exactly its seven keys, each of its
    form (the epoch 128 bits as lowercase hex), and at most two launches, each read by
    :func:`read_relay_launch`: none numbered beyond the launches counted and, of two, the
    current (the later one) first, with distinct ids. ``ValueError`` says what is wrong."""
    what = "terminals"
    document = require_object(value, what)
    require_exact_keys(document, _DOCUMENT_KEYS, what)
    epoch = read_str(document, "epoch", what)
    if not is_epoch(epoch):
        raise ValueError(f"{what}.epoch must be 128 bits as lowercase hex")
    writer = read_str(document, "writer", what)
    if writer not in RELAY_WRITERS:
        raise ValueError(f"{what}.writer must be tui or probe")
    launches = _read_count(document, "launches", what)
    app_server = read_object(document, "app_server", what)
    require_exact_keys(app_server, _APP_SERVER_KEYS, f"{what}.app_server")
    found = read_list(document, "terminals", what)
    if len(found) > MAX_LAUNCHES:
        raise ValueError(f"{what} lists at most {MAX_LAUNCHES} launches")
    terminals = tuple(read_relay_launch(item) for item in found)
    if any(terminal.launch > launches for terminal in terminals):
        raise ValueError(f"{what} lists a launch beyond the {launches} counted")
    if len(terminals) == MAX_LAUNCHES:
        current, previous = terminals
        if current.launch <= previous.launch:
            raise ValueError(f"{what} lists the current launch, the later one, first")
        if current.terminal_id == previous.terminal_id:
            raise ValueError(f"{what} lists two launches under one id")
    return RelayTerminals(
        boot_ns=_read_count(document, "boot_ns", what),
        epoch=epoch,
        writer=writer,
        restarts=read_bool(document, "restarts", what),
        launches=launches,
        app_server_running=read_bool(app_server, "running", f"{what}.app_server"),
        app_server_connected=read_bool(app_server, "connected", f"{what}.app_server"),
        terminals=terminals,
    )


def read_relay_launch(value: object) -> RelayTerminal:
    """One launch's facts, read strictly: exactly their sixteen keys, each of its form, and
    the rules between them. A running launch has no exit status nor end time, and an ended one
    has its end time; the number and the pid are at least 1; the window is within the screen
    model's bounds; the earliest offset of its output the relay holds is not beyond the next;
    the refused bytes are counted for each writer owner; no snapshot step is counted more often
    than snapshots were taken, and the text is given up only with the attributes.
    ``ValueError`` says what is wrong."""
    what = "terminal"
    document = require_object(value, what)
    require_exact_keys(document, _LAUNCH_KEYS, what)
    launch = read_int(document, "launch", what)
    if launch < 1:
        raise ValueError(f"{what}.launch must be an integer of at least 1")
    pid = read_int(document, "pid", what)
    if pid < 1:
        raise ValueError(f"{what}.pid must be an integer of at least 1")
    start_time = read_optional_int(document, "start_time", what)
    if start_time is not None:
        check_non_negative_int(start_time, f"{what}.start_time")
    state = read_enum(document, "state", LaunchState, what)
    exit_status = read_optional_int(document, "exit_status", what)
    ended_at = read_optional_time(document, "ended_at", what)
    if state is LaunchState.RUNNING and (exit_status is not None or ended_at is not None):
        raise ValueError(f"a running {what} has no exit status nor end time")
    if state is not LaunchState.RUNNING and ended_at is None:
        raise ValueError(f"an ended {what} has its end time")
    rows = read_int(document, "rows", what)
    cols = read_int(document, "cols", what)
    if not window_fits(rows, cols):
        raise ValueError(f"{what}'s window must be within the screen model's bounds")
    earliest = _read_count(document, "earliest_offset", what)
    next_offset = _read_count(document, "next_offset", what)
    if earliest > next_offset:
        raise ValueError(f"{what}.earliest_offset must not be beyond its next_offset")
    return RelayTerminal(
        terminal_id=read_uuid(document, "terminal_id", what),
        launch=launch,
        pid=pid,
        start_time=start_time,
        started_at=read_time(document, "started_at", what),
        state=state,
        exit_status=exit_status,
        ended_at=ended_at,
        writer=WriterState.from_dict(read_object(document, "writer", what)),
        rows=rows,
        cols=cols,
        earliest_offset=earliest,
        next_offset=next_offset,
        refused_bytes=_counts(document, "refused_bytes", _OWNERS, what),
        answers=_counts(document, "answers", _ANSWER_KEYS, what),
        screen=_screen(read_object(document, "screen", what)),
    )


def read_relay_command(value: object) -> RelayCommand:
    """A command's record as the relay answers it, read strictly: exactly its eight keys, a
    canonical request id, its action as text and its payload's digest as SHA-256 in hex, its
    times, its state, a reason (in snake case) exactly when ``not_applied``, and a result (an
    object) only once the command has an outcome, as the relay records one. ``ValueError``
    says what is wrong."""
    what = "command"
    document = require_object(value, what)
    require_exact_keys(document, _COMMAND_KEYS, what)
    state = read_enum(document, "state", RelayCommandState, what)
    reason = read_optional_str(document, "reason", what)
    if (reason is not None) != (state is RelayCommandState.NOT_APPLIED):
        raise ValueError(f"{what}.reason is given exactly for not_applied")
    if reason is not None and not _REASON.fullmatch(reason):
        raise ValueError(f"{what}.reason must be a snake_case reason")
    result = read_optional_object(document, "result", what)
    if result is not None and state is RelayCommandState.INTENDED:
        raise ValueError(f"an intended {what} has no result")
    return RelayCommand(
        request_id=read_uuid(document, "request_id", what),
        action=read_text(document, "action", what),
        payload_digest=read_sha256(document, "payload_digest", what),
        recorded_at=read_time(document, "recorded_at", what),
        state=state,
        reason=reason,
        result=None if result is None else MappingProxyType(dict(result)),
        updated_at=read_time(document, "updated_at", what),
    )


def _read_count(document: Mapping[str, Any], key: str, what: str) -> int:
    """The integer of at least 0 at *key*."""
    value = read_int(document, key, what)
    check_non_negative_int(value, f"{what}.{key}")
    return value


def _counts(
    document: Mapping[str, Any], key: str, keys: frozenset[str], what: str
) -> Mapping[str, int]:
    """The object at *key*, with exactly *keys*, each an integer of at least 0."""
    found = read_object(document, key, what)
    require_exact_keys(found, keys, f"{what}.{key}")
    for name, count in found.items():
        check_non_negative_int(count, f"{what}.{key}.{name}")
    return MappingProxyType(dict(found))


def _screen(document: Mapping[str, Any]) -> Mapping[str, Any]:
    """The screen model's counts: what it consumed without keeping, whether it failed, and the
    steps its snapshots gave up."""
    what = "terminal.screen"
    require_exact_keys(document, _SCREEN_KEYS, what)
    for name in ("unhandled", "strings", "dropped_marks"):
        check_non_negative_int(document[name], f"{what}.{name}")
    failed = read_bool(document, "failed", what)
    snapshots = _counts(document, "snapshots", _SNAPSHOT_KEYS, what)
    if max(snapshots["scrollback_trimmed"], snapshots["attributes_dropped"]) > snapshots["taken"]:
        raise ValueError(f"{what}.snapshots counts a step more often than snapshots were taken")
    if snapshots["text_dropped"] > snapshots["attributes_dropped"]:
        raise ValueError(f"{what}.snapshots gives up the text without the attributes")
    return MappingProxyType(
        {
            "unhandled": document["unhandled"],
            "strings": document["strings"],
            "dropped_marks": document["dropped_marks"],
            "failed": failed,
            "snapshots": snapshots,
        }
    )


class RelayTerminalFollower:
    """Reads the relay's terminals (:meth:`CodexLink.terminals`) every *interval* seconds, on a
    thread ``orbital-host-relay-terminals`` (R3 section 6.1). Each good read's document is the
    snapshot, replaced whole; a read that fails (a link error, a refusal, or an answer not in
    the document's form) keeps the last one, and its problem is logged once until a read
    succeeds. While the link has an integrity failure open its exchanges are refused, so the
    snapshot stays as it was. Its reads, as every answer, keep the link up."""

    def __init__(self, link: CodexLink, interval: float = FOLLOW_INTERVAL_SECONDS) -> None:
        self._link = link
        self._interval = interval
        self._snapshot: RelayTerminals | None = None
        self._problem: str | None = None
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def snapshot(self) -> RelayTerminals | None:
        """The terminals as last read; ``None`` until a read succeeded."""
        return self._snapshot

    def start(self) -> None:
        """Start the follower's thread, which reads at once."""
        if self._thread is not None:
            raise RuntimeError("the relay terminal follower has started already")
        self._thread = threading.Thread(
            target=self._run, name="orbital-host-relay-terminals", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the thread once its current read is done."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def poll(self) -> bool:
        """One read; ``True`` when it gave the new snapshot. One caller at a time: the
        follower's thread, or a test that never starts it."""
        try:
            snapshot = self._link.terminals()
        except LinkError as exc:
            problem = f"the relay's terminals were not read: {exc}"
            if problem != self._problem:
                self._problem = problem
                LOG.warning("%s", problem)
            return False
        self._snapshot = snapshot
        self._problem = None
        return True

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                self.poll()
            except Exception:  # the follower keeps running; each failure is logged
                LOG.exception("the relay terminal follower's read failed")
            if self._stopping.wait(self._interval):
                return
