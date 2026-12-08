"""``orbital-control``'s client of the host service's operator socket (plan R1a 7.3).

One JSON request per connection over the Unix socket, which answers only the user who runs
the host service. A refusal raises :class:`ControlError` with the host's error code.
"""

from __future__ import annotations

import http.client
import json
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from orbital_core.bridges.utils import decode_json_object

MAX_RESPONSE_BYTES = 64 * 1024 * 1024
USER_AGENT = "orbital-control"


class ControlError(Exception):
    """The host refused a request, or cannot be reached; *code* is its error code."""

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status

    def __str__(self) -> str:
        return self.message if self.code is None else f"{self.message} ({self.code})"


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(self.timeout)
        try:
            connection.connect(str(self._path))
        except OSError:
            connection.close()
            raise
        self.sock = connection


class ControlClient:
    """Requests to the operator socket at *socket_path*."""

    def __init__(self, socket_path: Path, *, timeout_seconds: float = 120.0) -> None:
        self.socket_path = socket_path
        self.timeout_seconds = timeout_seconds

    def get(self, path: str, query: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """``GET path?query``; entries of *query* that are ``None`` are left out."""
        pairs = [(key, str(value)) for key, value in (query or {}).items() if value is not None]
        target = path if not pairs else f"{path}?{urlencode(pairs)}"
        return self._request("GET", target, None)

    def post(self, path: str, document: Mapping[str, Any]) -> dict[str, Any]:
        """``POST path`` with *document* as JSON."""
        return self._request("POST", path, json.dumps(document).encode("utf-8"))

    def _request(self, method: str, target: str, body: bytes | None) -> dict[str, Any]:
        connection = _UnixConnection(self.socket_path, self.timeout_seconds)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            status = response.status
        except (OSError, http.client.HTTPException) as exc:
            raise ControlError(
                f"the host service is unreachable at {self.socket_path} ({exc})"
            ) from None
        finally:
            connection.close()
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ControlError("the host service answered more than the limit")
        try:
            document = decode_json_object(raw)
        except ValueError as exc:
            raise ControlError(f"the host service's answer is not JSON ({exc})") from None
        if status != 200:
            error = document.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            raise ControlError(
                str(message or f"the host service refused {method} {target} ({status})"),
                code=code if isinstance(code, str) else None,
                status=status,
            )
        return document
