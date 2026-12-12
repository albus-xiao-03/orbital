"""What the helper reports for and with (R2 section 6.4): the task, and the capability the
exec service put in the environment of each of the task's commands."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.worker.utils import UsageError

TASK_VARIABLE = "ORBITAL_TASK_ID"
SOCKET_VARIABLE = "ORBITAL_WORKER_SOCKET"
TOKEN_VARIABLE = "ORBITAL_WORKER_TOKEN"  # noqa: S105 - the variable's name, not a token


def task_from(flag: str | None, env: Mapping[str, str]) -> str:
    """``--task``, else ``ORBITAL_TASK_ID``; neither is a usage error, never a guess."""
    task_id = flag if flag is not None else env.get(TASK_VARIABLE)
    if not task_id:
        raise UsageError(f"no task: pass --task ID or set {TASK_VARIABLE}")
    if not is_task_id(task_id):
        raise UsageError(f"the task id must be a lowercase UUID version 4, got {task_id!r}")
    return task_id


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """The worker socket and the capability, both from the environment."""

    socket_path: Path
    token: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> WorkerConfig | None:
        """``None`` when the command carries no capability: the task does not report, or
        the command was not started by the executor for it."""
        socket_path = env.get(SOCKET_VARIABLE)
        token = env.get(TOKEN_VARIABLE)
        if not socket_path or not token or not Path(socket_path).is_absolute():
            return None
        return cls(Path(socket_path), token)
