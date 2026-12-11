"""Find the copies of an ORBITAL skill that an agent's loader could read (R2 sections 7.4 and
8.1; F-5).

Codex 0.172.0 (F-5) lists every same-named copy it finds, all enabled, and marks none as
shadowing another, so which one a session uses is unknown: every copy but the one checked is a
shadow. Its roots are ``.agents/skills/`` in the working directory and its ancestors (F-5 did
not show where the walk stops, so every ancestor is scanned), ``$CODEX_HOME/skills/`` (its
``.system/`` holds Codex's own skills) and ``~/.agents/skills/``. A copy is a directory whose
``SKILL.md`` names the skill in its front matter, since that is the name Codex lists.

``~/.local/share/orbital/skills/<engagement>/`` holds the copies ``skills install`` writes at
engagement scope; no configuration override makes Codex 0.172.0 read it (F-5), so those copies
are listed but never shadow. For Claude Code, the workspace's ``.claude/skills/`` directories,
at the root and nested, hold project skills the launcher refuses as shadows before release.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from orbital_core.bridges.installation.utils import (
    InstallationError,
    decode_text,
    front_matter_names,
    parse_identity,
    read_regular_file,
)
from orbital_core.bridges.models.skill_installation import MANIFEST_NAME, SkillManifest
from orbital_core.bridges.models.utils import is_uuid

SKILL_FILE = "SKILL.md"
SKIPPED_DIRECTORIES = frozenset({".git"})
CODEX_SYSTEM_DIRECTORY = ".system"
ENGAGEMENT_SKILLS = Path(".local") / "share" / "orbital" / "skills"
MAX_COPY_DEPTH = 4
MAX_ROOT_DIRECTORIES = 10_000
MAX_WORKSPACE_DIRECTORIES = 20_000


class CopyLocation(StrEnum):
    """Where a copy was found.

    * ``repository``: ``.agents/skills/`` in the working directory or an ancestor (Codex).
    * ``user``: ``$CODEX_HOME/skills/`` or ``~/.agents/skills/`` (Codex).
    * ``engagement``: ``~/.local/share/orbital/skills/<engagement>/``, written by
      ``skills install`` and not read by Codex 0.172.0.
    * ``project``: ``.claude/skills/`` in the workspace (Claude Code).
    * ``registered``: the path a registration names, outside every scanned root.
    """

    REPOSITORY = "repository"
    USER = "user"
    ENGAGEMENT = "engagement"
    PROJECT = "project"
    REGISTERED = "registered"


@dataclass(frozen=True, slots=True)
class SkillRoot:
    """A directory a loader reads skills from. ``loaded`` is ``False`` for a root the agent
    does not read (the engagement roots); ``skip`` names entries directly under it that are not
    skills (``$CODEX_HOME/skills/.system``); ``nested`` is ``False`` where a loader reads only
    ``<root>/<name>/SKILL.md`` (Claude Code's ``.claude/skills/``)."""

    location: CopyLocation
    path: Path
    loaded: bool = True
    skip: frozenset[str] = frozenset()
    nested: bool = True


@dataclass(frozen=True, slots=True)
class FoundCopy:
    """A directory under *root* whose ``SKILL.md`` names the skill (or, in a Claude Code root,
    whose name is the skill's). ``identity`` is the ``(revision, install id)`` of its identity
    line, and ``manifest`` its ``MANIFEST.json`` when that parses; neither is checked here."""

    root: SkillRoot
    path: Path
    identity: tuple[str, str] | None
    manifest: SkillManifest | None


@dataclass(slots=True)
class ScanResult:
    """The copies found and what could not be scanned."""

    copies: list[FoundCopy] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def repository_root(start: Path) -> Path | None:
    """The nearest directory at or above *start* holding ``.git`` (a directory or a file)."""
    for directory in (start, *start.parents):
        if (directory / ".git").exists():
            return directory
    return None


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(path))  # noqa: PTH100 - normalizes without resolving links


def _key(path: Path) -> str:
    try:
        return str(path.resolve())
    except OSError:
        return str(_absolute(path))


def codex_roots(cwd: Path, *, home: Path, codex_home: Path) -> list[SkillRoot]:
    """The roots Codex 0.172.0 reads, as F-5 found them: the user roots, then
    ``.agents/skills/`` in *cwd* and every ancestor that is not a user root."""
    roots: list[SkillRoot] = []
    seen: set[str] = set()

    def add(root: SkillRoot) -> None:
        key = _key(root.path)
        if key not in seen:
            seen.add(key)
            roots.append(root)

    add(
        SkillRoot(
            CopyLocation.USER,
            _absolute(codex_home / "skills"),
            skip=frozenset({CODEX_SYSTEM_DIRECTORY}),
        )
    )
    add(SkillRoot(CopyLocation.USER, _absolute(home / ".agents" / "skills")))
    start = _absolute(cwd)
    for directory in (start, *start.parents):
        add(SkillRoot(CopyLocation.REPOSITORY, directory / ".agents" / "skills"))
    return roots


def engagement_root(home: Path, engagement_id: str) -> Path:
    """Where ``skills install --scope engagement`` writes for *engagement_id*."""
    return _absolute(home / ENGAGEMENT_SKILLS / engagement_id)


def engagement_roots(home: Path) -> list[SkillRoot]:
    """Every engagement root under ``~/.local/share/orbital/skills/`` (not read by Codex)."""
    base = _absolute(home / ENGAGEMENT_SKILLS)
    try:
        with os.scandir(base) as listing:
            names = sorted(
                entry.name
                for entry in listing
                if is_uuid(entry.name) and entry.is_dir(follow_symlinks=False)
            )
    except OSError:
        return []
    return [SkillRoot(CopyLocation.ENGAGEMENT, base / name, loaded=False) for name in names]


def claude_roots(workspace: Path, result: ScanResult) -> list[SkillRoot]:
    """Every ``.claude/skills/`` under *workspace*, at the root and nested (``.git`` skipped;
    at most :data:`MAX_WORKSPACE_DIRECTORIES` directories are walked)."""
    roots: list[SkillRoot] = []
    tree = os.walk(
        _absolute(workspace),
        followlinks=False,
        onerror=lambda error: result.problems.append(f"{error.filename} cannot be listed"),
    )
    for walked, (directory, names, _files) in enumerate(tree, start=1):
        if walked > MAX_WORKSPACE_DIRECTORIES:
            result.problems.append(
                f"the workspace holds more than {MAX_WORKSPACE_DIRECTORIES} directories; "
                "the rest was not scanned"
            )
            break
        names[:] = sorted(name for name in names if name not in SKIPPED_DIRECTORIES)
        here = Path(directory)
        if here.name == ".claude" and "skills" in names:
            roots.append(SkillRoot(CopyLocation.PROJECT, here / "skills", nested=False))
    return roots


def read_copy(
    root: SkillRoot, path: Path, skill: str, problems: list[str] | None = None
) -> FoundCopy | None:
    """The copy at *path* when its ``SKILL.md`` names *skill* (or, for a root that is not
    nested, when *path* is named *skill*), else ``None``. ``SKILL.md`` is read as a loader
    reads it, through a symbolic link; a front matter whose names cannot be read with
    certainty may name *skill*, so that copy is listed. A ``SKILL.md`` that cannot be read is
    added to *problems*: whether it names *skill* is unknown."""
    skill_file = path / SKILL_FILE
    try:
        text = decode_text(read_regular_file(skill_file, follow_symlinks=True), SKILL_FILE)
    except FileNotFoundError:
        text = None
    except (OSError, ValueError, InstallationError) as exc:
        text = None
        if problems is not None:
            problems.append(
                f"{skill_file} cannot be read ({exc}); whether it names {skill} is unknown"
            )
    names = None if text is None else front_matter_names(text)
    named = text is not None and (names is None or skill in names)
    if not named and not (not root.nested and path.name == skill):
        return None
    manifest: SkillManifest | None
    try:
        manifest = SkillManifest.from_bytes(read_regular_file(path / MANIFEST_NAME))
    except (OSError, ValueError):
        manifest = None
    identity = None if text is None else parse_identity(text)
    return FoundCopy(root, path, identity, manifest)


def _scan_root(root: SkillRoot, skill: str, result: ScanResult) -> None:
    try:
        info = root.path.stat()
    except FileNotFoundError:
        return
    except OSError as exc:
        result.problems.append(f"{root.path} cannot be read ({exc.strerror})")
        return
    if not stat.S_ISDIR(info.st_mode):
        return
    depth_limit = MAX_COPY_DEPTH if root.nested else 1
    pending: list[tuple[Path, int]] = [(root.path, 0)]
    walked = 0
    while pending:
        directory, depth = pending.pop()
        walked += 1
        if walked > MAX_ROOT_DIRECTORIES:
            result.problems.append(
                f"{root.path} holds more than {MAX_ROOT_DIRECTORIES} directories; "
                "the rest was not scanned"
            )
            return
        try:
            with os.scandir(directory) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except OSError as exc:
            result.problems.append(f"{directory} cannot be listed ({exc.strerror})")
            continue
        for entry in reversed(entries):
            if entry.name in SKIPPED_DIRECTORIES or (depth == 0 and entry.name in root.skip):
                continue
            try:
                is_directory = entry.is_dir()
            except OSError:
                continue
            if not is_directory:
                continue
            path = Path(entry.path)
            found = read_copy(root, path, skill, result.problems)
            if found is not None:
                result.copies.append(found)
            # A symbolic link to a directory is read as a copy, never walked (no loops).
            if depth + 1 < depth_limit and not entry.is_symlink():
                pending.append((path, depth + 1))


def find_copies(roots: Iterable[SkillRoot], skill: str) -> ScanResult:
    """Every copy of *skill* under *roots*, in the roots' order, each root walked to
    :data:`MAX_COPY_DEPTH` levels (one level for a root that is not nested)."""
    result = ScanResult()
    for root in roots:
        _scan_root(root, skill, result)
    return result
