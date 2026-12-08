"""Settings of ``orbital-control``, your command line on the host (plan R1a 7.5, 7.8, 8.6).

- ``ORBITAL_HOST_STATE_DIR`` (``$XDG_STATE_HOME/orbital/host``) and ``ORBITAL_HOST_SOCKET_PATH``
  (``<state>/operator.sock``): the host service's operator socket.
- ``ORBITAL_HOST_SANDBOX_MOUNTS`` (required; ``none`` when you mount none of yours): no ORBITAL
  authority runs from or keeps state under a directory mounted into an agent sandbox.
- ``ORBITAL_OPERATOR_SIGNING_KEY`` (``~/.ssh/orbital_operator``) and
  ``ORBITAL_OPERATOR_IDENTITY`` (required): your key and the principal your trusted signers
  name for it.

:meth:`ControlConfig.check_placement` refuses to run when the package, the interpreter, the
host's state, its socket, the trusted signers or your signing key lie under such a mount.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import orbital_core
from orbital_core.bridges.models.operator_decision import PRINCIPAL_PATTERN
from orbital_core.bridges.utils import env_path, state_home
from orbital_core.host.utils import check_outside_mounts, parse_mounts

IDENTITY_VARIABLE = "ORBITAL_OPERATOR_IDENTITY"
KEY_VARIABLE = "ORBITAL_OPERATOR_SIGNING_KEY"
MOUNTS_VARIABLE = "ORBITAL_HOST_SANDBOX_MOUNTS"
TRUSTED_SIGNERS_NAME = "trusted_signers"


@dataclass(frozen=True, slots=True)
class ControlConfig:
    """Where the host service listens, and who signs."""

    state_dir: Path
    socket_path: Path
    sandbox_mounts: tuple[Path, ...]
    signing_key: Path
    identity: str
    ssh_keygen: str
    timeout_seconds: float = 120.0

    def __post_init__(self) -> None:
        for name in ("state_dir", "socket_path", "signing_key"):
            path = getattr(self, name)
            if not isinstance(path, Path) or not path.is_absolute():
                raise ValueError(f"{name} must be an absolute path")
        if not isinstance(self.identity, str) or not PRINCIPAL_PATTERN.fullmatch(self.identity):
            raise ValueError(f"{IDENTITY_VARIABLE} must be a principal such as alice@macbook")

    @property
    def trusted_signers_path(self) -> Path:
        """The host's trusted signers: ``<state>/trusted_signers``."""
        return self.state_dir / TRUSTED_SIGNERS_NAME

    def check_placement(self) -> None:
        """Refuse when an authority lies under a directory mounted into an agent sandbox."""
        check_outside_mounts(
            {
                "the orbital_core package": Path(orbital_core.__file__).resolve().parent,
                "the Python interpreter": Path(sys.executable),
                "the host's state directory": self.state_dir,
                "the operator socket": self.socket_path,
                "the trusted signers": self.trusted_signers_path,
                "your signing key": self.signing_key,
            },
            self.sandbox_mounts,
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Self:
        """Build the settings from the environment; raises ``ValueError`` naming the variable."""
        source = os.environ if env is None else env
        mounts = parse_mounts(source.get(MOUNTS_VARIABLE, ""))
        state = env_path(source, "ORBITAL_HOST_STATE_DIR", None) or (
            state_home(source) / "orbital" / "host"
        )
        socket_path = env_path(source, "ORBITAL_HOST_SOCKET_PATH", None) or state / "operator.sock"
        key = env_path(source, KEY_VARIABLE, None) or Path("~/.ssh/orbital_operator").expanduser()
        identity = source.get(IDENTITY_VARIABLE, "").strip()
        if not identity:
            raise ValueError(f"{IDENTITY_VARIABLE} is not set; name your signing principal")
        ssh_keygen = shutil.which("ssh-keygen", path=source.get("PATH", os.defpath))
        if ssh_keygen is None:
            raise ValueError("ssh-keygen (OpenSSH) is not on PATH; decisions cannot be signed")
        config = cls(
            state_dir=state,
            socket_path=socket_path,
            sandbox_mounts=mounts,
            signing_key=key,
            identity=identity,
            ssh_keygen=str(Path(ssh_keygen).resolve()),
        )
        config.check_placement()
        return config
