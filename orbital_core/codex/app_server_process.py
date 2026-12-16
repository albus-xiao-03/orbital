"""The relay's Codex app-server process (plan R1a 5.2; R3 D6).

``codex app-server --listen ws://127.0.0.1:<port> --ws-auth capability-token
--ws-token-sha256 <digest>``: the capability token exists only in the relay's memory (the
relay is non-dumpable, D18), argv carries only its SHA-256, and the app-server refuses every
upgrade without it (``401``, measured on Codex 0.172.0). So only the relay, and the TUI through
the relay's proxy, reach the app-server that serves thread C.

The child gets an explicit environment without any ORBITAL credential, its own process group,
and ``PR_SET_PDEATHSIG`` so it does not outlive the relay (the relay starts it from a thread
that lives as long as the service, since the signal follows the creating thread).

Its standard output and error go to ``/dev/null``: ORBITAL keeps none of what Codex
writes, whatever its log level, since that may hold thread C's items, a brief included
(plan R2 6.7: a refused brief leaves nothing in any ORBITAL-owned file or log; R1a 8.7:
logs never hold payloads). Codex keeps its conversation in its own home, outside ORBITAL.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import http.client
import logging
import os
import secrets
import signal
import socket
import subprocess
import time
from collections.abc import Mapping, Sequence

from orbital_core.bridges.utils import CODEX_SIDE_VARIABLES, child_environment

LOG = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
READY_PATH = "/readyz"
_PR_SET_PDEATHSIG = 1
STOP_GRACE_SECONDS = 5.0


class AppServerError(Exception):
    """The app-server did not start, or is not running."""


def free_loopback_port() -> int:
    """A port on 127.0.0.1 that is free now (the app-server binds it next)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOOPBACK, 0))
        return int(probe.getsockname()[1])


def _arm_parent_death_signal() -> None:  # pragma: no cover - runs in the child
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)


class AppServerProcess:
    """One app-server process at a time; :meth:`start` again after it exited."""

    def __init__(
        self,
        codex_bin: str,
        *,
        environment: Mapping[str, str] | None = None,
        extra_args: Sequence[str] = (),
    ) -> None:
        self._codex_bin = codex_bin
        self._environment = environment
        self._extra_args = tuple(extra_args)
        self._process: subprocess.Popen[bytes] | None = None
        self._token: str | None = None
        self._url: str | None = None

    @property
    def pid(self) -> int | None:
        return None if self._process is None else self._process.pid

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def url(self) -> str:
        if self._url is None:
            raise AppServerError("the app-server is not started")
        return self._url

    @property
    def token(self) -> str:
        """The capability token; never logged, never written."""
        if self._token is None:
            raise AppServerError("the app-server is not started")
        return self._token

    def start(self, timeout_seconds: float) -> None:
        """Start a fresh app-server with a fresh token and wait until it is ready."""
        self.stop()
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        port = free_loopback_port()
        url = f"ws://{LOOPBACK}:{port}"
        argv = [
            self._codex_bin,
            "app-server",
            *self._extra_args,
            "--listen",
            url,
            "--ws-auth",
            "capability-token",
            "--ws-token-sha256",
            digest,
        ]
        source = os.environ if self._environment is None else self._environment
        environment = child_environment(source, keep=CODEX_SIDE_VARIABLES)
        try:
            self._process = subprocess.Popen(  # noqa: S603 - the configured Codex CLI
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=environment,
                start_new_session=True,
                preexec_fn=_arm_parent_death_signal,
                close_fds=True,
            )
        except OSError as exc:
            raise AppServerError(f"cannot start {self._codex_bin} app-server ({exc})") from None
        self._token = token
        self._url = url
        LOG.info("app-server started (pid %s) on %s", self._process.pid, url)
        self._wait_ready(port, timeout_seconds)

    def _wait_ready(self, port: int, timeout_seconds: float) -> None:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if not self.running:
                code = None if self._process is None else self._process.returncode
                self.stop()
                raise AppServerError(
                    f"the app-server exited during start (status {code}); ORBITAL keeps none "
                    f"of its output: run {self._codex_bin} app-server by hand to see why"
                )
            if _ready(port):
                return
            time.sleep(0.1)
        self.stop()
        raise AppServerError(f"the app-server was not ready within {timeout_seconds:g} s")

    def stop(self) -> None:
        """Terminate the app-server's process group, then kill it after a grace period."""
        process, self._process = self._process, None
        self._token = None
        self._url = None
        if process is not None and process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            LOG.info("app-server stopped (pid %s)", process.pid)


def _ready(port: int) -> bool:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=1.0)
    try:
        connection.request("GET", READY_PATH)
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def codex_version(codex_bin: str, environment: Mapping[str, str] | None = None) -> str | None:
    """``codex --version``'s first line, or ``None`` if it cannot be read."""
    source = os.environ if environment is None else environment
    try:
        completed = subprocess.run(  # noqa: S603 - the configured Codex CLI
            [codex_bin, "--version"],
            capture_output=True,
            timeout=15,
            check=False,
            env=child_environment(source, keep=CODEX_SIDE_VARIABLES),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = completed.stdout.decode("utf-8", errors="replace").strip().splitlines()
    return lines[0].strip() if completed.returncode == 0 and lines else None
