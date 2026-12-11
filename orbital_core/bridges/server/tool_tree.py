"""Each dispatch's tool tree on the worker side (plan R1a 5.3, 6.6, 6.7, 8.2 step 6; D17, D25).

Under the protected profile (S-LW) the sandbox's supervisor delegates a cgroup subtree to the
executor's user. Each dispatch gets a cgroup there, ``orbital-d-<dispatch>``, and each of its
commands a leaf in it, ``t-<n>``, which the command's processes cannot leave: the tool user
owns none of the files. So:

- a freeze is the kernel's ``frozen 1`` on the dispatch's cgroup;
- ending one command (its client went away) is ``cgroup.kill`` on its leaf, and ending every
  tool of the dispatch is ``cgroup.kill`` on the dispatch's cgroup;
- "every process ended" is the kernel's ``populated 0`` (a zombie does not count).

Before that kill, the executor sends SIGTERM to each process of the tree (its ``CAP_KILL`` lets
it signal the tool user's processes: S-LW as ``notes/R1a-amendment.md`` amends it) and counts
the results: ``sent``, ``gone`` or ``denied``.

Without a delegated cgroup (an unsupported profile, and the in-process tests) a tree is
followed by sessions: each command starts in its own. Where the executor is a child subreaper,
the orphans it inherits belong to every open tree as well. A freeze is then SIGSTOP, and every
fact is evidence only. The executor reaps the orphans it inherits; never a child whose status
the process runner still has to collect.

At its start the executor kills and removes every dispatch cgroup an earlier incarnation left,
recording what it found, so no tool outlives an executor crash beyond its next start.
"""

from __future__ import annotations

import contextlib
import os
import signal
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orbital_core.bridges.executor.utils.process_runner import (
    all_pids,
    parent_pid,
    process_cmdline,
    process_state,
    process_uid,
    send_signal,
    session_of,
)

CGROUP_PREFIX = "orbital-d-"
LEAF_PREFIX = "t-"
POLL_SECONDS = 0.005
STOP_ROUNDS = 3


class CgroupError(OSError):
    """A cgroup file could not be read or written."""


class CgroupDir:
    """One cgroup v2 directory the executor owns: a dispatch's, or one of its leaves."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @property
    def name(self) -> str:
        return self.path.name

    def exists(self) -> bool:
        return (self.path / "cgroup.procs").is_file()

    def create(self) -> None:
        try:
            self.path.mkdir(mode=0o755)
        except OSError as exc:
            raise CgroupError(exc.errno or 0, f"cannot create {self.path}: {exc}") from exc

    def procs(self) -> list[int]:
        """The pids in this cgroup itself (``cgroup.procs``); empty once it is gone."""
        try:
            text = (self.path / "cgroup.procs").read_text(encoding="ascii")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise CgroupError(exc.errno or 0, f"cannot read {self.path}/cgroup.procs") from exc
        return [int(line) for line in text.split()]

    def children(self) -> list[CgroupDir]:
        try:
            entries = sorted(self.path.iterdir())
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise CgroupError(exc.errno or 0, f"cannot list {self.path}") from exc
        return [CgroupDir(entry) for entry in entries if (entry / "cgroup.procs").is_file()]

    def all_procs(self) -> list[int]:
        """The pids in this cgroup and every cgroup below it."""
        found = self.procs()
        for child in self.children():
            found.extend(child.all_procs())
        return sorted(set(found))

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

    def freeze(self, timeout: float) -> bool:
        """Freeze every process below; ``True`` once the kernel confirms ``frozen 1``."""
        self._write("cgroup.freeze", "1")
        return self._wait("frozen", 1, timeout)

    def thaw(self) -> None:
        self._write("cgroup.freeze", "0")

    def kill(self, timeout: float) -> bool:
        """SIGKILL every process below; ``True`` once the kernel confirms ``populated 0``."""
        if not self.exists():
            return True
        self._write("cgroup.kill", "1")
        return self._wait("populated", 0, timeout)

    def remove(self) -> bool:
        """Remove the (empty) cgroup and its leaves; ``False`` while a process remains."""
        for child in self.children():
            if not child.remove():
                return False
        try:
            self.path.rmdir()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True


def cgroup_problem(path: Path) -> str | None:
    """Why *path* cannot hold the executor's dispatch cgroups, or ``None`` when it can: a
    cgroup v2 directory the executor may create children in and move processes within."""
    if not (path / "cgroup.procs").is_file():
        return f"{path} is not a cgroup v2 directory"
    if not os.access(path, os.W_OK | os.X_OK):
        return f"{path} is not delegated to the executor's user"
    if not os.access(path / "cgroup.procs", os.W_OK):
        return f"{path}/cgroup.procs is not delegated to the executor's user"
    return None


def describe_programs(pids: list[int]) -> list[dict[str, Any]]:
    """Each pid's program and user, for the record (the program's name and the number of its
    arguments only: an argument can carry text)."""
    described = []
    for pid in pids:
        argv = process_cmdline(pid)
        described.append(
            {
                "pid": pid,
                "uid": process_uid(pid),
                "program": None if argv is None else Path(argv[0]).name,
                "arguments": None if argv is None else len(argv),
            }
        )
    return described


class ToolTree:
    """One dispatch's tool tree: its cgroup and leaves (the kernel's facts), or its sessions
    (evidence only)."""

    def __init__(self, dispatch_id: str, cgroup: CgroupDir | None, trees: ToolTrees) -> None:
        self.dispatch_id = dispatch_id
        self.cgroup = cgroup
        self._trees = trees
        self._leaves: dict[str, CgroupDir] = {}
        self._sessions: dict[str, int] = {}
        self._lock = threading.Lock()

    @property
    def kernel(self) -> bool:
        """``True`` when the kernel's cgroup facts stand behind this tree."""
        return self.cgroup is not None

    def leaf(self, tool_id: str, ordinal: int) -> Path | None:
        """A fresh leaf for one command (its cgroup's path for the helper), or ``None`` when
        the tree has no cgroup. Raises :class:`CgroupError`."""
        if self.cgroup is None:
            return None
        leaf = CgroupDir(self.cgroup.path / f"{LEAF_PREFIX}{ordinal}")
        leaf.create()
        with self._lock:
            self._leaves[tool_id] = leaf
        return leaf.path

    def track(self, tool_id: str, pid: int) -> None:
        """Remember a command's session (its pid, since it starts its own)."""
        with self._lock:
            self._sessions[tool_id] = pid

    def pids(self) -> list[int]:
        """The live processes of the tree (zombies excluded)."""
        if self.cgroup is not None:
            try:
                return self.cgroup.all_procs()
            except CgroupError:
                return []
        with self._lock:
            sessions = set(self._sessions.values())
        found = {pid for pid in all_pids() if session_of(pid) in sessions}
        found.update(self._trees.orphans())
        return sorted(pid for pid in found if process_state(pid) not in (None, "Z", "X"))

    def tool_pids(self, tool_id: str) -> list[int]:
        """The live processes one command started (its leaf, or its session)."""
        with self._lock:
            leaf = self._leaves.get(tool_id)
            session = self._sessions.get(tool_id)
        if leaf is not None:
            try:
                return leaf.procs()
            except CgroupError:
                return []
        if session is None:
            return []
        return [
            pid
            for pid in all_pids()
            if session_of(pid) == session and process_state(pid) not in (None, "Z", "X")
        ]

    def populated(self) -> bool:
        if self.cgroup is not None:
            try:
                return self.cgroup.populated
            except CgroupError:
                return True
        return bool(self.pids())

    def frozen(self) -> bool:
        """The kernel's ``frozen 1``; without a cgroup, every process stopped."""
        if self.cgroup is not None:
            try:
                return self.cgroup.frozen
            except CgroupError:
                return False
        pids = self.pids()
        return bool(pids) and all(process_state(pid) in ("T", "t") for pid in pids)

    def freeze(self, timeout: float) -> bool:
        """Freeze the tree; ``True`` once confirmed (the kernel's fact, or every process seen
        stopped)."""
        if self.cgroup is not None:
            if not self.cgroup.exists():
                return True
            return self.cgroup.freeze(timeout)
        for _ in range(STOP_ROUNDS):
            for pid in self.pids():
                send_signal(pid, signal.SIGSTOP)
        return self.frozen() or not self.pids()

    def thaw(self) -> None:
        if self.cgroup is not None:
            with contextlib.suppress(CgroupError):
                self.cgroup.thaw()
            return
        for pid in self.pids():
            send_signal(pid, signal.SIGCONT)

    def signal(self, signal_number: int) -> dict[str, int]:
        """Signal every process of the tree; how many were ``sent``, ``gone`` or ``denied``."""
        counts = {"sent": 0, "gone": 0, "denied": 0}
        for pid in self.pids():
            counts[send_signal(pid, signal_number)] += 1
        return counts

    def kill_tool(self, tool_id: str, timeout: float) -> bool:
        """End one command and everything it started; ``True`` once nothing of it is left."""
        with self._lock:
            leaf = self._leaves.get(tool_id)
        if leaf is not None:
            try:
                return leaf.kill(timeout)
            except CgroupError:
                return False
        return _kill_until(lambda: self.tool_pids(tool_id), timeout)

    def kill(self, timeout: float) -> bool:
        """End every process of the tree; ``True`` once confirmed (``populated 0``)."""
        if self.cgroup is not None:
            try:
                return self.cgroup.kill(timeout)
            except CgroupError:
                return False
        return _kill_until(self.pids, timeout)

    def remove(self) -> bool:
        """Remove the dispatch's cgroup and its leaves once empty."""
        if self.cgroup is None:
            return True
        with contextlib.suppress(CgroupError):
            if self.cgroup.exists() and self.cgroup.frozen:
                self.cgroup.thaw()
        return self.cgroup.remove()

    def facts(self) -> dict[str, Any]:
        """What the tree shows now: its cgroup's state (or none) and its processes."""
        pids = self.pids()
        cgroup: dict[str, Any] | None = None
        if self.cgroup is not None:
            try:
                events = self.cgroup.events()
            except CgroupError:
                events = {}
            cgroup = {
                "name": self.cgroup.name,
                "populated": events.get("populated", 0) == 1,
                "frozen": events.get("frozen", 0) == 1,
            }
        return {
            "evidence": "kernel" if self.kernel else "sessions",
            "cgroup": cgroup,
            "pids": pids,
        }


def _kill_until(pids: Callable[[], list[int]], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        found = pids()
        if not found:
            return True
        if time.monotonic() >= deadline:
            return False
        for pid in found:
            send_signal(pid, signal.SIGKILL)
        time.sleep(POLL_SECONDS * 4)


class ToolTrees:
    """The executor's delegated subtree (or none) and the orphans it inherits."""

    def __init__(
        self,
        parent: Path | None,
        *,
        children: Callable[[], frozenset[int]],
        children_lock: threading.Lock,
        subreaper: bool,
    ) -> None:
        self.parent = parent
        self._children = children
        self._children_lock = children_lock
        self.subreaper = subreaper
        self._own_pid = os.getpid()

    @property
    def kernel(self) -> bool:
        return self.parent is not None

    def problem(self) -> str | None:
        """Why no dispatch cgroup can be created, or ``None`` (also without a parent)."""
        return None if self.parent is None else cgroup_problem(self.parent)

    def leftovers(self) -> list[CgroupDir]:
        """Every dispatch cgroup under the parent (an earlier incarnation's, at start)."""
        if self.parent is None:
            return []
        return [
            CgroupDir(entry)
            for entry in sorted(self.parent.iterdir())
            if entry.name.startswith(CGROUP_PREFIX) and (entry / "cgroup.procs").is_file()
        ]

    def sweep(self, timeout: float) -> list[dict[str, Any]]:
        """Kill and remove every dispatch cgroup an earlier incarnation left; what was found."""
        found = []
        for cgroup in self.leftovers():
            try:
                pids = cgroup.all_procs()
            except CgroupError:
                pids = []
            entry: dict[str, Any] = {
                "cgroup": cgroup.name,
                "programs": describe_programs(pids),
            }
            try:
                entry["killed"] = cgroup.kill(timeout)
            except CgroupError as exc:
                entry["killed"] = False
                entry["error"] = str(exc)
            if cgroup.frozen:
                with contextlib.suppress(CgroupError):
                    cgroup.thaw()
            entry["removed"] = cgroup.remove()
            found.append(entry)
        return found

    def create(self, dispatch_id: str) -> ToolTree:
        """A dispatch's tree, with a fresh cgroup under the parent where there is one; raises
        :class:`CgroupError`."""
        if self.parent is None:
            return ToolTree(dispatch_id, None, self)
        cgroup = CgroupDir(self.parent / f"{CGROUP_PREFIX}{dispatch_id}")
        if cgroup.exists():
            cgroup.kill(5.0)
            if not cgroup.remove():
                raise CgroupError(0, f"{cgroup.path} is left from before and cannot be removed")
        cgroup.create()
        return ToolTree(dispatch_id, cgroup, self)

    def detached(self, dispatch_id: str) -> ToolTree:
        """The tree of a dispatch whose tools no longer run (no cgroup is created)."""
        return ToolTree(dispatch_id, None, self)

    def orphans(self) -> list[int]:
        """The live orphans the executor inherited as a subreaper (never one of the runner's
        own children)."""
        if not self.subreaper:
            return []
        with self._children_lock:
            known = self._children()
        return [
            pid
            for pid in all_pids()
            if pid not in known
            and parent_pid(pid) == self._own_pid
            and process_state(pid) not in (None, "Z", "X")
        ]

    def reap(self) -> list[tuple[int, int]]:
        """Collect every inherited orphan that has exited: ``(pid, wait status)``."""
        if not self.subreaper:
            return []
        reaped = []
        with self._children_lock:
            known = self._children()
            for pid in all_pids():
                if pid in known or process_state(pid) != "Z":
                    continue
                if parent_pid(pid) != self._own_pid:
                    continue
                with contextlib.suppress(ChildProcessError):
                    done, status = os.waitpid(pid, os.WNOHANG)
                    if done == pid:
                        reaped.append((pid, status))
        return reaped
