"""One Claude Code process the launcher started (R1a section 6.1)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_uuid,
    read_int,
    read_str,
    read_uuid,
    require_exact_keys,
    require_object,
)

BOOT_ID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass(frozen=True, slots=True)
class ProcessIncarnation:
    """Launcher instance + pid + start time + boot id: no two processes share it.

    ``start_ticks`` is field 22 of ``/proc/<pid>/stat`` (clock ticks since boot) and
    ``boot_id`` the kernel's ``/proc/sys/kernel/random/boot_id``, so a reused pid or a reboot
    gives a different incarnation. A dispatch has at most one.
    """

    launcher_instance: str
    pid: int
    start_ticks: int
    boot_id: str

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"launcher_instance", "pid", "start_ticks", "boot_id"}
    )

    def __post_init__(self) -> None:
        check_uuid(self.launcher_instance, "launcher_instance")
        for name in ("pid", "start_ticks"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if not isinstance(self.boot_id, str) or BOOT_ID_PATTERN.fullmatch(self.boot_id) is None:
            raise ValueError("boot_id must be the kernel's lowercase boot id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "launcher_instance": self.launcher_instance,
            "pid": self.pid,
            "start_ticks": self.start_ticks,
            "boot_id": self.boot_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "process"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            launcher_instance=read_uuid(document, "launcher_instance", what),
            pid=read_int(document, "pid", what),
            start_ticks=read_int(document, "start_ticks", what),
            boot_id=read_str(document, "boot_id", what),
        )
