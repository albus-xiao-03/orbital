"""Settings of the relay, ``orbital-codex serve`` in the Codex sandbox (plan R1a 5.2, 7.8, 12;
R3 7.1, 12.5).

Plan section 7.8 names the host's side of the relay link; the relay's own variables follow
the executor's pattern:

- ``ORBITAL_RELAY_KEY`` (required): the relay key, entered in the shell that starts the relay
  and removed from the process environment at once (D18); the host holds the same key in
  ``<state>/relay.key``.
- ``ORBITAL_RELAY_BIND`` (default: ``eth0``'s address) and ``ORBITAL_RELAY_PORT`` (``8768``):
  the ``/r1/`` listener, which you publish as ``127.0.0.1:8768:8768``.
- ``ORBITAL_RELAY_STATE_DIR`` (default ``$XDG_STATE_HOME/orbital/relay``): the store, the lock,
  the TUI proxy's socket (``tui.sock``, R3 D6) and the attach socket; mode ``0700``.
- ``ORBITAL_RELAY_CODEX_BIN`` (default ``codex``): the Codex CLI whose app-server, and whose TUI
  in the relay's own PTY (R3 7.1), the relay runs.
- ``ORBITAL_CODEX_THREAD_ID`` (required): thread C, which the relay's app-server resumes and
  whose commands alone it attests.

``orbital-codex serve --probe`` (R3 F-C) runs the same relay on a scratch thread: it needs
``ORBITAL_CODEX_PROBE_STATE_DIR``, a state directory of its own (never the production one),
and does not read ``ORBITAL_CODEX_THREAD_ID``. The first start binds that directory's store to a
thread it starts itself; every later start resumes that thread.

The TUI's PTY is 80 columns by 24 rows until a terminal attaches and resizes it, and keeps the
last size after a detach; the TUI is started again after it ends, after 1 s, then twice as long
each time up to 30 s, and from 1 s again once it ran for 60 s.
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
from orbital_core.terminals.output_ring import DEFAULT_CAPACITY
from orbital_core.terminals.utils import DEFAULT_COLUMNS, DEFAULT_ROWS, check_window_size

KEY_VARIABLE = "ORBITAL_RELAY_KEY"
THREAD_VARIABLE = "ORBITAL_CODEX_THREAD_ID"
PROBE_STATE_VARIABLE = "ORBITAL_CODEX_PROBE_STATE_DIR"
DEFAULT_PORT = 8768
DEFAULT_INTERFACE = "eth0"
TUI_SOCKET_NAME = "tui.sock"


@dataclass(frozen=True, slots=True)
class RelayConfig:
    """What ``orbital-codex serve`` needs; build it with :meth:`from_env`.

    ``codex_thread_id`` is thread C; it is ``None`` exactly in probe mode, whose store names
    its scratch thread (R3 12.5).
    """

    key: SharedKey
    codex_thread_id: str | None
    state_dir: Path
    bind: str
    port: int = DEFAULT_PORT
    codex_bin: str = "codex"
    probe: bool = False
    max_request_bytes: int = 1024 * 1024
    socket_timeout_seconds: float = 30.0
    clock_skew_seconds: int = 300
    app_server_start_seconds: float = 30.0
    attach_token_seconds: int = 600
    upkeep_interval_seconds: float = 1.0
    tui_rows: int = DEFAULT_ROWS
    tui_columns: int = DEFAULT_COLUMNS
    terminal_ring_bytes: int = DEFAULT_CAPACITY
    tui_restart_initial_seconds: float = 1.0
    tui_restart_max_seconds: float = 30.0
    tui_restart_reset_seconds: float = 60.0

    def __post_init__(self) -> None:
        if not isinstance(self.key, SharedKey):
            raise ValueError("key must be a SharedKey")
        if self.probe:
            if self.codex_thread_id is not None:
                raise ValueError("probe mode binds its own scratch thread; it takes no thread C")
        elif self.codex_thread_id is None or not is_uuid(self.codex_thread_id):
            raise ValueError(f"{THREAD_VARIABLE} must be a canonical UUID (thread C)")
        if not self.state_dir.is_absolute():
            raise ValueError("the relay's state directory must be an absolute path")
        if not isinstance(self.bind, str) or not self.bind.strip():
            raise ValueError("bind must be an address")
        if not 0 <= self.port <= 65535:
            raise ValueError("port must be a port number")
        if not self.codex_bin.strip():
            raise ValueError("codex_bin must name the Codex CLI")
        for name in (
            "max_request_bytes",
            "clock_skew_seconds",
            "attach_token_seconds",
            "terminal_ring_bytes",
        ):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be positive")
        for name in (
            "socket_timeout_seconds",
            "app_server_start_seconds",
            "upkeep_interval_seconds",
            "tui_restart_initial_seconds",
            "tui_restart_reset_seconds",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.tui_restart_max_seconds < self.tui_restart_initial_seconds:
            raise ValueError("tui_restart_max_seconds must be at least the initial delay")
        check_window_size(self.tui_rows, self.tui_columns)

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
    def tui_socket_path(self) -> Path:
        """The TUI proxy's socket, the fixed path the relay's TUI is started on (D6)."""
        return self.state_dir / TUI_SOCKET_NAME

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, probe: bool = False) -> Self:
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
        thread: str | None
        if probe:
            state_dir = probe_state_dir(source)
            thread = None
        else:
            thread = source.get(THREAD_VARIABLE, "").strip()
            if not thread:
                raise ValueError(f"{THREAD_VARIABLE} is not set; name thread C")
            state_dir = relay_state_dir(source)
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
            state_dir=state_dir,
            bind=bind,
            port=env_int(source, "ORBITAL_RELAY_PORT", DEFAULT_PORT),
            codex_bin=env_text(source, "ORBITAL_RELAY_CODEX_BIN", "codex"),
            probe=probe,
        )


def relay_state_dir(env: Mapping[str, str]) -> Path:
    """``ORBITAL_RELAY_STATE_DIR``, else ``$XDG_STATE_HOME/orbital/relay``."""
    path = env_path(env, "ORBITAL_RELAY_STATE_DIR", None)
    return path if path is not None else state_home(env) / "orbital" / "relay"


def probe_state_dir(env: Mapping[str, str]) -> Path:
    """``ORBITAL_CODEX_PROBE_STATE_DIR``: required in probe mode, absolute, and not the
    production state directory."""
    text = env.get(PROBE_STATE_VARIABLE, "").strip()
    if not text:
        raise ValueError(
            f"{PROBE_STATE_VARIABLE} is not set; serve --probe needs a state directory of its own"
        )
    path = Path(text)
    if not path.is_absolute():
        raise ValueError(f"{PROBE_STATE_VARIABLE} must be an absolute path")
    if os.path.realpath(path) == os.path.realpath(relay_state_dir(env)):
        raise ValueError(
            f"{PROBE_STATE_VARIABLE} must not be the relay's production state directory"
        )
    return path


def attach_socket_path(state_dir: Path) -> Path:
    """The attach socket: ``orbital-codex attach-token`` asks it for a one-time code, and
    ``orbital-codex attach`` attaches through it to the relay's PTY with that code."""
    return state_dir / "attach.sock"
