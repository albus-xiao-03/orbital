"""The agent gateway's HTTP server: R1's address, the open engagement's coordinator credential."""

from __future__ import annotations

import logging

from orbital_core.bridges.reports.utils import DEFAULT_MAX_WAITERS
from orbital_core.bridges.server.json_request_handler import JsonHttpServer
from orbital_core.host.agent_request_handler import AgentRequestHandler
from orbital_core.host.session_authority import SessionAuthority
from orbital_core.host.utils import GatewayLimiter


class AgentServer(JsonHttpServer):
    """Serves ``/v1/`` and ``/v2/`` for Codex on the agent address (127.0.0.1:8765 by default).

    Its key is the open engagement's live coordinator credential, replaced as the authority
    creates, rotates or closes it; with no engagement open every request is refused ``401``.
    Its :attr:`limiter` bounds the requests in progress (R2 section 6.6), *max_waiters* the
    event reads waiting per credential.
    """

    def __init__(
        self,
        address: tuple[str, int],
        authority: SessionAuthority,
        *,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        max_waiters: int = DEFAULT_MAX_WAITERS,
    ) -> None:
        self.authority = authority
        self.limiter = GatewayLimiter(max_waiters)
        super().__init__(
            address,
            AgentRequestHandler,
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
        )
        authority.on_key_change(self.set_authenticator)
