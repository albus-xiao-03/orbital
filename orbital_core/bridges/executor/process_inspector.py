"""Claude Code processes on the worker side (plan R1a 8.5; OD-16, OD-17, K-LOCAL).

Prevention is the launcher's (section 5.7): Claude Code starts only there, for an open dispatch.
A copy started on the worker side has no route and no login, so it is contained, never
prevented; detection supplements that, and everything it reads is agent-writable evidence.

A process is Claude Code when its executable is one of the worker sandbox's Claude Code programs
(``claude`` on the tool user's ``PATH``, through its links), by the file's identity or content,
never by its name, its flags or its environment:

- the kernel's ``/proc/<pid>/exe`` where the executor may read it (a process of the executor's
  own user: outside the protected profile, and the in-process tests);
- otherwise the program its command line names: its first argument, looked up on the tool
  user's ``PATH`` when it names no directory, and for an interpreter the script it runs (the
  kernel puts a ``#!`` script's path there itself).

A process that holds a session file open (``<config>/projects/<dir>/<uuid>.jsonl``) is Claude
Code too, where its descriptors can be read. A session file written in the tool user's
configuration directory while a dispatch is open is evidence for that dispatch: one root holds
the slot at a time.

Where it runs says what it is:

- ``nested``: inside a dispatch's tool tree. A contained copy (K-LOCAL), reported (the
  dispatch's record, the host's timeline), never prevented; the slot stays held while it runs,
  as one of the task's processes.
- ``foreign``: the tool user's, outside every dispatch's tree. Under the protected profile
  (OD-17) none can exist; one seen means the profile does not hold (``profile_violation``).
- ``other``: another user's, such as the worker sandbox's own agent: listed, holding nothing.

What escapes it, all of it agent-controlled: a modified copy, a native binary started under
another name where its executable cannot be read, a process made non-dumpable, another
configuration directory. A report says what was detected, never that anything was prevented.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orbital_core.bridges.executor.utils.process_runner import (
    PROC,
    all_pids,
    find_program,
    parent_pid,
    process_cmdline,
    process_uid,
    start_ticks,
)

CLAUDE_PROGRAM = "claude"
NESTED = "nested"
FOREIGN = "foreign"
OTHER = "other"
# How a process was recognised.
BY_EXECUTABLE = "executable"
BY_PROGRAM = "program"
BY_SESSION_FILE = "session_file"
# Interpreters whose first argument that is not an option is the script they run.
INTERPRETER = re.compile(r"^(python[0-9.]*|node(js)?|bun|deno)$")
# Options after which an interpreter runs no script (code or a module follows).
NO_SCRIPT = frozenset({"-c", "-m", "-e", "--eval", "-p", "--print"})
# Options whose value is the next argument.
WITH_VALUE = frozenset({"-W", "-X", "-r", "--require", "--import", "--loader"})
SCRIPT_SEARCH = 8
SESSION_FILE = re.compile(
    r"/projects/[^/]+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$"
)
LINK_LIMIT = 16
DIGEST_CACHE = 256
CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Program:
    """One Claude Code program: where it was found, the file's identity, size and content."""

    path: str
    device: int
    inode: int
    size: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size, "sha256": self.sha256}


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:  # noqa: PTH123 - a /proc link or any path, read as found
        while chunk := stream.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _link_chain(path: Path) -> Iterator[Path]:
    """*path*, each link it goes through and the file it resolves to (bounded)."""
    current = path
    for _ in range(LINK_LIMIT):
        yield current
        try:
            target = current.readlink()
        except OSError:
            return
        current = target if target.is_absolute() else current.parent / target
    return


class KnownPrograms:
    """The worker sandbox's Claude Code programs: ``claude`` on the tool user's ``PATH`` and
    the files its links lead to, each one's digest computed once per version of the file."""

    def __init__(self, tool_path: str) -> None:
        self._tool_path = tool_path
        self._digests: dict[tuple[int, int, int, int], str] = {}
        self.programs: tuple[Program, ...] = ()
        self.refresh()

    def refresh(self) -> None:
        """Look ``claude`` up again (cheap while nothing changed: each file is digested once)."""
        located = find_program(CLAUDE_PROGRAM, self._tool_path)
        found: list[Program] = []
        seen: set[tuple[int, int]] = set()
        if located is not None:
            for path in _link_chain(Path(located)):
                program = self._program(path)
                if program is not None and (program.device, program.inode) not in seen:
                    seen.add((program.device, program.inode))
                    found.append(program)
        self.programs = tuple(found)

    def _program(self, path: Path) -> Program | None:
        try:
            status = path.stat()
        except OSError:
            return None
        if not stat.S_ISREG(status.st_mode):
            return None
        digest = self._digest(str(path), status)
        if digest is None:
            return None
        return Program(str(path), status.st_dev, status.st_ino, status.st_size, digest)

    def _digest(self, path: str, status: os.stat_result) -> str | None:
        key = (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)
        cached = self._digests.get(key)
        if cached is not None:
            return cached
        try:
            digest = _file_sha256(path)
        except OSError:
            return None
        if len(self._digests) >= DIGEST_CACHE:
            self._digests.clear()
        self._digests[key] = digest
        return digest

    def match(self, path: str) -> Program | None:
        """The known program the file at *path* is (the same file, or one of the same size and
        content), or ``None``."""
        if not self.programs:
            return None
        try:
            status = Path(path).stat()
        except OSError:
            return None
        if not stat.S_ISREG(status.st_mode):
            return None
        for program in self.programs:
            if (status.st_dev, status.st_ino) == (program.device, program.inode):
                return program
        if status.st_size not in {program.size for program in self.programs}:
            return None
        digest = self._digest(path, status)
        for program in self.programs:
            if digest == program.sha256:
                return program
        return None

    def facts(self) -> list[dict[str, Any]]:
        return [program.to_dict() for program in self.programs]


@dataclass(frozen=True, slots=True)
class ClaudeProcess:
    """A Claude Code process: who and where it is, and how it was recognised."""

    pid: int
    start_ticks: int | None
    parent: int | None
    uid: int | None
    how: str
    program: str | None
    sessions: tuple[str, ...]

    @property
    def key(self) -> tuple[int, int | None]:
        """The process itself, not a later one under the same pid."""
        return (self.pid, self.start_ticks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "start_ticks": self.start_ticks,
            "parent": self.parent,
            "uid": self.uid,
            "how": self.how,
            "program": self.program,
            "sessions": list(self.sessions),
        }


@dataclass(frozen=True, slots=True)
class Inspection:
    """One look at the sandbox's Claude Code processes, by where each runs."""

    nested: Mapping[str, tuple[ClaudeProcess, ...]]
    foreign: tuple[ClaudeProcess, ...]
    other: tuple[ClaudeProcess, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            NESTED: {
                dispatch_id: [found.to_dict() for found in processes]
                for dispatch_id, processes in self.nested.items()
                if processes
            },
            FOREIGN: [found.to_dict() for found in self.foreign],
            OTHER: [found.to_dict() for found in self.other],
        }


def open_sessions(pid: int, proc: Path = PROC) -> tuple[str, ...] | None:
    """The ids of the session files *pid* holds open, or ``None`` when its descriptors cannot
    be read (another user's process, or one gone)."""
    try:
        entries = list((proc / str(pid) / "fd").iterdir())
    except OSError:
        return None
    found: set[str] = set()
    for entry in entries:
        with contextlib.suppress(OSError):
            match = SESSION_FILE.search(str(entry.readlink()))
            if match is not None:
                found.add(match.group(1))
    return tuple(sorted(found))


def session_files(config_dir: Path, since_ns: int) -> list[dict[str, Any]] | None:
    """The session files under *config_dir*'s ``projects`` written at or after *since_ns*
    (wall clock): each one's session id, directory and size. ``None`` when the directory
    cannot be read; ``[]`` when there is none."""
    projects = config_dir / "projects"
    try:
        directories = sorted(projects.iterdir())
    except FileNotFoundError:
        return []
    except OSError:
        return None
    found = []
    for directory in directories:
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for entry in entries:
            match = SESSION_FILE.search(f"/projects/{directory.name}/{entry.name}")
            if match is None:
                continue
            try:
                status = entry.stat()
            except OSError:
                continue
            if status.st_mtime_ns >= since_ns:
                found.append(
                    {
                        "session_id": match.group(1),
                        "directory": directory.name,
                        "size": status.st_size,
                    }
                )
    return found


def _placed(trees: Mapping[str, Iterable[int]]) -> dict[int, str]:
    """Each pid of *trees*, by the dispatch whose tree names it (the first that does)."""
    placed: dict[int, str] = {}
    for dispatch_id, tree in trees.items():
        for pid in tree:
            placed.setdefault(pid, dispatch_id)
    return placed


class ProcessInspector:
    """Finds the Claude Code processes of the sandbox and says where each runs."""

    def __init__(
        self,
        programs: KnownPrograms,
        *,
        tool_uid: int,
        tool_path: str,
        config_dir: Path | None = None,
    ) -> None:
        self.programs = programs
        self.tool_uid = tool_uid
        # The tool user's Claude Code configuration directory, where a copy writes its session
        # files (``None``: not watched).
        self.config_dir = config_dir
        self._tool_path = tool_path
        self._own_pid = os.getpid()

    def identify(self, pid: int) -> ClaudeProcess | None:
        """*pid* as a Claude Code process, or ``None`` (not one, gone, or a kernel thread)."""
        uid = process_uid(pid)
        argv = process_cmdline(pid)
        if uid is None or argv is None:
            return None
        ticks = start_ticks(pid)
        how, program = self._executable(pid, argv)
        sessions = open_sessions(pid) or ()
        if how is None and sessions:
            how = BY_SESSION_FILE
        if how is None:
            return None
        if start_ticks(pid) != ticks:
            return None  # the pid was reused while it was read
        return ClaudeProcess(pid, ticks, parent_pid(pid), uid, how, program, sessions)

    def _executable(self, pid: int, argv: tuple[str, ...]) -> tuple[str | None, str | None]:
        """How *pid*'s executable shows it is Claude Code, and the program it is."""
        exe = PROC / str(pid) / "exe"
        try:
            executable: str | None = str(exe.readlink())
        except OSError:
            executable = None  # another user's process: its executable cannot be read
        if executable is not None:
            found = self.programs.match(str(exe))
            if found is not None:
                return BY_EXECUTABLE, found.path
            # The kernel's executable is known; the command line only names its script.
            name = Path(executable.removesuffix(" (deleted)")).name
            candidates = [self._script(argv)] if INTERPRETER.match(name) else []
        else:
            candidates = [self._named(argv[0])]
            if INTERPRETER.match(Path(argv[0]).name):
                candidates.append(self._script(argv))
        for candidate in candidates:
            if candidate is None:
                continue
            found = self.programs.match(candidate)
            if found is not None:
                return BY_PROGRAM, found.path
        return None, None

    def _named(self, name: str) -> str | None:
        """The file a command line's first argument names: as given with a directory (an
        absolute one: a relative path needs the process's working directory), else looked up
        on the tool user's ``PATH``."""
        if "/" in name:
            return name if Path(name).is_absolute() else None
        return find_program(name, self._tool_path)

    def _script(self, argv: tuple[str, ...]) -> str | None:
        """The script an interpreter's command line runs, or ``None`` (code or a module)."""
        index = 1
        while index < min(len(argv), SCRIPT_SEARCH):
            argument = argv[index]
            if argument in NO_SCRIPT:
                return None
            if argument in WITH_VALUE:
                index += 2
                continue
            if argument.startswith("-") and argument != "-":
                index += 1
                continue
            return self._named(argument) if "/" in argument else None
        return None

    def inspect(
        self,
        trees: Callable[[], Mapping[str, Iterable[int]]],
        *,
        pids: Iterable[int] | None = None,
    ) -> Inspection:
        """Every Claude Code process among *pids* (default: the sandbox's), by where it runs:
        *trees* reads each live dispatch's tree's pids.

        The processes are listed before the trees are read: a process listed while it runs in
        a tree is then among that tree's pids, and a copy a tree forks meanwhile waits for the
        next look (read the other way round, it would look foreign). One still found outside
        every tree is placed by a second reading when it is the same process (its start
        ticks): the kernel shows a child in ``/proc`` a moment before it joins its parent's
        cgroup."""
        self.programs.refresh()
        listed = all_pids() if pids is None else list(pids)
        first = trees()
        placed = _placed(first)
        nested: dict[str, list[ClaudeProcess]] = {dispatch_id: [] for dispatch_id in first}
        foreign: list[ClaudeProcess] = []
        other: list[ClaudeProcess] = []
        for pid in listed:
            if pid == self._own_pid:
                continue
            found = self.identify(pid)
            if found is None:
                continue
            owner = placed.get(pid)
            if owner is not None:
                nested[owner].append(found)
            elif found.uid == self.tool_uid:
                foreign.append(found)
            else:
                other.append(found)
        if foreign:
            again = _placed(trees())
            outside: list[ClaudeProcess] = []
            for found in foreign:
                owner = again.get(found.pid)
                if owner is not None and start_ticks(found.pid) == found.start_ticks:
                    nested.setdefault(owner, []).append(found)
                else:
                    outside.append(found)
            foreign = outside
        return Inspection(
            {dispatch_id: tuple(found) for dispatch_id, found in nested.items()},
            tuple(foreign),
            tuple(other),
        )
