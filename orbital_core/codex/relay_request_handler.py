"""The relay's ``/r1/`` interface, authenticated with the relay key (plan R1a 7.1, 7.4, 8.1).

- ``GET /r1/hello``: instance, epoch, thread C, versions and the app-server connection.
- ``POST /r1/lease``: the host's lease; one naming an earlier epoch of the relay is refused
  ``409 epoch_superseded`` (fenced).
- ``GET /r1/attestations?thread=&digest=&wait_ms=``: ``{"attestation": ...}``, the oldest valid
  unconsumed attestation of the digest on the thread, or ``null`` after waiting at most
  ``wait_ms`` (at most 10 s). Without ``digest``: ``{"attestations": [...]}``, the ledger,
  newest first (``thread`` and ``limit`` optional).
- ``POST /r1/attestations/<id>/consume`` ``{"bound_kind", "bound_id"}``: the host's intake
  consumed it; a repeat is answered the same, another consumer ``409``, an unknown id ``404``.

Every answer carries the relay's boot-clock time ``boot_ns`` (D29).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, cast

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.server.json_request_handler import (
    JsonRequestHandler,
    Reply,
    Request,
    RequestError,
)
from orbital_core.bridges.utils import (
    CONSUME,
    RELAY_ATTESTATIONS_PATH,
    RELAY_HELLO_PATH,
    RELAY_PREFIX,
    path_segments,
)

RELAY_LEASE_PATH = RELAY_PREFIX + "lease"
MAX_WAIT_MS = 10_000
MAX_LIST = 500


class RelayRefusalError(Exception):
    """A ``/r1/`` request the relay refuses: *status*, *code* and *message*."""

    def __init__(self, status: int, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class RelayApi(Protocol):
    """What the handler asks of the relay service."""

    def hello_document(self) -> dict[str, Any]: ...

    def lease(self, document: Mapping[str, Any]) -> dict[str, Any]: ...

    def attestation(self, thread: str, digest: str, wait_seconds: float) -> dict[str, Any]: ...

    def attestations(self, thread: str | None, limit: int) -> dict[str, Any]: ...

    def consume(self, attestation_id: str, document: Mapping[str, Any]) -> dict[str, Any]: ...


class RelayServing(Protocol):
    relay: RelayApi


class RelayRequestHandler(JsonRequestHandler):
    """Routes ``/r1/``; every request is verified with the relay key."""

    failure_message = "The relay failed unexpectedly while handling the request."

    @property
    def relay(self) -> RelayApi:
        return cast(RelayServing, self.server).relay

    def route(self, request: Request) -> Reply:
        try:
            return self._route(request)
        except RelayRefusalError as refusal:
            raise RequestError(refusal.status, refusal.code, str(refusal)) from None

    def _route(self, request: Request) -> Reply:
        if request.path == RELAY_HELLO_PATH:
            self.require_method(request, "GET")
            return Reply(200, self.relay.hello_document())
        if request.path == RELAY_LEASE_PATH:
            self.require_method(request, "POST")
            return Reply(200, self.relay.lease(request.json()))
        if request.path == RELAY_ATTESTATIONS_PATH:
            self.require_method(request, "GET")
            thread = request.query_value("thread")
            digest = request.query_value("digest")
            if digest is not None:
                if thread is None:
                    raise RelayRefusalError(
                        400, ErrorCode.INVALID_REQUEST, "An attestation query names its thread."
                    )
                wait_ms = request.query_int("wait_ms", 0, minimum=0, maximum=MAX_WAIT_MS)
                return Reply(200, self.relay.attestation(thread, digest, wait_ms / 1000))
            limit = request.query_int("limit", 100, minimum=1, maximum=MAX_LIST)
            return Reply(200, self.relay.attestations(thread, limit))
        segments = path_segments(request.path, RELAY_ATTESTATIONS_PATH + "/")
        if segments is not None and len(segments) == 2 and segments[1] == CONSUME:
            self.require_method(request, "POST")
            return Reply(200, self.relay.consume(segments[0], request.json()))
        raise self.unknown_route(request)
