"""The host service's link to the launcher (``/l1/``, launcher key; plan R1a section 7.4).

From R2 it also reads what a dispatch's record establishes for the task's capsule (R2 section
6.5): the executor report from the outcome's ``result`` fields and exit status
(:func:`executor_report`), and the worker skill's three labels (:func:`worker_skill_labels`);
and it states the worker skill a task is taken in with (:func:`intake_worker_skill`).

From R3 (section 6.1) it records a terminal command in the caller's store transaction
(:meth:`LauncherLink.record`), keeping a terminal start's tokens and your input's bytes as
digests only (:func:`recorded_form`); it reads a terminal's output and screen without holding up
commands (:meth:`CheckedLink.long_read`); and it follows the launcher's record for its
terminals (:class:`TerminalFollower`), whose facts it reads strictly, without the launcher's
code (:func:`read_terminal`).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar, NoReturn
from urllib.parse import urlencode

from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.executor_report import (
    MAX_TERMINAL_REASON,
    ExecutorReport,
    fold_denials,
)
from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    HostClockStamp,
    LauncherCommand,
    LauncherCommandKind,
)
from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.skill_installation import SkillInstallation, WorkerSkillFacts
from orbital_core.bridges.models.task_record import SkillLabel, WorkerSkillEvidence
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    is_uuid,
    new_id,
    read_bool,
    read_int,
    read_object,
    read_uuid,
    require_exact_keys,
    require_object,
    utc_now,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode, WorkerSkillScope
from orbital_core.bridges.utils import (
    LAUNCHER_COMMANDS_PATH,
    LAUNCHER_CONTEXT_PATH,
    LAUNCHER_DISPATCHES_PATH,
    LAUNCHER_EXTENSIONS_PATH,
    LAUNCHER_PREFIX,
    LAUNCHER_STATE_PATH,
    LAUNCHER_TERMINALS_PATH,
    LAUNCHER_TRANSITIONS_PATH,
    TERMINAL_OUTPUT,
    TERMINAL_SCREEN,
    join_path,
)
from orbital_core.host.authority_store import AuthorityStore, LinkState
from orbital_core.host.utils import (
    ComponentLink,
    HostClock,
    LinkClient,
    LinkError,
    LinkFacts,
    LinkRefusedError,
    LinkReply,
    error_code,
)
from orbital_core.terminals.screen_model import window_fits
from orbital_core.terminals.terminal_fence import TerminalFence
from orbital_core.terminals.terminal_status import RunState, TerminalRun
from orbital_core.terminals.writer_state import WriterOwner, WriterState

# Called with the link's name, the problem, the component's facts and whether it reported a
# command the host has no record of (row 6), once per failure (section 8.6).
IntegrityListener = Callable[[str, str, Mapping[str, Any], bool], None]
# The launcher's records the host keeps as notices before it acts on them (section 8.6).
NOTICE_KINDS = frozenset({"admission", "gate_refused"})
# R3 (section 6.1): how much longer than the component may hold a long read the host waits for
# its answer; the launcher's record kinds a terminal follower reads; its pace and its page.
LONG_READ_MARGIN_SECONDS = 5.0
TERMINAL_RECORD = "terminal"
TURN_RECORD = "turn"
FOLLOW_INTERVAL_SECONDS = 1.0
FOLLOW_PAGE = 100

LOG = logging.getLogger(__name__)


class LinkIntegrityError(LinkError):
    """The component's record is not intact (section 8.6, record integrity): the link
    refuses every exchange until you resolve the ``integrity_failure`` hold it opened."""


class TerminalReadRefusedError(LinkRefusedError):
    """A terminal read its owner refused (R3 section 6.1): the owner's status and code, as
    :class:`LinkRefusedError` gives them, and its own message, *detail* (``None`` when it gave
    none), which the host passes on to the monitor: for ``410 cursor_expired`` it names the
    offset to read on from."""

    def __init__(self, message: str, status: int, code: str | None, detail: str | None) -> None:
        super().__init__(message, status, code)
        self.detail = detail

    @classmethod
    def of(cls, message: str, reply: LinkReply) -> TerminalReadRefusedError:
        """The refusal *reply* carries, under the link's own *message*."""
        error = reply.document.get("error")
        detail = error.get("message") if isinstance(error, Mapping) else None
        return cls(
            message,
            reply.status,
            error_code(reply.document),
            detail if isinstance(detail, str) else None,
        )


class CheckedLink(ComponentLink):
    """A component link whose answers the host checks against what it kept (section 8.6).

    At every hello: a command sequence beyond the last one the host recorded (a restored
    host store, row 6); and for a record the host relies on (:attr:`RECORD_CHECKED`, the
    launcher's; the executor's is evidence only), an instance that changed or a sequence
    that went backwards, at every read of it too. Either makes the link refuse every
    exchange (:class:`LinkIntegrityError`, :attr:`up` false) and call :attr:`on_integrity`
    once, until :meth:`rebase` (your resolution). The component's facts are not taken as
    the host's then: they stay evidence.
    """

    RECORD_CHECKED: ClassVar[bool] = True

    def __init__(
        self, name: str, prefix: str, client: LinkClient, clock: HostClock, store: AuthorityStore
    ) -> None:
        super().__init__(name, prefix, client, clock)
        self._store = store
        self._integrity: str | None = None
        self._unknown_to_host = False
        self._rebases = 0
        self.on_integrity: IntegrityListener | None = None
        self._store_condition: dict[str, Any] | None = None

    @property
    def up(self) -> bool:
        return self._integrity is None and super().up

    @property
    def integrity_problem(self) -> str | None:
        """Why the link refuses its component's answers, until :meth:`rebase`."""
        return self._integrity

    @property
    def rebases(self) -> int:
        """How many times :meth:`rebase` made the component's record, as it then was, the
        host's baseline again, so that a reader of that record knows to start again from the
        component's own head (R3 section 6.1)."""
        return self._rebases

    @property
    def record_unavailable(self) -> bool:
        """Whether the component's own record was found not intact (its instance changed or
        its sequence went back), so that it is unavailable until :meth:`rebase` (section 8.6's
        fifth row); never for a restored host store (row 6), where it stays the evidence."""
        return self._integrity is not None and not self._unknown_to_host

    @property
    def store_condition(self) -> dict[str, Any] | None:
        """Whether the component's own store can be written, as it last said in a hello
        or a lease answer (section 8.6, disk pressure); ``None`` until it said."""
        return self._store_condition

    def lease(self, authorization_epoch: str, host_instance_id: str) -> dict[str, Any]:
        document = super().lease(authorization_epoch, host_instance_id)
        self._note_store(document)
        return document

    def _note_store(self, document: Mapping[str, Any]) -> None:
        found = document.get("store")
        if isinstance(found, Mapping) and isinstance(found.get("writable"), bool):
            self._store_condition = dict(found)

    def exchange(
        self,
        method: str,
        path: str,
        document: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> LinkReply:
        if self._integrity is not None:
            raise LinkIntegrityError(self._integrity)
        return super().exchange(method, path, document, timeout_seconds=timeout_seconds)

    def long_read(self, path: str, *, wait_seconds: float = 0.0) -> LinkReply:
        """``GET path``, which the component may hold for up to *wait_seconds* (R3 section
        6.1): sent outside :meth:`exchange`, so it never holds up a command, marks the link
        down or measures the component's clock, with *wait_seconds* plus 5 s to answer. It is
        refused while an integrity failure is open, as an exchange is."""
        self._refuse_if_failed()
        return self.client.call(
            "GET", path, timeout_seconds=max(0.0, wait_seconds) + LONG_READ_MARGIN_SECONDS
        )

    def hello(self) -> LinkFacts:
        facts = super().hello()
        self._note_store(facts.document)
        state = self._store.link_state(self.name)
        problem, unknown = record_problem(state, facts, record=self.RECORD_CHECKED)
        if problem is not None:
            self._fail(problem, facts.document, unknown_to_host=unknown)
        head = _count(facts.document.get("last_record_sequence"))
        with self._store.transaction():
            self._store.update_link(
                self.name,
                instance_id=facts.instance_id,
                epoch=facts.epoch,
                at=utc_now(),
                document=facts.document,
            )
            if self.RECORD_CHECKED and head is not None:
                self._raise_record_head(head)
        return facts

    def rebase(self) -> LinkFacts:
        """Your resolution of the link's ``integrity_failure``: the component's record as it
        now is becomes the host's baseline (its instance, its record sequence), and the
        host's next command is numbered after the component's last. Once that is recorded,
        :attr:`rebases` counts it."""
        self._integrity = None
        self._unknown_to_host = False
        facts = ComponentLink.hello(self)
        document = facts.document
        with self._store.transaction():
            self._store.rebase_link(
                self.name,
                instance_id=facts.instance_id,
                epoch=facts.epoch,
                record_sequence=_count(document.get("last_record_sequence")) or 0,
                command_sequence=_count(document.get("last_command_sequence")) or 0,
                at=utc_now(),
                document=document,
            )
        self._rebases += 1
        return facts

    def _refuse_if_failed(self) -> None:
        """No new command until you resolve a failure (section 8.6's row 6)."""
        if self._integrity is not None:
            raise LinkIntegrityError(self._integrity)

    def _observe(self, document: Mapping[str, Any]) -> None:
        """A read of the record: its head never below what the host has seen, and the
        admissions and gate refusals in it kept as notices before the caller acts on them
        (and before it asks past them)."""
        head = _count(document.get("last_sequence"))
        seen = self._store.link_state(self.name).last_record_sequence
        if head is not None and head < seen:
            self._fail(
                f"the {self.name}'s record went back to sequence {head}; the host had seen {seen}",
                document,
                unknown_to_host=False,
            )
        records = document.get("records")
        notices = [
            record
            for record in (records if isinstance(records, list) else [])
            if isinstance(record, dict)
            and record.get("kind") in NOTICE_KINDS
            and _count(record.get("sequence"))
        ]
        if not notices and (head is None or head <= seen):
            return
        facts = self.facts if self.facts is not None else self.hello()
        now = utc_now()
        with self._store.transaction():
            for record in notices:
                self._store.insert_notice(
                    link=self.name,
                    record_instance=facts.instance_id,
                    record_sequence=int(record["sequence"]),
                    kind=str(record["kind"]),
                    dispatch_id=_text(record.get("dispatch_id")),
                    transition_id=_text(record.get("transition_id")),
                    at=now,
                    document=record,
                )
            if head is not None:
                self._raise_record_head(head)

    def _raise_record_head(self, head: int) -> None:
        """Keep *head* as the last record sequence the host has seen, if it is beyond the one
        kept, which is read again in the caller's transaction: a read on another thread that
        answered earlier never lowers it (only :meth:`rebase` does)."""
        if head > self._store.link_state(self.name).last_record_sequence:
            self._store.set_record_sequence(self.name, head)

    def _fail(
        self, problem: str, document: Mapping[str, Any], *, unknown_to_host: bool
    ) -> NoReturn:
        first = self._integrity is None
        if first:
            self._integrity = problem
            self._unknown_to_host = unknown_to_host
        self.mark_down()
        if first and self.on_integrity is not None:
            self.on_integrity(self.name, problem, document, unknown_to_host)
        raise LinkIntegrityError(problem)


class LauncherLink(CheckedLink):
    """Hello, lease, commands and the launcher's facts, as the host keeps them.

    Every command is recorded with the link's next sequence number and the launcher's epoch
    before it is sent (intent before effect, section 8.6); a lost answer is asked for by the
    command's id before anything else is sent. A ``start`` is recorded with the digests of its
    prompt and tokens only: the prompt stays in the task's row until the dispatch has it, and
    the tokens are never stored. The launcher's record is checked at every hello and read
    (:class:`CheckedLink`), its admissions and gate refusals kept as notices. From R3 a command
    can be recorded in the caller's transaction (:meth:`record`), and a terminal's output and
    screen are read without holding up commands (:meth:`terminal_output`,
    :meth:`terminal_screen`).
    """

    def __init__(self, client: LinkClient, clock: HostClock, store: AuthorityStore) -> None:
        super().__init__("launcher", LAUNCHER_PREFIX, client, clock, store)

    @property
    def claude_code(self) -> str | None:
        """The Claude Code version the launcher runs, from its hello."""
        versions = self.facts.document.get("versions") if self.facts else None
        value = versions.get("claude_code") if isinstance(versions, dict) else None
        return value if isinstance(value, str) else None

    def qualified(self, mode: str = "print") -> bool:
        """Whether the launcher holds a qualification record for *mode* on its pinned Claude
        Code version, so real briefs may run there (D32)."""
        if self.facts is None:
            return False
        records = self.facts.document.get("qualification")
        if not isinstance(records, list):
            return False
        return any(
            isinstance(record, dict)
            and record.get("mode") == mode
            and record.get("claude_code") == self.claude_code
            and record.get("qualified") is True
            for record in records
        )

    @property
    def worker_skill(self) -> WorkerSkillFacts | None:
        """The launcher's worker skill (R2 section 7.2: its scope, release revision, invocation
        form and newest engagement plugins), from its hello; ``None`` for a launcher that
        reports none, as R1a's, or an account that cannot be read, which the host treats as
        scope ``off``: it then registers nothing and lists no skill."""
        found = self.facts.document.get("worker_skill") if self.facts else None
        if found is None:
            return None
        try:
            return WorkerSkillFacts.from_dict(found)
        except ValueError:
            return None

    def context(
        self, session_id: str | None, *, as_is: bool = False, engagement: str | None = None
    ) -> dict[str, Any]:
        """``GET /l1/context?session=``: the effective context and, for an existing session,
        its history head, for a decision document (section 6.4); *as_is*, the head of its
        transcript as it is, read without recording, for an adoption's document (section
        8.4 step 8); *engagement*, that engagement's worker plugin as the launcher hashes it
        now (R2 section 8.1: ``skills`` and ``skill_problems``)."""
        query = {} if session_id is None else {"session": session_id}
        if as_is:
            query["as_is"] = "1"
        if engagement is not None:
            query["engagement"] = engagement
        path = f"{LAUNCHER_CONTEXT_PATH}?{urlencode(query)}" if query else LAUNCHER_CONTEXT_PATH
        reply = self.exchange("GET", path)
        if reply.status != 200:
            raise LinkRefusedError(
                f"the launcher refused the context ({reply.status})",
                reply.status,
                error_code(reply.document),
            )
        return reply.document

    def state(
        self,
        *,
        after: int = 0,
        limit: int = 100,
        dispatch_id: str | None = None,
        transition_id: str | None = None,
        since: str | None = None,
    ) -> dict[str, Any]:
        """``GET /l1/state``: the launcher's record, as a stream, filtered as given."""
        query = {
            "after": str(after) if after else None,
            "limit": str(limit),
            "dispatch": dispatch_id,
            "transition": transition_id,
            "since": since,
        }
        pairs = [(key, value) for key, value in query.items() if value is not None]
        reply = self.exchange("GET", f"{LAUNCHER_STATE_PATH}?{urlencode(pairs)}")
        if reply.status != 200 or not isinstance(reply.document.get("records"), list):
            raise LinkError(f"the launcher did not answer its record ({reply.status})")
        self._observe(reply.document)
        return reply.document

    def terminal_output(
        self, terminal_id: str, offset: int, wait_seconds: int = 0
    ) -> dict[str, Any]:
        """``GET /l1/terminals/<id>/output?offset=&wait=`` (R3 section 6.1): the terminal's
        output from *offset*, the launcher waiting up to *wait_seconds* (at most 25) for a byte
        at or after it, as a long read (:meth:`CheckedLink.long_read`). A refusal raises
        :class:`TerminalReadRefusedError` with the launcher's status, code and message: ``410
        cursor_expired`` for an expired offset once no screen snapshot can stand for the bytes
        it missed (the message names the offset to read on from), ``400 invalid_request`` for
        an offset past the output's end, ``404`` for a terminal the launcher does not serve
        (only the live one and the last that ended)."""
        check_non_negative_int(offset, "offset")
        wait = min(max(wait_seconds, 0), MAX_WAIT_SECONDS)
        path = join_path(LAUNCHER_TERMINALS_PATH, terminal_id, TERMINAL_OUTPUT)
        query = urlencode({"offset": str(offset), "wait": str(wait)})
        return self._terminal_read(f"{path}?{query}", terminal_id, "output", wait)

    def terminal_screen(self, terminal_id: str) -> dict[str, Any]:
        """``GET /l1/terminals/<id>/screen`` (R3 section 6.1): the terminal's screen snapshot
        and the offset it reproduces, as a long read the launcher does not hold; ``409
        terminal_unavailable`` once the terminal's screen model failed."""
        path = join_path(LAUNCHER_TERMINALS_PATH, terminal_id, TERMINAL_SCREEN)
        return self._terminal_read(path, terminal_id, "screen", 0)

    def _terminal_read(self, path: str, terminal_id: str, what: str, wait: int) -> dict[str, Any]:
        reply = self.long_read(path, wait_seconds=wait)
        if reply.status != 200:
            raise TerminalReadRefusedError.of(
                f"the launcher refused terminal {terminal_id}'s {what} ({reply.status})", reply
            )
        if reply.document.get("terminal_id") != terminal_id:
            raise LinkError(f"the launcher answered for another terminal than {terminal_id}")
        return reply.document

    def send(
        self, kind: LauncherCommandKind, payload: dict[str, Any]
    ) -> tuple[LauncherCommand, CommandReceipt | None]:
        """Record and send one command; the receipt is ``None`` when the answer was lost."""
        self._refuse_if_failed()
        if self.facts is None:
            self.hello()
        command = self.record(kind, payload, command_id=new_id())
        return command, self.resend(command)

    def record(
        self, kind: LauncherCommandKind, payload: dict[str, Any], *, command_id: str
    ) -> LauncherCommand:
        """Record one command under *command_id*, with the link's next sequence number and the
        launcher's epoch, in the caller's store transaction (in one of its own outside one),
        and return it for :meth:`resend` once that transaction has committed. Refused while an
        integrity failure is open (:class:`LinkIntegrityError`) and before the first hello
        (:class:`LinkError`), so a caller that checked the link first finds nothing refused
        here, unless the link failed in between."""
        self._refuse_if_failed()
        facts = self.facts
        if facts is None:
            raise LinkError("the launcher link has had no hello yet")
        stamp = HostClockStamp.from_dict(self.clock_stamp())
        built: list[LauncherCommand] = []

        def document_for(sequence: int) -> dict[str, Any]:
            command = LauncherCommand(command_id, sequence, facts.epoch, kind, payload, stamp)
            built.append(command)
            return recorded_form(command)

        with self._store.transaction():
            self._store.insert_command(
                command_id, "launcher", facts.epoch, kind.value, document_for, utc_now()
            )
        return built[0]

    def resend(self, command: LauncherCommand) -> CommandReceipt | None:
        """Send a recorded command (again: same id, same sequence); ``None`` when the answer
        was lost."""
        try:
            reply = self.exchange("POST", LAUNCHER_COMMANDS_PATH, command.to_dict())
        except LinkError:
            return None
        if reply.status != 200:
            return None
        return self._receipt(command.command_id, reply.document)

    def dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        """``GET /l1/dispatches/<id>``: the launcher's record of one dispatch (its grant, start
        and outcome), or ``None`` when it never opened it."""
        reply = self.exchange("GET", join_path(LAUNCHER_DISPATCHES_PATH, dispatch_id))
        if reply.status == 404:
            return None
        found = reply.document.get("dispatch")
        if reply.status != 200 or not isinstance(found, dict):
            raise LinkError(f"the launcher did not answer for dispatch {dispatch_id}")
        if found.get("kind") == "tombstone":
            return None  # never opened, and since the reconciliation read never will be
        return found

    def reconcile_dispatch(self, dispatch_id: str) -> dict[str, Any]:
        """``GET /l1/dispatches/<id>?reconcile=1``: the launcher's record of one dispatch
        for a reconciliation (section 8.6). An id it never opened is tombstoned there in the
        same transaction, so an opening still in flight is refused, and answered with state
        ``never_opened``."""
        path = join_path(LAUNCHER_DISPATCHES_PATH, dispatch_id) + "?reconcile=1"
        reply = self.exchange("GET", path)
        found = reply.document.get("dispatch")
        if reply.status != 200 or not isinstance(found, dict):
            raise LinkError(
                f"the launcher did not answer the reconciliation of dispatch {dispatch_id} "
                f"({reply.status})"
            )
        return found

    def transition(self, transition_id: str) -> dict[str, Any]:
        """``GET /l1/transitions/<id>``: the launcher's record of a transition, its drain's
        state (``applying``, applied with its exits, refused, revoked, or ``not_received``,
        which releases nothing) and its activation's facts (section 8.4 step 6)."""
        reply = self.exchange("GET", join_path(LAUNCHER_TRANSITIONS_PATH, transition_id))
        found = reply.document.get("transition")
        if reply.status != 200 or not isinstance(found, dict):
            raise LinkError(f"the launcher did not answer for transition {transition_id}")
        return found

    def extension(self, decision_id: str) -> dict[str, Any]:
        """``GET /l1/extensions/<decision id>``: an extension's one outcome at the launcher
        (``not_received`` when it never got it)."""
        reply = self.exchange("GET", join_path(LAUNCHER_EXTENSIONS_PATH, decision_id))
        found = reply.document.get("extension")
        if reply.status != 200 or not isinstance(found, dict):
            raise LinkError(f"the launcher did not answer for extension {decision_id}")
        return found

    def command_status(self, command_id: str) -> CommandReceipt | None:
        """``GET /l1/commands/<id>``: the launcher's receipt for a command, if it has one."""
        reply = self.exchange("GET", join_path(LAUNCHER_COMMANDS_PATH, command_id))
        if reply.status == 404:
            return None
        if reply.status != 200:
            raise LinkError(f"the launcher did not answer for command {command_id}")
        return self._receipt(command_id, reply.document)

    def _receipt(self, command_id: str, document: dict[str, Any]) -> CommandReceipt:
        try:
            receipt = CommandReceipt.from_dict(document.get("receipt"))
        except ValueError as exc:
            raise LinkError(f"the launcher's receipt is invalid: {exc}") from None
        if receipt.command_id != command_id:
            raise LinkError("the launcher answered for another command")
        with self._store.transaction():
            self._store.record_receipt(command_id, receipt.to_dict(), utc_now())
        return receipt


# R3 (section 6.1): the commands whose ``payload.start`` holds a terminal start's tokens.
TERMINAL_START_KINDS = frozenset({LauncherCommandKind.TERMINAL_START, LauncherCommandKind.SET_MODE})
_TOKENS = frozenset({"exec_token", "control_token"})


def recorded_form(command: LauncherCommand) -> dict[str, Any]:
    """A command as the host's record keeps it: a ``start``'s prompt and tokens as digests; a
    terminal start's tokens (a ``terminal_start``'s, an interactive ``set_mode``'s
    ``payload.start``) as ``exec_token_sha256`` and ``control_token_sha256``, in their places;
    a ``terminal_input``'s bytes as ``data_sha256`` and ``data_bytes``, as a prompt's are kept.
    Every other command is kept as sent, and the command itself is never changed."""
    document = command.to_dict()
    payload = command.payload
    if command.kind is LauncherCommandKind.START:
        prompt_bytes = _decoded(payload.get("prompt"))
        document["payload"] = {
            "dispatch_id": payload.get("dispatch_id"),
            "prompt_sha256": _bytes_digest(prompt_bytes),
            "prompt_bytes": None if prompt_bytes is None else len(prompt_bytes),
            "exec_token_sha256": _digest(payload.get("exec_token")),
            "control_token_sha256": _digest(payload.get("control_token")),
        }
    elif command.kind in TERMINAL_START_KINDS and isinstance(payload.get("start"), Mapping):
        document["payload"] = {**payload, "start": _start_form(payload["start"])}
    elif command.kind is LauncherCommandKind.TERMINAL_INPUT and "data" in payload:
        data = _decoded(payload["data"])
        kept = {key: value for key, value in payload.items() if key != "data"}
        document["payload"] = {
            **kept,
            "data_sha256": _bytes_digest(data),
            "data_bytes": None if data is None else len(data),
        }
    return document


def _start_form(start: Mapping[str, Any]) -> dict[str, Any]:
    """A terminal start as recorded: each token as its digest, in its place."""
    form: dict[str, Any] = {}
    for key, value in start.items():
        if key in _TOKENS:
            form[f"{key}_sha256"] = _digest(value)
        else:
            form[key] = value
    return form


def _decoded(value: object) -> bytes | None:
    """Standard base64 text as its bytes; ``None`` for anything else."""
    if not isinstance(value, str):
        return None
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        return None


def _bytes_digest(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _digest(value: object) -> str | None:
    return hashlib.sha256(value.encode("utf-8")).hexdigest() if isinstance(value, str) else None


def record_problem(state: LinkState, facts: LinkFacts, *, record: bool) -> tuple[str | None, bool]:
    """Section 8.6's record integrity for a component's hello against what the host kept:
    the problem, if any, and whether it is a command the host has no record of (row 6)."""
    commands = _count(facts.document.get("last_command_sequence"))
    if commands is not None and commands > state.last_sequence_sent:
        return (
            f"the {state.link} reports command sequence {commands}, beyond the "
            f"{state.last_sequence_sent} the host recorded (a restored host store)",
            True,
        )
    if not record:
        return None, False
    if state.instance_id is not None and facts.instance_id != state.instance_id:
        return (
            f"the {state.link}'s record instance changed from {state.instance_id} to "
            f"{facts.instance_id}",
            False,
        )
    head = _count(facts.document.get("last_record_sequence"))
    if head is not None and head < state.last_record_sequence:
        return (
            f"the {state.link}'s record went back to sequence {head}; the host had seen "
            f"{state.last_record_sequence}",
            False,
        )
    return None, False


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


# --- the capsule's launcher facts (R2 sections 6.5, 8.1) ---------------------------------------


def executor_report(outcome: Mapping[str, Any] | None) -> ExecutorReport | None:
    """The executor report of an ended dispatch, from the launcher's outcome: its ``result``
    summary (the final ``result`` line's fields) and its ``exit_code``; ``None`` when the run
    left no ``result`` line. Values the record does not carry, or carries malformed, are
    ``None``; denials go by tool name as the launcher counted them, and a launcher before R2,
    which reported only their number, has them counted unattributed. Never raises."""
    found = None if outcome is None else outcome.get("result")
    if not isinstance(found, Mapping):
        return None
    counts: dict[str, int] = {}
    listed = found.get("denials_by_tool")
    if isinstance(listed, list):
        for item in listed:
            count = _count(item.get("count")) if isinstance(item, Mapping) else None
            if not count:
                continue
            name = item.get("tool_name")
            key = name if isinstance(name, str) else ""
            counts[key] = counts.get(key, 0) + count
    else:
        total = _count(found.get("permission_denials"))
        if total:
            counts[""] = total
    status = None if outcome is None else outcome.get("exit_code")
    reason = found.get("terminal_reason")
    return ExecutorReport(
        exit_status=status if isinstance(status, int) and not isinstance(status, bool) else None,
        terminal_reason=reason
        if isinstance(reason, str) and 0 < len(reason) <= MAX_TERMINAL_REASON
        else None,
        num_turns=_count(found.get("num_turns")),
        duration_ms=_count(found.get("duration_ms")),
        permission_denials=fold_denials(counts),
    )


def worker_skill_labels(
    evidence: object,
) -> tuple[str, SkillLabel, SkillLabel, SkillLabel] | None:
    """The worker skill's evidence a dispatch's record holds once its process ended (the
    launcher's ``worker_skill``): the install id the run carried and its three labels,
    *installed*, *selected* and *invoked*; ``None`` when the run carried no worker plugin or
    the evidence is malformed (a label outside section 8.1's, *invoked* ``unverified``)."""
    if not isinstance(evidence, Mapping):
        return None
    install_id = evidence.get("install_id")
    labels: list[SkillLabel] = []
    for name in ("installed", "selected", "invoked"):
        try:
            labels.append(SkillLabel(str(evidence.get(name))))
        except ValueError:
            return None
    if not is_uuid(install_id) or labels[2] is SkillLabel.UNVERIFIED:
        return None
    return str(install_id), labels[0], labels[1], labels[2]


def intake_worker_skill(
    facts: WorkerSkillFacts | None,
    registered: SkillInstallation | None,
    requested: WorkerSkillMode = WorkerSkillMode.LOADED,
) -> WorkerSkillEvidence:
    """How the worker skill reaches a task taken in now (R2 section 6.5): ``disabled`` when the
    launcher loads none (scope ``off``, a launcher without worker skills, or one whose account
    cannot be read) or the engagement has no worker skill registered; otherwise *requested*
    (``loaded``, or ``quoted``), with the registered install id. The labels come at
    settlement."""
    if facts is None or facts.scope is WorkerSkillScope.OFF or registered is None:
        return WorkerSkillEvidence()
    return WorkerSkillEvidence(requested, registered.install_id)


def grant_skill_fields(
    facts: WorkerSkillFacts | None,
    registered: SkillInstallation | None,
    worker_skill: WorkerSkillEvidence,
    *,
    worker_reports: bool,
) -> dict[str, Any]:
    """The four worker skill fields of an ``open_dispatch`` grant (R2 section 7.2), for a
    launcher that reports a worker skill; none for one that does not, whose grant stays R1a's.
    The engagement's registration is the one in force at the commitment, none under scope
    ``off``."""
    if facts is None:
        return {}
    current = None if facts.scope is WorkerSkillScope.OFF else registered
    return {
        "worker_reports": worker_reports,
        "worker_skill": worker_skill.mode,
        "engagement_skill_install_id": None if current is None else current.install_id,
        "plugin_dir": None if current is None else current.path,
    }


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


# --- the launcher's terminals (R3 section 6.1) ----------------------------------------------------

_TERMINAL_KEYS = frozenset(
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
_OWNERS = frozenset(owner.value for owner in WriterOwner)
_ANSWER_KEYS = frozenset({"queued", "written", "dropped", "failed"})
_SCREEN_KEYS = frozenset({"unhandled", "strings", "dropped_marks", "failed", "snapshots"})
_SNAPSHOT_KEYS = frozenset({"taken", "scrollback_trimmed", "attributes_dropped", "text_dropped"})
_WITH_PROCESS = frozenset({RunState.RUNNING, RunState.EXITED})


@dataclass(frozen=True, slots=True)
class LauncherTerminal:
    """One terminal's facts as the launcher's record states them (:func:`read_terminal`): the
    terminal and its executor dispatch, the session and selection it was started for, its
    process's incarnation (none while it starts, nor for a start that failed before the
    process existed), its writer, its run, its window size, whether its cgroup was found empty
    once the run was over (``None`` until then, or when not observed), the bytes refused per
    writer owner, its answers' counts and its screen model's."""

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
    answers: Mapping[str, int]
    screen: Mapping[str, Any]

    @property
    def over(self) -> bool:
        """Whether its run is over: exited, ended, or its start failed."""
        return self.run.state.is_final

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
        """The facts' wire form, as the launcher writes it."""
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
            "answers": dict(self.answers),
            "screen": {**self.screen, "snapshots": dict(self.screen["snapshots"])},
        }


def read_terminal(value: object) -> LauncherTerminal:
    """A terminal's facts, from the launcher's record or its hello, read strictly: exactly
    their fourteen keys, each of its form, and the rules between them. A starting terminal has
    no process yet and a running or exited one has; the window is within the screen model's
    bounds; whether the cgroup was found empty is known only once the run is over; the refused
    bytes are counted for each writer owner; no snapshot step is counted more often than
    snapshots were taken, and the text is given up only with the attributes. ``ValueError``
    says what is wrong."""
    what = "terminal"
    document = require_object(value, what)
    require_exact_keys(document, _TERMINAL_KEYS, what)
    revision = read_int(document, "selection_revision", what)
    if revision < 1:
        raise ValueError(f"{what}.selection_revision must be an integer of at least 1")
    found = document["process"]
    process = None if found is None else ProcessIncarnation.from_dict(found)
    run = TerminalRun.from_dict(read_object(document, "run", what))
    if run.state is RunState.STARTING and process is not None:
        raise ValueError("a starting terminal has no process yet")
    if run.state in _WITH_PROCESS and process is None:
        raise ValueError(f"a terminal whose run is {run.state} has its process")
    rows = read_int(document, "rows", what)
    cols = read_int(document, "cols", what)
    if not window_fits(rows, cols):
        raise ValueError(f"{what}'s window must be within the screen model's bounds")
    empty = document["cgroup_empty"]
    if empty is not None and (not isinstance(empty, bool) or not run.state.is_final):
        raise ValueError(f"{what}.cgroup_empty is a boolean, known once the run is over")
    return LauncherTerminal(
        terminal_id=read_uuid(document, "terminal_id", what),
        exec_dispatch_id=read_uuid(document, "exec_dispatch_id", what),
        claude_session_id=read_uuid(document, "claude_session_id", what),
        selection_revision=revision,
        fresh=read_bool(document, "fresh", what),
        process=process,
        writer=WriterState.from_dict(read_object(document, "writer", what)),
        run=run,
        rows=rows,
        cols=cols,
        cgroup_empty=empty,
        refused_bytes=_counts(document, "refused_bytes", _OWNERS, what),
        answers=_counts(document, "answers", _ANSWER_KEYS, what),
        screen=_screen(read_object(document, "screen", what)),
    )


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


@dataclass(frozen=True, slots=True)
class LauncherTerminals:
    """The launcher's terminals as a :class:`TerminalFollower` last read them, replaced whole:
    the live terminal (its run not over) and the last one whose run was over, with the
    instance of the launcher's record and the sequence they are read up to, and how many times
    the follower seeded from a hello (at its first read, and again after each rebase of the
    launcher's record)."""

    instance_id: str
    cursor: int
    seeds: int
    live: LauncherTerminal | None
    last_ended: LauncherTerminal | None

    def terminal(self, terminal_id: str) -> LauncherTerminal | None:
        """The live or the last ended terminal, if *terminal_id* names one of them."""
        for found in (self.live, self.last_ended):
            if found is not None and found.terminal_id == terminal_id:
                return found
        return None


# Called with the new snapshot, the page's ``turn`` record entries (whole, in their order) and
# the terminals whose runs the page saw end; a raise hands the same page again at the next read.
PageListener = Callable[
    [LauncherTerminals, tuple[Mapping[str, Any], ...], tuple[LauncherTerminal, ...]], None
]


class TerminalFollower:
    """Follows the launcher's record for its terminals, on a thread ``orbital-host-terminals``.

    It seeds from the link's hello: its ``terminal`` facts, which the launcher reads after its
    record's head, and that head, ``last_record_sequence``. It seeds at its first read and
    again after each rebase of the launcher's record: when the link counts another rebase
    (:attr:`CheckedLink.rebases`), or its hello names another record instance; a page read
    while a rebase came is dropped, and a seed follows at once. While the link has an
    integrity failure open it reads nothing and keeps what it has. A launcher
    that restarted keeps its record, so the follower reads on from its cursor and misses
    nothing in between.

    It reads the record from its cursor every *interval* seconds, and at once again after a
    seed or a full page. Each page is applied whole: each terminal it names takes its latest
    facts there, unless they would move it back (its run's state only stays or moves on, by
    the run's own rule, and its writer's generation never falls); the live terminal and the
    last ended one are kept, by the sequence of their latest records, and older ones dropped;
    and the snapshot is replaced once *on_page* had it, with the page's ``turn`` record entries
    and the terminals whose runs the page saw end. *on_page* has each seed too, with no
    records. A raise from *on_page* leaves the cursor and the snapshot as they were, so the
    same page comes again at the next read. A link error keeps the last snapshot, and a
    terminal whose facts cannot be read is logged and passed over.
    """

    def __init__(
        self,
        link: LauncherLink,
        on_page: PageListener,
        interval: float = FOLLOW_INTERVAL_SECONDS,
    ) -> None:
        self._link = link
        self._on_page = on_page
        self._interval = interval
        self._snapshot: LauncherTerminals | None = None
        self._held: dict[str, tuple[int, LauncherTerminal]] = {}
        self._rebases = 0
        self._problem: str | None = None
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def snapshot(self) -> LauncherTerminals | None:
        """The terminals as last read; ``None`` until the first seed."""
        return self._snapshot

    def start(self) -> None:
        """Start the follower's thread, which reads at once."""
        if self._thread is not None:
            raise RuntimeError("the terminal follower has started already")
        self._thread = threading.Thread(
            target=self._run, name="orbital-host-terminals", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the thread once its current read is done."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def poll(self) -> bool:
        """One read: a seed when one is due, else the record's next page from the cursor;
        ``True`` when the next read is due at once (after a seed, a full page, or a page read
        while a rebase came). One caller at a time: the follower's thread, or a test that
        never starts it."""
        link = self._link
        try:
            problem = link.integrity_problem
            if problem is not None:
                raise LinkIntegrityError(problem)
            rebases = link.rebases
            facts = link.facts if link.facts is not None else link.hello()
            snapshot = self._snapshot
            if (
                snapshot is None
                or rebases != self._rebases
                or facts.instance_id != snapshot.instance_id
            ):
                return self._seed(facts, rebases)
            page = link.state(after=snapshot.cursor, limit=FOLLOW_PAGE)
        except LinkError as exc:
            self._note(f"the launcher's record was not read: {exc}")
            return False
        if link.rebases != rebases:
            return True  # the page may be the rebased record's: seed from it instead
        return self._apply(snapshot, page["records"])

    def _seed(self, facts: LinkFacts, rebases: int) -> bool:
        """Take the hello's terminal facts and record head as the snapshot, the link having
        counted *rebases*."""
        head = _count(facts.document.get("last_record_sequence"))
        if head is None:
            self._note("the launcher's hello names no record sequence")
            return False
        held: dict[str, tuple[int, LauncherTerminal]] = {}
        found = facts.document.get("terminal")
        if found is not None:
            try:
                terminal = read_terminal(found)
            except ValueError as exc:
                self._note(f"the launcher's hello holds unreadable terminal facts: {exc}")
            else:
                held[terminal.terminal_id] = (head, terminal)
        seeds = 1 if self._snapshot is None else self._snapshot.seeds + 1
        if not self._publish(_snapshot_of(held, facts.instance_id, head, seeds), held, (), ()):
            return False
        self._rebases = rebases
        return True

    def _apply(self, snapshot: LauncherTerminals, records: list[Any]) -> bool:
        """Apply one page over the snapshot; ``True`` when it was full."""
        cursor = snapshot.cursor
        held = dict(self._held)
        over_before = {key for key, (_, found) in held.items() if found.over}
        changed: set[str] = set()
        turns: list[Mapping[str, Any]] = []
        for record in records:
            sequence = _count(record.get("sequence")) if isinstance(record, dict) else None
            if sequence is None or sequence <= cursor:
                self._note(f"the launcher's record gave a malformed entry after sequence {cursor}")
                return False
            cursor = sequence
            if record.get("kind") == TURN_RECORD:
                turns.append(record)
                continue
            if record.get("kind") != TERMINAL_RECORD:
                continue
            try:
                terminal = read_terminal(record.get("detail"))
            except ValueError as exc:
                self._note(
                    f"the launcher's record entry {sequence} holds unreadable terminal facts: {exc}"
                )
                continue
            previous = held.get(terminal.terminal_id)
            if previous is None or _follows(previous[1], terminal):
                held[terminal.terminal_id] = (sequence, terminal)
                changed.add(terminal.terminal_id)
        if not records:
            return False
        ended = tuple(
            pair[1]
            for pair in sorted(
                (held[key] for key in changed if held[key][1].over and key not in over_before),
                key=_sequence,
            )
        )
        kept = _kept(held)
        new = _snapshot_of(kept, snapshot.instance_id, cursor, snapshot.seeds)
        return self._publish(new, kept, tuple(turns), ended) and len(records) >= FOLLOW_PAGE

    def _publish(
        self,
        snapshot: LauncherTerminals,
        held: dict[str, tuple[int, LauncherTerminal]],
        turns: tuple[Mapping[str, Any], ...],
        ended: tuple[LauncherTerminal, ...],
    ) -> bool:
        """Hand *snapshot* to the listener, then take it; ``False`` when the listener raised."""
        try:
            self._on_page(snapshot, turns, ended)
        except Exception:  # the same page comes again at the next read; each failure is logged
            LOG.exception("the terminal follower's listener failed")
            return False
        self._held = held
        self._snapshot = snapshot
        self._problem = None
        return True

    def _note(self, problem: str) -> None:
        """Log *problem*, once until a page or a seed is taken."""
        if problem != self._problem:
            self._problem = problem
            LOG.warning("%s", problem)

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                again = self.poll()
            except Exception:  # the follower keeps running; each failure is logged
                LOG.exception("the terminal follower's read failed")
                again = False
            if not again and self._stopping.wait(self._interval):
                return


def _follows(previous: LauncherTerminal, current: LauncherTerminal) -> bool:
    """Whether *current* may take *previous*'s place: its run's state the same or a following
    one by the run's own rule, and its writer's generation not below."""
    state = current.run.state is previous.run.state or current.run.follows(previous.run)
    return state and current.writer.generation >= previous.writer.generation


def _kept(
    held: Mapping[str, tuple[int, LauncherTerminal]],
) -> dict[str, tuple[int, LauncherTerminal]]:
    """The live terminal and the last ended one, by the sequence of their latest records."""
    live = max((pair for pair in held.values() if not pair[1].over), key=_sequence, default=None)
    ended = max((pair for pair in held.values() if pair[1].over), key=_sequence, default=None)
    return {pair[1].terminal_id: pair for pair in (live, ended) if pair is not None}


def _sequence(pair: tuple[int, LauncherTerminal]) -> int:
    return pair[0]


def _snapshot_of(
    held: Mapping[str, tuple[int, LauncherTerminal]], instance_id: str, cursor: int, seeds: int
) -> LauncherTerminals:
    """The snapshot of *held*, which holds at most one live terminal and one ended one."""
    live = next((found for _, found in held.values() if not found.over), None)
    ended = next((found for _, found in held.values() if found.over), None)
    return LauncherTerminals(instance_id, cursor, seeds, live, ended)
