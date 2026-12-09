"""The host service's link to the launcher (``/l1/``, launcher key; plan R1a section 7.4)."""

from __future__ import annotations

import base64
import hashlib
from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.models.launcher_command import (
    CommandReceipt,
    HostClockStamp,
    LauncherCommand,
    LauncherCommandKind,
)
from orbital_core.bridges.models.utils import new_id, utc_now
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
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.utils import (
    ComponentLink,
    HostClock,
    LinkClient,
    LinkError,
    LinkFacts,
    LinkRefusedError,
    error_code,
)


class LauncherLink(ComponentLink):
    """Hello, lease, commands and the launcher's facts, as the host keeps them.

    Every command is recorded with the link's next sequence number and the launcher's epoch
    before it is sent (intent before effect, section 8.6); a lost answer is asked for by the
    command's id before anything else is sent. A ``start`` is recorded with the digests of its
    prompt and tokens only: the prompt stays in the task's row until the dispatch has it, and
    the tokens are never stored.
    """

    def __init__(self, client: LinkClient, clock: HostClock, store: AuthorityStore) -> None:
        super().__init__("launcher", LAUNCHER_PREFIX, client, clock)
        self._store = store

    def hello(self) -> LinkFacts:
        facts = super().hello()
        with self._store.transaction():
            self._store.update_link(
                "launcher",
                instance_id=facts.instance_id,
                epoch=facts.epoch,
                at=utc_now(),
                document=facts.document,
            )
        return facts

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

    def context(self, session_id: str | None) -> dict[str, Any]:
        """``GET /l1/context?session=``: the effective context and, for an existing session,
        its history head, for a decision document (section 6.4)."""
        path = (
            LAUNCHER_CONTEXT_PATH
            if session_id is None
            else f"{LAUNCHER_CONTEXT_PATH}?session={session_id}"
        )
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
        return reply.document

    def send(
        self, kind: LauncherCommandKind, payload: dict[str, Any]
    ) -> tuple[LauncherCommand, CommandReceipt | None]:
        """Record and send one command; the receipt is ``None`` when the answer was lost."""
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
