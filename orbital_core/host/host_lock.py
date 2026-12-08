"""The host service's exclusive lock (D8)."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from types import TracebackType


class HostLockError(Exception):
    """Another host service holds the lock of this state directory."""


class HostLock:
    """An exclusive ``flock`` on ``<state>/host.lock``, held for the service's lifetime.

    A second host service on the same state refuses to start (D8). The lock ends with the
    process, however it ends, so a crash never leaves it stale; the file itself stays, and
    records the holder's pid for diagnosis.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        """Take the lock, or raise :class:`HostLockError` at once if another process holds it."""
        if self._fd is not None:
            return
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = _read_holder(fd)
            os.close(fd)
            suffix = f" (pid {holder})" if holder else ""
            raise HostLockError(
                f"another host service holds {self.path}{suffix}; only one may serve this state"
            ) from None
        except OSError:
            os.close(fd)
            raise
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self._fd = fd

    def release(self) -> None:
        """Release the lock (the file is kept)."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def __enter__(self) -> HostLock:
        self.acquire()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def _read_holder(fd: int) -> str:
    try:
        text = os.pread(fd, 32, 0).decode("ascii", errors="replace").strip()
    except OSError:
        return ""
    return text if text.isdigit() else ""
