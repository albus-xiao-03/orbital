"""The attestation ledger: thread C's mutating commands, as the relay saw them (OD-8, 5.7, 7.5).

The relay's own app-server connection receives thread C's item notifications. For every
``commandExecution`` item that C's model emitted (``source`` ``agent``) in the attested form,
the ledger records an attestation: thread, turn, item, connection incarnation, operation and
the content digest. It is valid from the item's start until C's next request carrying the
call's output (the item's completion) plus 10 s, and never longer than an hour. The host asks
for it by digest before its intake, waiting at most 5 s, and reports its consumption after.
Nothing else yields an attestation: not another thread, not a command a user typed in a shell
(``userShell``), not a Codex process outside the relay's app-server, and not a CLI run that no
model item carries. Silence is never an attestation.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from orbital_core.bridges.models.attestation import Attestation, AttestationState
from orbital_core.bridges.models.utils import is_uuid, utc_now
from orbital_core.codex.relay_store import LedgerEntry, RelayStore
from orbital_core.codex.utils import HEREDOC_FORM, LINE_FORM, read_attested_command

LOG = logging.getLogger(__name__)

ITEM_STARTED = "item/started"
ITEM_COMPLETED = "item/completed"
COMMAND_EXECUTION = "commandExecution"
AGENT_SOURCE = "agent"
# The operations this release attests, and the form each must take (section 7.5): a task, a
# request and R2's reply to a worker's question (R2 section 6.3) carry their text in a
# here-document, a withdrawal is one line. What an attestation can be consumed by: a task, a
# request, the withdrawal of a request, or a reply.
ATTESTED_FORMS: Mapping[str, str] = {
    "delegate": HEREDOC_FORM,
    "propose create": HEREDOC_FORM,
    "propose switch": HEREDOC_FORM,
    "propose withdraw": LINE_FORM,
    "reply": HEREDOC_FORM,
}
BOUND_KINDS = frozenset({"task", "request", "withdrawal", "reply"})
MAX_WAIT_SECONDS = 10.0


class LedgerError(Exception):
    """A consumption report the ledger refuses: *status* ``404`` (unknown) or ``409``."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class AttestationLedger:
    """Records thread C's attestations and answers the host's queries about them."""

    def __init__(
        self,
        store: RelayStore,
        codex_thread_id: str,
        *,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self.codex_thread_id = codex_thread_id
        self._now = now
        self._changed = threading.Condition()

    def observe(
        self, incarnation: str, method: str, params: Mapping[str, Any]
    ) -> Attestation | None:
        """Take one notification from the relay's own app-server connection *incarnation*;
        the attestation it recorded or completed, if any."""
        if method not in (ITEM_STARTED, ITEM_COMPLETED):
            return None
        item = params.get("item")
        turn_id = params.get("turnId")
        if (
            params.get("threadId") != self.codex_thread_id
            or not isinstance(item, Mapping)
            or item.get("type") != COMMAND_EXECUTION
            or item.get("source", AGENT_SOURCE) != AGENT_SOURCE
            or not isinstance(item.get("id"), str)
            or not item["id"].strip()
            or not isinstance(turn_id, str)
            or not turn_id.strip()
        ):
            return None
        if method == ITEM_STARTED:
            return self._started(incarnation, turn_id, item)
        return self._completed(item["id"])

    def _started(
        self, incarnation: str, turn_id: str, item: Mapping[str, Any]
    ) -> Attestation | None:
        command = item.get("command")
        if not isinstance(command, str):
            return None
        read = read_attested_command(command)
        if read is None or ATTESTED_FORMS.get(read.content.operation) != read.form:
            return None
        attestation = Attestation.observed(
            str(uuid.uuid4()),
            self.codex_thread_id,
            turn_id,
            item["id"],
            incarnation,
            read.content,
            self._now(),
        )
        with self._store.transaction():
            recorded = self._store.insert_attestation(attestation)
        if not recorded:
            return None
        LOG.info(
            "attested %s item %s of turn %s (attestation %s)",
            attestation.operation,
            attestation.item_id,
            turn_id,
            attestation.attestation_id,
        )
        with self._changed:
            self._changed.notify_all()
        return attestation

    def _completed(self, item_id: str) -> Attestation | None:
        with self._store.transaction():
            entry = self._store.entry_by_item(self.codex_thread_id, item_id)
            if entry is None or entry.attestation.completed_at is not None:
                return None
            completed = entry.attestation.completed(self._now())
            self._store.update_attestation(completed)
        return completed

    def find(
        self, codex_thread_id: str, digest: str, wait_seconds: float = 0.0
    ) -> Attestation | None:
        """The oldest valid unconsumed attestation of *digest* on the thread, waiting at most
        *wait_seconds* (capped at 10 s) for the relay to observe it."""
        if codex_thread_id != self.codex_thread_id:
            return None
        deadline = time.monotonic() + max(0.0, min(wait_seconds, MAX_WAIT_SECONDS))
        with self._changed:
            while True:
                found = self._valid(digest)
                remaining = deadline - time.monotonic()
                if found is not None or remaining <= 0:
                    return found
                self._changed.wait(remaining)

    def _valid(self, digest: str) -> Attestation | None:
        now = self._now()
        with self._store.transaction():
            self._store.expire(now)
            candidates = self._store.unconsumed(self.codex_thread_id, digest)
        return next((item for item in candidates if item.valid_at(now)), None)

    def entries(self, codex_thread_id: str | None = None, limit: int = 100) -> list[LedgerEntry]:
        """The newest entries, for the operator (through the host)."""
        with self._store.transaction():
            self._store.expire(self._now())
        return self._store.entries(codex_thread_id, limit)

    def consume(self, attestation_id: str, bound_kind: str, bound_id: str) -> LedgerEntry:
        """Record that the host's intake consumed the attestation for *bound_id*; a repeat of
        the same report is answered with the same entry. The host's intake is the authority:
        a report after the validity ended still records the consumption."""
        if bound_kind not in BOUND_KINDS or not is_uuid(bound_id):
            raise LedgerError(
                400, "bound_kind must be task, request, withdrawal or reply, bound_id a UUID"
            )
        with self._store.transaction():
            entry = self._store.entry(attestation_id)
            if entry is None:
                raise LedgerError(404, f"the relay has no attestation {attestation_id}")
            current = entry.attestation
            if current.state is AttestationState.CONSUMED:
                if current.consumed_by == bound_id and entry.bound_kind == bound_kind:
                    return entry
                raise LedgerError(
                    409, f"attestation {attestation_id} was consumed by another {entry.bound_kind}"
                )
            if current.state is AttestationState.EXPIRED:
                LOG.info("attestation %s is reported consumed after it expired", attestation_id)
            consumed = current.consumed(bound_id, self._now())
            self._store.update_attestation(consumed, bound_kind)
        LOG.info("attestation %s consumed by %s %s", attestation_id, bound_kind, bound_id)
        return LedgerEntry(consumed, bound_kind)
