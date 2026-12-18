"""One sample of the host's resources and of each sandbox's workspace volume (plan R3 8.3,
D14). Every quantity is an integer with its unit in its key."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    read_enum,
    read_int,
    read_list,
    read_object,
    read_optional_int,
    read_optional_str,
    read_str,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)
from orbital_core.host.messages.hello import SandboxRole


def _check_text(value: object, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a non-blank string")


@dataclass(frozen=True, slots=True)
class MetricsHost:
    """The sampled host's identity: its name, the host instance and its macOS version
    (``None`` off macOS)."""

    name: str
    host_instance_id: str
    macos_version: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("name", "host_instance_id", "macos_version")

    def __post_init__(self) -> None:
        _check_text(self.name, "metrics.host.name")
        check_uuid(self.host_instance_id, "metrics.host.host_instance_id")
        if self.macos_version is not None:
            _check_text(self.macos_version, "metrics.host.macos_version")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "name": self.name,
            "host_instance_id": self.host_instance_id,
            "macos_version": self.macos_version,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "metrics.host"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            name=read_str(document, "name", what),
            host_instance_id=read_uuid(document, "host_instance_id", what),
            macos_version=read_optional_str(document, "macos_version", what),
        )


@dataclass(frozen=True, slots=True)
class DiskVolume:
    """The volume holding the sandboxes' storage: its use and its identity, with the path it
    holds."""

    used_bytes: int
    free_bytes: int
    mount_point: str
    file_system: str
    device: str
    holds: str

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "used_bytes",
        "free_bytes",
        "mount_point",
        "file_system",
        "device",
        "holds",
    )

    def __post_init__(self) -> None:
        check_non_negative_int(self.used_bytes, "metrics.disk.used_bytes")
        check_non_negative_int(self.free_bytes, "metrics.disk.free_bytes")
        for name in ("mount_point", "file_system", "device", "holds"):
            _check_text(getattr(self, name), f"metrics.disk.{name}")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "used_bytes": self.used_bytes,
            "free_bytes": self.free_bytes,
            "mount_point": self.mount_point,
            "file_system": self.file_system,
            "device": self.device,
            "holds": self.holds,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "metrics.disk"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            used_bytes=read_int(document, "used_bytes", what),
            free_bytes=read_int(document, "free_bytes", what),
            mount_point=read_str(document, "mount_point", what),
            file_system=read_str(document, "file_system", what),
            device=read_str(document, "device", what),
            holds=read_str(document, "holds", what),
        )


@dataclass(frozen=True, slots=True)
class SandboxVolume:
    """A sandbox's own workspace volume, measured inside it (``statvfs`` of its workdir) and
    labelled with the sandbox."""

    role: SandboxRole
    name: str | None
    workdir: str
    used_bytes: int
    free_bytes: int
    sampled_at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "role",
        "name",
        "workdir",
        "used_bytes",
        "free_bytes",
        "sampled_at",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.role, SandboxRole):
            raise ValueError("metrics.sandbox.role must be a SandboxRole")
        if self.name is not None:
            _check_text(self.name, "metrics.sandbox.name")
        _check_text(self.workdir, "metrics.sandbox.workdir")
        check_non_negative_int(self.used_bytes, "metrics.sandbox.used_bytes")
        check_non_negative_int(self.free_bytes, "metrics.sandbox.free_bytes")
        check_time(self.sampled_at, "metrics.sandbox.sampled_at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "role": self.role.value,
            "name": self.name,
            "workdir": self.workdir,
            "used_bytes": self.used_bytes,
            "free_bytes": self.free_bytes,
            "sampled_at": format_time(self.sampled_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "metrics.sandbox"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            role=read_enum(document, "role", SandboxRole, what),
            name=read_optional_str(document, "name", what),
            workdir=read_str(document, "workdir", what),
            used_bytes=read_int(document, "used_bytes", what),
            free_bytes=read_int(document, "free_bytes", what),
            sampled_at=read_time(document, "sampled_at", what),
        )


@dataclass(frozen=True, slots=True)
class MetricsSample:
    """The snapshot's ``metrics`` and the ``metrics`` status item.

    ``cpu_busy_permille`` is the busy share of CPU time between this sample and the previous
    one, from tick deltas, in thousandths; ``None`` for the first sample, which has no
    previous one.
    """

    sampled_at: datetime
    host: MetricsHost
    cpu_busy_permille: int | None
    memory_used_bytes: int
    memory_total_bytes: int
    disk: DiskVolume
    sandboxes: tuple[SandboxVolume, ...]

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "sampled_at",
        "host",
        "cpu_busy_permille",
        "memory_used_bytes",
        "memory_total_bytes",
        "disk",
        "sandboxes",
    )

    def __post_init__(self) -> None:
        check_time(self.sampled_at, "metrics.sampled_at")
        if not isinstance(self.host, MetricsHost):
            raise ValueError("metrics.host must be a MetricsHost")
        cpu = self.cpu_busy_permille
        if cpu is not None:
            check_non_negative_int(cpu, "metrics.cpu_busy_permille")
            if cpu > 1000:
                raise ValueError("metrics.cpu_busy_permille must be at most 1000")
        check_non_negative_int(self.memory_used_bytes, "metrics.memory_used_bytes")
        check_non_negative_int(self.memory_total_bytes, "metrics.memory_total_bytes")
        if self.memory_used_bytes > self.memory_total_bytes:
            raise ValueError("metrics.memory_used_bytes must not exceed memory_total_bytes")
        if not isinstance(self.disk, DiskVolume):
            raise ValueError("metrics.disk must be a DiskVolume")
        if not isinstance(self.sandboxes, tuple) or not all(
            isinstance(item, SandboxVolume) for item in self.sandboxes
        ):
            raise ValueError("metrics.sandboxes must be a tuple of SandboxVolume")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "sampled_at": format_time(self.sampled_at),
            "host": self.host.to_dict(),
            "cpu_busy_permille": self.cpu_busy_permille,
            "memory_used_bytes": self.memory_used_bytes,
            "memory_total_bytes": self.memory_total_bytes,
            "disk": self.disk.to_dict(),
            "sandboxes": [item.to_dict() for item in self.sandboxes],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "metrics"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            sampled_at=read_time(document, "sampled_at", what),
            host=MetricsHost.from_dict(read_object(document, "host", what)),
            cpu_busy_permille=read_optional_int(document, "cpu_busy_permille", what),
            memory_used_bytes=read_int(document, "memory_used_bytes", what),
            memory_total_bytes=read_int(document, "memory_total_bytes", what),
            disk=DiskVolume.from_dict(read_object(document, "disk", what)),
            sandboxes=tuple(
                SandboxVolume.from_dict(item) for item in read_list(document, "sandboxes", what)
            ),
        )
