"""The host service's link to the executor (``/x1/``, executor key; plan R1a section 7.4)."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.models.executor_command import ExecutorCommand, ExecutorCommandKind
from orbital_core.bridges.models.launcher_command import CommandReceipt, HostClockStamp
from orbital_core.bridges.models.utils import new_id, utc_now
from orbital_core.bridges.utils import (
    EXECUTOR_COMMANDS_PATH,
    EXECUTOR_PREFIX,
    EXECUTOR_STATE_PATH,
    join_path,
)
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.utils import ComponentLink, HostClock, LinkClient, LinkError, LinkFacts


class ExecutorLink(ComponentLink):
    """Hello, lease, the tool commands and the executor's state, as the host keeps them.

    Every command is recorded with the link's next sequence number and the executor's epoch
    before it is sent (intent before effect, section 8.6); a lost answer is asked for by the
    command's id before anything else is sent. A command carries token digests only, never a
    token.
    """

    def __init__(self, client: LinkClient, clock: HostClock, store: AuthorityStore) -> None:
        super().__init__("executor", EXECUTOR_PREFIX, client, clock)
        self._store = store

    def hello(self) -> LinkFacts:
        facts = super().hello()
        with self._store.transaction():
            self._store.update_link(
                "executor",
                instance_id=facts.instance_id,
                epoch=facts.epoch,
                at=utc_now(),
                document=facts.document,
            )
        return facts

    @property
    def tools_available(self) -> bool:
        """Whether the executor said, in its last hello, that it serves dispatches (its
        worker profile holds or its test profile is set, and its cgroup is usable)."""
        tools = self.facts.document.get("tools") if self.facts else None
        return isinstance(tools, dict) and tools.get("available") is True

    def send(
        self, kind: ExecutorCommandKind, payload: dict[str, Any]
    ) -> tuple[ExecutorCommand, CommandReceipt | None]:
        """Record and send one command; the receipt is ``None`` when the answer was lost."""
        facts = self.facts if self.facts is not None else self.hello()
        command_id = new_id()
        stamp = HostClockStamp.from_dict(self.clock_stamp())
        built: list[ExecutorCommand] = []

        def document_for(sequence: int) -> dict[str, Any]:
            command = ExecutorCommand(command_id, sequence, facts.epoch, kind, payload, stamp)
            built.append(command)
            return command.to_dict()

        with self._store.transaction():
            self._store.insert_command(
                command_id, "executor", facts.epoch, kind.value, document_for, utc_now()
            )
        command = built[0]
        return command, self.resend(command)

    def resend(self, command: ExecutorCommand) -> CommandReceipt | None:
        """Send a recorded command (again: same id, same sequence); ``None`` when the answer
        was lost."""
        try:
            reply = self.exchange("POST", EXECUTOR_COMMANDS_PATH, command.to_dict())
        except LinkError:
            return None
        if reply.status != 200:
            return None
        return self._receipt(command.command_id, reply.document)

    def command_status(self, command_id: str) -> CommandReceipt | None:
        """``GET /x1/commands/<id>``: the executor's receipt for a command, if it has one
        (``None``: never received). Raises :class:`LinkError` when it cannot be asked."""
        reply = self.exchange("GET", join_path(EXECUTOR_COMMANDS_PATH, command_id))
        if reply.status == 404:
            return None
        if reply.status != 200:
            raise LinkError(f"the executor did not answer for command {command_id}")
        return self._receipt(command_id, reply.document)

    def state(
        self,
        *,
        dispatch_id: str | None = None,
        after: int = 0,
        limit: int = 100,
        dispatches: int = 50,
    ) -> dict[str, Any]:
        """``GET /x1/state``: each dispatch's tool tree now and the executor's evidence."""
        query = {
            "dispatch": dispatch_id,
            "after": str(after) if after else None,
            "limit": str(limit),
            "dispatches": str(dispatches),
        }
        pairs = [(key, value) for key, value in query.items() if value is not None]
        reply = self.exchange("GET", f"{EXECUTOR_STATE_PATH}?{urlencode(pairs)}")
        if reply.status != 200 or not isinstance(reply.document.get("dispatches"), list):
            raise LinkError(f"the executor did not answer its state ({reply.status})")
        return reply.document

    def dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        """One dispatch's tool tree as the executor states it, or ``None`` if it has none."""
        found = self.state(dispatch_id=dispatch_id, limit=0)["dispatches"]
        return found[0] if found and isinstance(found[0], dict) else None

    def _receipt(self, command_id: str, document: dict[str, Any]) -> CommandReceipt:
        try:
            receipt = CommandReceipt.from_dict(document.get("receipt"))
        except ValueError as exc:
            raise LinkError(f"the executor's receipt is invalid: {exc}") from None
        if receipt.command_id != command_id:
            raise LinkError("the executor answered for another command")
        with self._store.transaction():
            self._store.record_receipt(command_id, receipt.to_dict(), utc_now())
        return receipt
