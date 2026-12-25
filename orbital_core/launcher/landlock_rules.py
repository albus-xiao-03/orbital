"""The Landlock ruleset of a launched Claude Code process (plan R1a section 5.7, D23).

The ruleset names what the process may execute, read and write; the kernel refuses every other
program and path, whichever tool or library asks, with symbolic links resolved. It is built by
the process owner's pre-exec helper while it is still the launcher's user, and applied after the
change to ``claude-run`` (with ``no_new_privs``), immediately before the binary is executed, so
no trampoline runs under it.

Rules are hierarchies: an access right granted on a directory covers every file beneath it, and
a check walks the path of the file actually opened. The pinned binary is therefore executable
only through the per-launch directory that holds its hard link (never through its install path,
which shares the inode), and only while that link exists. A single file can also carry a rule,
for the rights that apply to files (the interpreter and the dynamic loader, which the kernel
opens for execution when a script or an ELF program starts).

A device node may carry a rule as a device: the interactive process's ``/dev/tty`` (plan R3
sections 6.1 and 6.2) may be opened, read, written and sent terminal requests
(``IOCTL_DEV``), which a file rule's rights do not include. The terminal it inherits on its
standard streams was opened before the ruleset, which does not restrict it.

Only the filesystem is handled: network reach is the sandbox's policy (S-LG2). The handled
rights are those of the kernel's ABI, up to the ones this module knows.
"""

from __future__ import annotations

import ctypes
import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from orbital_core.launcher.utils import LANDLOCK_CREATE_RULESET, landlock_abi

LANDLOCK_ADD_RULE = 445
LANDLOCK_RESTRICT_SELF = 446
LANDLOCK_RULE_PATH_BENEATH = 1
PR_SET_NO_NEW_PRIVS = 38
O_PATH = getattr(os, "O_PATH", 0o10000000)

EXECUTE = 1 << 0
WRITE_FILE = 1 << 1
READ_FILE = 1 << 2
READ_DIR = 1 << 3
REMOVE_DIR = 1 << 4
REMOVE_FILE = 1 << 5
MAKE_CHAR = 1 << 6
MAKE_DIR = 1 << 7
MAKE_REG = 1 << 8
MAKE_SOCK = 1 << 9
MAKE_FIFO = 1 << 10
MAKE_BLOCK = 1 << 11
MAKE_SYM = 1 << 12
REFER = 1 << 13
TRUNCATE = 1 << 14
IOCTL_DEV = 1 << 15

ABI_1_RIGHTS = (1 << 13) - 1
#: The filesystem rights each ABI version adds (2: REFER, 3: TRUNCATE, 5: IOCTL_DEV).
ABI_RIGHTS = {1: ABI_1_RIGHTS, 2: REFER, 3: TRUNCATE, 5: IOCTL_DEV}
#: The rights that apply to a single file; a file rule may carry only these.
FILE_RIGHTS = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE | IOCTL_DEV

READ_RIGHTS = READ_FILE | READ_DIR
EXECUTE_RIGHTS = EXECUTE | READ_RIGHTS
#: Writing a hierarchy: files, directories and symbolic links may be created, changed,
#: renamed and removed. Device nodes, FIFOs and sockets may not be created.
WRITE_RIGHTS = (
    READ_RIGHTS
    | WRITE_FILE
    | REMOVE_DIR
    | REMOVE_FILE
    | MAKE_DIR
    | MAKE_REG
    | MAKE_SYM
    | REFER
    | TRUNCATE
)
#: Using a device node: open it, read and write it, and send it requests (``ioctl``, handled
#: from ABI 5); never create one.
DEVICE_RIGHTS = READ_FILE | WRITE_FILE | IOCTL_DEV


class LandlockError(OSError):
    """The ruleset could not be built or applied; the process must not start."""


@dataclass(frozen=True, slots=True)
class LandlockRules:
    """What a launched process may execute, read and write, and the device nodes it may use
    as devices (*devices*, :data:`DEVICE_RIGHTS`); absolute paths."""

    execute: tuple[Path, ...] = ()
    read: tuple[Path, ...] = ()
    write: tuple[Path, ...] = ()
    devices: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        for name in ("execute", "read", "write", "devices"):
            for path in getattr(self, name):
                if not isinstance(path, Path) or not path.is_absolute():
                    raise ValueError(f"landlock {name} paths must be absolute Paths")

    def to_dict(self) -> dict[str, list[str]]:
        """The form the pre-exec helper receives; ``devices`` only when there are any."""
        document = {
            "execute": [str(path) for path in self.execute],
            "read": [str(path) for path in self.read],
            "write": [str(path) for path in self.write],
        }
        if self.devices:
            document["devices"] = [str(path) for path in self.devices]
        return document

    @classmethod
    def from_dict(cls, document: dict[str, object]) -> LandlockRules:
        """Parse :meth:`to_dict`'s form."""

        def paths(name: str) -> tuple[Path, ...]:
            value = document.get(name, [])
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"landlock {name} must be a list of paths")
            return tuple(Path(item) for item in value)

        return cls(paths("execute"), paths("read"), paths("write"), paths("devices"))

    def entries(self) -> list[tuple[Path, int]]:
        """Each path with the rights asked for it (a path named twice gets the union)."""
        merged: dict[Path, int] = {}
        for rights, paths in (
            (READ_RIGHTS, self.read),
            (EXECUTE_RIGHTS, self.execute),
            (WRITE_RIGHTS, self.write),
            (DEVICE_RIGHTS, self.devices),
        ):
            for path in paths:
                merged[path] = merged.get(path, 0) | rights
        return list(merged.items())


def handled_rights(abi: int) -> int:
    """Every filesystem right ABI version *abi* handles."""
    rights = 0
    for version, added in ABI_RIGHTS.items():
        if abi >= version:
            rights |= added
    return rights


def _libc() -> ctypes.CDLL:
    try:
        return ctypes.CDLL(None, use_errno=True)
    except OSError as exc:
        raise LandlockError(exc.errno or 0, f"libc is not available ({exc})") from None


class _RulesetAttr(ctypes.Structure):
    _fields_ = (("handled_access_fs", ctypes.c_uint64),)


class _PathBeneathAttr(ctypes.Structure):
    # The kernel's struct is packed (12 bytes); pack 1 lays it out the same under either
    # layout, and Python 3.14 asks for the layout to be named (older versions ignore it).
    _layout_ = "ms"
    _pack_ = 1
    _fields_ = (("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32))


def create_ruleset(rules: LandlockRules, *, abi: int | None = None) -> tuple[int, int]:
    """Build the ruleset; return its file descriptor and the ABI used. Raises
    :class:`LandlockError` if Landlock is unavailable or a path cannot be added. A path that
    does not exist is skipped: nothing beneath it can be reached either."""
    version = landlock_abi() if abi is None else abi
    if version is None or version < 1:
        raise LandlockError(0, "Landlock is not available on this kernel")
    handled = handled_rights(version)
    libc = _libc()
    syscall = libc.syscall
    syscall.restype = ctypes.c_long
    attr = _RulesetAttr(handled)
    ruleset = syscall(
        ctypes.c_long(LANDLOCK_CREATE_RULESET),
        ctypes.byref(attr),
        ctypes.c_size_t(ctypes.sizeof(attr)),
        ctypes.c_uint32(0),
    )
    if ruleset < 0:
        errno = ctypes.get_errno()
        raise LandlockError(errno, f"landlock_create_ruleset failed: {os.strerror(errno)}")
    try:
        for path, rights in rules.entries():
            _add_path(syscall, int(ruleset), path, rights & handled)
    except BaseException:
        os.close(int(ruleset))
        raise
    return int(ruleset), version


def _add_path(syscall: Callable[..., Any], ruleset: int, path: Path, rights: int) -> None:
    try:
        fd = os.open(path, O_PATH | os.O_CLOEXEC)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise LandlockError(exc.errno or 0, f"cannot open {path} for its rule ({exc})") from None
    try:
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            rights &= FILE_RIGHTS
        if not rights:
            return
        beneath = _PathBeneathAttr(rights, fd)
        result = syscall(
            ctypes.c_long(LANDLOCK_ADD_RULE),
            ctypes.c_int(ruleset),
            ctypes.c_int(LANDLOCK_RULE_PATH_BENEATH),
            ctypes.byref(beneath),
            ctypes.c_uint32(0),
        )
        if result < 0:
            errno = ctypes.get_errno()
            raise LandlockError(errno, f"landlock_add_rule failed on {path}: {os.strerror(errno)}")
    finally:
        os.close(fd)


def restrict_self(ruleset: int) -> None:
    """Set ``no_new_privs`` and enforce *ruleset* on the calling thread, for good; closes it."""
    libc = _libc()
    try:
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            errno = ctypes.get_errno()
            raise LandlockError(errno, f"PR_SET_NO_NEW_PRIVS failed: {os.strerror(errno)}")
        syscall = libc.syscall
        syscall.restype = ctypes.c_long
        result = syscall(
            ctypes.c_long(LANDLOCK_RESTRICT_SELF), ctypes.c_int(ruleset), ctypes.c_uint32(0)
        )
        if result < 0:
            errno = ctypes.get_errno()
            raise LandlockError(errno, f"landlock_restrict_self failed: {os.strerror(errno)}")
    finally:
        os.close(ruleset)


def interpreter_paths(executable: str | os.PathLike[str]) -> tuple[Path, ...]:
    """An interpreter's real path and its ELF loader, both opened for execution when a script
    using it starts (the loader is read from the program's ``PT_INTERP``)."""
    real = Path(os.path.realpath(executable))
    found = [real]
    loader = elf_interpreter(real)
    if loader is not None:
        found.append(Path(os.path.realpath(loader)))
    return tuple(found)


def elf_interpreter(path: Path) -> str | None:
    """The ``PT_INTERP`` path of the ELF program at *path*, or ``None`` (not ELF, static)."""
    try:
        with path.open("rb") as handle:
            header = handle.read(64)
            if len(header) < 64 or header[:4] != b"\x7fELF" or header[4] != 2:
                return None
            order: Literal["little", "big"] = "little" if header[5] == 1 else "big"
            phoff = int.from_bytes(header[32:40], order)
            phentsize = int.from_bytes(header[54:56], order)
            phnum = int.from_bytes(header[56:58], order)
            for index in range(phnum):
                handle.seek(phoff + index * phentsize)
                entry = handle.read(phentsize)
                if len(entry) < 56 or int.from_bytes(entry[0:4], order) != 3:
                    continue
                offset = int.from_bytes(entry[8:16], order)
                size = int.from_bytes(entry[32:40], order)
                handle.seek(offset)
                return handle.read(size).rstrip(b"\x00").decode("utf-8", errors="strict")
    except (OSError, UnicodeDecodeError):
        return None
    return None


def existing(paths: Iterable[Path]) -> tuple[Path, ...]:
    """The *paths* that exist, in order and without repeats."""
    seen: list[Path] = []
    for path in paths:
        if path not in seen and path.exists():
            seen.append(path)
    return tuple(seen)
