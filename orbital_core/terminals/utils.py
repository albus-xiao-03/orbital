"""Small helpers of the terminals package (plan R3 6.1, 7.1).

- ``proc_start_time``: a process's start time, in clock ticks since boot, from
  ``/proc/<pid>/stat``. With the pid it names one process for good, since a pid can be
  reused but not with the same start time: the relay's proxy admits only the TUI it launched
  by both (R3 7.1). ``boot_id`` names the boot, so the relay's record of a TUI process stays
  exact across a reboot. ``process_running`` tells whether that process still runs (a zombie
  has ended).
- ``set_window_size`` and ``window_size``: ``TIOCSWINSZ`` and ``TIOCGWINSZ``. Setting the size
  on the PTY's master makes the kernel send ``SIGWINCH`` to the terminal's foreground process
  group.
- ``terminal_environment``: a child's explicit environment, with no ORBITAL variable but the
  marker (D18), and ``TERM`` set.
"""

from __future__ import annotations

import fcntl
import secrets
import struct
import termios
from collections.abc import Mapping
from pathlib import Path

from orbital_core.bridges.utils import child_environment

MARKER_VARIABLE = "ORBITAL_TERMINAL_MARKER"
"""Carried by every terminal child (R3 6.1), so its process tree can be found and ended. Its
value is a random identifier, not a credential."""
DEFAULT_TERM = "xterm-256color"
DEFAULT_ROWS = 24
DEFAULT_COLUMNS = 80
MAX_DIMENSION = 10_000
"""The largest window size accepted, in rows or columns (``struct winsize`` holds 65535)."""

BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")

_WINSIZE = struct.Struct("HHHH")
_STATE_INDEX = 0
_START_TIME_INDEX = 19
"""``/proc/<pid>/stat``'s field 22 (``starttime``), counted from 0 after the closing
parenthesis that ends field 2, the name: fields 3 (state) to 22 are indices 0 to 19 (proc(5))."""


def proc_start_time(pid: int, proc: Path = Path("/proc")) -> int | None:
    """*pid*'s start time in clock ticks since boot, or ``None`` when no such process exists."""
    fields = _stat_fields(pid, proc)
    if fields is None:
        return None
    value = fields[_START_TIME_INDEX]
    return int(value) if value.isdigit() else None


def process_running(pid: int, start_time: int, proc: Path = Path("/proc")) -> bool:
    """``True`` while the process *pid* started at *start_time* runs: not ended, not a zombie
    waiting to be reaped, and its pid not reused (another start time)."""
    fields = _stat_fields(pid, proc)
    return (
        fields is not None
        and fields[_STATE_INDEX] not in ("Z", "X", "x")
        and fields[_START_TIME_INDEX] == str(start_time)
    )


def _stat_fields(pid: int, proc: Path) -> list[str] | None:
    """``/proc/<pid>/stat``'s fields from 3 (state) on, or ``None``. The name (field 2) may hold
    spaces and parentheses, so the fields are counted after its last ``)``."""
    try:
        text = (proc / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    _, closing, rest = text.rpartition(")")
    if not closing:
        return None
    fields = rest.split()
    return fields if len(fields) > _START_TIME_INDEX else None


def boot_id(path: Path = BOOT_ID_PATH) -> str:
    """This boot's id, as the kernel gives it."""
    return path.read_text(encoding="ascii").strip()


def check_window_size(rows: int, columns: int) -> None:
    """Refuse a size of zero, a negative one, or one beyond ``MAX_DIMENSION``."""
    for name, value in (("rows", rows), ("columns", columns)):
        if not 0 < value <= MAX_DIMENSION:
            raise ValueError(f"{name} must be between 1 and {MAX_DIMENSION}, not {value}")


def set_window_size(fd: int, rows: int, columns: int) -> None:
    """Set the terminal *fd*'s window size (``TIOCSWINSZ``)."""
    check_window_size(rows, columns)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, _WINSIZE.pack(rows, columns, 0, 0))


def window_size(fd: int) -> tuple[int, int]:
    """The terminal *fd*'s window size, as ``(rows, columns)`` (``TIOCGWINSZ``)."""
    packed = fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(_WINSIZE.size))
    rows, columns, _, _ = _WINSIZE.unpack(packed)
    return int(rows), int(columns)


def new_marker() -> str:
    """A fresh marker value for one terminal child."""
    return secrets.token_hex(16)


def terminal_environment(
    source: Mapping[str, str],
    marker: str,
    *,
    keep: frozenset[str] = frozenset(),
    term: str = DEFAULT_TERM,
) -> dict[str, str]:
    """*source* without any ``ORBITAL_`` variable except *keep*'s, plus ``TERM`` (*term*,
    unless *source* sets one) and the marker (R3 6.1; D18)."""
    environment = child_environment(source, keep=keep)
    environment.setdefault("TERM", term)
    environment[MARKER_VARIABLE] = marker
    return environment
