"""The relay's ``/r1/`` HTTP server, bound to the sandbox's ``eth0`` address by default."""

from __future__ import annotations

import logging

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.server.json_request_handler import JsonHttpServer
from orbital_core.codex.relay_request_handler import RelayApi, RelayRequestHandler


class RelayServer(JsonHttpServer):
    """Serves ``/r1/`` for the host service's relay link under the relay key."""

    def __init__(
        self,
        address: tuple[str, int],
        relay: RelayApi,
        *,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        authenticator: MessageAuthenticator,
    ) -> None:
        self.relay = relay
        super().__init__(
            address,
            RelayRequestHandler,
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
            authenticator=authenticator,
        )
