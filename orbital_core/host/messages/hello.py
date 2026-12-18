"""``GET /m1/hello``: what the host tells the app first, and the protocol's envelope (plan R3
9.1, 9.2).

Every response body of the monitor protocol carries the protocol version ``v`` and the host's
``host_instance_id`` at its top level, beside the message's own keys (:func:`envelope`). Nested
values never repeat them, so a message's own wire form (``to_dict``) is the same alone and
inside another message. A new ``host_instance_id`` means a restarted host: the app drops every
cursor and reloads the snapshot.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    read_enum,
    read_int,
    read_int_list,
    read_list,
    read_object,
    read_optional_str,
    read_str,
    read_str_list,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)

PROTOCOL_VERSION = 1
"""The monitor protocol's version: ``v`` in every body (plan R3 9.1). Must-understand: a body
with any other ``v`` is refused whole."""

SERVICE = "orbital-monitor"
"""Hello's ``service``: the monitor protocol, apart from the bridge API's ``orbital-bridge``."""

CHANNEL_STATUS = "channel.status"
"""``GET /m1/channels/status``: selection, transitions, bindings, writers, deadlines, health,
metrics, usage, versions and command states."""
CHANNEL_EVENTS = "channel.events"
"""``GET /m1/channels/events``: R2's task events, engagement-wide."""
CHANNEL_CODEX = "channel.codex"
"""``GET /m1/channels/codex``: the Codex thread's items and pending requests."""
TERMINAL_OUTPUT = "terminal.output"
"""``GET /m1/terminals/<id>/output``: a terminal's bytes by offset."""
TERMINAL_SCREEN = "terminal.screen"
"""``GET /m1/terminals/<id>/screen``: a terminal's screen snapshot."""
GIT = "git"
"""``GET /m1/git/<agent>``: the agents' Git views."""


class Agent(StrEnum):
    """The two agents the monitor shows side by side: their terminals, Git views and usage."""

    CLAUDE = "claude"
    CODEX = "codex"


class SandboxRole(StrEnum):
    """What a configured sandbox does for the engagement.

    * ``launch``: the launcher's sandbox, where the Claude process runs in its PTY.
    * ``worker``: the executor's sandbox, where the Claude process's tools run.
    * ``codex``: the relay's sandbox, where Codex's app server and terminal run.
    """

    LAUNCH = "launch"
    WORKER = "worker"
    CODEX = "codex"


def envelope(host_instance_id: str) -> dict[str, Any]:
    """The two keys every response body starts with: ``v`` and ``host_instance_id``.

    The body is this mapping followed by the message's own keys.
    """
    check_uuid(host_instance_id, "host_instance_id")
    return {"v": PROTOCOL_VERSION, "host_instance_id": host_instance_id}


def read_version(document: Mapping[str, Any], what: str) -> None:
    """Refuse a document whose ``v`` is not :data:`PROTOCOL_VERSION`."""
    version = read_int(document, "v", what)
    if version != PROTOCOL_VERSION:
        raise ValueError(f"{what}.v is {version}, not protocol version {PROTOCOL_VERSION}")


def read_envelope(value: object, what: str = "response") -> str:
    """Check a response body's envelope and return its ``host_instance_id``."""
    document = require_object(value, what)
    require_keys(document, ("v", "host_instance_id"), what)
    read_version(document, what)
    return read_uuid(document, "host_instance_id", what)


@dataclass(frozen=True, slots=True)
class Versions:
    """The versions the host knows; each is ``None`` while unknown or unreachable.

    ``orbital`` is the installed package's version and ``host`` the host service's release.
    ``launcher``, ``executor`` and ``relay`` are the releases those components reported in
    their last ``hello``; ``claude_cli`` is the Claude Code version the launcher reported, and
    ``codex_cli`` the Codex version the relay reported.
    """

    orbital: str | None
    host: str | None
    launcher: str | None
    executor: str | None
    relay: str | None
    claude_cli: str | None
    codex_cli: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "orbital",
        "host",
        "launcher",
        "executor",
        "relay",
        "claude_cli",
        "codex_cli",
    )

    def __post_init__(self) -> None:
        for name in self.REQUIRED:
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"versions.{name} must be a non-blank string or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {name: getattr(self, name) for name in self.REQUIRED}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "versions"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(*(read_optional_str(document, name, what) for name in cls.REQUIRED))


@dataclass(frozen=True, slots=True)
class HostIdentity:
    """The machine the host service runs on: its name and operating system.

    ``macos_version`` is ``None`` off macOS: a Linux host runs the same service (plan R3
    IT-3-01, R4).
    """

    name: str
    os: str
    os_version: str
    macos_version: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("name", "os", "os_version", "macos_version")

    def __post_init__(self) -> None:
        for name in ("name", "os", "os_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"host.{name} must be a non-blank string")
        if self.macos_version is not None and (
            not isinstance(self.macos_version, str) or not self.macos_version.strip()
        ):
            raise ValueError("host.macos_version must be a non-blank string or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "name": self.name,
            "os": self.os,
            "os_version": self.os_version,
            "macos_version": self.macos_version,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "host"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            name=read_str(document, "name", what),
            os=read_str(document, "os", what),
            os_version=read_str(document, "os_version", what),
            macos_version=read_optional_str(document, "macos_version", what),
        )


@dataclass(frozen=True, slots=True)
class SandboxEntry:
    """One configured sandbox, as the host reaches it through its link.

    ``endpoint`` is the link's address from the host's configuration. ``name`` is the
    sandbox's name as its component reports it in ``hello``, or ``None`` when it reports none.
    """

    role: SandboxRole
    endpoint: str
    name: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("role", "endpoint", "name")

    def __post_init__(self) -> None:
        if not isinstance(self.role, SandboxRole):
            raise ValueError("sandbox.role must be a SandboxRole")
        if not isinstance(self.endpoint, str) or not self.endpoint.strip():
            raise ValueError("sandbox.endpoint must be a non-blank string")
        if self.name is not None and (not isinstance(self.name, str) or not self.name.strip()):
            raise ValueError("sandbox.name must be a non-blank string or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"role": self.role.value, "endpoint": self.endpoint, "name": self.name}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "sandbox"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            role=read_enum(document, "role", SandboxRole, what),
            endpoint=read_str(document, "endpoint", what),
            name=read_optional_str(document, "name", what),
        )


@dataclass(frozen=True, slots=True)
class Hello:
    """The body of ``GET /m1/hello``, after the envelope.

    ``protocols`` lists the protocol versions the host speaks. ``capabilities`` names what
    this build serves: the channels and endpoints (``channel.status`` …) and each command it
    applies, by its command name. A client uses only what is named.
    """

    started_at: datetime
    protocols: tuple[int, ...]
    capabilities: tuple[str, ...]
    versions: Versions
    host: HostIdentity
    sandboxes: tuple[SandboxEntry, ...]
    service: str = SERVICE

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "service",
        "protocols",
        "capabilities",
        "started_at",
        "versions",
        "host",
        "sandboxes",
    )

    def __post_init__(self) -> None:
        if self.service != SERVICE:
            raise ValueError(f"hello.service must be {SERVICE!r}")
        check_time(self.started_at, "hello.started_at")
        if (
            not isinstance(self.protocols, tuple)
            or not self.protocols
            or any(isinstance(item, bool) or not isinstance(item, int) for item in self.protocols)
            or any(item < 1 for item in self.protocols)
            or len(set(self.protocols)) != len(self.protocols)
        ):
            raise ValueError("hello.protocols must be distinct positive integers")
        if (
            not isinstance(self.capabilities, tuple)
            or not all(isinstance(item, str) and item for item in self.capabilities)
            or len(set(self.capabilities)) != len(self.capabilities)
        ):
            raise ValueError("hello.capabilities must be distinct non-empty strings")
        if not isinstance(self.versions, Versions):
            raise ValueError("hello.versions must be Versions")
        if not isinstance(self.host, HostIdentity):
            raise ValueError("hello.host must be a HostIdentity")
        if not isinstance(self.sandboxes, tuple) or not all(
            isinstance(item, SandboxEntry) for item in self.sandboxes
        ):
            raise ValueError("hello.sandboxes must be a tuple of SandboxEntry")

    def supports(self, capability: str) -> bool:
        """``True`` if *capability* is offered."""
        return capability in self.capabilities

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "service": self.service,
            "protocols": list(self.protocols),
            "capabilities": list(self.capabilities),
            "started_at": format_time(self.started_at),
            "versions": self.versions.to_dict(),
            "host": self.host.to_dict(),
            "sandboxes": [item.to_dict() for item in self.sandboxes],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "hello"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            service=read_str(document, "service", what),
            protocols=tuple(read_int_list(document, "protocols", what)),
            capabilities=tuple(read_str_list(document, "capabilities", what)),
            started_at=read_time(document, "started_at", what),
            versions=Versions.from_dict(read_object(document, "versions", what)),
            host=HostIdentity.from_dict(read_object(document, "host", what)),
            sandboxes=tuple(
                SandboxEntry.from_dict(item) for item in read_list(document, "sandboxes", what)
            ),
        )
