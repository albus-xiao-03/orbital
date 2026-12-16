"""Settings of the executor, ``orbital-bridge serve`` in the worker sandbox (plan R1a 5.3, 7.4,
7.8; D8, D17, D18, D25, D29).

Plan section 7.8 names these, with their defaults:

- ``ORBITAL_EXECUTOR_KEY`` (required): the executor key, entered in the shell that starts the
  executor (``read -rs ORBITAL_EXECUTOR_KEY; export ORBITAL_EXECUTOR_KEY``) and removed from
  the process environment at once (D18); the host holds the same key in
  ``<state>/executor.key``.
- ``ORBITAL_EXECUTOR_BIND`` (``eth0``'s address) and ``ORBITAL_EXECUTOR_PORT`` (``8775``): the
  ``/x1/`` listener for the host's executor link, which you publish as ``127.0.0.1:8775:8775``.
- ``ORBITAL_EXEC_BIND`` (``eth0``'s address) and ``ORBITAL_EXEC_PORT`` (``8776``): the exec
  service, ``/e1/``, which the launcher's exec client reaches.
- ``ORBITAL_EXECUTOR_STATE_DIR`` (``~/.local/state/orbital/executor``): the executor's record,
  lock and owner file.
- ``ORBITAL_LEFTOVER_GRACE_SECONDS`` (``10``): how long processes a task's root left may run
  before bounded termination (D17).
- ``ORBITAL_FREEZE_MARGIN_SECONDS`` (``1``) and ``ORBITAL_CLOCK_DRIFT_PPM`` (``100``): the freeze
  margin m and the drift allowance rho of the time bound (D29).
- ``ORBITAL_EXEC_USER`` (``orbital-exec``) and ``ORBITAL_TOOL_USER`` (``orbital-tool``): the
  protected worker's two users (OD-17); ``serve --check`` reports the profile, and the executor
  refuses dispatches (``profile_violation``) when what it can see of it does not hold.

Settings section 7.8 does not name:

- ``ORBITAL_EXECUTOR_CGROUP``: the cgroup the sandbox's root-owned supervisor delegates to the
  executor, under which it creates each dispatch's cgroup. Without it the executor follows each
  dispatch's processes by session only, an unsupported profile whose facts are evidence only.
- R1's ``ORBITAL_BRIDGE_WORKDIR``, kept as the project root on the worker side (default: the
  current directory): a command runs there when the directory the exec client names cannot be
  entered here.
- Under the test profile only, ``ORBITAL_TOOL_PATH`` and ``ORBITAL_TOOL_HOME``: the tool user's
  ``PATH`` and ``HOME`` (default: the system's programs and the user database's home), so a
  fixture's programs are found as ``claude`` is in a worker sandbox. Refused otherwise.

R2 adds (its sections 6.4, 6.6 and 12):

- ``ORBITAL_WORKER_SOCKET`` (``<state>/worker.sock``): the worker socket, where ``orbital-report``
  reaches the executor. Another path's directory must be the executor user's and writable by
  no one else. The ``orbital-report`` shim is always in ``<state>/bin``.
- ``ORBITAL_EVENT_MAX_PAYLOAD``, ``ORBITAL_EVENT_PROGRESS_RATE``, ``ORBITAL_EVENT_PROGRESS_BURST``,
  ``ORBITAL_EVENT_PROGRESS_PER_TASK``, ``ORBITAL_EVENT_CONTROL_RESERVE``,
  ``ORBITAL_EVENT_MAX_WAITERS`` and ``ORBITAL_EXECUTOR_OUTBOX_LIMIT``: the reporting bounds, each an
  integer within its range (:class:`~orbital_core.bridges.reports.utils.ReportBounds`).

The executor key's text stays in this process's memory with the key (R2 sections 6.6,
6.7): the worker socket refuses a report, and the executor a reply, that carries it
(``payload_contains_credential``).

The test profile is set only by ``serve --test-profile``, never from the environment or the
host link: under it the executor serves dispatches where the worker profile does not hold, and
its ``hello`` says so.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.time_bound import DEFAULT_DRIFT_PPM, NS_PER_SECOND
from orbital_core.bridges.reports.utils import ReportBounds
from orbital_core.bridges.utils import (
    credential_texts,
    env_float,
    env_int,
    env_path,
    env_text,
    interface_address,
    state_home,
)

KEY_VARIABLE = "ORBITAL_EXECUTOR_KEY"
DEFAULT_PORT = 8775
DEFAULT_EXEC_PORT = 8776
DEFAULT_INTERFACE = "eth0"
DEFAULT_EXEC_USER = "orbital-exec"
DEFAULT_TOOL_USER = "orbital-tool"
DEFAULT_LEFTOVER_GRACE_SECONDS = 10.0
# The tool user's PATH: the system's programs only (nothing from the executor's environment).
TOOL_PATH = "/usr/local/bin:/usr/bin:/bin"
WORKER_SHELL = "bash"
TEST_ONLY = "is honoured only under the test profile (serve --test-profile)"


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """Where the executor keeps its record, which users and cgroup it runs tools with, where
    it listens."""

    key: SharedKey = field(repr=False)
    bind: str
    exec_bind: str
    state_dir: Path
    workdir: Path
    port: int = DEFAULT_PORT
    exec_port: int = DEFAULT_EXEC_PORT
    cgroup: Path | None = None
    exec_user: str = DEFAULT_EXEC_USER
    tool_user: str = DEFAULT_TOOL_USER
    leftover_grace_seconds: float = DEFAULT_LEFTOVER_GRACE_SECONDS
    freeze_margin_ns: int = NS_PER_SECOND
    drift_ppm: int = DEFAULT_DRIFT_PPM
    test_profile: bool = False
    tool_path: str = TOOL_PATH
    # The tool user's HOME instead of the user database's (the test profile's only).
    tool_home: Path | None = None
    worker_shell: str = WORKER_SHELL
    max_request_bytes: int = 16 * 1024 * 1024
    socket_timeout_seconds: float = 30.0
    clock_skew_seconds: int = 300
    # R2: the worker socket (None: <state>/worker.sock) and the reporting bounds.
    worker_socket: Path | None = None
    report_bounds: ReportBounds = field(default_factory=ReportBounds)
    # R2 section 6.6: the key's text as ORBITAL_EXECUTOR_KEY held it ("": not known).
    key_text: str = field(default="", repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.key, SharedKey):
            raise ValueError("key must be a SharedKey")
        for name in ("bind", "exec_bind", "exec_user", "tool_user", "tool_path", "worker_shell"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        for name in ("port", "exec_port"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 65535:
                raise ValueError(f"{name} must be a port number")
        for name in ("state_dir", "workdir"):
            path = getattr(self, name)
            if not isinstance(path, Path) or not path.is_absolute():
                raise ValueError(f"{name} must be an absolute path")
        if self.cgroup is not None and (
            not isinstance(self.cgroup, Path) or not self.cgroup.is_absolute()
        ):
            raise ValueError("cgroup must be an absolute path")
        if self.tool_home is not None and (
            not isinstance(self.tool_home, Path) or not self.tool_home.is_absolute()
        ):
            raise ValueError("tool_home must be an absolute path")
        if self.worker_socket is not None and (
            not isinstance(self.worker_socket, Path) or not self.worker_socket.is_absolute()
        ):
            raise ValueError("worker_socket must be an absolute path")
        if not isinstance(self.report_bounds, ReportBounds):
            raise ValueError("report_bounds must be a ReportBounds")
        if not isinstance(self.key_text, str):
            raise ValueError("key_text must be a string")
        try:
            credential_texts(self.key.secret, self.key_text)
        except ValueError:
            raise ValueError("key_text must be the key's text") from None
        if not self.leftover_grace_seconds >= 0:
            raise ValueError("the leftover grace cannot be negative")
        if self.freeze_margin_ns < 0:
            raise ValueError("the freeze margin cannot be negative")
        if self.drift_ppm < 0:
            raise ValueError("the drift allowance cannot be negative")
        for name in ("max_request_bytes", "socket_timeout_seconds", "clock_skew_seconds"):
            if not getattr(self, name) > 0:
                raise ValueError(f"{name} must be positive")

    @property
    def key_texts(self) -> tuple[str, ...]:
        """The executor key's texts, which the executor's credential guard refuses reports
        and replies for carrying (R2 sections 6.6, 6.7): as the environment held it, and
        its bytes' own base64url form."""
        return credential_texts(self.key.secret, self.key_text)

    # --- the executor's files --------------------------------------------------------------

    @property
    def store_path(self) -> Path:
        """The executor's record."""
        return self.state_dir / "executor.sqlite3"

    @property
    def lock_path(self) -> Path:
        """One executor per record (D8)."""
        return self.state_dir / "executor.lock"

    @property
    def owner_path(self) -> Path:
        """Who holds the executor's scope, for diagnosis."""
        return self.state_dir / "executor.owner"

    @property
    def worker_socket_path(self) -> Path:
        """Where ``orbital-report`` reaches the executor (R2 section 6.4)."""
        return self.worker_socket or self.state_dir / "worker.sock"

    @property
    def shim_dir(self) -> Path:
        """The ``orbital-report`` shim's directory, first on each command's ``PATH``."""
        return self.state_dir / "bin"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, test_profile: bool = False) -> Self:
        """Build the settings from the environment; raises ``ValueError`` naming the variable."""
        source = os.environ if env is None else env
        key_text = source.get(KEY_VARIABLE, "").strip()
        if not key_text:
            raise ValueError(
                f"{KEY_VARIABLE} is not set; enter the executor key in this shell "
                f"(read -rs {KEY_VARIABLE}; export {KEY_VARIABLE})"
            )
        try:
            key = SharedKey.from_text(key_text)
        except ValueError as exc:
            raise ValueError(f"{KEY_VARIABLE} is invalid: {exc}") from None
        grace = env_float(source, "ORBITAL_LEFTOVER_GRACE_SECONDS", DEFAULT_LEFTOVER_GRACE_SECONDS)
        if grace is None or grace < 0:
            raise ValueError("ORBITAL_LEFTOVER_GRACE_SECONDS cannot be negative")
        margin = env_float(source, "ORBITAL_FREEZE_MARGIN_SECONDS", 1.0)
        if margin is None or margin < 0:
            raise ValueError("ORBITAL_FREEZE_MARGIN_SECONDS cannot be negative")
        drift = env_int(source, "ORBITAL_CLOCK_DRIFT_PPM", DEFAULT_DRIFT_PPM)
        if drift < 0:
            raise ValueError("ORBITAL_CLOCK_DRIFT_PPM cannot be negative")
        state_dir = env_path(source, "ORBITAL_EXECUTOR_STATE_DIR", None)
        tool_path = env_text(source, "ORBITAL_TOOL_PATH", "")
        if tool_path and not test_profile:
            raise ValueError(f"ORBITAL_TOOL_PATH {TEST_ONLY}")
        tool_home = env_path(source, "ORBITAL_TOOL_HOME", None)
        if tool_home is not None and not test_profile:
            raise ValueError(f"ORBITAL_TOOL_HOME {TEST_ONLY}")
        workdir = env_text(source, "ORBITAL_BRIDGE_WORKDIR", "")
        worker_socket = env_path(source, "ORBITAL_WORKER_SOCKET", None)
        report_bounds = ReportBounds.from_env(source)
        return cls(
            key=key,
            bind=_address(source, "ORBITAL_EXECUTOR_BIND"),
            exec_bind=_address(source, "ORBITAL_EXEC_BIND"),
            state_dir=state_dir or state_home(source) / "orbital" / "executor",
            workdir=(Path(workdir).expanduser() if workdir else Path.cwd()).resolve(),
            port=env_int(source, "ORBITAL_EXECUTOR_PORT", DEFAULT_PORT),
            exec_port=env_int(source, "ORBITAL_EXEC_PORT", DEFAULT_EXEC_PORT),
            cgroup=env_path(source, "ORBITAL_EXECUTOR_CGROUP", None),
            exec_user=env_text(source, "ORBITAL_EXEC_USER", DEFAULT_EXEC_USER),
            tool_user=env_text(source, "ORBITAL_TOOL_USER", DEFAULT_TOOL_USER),
            leftover_grace_seconds=grace,
            freeze_margin_ns=round(margin * NS_PER_SECOND),
            drift_ppm=drift,
            test_profile=test_profile,
            tool_path=tool_path or TOOL_PATH,
            tool_home=tool_home,
            worker_socket=worker_socket,
            report_bounds=report_bounds,
            key_text=key_text,
        )


def _address(source: Mapping[str, str], name: str) -> str:
    """*name*'s address, or ``eth0``'s (a sandbox's published ports reach it)."""
    value = env_text(source, name, "")
    if value:
        return value
    found = interface_address(DEFAULT_INTERFACE)
    if found is None:
        raise ValueError(
            f"{DEFAULT_INTERFACE} has no address; set {name} to the address the sandbox publishes"
        )
    return found
