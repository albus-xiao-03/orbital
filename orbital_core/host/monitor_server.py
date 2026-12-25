"""The monitor interface's HTTP server: ``/m1/`` for ORBITAL Monitor (R3 sections 9 and 11).

It listens on the monitor address (``ORBITAL_HOST_MONITOR_ADDRESS``, ``127.0.0.1:8770`` by
default, D15) and on loopback only: the listener carries operator commands from its first
phase, so a non-loopback address is refused until Phase 12 adds the connection policy. Every
request is verified under the monitor key with the server's own nonce cache. The requests in
progress are bounded (:class:`MonitorLimiter`, D5), and a connection stays open between
requests (``keep_alive``), so :meth:`MonitorServer.close_connections` ends the idle ones at
stop.
"""

from __future__ import annotations

import contextlib
import logging
import platform
import socket
import threading
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.nonce_cache import NonceCache
from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.server.json_request_handler import JsonHttpServer
from orbital_core.host.channel_hub import CHANNELS, ChannelHub
from orbital_core.host.command_ledger import CommandLedger
from orbital_core.host.host_config import is_loopback
from orbital_core.host.messages.channel_page import Channel
from orbital_core.host.messages.hello import (
    CHANNEL_CODEX,
    CHANNEL_EVENTS,
    CHANNEL_STATUS,
    PROTOCOL_VERSION,
    TERMINAL_OUTPUT,
    TERMINAL_SCREEN,
    Hello,
    HostIdentity,
    SandboxEntry,
    Versions,
    envelope,
)
from orbital_core.host.monitor_request_handler import MonitorRequestHandler, TerminalReads

MONITOR_REQUESTS = 16
"""The requests in progress at once."""

MONITOR_RESERVED = 4
"""Of :data:`MONITOR_REQUESTS`, the slots only a request that never waits may take: a command,
hello, the snapshot or a command's outcome, so that commands never wait behind long-polls (D5)."""

MONITOR_WAITERS = 8
"""The reads waiting at once per key, channel reads and terminal output reads together: the app
holds five or more long-polls (status, events, codex and two terminals)."""

CHANNEL_CAPABILITIES = {
    Channel.STATUS: CHANNEL_STATUS,
    Channel.EVENTS: CHANNEL_EVENTS,
    Channel.CODEX: CHANNEL_CODEX,
}
"""Each channel's name among hello's capabilities."""


class HelloSource(Protocol):
    """What hello reports beyond the server's own knowledge, as the links last saw it."""

    def versions(self) -> Versions: ...

    def sandboxes(self) -> tuple[SandboxEntry, ...]: ...


@dataclass(frozen=True, slots=True)
class MonitorSlot:
    """What one request holds: a kept slot or a general one, and the key whose waiting reads
    it counts against (``None`` for a request that does not wait)."""

    reserved: bool
    waiter: Hashable | None


class MonitorLimiter:
    """The monitor interface's requests in progress (D5), each counted from its
    authentication until its route has answered: at most :data:`MONITOR_REQUESTS`; of them, at
    most 12 that are neither a command, hello, the snapshot nor a command's outcome (channel
    reads, terminal reads and every other request), so the last :data:`MONITOR_RESERVED` are
    always free for those; and at most :data:`MONITOR_WAITERS` reads waiting at once per key,
    channel reads and terminal output reads together. A request that finds no slot is refused
    at once, never queued. One lock judges all three, so no other request takes a kept slot.
    The bounds are fixed (no configuration variable). Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests = 0
        self._general = 0
        self._waits: dict[Hashable, int] = {}

    def take(self, *, reserved: bool, waiter: Hashable | None = None) -> MonitorSlot | str:
        """A slot for one request, *reserved* for one that never waits, *waiter* the key of a
        read that waits (a channel's, or a terminal's output). The slot to give back, or, when
        none is free, why not, and nothing is held."""
        with self._lock:
            if self._requests >= MONITOR_REQUESTS:
                return (
                    f"The monitor interface is answering {MONITOR_REQUESTS} requests, its "
                    "limit; send this one again when one of them has ended."
                )
            general = MONITOR_REQUESTS - MONITOR_RESERVED
            if not reserved and self._general >= general:
                return (
                    f"The monitor interface is answering {general} requests other than "
                    "commands, hello, the snapshot and command outcomes, its limit for them "
                    f"(the last {MONITOR_RESERVED} slots are kept for those); send this one "
                    "again when one of them has ended."
                )
            if waiter is not None and self._waits.get(waiter, 0) >= MONITOR_WAITERS:
                return (
                    f"This key has {MONITOR_WAITERS} channel reads waiting, terminal output "
                    "reads included, its limit; send this one again when one of them has "
                    "ended, or read without waiting."
                )
            self._requests += 1
            if not reserved:
                self._general += 1
            if waiter is not None:
                self._waits[waiter] = self._waits.get(waiter, 0) + 1
            return MonitorSlot(reserved, waiter)

    def give(self, slot: MonitorSlot) -> None:
        """Give back what *slot* holds, once its request has been answered or refused."""
        with self._lock:
            self._requests -= 1
            if not slot.reserved:
                self._general -= 1
            if slot.waiter is not None:
                left = self._waits[slot.waiter] - 1
                if left:
                    self._waits[slot.waiter] = left
                else:
                    del self._waits[slot.waiter]

    def counts(self) -> tuple[int, int, int]:
        """The requests in progress, those among them that may not take a kept slot (channel
        and terminal reads among them), and the reads waiting (every key's)."""
        with self._lock:
            return self._requests, self._general, sum(self._waits.values())


def host_identity() -> HostIdentity:
    """This machine as hello names it: its node name, operating system and release, and its
    macOS version on macOS only (``None`` elsewhere)."""
    system = platform.system() or "unknown"
    macos = platform.mac_ver()[0] if system == "Darwin" else ""
    return HostIdentity(
        name=platform.node() or "unknown",
        os=system,
        os_version=platform.release() or "unknown",
        macos_version=macos or None,
    )


class MonitorServer(JsonHttpServer):
    """Serves ``/m1/`` for the app on the monitor address.

    It holds the hub (channels and the snapshot), the ledger (commands), the terminal reads
    (*terminal_reads*; without them ``/m1/terminals/`` is not served and hello offers no
    terminal capability), its :attr:`limiter`, and what hello reports: the service's start
    time, this machine's identity, and the versions and sandboxes from *hello*.
    *host_instance_id* opens every body (R3 section 9.1).
    """

    def __init__(
        self,
        address: tuple[str, int],
        *,
        key: SharedKey,
        hub: ChannelHub,
        ledger: CommandLedger,
        hello: HelloSource,
        host_instance_id: str,
        started_at: datetime,
        log: logging.Logger,
        max_request_bytes: int,
        socket_timeout_seconds: float,
        identity: HostIdentity | None = None,
        terminal_reads: TerminalReads | None = None,
    ) -> None:
        if not is_loopback(address[0]):
            raise ValueError(
                f"the monitor interface listens on a loopback address only, not {address[0]!r}"
            )
        envelope(host_instance_id)  # refuses an id that is not a canonical UUID
        self.hub = hub
        self.ledger = ledger
        self.terminal_reads = terminal_reads
        self.host_instance_id = host_instance_id
        self.started_at = started_at
        self.identity = identity if identity is not None else host_identity()
        self.limiter = MonitorLimiter()
        self._hello = hello
        self._connections: set[Any] = set()
        self._connections_lock = threading.Lock()
        super().__init__(
            address,
            MonitorRequestHandler,
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
            authenticator=MessageAuthenticator(key, nonce_cache=NonceCache()),
        )

    def capabilities(self) -> tuple[str, ...]:
        """What this build serves: the hub's channels, then a terminal's output and screen
        when the server has terminal reads, then each command the ledger applies, by its
        command name."""
        channels = tuple(CHANNEL_CAPABILITIES[channel] for channel in CHANNELS)
        terminals: tuple[str, ...] = ()
        if self.terminal_reads is not None:
            terminals = (TERMINAL_OUTPUT, TERMINAL_SCREEN)
        return channels + terminals + tuple(command.value for command in self.ledger.offered())

    def hello(self) -> Hello:
        """The body of ``GET /m1/hello`` as of now, after the envelope."""
        return Hello(
            started_at=self.started_at,
            protocols=(PROTOCOL_VERSION,),
            capabilities=self.capabilities(),
            versions=self._hello.versions(),
            host=self.identity,
            sandboxes=self._hello.sandboxes(),
        )

    def process_request(self, request: Any, client_address: Any) -> None:
        with self._connections_lock:
            self._connections.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request: Any) -> None:
        with self._connections_lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def close_connections(self) -> None:
        """End every connection's reading side, after :meth:`shutdown`: an idle keep-alive
        connection then sees its end at once instead of at the socket timeout, and a response
        still being written is written whole."""
        with self._connections_lock:
            connections = list(self._connections)
        for connection in connections:
            # OSError: already closed by its own thread.
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RD)
