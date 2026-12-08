"""The host service's link to the executor (``/x1/``, executor key; plan R1a section 7.4)."""

from __future__ import annotations

from orbital_core.bridges.models.utils import utc_now
from orbital_core.bridges.utils import EXECUTOR_PREFIX
from orbital_core.host.authority_store import AuthorityStore
from orbital_core.host.utils import ComponentLink, HostClock, LinkClient, LinkFacts


class ExecutorLink(ComponentLink):
    """Hello and lease with the executor; its commands (``open_tools`` ...) follow in Phase 2,
    with the executor's side of ``/x1/``."""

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
