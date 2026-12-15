"""The worker socket, ``<executor state>/worker.sock`` (R2 sections 6.2, 6.4, 7.3): the way a
task's commands reach the executor.

HTTP/1.1 over a Unix stream socket, on R1a's shared JSON handler (as the operator socket uses
it), one request per connection. R1a runs the executor and the tool commands as two users, so
the socket is ``0666`` in a directory others may traverse but not list (the plan's ``0700``
directory would keep the tool user out). Who may speak is decided without the directory's
mode:

1. **The user.** On the accepting thread, right after ``accept()`` and before a handler thread
   exists, the server reads the kernel's ``SO_PEERCRED``. It closes, before reading a byte, a
   connection with no credentials or of any user but the tool user and its own. Such a
   connection is logged and counted nowhere.
2. **The speaker.** On the same thread it records the connecting process's chain (each
   process with its start time), while that process tree still exists (section 6.2 step 3).
   The record is the request's client address (:class:`Speaker`); the handler's thread matches
   it against the anchors, and waits there while a command's start is pending.
3. **The capability**, the request's bearer token (:class:`WorkerService`).

A socket path longer than ``sun_path`` holds is bound through an ``O_PATH`` descriptor of its
directory, as R1a's session gate does. The helper connects the same way.
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import socketserver
import stat
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.reply_receipt import ReplyAck, ReplyFetch
from orbital_core.bridges.reports.capability_registry import (
    Admission,
    CapabilityRegistry,
    ReportRequest,
)
from orbital_core.bridges.reports.peer_attribution import PeerAttribution, peer_credentials
from orbital_core.bridges.reports.report_outbox import ReportStoreError
from orbital_core.bridges.reports.utils import WORKER_REQUEST_BYTES
from orbital_core.bridges.server.json_request_handler import JsonServing, RequestError
from orbital_core.bridges.server.worker_request_handler import (
    Speaker,
    WorkerApi,
    WorkerRequestHandler,
    refusal,
)

MAX_SUN_PATH = 107
"""The longest path ``sockaddr_un.sun_path`` holds, without its terminating NUL."""

SOCKET_MODE = 0o666
"""The socket's mode: the tool user connects; the user check, the capability and the anchor
decide who may speak."""

LISTEN_QUEUE = 64
"""The connections the socket holds before it accepts them. The accept loop identifies each
speaker before it accepts the next, and a helper's connect, which has a timeout, fails at once
on a full queue instead of waiting: socketserver's default of 5 refused a burst of helper
commands as unreachable."""

ReportFacts = Callable[[str], Mapping[str, Any] | None]
"""The supervisor's facts of a dispatch for ``whoami``: task id, Claude session, selection
revision, effective deadline and seconds left; ``None`` when this process does not know it."""


class WorkerService:
    """The executor's side of the worker socket: capabilities, admission and replies
    (:class:`CapabilityRegistry`), anchors (:class:`PeerAttribution`), and the supervisor's
    facts for ``whoami`` and for the seconds a fetch's dispatch has left."""

    def __init__(
        self,
        registry: CapabilityRegistry,
        attribution: PeerAttribution,
        facts: ReportFacts,
    ) -> None:
        self._registry = registry
        self._attribution = attribution
        self._facts = facts

    def dispatch_of(self, speaker: Speaker) -> str | None:
        """The dispatch the speaker's nearest anchor names, or ``None`` (no anchor). May wait
        while a command's start is pending."""
        anchor = self._attribution.attribute(speaker.ancestry)
        return None if anchor is None else anchor.dispatch_id

    def report(self, token: str | None, speaker: Speaker, request: ReportRequest) -> Admission:
        return self._registry.submit(token, lambda: self.dispatch_of(speaker), request)

    def fetch(self, token: str | None, speaker: Speaker, request: ReplyFetch) -> Admission:
        return self._registry.fetch(
            token, lambda: self.dispatch_of(speaker), request, self._remaining
        )

    def acknowledge(
        self, token: str | None, speaker: Speaker, reply_id: str, request: ReplyAck
    ) -> Admission:
        return self._registry.acknowledge(
            token, lambda: self.dispatch_of(speaker), reply_id, request
        )

    def _remaining(self, dispatch_id: str) -> int | None:
        """The whole seconds the dispatch has left, as ``whoami`` gives them; ``None``
        without a time bound."""
        facts = self._facts(dispatch_id)
        value = None if facts is None else facts.get("remaining_execution_seconds")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def whoami(self, token: str | None, speaker: Speaker) -> Mapping[str, Any]:
        """The capability's task and time left (section 7.3), for a speaker of its own
        dispatch, whatever its window: ``capability_state`` says which. Nothing is counted."""
        try:
            capability = None if token is None else self._registry.lookup(token)
        except ReportStoreError as exc:
            raise refusal(
                ErrorCode.STORAGE_UNAVAILABLE, f"the capability could not be read ({exc})"
            ) from None
        if capability is None:
            raise refusal(ErrorCode.CAPABILITY_INVALID, "no capability matches the token")
        if self.dispatch_of(speaker) != capability.dispatch_id:
            raise refusal(
                ErrorCode.WRONG_TURN, "the speaker is not a command of the capability's dispatch"
            )
        facts = self._facts(capability.dispatch_id)
        if facts is None:
            # An anchored speaker's dispatch is always this process's own.
            raise RequestError(
                503,
                ErrorCode.EXECUTOR_UNAVAILABLE,
                "the executor no longer knows the capability's dispatch",
            )
        return {**facts, "capability_state": self._registry.state(capability).value}


class WorkerServer(JsonServing, socketserver.ThreadingUnixStreamServer):
    """Serves ``/v2/worker/`` on a ``0666`` socket at *path*, for the users *allowed_uids*.

    A stale socket left by an earlier run is replaced; anything else at the path is refused.
    """

    daemon_threads = True
    request_queue_size = LISTEN_QUEUE

    def __init__(
        self,
        path: Path,
        api: WorkerApi,
        attribution: PeerAttribution,
        *,
        allowed_uids: Iterable[int],
        log: logging.Logger,
        socket_timeout_seconds: float,
        max_request_bytes: int = WORKER_REQUEST_BYTES,
    ) -> None:
        if not path.is_absolute():
            raise ValueError("the worker socket's path must be absolute")
        self.api = api
        self.attribution = attribution
        self.allowed_uids = frozenset(allowed_uids)
        self.socket_path = path
        self.init_serving(
            log=log,
            max_request_bytes=max_request_bytes,
            socket_timeout_seconds=socket_timeout_seconds,
        )
        _remove_stale_socket(path)
        super().__init__(str(path), WorkerRequestHandler)
        path.chmod(SOCKET_MODE)
        self._inode = os.lstat(path).st_ino

    def server_bind(self) -> None:
        _bind(self.socket, self.socket_path)
        self.server_address = str(self.socket_path)

    def get_request(self) -> tuple[socket.socket, Speaker | None]:
        """Accept, then identify the speaker on this thread, before any handler thread
        exists. ``None`` as the address closes the connection unread (:meth:`verify_request`).
        """
        connection, _ = self.socket.accept()
        try:
            return connection, self._speaker(connection)
        except Exception:
            # One connection never stops the accept loop.
            self.log.exception("the worker socket could not identify a connection; closed")
            return connection, None

    def _speaker(self, connection: socket.socket) -> Speaker | None:
        credentials = peer_credentials(connection)
        if credentials is None:
            self.log.warning("the worker socket closed a connection without peer credentials")
            return None
        if credentials.uid not in self.allowed_uids:
            self.log.warning(
                "the worker socket closed a connection of uid %d (pid %d)",
                credentials.uid,
                credentials.pid,
            )
            return None
        return Speaker(credentials, self.attribution.ancestry(credentials.pid))

    def verify_request(self, request: Any, client_address: Any) -> bool:
        return isinstance(client_address, Speaker)

    def server_close(self) -> None:
        super().server_close()
        with contextlib.suppress(FileNotFoundError):
            if os.lstat(self.socket_path).st_ino == self._inode:
                self.socket_path.unlink()


def _bind(server: socket.socket, path: Path) -> None:
    """Bind *server* at *path*; a path longer than ``sun_path`` holds is bound through an
    ``O_PATH`` descriptor of its directory."""
    if len(os.fsencode(path)) <= MAX_SUN_PATH:
        server.bind(str(path))
        return
    directory_fd = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        server.bind(f"/proc/self/fd/{directory_fd}/{path.name}")
    finally:
        os.close(directory_fd)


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


__all__ = ["MAX_SUN_PATH", "SOCKET_MODE", "ReportFacts", "WorkerServer", "WorkerService"]
