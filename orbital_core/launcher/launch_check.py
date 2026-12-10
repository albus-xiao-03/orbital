"""The launcher's check before each launch (plan R1a sections 5.7 step 1, 8.5; D23).

Before every dispatch's process starts, the launcher checks again:

* the managed settings, and the user configuration it wrote, still have the digests it recorded
  at its start, and are owned as section 5.3 states (``config_changed`` otherwise): the
  managed settings by root (a file the test profile names instead, never by the run user),
  the user configuration by the launcher, each writable by its owner only;
* none of its protected paths resolves under the project tree (section 5.3);
* no credential outranks your claude.ai login (``credential_not_subscription``, D23): an
  ``apiKeyHelper`` in the managed or user settings, or ``ANTHROPIC_API_KEY``,
  ``ANTHROPIC_AUTH_TOKEN`` or ``CLAUDE_CODE_OAUTH_TOKEN`` set in the launcher's environment or
  in a settings file's ``env``. ``ORBITAL_ALLOW_OTHER_CREDENTIAL`` is your override;
* ``claude_args`` carries no session-changing, credential-changing, context-changing or
  contract flag: R1's list and section 8.5's, with their ``-file`` forms and ``--flag=value``
  spellings.

A failed check refuses the launch whole; nothing starts.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pwd
import shlex
import stat
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.utils import canonical_json
from orbital_core.launcher.launcher_config import LauncherConfig, PlacementError
from orbital_core.launcher.utils import (
    MANAGED_SETTINGS_PATH,
    MAX_SETTINGS_BYTES,
    read_managed_settings,
    read_regular_file,
)

CLAUDE_ARGS_VARIABLE = "ORBITAL_LAUNCHER_CLAUDE_ARGS"
CREDENTIAL_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
#: What the launcher writes as Claude Code's user settings: nothing beyond the managed ones.
USER_SETTINGS: dict[str, Any] = {}
USER_SETTINGS_NAME = "settings.json"

#: R1's list (the output and session contract) and section 8.5's (L1183).
FORBIDDEN_FLAGS = frozenset(
    {
        "-p",
        "--print",
        "--output-format",
        "--input-format",
        "--session-id",
        "-r",
        "--resume",
        "-c",
        "--continue",
        "--verbose",
        "--fork-session",
        "--no-session-persistence",
        "--bg",
        "--background",
        "--worktree",
        "-w",
        "--remote-control",
        "--cloud",
        "--teleport",
        "--environment",
        "--desktop",
        "--from-pr",
        "--replay-user-messages",
        "--include-partial-messages",
        "--json-schema",
        "--tmux",
        "--settings",
        "--setting-sources",
        "--bare",
        "--safe-mode",
        "--system-prompt",
        "--system-prompt-file",
        "--append-system-prompt",
        "--append-system-prompt-file",
        "--plugin-url",
        "--add-dir",
        "--plugin-dir",
        "--mcp-config",
        "--strict-mcp-config",
        "--agents",
        "--agent",
        "--system-prompt-snapshot",
        "--system-prompt-snapshot-file",
        "--exclude-dynamic-system-prompt-sections",
    }
)
#: Short options that may be combined (``-pr``): any of these letters refuses the argument.
FORBIDDEN_SHORT_LETTERS = frozenset("prcw")


class LaunchCheckError(Exception):
    """A launch the check refuses: *code* and *message*."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def forbidden_arguments(arguments: Iterable[str]) -> list[str]:
    """The arguments of *arguments* that section 8.5 refuses (option names only)."""
    found = []
    for argument in arguments:
        if not argument.startswith("-") or argument == "-":
            continue
        name = argument.split("=", 1)[0]
        if name in FORBIDDEN_FLAGS:
            found.append(name)
            continue
        if name.endswith("-file") and name[: -len("-file")] in FORBIDDEN_FLAGS:
            found.append(name)
            continue
        short = len(name) > 1 and name[0] == "-" and name[1] != "-"
        if short and set(name[1:]) & FORBIDDEN_SHORT_LETTERS:
            found.append(name)
    return found


def check_claude_args(arguments: Sequence[str]) -> None:
    """Refuse ``claude_args`` with a flag the launcher sets itself or section 8.5 forbids."""
    found = forbidden_arguments(arguments)
    if found:
        raise LaunchCheckError(
            ErrorCode.INVALID_REQUEST,
            "claude_args must not contain " + ", ".join(sorted(set(found))) + " (section 8.5)",
        )


def claude_args_from(environ: Mapping[str, str]) -> tuple[str, ...]:
    """``ORBITAL_LAUNCHER_CLAUDE_ARGS``, split as a shell would; checked against the
    deny-list (``ValueError`` names the variable)."""
    text = environ.get(CLAUDE_ARGS_VARIABLE, "").strip()
    if not text:
        return ()
    try:
        arguments = tuple(shlex.split(text))
    except ValueError as exc:
        raise ValueError(f"{CLAUDE_ARGS_VARIABLE} cannot be split: {exc}") from None
    try:
        check_claude_args(arguments)
    except LaunchCheckError as exc:
        raise ValueError(f"{CLAUDE_ARGS_VARIABLE}: {exc.message}") from None
    return arguments


def credential_findings(
    settings: Iterable[tuple[str, Mapping[str, Any] | None]], environ: Mapping[str, str]
) -> list[str]:
    """Every credential that would outrank your login (D23), by where it is configured."""
    found = []
    for name in CREDENTIAL_VARIABLES:
        if environ.get(name, "").strip():
            found.append(f"{name} in the launcher's environment")
    for where, document in settings:
        if document is None:
            continue
        if document.get("apiKeyHelper"):
            found.append(f"apiKeyHelper in {where}")
        env = document.get("env")
        if isinstance(env, Mapping):
            for name in CREDENTIAL_VARIABLES:
                value = env.get(name)
                if isinstance(value, str) and value.strip():
                    found.append(f"{name} in {where}'s env")
    return found


def file_digest(path: Path) -> str | None:
    """SHA-256 of the regular file at *path* (not through a symbolic link), or ``None``. A FIFO
    put there after its ``lstat`` is not waited on (``O_NONBLOCK``) and is refused by type."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        digest = hashlib.sha256()
        while chunk := os.read(fd, 1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


@dataclass(frozen=True, slots=True)
class FileFact:
    """A configuration file as the launcher recorded it: digest, owner and mode."""

    path: Path
    sha256: str | None
    uid: int | None
    mode: int | None

    @classmethod
    def read(cls, path: Path) -> FileFact:
        try:
            info = path.lstat()
        except OSError:
            return cls(path, None, None, None)
        if not stat.S_ISREG(info.st_mode):
            return cls(path, None, info.st_uid, stat.S_IMODE(info.st_mode))
        return cls(path, file_digest(path), info.st_uid, stat.S_IMODE(info.st_mode))

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "sha256": self.sha256,
            "uid": self.uid,
            "mode": None if self.mode is None else f"{self.mode:04o}",
        }


@dataclass(frozen=True, slots=True)
class Baseline:
    """What the launcher recorded at its start: the managed settings and the user
    configuration it wrote."""

    managed: FileFact
    user: tuple[FileFact, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "managed_settings": self.managed.to_dict(),
            "user_configuration": [fact.to_dict() for fact in self.user],
        }


def user_settings_path(home: Path) -> Path:
    """Claude Code's user settings in the run user's home."""
    return home / ".claude" / USER_SETTINGS_NAME


def write_user_configuration(home: Path) -> tuple[Path, ...]:
    """Write Claude Code's user configuration from the release copy (section 5.3): user
    settings with nothing beyond the managed settings, owned by the launcher, read-only to
    ``claude-run`` (``0644``). Returns the paths written."""
    path = user_settings_path(home)
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    data = canonical_json(USER_SETTINGS) + b"\n"
    temporary = path.with_name(f".{path.name}.orbital")
    with contextlib.suppress(FileNotFoundError):
        temporary.unlink()
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
    try:
        os.write(fd, data)
        os.fchmod(fd, 0o644)
    finally:
        os.close(fd)
    temporary.replace(path)
    return (path,)


def baseline(config: LauncherConfig, written: Iterable[Path]) -> Baseline:
    """Record the managed settings and the user configuration as they are now."""
    return Baseline(
        FileFact.read(config.managed_settings_path),
        tuple(FileFact.read(path) for path in written),
    )


def _check_managed_owner(config: LauncherConfig, fact: FileFact) -> None:
    """Section 5.3 for the managed settings: ``/etc/claude-code/managed-settings.json`` is
    root's, and nobody else may write it. A file the test profile names instead
    (``ORBITAL_LAUNCHER_MANAGED_SETTINGS``) is the harness's, never the run user's, and is
    writable by its owner only too."""
    if fact.uid is None or fact.mode is None or fact.mode & 0o022:
        raise LaunchCheckError(
            ErrorCode.CONFIG_CHANGED,
            "the managed settings are writable by others than their owner (section 5.3)",
        )
    system = config.managed_settings_path == MANAGED_SETTINGS_PATH
    if system and fact.uid != 0:
        raise LaunchCheckError(
            ErrorCode.CONFIG_CHANGED, "the managed settings are not owned by root (section 5.3)"
        )
    if not system and fact.uid == _uid_of(config.run_user):
        raise LaunchCheckError(
            ErrorCode.CONFIG_CHANGED,
            f"the managed settings belong to the run user {config.run_user} (section 5.3)",
        )


def _uid_of(user: str) -> int | None:
    """*user*'s uid, or ``None`` when the user database does not know it."""
    try:
        return pwd.getpwnam(user).pw_uid
    except KeyError:
        return None


def check_launch(
    config: LauncherConfig,
    recorded: Baseline,
    environ: Mapping[str, str],
    claude_args: Sequence[str],
) -> None:
    """Section 5.7 step 1; raises :class:`LaunchCheckError` on the first failure."""
    now = FileFact.read(config.managed_settings_path)
    if now.sha256 is None or now.sha256 != recorded.managed.sha256:
        raise LaunchCheckError(
            ErrorCode.CONFIG_CHANGED,
            "the managed settings changed since the launcher started (or are gone)",
        )
    _check_managed_owner(config, now)
    for fact in recorded.user:
        current = FileFact.read(fact.path)
        if current != fact:
            raise LaunchCheckError(
                ErrorCode.CONFIG_CHANGED,
                f"the user configuration {fact.path.name} changed since the launcher wrote it",
            )
        if current.uid != os.geteuid() or current.mode is None or current.mode & 0o022:
            raise LaunchCheckError(
                ErrorCode.CONFIG_CHANGED,
                f"the user configuration {fact.path.name} is not the launcher's, read-only",
            )
    try:
        config.check_placement()
    except PlacementError as exc:
        raise LaunchCheckError(ErrorCode.CONFIG_CHANGED, str(exc)) from None
    check_claude_args(claude_args)
    try:
        managed = read_managed_settings(config.managed_settings_path)
    except ValueError as exc:
        raise LaunchCheckError(ErrorCode.CONFIG_CHANGED, str(exc)) from None
    documents: list[tuple[str, Mapping[str, Any] | None]] = [
        ("the managed settings", None if managed is None else managed.document)
    ]
    for fact in recorded.user:
        documents.append((f"the user settings {fact.path}", _json_object(fact.path)))
    found = credential_findings(documents, environ)
    if found and not config.allow_other_credential:
        raise LaunchCheckError(
            ErrorCode.CREDENTIAL_NOT_SUBSCRIPTION,
            "a credential would outrank your claude.ai login: "
            + "; ".join(found)
            + " (ORBITAL_ALLOW_OTHER_CREDENTIAL overrides)",
        )


def _json_object(path: Path) -> dict[str, Any] | None:
    """The JSON object in the regular file at *path*, or ``None``: never through a symbolic
    link, and a FIFO or device node there is refused by type, not waited on (section 5.7)."""
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return None
        document = json.loads(read_regular_file(path, MAX_SETTINGS_BYTES, "the settings"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None
