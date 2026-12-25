"""The process owner: the only way the launcher starts Claude Code (plan R1a section 5.7, D23).

For each dispatch it creates a cgroup (``cgroup.freeze``, ``cgroup.kill``), a per-launch
directory holding a hard link to the pinned binary, and a Landlock ruleset, then starts the
process from the launcher's main thread, which lives as long as the launcher. The child is a
short pre-exec helper run with the launcher's own interpreter, single-threaded, which in this
order:

1. joins the dispatch's cgroup (still as the launcher's user, the cgroup's owner), and for a
   terminal launch then makes the terminal its controlling terminal (below);
2. builds the Landlock ruleset;
3. drops to ``claude-run`` with the ``CAP_SETUID`` and ``CAP_SETGID`` of the launcher's grant
   (``CAP_SETUID``, ``CAP_SETGID`` and ``CAP_KILL``: S-LG2 as ``notes/R1a-amendment.md``
   amends it);
4. clears its ambient capabilities and empties its other sets, so the executed program holds
   none (a change between two non-root users keeps them otherwise);
5. for a terminal launch, marks its project trusted in Claude Code's own state (below);
6. only then sets ``PR_SET_PDEATHSIG`` to SIGKILL, since a change of user clears it, and checks
   that its parent is still the launcher, exiting otherwise;
7. sets ``no_new_privs`` and applies the ruleset;
8. executes the binary through the per-launch link, with the explicit environment and flags it
   was given.

No trampoline runs under the ruleset: the helper applies it and executes the binary. A status
pipe tells the launcher whether the binary was executed or which step failed. The link is
removed once the process has started (at its first sign of life: a hook call or a line of
output; for a script the interpreter must still open it by that path).

A terminal launch starts the interactive process (plan R3 sections 6.1 and 6.2). Its caller
opens the terminal and gives its slave side, which the process gets as its standard input,
output and error, with no pipes. The helper, the leader of a new session, makes that terminal
its controlling terminal (``TIOCSCTTY``) right after it joins the cgroup, before it changes
user or applies the ruleset, so Ctrl-C and a resize reach the process as signals, as in a
real terminal. A print launch has its pipes and no terminal step.

A terminal launch also marks its project, the plan's working directory, trusted, as the
interactive program asks before it works in a folder. After the capability drop, as the run
user, the helper sets ``projects[<project>].hasTrustDialogAccepted`` in the run user's
``~/.claude.json``, Claude Code's own state (:func:`accept_trust`). It writes that file in
place, never a new file renamed over it: the ruleset, built before the user change, names the
file by the inode it opened then. An absent file fails the launch (``trust``): a file made
now would be outside the ruleset, which leaves out the paths that do not exist.

The kernel's ``cgroup.events`` confirms a freeze (``frozen 1``) and an exit (``populated 0``).
At its own start the launcher kills every dispatch cgroup a previous incarnation left, and
records what it found, so no Claude Code process a crashed launcher left runs past its next
start.

The parent-death signal ends the process when the launcher dies: the kernel delivers it because
the launcher's ``CAP_KILL`` lets it signal ``claude-run``. It reaches that process alone (a
child of a fork does not inherit it); whatever else the dispatch's cgroup holds ends at the
launcher's next start, as above.
"""

from __future__ import annotations

import contextlib
import ctypes
import fcntl
import json
import logging
import os
import pwd
import select
import signal
import stat
import subprocess
import termios
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.launcher.landlock_rules import (
    LandlockRules,
    create_ruleset,
    restrict_self,
)

LOG = logging.getLogger(__name__)

CGROUP_PREFIX = "orbital-d-"
EXE_DIR = "exe"
BIN_DIR = "bin"
RETIRED_DIR = "retired"
SHELL_NAME = "orbital-shell"
PREFIX_NAME = "orbital-exec"
GIT_NAME = "git"
PR_SET_PDEATHSIG = 1
PR_CAP_AMBIENT = 47
PR_CAP_AMBIENT_CLEAR_ALL = 4
LINUX_CAPABILITY_VERSION_3 = 0x20080522
HELPER_FAILED = 126
STATUS_READY = b"R"
STATUS_LIMIT = 64 * 1024
START_TIMEOUT_SECONDS = 30.0
# Claude Code's own umask, set explicitly: never the launcher's (``077``), so the files it
# creates in the project tree stay readable to the worker side's users.
CHILD_UMASK = 0o002
POLL_SECONDS = 0.005
BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
# A terminal launch's trust (``accept_trust``): the key Claude Code keeps per folder in its
# own state, and the largest state file the helper changes.
TRUST_KEY = "hasTrustDialogAccepted"
TRUST_FILE_LIMIT = 32 * 1024 * 1024

_BOOTSTRAP = (
    "import sys\n"
    "sys.path.insert(0, {release!r})\n"
    "from orbital_core.launcher.process_owner import child_main\n"
    "child_main(sys.argv[1])\n"
)
_WRAPPER = (
    "#!{python} -I\n"
    "import sys\n"
    "sys.path.insert(0, {release!r})\n"
    "from orbital_core.launcher.{module} import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)
WRAPPERS = {
    SHELL_NAME: "shell_shim",
    PREFIX_NAME: "exec_client",
    GIT_NAME: "git_shim",
}


class LaunchError(Exception):
    """The process did not start; *step* names the step that failed (``cgroup``, ``terminal``
    for a terminal launch, ``landlock``, ``user``, ``capabilities``, ``trust`` for a terminal
    launch, ``parent``, ``ruleset``, ``exec``, ``helper``)."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"{step}: {message}")
        self.step = step
        self.message = message


class CgroupError(OSError):
    """A cgroup file could not be read or written."""


@dataclass(frozen=True, slots=True)
class RunUser:
    """The user Claude Code runs as, and its home (its configuration and transcripts)."""

    name: str
    uid: int
    gid: int
    home: Path

    @classmethod
    def lookup(cls, name: str, home: Path | None = None) -> RunUser:
        """The user database's entry for *name*; ``ValueError`` if there is none or it is root."""
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            raise ValueError(f"the run user {name!r} does not exist") from None
        if entry.pw_uid == 0:
            raise ValueError("Claude Code never runs as root")
        return cls(name, entry.pw_uid, entry.pw_gid, home or Path(entry.pw_dir))


# --- process facts ----------------------------------------------------------------------------


def boot_id() -> str:
    """This boot's id (``/proc/sys/kernel/random/boot_id``)."""
    return BOOT_ID_PATH.read_text(encoding="ascii").strip()


def _stat_fields(pid: int) -> list[str] | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return text[text.rindex(")") + 2 :].split()


def start_ticks(pid: int) -> int | None:
    """*pid*'s start time in clock ticks since boot (``/proc/<pid>/stat`` field 22)."""
    fields = _stat_fields(pid)
    return None if fields is None else int(fields[19])


def process_state(pid: int) -> str | None:
    """*pid*'s state letter (``R``, ``S``, ``D``, ``Z``, ...), or ``None`` once it is gone."""
    fields = _stat_fields(pid)
    return None if fields is None else fields[0]


def process_cmdline(pid: int) -> tuple[str, ...] | None:
    """*pid*'s argument vector, or ``None`` once it is gone (or for a kernel thread)."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    return tuple(
        part.decode("utf-8", errors="replace") for part in raw.rstrip(b"\x00").split(b"\x00")
    )


def process_uid(pid: int) -> int | None:
    """*pid*'s real user id, or ``None`` once it is gone."""
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("Uid:"):
            return int(line.split()[1])
    return None


def process_cgroup(pid: int) -> str | None:
    """*pid*'s cgroup v2 path (``/a/b``), or ``None`` once it is gone."""
    try:
        text = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("0::"):
            return line[3:]
    return None


def incarnation(pid: int, launcher_instance: str) -> ProcessIncarnation | None:
    """The incarnation of *pid*: launcher instance + pid + start time + boot id."""
    ticks = start_ticks(pid)
    if ticks is None:
        return None
    return ProcessIncarnation(launcher_instance, pid, ticks, boot_id())


# --- cgroups ------------------------------------------------------------------------------------


class Cgroup:
    """One cgroup v2 directory the launcher owns (a dispatch's)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @property
    def name(self) -> str:
        return self.path.name

    def exists(self) -> bool:
        return (self.path / "cgroup.procs").is_file()

    def procs(self) -> list[int]:
        """The pids in this cgroup (``cgroup.procs``); empty once it is gone."""
        try:
            text = (self.path / "cgroup.procs").read_text(encoding="ascii")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise CgroupError(exc.errno or 0, f"cannot read {self.path}/cgroup.procs") from exc
        return [int(line) for line in text.split()]

    def events(self) -> dict[str, int]:
        """``cgroup.events``: ``populated`` and ``frozen``, as the kernel reports them."""
        try:
            text = (self.path / "cgroup.events").read_text(encoding="ascii")
        except FileNotFoundError:
            return {"populated": 0, "frozen": 0}
        except OSError as exc:
            raise CgroupError(exc.errno or 0, f"cannot read {self.path}/cgroup.events") from exc
        found: dict[str, int] = {}
        for line in text.splitlines():
            key, _, value = line.partition(" ")
            if value.strip().isdigit():
                found[key] = int(value)
        return found

    @property
    def populated(self) -> bool:
        return self.events().get("populated", 0) == 1

    @property
    def frozen(self) -> bool:
        return self.events().get("frozen", 0) == 1

    def _write(self, name: str, value: str) -> None:
        try:
            (self.path / name).write_text(value, encoding="ascii")
        except OSError as exc:
            raise CgroupError(exc.errno or 0, f"cannot write {self.path}/{name}: {exc}") from exc

    def _wait(self, key: str, value: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            if self.events().get(key, 0) == value:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_SECONDS)

    def freeze(self, timeout: float = 5.0) -> bool:
        """Freeze every process in the cgroup; ``True`` once the kernel confirms ``frozen 1``."""
        self._write("cgroup.freeze", "1")
        return self._wait("frozen", 1, timeout)

    def thaw(self) -> None:
        self._write("cgroup.freeze", "0")

    def kill(self, timeout: float = 5.0) -> bool:
        """SIGKILL every process in the cgroup; ``True`` once the kernel confirms ``populated
        0``."""
        if not self.exists():
            return True
        self._write("cgroup.kill", "1")
        return self._wait("populated", 0, timeout)

    def remove(self) -> bool:
        """Remove the (empty) cgroup; ``False`` while it still holds a process."""
        try:
            self.path.rmdir()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True


def cgroup_usable(path: Path) -> str | None:
    """Why *path* cannot hold the launcher's dispatch cgroups, or ``None`` when it can: a
    cgroup v2 directory the launcher may create children in."""
    if not (path / "cgroup.procs").is_file():
        return f"{path} is not a cgroup v2 directory"
    if not os.access(path, os.W_OK | os.X_OK):
        return f"{path} is not delegated to the launcher's user"
    if not os.access(path / "cgroup.procs", os.W_OK):
        return f"{path}/cgroup.procs is not delegated to the launcher's user"
    return None


# --- per-launch directories -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LaunchDirectory:
    """``<launches>/<dispatch>/``: ``exe/<binary>`` (the hard link, the only path the binary may
    be executed by) and ``bin/`` (ORBITAL's forwarding programs for this launch)."""

    root: Path
    exe: Path
    shell: Path
    prefix: Path
    git: Path

    @property
    def exe_dir(self) -> Path:
        return self.exe.parent

    @property
    def bin_dir(self) -> Path:
        return self.shell.parent

    @property
    def retired_dir(self) -> Path:
        return self.root / RETIRED_DIR

    def remove_link(self) -> bool:
        """Retire the hard link; ``True`` if it is gone from the executable directory.

        The link is first moved into a directory no rule covers, then removed. A process
        executing the binary again through ``/proc/self/exe`` reaches the file's (removed)
        directory entry, and the ruleset's check walks up from that entry's directory: had the
        link only been removed in place, that walk would still meet the executable directory's
        rule (measured on Linux 7.0.14 during development)."""
        retired = self.retired_dir / self.exe.name
        try:
            self.exe.rename(retired)
        except FileNotFoundError:
            return not self.exe.exists()
        except OSError:
            return False
        with contextlib.suppress(FileNotFoundError):
            retired.unlink()
        return True

    def link_present(self) -> bool:
        return self.exe.exists()


@dataclass(frozen=True, slots=True)
class LaunchPlan:
    """Everything one launch needs; ``argv[0]`` is the per-launch link.

    ``terminal_fd`` is set for a terminal launch only: the slave side of the terminal the caller
    opened, which the process gets as its standard input, output and error and as its
    controlling terminal. The caller keeps it, and closes it once the launch has returned or
    failed.

    ``trust_file``, for a terminal launch only, is the run user's ``~/.claude.json``, where the
    helper marks ``cwd`` trusted before the binary starts (:func:`accept_trust`)."""

    dispatch_id: str
    argv: tuple[str, ...]
    environment: Mapping[str, str]
    cwd: Path
    rules: LandlockRules
    run_user: RunUser
    cgroup: Cgroup
    terminal_fd: int | None = None
    trust_file: Path | None = None

    def __post_init__(self) -> None:
        fd = self.terminal_fd
        if fd is not None and (isinstance(fd, bool) or not isinstance(fd, int) or fd < 0):
            raise ValueError("a launch plan's terminal_fd is a descriptor or None")
        trust = self.trust_file
        if trust is not None:
            if not isinstance(trust, Path) or not trust.is_absolute():
                raise ValueError("a launch plan's trust_file is an absolute Path or None")
            if fd is None:
                raise ValueError("a launch plan's trust_file is for a terminal launch only")


@dataclass(slots=True)
class Launched:
    """A process the helper executed: its handle, incarnation and cgroup. A terminal launch's
    process has no pipes (its ``stdin``, ``stdout`` and ``stderr`` are ``None``): its caller
    holds the terminal's master side."""

    process: subprocess.Popen[bytes]
    incarnation: ProcessIncarnation
    cgroup: Cgroup
    directory: LaunchDirectory | None = None
    started_monotonic: float = field(default_factory=time.monotonic)

    @property
    def pid(self) -> int:
        return self.process.pid


class ProcessOwner:
    """Cgroups, per-launch directories and the start of each process (section 5.7)."""

    def __init__(
        self,
        *,
        cgroup_parent: Path,
        launches_dir: Path,
        release_dir: Path,
        python: str,
        launcher_instance: str,
        child_umask: int = CHILD_UMASK,
        log: logging.Logger | None = None,
    ) -> None:
        self.cgroup_parent = cgroup_parent
        self.launches_dir = launches_dir
        self.release_dir = release_dir
        self.python = python
        self.launcher_instance = launcher_instance
        self.child_umask = child_umask
        self.log = log or LOG
        self._launch_lock = threading.Lock()

    # --- state left by a previous incarnation ---------------------------------------------

    def cgroup_problem(self) -> str | None:
        """Why no dispatch cgroup can be created, or ``None``."""
        return cgroup_usable(self.cgroup_parent)

    def leftover_cgroups(self) -> list[Cgroup]:
        """Every dispatch cgroup under the parent (a previous incarnation's, at start)."""
        try:
            entries = sorted(self.cgroup_parent.iterdir())
        except OSError:
            return []
        return [
            Cgroup(entry)
            for entry in entries
            if entry.name.startswith(CGROUP_PREFIX) and entry.is_dir()
        ]

    def sweep(self, timeout: float = 5.0) -> list[dict[str, Any]]:
        """Kill and remove every dispatch cgroup a previous incarnation left; what was found."""
        found: list[dict[str, Any]] = []
        for cgroup in self.leftover_cgroups():
            try:
                pids = cgroup.procs()
                killed = cgroup.kill(timeout)
            except CgroupError as exc:
                found.append({"cgroup": cgroup.name, "error": str(exc)})
                continue
            found.append(
                {
                    "cgroup": cgroup.name,
                    "pids": pids,
                    "killed": killed,
                    "removed": cgroup.remove() if killed else False,
                }
            )
        for entry in self._launch_directories():
            _remove_tree(entry)
        return found

    def _launch_directories(self) -> list[Path]:
        try:
            return [entry for entry in self.launches_dir.iterdir() if entry.is_dir()]
        except OSError:
            return []

    # --- per launch ------------------------------------------------------------------------

    def create_cgroup(self, dispatch_id: str) -> Cgroup:
        """The dispatch's own cgroup, fresh; raises :class:`LaunchError` (``cgroup``)."""
        problem = self.cgroup_problem()
        if problem is not None:
            raise LaunchError("cgroup", problem)
        cgroup = Cgroup(self.cgroup_parent / (CGROUP_PREFIX + dispatch_id))
        try:
            cgroup.path.mkdir(mode=0o755)
        except FileExistsError:
            raise LaunchError("cgroup", f"{cgroup.path} already exists") from None
        except OSError as exc:
            raise LaunchError("cgroup", f"cannot create {cgroup.path}: {exc}") from None
        return cgroup

    def prepare(self, dispatch_id: str, claude_bin: Path) -> LaunchDirectory:
        """``<launches>/<dispatch>/`` with its hard link and forwarding programs; raises
        :class:`LaunchError` (``link``)."""
        root = self.launches_dir / dispatch_id
        exe_dir = root / EXE_DIR
        bin_dir = root / BIN_DIR
        try:
            self.launches_dir.mkdir(mode=0o711, exist_ok=True)
            if self.launches_dir.stat().st_uid != os.geteuid():
                raise OSError(f"{self.launches_dir} belongs to another user")
            self.launches_dir.chmod(0o711)
            root.mkdir(mode=0o711)
            exe_dir.mkdir(mode=0o711)
            bin_dir.mkdir(mode=0o711)
            (root / RETIRED_DIR).mkdir(mode=0o700)
            for path in (root, exe_dir, bin_dir):
                path.chmod(0o711)
            exe = exe_dir / claude_bin.name
            os.link(claude_bin, exe, follow_symlinks=True)
        except OSError as exc:
            raise LaunchError("link", f"cannot prepare the launch directory: {exc}") from None
        python = os.path.realpath(self.python)
        paths = {}
        for name, module in WRAPPERS.items():
            path = bin_dir / name
            text = _WRAPPER.format(python=python, release=str(self.release_dir), module=module)
            try:
                path.write_text(text, encoding="utf-8")
                path.chmod(0o755)
            except OSError as exc:
                raise LaunchError("link", f"cannot write {path}: {exc}") from None
            paths[name] = path
        return LaunchDirectory(root, exe, paths[SHELL_NAME], paths[PREFIX_NAME], paths[GIT_NAME])

    def discard(self, directory: LaunchDirectory) -> None:
        """Remove a launch directory (after the process ended)."""
        _remove_tree(directory.root)

    def launch(self, plan: LaunchPlan, *, require_main_thread: bool = True) -> Launched:
        """Start the process; raises :class:`LaunchError` naming the step that failed.

        It must run on the launcher's main thread: the parent-death signal follows the thread
        that forked."""
        if require_main_thread and threading.current_thread() is not threading.main_thread():
            raise LaunchError("thread", "a launch must come from the launcher's main thread")
        with self._launch_lock:
            return self._launch(plan)

    def _launch(self, plan: LaunchPlan) -> Launched:
        stdio = subprocess.PIPE
        if plan.terminal_fd is not None:
            if not os.isatty(plan.terminal_fd):
                raise LaunchError("terminal", f"descriptor {plan.terminal_fd} is not a terminal")
            stdio = plan.terminal_fd
        read_fd, write_fd = os.pipe()
        spec = {
            "status_fd": write_fd,
            "cgroup": str(plan.cgroup.path),
            "rules": plan.rules.to_dict(),
            "uid": plan.run_user.uid,
            "gid": plan.run_user.gid,
            "groups": [plan.run_user.gid],
            "parent_pid": os.getpid(),
            "argv": list(plan.argv),
        }
        if plan.terminal_fd is not None:
            spec["terminal"] = True
        if plan.trust_file is not None:
            spec["trust"] = {"file": str(plan.trust_file), "project": str(plan.cwd)}
        argv = [
            self.python,
            "-I",
            "-c",
            _BOOTSTRAP.format(release=str(self.release_dir)),
            json.dumps(spec),
        ]
        try:
            process = subprocess.Popen(  # noqa: S603 - the launcher's own interpreter and helper
                argv,
                stdin=stdio,
                stdout=stdio,
                stderr=stdio,
                env=dict(plan.environment),
                cwd=plan.cwd,
                pass_fds=(write_fd,),
                start_new_session=True,
                umask=self.child_umask,
            )
        except OSError as exc:
            os.close(read_fd)
            os.close(write_fd)
            raise LaunchError("helper", f"cannot start the pre-exec helper: {exc}") from None
        os.close(write_fd)
        try:
            status = _read_status(read_fd, START_TIMEOUT_SECONDS)
        finally:
            os.close(read_fd)
        if status != STATUS_READY:
            _reap(process)
            raise LaunchError(*_failure(status, process.returncode))
        found = incarnation(process.pid, self.launcher_instance)
        if found is None:
            _reap(process)
            raise LaunchError("exec", "the process exited before it could be identified")
        return Launched(process, found, plan.cgroup)


def _read_status(fd: int, timeout: float) -> bytes:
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


def _failure(status: bytes, returncode: int | None) -> tuple[str, str]:
    text = status[1:] if status.startswith(STATUS_READY) else status
    try:
        document = json.loads(text.decode("utf-8")) if text else None
    except (UnicodeDecodeError, ValueError):
        document = None
    if isinstance(document, dict):
        return str(document.get("step", "helper")), str(document.get("error", "failed"))
    if status.endswith(b"?timeout"):
        return "helper", "the pre-exec helper did not report within its time"
    return "helper", f"the pre-exec helper ended without a report (exit status {returncode})"


def _reap(process: subprocess.Popen[bytes]) -> None:
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    for stream in (process.stdin, process.stdout, process.stderr):
        if stream is not None:
            stream.close()


def _remove_tree(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    for child in sorted(path.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        with contextlib.suppress(OSError):
            if child.is_dir() and not child.is_symlink():
                child.rmdir()
            else:
                child.unlink()
    with contextlib.suppress(OSError):
        path.rmdir()


# --- the pre-exec helper (runs in the child, before the binary) -------------------------------


def child_main(spec_text: str) -> NoReturn:
    """Steps 1-8 of the module docstring; never returns."""
    step = "spec"
    status_fd = -1
    try:
        spec = json.loads(spec_text)
        status_fd = int(spec["status_fd"])
        step = "cgroup"
        Path(spec["cgroup"], "cgroup.procs").write_text(str(os.getpid()), encoding="ascii")
        if spec.get("terminal") is True:
            step = "terminal"
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            if os.tcgetpgrp(0) != os.getpgrp():
                raise OSError("the terminal did not become the controlling terminal")
        step = "landlock"
        ruleset, _ = create_ruleset(LandlockRules.from_dict(spec["rules"]))
        step = "user"
        uid, gid = int(spec["uid"]), int(spec["gid"])
        groups = [int(item) for item in spec["groups"]]
        os.setgroups(groups)
        os.setresgid(gid, gid, gid)
        os.setresuid(uid, uid, uid)
        if os.getresuid() != (uid, uid, uid) or os.getresgid() != (gid, gid, gid):
            raise OSError("the user change did not take effect")
        step = "capabilities"
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_CAP_AMBIENT_CLEAR_ALL failed")
        _drop_capabilities(libc)
        trust = spec.get("trust")
        if trust is not None:
            step = "trust"
            accept_trust(Path(trust["file"]), str(trust["project"]))
        step = "parent"
        if libc.prctl(PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "PR_SET_PDEATHSIG failed")
        if os.getppid() != int(spec["parent_pid"]):
            raise OSError("the launcher is gone")
        step = "ruleset"
        restrict_self(ruleset)
        step = "exec"
        argv = [str(item) for item in spec["argv"]]
        os.set_inheritable(status_fd, False)
        os.write(status_fd, STATUS_READY)
        os.execve(argv[0], argv, dict(os.environ))  # noqa: S606 - the per-launch link
    except BaseException as exc:  # every failure is reported, then the helper ends
        if status_fd >= 0:
            report = json.dumps({"step": step, "error": f"{type(exc).__name__}: {exc}"})
            with contextlib.suppress(OSError):
                os.write(status_fd, report.encode("utf-8"))
    os._exit(HELPER_FAILED)


class _CapHeader(ctypes.Structure):
    _fields_ = (("version", ctypes.c_uint32), ("pid", ctypes.c_int))


class _CapData(ctypes.Structure):
    _fields_ = (
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    )


def _drop_capabilities(libc: ctypes.CDLL) -> None:
    """Empty the effective, permitted and inheritable sets (``capset``): after the user change
    the process needs no capability, and the program it executes gets none."""
    header = _CapHeader(LINUX_CAPABILITY_VERSION_3, 0)
    data = (_CapData * 2)()
    if libc.capset(ctypes.byref(header), data) != 0:
        raise OSError(ctypes.get_errno(), "capset failed")


def accept_trust(path: Path, project: str) -> bool:
    """Mark *project* trusted in Claude Code's own state at *path*, the run user's
    ``~/.claude.json``: ``projects[project].hasTrustDialogAccepted`` becomes ``true``, every
    other key kept. Returns whether the file was written: nothing is written when the key is
    already ``true``.

    The file is never opened through a link, and is changed only when it is a regular file of
    at most :data:`TRUST_FILE_LIMIT` bytes holding a JSON object whose ``projects``, and whose
    entry for *project*, are objects when present; otherwise :class:`OSError` (an absent file
    too) or :class:`ValueError`, and the file is left as it was. It is written back in place,
    keeping its inode and mode, with two-space indentation, then synced; a failure while it
    writes (a full disk) can leave it damaged."""
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"{path} is not a regular file")
        if info.st_size > TRUST_FILE_LIMIT:
            raise OSError(f"{path} is larger than {TRUST_FILE_LIMIT} bytes")
        data = b""
        while len(data) <= TRUST_FILE_LIMIT:
            chunk = os.pread(fd, TRUST_FILE_LIMIT + 1 - len(data), len(data))
            if not chunk:
                break
            data += chunk
        if len(data) > TRUST_FILE_LIMIT:
            raise OSError(f"{path} is larger than {TRUST_FILE_LIMIT} bytes")
        try:
            encoded = _trusted_state(data, path, project)
        except RecursionError:
            raise ValueError(f"{path} nests too deeply") from None
        if encoded is None:
            return False
        if len(encoded) > TRUST_FILE_LIMIT:
            raise ValueError(f"{path} would be larger than {TRUST_FILE_LIMIT} bytes")
        view = memoryview(encoded)
        written = 0
        while written < len(view):
            count = os.pwrite(fd, view[written:], written)
            if count <= 0:
                raise OSError(f"{path}: the write made no progress")
            written += count
        os.ftruncate(fd, len(view))
        os.fsync(fd)
        return True
    finally:
        os.close(fd)


def _trusted_state(data: bytes, path: Path, project: str) -> bytes | None:
    """*data*, the state file's bytes, with *project* marked trusted, as written back, or
    ``None`` when it is marked already; :class:`ValueError` when *data* is not such a file."""
    document = json.loads(data.decode("utf-8"), parse_constant=_no_constant)
    if not isinstance(document, dict):
        raise ValueError(f"{path} does not hold a JSON object")
    projects = document.setdefault("projects", {})
    if not isinstance(projects, dict):
        raise ValueError(f"{path}: its projects are not an object")
    entry = projects.setdefault(project, {})
    if not isinstance(entry, dict):
        raise ValueError(f"{path}: the entry for {project} is not an object")
    if entry.get(TRUST_KEY) is True:
        return None
    entry[TRUST_KEY] = True
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    # A lone surrogate, which JSON (and the CLI) writes as an escape, goes back as its escape.
    return text.encode("utf-8", "backslashreplace")


def _no_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not a JSON value")


def is_regular_executable(path: Path) -> bool:
    """``True`` for a regular file someone may execute (not through a symbolic link)."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and bool(info.st_mode & 0o111)


def describe_programs(pids: Sequence[int]) -> list[dict[str, Any]]:
    """Each pid's argument vector and user, for the launcher record (the arguments' first
    element and count only: an argument can carry text)."""
    described = []
    for pid in pids:
        argv = process_cmdline(pid)
        described.append(
            {
                "pid": pid,
                "uid": process_uid(pid),
                "program": None if argv is None else argv[0],
                "arguments": None if argv is None else len(argv),
            }
        )
    return described
