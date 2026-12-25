"""The operator interface's server: a Unix socket only you can reach (R1a section 7.3)."""

from __future__ import annotations

import contextlib
import logging
import os
import socketserver
import stat
from pathlib import Path

from orbital_core.bridges.server.json_request_handler import JsonServing
from orbital_core.host.operator_request_handler import ExecutionModes, OperatorRequestHandler
from orbital_core.host.session_authority import SessionAuthority

OPERATOR_MAX_REQUEST_BYTES = 8 * 1024 * 1024


class OperatorServer(JsonServing, socketserver.ThreadingUnixStreamServer):
    """Serves ``/v2/operator/`` and the reads of section 7.2 on a socket of mode ``0600``.

    The socket's mode is its access: requests carry no signature, and a connecting process
    whose user is not the service's own is refused (the handler checks the peer's credentials).
    A stale socket left by an earlier run is replaced; anything else at the path is refused.
    With *modes* it also serves the engagement's execution mode (``/v2/operator/mode``, R3
    D9); without them that path is not served.
    """

    daemon_threads = True

    def __init__(
        self,
        path: Path,
        authority: SessionAuthority,
        *,
        log: logging.Logger,
        socket_timeout_seconds: float,
        max_request_bytes: int = OPERATOR_MAX_REQUEST_BYTES,
        modes: ExecutionModes | None = None,
    ) -> None:
        self.authority = authority
        self.modes = modes
        self.socket_path = path
        self.init_serving(
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
        )
        _remove_stale_socket(path)
        previous = os.umask(0o177)
        try:
            super().__init__(str(path), OperatorRequestHandler)
        finally:
            os.umask(previous)
        path.chmod(0o600)
        self._inode = os.lstat(path).st_ino

    def server_close(self) -> None:
        super().server_close()
        with contextlib.suppress(FileNotFoundError):
            if os.lstat(self.socket_path).st_ino == self._inode:
                self.socket_path.unlink()


def _remove_stale_socket(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode):
        raise OSError(f"{path} exists and is not a socket; it is left as it is")
    if info.st_uid != os.geteuid():
        raise OSError(f"{path} belongs to another user; it is left as it is")
    path.unlink()
