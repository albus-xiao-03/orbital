"""The host service's link to the relay (``/r1/``, relay key; plan R1a sections 5.7, 8.1).

The relay records, from its own app-server connection on thread C, every mutating command
C's model emitted (an attestation). Before it takes its lock for an intake, the host asks the
relay for the attestation of the request's content digest, waiting at most 5 s; after intake
it reports the consumption by attestation id, idempotently, so the relay's ledger shows it
consumed. Silence is never an attestation.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.models.attestation import Attestation
from orbital_core.bridges.models.utils import utc_now
from orbital_core.bridges.utils import CONSUME, RELAY_ATTESTATIONS_PATH, RELAY_PREFIX, join_path
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.utils import ComponentLink, HostClock, LinkClient, LinkError, LinkFacts

ATTESTATION_WAIT_SECONDS = 5.0


class CodexLink(ComponentLink):
    """Hello with the relay, attestations by digest, and consumption reports."""

    def __init__(self, client: LinkClient, clock: HostClock, store: AuthorityStore) -> None:
        super().__init__("relay", RELAY_PREFIX, client, clock)
        self._store = store

    def hello(self) -> LinkFacts:
        facts = super().hello()
        with self._store.transaction():
            self._store.update_link(
                "relay",
                instance_id=facts.instance_id,
                epoch=facts.epoch,
                at=utc_now(),
                document=facts.document,
            )
        return facts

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
