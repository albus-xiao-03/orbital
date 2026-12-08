"""Helpers of :mod:`orbital_core.bridges.executor.claude_code_executor`: what a tool command from
Claude Code may carry, its tool user, and the environment, arguments and working directory it
runs with (plan R1a 5.3, 7.4, D18).

A command arrives from the launcher's exec client as ``{"v": 1, "dispatch_id", "argv" |
"shell", "cwd", "env"}``. The environment is filtered here again, with the exec client's own
allowlist: no ``ORBITAL_`` variable, no credential and nothing that changes how programs load
reaches a tool. ``PATH``, ``HOME``, ``USER``, ``LOGNAME`` and ``SHELL`` are the tool user's, set
here.
"""

from __future__ import annotations

import hashlib
import os
import pwd
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.utils import canonical_json, is_uuid

PROTOCOL_VERSION = 1
REQUEST_KEYS = frozenset({"v", "dispatch_id", "argv", "shell", "cwd", "env"})
# The exec client's allowlist (launcher/exec_client.py), kept here a second time: nothing in an
# agent sandbox imports the launcher (section 9).
FORWARDED = frozenset(
    {
        "TERM",
        "LANG",
        "LANGUAGE",
        "TZ",
        "COLUMNS",
        "LINES",
        "NO_COLOR",
        "FORCE_COLOR",
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "GIT_EDITOR",
        "GIT_TERMINAL_PROMPT",
    }
)
NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MAX_VARIABLES = 128
MAX_VALUE_CHARS = 64 * 1024
MAX_ARGUMENTS = 65536
MAX_PATH_CHARS = 4096


@dataclass(frozen=True, slots=True)
class ToolRequest:
    """One tool command as the exec client sent it: an argument vector or a shell command
    line, the directory it ran from, and its forwarded variables."""

    dispatch_id: str | None
    argv: tuple[str, ...] | None
    shell: str | None
    cwd: str | None
    env: Mapping[str, str]

    @classmethod
    def from_dict(cls, document: Mapping[str, Any]) -> ToolRequest:
        """Strictly parse a ``POST /e1/run`` body; raises ``ValueError``."""
        unknown = set(document) - REQUEST_KEYS
        if unknown:
            raise ValueError(f"unknown fields: {', '.join(sorted(unknown))}")
        version = document.get("v")
        if isinstance(version, bool) or version != PROTOCOL_VERSION:
            raise ValueError(f"v must be {PROTOCOL_VERSION}")
        dispatch_id = document.get("dispatch_id")
        if dispatch_id is not None and not is_uuid(dispatch_id):
            raise ValueError("dispatch_id must be a dispatch id or null")
        argv = document.get("argv")
        shell = document.get("shell")
        if (argv is None) == (shell is None):
            raise ValueError("exactly one of argv and shell is needed")
        parsed_argv: tuple[str, ...] | None = None
        if argv is not None:
            if not isinstance(argv, list) or not argv or len(argv) > MAX_ARGUMENTS:
                raise ValueError("argv must be a non-empty list of arguments")
            parsed_argv = tuple(_text(item, "an argument") for item in argv)
            if not parsed_argv[0]:
                raise ValueError("argv[0] must name a program")
        if shell is not None and not _text(shell, "the shell command").strip():
            raise ValueError("the shell command is empty")
        cwd = document.get("cwd")
        if cwd is not None and (len(_text(cwd, "cwd")) > MAX_PATH_CHARS or not cwd):
            raise ValueError("cwd must be a path or null")
        env = document.get("env", {})
        if not isinstance(env, dict) or len(env) > MAX_VARIABLES:
            raise ValueError(f"env must be an object of at most {MAX_VARIABLES} variables")
        parsed_env: dict[str, str] = {}
        for name, value in env.items():
            if not NAME_PATTERN.fullmatch(name):
                raise ValueError(f"{name!r} is not a variable name")
            if len(_text(value, f"the value of {name}")) > MAX_VALUE_CHARS:
                raise ValueError(f"the value of {name} is too long")
            parsed_env[name] = value
        return cls(
            dispatch_id,
            parsed_argv,
            shell if isinstance(shell, str) else None,
            cwd if isinstance(cwd, str) else None,
            parsed_env,
        )

    @property
    def form(self) -> dict[str, Any]:
        """The command itself, ``{"argv": [...]}`` or ``{"shell": "..."}``."""
        if self.argv is not None:
            return {"argv": list(self.argv)}
        return {"shell": self.shell}

    def digest(self) -> str:
        """The SHA-256 of the command's canonical form: what the record keeps of it."""
        return hashlib.sha256(canonical_json(self.form)).hexdigest()

    def program(self, shell: str) -> str:
        """The program's name (the worker's shell for a command line)."""
        name = self.argv[0] if self.argv is not None else shell
        return Path(name).name


def _text(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text")
    if "\0" in value:
        raise ValueError(f"{what} contains a NUL character")
    return value


@dataclass(frozen=True, slots=True)
class ToolUser:
    """The user tool commands run as (``orbital-tool`` under the protected profile)."""

    name: str
    uid: int
    gid: int
    groups: tuple[int, ...]
    home: Path

    @classmethod
    def lookup(cls, name: str) -> ToolUser:
        """The user database's entry for *name*; ``ValueError`` if there is none or it is
        root."""
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            raise ValueError(f"the tool user {name!r} does not exist") from None
        if entry.pw_uid == 0:
            raise ValueError("the tool user cannot be root")
        groups = tuple(sorted(set(os.getgrouplist(name, entry.pw_gid))))
        return cls(name, entry.pw_uid, entry.pw_gid, groups, Path(entry.pw_dir))

    @property
    def is_executor(self) -> bool:
        """``True`` when the tool user is the executor's own (no user change: an unsupported
        profile, and the in-process tests)."""
        return self.uid == os.geteuid()


def tool_environment(
    forwarded: Mapping[str, str], user: ToolUser, *, path: str, shell: str
) -> dict[str, str]:
    """The explicit environment of one command: the forwarded variables the allowlist keeps,
    then the tool user's own."""
    environment = {
        name: value
        for name, value in forwarded.items()
        if name in FORWARDED or name.startswith("LC_")
    }
    environment.update(
        {
            "PATH": path,
            "HOME": str(user.home),
            "USER": user.name,
            "LOGNAME": user.name,
            "SHELL": shell,
        }
    )
    return environment


def command_argv(request: ToolRequest, shell: str) -> tuple[str, ...]:
    """The argument vector to execute: as sent, or the worker's shell running the line."""
    if request.argv is not None:
        return request.argv
    return (shell, "-c", request.shell or "")


def working_directories(request: ToolRequest, workdir: Path) -> tuple[Path, ...]:
    """Where the command runs: the directory it ran from in the launch sandbox when the tool
    user may enter it here, else the project root on the worker side."""
    if request.cwd is not None:
        cwd = Path(request.cwd)
        if cwd.is_absolute() and cwd != workdir:
            return (cwd, workdir)
    return (workdir,)
