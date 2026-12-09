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
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.models.attestation import Attestation
from orbital_core.bridges.models.utils import parse_time, utc_now
from orbital_core.bridges.utils import CONSUME, RELAY_ATTESTATIONS_PATH, RELAY_PREFIX, join_path
from orbital_core.host.authority_store import AttestationUse, AuthorityStore
from orbital_core.host.launcher_link import CheckedLink
from orbital_core.host.utils import HostClock, LinkClient, LinkError, LinkFacts

ATTESTATION_WAIT_SECONDS = 5.0
# How many of the relay's newest ledger entries each hello compares with the host's record.
LEDGER_CHECKED = 100


class CodexLink(CheckedLink):
    """Hello with the relay, attestations by digest, and consumption reports; the relay's
    consumptions checked at every hello (see the module's text)."""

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
