"""Settings of the launcher, ``orbital-launcher serve`` in the launch sandbox (plan R1a 5.7,
7.8, 8.6, D18, D23, D29, D32).

Plan section 7.8 names these, with their defaults:

- ``ORBITAL_LAUNCHER_CLAUDE_BIN`` (required): the pinned Claude Code binary.
- ``ORBITAL_LAUNCHER_RUN_USER`` (``claude-run``): the user Claude Code runs as.
- ``ORBITAL_LAUNCHER_PROJECT_ROOT`` (required): the one working root.
- ``ORBITAL_LAUNCHER_STATE_DIR`` (``/var/lib/orbital-launcher``): the launcher's record, lock
  and runtime files.
- ``ORBITAL_LAUNCHER_CGROUP`` (required): the cgroup delegated to the launcher, under which it
  creates one cgroup per process.
- ``ORBITAL_LAUNCHER_EXEC_URL`` (``http://host.docker.internal:8776``): the exec service.
- ``ORBITAL_LAUNCHER_BIND`` (``eth0``'s address) and ``ORBITAL_LAUNCHER_PORT`` (``8780``): the
  ``/l1/`` listener, which you publish as ``127.0.0.1:8780:8780``.
- ``ORBITAL_ALLOW_OTHER_CREDENTIAL`` (unset): your override of
  ``credential_not_subscription`` (D23).
- ``ORBITAL_LAUNCHER_QUALIFICATION_FILE`` (``<release copy>/qualification.json``): the record
  of prompt-release qualification (D32), installed by you.
- ``ORBITAL_FREEZE_MARGIN_SECONDS`` (``1``) and ``ORBITAL_CLOCK_DRIFT_PPM`` (``100``): the
  freeze margin m and the drift allowance rho of the time bound (D29).

The launcher's own side of its link and of your decisions follows the relay's pattern, since
section 7.8 names only the host's side:

- ``ORBITAL_LAUNCHER_KEY`` (required): the launcher key, entered in the shell that starts the
  launcher and removed from the process environment at once (D18); the host holds the same
  key in ``<state>/launcher.key``.
- ``ORBITAL_LAUNCHER_TRUSTED_SIGNERS`` (``<release copy>/trusted_signers``): the launcher's
  read-only copy of your trusted signers (section 6.4, S-LG2).

R2 (plan R2 section 7.5) adds ``ORBITAL_WORKER_SKILL_SCOPE`` (``engagement``): ``engagement``,
the worker plugin the launcher writes per engagement from its release copy
(``<state>/engagements/<engagement>/plugins/orbital/``); ``external``, an installation you
enrol, which the launcher hashes and passes; ``off``, no worker skill at all, as R1a.

The test profile (D32) is set only by ``serve --test-profile``, never from the environment or
the host link. Under it alone, two variables may point the launcher into the ``.tmp/``
harness: ``ORBITAL_LAUNCHER_MANAGED_SETTINGS`` (instead of
``/etc/claude-code/managed-settings.json``) and ``ORBITAL_LAUNCHER_RUN_USER_HOME`` (instead of
the run user's home in the user database, where Claude Code keeps its transcripts). A third,
``ORBITAL_LAUNCHER_TEST_HOLD``, names a file that, while it exists, holds the application of
the command kind it names (``drain_session``, or ``drain_session <drain id>``) after its
receipt and the record that it begins (plan R1a 11.2, IT-13c (f)), or loses an extension's
message on the control path: ``deadline_prepare drop`` (never sent) or ``deadline_prepare
drop_answer`` (sent, its answer lost), the same for ``deadline_commit`` (IT-15b), or keeps a
refused abort's freeze before its rechecks (``abort_transition``, IT-13b (d)). A fourth,
``ORBITAL_LAUNCHER_TEST_ALLOWANCE_SECONDS``, shortens an activation's start-up allowance (120 s
in print mode, section 8.4 step 5). The profile also serves the session stand-ins (``POST
/l1/test/session``).

:meth:`LauncherConfig.check_placement` refuses to start when a protected path lies under the
project root (section 7.8): the release copy, the interpreter, the state, the qualification
record, the trusted signers, the managed settings and the pinned binary.
"""

from __future__ import annotations

import contextlib
import os
import pwd
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.skill_installation import PLUGIN_NAME
from orbital_core.bridges.models.time_bound import DEFAULT_DRIFT_PPM, NS_PER_SECOND
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillScope
from orbital_core.bridges.utils import (
    env_flag,
    env_float,
    env_int,
    env_path,
    env_text,
    http_base_url,
    interface_address,
)
from orbital_core.launcher.utils import (
    MANAGED_SETTINGS_PATH,
    QUALIFICATION_NAME,
    TRUSTED_SIGNERS_NAME,
    release_copy_dir,
)

KEY_VARIABLE = "ORBITAL_LAUNCHER_KEY"
SIGNERS_VARIABLE = "ORBITAL_LAUNCHER_TRUSTED_SIGNERS"
SETTINGS_VARIABLE = "ORBITAL_LAUNCHER_MANAGED_SETTINGS"
HOME_VARIABLE = "ORBITAL_LAUNCHER_RUN_USER_HOME"
HOLD_VARIABLE = "ORBITAL_LAUNCHER_TEST_HOLD"
ALLOWANCE_VARIABLE = "ORBITAL_LAUNCHER_TEST_ALLOWANCE_SECONDS"
SKILL_SCOPE_VARIABLE = "ORBITAL_WORKER_SKILL_SCOPE"
# Section 8.4 step 5: an activation's start-up allowance in print mode.
ACTIVATION_ALLOWANCE_SECONDS = 120.0
DEFAULT_PORT = 8780
DEFAULT_INTERFACE = "eth0"
DEFAULT_STATE_DIR = Path("/var/lib/orbital-launcher")
DEFAULT_RUN_USER = "claude-run"
DEFAULT_EXEC_URL = "http://host.docker.internal:8776"


class PlacementError(ValueError):
    """A protected path lies under the project root; the launcher does not start."""


@dataclass(frozen=True, slots=True)
class LauncherConfig:
    """Where the launcher keeps its record, what it confines, where it listens."""

    key: SharedKey = field(repr=False)
    claude_bin: Path
    project_root: Path
    cgroup: Path
    bind: str
    qualification_file: Path
    trusted_signers_path: Path
    ssh_keygen: str
    run_user: str = DEFAULT_RUN_USER
    state_dir: Path = DEFAULT_STATE_DIR
    exec_url: str = DEFAULT_EXEC_URL
    port: int = DEFAULT_PORT
    allow_other_credential: bool = False
    freeze_margin_ns: int = NS_PER_SECOND
    drift_ppm: int = DEFAULT_DRIFT_PPM
    test_profile: bool = False
    managed_settings_path: Path = MANAGED_SETTINGS_PATH
    run_user_home_override: Path | None = None
    test_hold_path: Path | None = None
    activation_allowance_seconds: float = ACTIVATION_ALLOWANCE_SECONDS
    max_request_bytes: int = 16 * 1024 * 1024
    socket_timeout_seconds: float = 30.0
    clock_skew_seconds: int = 300
    worker_skill_scope: WorkerSkillScope = WorkerSkillScope.ENGAGEMENT

    def __post_init__(self) -> None:
        if not isinstance(self.key, SharedKey):
            raise ValueError("key must be a SharedKey")
        for name in (
            "claude_bin",
            "project_root",
            "cgroup",
            "qualification_file",
            "trusted_signers_path",
            "state_dir",
            "managed_settings_path",
        ):
            path = getattr(self, name)
            if not isinstance(path, Path) or not path.is_absolute():
                raise ValueError(f"{name} must be an absolute path")
        home = self.run_user_home_override
        if home is not None and (not isinstance(home, Path) or not home.is_absolute()):
            raise ValueError("run_user_home_override must be an absolute path")
        if self.project_root == Path("/"):
            raise ValueError("the project root cannot be /")
        if not isinstance(self.run_user, str) or not self.run_user.strip():
            raise ValueError("run_user must name a user")
        if not isinstance(self.bind, str) or not self.bind:
            raise ValueError("bind must be an address")
        if not 0 <= self.port <= 65535:
            raise ValueError("port must be a port number")
        if self.freeze_margin_ns < 0:
            raise ValueError("the freeze margin cannot be negative")
        if self.drift_ppm < 0:
            raise ValueError("the drift allowance cannot be negative")
        for name in ("max_request_bytes", "socket_timeout_seconds", "clock_skew_seconds"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if not isinstance(self.worker_skill_scope, WorkerSkillScope):
            raise ValueError("worker_skill_scope must be a WorkerSkillScope")

    # --- the launcher's files --------------------------------------------------------------

    @property
    def store_path(self) -> Path:
        """The launcher's record."""
        return self.state_dir / "launcher.sqlite3"

    @property
    def lock_path(self) -> Path:
        """One launcher per launch sandbox (D8)."""
        return self.state_dir / "launcher.lock"

    @property
    def runtime_dir(self) -> Path:
        """Sockets of the running launcher."""
        return self.state_dir / "run"

    @property
    def gate_socket_path(self) -> Path:
        """The local socket ORBITAL's hooks talk to (section 5.7)."""
        return self.runtime_dir / "gate.sock"

    @property
    def launches_dir(self) -> Path:
        """Per-launch directories, each with its link to the pinned binary (section 5.7)."""
        return self.state_dir / "launches"

    @property
    def quarantine_dir(self) -> Path:
        """What an attempt appended to an existing session's transcript, moved aside (D31)."""
        return self.state_dir / "quarantine"

    @property
    def engagements_dir(self) -> Path:
        """Per-engagement state: the worker plugin the launcher writes (R2 section 8.1)."""
        return self.state_dir / "engagements"

    def plugin_dir(self, engagement_id: str) -> Path:
        """Where the launcher writes *engagement_id*'s worker plugin (R2 section 8.1)."""
        return self.engagements_dir / engagement_id / "plugins" / PLUGIN_NAME

    @property
    def mcp_config_path(self) -> Path:
        """The launcher's MCP configuration (``--mcp-config``; no server unless you enrol one)."""
        return self.state_dir / "mcp.json"

    def run_user_home(self) -> Path:
        """The run user's home, where Claude Code keeps its configuration and transcripts;
        raises ``ValueError`` when the user database does not know the user."""
        if self.run_user_home_override is not None:
            return self.run_user_home_override
        try:
            return Path(pwd.getpwnam(self.run_user).pw_dir)
        except KeyError:
            raise ValueError(f"the run user {self.run_user!r} does not exist") from None

    def protected_paths(self) -> dict[str, Path]:
        """What no agent may write, by name (sections 5.3, 8.6). The run user's Claude
        Code directory holds the user configuration, the transcripts and the credential
        file; it is left out while the user database does not know the run user, a
        problem ``check`` reports and the launcher records at its start."""
        paths = {
            "the release copy": release_copy_dir(),
            "the Python interpreter": Path(sys.executable),
            "the state directory": self.state_dir,
            "the qualification record": self.qualification_file,
            "the trusted signers": self.trusted_signers_path,
            "the managed settings": self.managed_settings_path,
            "the pinned Claude Code binary": self.claude_bin,
        }
        with contextlib.suppress(ValueError):
            paths["the run user's Claude Code directory"] = self.run_user_home() / ".claude"
        return paths

    def check_placement(self) -> None:
        """Refuse when a protected path lies under the project root (section 7.8)."""
        root = _resolved(self.project_root)
        found = [
            f"{name} ({path})"
            for name, path in self.protected_paths().items()
            if _within(_resolved(path), root)
        ]
        if found:
            raise PlacementError(
                f"protected paths lie under the project root {self.project_root}: "
                + "; ".join(found)
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, test_profile: bool = False) -> Self:
        """Build the settings from the environment; raises ``ValueError`` naming the variable.
        It does not check placement: :meth:`check_placement` does, at start and in ``check``."""
        source = os.environ if env is None else env
        key_text = source.get(KEY_VARIABLE, "").strip()
        if not key_text:
            raise ValueError(
                f"{KEY_VARIABLE} is not set; enter the launcher key in this shell "
                f"(read -rs {KEY_VARIABLE}; export {KEY_VARIABLE})"
            )
        try:
            key = SharedKey.from_text(key_text)
        except ValueError as exc:
            raise ValueError(f"{KEY_VARIABLE} is invalid: {exc}") from None
        claude_bin = _required_path(source, "ORBITAL_LAUNCHER_CLAUDE_BIN", "the pinned binary")
        project_root = _required_path(source, "ORBITAL_LAUNCHER_PROJECT_ROOT", "the project root")
        cgroup = _required_path(source, "ORBITAL_LAUNCHER_CGROUP", "the delegated cgroup")
        bind = env_text(source, "ORBITAL_LAUNCHER_BIND", "")
        if not bind:
            found = interface_address(DEFAULT_INTERFACE)
            if found is None:
                raise ValueError(
                    f"{DEFAULT_INTERFACE} has no address; set ORBITAL_LAUNCHER_BIND to the "
                    "address the sandbox publishes"
                )
            bind = found
        margin = env_float(source, "ORBITAL_FREEZE_MARGIN_SECONDS", 1.0)
        if margin is None or margin < 0:
            raise ValueError("ORBITAL_FREEZE_MARGIN_SECONDS cannot be negative")
        drift = env_int(source, "ORBITAL_CLOCK_DRIFT_PPM", DEFAULT_DRIFT_PPM)
        if drift < 0:
            raise ValueError("ORBITAL_CLOCK_DRIFT_PPM cannot be negative")
        settings = _test_only_path(source, SETTINGS_VARIABLE, test_profile)
        home = _test_only_path(source, HOME_VARIABLE, test_profile)
        hold = _test_only_path(source, HOLD_VARIABLE, test_profile)
        allowance = env_float(source, ALLOWANCE_VARIABLE, None)
        if allowance is not None and not test_profile:
            raise ValueError(
                f"{ALLOWANCE_VARIABLE} is honoured only under the test profile "
                "(serve --test-profile)"
            )
        if allowance is not None and allowance <= 0:
            raise ValueError(f"{ALLOWANCE_VARIABLE} must be positive")
        scope_text = env_text(source, SKILL_SCOPE_VARIABLE, WorkerSkillScope.ENGAGEMENT.value)
        try:
            scope = WorkerSkillScope(scope_text)
        except ValueError:
            names = ", ".join(item.value for item in WorkerSkillScope)
            raise ValueError(f"{SKILL_SCOPE_VARIABLE} must be one of {names}") from None
        ssh_keygen = shutil.which("ssh-keygen", path=source.get("PATH", os.defpath))
        if ssh_keygen is None:
            raise ValueError("ssh-keygen (OpenSSH) is not on PATH; decisions cannot be verified")
        release = release_copy_dir()
        return cls(
            key=key,
            claude_bin=claude_bin,
            project_root=project_root,
            cgroup=cgroup,
            bind=bind,
            qualification_file=env_path(source, "ORBITAL_LAUNCHER_QUALIFICATION_FILE", None)
            or release / QUALIFICATION_NAME,
            trusted_signers_path=env_path(source, SIGNERS_VARIABLE, None)
            or release / TRUSTED_SIGNERS_NAME,
            ssh_keygen=str(Path(ssh_keygen).resolve()),
            run_user=env_text(source, "ORBITAL_LAUNCHER_RUN_USER", DEFAULT_RUN_USER),
            state_dir=env_path(source, "ORBITAL_LAUNCHER_STATE_DIR", None) or DEFAULT_STATE_DIR,
            exec_url=http_base_url(
                env_text(source, "ORBITAL_LAUNCHER_EXEC_URL", DEFAULT_EXEC_URL),
                "ORBITAL_LAUNCHER_EXEC_URL",
            ),
            port=env_int(source, "ORBITAL_LAUNCHER_PORT", DEFAULT_PORT),
            allow_other_credential=env_flag(source, "ORBITAL_ALLOW_OTHER_CREDENTIAL"),
            freeze_margin_ns=round(margin * NS_PER_SECOND),
            drift_ppm=drift,
            test_profile=test_profile,
            managed_settings_path=settings or MANAGED_SETTINGS_PATH,
            run_user_home_override=home,
            test_hold_path=hold,
            activation_allowance_seconds=(
                ACTIVATION_ALLOWANCE_SECONDS if allowance is None else allowance
            ),
            worker_skill_scope=scope,
        )


def _required_path(env: Mapping[str, str], name: str, what: str) -> Path:
    path = env_path(env, name, None)
    if path is None:
        raise ValueError(f"{name} is not set; it names {what}")
    return path


def _test_only_path(env: Mapping[str, str], name: str, test_profile: bool) -> Path | None:
    path = env_path(env, name, None)
    if path is not None and not test_profile:
        raise ValueError(f"{name} is honoured only under the test profile (serve --test-profile)")
    return path


def _resolved(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except (OSError, RuntimeError):
        return path.absolute()


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents
