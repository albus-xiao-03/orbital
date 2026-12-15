"""Static helpers of the host service: its refusals, its clock, its link client and its path
checks."""

from __future__ import annotations

import base64
import ctypes
import ctypes.util
import hashlib
import http.client
import json
import os
import secrets
import socket
import struct
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from orbital_core.bridges.auth.message_authenticator import MessageAuthenticator
from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.auth.utils import NONCE_HEADER
from orbital_core.bridges.models.dispatch_grant import DispatchGrant
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.time_bound import NS_PER_SECOND, from_unix_ns
from orbital_core.bridges.utils import JSON_CONTENT_TYPE, SERVICE_NAME, decode_json_object

# struct timex (Linux, LP64): modes is an int padded to 8 bytes, then longs; maxerror is the
# third long (microseconds), status the int after esterror.
_TIMEX_SIZE = 208
_TIMEX_MAXERROR_OFFSET = 24
_TIMEX_STATUS_OFFSET = 40
_STA_UNSYNC = 0x0040
_TIME_ERROR = 5
DEFAULT_ERROR_BOUND_NS = NS_PER_SECOND
MAX_LINK_RESPONSE_BYTES = 8 * 1024 * 1024
CREDENTIAL_BYTES = 32
# A dispatch's exec and control tokens: 32 random bytes each, never stored by the host.
TOKEN_BYTES = 32
# How often a dispatcher or a transition's driver asks again, and how long it asks for a
# command's lost answer before it reads the component's record (sections 8.2 and 8.4).
DISPATCH_POLL_SECONDS = 0.5
COMMAND_BUDGET_SECONDS = 30.0
# A pending request expires 900 s after it was recorded, or after it returned to pending (D13).
REQUEST_LIFETIME = timedelta(seconds=900)


class AuthorityError(Exception):
    """A refusal: *code*, whose HTTP status the handlers answer with, and *message*.

    *reason* refines ``server_busy`` (``working``, ``draining``, ``transition_pending``, ...)
    and ``selection_held`` (the hold's kind); ``/v2/`` documents carry it, ``/v1/`` documents
    never do. *detail* holds fields of the refusal's own that ``/v2/`` documents carry beside
    it (R2 section 6.6: ``cursor_expired`` names ``earliest_retained_seq`` and
    ``host_instance_id``, where the read resumes).
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        task_id: str | None = None,
        reason: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.task_id = task_id
        self.reason = reason
        self.detail = dict(detail or {})

    def extra(self) -> dict[str, Any] | None:
        """What a ``/v2/`` error document carries beside ``error`` and ``task_id``: the
        *detail*, and ``reason`` when set; ``None`` when there is nothing."""
        extra = dict(self.detail)
        if self.reason is not None:
            extra["reason"] = self.reason
        return extra or None


def storage_refusal(exc: Exception, *, task_id: str | None = None) -> AuthorityError:
    """The refusal of a request whose own write the host store could not make (R2 D20, K17):
    the write rolled back whole, so nothing of it is recorded half-done. *exc* is the store's
    failure (``authority_store.StorageUnavailableError``)."""
    return AuthorityError(
        ErrorCode.STORAGE_UNAVAILABLE,
        f"The host's store failed while handling this request ({exc}); its write was rolled "
        "back whole, so nothing of it is recorded half-done. Send the same request again later.",
        task_id=task_id,
    )


class StoppingError(Exception):
    """The host stops dispatching: the dispatch stays as recorded."""


class HeldError(Exception):
    """A hold was opened: the dispatch waits for reconciliation (section 8.6)."""


@dataclass(slots=True)
class DispatchRun:
    """One dispatch as its dispatcher carries it (an ordinary task's, or a transition's first
    task). The prompt and both tokens live only here, from the commitment until the launcher
    answered ``start``; the host never stores a token. *refusal* keeps the reason a component
    gave for not opening or not starting it, which a transition's closure is stated from.
    *reservation_id* is the executor's grant its ``open_tools`` names (R2 sections 6.6 and 7.2):
    set exactly when the dispatch reports. *launcher_deadline_at* is when the launcher closed the
    dispatch's work at its deadline, kept until that ``deadline_reached`` is published (R2
    section 6.1)."""

    task_id: str
    dispatch_id: str
    grant: DispatchGrant
    prompt: bytes | None
    exec_token: str | None
    control_token: str | None
    exec_digest: str
    control_digest: str
    tools_maybe_open: bool = False
    dispatch_maybe_open: bool = False
    process_possible: bool = False
    start_unconfirmed: bool = False
    launch_empty: bool = True
    launcher_seq: int = 0
    running: bool = False
    admitted: bool = False
    leftovers_noted: bool = False
    refusal: str | None = None
    holds: set[str] = field(default_factory=set)
    reservation_id: str | None = None
    launcher_deadline_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ClockReading:
    """One reading of the host's wall clock with its error bound epsilon (D29)."""

    unix_ns: int
    error_bound_ns: int
    synchronized: bool

    @property
    def moment(self) -> datetime:
        """The reading as an aware UTC time, truncated to whole milliseconds."""
        moment = from_unix_ns(self.unix_ns)
        return moment.replace(microsecond=moment.microsecond - moment.microsecond % 1000)


class HostClock:
    """The host's clock, as the host stamps documents, cutoffs and link exchanges.

    epsilon is ``ORBITAL_CLOCK_ERROR_BOUND`` when you set it, otherwise the kernel's reported
    maximum error, otherwise 1 s. Whether the clock is synchronized comes from the kernel where
    it reports it (Linux ``adjtimex``); an unsynchronized clock issues no cutoff (UT-TIME).
    """

    def __init__(self, configured_error_bound_ns: int | None = None) -> None:
        if configured_error_bound_ns is not None and configured_error_bound_ns < 0:
            raise ValueError("the clock error bound cannot be negative")
        self._configured = configured_error_bound_ns

    def read(self) -> ClockReading:
        unix_ns = time.time_ns()
        status = kernel_clock_status()
        synchronized = True if status is None else status[0]
        if self._configured is not None:
            bound = self._configured
        elif status is not None and status[1] is not None:
            bound = status[1]
        else:
            bound = DEFAULT_ERROR_BOUND_NS
        return ClockReading(unix_ns, bound, synchronized)


def kernel_clock_status() -> tuple[bool, int | None] | None:
    """``(synchronized, max_error_ns)`` from the kernel, or ``None`` where it reports neither.

    Only reads: ``adjtimex`` with ``modes = 0`` changes nothing and needs no privilege.
    """
    if not sys.platform.startswith("linux"):
        return None
    name = ctypes.util.find_library("c")
    try:
        libc = ctypes.CDLL(name, use_errno=True)
        adjtimex = libc.adjtimex
    except (OSError, AttributeError):
        return None
    buffer = ctypes.create_string_buffer(_TIMEX_SIZE)
    state = adjtimex(buffer)
    if state < 0:
        return None
    raw = buffer.raw
    max_error_us = struct.unpack_from("l", raw, _TIMEX_MAXERROR_OFFSET)[0]
    status = struct.unpack_from("i", raw, _TIMEX_STATUS_OFFSET)[0]
    synchronized = state != _TIME_ERROR and not status & _STA_UNSYNC
    return synchronized, max_error_us * 1000 if max_error_us >= 0 else None


class LinkError(Exception):
    """A link exchange that did not complete: unreachable, timed out or not verified.

    Nothing is known about whether the other side acted on the request.
    """


class LinkRefusedError(LinkError):
    """A verified answer that refuses the request: *status* and the component's error *code*
    (``None`` when it names none). Unlike an exchange that did not complete, the component
    answered, so its refusal is a fact about the request."""

    def __init__(self, message: str, status: int, code: str | None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True, slots=True)
class LinkReply:
    """A verified answer on a link, with the host's send and receive times (h1, h2)."""

    status: int
    document: dict[str, Any]
    sent_ns: int
    received_ns: int


class LinkClient:
    """One authenticated JSON exchange at a time with a component's link (``/l1/``, ``/x1/``,
    ``/r1/``): the request signed with the link's key, the response verified with it.

    It never uses a proxy: every link is a loopback port published from a sandbox (§12).
    """

    def __init__(
        self,
        name: str,
        base_url: str,
        key: SharedKey,
        *,
        timeout_seconds: float = 5.0,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme != "http" or not parts.hostname:
            raise ValueError(f"the {name} URL must be http://host:port, not {base_url!r}")
        self.name = name
        self.base_url = base_url
        self._host = parts.hostname
        self._port = parts.port or 80
        self._authenticator = MessageAuthenticator(key)
        self._timeout = timeout_seconds
        self._clock_ns = clock_ns

    @property
    def timeout_seconds(self) -> float:
        """The socket timeout of an exchange that does not set its own."""
        return self._timeout

    def call(
        self,
        method: str,
        path: str,
        document: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> LinkReply:
        """Send ``method path`` with *document*; return the verified reply or raise LinkError.

        *timeout_seconds* replaces the link's timeout for an exchange the other side may hold
        (the relay's attestation query waits for the attestation to arrive).
        """
        body = b"" if document is None else json_bytes(document)
        headers = self._authenticator.sign_request(method, path, body)
        nonce = headers[NONCE_HEADER]
        headers["User-Agent"] = f"{SERVICE_NAME}-host"
        headers["Accept"] = "application/json"
        if method == "POST":
            headers["Content-Type"] = JSON_CONTENT_TYPE
        timeout = self._timeout if timeout_seconds is None else timeout_seconds
        connection = http.client.HTTPConnection(self._host, self._port, timeout=timeout)
        sent_ns = self._clock_ns()
        try:
            connection.request(
                method, path, body=body if method == "POST" else None, headers=headers
            )
            response = connection.getresponse()
            raw = response.read(MAX_LINK_RESPONSE_BYTES + 1)
            reply_headers = dict(response.getheaders())
            status = response.status
        except (OSError, http.client.HTTPException) as exc:
            raise LinkError(f"the {self.name} link is unreachable ({exc})") from None
        finally:
            connection.close()
        received_ns = self._clock_ns()
        if len(raw) > MAX_LINK_RESPONSE_BYTES:
            raise LinkError(f"the {self.name} link answered more than the limit")
        if not self._authenticator.verify_response(method, path, nonce, status, raw, reply_headers):
            raise LinkError(f"the {self.name} link's answer to {method} {path} is not verified")
        try:
            answer = decode_json_object(raw)
        except ValueError as exc:
            raise LinkError(f"the {self.name} link's answer is not a JSON object ({exc})") from None
        return LinkReply(status, answer, sent_ns, received_ns)


def json_bytes(document: Mapping[str, Any]) -> bytes:
    """Compact UTF-8 JSON (not canonical: link bodies are signed as sent, byte for byte)."""
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def new_credential() -> str:
    """A fresh coordinator credential: 32 random bytes, as R1's keys are written (base64url)."""
    return base64.urlsafe_b64encode(secrets.token_bytes(CREDENTIAL_BYTES)).decode().rstrip("=")


def error_code(document: Mapping[str, Any]) -> str | None:
    """The code of an error body ``{"error": {"code": ..., "message": ...}}``, if it names one."""
    error = document.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    return code if isinstance(code, str) else None


def token_digest(token: str) -> str:
    """SHA-256 of a token's ASCII text: what the launcher and the executor compare."""
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def new_epoch() -> str:
    """A fresh authorization epoch: 128 random bits as lowercase hex (§6.1)."""
    return secrets.token_hex(16)


def parse_mounts(text: str) -> tuple[Path, ...]:
    """``ORBITAL_HOST_SANDBOX_MOUNTS``: ``none``, or absolute directories separated by ``:``."""
    value = text.strip()
    if not value:
        raise ValueError(
            "ORBITAL_HOST_SANDBOX_MOUNTS is not set: name every directory you mount into an "
            "agent sandbox, separated by ':', or 'none'"
        )
    if value == "none":
        return ()
    mounts = []
    for part in value.split(os.pathsep):
        if not part:
            continue
        path = Path(part).expanduser()
        if not path.is_absolute():
            raise ValueError(f"ORBITAL_HOST_SANDBOX_MOUNTS entry {part!r} is not absolute")
        mounts.append(path.resolve(strict=False))
    return tuple(mounts)


def under_any(path: Path, mounts: Iterable[Path]) -> Path | None:
    """The first of *mounts* that contains *path* (both resolved), or ``None``."""
    resolved = path.expanduser().resolve(strict=False)
    for mount in mounts:
        if resolved == mount or resolved.is_relative_to(mount):
            return mount
    return None


def check_outside_mounts(paths: Mapping[str, Path], mounts: Iterable[Path]) -> None:
    """Refuse (``ValueError``) when any of *paths* lies under an agent sandbox's mount (§8.6)."""
    mounted = tuple(mounts)
    for what, path in paths.items():
        mount = under_any(path, mounted)
        if mount is not None:
            raise ValueError(
                f"{what} {path} lies under {mount}, which is mounted into an agent sandbox; "
                f"no ORBITAL authority runs from or keeps state there"
            )


def unix_peer_uid(connection: socket.socket) -> int | None:
    """The user id of a Unix-socket peer (``SO_PEERCRED`` or ``LOCAL_PEERCRED``), if known."""
    peercred = getattr(socket, "SO_PEERCRED", None)
    if peercred is not None:
        try:
            raw = connection.getsockopt(socket.SOL_SOCKET, peercred, struct.calcsize("3i"))
        except OSError:
            return None
        return int(struct.unpack("3i", raw)[1])
    local_peercred = getattr(socket, "LOCAL_PEERCRED", None)
    if local_peercred is not None:
        try:
            raw = connection.getsockopt(0, local_peercred, struct.calcsize("IIh16I"))
        except OSError:
            return None
        return int(struct.unpack_from("II", raw)[1])
    return None


@dataclass(frozen=True, slots=True)
class LinkFacts:
    """What a component said about itself in its last ``hello``."""

    instance_id: str
    epoch: str
    document: dict[str, Any]
    checked_ns: int


class ComponentLink:
    """The host's side of one component link: ``hello``, ``lease`` and the time measurements.

    Every answer a component gives carries its boot-clock time ``boot_ns`` (b). The host keeps
    the measurement (b, h1, h2) of the last exchange and sends it, with its clock's error bound
    epsilon, with the next lease or command, from which the component keeps its time bound
    (D29). A link counts as up while its last verified exchange is recent.
    """

    STALE_AFTER_NS = 10 * NS_PER_SECOND

    def __init__(self, name: str, prefix: str, client: LinkClient, clock: HostClock) -> None:
        self.name = name
        self.prefix = prefix
        self.client = client
        self.clock = clock
        self._facts: LinkFacts | None = None
        self._last_ok_ns: int | None = None
        self._measurement: dict[str, int] | None = None
        self._leased: str | None = None

    @property
    def facts(self) -> LinkFacts | None:
        """The last ``hello``, or ``None`` before the first one succeeded."""
        return self._facts

    @property
    def up(self) -> bool:
        """``True`` while the last verified exchange is less than 10 s old."""
        last = self._last_ok_ns
        return last is not None and time.time_ns() - last < self.STALE_AFTER_NS

    @property
    def leased_epoch(self) -> str | None:
        """The authorization epoch whose lease the component accepted from this host:
        ``None`` before the first lease, and again once a hello shows the component
        restarted (its lease is gone). Until then the component may still hold an earlier
        host's lease, under which a late command of that host's epoch would pass its epoch
        check (section 6.6)."""
        return self._leased

    def mark_down(self) -> None:
        self._last_ok_ns = None

    def clock_stamp(self) -> dict[str, Any]:
        """epsilon and the previous exchange's measurement, for a lease or a command."""
        reading = self.clock.read()
        return {"error_bound_ns": reading.error_bound_ns, "measurement": self._measurement}

    def exchange(
        self,
        method: str,
        path: str,
        document: Mapping[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> LinkReply:
        """One exchange; a POST carries the clock stamp. Raises :class:`LinkError`."""
        body = None if document is None else {**document, "clock": self.clock_stamp()}
        try:
            reply = self.client.call(method, path, body, timeout_seconds=timeout_seconds)
        except LinkError:
            self.mark_down()
            raise
        boot_ns = reply.document.get("boot_ns")
        if isinstance(boot_ns, int) and not isinstance(boot_ns, bool) and boot_ns >= 0:
            self._measurement = {
                "boot_ns": boot_ns,
                "host_sent_ns": reply.sent_ns,
                "host_received_ns": reply.received_ns,
                "error_bound_ns": self.clock.read().error_bound_ns,
            }
        self._last_ok_ns = time.time_ns()
        return reply

    def hello(self) -> LinkFacts:
        """``GET <prefix>hello``: the component's instance, epoch and versions."""
        reply = self.exchange("GET", self.prefix + "hello")
        document = reply.document
        instance = document.get("instance_id")
        epoch = document.get("epoch")
        if reply.status != 200 or not isinstance(instance, str) or not isinstance(epoch, str):
            self.mark_down()
            raise LinkError(f"the {self.name} answered hello without an instance and an epoch")
        if self._facts is None or self._facts.epoch != epoch:
            self._leased = None  # a new incarnation of the component holds no lease of ours
        self._facts = LinkFacts(instance, epoch, document, time.time_ns())
        return self._facts

    def lease(self, authorization_epoch: str, host_instance_id: str) -> dict[str, Any]:
        """``POST <prefix>lease``: the host's epoch and instance, renewed at least every 2 s."""
        facts = self._facts if self._facts is not None else self.hello()
        reply = self.exchange(
            "POST",
            self.prefix + "lease",
            {
                "authorization_epoch": authorization_epoch,
                "host_instance_id": host_instance_id,
                "receiver_epoch": facts.epoch,
            },
        )
        if reply.status != 200:
            self.mark_down()
            raise LinkError(f"the {self.name} refused the lease ({reply.status})")
        self._leased = authorization_epoch
        return reply.document
