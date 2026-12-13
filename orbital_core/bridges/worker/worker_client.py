"""The helper's transport (R2 section 7.3): HTTP/1.1 over the worker socket, one request per
connection, the capability as a bearer token, and a timeout beyond the 10 s drain. A socket
path longer than ``sun_path`` holds is reached through an ``O_PATH`` descriptor of its
directory, as the executor binds it."""

from __future__ import annotations

import http.client
import json
import os
import socket
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orbital_core.bridges.client.utils.http_transport import describe
from orbital_core.bridges.models.utils import canonical_json

TIMEOUT_SECONDS = 20.0
"""How long one request may take: beyond the reporting drain, so a report admitted before
the cutoff is answered, stored or cut off, before the helper gives up."""

MAX_REPLY_BYTES = 1024 * 1024
"""The worker socket's answers are small documents."""

MAX_SUN_PATH = 107
"""The longest path ``sockaddr_un.sun_path`` holds, without its terminating NUL."""


def fetch_timeout(wait: int) -> float:
    """A reply fetch's timeout: its server-side wait, then as long as any request may take."""
    return wait + TIMEOUT_SECONDS


class TransportError(Exception):
    """No complete answer, so storage is not confirmed. ``reason`` is ``unreachable``,
    ``timeout`` or ``response_lost``."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Reply:
    """An answer: its status and its JSON object."""

    status: int
    document: dict[str, Any]

    def error(self) -> tuple[str, str] | None:
        """The error's code and message, when the answer carries one."""
        error = self.document.get("error")
        if not isinstance(error, dict):
            return None
        code, message = error.get("code"), error.get("message")
        if not isinstance(code, str) or not code or not isinstance(message, str):
            return None
        return code, message


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(self.timeout)
        directory_fd: int | None = None
        try:
            target = str(self._path)
            if len(os.fsencode(self._path)) > MAX_SUN_PATH:
                directory_fd = os.open(self._path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
                target = f"/proc/self/fd/{directory_fd}/{self._path.name}"
            connection.connect(target)
        except OSError:
            connection.close()
            raise
        finally:
            if directory_fd is not None:
                os.close(directory_fd)
        self.sock = connection


class WorkerClient:
    """Requests to the worker socket at *socket_path* with the capability *token*."""

    def __init__(self, socket_path: Path, token: str, *, timeout: float = TIMEOUT_SECONDS) -> None:
        self._path = socket_path
        self._token = token
        self._timeout = timeout

    def get(self, path: str) -> Reply:
        return self._request("GET", path, None)

    def post(self, path: str, body: Mapping[str, Any]) -> Reply:
        return self._request("POST", path, canonical_json(body))

    def _request(self, method: str, path: str, body: bytes | None) -> Reply:
        connection = _UnixConnection(self._path, self._timeout)
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "Connection": "close",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            try:
                connection.connect()
            except TimeoutError as exc:
                raise TransportError("unreachable", describe(exc)) from None
            except OSError as exc:
                raise TransportError("unreachable", describe(exc)) from None
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                raw = response.read(MAX_REPLY_BYTES + 1)
            except TimeoutError as exc:
                raise TransportError("timeout", describe(exc)) from None
            except (OSError, http.client.HTTPException) as exc:
                raise TransportError("response_lost", describe(exc)) from None
        finally:
            connection.close()
        if len(raw) > MAX_REPLY_BYTES:
            raise TransportError("response_lost", "the answer is larger than any it can be")
        try:
            document = json.loads(raw)
        except ValueError:
            document = None
        if not isinstance(document, dict):
            raise TransportError(
                "response_lost", f"the answer ({response.status}) is not a JSON object"
            )
        return Reply(response.status, document)
