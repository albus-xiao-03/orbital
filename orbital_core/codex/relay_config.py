"""Settings of the relay, ``orbital-codex serve`` in the Codex sandbox (plan R1a 5.2, 7.8, 12).

Plan section 7.8 names the host's side of the relay link; the relay's own variables follow
the executor's pattern:

- ``ORBITAL_RELAY_KEY`` (required): the relay key, entered in the shell that starts the relay
  and removed from the process environment at once (D18); the host holds the same key in
  ``<state>/relay.key``.
- ``ORBITAL_RELAY_BIND`` (default: ``eth0``'s address) and ``ORBITAL_RELAY_PORT`` (``8768``):
  the ``/r1/`` listener, which you publish as ``127.0.0.1:8768:8768``.
- ``ORBITAL_RELAY_STATE_DIR`` (default ``$XDG_STATE_HOME/orbital/relay``): the attestation
  ledger, the lock, the TUI proxy's and attach sockets, the app-server's log; mode ``0700``.
- ``ORBITAL_RELAY_CODEX_BIN`` (default ``codex``): the Codex CLI whose app-server it runs.
- ``ORBITAL_CODEX_THREAD_ID`` (required): thread C, which the relay's app-server resumes and
  whose commands alone it attests.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.utils import is_uuid
from orbital_core.bridges.utils import (
    env_int,
    env_path,
    env_text,
    interface_address,
    state_home,
)

KEY_VARIABLE = "ORBITAL_RELAY_KEY"
THREAD_VARIABLE = "ORBITAL_CODEX_THREAD_ID"
DEFAULT_PORT = 8768
DEFAULT_INTERFACE = "eth0"


@dataclass(frozen=True, slots=True)
class RelayConfig:
    """What ``orbital-codex serve`` needs; build it with :meth:`from_env`."""

    key: SharedKey
    codex_thread_id: str
    state_dir: Path
    bind: str
    port: int = DEFAULT_PORT
    codex_bin: str = "codex"
    max_request_bytes: int = 1024 * 1024
    socket_timeout_seconds: float = 30.0
    clock_skew_seconds: int = 300
    app_server_start_seconds: float = 30.0
    attach_token_seconds: int = 600
    upkeep_interval_seconds: float = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.key, SharedKey):
            raise ValueError("key must be a SharedKey")
        if not is_uuid(self.codex_thread_id):
            raise ValueError(f"{THREAD_VARIABLE} must be a canonical UUID (thread C)")
        if not self.state_dir.is_absolute():
            raise ValueError("the relay's state directory must be an absolute path")
        if not isinstance(self.bind, str) or not self.bind.strip():
            raise ValueError("bind must be an address")
        if not 0 <= self.port <= 65535:
            raise ValueError("port must be a port number")
        if not self.codex_bin.strip():
            raise ValueError("codex_bin must name the Codex CLI")
        for name in ("max_request_bytes", "clock_skew_seconds", "attach_token_seconds"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be positive")
        for name in (
            "socket_timeout_seconds",
            "app_server_start_seconds",
            "upkeep_interval_seconds",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")

    @property
    def store_path(self) -> Path:
        return self.state_dir / "relay.sqlite3"

    @property
    def lock_path(self) -> Path:
        return self.state_dir / "relay.lock"

    @property
    def attach_socket_path(self) -> Path:
        return attach_socket_path(self.state_dir)

    @property
    def proxy_dir(self) -> Path:
        return self.state_dir / "proxy"

    @property
    def app_server_log_path(self) -> Path:
        return self.state_dir / "app-server.log"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Self:
        """Build the settings from the environment; raises ``ValueError`` with the variable."""
        source = os.environ if env is None else env
        key_text = source.get(KEY_VARIABLE, "").strip()
        if not key_text:
            raise ValueError(
                f"{KEY_VARIABLE} is not set; enter the relay key in this shell "
                f"(read -rs {KEY_VARIABLE}; export {KEY_VARIABLE})"
            )
        try:
            key = SharedKey.from_text(key_text)
        except ValueError as exc:
            raise ValueError(f"{KEY_VARIABLE} is invalid: {exc}") from None
        thread = source.get(THREAD_VARIABLE, "").strip()
        if not thread:
            raise ValueError(f"{THREAD_VARIABLE} is not set; name thread C")
        bind = env_text(source, "ORBITAL_RELAY_BIND", "")
        if not bind:
            found = interface_address(DEFAULT_INTERFACE)
            if found is None:
                raise ValueError(
                    f"{DEFAULT_INTERFACE} has no address; set ORBITAL_RELAY_BIND to the address "
                    "the sandbox publishes"
                )
            bind = found
        return cls(
            key=key,
            codex_thread_id=thread,
            state_dir=relay_state_dir(source),
            bind=bind,
            port=env_int(source, "ORBITAL_RELAY_PORT", DEFAULT_PORT),
            codex_bin=env_text(source, "ORBITAL_RELAY_CODEX_BIN", "codex"),
        )


def relay_state_dir(env: Mapping[str, str]) -> Path:
    """``ORBITAL_RELAY_STATE_DIR``, else ``$XDG_STATE_HOME/orbital/relay``."""
    path = env_path(env, "ORBITAL_RELAY_STATE_DIR", None)
    return path if path is not None else state_home(env) / "orbital" / "relay"


def attach_socket_path(state_dir: Path) -> Path:
    """The attach socket, where ``orbital-codex attach-token`` asks for a one-time TUI socket."""
    return state_dir / "attach.sock"
