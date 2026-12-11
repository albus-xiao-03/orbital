"""Helpers for skill installations (R2 section 8.1; D1, D2, D4): the package version, per-file
entries, front matter, the identity line, reading a tree exactly and writing one atomically.

The ``installation`` package is shared by the launcher, the host service and the Codex-side
command, so it depends only on ``bridges/models`` and ``bridges/utils.py``.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
import shutil
import stat
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from orbital_core.bridges.models.decision_context import SkillFile
from orbital_core.bridges.models.skill_installation import (
    ENTRY_COMPONENT,
    MAX_SKILL_FILES,
    sorted_files,
)
from orbital_core.bridges.models.utils import canonical_json, new_id, sha256_hex

DISTRIBUTION = "orbital"
# orbital_core/bridges/installation/utils.py: the package data, and the tree holding orbital_core
SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"
SOURCE_TREE = Path(__file__).resolve().parents[3]

REVISION_MARKER = "{{ORBITAL_SKILL_REVISION}}"
INSTALL_ID_MARKER = "{{ORBITAL_SKILL_INSTALL_ID}}"
MARKER_PREFIX = "{{ORBITAL_"
IDENTITY_TEMPLATE = (
    f"ORBITAL skill identity: revision `{REVISION_MARKER}`, install id `{INSTALL_ID_MARKER}`."
)
IDENTITY_PATTERN = re.compile(
    r"ORBITAL skill identity: revision `(?P<revision>[^`\s]{1,200})`,"
    r" install id `(?P<install_id>[^`\s]{1,64})`\."
)
VERSION_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z.!+_-]{0,63}")

MAX_FILE_BYTES = 256 * 1024
MAX_TREE_ENTRIES = 4 * MAX_SKILL_FILES
MAX_TREE_DEPTH = 8
MAX_FRONT_MATTER_LINES = 200
# A front matter key as a YAML loader reads a simple one: a bare or quoted word, then ":".
YAML_KEY = re.compile(r"""(?P<quote>["']?)(?P<key>[A-Za-z0-9_.-]+)(?P=quote)[ \t]*:(?=[ \t]|$)""")
# The first characters of a value that is not a plain or quoted scalar on its own line (a block
# scalar, an alias, anchor or tag, a directive, a flow collection, a reserved indicator).
UNCERTAIN_VALUE_STARTS = frozenset("|>*&!%@`[{?:,-")
STAGING_PREFIX = ".orbital-staging-"
REPLACED_PREFIX = ".orbital-replaced-"


class InstallationError(Exception):
    """An installation that cannot be rendered, written or read.

    *code* names the reason: ``invalid_source``, ``version_unknown``, ``invalid_installation``,
    ``skill_installation_conflict`` or ``write_failed``.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --- the package version ----------------------------------------------------------------------


def package_version() -> str:
    """ORBITAL's version: ``pyproject.toml``'s ``version``, the one source of truth.

    It is read from the source tree when this package runs from one (the no-install flow, or an
    editable install), and otherwise from the installed distribution's metadata, which was
    built from that file.
    """
    version: object = None
    pyproject = SOURCE_TREE / "pyproject.toml"
    if pyproject.is_file():
        try:
            with pyproject.open("rb") as handle:
                project = tomllib.load(handle).get("project")
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise InstallationError(
                "version_unknown", f"{pyproject} cannot be read: {exc}"
            ) from None
        if isinstance(project, dict) and project.get("name") == DISTRIBUTION:
            version = project.get("version")
    if version is None:
        try:
            version = importlib.metadata.version(DISTRIBUTION)
        except importlib.metadata.PackageNotFoundError:
            version = None
    if not isinstance(version, str) or VERSION_PATTERN.fullmatch(version) is None:
        raise InstallationError(
            "version_unknown",
            "ORBITAL's package version cannot be determined (no source tree pyproject.toml "
            "and no installed distribution)",
        )
    return version


# --- entries and digests ------------------------------------------------------------------------


def file_entry(path: str, data: bytes) -> SkillFile:
    """*data*'s per-file entry at *path*."""
    return SkillFile(path, sha256_hex(data), len(data))


def entries_of(files: Mapping[str, bytes]) -> tuple[SkillFile, ...]:
    """The per-file entries of *files* (path to bytes), in the canonical order."""
    return sorted_files(file_entry(path, data) for path, data in files.items())


def files_digest(files: Mapping[str, bytes]) -> str:
    """``sha256(canonical_json({"files": [entries]}))``: the digest a revision ends with, taken
    over a skill's packaged sources before rendering."""
    entries = [item.to_dict() for item in entries_of(files)]
    return sha256_hex(canonical_json({"files": entries}))


def implied_directories(paths: Iterable[str]) -> frozenset[str]:
    """Every directory the relative *paths* lie in (``a`` and ``a/b`` for ``a/b/c``)."""
    found: set[str] = set()
    for path in paths:
        parts = path.split("/")[:-1]
        found.update("/".join(parts[: index + 1]) for index in range(len(parts)))
    return frozenset(found)


# --- front matter and the identity line ---------------------------------------------------------


def decode_text(data: bytes, what: str) -> str:
    """*data* as UTF-8 text; raises :class:`InstallationError` (``invalid_installation``)."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise InstallationError("invalid_installation", f"{what} is not UTF-8 text") from None


def _front_matter_lines(text: str) -> tuple[list[str], int] | None:
    """The lines of a leading ``---`` block and the index of the line after it, or ``None``."""
    lines = text.removeprefix("﻿").split("\n")
    if lines[0].rstrip("\r").rstrip() != "---":
        return None
    for index in range(1, min(len(lines), MAX_FRONT_MATTER_LINES)):
        if lines[index].rstrip("\r").rstrip() == "---":
            return [line.rstrip("\r") for line in lines[1:index]], index + 1
    return None


@dataclass(frozen=True, slots=True)
class FrontMatterNames:
    """The ``name:`` values of a leading ``---`` block: *top* at its top level, in order,
    *nested* at any deeper indentation; *certain* is ``False`` when a YAML loader could read a
    name this parse cannot tell (:func:`read_front_matter_names`)."""

    top: tuple[str, ...]
    nested: frozenset[str]
    certain: bool

    def names(self) -> frozenset[str]:
        return frozenset(self.top) | self.nested


def read_front_matter_names(text: str) -> FrontMatterNames | None:
    """The ``name:`` values of *text*'s leading ``---`` block; ``None`` without one.

    Plain scalars lose a trailing comment (`` #`` and after), quoted ones their quotes. Not
    *certain*: a block left open within :data:`MAX_FRONT_MATTER_LINES` lines, a top-level line
    that is not a simple key, a tab, or a ``name:`` whose value is empty, continued on the next
    line, escaped, or not a scalar (:data:`UNCERTAIN_VALUE_STARTS`).
    """
    if text.removeprefix("\ufeff").split("\n", 1)[0].rstrip("\r").rstrip() != "---":
        return None
    block = _front_matter_lines(text)
    if block is None:
        return FrontMatterNames((), frozenset(), certain=False)
    lines = block[0]
    top: list[str] = []
    nested: set[str] = set()
    certain = True
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in line[: len(line) - len(line.lstrip())]:
            certain = False
        indent = len(line) - len(line.lstrip(" \t"))
        candidate = stripped.removeprefix("- ") if indent else line
        match = YAML_KEY.match(candidate)
        if match is None:
            if not indent:
                certain = False  # a top-level line this parse cannot read as a key
            continue
        if match.group("key") != "name":
            continue
        # A list item's key stands where its text starts, after "- ".
        key_indent = indent + len(stripped) - len(candidate)
        value = _name_value(candidate[match.end() :], lines[index + 1 :], key_indent)
        if value is None:
            certain = False
        elif indent:
            nested.add(value)
        else:
            top.append(value)
    return FrontMatterNames(tuple(top), frozenset(nested), certain)


def _name_value(raw: str, following: list[str], indent: int) -> str | None:
    """The scalar after ``name:`` (*raw*), or ``None`` when this parse cannot be sure of it;
    *following* are the block's next lines, *indent* the key's indentation."""
    value = raw.strip()
    if not value or value.startswith("#"):
        return None  # null, or a value on the next lines
    if value[0] in "'\"":
        quote = value[0]
        end = value.find(quote, 1)
        if end < 0 or (quote == "'" and value[end + 1 : end + 2] == "'"):
            return None  # left open, or an escaped quote
        result = value[1:end]
        rest = value[end + 1 :].strip()
        if (quote == '"' and "\\" in result) or (rest and not rest.startswith("#")):
            return None
    elif value[0] in UNCERTAIN_VALUE_STARTS:
        return None
    else:
        comment = re.search(r"[ \t]#", value)
        result = (value[: comment.start()] if comment else value).rstrip()
        if ": " in result or result.endswith(":"):
            return None
    for line in following:
        if not line.strip():
            continue
        if len(line) - len(line.lstrip(" \t")) > indent and not line.strip().startswith("#"):
            return None  # a scalar continued on the next line
        break
    return result.strip() or None


def front_matter_names(text: str) -> frozenset[str] | None:
    """Every ``name:`` value in the leading ``---`` block, at any indentation (empty without
    one); ``None`` when a loader could read a name this parse cannot tell.

    A loader reads the top-level ``name``; taking every one over-reports rather than misses a
    copy that names a skill.
    """
    found = read_front_matter_names(text)
    if found is None:
        return frozenset()
    return found.names() if found.certain else None


def top_level_name(text: str) -> str | None:
    """The one top-level ``name:`` of *text*'s front matter, read with certainty; else
    ``None``."""
    found = read_front_matter_names(text)
    if found is None or not found.certain or len(found.top) != 1:
        return None
    return found.top[0]


def strip_front_matter(text: str) -> str:
    """*text* after its leading ``---`` block (all of it when there is none)."""
    block = _front_matter_lines(text)
    if block is None:
        return text
    return "\n".join(text.removeprefix("﻿").split("\n")[block[1] :])


def parse_identity(text: str) -> tuple[str, str] | None:
    """The ``(revision, install id)`` of *text*'s identity line, or ``None`` when it holds none
    or more than one different one."""
    found = {
        (match.group("revision"), match.group("install_id"))
        for match in IDENTITY_PATTERN.finditer(text)
    }
    return next(iter(found)) if len(found) == 1 else None


# --- reading a tree exactly ---------------------------------------------------------------------


def read_regular_file(
    path: Path, limit: int = MAX_FILE_BYTES, *, follow_symlinks: bool = False
) -> bytes:
    """The bytes of the regular file at *path*, not through a symbolic link unless
    *follow_symlinks*, at most *limit* bytes; raises ``OSError`` or ``ValueError``."""
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
    descriptor = os.open(path, flags if follow_symlinks else flags | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("not a regular file")
        if info.st_size > limit:
            raise ValueError(f"larger than {limit} bytes")
        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)
    data = b"".join(chunks)
    if len(data) > limit:
        raise ValueError(f"larger than {limit} bytes")
    return data


@dataclass(frozen=True, slots=True)
class TreeContents:
    """What lies under a directory: its regular files (relative path to bytes), its
    directories, and every entry that cannot be part of an installation (a symbolic link, a
    special file, an unreadable entry, an unusual name, too many entries or levels)."""

    files: Mapping[str, bytes]
    directories: frozenset[str]
    problems: tuple[str, ...]

    def without(self, path: str) -> TreeContents:
        """These contents with the file at *path* left out."""
        files = {key: value for key, value in self.files.items() if key != path}
        return TreeContents(files, self.directories, self.problems)


def read_tree(
    root: Path,
    *,
    max_entries: int = MAX_TREE_ENTRIES,
    max_depth: int = MAX_TREE_DEPTH,
    max_bytes: int = MAX_FILE_BYTES,
) -> TreeContents:
    """Read everything under *root*, never through a symbolic link.

    *root* itself must be a directory, not a symbolic link. The walk stops at *max_entries*
    entries and *max_depth* levels; reaching either is a problem, since no installation is
    that large.
    """
    try:
        info = root.lstat()
    except FileNotFoundError:
        return TreeContents({}, frozenset(), (f"{root} does not exist",))
    except OSError as exc:
        return TreeContents({}, frozenset(), (f"{root} cannot be read ({exc.strerror})",))
    if stat.S_ISLNK(info.st_mode):
        return TreeContents({}, frozenset(), (f"{root} is a symbolic link",))
    if not stat.S_ISDIR(info.st_mode):
        return TreeContents({}, frozenset(), (f"{root} is not a directory",))
    files: dict[str, bytes] = {}
    directories: set[str] = set()
    problems: list[str] = []
    pending: list[tuple[str, int]] = [("", 1)]
    count = 0
    while pending:
        relative, depth = pending.pop()
        here = root / relative if relative else root
        try:
            with os.scandir(here) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except OSError as exc:
            problems.append(f"{relative or '.'} cannot be listed ({exc.strerror})")
            continue
        for entry in entries:
            count += 1
            if count > max_entries:
                problems.append(f"{root} holds more than {max_entries} entries")
                return TreeContents(files, frozenset(directories), tuple(problems))
            path = f"{relative}/{entry.name}" if relative else entry.name
            if ENTRY_COMPONENT.fullmatch(entry.name) is None:
                problems.append(f"an entry with an unexpected name: {path!r}")
                continue
            try:
                mode = entry.stat(follow_symlinks=False).st_mode
            except OSError as exc:
                problems.append(f"{path} cannot be read ({exc.strerror})")
                continue
            if stat.S_ISLNK(mode):
                problems.append(f"a symbolic link: {path}")
            elif stat.S_ISDIR(mode):
                directories.add(path)
                if depth >= max_depth:
                    problems.append(f"nested more than {max_depth} levels deep: {path}")
                else:
                    pending.append((path, depth + 1))
            elif stat.S_ISREG(mode):
                try:
                    files[path] = read_regular_file(Path(entry.path), max_bytes)
                except (OSError, ValueError) as exc:
                    reason = exc.strerror if isinstance(exc, OSError) else str(exc)
                    problems.append(f"{path} cannot be read ({reason})")
            else:
                problems.append(f"not a regular file: {path}")
    return TreeContents(dict(sorted(files.items())), frozenset(directories), tuple(problems))


def exact_set_problems(contents: TreeContents, expected: Iterable[SkillFile]) -> list[str]:
    """How *contents* differ from exactly *expected*: a missing file, a file with another
    digest or size, an extra file or directory, and every problem the read found."""
    wanted = {item.path: item for item in expected}
    problems = list(contents.problems)
    for path, item in sorted(wanted.items()):
        data = contents.files.get(path)
        if data is None:
            problems.append(f"missing file: {path}")
        elif file_entry(path, data) != item:
            problems.append(f"changed file: {path}")
    problems.extend(f"extra file: {path}" for path in sorted(set(contents.files) - set(wanted)))
    extra = contents.directories - implied_directories(wanted)
    problems.extend(f"extra directory: {path}" for path in sorted(extra))
    return problems


# --- writing a tree atomically ------------------------------------------------------------------


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _staging_parent(target: Path) -> Path:
    """Where a new copy of *target* is staged: beside *target*'s parent, so a half-written
    copy never lies in a skill root, unless that is another file system or not writable."""
    parent = target.parent
    grandparent = parent.parent
    try:
        same = grandparent.stat().st_dev == parent.stat().st_dev
    except OSError:
        return parent
    return grandparent if same and os.access(grandparent, os.W_OK | os.X_OK) else parent


def _write_files(
    staged: Path, files: Mapping[str, bytes], directory_mode: int, file_mode: int
) -> None:
    for directory in sorted(implied_directories(files)):
        path = staged / directory
        path.mkdir(mode=directory_mode)
        path.chmod(directory_mode)
    for relative, data in sorted(files.items()):
        path = staged / relative
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        descriptor = os.open(path, flags, file_mode)
        try:
            os.fchmod(descriptor, file_mode)
            view = memoryview(data)
            while view:
                written = os.write(descriptor, view)
                view = view[written:]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    for directory in sorted(implied_directories(files), reverse=True):
        _fsync_directory(staged / directory)
    _fsync_directory(staged)


def _remove(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def write_tree(
    target: Path,
    files: Mapping[str, bytes],
    *,
    directory_mode: int = 0o755,
    file_mode: int = 0o644,
) -> None:
    """Write *files* (relative path to bytes) as the directory *target*, replacing whatever is
    there.

    The copy is written and synced in a fresh staging directory, then renamed into place; an
    existing *target* is first renamed aside and removed only once the new copy is in place,
    and put back if that rename fails. *target*'s parent must exist. Raises
    :class:`InstallationError` (``write_failed``).
    """
    for relative in files:
        if any(ENTRY_COMPONENT.fullmatch(part) is None for part in relative.split("/")):
            raise InstallationError("write_failed", f"refusing to write the path {relative!r}")
    staging = _staging_parent(target)
    staged = staging / f"{STAGING_PREFIX}{new_id()}"
    aside: Path | None = None
    try:
        staged.mkdir(mode=directory_mode)
        staged.chmod(directory_mode)
        _write_files(staged, files, directory_mode, file_mode)
        if target.is_symlink() or target.exists():
            aside = staging / f"{REPLACED_PREFIX}{new_id()}"
            target.rename(aside)
        try:
            staged.rename(target)
        except OSError:
            if aside is not None:
                aside.rename(target)
                aside = None
            raise
        _fsync_directory(target.parent)
        if staging != target.parent:
            _fsync_directory(staging)
    except OSError as exc:
        if staged.is_dir() and not staged.is_symlink():
            shutil.rmtree(staged, ignore_errors=True)
        raise InstallationError("write_failed", f"{target} cannot be written: {exc}") from None
    if aside is not None:
        try:
            _remove(aside)
        except OSError as exc:
            raise InstallationError(
                "write_failed", f"{target} was written, but {aside} cannot be removed: {exc}"
            ) from None
