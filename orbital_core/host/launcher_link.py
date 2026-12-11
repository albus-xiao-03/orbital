"""The host service's link to the launcher (``/l1/``, launcher key; plan R1a section 7.4).

From R2 it also reads what a dispatch's record establishes for the task's capsule (R2 section
6.5): the executor report from the outcome's ``result`` fields and exit status
(:func:`executor_report`), and the worker skill's three labels (:func:`worker_skill_labels`);
and it states the worker skill a task is taken in with (:func:`intake_worker_skill`).
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable, Mapping
from typing import Any, ClassVar, NoReturn
from urllib.parse import urlencode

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
from orbital_core.bridges.models.skill_installation import SkillInstallation, WorkerSkillFacts
from orbital_core.bridges.models.task_record import SkillLabel, WorkerSkillEvidence
from orbital_core.bridges.models.utils import is_uuid, new_id, utc_now
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode, WorkerSkillScope
from orbital_core.bridges.utils import (
    LAUNCHER_COMMANDS_PATH,
    LAUNCHER_CONTEXT_PATH,
    LAUNCHER_DISPATCHES_PATH,
    LAUNCHER_EXTENSIONS_PATH,
    LAUNCHER_PREFIX,
    LAUNCHER_STATE_PATH,
    LAUNCHER_TRANSITIONS_PATH,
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

# Called with the link's name, the problem, the component's facts and whether it reported a
# command the host has no record of (row 6), once per failure (section 8.6).
IntegrityListener = Callable[[str, str, Mapping[str, Any], bool], None]
# The launcher's records the host keeps as notices before it acts on them (section 8.6).
NOTICE_KINDS = frozenset({"admission", "gate_refused"})


class LinkIntegrityError(LinkError):
    """The component's record is not intact (section 8.6, record integrity): the link
    refuses every exchange until you resolve the ``integrity_failure`` hold it opened."""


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
            if self.RECORD_CHECKED and head is not None and head > state.last_record_sequence:
                self._store.set_record_sequence(self.name, head)
        return facts

    def rebase(self) -> LinkFacts:
        """Your resolution of the link's ``integrity_failure``: the component's record as it
        now is becomes the host's baseline (its instance, its record sequence), and the
        host's next command is numbered after the component's last."""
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
            if head is not None and head > seen:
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
    (:class:`CheckedLink`), its admissions and gate refusals kept as notices.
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

    def send(
        self, kind: LauncherCommandKind, payload: dict[str, Any]
    ) -> tuple[LauncherCommand, CommandReceipt | None]:
        """Record and send one command; the receipt is ``None`` when the answer was lost."""
        self._refuse_if_failed()
        facts = self.facts if self.facts is not None else self.hello()
        command_id = new_id()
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
        command = built[0]
        return command, self.resend(command)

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


def recorded_form(command: LauncherCommand) -> dict[str, Any]:
    """A command as the host's record keeps it: a ``start``'s prompt and tokens as digests."""
    document = command.to_dict()
    if command.kind is not LauncherCommandKind.START:
        return document
    payload = command.payload
    prompt = payload.get("prompt")
    try:
        prompt_bytes = base64.b64decode(prompt, validate=True) if isinstance(prompt, str) else None
    except ValueError:
        prompt_bytes = None
    document["payload"] = {
        "dispatch_id": payload.get("dispatch_id"),
        "prompt_sha256": None if prompt_bytes is None else hashlib.sha256(prompt_bytes).hexdigest(),
        "prompt_bytes": None if prompt_bytes is None else len(prompt_bytes),
        "exec_token_sha256": _digest(payload.get("exec_token")),
        "control_token_sha256": _digest(payload.get("control_token")),
    }
    return document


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
