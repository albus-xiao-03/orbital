"""Helpers of :mod:`orbital_core.bridges.executor.process_runner`: the pre-exec helper every
tool command starts through, its status report, and the process facts the executor reads from
``/proc`` (plan R1a 5.3, 6.7, D17, D18, D25).

The helper runs with the executor's own interpreter (``python -I``), single-threaded, still as
the executor's user, and in this order:

1. joins the command's cgroup, a leaf of the dispatch's cgroup that the executor's user owns,
   where one is given;
2. changes to the tool user with the ``CAP_SETUID`` and ``CAP_SETGID`` of the executor's grant
   (``CAP_SETUID``, ``CAP_SETGID`` and ``CAP_KILL``: S-LW as ``notes/R1a-amendment.md`` amends
   it), except where the tool user is the executor's own user, outside the protected profile;
3. clears its ambient capabilities and empties its other sets, so the command holds none;
4. sets ``no_new_privs``, so nothing the command executes gains a privilege;
5. sets ``PR_SET_PDEATHSIG`` to SIGKILL (a change of user clears it) and checks that its parent
   is still the executor, exiting otherwise;
6. enters the working directory as the tool user: the first of those it was given that it may
   enter;
7. executes the program, looked up on the command's own ``PATH`` as the tool user.

A status pipe tells the executor whether the program was executed or which step failed. A
program that cannot be found or executed is reported as a shell reports it, with status 127 or
126, so the command fails as it would have in a terminal.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import json
import os
import select
import shutil
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

PR_SET_PDEATHSIG = 1
PR_SET_CHILD_SUBREAPER = 36
PR_SET_NO_NEW_PRIVS = 38
PR_CAP_AMBIENT = 47
PR_CAP_AMBIENT_CLEAR_ALL = 4
LINUX_CAPABILITY_VERSION_3 = 0x20080522
# The helper's own failure (as env(1) reports one); never a command's status.
HELPER_FAILED = 125
NOT_FOUND_STATUS = 127
NOT_EXECUTABLE_STATUS = 126
STATUS_READY = b"R"
STATUS_LIMIT = 64 * 1024
PROC = Path("/proc")
BOOT_ID_PATH = PROC / "sys" / "kernel" / "random" / "boot_id"

SPEC_LIMIT = 16 * 1024 * 1024

_BOOTSTRAP = (
    "import sys\n"
    "sys.path.insert(0, {release!r})\n"
    "from orbital_core.bridges.executor.utils.process_runner import child_main\n"
    "child_main(int(sys.argv[1]))\n"
)


def bootstrap(release_dir: Path) -> str:
    """The helper's program text, run as ``python -I -c <text> <spec fd>``: the spec arrives
    on a pipe, so a long command line is limited only as the kernel limits the program's own
    arguments."""
    return _BOOTSTRAP.format(release=str(release_dir))


@dataclass(frozen=True, slots=True)
class HelperFailure:
    """The helper's step that failed, its message and the error number where one was given."""

    step: str
    error: str
    error_number: int | None = None

    @property
    def exit_status(self) -> int | None:
        """The status a shell gives for the same failure (127: not found, 126: not
        executable), or ``None`` when the command never reached its program."""
        if self.step != "exec":
            return None
        if self.error_number == errno.ENOENT:
            return NOT_FOUND_STATUS
        return NOT_EXECUTABLE_STATUS


def read_status(fd: int, timeout: float) -> bytes:
    """Everything the helper wrote on its status pipe until it closed (at the program's
    execution) or *timeout* seconds passed (``?timeout`` appended)."""
    deadline = time.monotonic() + timeout
    chunks = bytearray()
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return bytes(chunks) + b"?timeout"
        ready, _, _ = select.select([fd], [], [], left)
        if not ready:
            continue
        chunk = os.read(fd, 4096)
        if not chunk:
            return bytes(chunks)
        chunks += chunk
        if len(chunks) > STATUS_LIMIT:
            return bytes(chunks[:STATUS_LIMIT])


def helper_failure(status: bytes, returncode: int | None) -> HelperFailure:
    """The failure a status report other than :data:`STATUS_READY` describes."""
    text = status[1:] if status.startswith(STATUS_READY) else status
    try:
        document = json.loads(text.decode("utf-8")) if text else None
    except (UnicodeDecodeError, ValueError):
        document = None
    if isinstance(document, dict):
        number = document.get("errno")
        return HelperFailure(
            str(document.get("step", "helper")),
            str(document.get("error", "failed")),
            number if isinstance(number, int) and not isinstance(number, bool) else None,
        )
    if status.endswith(b"?timeout"):
        return HelperFailure("helper", "the pre-exec helper did not report within its time")
    return HelperFailure(
        "helper", f"the pre-exec helper ended without a report (exit status {returncode})"
    )


def find_program(name: str, path: str) -> str | None:
    """*name* as ``execve`` needs it: as given when it names a path, else the first executable
    of that name on *path* (as the current user may execute it), or ``None``."""
    if "/" in name:
        return name
    return shutil.which(name, mode=os.X_OK, path=path)


# --- the pre-exec helper (runs in the child, before the program) ------------------------------


def child_main(spec_fd: int) -> NoReturn:
    """Steps 1-7 of the module docstring, from the spec read on *spec_fd*; never returns."""
    step = "spec"
    status_fd = -1
    try:
        spec = json.loads(_read_all(spec_fd))
        status_fd = int(spec["status_fd"])
        os.set_inheritable(status_fd, False)
        leaf = spec.get("cgroup")
        if leaf:
            step = "cgroup"
            Path(str(leaf), "cgroup.procs").write_text(str(os.getpid()), encoding="ascii")
        libc = ctypes.CDLL(None, use_errno=True)
        if spec.get("change_user"):
            step = "user"
            uid, gid = int(spec["uid"]), int(spec["gid"])
            os.setgroups([int(item) for item in spec["groups"]])
            os.setresgid(gid, gid, gid)
            os.setresuid(uid, uid, uid)
            if os.getresuid() != (uid, uid, uid) or os.getresgid() != (gid, gid, gid):
                raise OSError("the user change did not take effect")
        step = "capabilities"
        if libc.prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_CAP_AMBIENT_CLEAR_ALL failed")
        drop_capabilities(libc)
        step = "no_new_privs"
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS failed")
        step = "parent"
        if libc.prctl(PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_SET_PDEATHSIG failed")
        if os.getppid() != int(spec["parent_pid"]):
            raise OSError("the executor is gone")
        step = "cwd"
        _enter([str(item) for item in spec["cwd"]])
        step = "exec"
        argv = [str(item) for item in spec["argv"]]
        program = find_program(argv[0], os.environ.get("PATH", ""))
        if program is None:
            raise FileNotFoundError(errno.ENOENT, "command not found", argv[0])
        os.write(status_fd, STATUS_READY)
        os.execve(program, argv, dict(os.environ))  # noqa: S606 - the command, as the tool user
    except BaseException as exc:  # every failure is reported, then the helper ends
        _report(status_fd, step, exc)
    os._exit(HELPER_FAILED)


def _read_all(fd: int) -> bytes:
    chunks = bytearray()
    try:
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                return bytes(chunks)
            chunks += chunk
            if len(chunks) > SPEC_LIMIT:
                raise ValueError("the spec is too large")
    finally:
        os.close(fd)


def _enter(directories: list[str]) -> None:
    """``chdir`` into the first of *directories* the current user may enter."""
    failure: OSError | None = None
    for directory in directories:
        try:
            os.chdir(directory)
        except OSError as exc:
            failure = exc
        else:
            return
    raise failure or OSError("no working directory was given")


def _report(status_fd: int, step: str, exc: BaseException) -> None:
    if status_fd < 0:
        return
    number = exc.errno if isinstance(exc, OSError) else None
    if isinstance(exc, OSError) and exc.filename is not None:
        message = f"{exc.filename}: {exc.strerror or exc}"
    else:
        message = f"{type(exc).__name__}: {exc}"
    report = json.dumps({"step": step, "error": message, "errno": number})
    with contextlib.suppress(OSError):
        os.write(status_fd, report.encode("utf-8"))


class _CapHeader(ctypes.Structure):
    _fields_ = (("version", ctypes.c_uint32), ("pid", ctypes.c_int))


class _CapData(ctypes.Structure):
    _fields_ = (
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    )


def drop_capabilities(libc: ctypes.CDLL) -> None:
    """Empty the effective, permitted and inheritable sets (``capset``): after the user change
    the helper needs no capability, and the program it executes gets none."""
    header = _CapHeader(LINUX_CAPABILITY_VERSION_3, 0)
    data = (_CapData * 2)()
    if libc.capset(ctypes.byref(header), data) != 0:
        raise OSError(ctypes.get_errno(), "capset failed")


def set_child_subreaper() -> bool:
    """``prctl(PR_SET_CHILD_SUBREAPER, 1)`` (D17): every orphan a tool command leaves becomes
    the executor's child instead of init's. ``False`` where the call is unavailable."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return int(libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)) == 0
    except (OSError, AttributeError):
        return False


# --- process facts (/proc) --------------------------------------------------------------------


def _stat_fields(pid: int) -> list[str] | None:
    """``/proc/<pid>/stat`` after the command name: the state is field 0 (the man page's 3)."""
    try:
        text = (PROC / str(pid) / "stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    _, _, rest = text.rpartition(")")
    fields = rest.split()
    return fields if len(fields) > 19 else None


def _stat_int(pid: int, index: int) -> int | None:
    fields = _stat_fields(pid)
    if fields is None:
        return None
    try:
        return int(fields[index])
    except ValueError:
        return None


def process_state(pid: int) -> str | None:
    """*pid*'s state letter (``R``, ``S``, ``T``, ``Z``, ...), or ``None`` once it is gone."""
    fields = _stat_fields(pid)
    return None if fields is None else fields[0]


def parent_pid(pid: int) -> int | None:
    """*pid*'s parent (the man page's field 4)."""
    return _stat_int(pid, 1)


def session_of(pid: int) -> int | None:
    """*pid*'s session id (field 6): every tool command starts its own."""
    return _stat_int(pid, 3)


def start_ticks(pid: int) -> int | None:
    """*pid*'s start time in clock ticks since boot (field 22), which tells a pid's reuse."""
    return _stat_int(pid, 19)


def process_uid(pid: int) -> int | None:
    """*pid*'s real user id, or ``None`` once it is gone."""
    try:
        text = (PROC / str(pid) / "status").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("Uid:"):
            parts = line.split()
            return int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    return None


def process_cmdline(pid: int) -> tuple[str, ...] | None:
    """*pid*'s argument vector, or ``None`` once it is gone (or for a zombie)."""
    try:
        raw = (PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    return tuple(item.decode("utf-8", errors="replace") for item in raw.rstrip(b"\0").split(b"\0"))


def all_pids() -> list[int]:
    """Every pid in ``/proc`` (this sandbox's processes)."""
    try:
        return sorted(int(entry.name) for entry in PROC.iterdir() if entry.name.isdigit())
    except OSError:
        return []


def boot_id() -> str:
    """This boot's id."""
    return BOOT_ID_PATH.read_text(encoding="ascii").strip()


def send_signal(pid: int, signal_number: int) -> str:
    """Signal *pid*: ``sent``, ``gone`` (no such process) or ``denied`` (the kernel refused
    it: ``EPERM``)."""
    try:
        os.kill(pid, signal_number)
    except ProcessLookupError:
        return "gone"
    except PermissionError:
        return "denied"
    return "sent"


def signal_group(group: int, signal_number: int) -> str:
    """Signal process group *group*, as :func:`send_signal` reports it."""
    try:
        os.killpg(group, signal_number)
    except ProcessLookupError:
        return "gone"
    except PermissionError:
        return "denied"
    return "sent"
