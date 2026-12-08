"""The executor's scope (plan R1a D8): one executor per worker sandbox user.

Two locks, both released by the kernel however the process ends, so a crash never leaves one
stale:

- the record's ``flock`` on ``<state>/executor.lock``: a second executor on the same record
  refuses to start;
- the user's scope, an abstract Unix socket named for the user id: a second executor of the
  same user refuses to start whatever its state directory, so no two executors sweep the same
  delegated cgroup.

``<state>/executor.owner`` names the holder (pid, instance, epoch, start), for diagnosis.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import secrets
import socket
from datetime import datetime
from pathlib import Path

from orbital_core.bridges.models.utils import format_time
from orbital_core.bridges.utils import ExclusiveLock, LockHeldError

LOCK_NAME = "executor.lock"
OWNER_NAME = "executor.owner"


def default_scope(uid: int | None = None) -> str:
    """The scope's name for user *uid* (the current effective user by default)."""
    return f"orbital-executor.{os.geteuid() if uid is None else uid}"


class ScopeLock:
    """Holds the executor's record and its user's scope for the executor's lifetime."""

    def __init__(self, state_dir: Path, *, scope: str | None = None) -> None:
        self.state_dir = state_dir
        self.scope = default_scope() if scope is None else scope
        self._record = ExclusiveLock(state_dir / LOCK_NAME, "executor")
        self._socket: socket.socket | None = None

    @property
    def held(self) -> bool:
        return self._socket is not None

    def acquire(self) -> None:
        """Take both locks, or raise :class:`LockHeldError` at once (nothing is kept)."""
        if self._socket is not None:
            return
        self._record.acquire()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            sock.bind("\0" + self.scope)
        except OSError as exc:
            sock.close()
            self._record.release()
            if exc.errno == errno.EADDRINUSE:
                raise LockHeldError(
                    f"another executor of this user holds its scope ({self.scope}); only one "
                    "executor may serve per worker sandbox user"
                ) from None
            raise
        self._socket = sock

    def record_owner(self, *, instance_id: str, epoch: str, started_at: datetime) -> None:
        """Write ``executor.owner`` (``0600``, replaced atomically)."""
        document = {
            "pid": os.getpid(),
            "instance_id": instance_id,
            "epoch": epoch,
            "started_at": format_time(started_at),
            "scope": self.scope,
        }
        path = self.state_dir / OWNER_NAME
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        try:
            os.write(fd, (json.dumps(document, sort_keys=True) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        temporary.replace(path)

    def release(self) -> None:
        """Release both locks (the files stay)."""
        sock, self._socket = self._socket, None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()
        self._record.release()


__all__ = ["LockHeldError", "ScopeLock", "default_scope"]
