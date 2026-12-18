"""Settings of the host service (plan R1a section 7.8), with R2's reporting bounds, the
progress stream's address, the store's measured bound and free-space floor, and the longest
wait of a deferred task (R2 sections 6.2, 6.6 and 7.5), and R3's monitor interface: its
loopback address and its key's file (R3 section 11.2)."""

from __future__ import annotations

import ipaddress
import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Self

import orbital_core
from orbital_core.bridges.reports.utils import MIB, EventBounds
from orbital_core.bridges.utils import (
    env_float,
    env_int,
    env_path,
    env_text,
    http_base_url,
    parse_address,
)
from orbital_core.host.monitor_key import KEY_FILE_VARIABLE, default_key_path
from orbital_core.host.utils import check_outside_mounts, parse_mounts

EVENT_STORE_VARIABLE = "ORBITAL_EVENT_STORE_LIMIT"
DEFAULT_EVENT_STORE_LIMIT = 256 * MIB
"""The bound of the host's task events in its store (R2 section 6.6)."""
MIN_EVENT_STORE_LIMIT = 10 * MIB
"""The smallest event store the host starts with (R2 section 6.6)."""
PHYSICAL_LIMIT_VARIABLE = "ORBITAL_EVENT_STORE_PHYSICAL_LIMIT"
"""The host store's bound as measured, its pages in use and its write-ahead log (R2 section
6.6, D20): by default 1.5 times the logical limit, and never below it."""
FREE_SPACE_VARIABLE = "ORBITAL_STORE_FREE_SPACE_MIN"
DEFAULT_STORE_FREE_SPACE_MIN = 64 * MIB
"""The free space the store's volume keeps for settlement (R2 section 6.6, D20)."""
DEFERRED_TASK_VARIABLE = "ORBITAL_DEFERRED_TASK_MAX_SECONDS"
DEFAULT_DEFERRED_TASK_MAX_SECONDS = 900
"""How long a deferred ordinary task waits for capacity, from its intake, before it closes
``not_started`` (R2 section 6.6, D18)."""
MONITOR_ADDRESS_VARIABLE = "ORBITAL_HOST_MONITOR_ADDRESS"
DEFAULT_MONITOR_ADDRESS = "127.0.0.1:8770"
"""Where the monitor interface listens (R3 D15): a loopback address until Phase 12 adds the
connection policy."""


def default_physical_limit(logical_limit: int) -> int:
    """The measured bound's default for *logical_limit*: 1.5 times it, in whole bytes (R2
    section 7.5)."""
    return logical_limit + logical_limit // 2


def is_loopback(host: str) -> bool:
    """Whether *host* is a loopback IP address (``127.0.0.1``, ``::1``); a name such as
    ``localhost`` is not, since what it resolves to is not this setting's to decide."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class HostConfig:
    """Where the host service keeps its state, where it listens, and how it reaches the
    launcher, the executor and the relay.

    :meth:`from_env` refuses settings that would put an ORBITAL authority under a directory
    mounted into an agent sandbox (section 8.6): the package, the interpreter, the state, the
    socket and the trusted signers.

    R2: ``executor_progress_url`` is where the progress relay reads the executor's progress
    stream (``ORBITAL_EXECUTOR_PROGRESS_URL``; empty, the executor link's address); the
    ``ORBITAL_EVENT_*`` bounds are parsed as the executor parses them, and ``event_store_limit``
    (``ORBITAL_EVENT_STORE_LIMIT``) is at least 10 MiB (R2 section 6.6). The store's measured
    bound (``ORBITAL_EVENT_STORE_PHYSICAL_LIMIT``, :attr:`store_physical_limit`) is at least
    the logical one, the volume's free-space floor (``ORBITAL_STORE_FREE_SPACE_MIN``) at least
    0, and a deferred task's longest wait (``ORBITAL_DEFERRED_TASK_MAX_SECONDS``) at least 1
    second (R2 sections 6.6 and 7.5).

    R3: the monitor interface listens on ``monitor_host:monitor_port``
    (``ORBITAL_HOST_MONITOR_ADDRESS``, ``127.0.0.1:8770`` by default), which must be a loopback
    address; its key is read from ``ORBITAL_MONITOR_KEY_FILE`` (:attr:`monitor_key_path`),
    which the placement check covers too.
    """

    state_dir: Path
    socket_path: Path
    sandbox_mounts: tuple[Path, ...]
    agent_host: str = "127.0.0.1"
    agent_port: int = 8765
    monitor_host: str = "127.0.0.1"
    monitor_port: int = 8770
    retained_tasks: int = 100
    executor_url: str = "http://127.0.0.1:8775"
    executor_key_file: Path | None = None
    launcher_url: str = "http://127.0.0.1:8780"
    launcher_key_file: Path | None = None
    relay_url: str = "http://127.0.0.1:8768"
    relay_key_file: Path | None = None
    monitor_key_file: Path | None = None
    clock_error_bound_ns: int | None = None
    ssh_keygen: str = "ssh-keygen"
    max_request_bytes: int = 1048576
    socket_timeout_seconds: float = 30.0
    clock_skew_seconds: int = 300
    link_timeout_seconds: float = 5.0
    executor_progress_url: str = ""
    event_bounds: EventBounds = field(default_factory=EventBounds)
    event_store_limit: int = DEFAULT_EVENT_STORE_LIMIT
    event_store_physical_limit: int | None = None
    store_free_space_min: int = DEFAULT_STORE_FREE_SPACE_MIN
    deferred_task_max_seconds: int = DEFAULT_DEFERRED_TASK_MAX_SECONDS

    STORE_NAME: ClassVar[str] = "authority.sqlite3"
    LOCK_NAME: ClassVar[str] = "host.lock"
    TRUSTED_SIGNERS_NAME: ClassVar[str] = "trusted_signers"

    def __post_init__(self) -> None:
        for name in ("state_dir", "socket_path"):
            path = getattr(self, name)
            if not isinstance(path, Path) or not path.is_absolute():
                raise ValueError(f"{name} must be an absolute path")
        for name, value in (
            ("retained_tasks", self.retained_tasks),
            ("agent_port", self.agent_port),
            ("monitor_port", self.monitor_port),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.agent_port > 65535:
            raise ValueError("agent_port must be a port number")
        if self.monitor_port > 65535:
            raise ValueError("monitor_port must be a port number")
        if not is_loopback(self.monitor_host):
            raise ValueError(
                f"{MONITOR_ADDRESS_VARIABLE} must name a loopback IP address (127.0.0.1 or "
                f"::1), not {self.monitor_host!r}"
            )
        key_file = self.monitor_key_file
        if key_file is not None and (not isinstance(key_file, Path) or not key_file.is_absolute()):
            raise ValueError(f"{KEY_FILE_VARIABLE} must be an absolute path")
        for name in ("executor_url", "launcher_url", "relay_url"):
            object.__setattr__(self, name, http_base_url(getattr(self, name), name))
        progress_url = self.executor_progress_url or self.executor_url
        object.__setattr__(
            self, "executor_progress_url", http_base_url(progress_url, "executor_progress_url")
        )
        if not isinstance(self.event_bounds, EventBounds):
            raise ValueError("event_bounds must be an EventBounds")
        limit = self.event_store_limit
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < MIN_EVENT_STORE_LIMIT:
            raise ValueError(
                f"{EVENT_STORE_VARIABLE} must be an integer of at least {MIN_EVENT_STORE_LIMIT} "
                f"bytes (10 MiB), not {limit!r}"
            )
        physical = self.event_store_physical_limit
        if physical is not None and (
            isinstance(physical, bool) or not isinstance(physical, int) or physical < limit
        ):
            raise ValueError(
                f"{PHYSICAL_LIMIT_VARIABLE} must be an integer of at least the logical limit "
                f"({EVENT_STORE_VARIABLE}, {limit} bytes), not {physical!r}"
            )
        floor = self.store_free_space_min
        if isinstance(floor, bool) or not isinstance(floor, int) or floor < 0:
            raise ValueError(
                f"{FREE_SPACE_VARIABLE} must be an integer of at least 0 bytes, not {floor!r}"
            )
        wait = self.deferred_task_max_seconds
        if isinstance(wait, bool) or not isinstance(wait, int) or wait < 1:
            raise ValueError(
                f"{DEFERRED_TASK_VARIABLE} must be an integer of at least 1 second, not {wait!r}"
            )
        defaults = {
            "executor_key_file": "executor.key",
            "launcher_key_file": "launcher.key",
            "relay_key_file": "relay.key",
        }
        for name, file_name in defaults.items():
            if getattr(self, name) is None:
                object.__setattr__(self, name, self.state_dir / file_name)

    @property
    def store_physical_limit(self) -> int:
        """The host store's measured bound: ``ORBITAL_EVENT_STORE_PHYSICAL_LIMIT`` as set, or
        1.5 times the logical limit (R2 sections 6.6 and 7.5, D20)."""
        if self.event_store_physical_limit is None:
            return default_physical_limit(self.event_store_limit)
        return self.event_store_physical_limit

    @property
    def store_path(self) -> Path:
        """The authoritative store, ``<state>/authority.sqlite3`` (D1)."""
        return self.state_dir / self.STORE_NAME

    @property
    def lock_path(self) -> Path:
        """The host lock, ``<state>/host.lock`` (D8)."""
        return self.state_dir / self.LOCK_NAME

    @property
    def trusted_signers_path(self) -> Path:
        """Your trusted signers (OpenSSH ``allowed_signers``): ``<state>/trusted_signers``."""
        return self.state_dir / self.TRUSTED_SIGNERS_NAME

    @property
    def monitor_key_path(self) -> Path:
        """The monitor key's file (R3 section 11.2): ``ORBITAL_MONITOR_KEY_FILE``, or by
        default ``monitor.key`` in ``~/Library/Application Support/ORBITAL`` on macOS (D15) and
        in the state directory elsewhere."""
        if self.monitor_key_file is not None:
            return self.monitor_key_file
        return default_key_path(self.state_dir)

    def key_files(self) -> dict[str, Path]:
        """The three link keys' files, by link."""
        files = {
            "executor": self.executor_key_file,
            "launcher": self.launcher_key_file,
            "relay": self.relay_key_file,
        }
        return {name: path for name, path in files.items() if path is not None}

    def check_placement(self) -> None:
        """Refuse when the package, the interpreter, the state, the socket, the trusted
        signers or the monitor key lie under a directory mounted into an agent sandbox
        (section 8.6; R3 SA-3)."""
        package = Path(orbital_core.__file__).resolve().parent
        check_outside_mounts(
            {
                "the orbital_core package": package,
                "the Python interpreter": Path(sys.executable),
                "the state directory": self.state_dir,
                "the operator socket": self.socket_path,
                "the trusted signers": self.trusted_signers_path,
                "the monitor key": self.monitor_key_path,
            },
            self.sandbox_mounts,
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Self:
        """Build the settings from the ``ORBITAL_HOST_*`` and link variables (section 7.8)."""
        source = os.environ if env is None else env
        mounts = parse_mounts(source.get("ORBITAL_HOST_SANDBOX_MOUNTS", ""))
        xdg = env_path(source, "XDG_STATE_HOME", None) or Path("~/.local/state").expanduser()
        state = env_path(source, "ORBITAL_HOST_STATE_DIR", None) or xdg / "orbital" / "host"
        socket_path = env_path(source, "ORBITAL_HOST_SOCKET_PATH", None) or state / "operator.sock"
        host, port = parse_address(
            env_text(source, "ORBITAL_HOST_AGENT_ADDRESS", "127.0.0.1:8765"),
            "ORBITAL_HOST_AGENT_ADDRESS",
        )
        monitor_host, monitor_port = parse_address(
            env_text(source, MONITOR_ADDRESS_VARIABLE, DEFAULT_MONITOR_ADDRESS),
            MONITOR_ADDRESS_VARIABLE,
        )
        bound = env_float(source, "ORBITAL_CLOCK_ERROR_BOUND", None)
        if bound is not None and bound < 0:
            raise ValueError("ORBITAL_CLOCK_ERROR_BOUND cannot be negative")
        ssh_keygen = shutil.which("ssh-keygen", path=source.get("PATH", os.defpath))
        if ssh_keygen is None:
            raise ValueError("ssh-keygen (OpenSSH) is not on PATH; decisions cannot be verified")
        config = cls(
            state_dir=state,
            socket_path=socket_path,
            sandbox_mounts=mounts,
            agent_host=host,
            agent_port=port,
            monitor_host=monitor_host,
            monitor_port=monitor_port,
            retained_tasks=env_int(source, "ORBITAL_HOST_RETAINED_TASKS", 100),
            executor_url=env_text(source, "ORBITAL_EXECUTOR_URL", "http://127.0.0.1:8775"),
            executor_key_file=env_path(source, "ORBITAL_EXECUTOR_KEY_FILE", None),
            launcher_url=env_text(source, "ORBITAL_LAUNCHER_CONTROL_URL", "http://127.0.0.1:8780"),
            launcher_key_file=env_path(source, "ORBITAL_LAUNCHER_KEY_FILE", None),
            relay_url=env_text(source, "ORBITAL_RELAY_URL", "http://127.0.0.1:8768"),
            relay_key_file=env_path(source, "ORBITAL_RELAY_KEY_FILE", None),
            monitor_key_file=env_path(source, KEY_FILE_VARIABLE, None),
            clock_error_bound_ns=None if bound is None else round(bound * 1_000_000_000),
            ssh_keygen=str(Path(ssh_keygen).resolve()),
            executor_progress_url=env_text(source, "ORBITAL_EXECUTOR_PROGRESS_URL", ""),
            event_bounds=EventBounds.from_env(source),
            event_store_limit=env_int(source, EVENT_STORE_VARIABLE, DEFAULT_EVENT_STORE_LIMIT),
            event_store_physical_limit=(
                env_int(source, PHYSICAL_LIMIT_VARIABLE, 0)
                if source.get(PHYSICAL_LIMIT_VARIABLE, "").strip()
                else None
            ),
            store_free_space_min=env_int(source, FREE_SPACE_VARIABLE, DEFAULT_STORE_FREE_SPACE_MIN),
            deferred_task_max_seconds=env_int(
                source, DEFERRED_TASK_VARIABLE, DEFAULT_DEFERRED_TASK_MAX_SECONDS
            ),
        )
        config.check_placement()
        return config
