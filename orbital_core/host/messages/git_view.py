"""One agent's Git view: the worktree it actually uses, its HEAD, its changes by area, and one
file's patch or preview (plan R3 8.2, 9.2)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    format_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_optional_int,
    read_optional_object,
    read_optional_str,
    read_str,
    read_time,
    require_keys,
    require_object,
)
from orbital_core.bridges.utils import decode_base64, encode_base64
from orbital_core.host.messages.hello import Agent

_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class GitViewKind(StrEnum):
    """The views of ``GET /m1/git/<agent>``: the summary, one area, or one file."""

    SUMMARY = "summary"
    STAGED = "staged"
    UNSTAGED = "unstaged"
    UNTRACKED = "untracked"
    FILE = "file"


class GitState(StrEnum):
    """The located worktree's state; each case other than ``ok`` is shown as itself."""

    OK = "ok"
    NO_FIRST_COMMIT = "no_first_commit"
    NOT_A_REPOSITORY = "not_a_repository"
    WORKTREE_UNAVAILABLE = "worktree_unavailable"


class LocationSource(StrEnum):
    """Where the worktree was found: the newest provider record (Claude's current directory
    from the launcher's records, a Codex thread's ``cwd``), or the configured workdir, used
    only while no provider record exists and labelled as such."""

    PROVIDER_RECORD = "provider_record"
    CONFIGURED_WORKDIR = "configured_workdir"


class GitChange(StrEnum):
    """An entry's change, from ``--name-status -M`` (a type change shows as ``modified``)."""

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"


class GitArea(StrEnum):
    """Where a change is: staged against HEAD, unstaged against the index, or untracked."""

    STAGED = "staged"
    UNSTAGED = "unstaged"
    UNTRACKED = "untracked"


AREA_VIEWS: dict[GitViewKind, GitArea] = {
    GitViewKind.STAGED: GitArea.STAGED,
    GitViewKind.UNSTAGED: GitArea.UNSTAGED,
    GitViewKind.UNTRACKED: GitArea.UNTRACKED,
}
"""Each area view and the one area it lists."""

_REPOSITORY_STATES = frozenset({GitState.OK, GitState.NO_FIRST_COMMIT})


def _check_absolute(value: object, what: str) -> None:
    if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
        raise ValueError(f"{what} must be an absolute path")


def _check_relative(value: object, what: str) -> None:
    if not isinstance(value, str) or not value or value.startswith("/") or "\x00" in value:
        raise ValueError(f"{what} must be a path relative to the worktree's top level")


def _check_bool(value: object, what: str) -> None:
    if not isinstance(value, bool):
        raise ValueError(f"{what} must be a boolean")


@dataclass(frozen=True, slots=True)
class GitLocation:
    """The located worktree. ``worktree`` is the directory inspected; the repository's paths
    (top level, git directory, common directory, index) and the linked-worktree label are
    given together, and are all ``None`` exactly when that directory is not a repository."""

    worktree: str
    git_dir: str | None
    common_dir: str | None
    index_path: str | None
    top_level: str | None
    linked_worktree: bool | None
    source: LocationSource

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "worktree",
        "git_dir",
        "common_dir",
        "index_path",
        "top_level",
        "linked_worktree",
        "source",
    )

    def __post_init__(self) -> None:
        _check_absolute(self.worktree, "git.location.worktree")
        paths = ("git_dir", "common_dir", "index_path", "top_level")
        repository = [getattr(self, name) for name in paths] + [self.linked_worktree]
        if any(value is None for value in repository):
            if any(value is not None for value in repository):
                raise ValueError("git.location's repository paths are given together")
        else:
            for name in paths:
                _check_absolute(getattr(self, name), f"git.location.{name}")
            _check_bool(self.linked_worktree, "git.location.linked_worktree")
        if not isinstance(self.source, LocationSource):
            raise ValueError("git.location.source must be a LocationSource")

    @property
    def is_repository(self) -> bool:
        """Whether the inspected directory is in a repository."""
        return self.git_dir is not None

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "worktree": self.worktree,
            "git_dir": self.git_dir,
            "common_dir": self.common_dir,
            "index_path": self.index_path,
            "top_level": self.top_level,
            "linked_worktree": self.linked_worktree,
            "source": self.source.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git.location"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        linked = document["linked_worktree"]
        if linked is not None and not isinstance(linked, bool):
            raise ValueError("git.location.linked_worktree must be true, false or null")
        return cls(
            worktree=read_str(document, "worktree", what),
            git_dir=read_optional_str(document, "git_dir", what),
            common_dir=read_optional_str(document, "common_dir", what),
            index_path=read_optional_str(document, "index_path", what),
            top_level=read_optional_str(document, "top_level", what),
            linked_worktree=linked,
            source=read_enum(document, "source", LocationSource, what),
        )


@dataclass(frozen=True, slots=True)
class GitHead:
    """HEAD: a branch (unborn before the first commit), or a detached commit's full id."""

    branch: str | None
    detached_commit: str | None

    REQUIRED: ClassVar[tuple[str, ...]] = ("branch", "detached_commit")

    def __post_init__(self) -> None:
        if (self.branch is None) == (self.detached_commit is None):
            raise ValueError("git.head is either a branch or a detached commit")
        if self.branch is not None and (not isinstance(self.branch, str) or not self.branch):
            raise ValueError("git.head.branch must be a non-empty string")
        if self.detached_commit is not None and (
            not isinstance(self.detached_commit, str) or not _COMMIT.fullmatch(self.detached_commit)
        ):
            raise ValueError("git.head.detached_commit must be a full, lowercase commit id")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"branch": self.branch, "detached_commit": self.detached_commit}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git.head"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            branch=read_optional_str(document, "branch", what),
            detached_commit=read_optional_str(document, "detached_commit", what),
        )


@dataclass(frozen=True, slots=True)
class GitEntry:
    """One changed path in one area.

    ``orig_path`` is a rename's source. The line counts come from ``--numstat``, together, and
    are ``None`` for a binary file or where none were counted (an untracked or oversized
    file). ``conflict`` marks an unmerged path; an untracked entry is an added path without a
    conflict.
    """

    path: str
    orig_path: str | None
    change: GitChange
    area: GitArea
    conflict: bool
    binary: bool
    oversized: bool
    added_lines: int | None
    deleted_lines: int | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "path",
        "orig_path",
        "change",
        "area",
        "conflict",
        "binary",
        "oversized",
        "added_lines",
        "deleted_lines",
    )

    def __post_init__(self) -> None:
        _check_relative(self.path, "git.entry.path")
        if not isinstance(self.change, GitChange):
            raise ValueError("git.entry.change must be a GitChange")
        if not isinstance(self.area, GitArea):
            raise ValueError("git.entry.area must be a GitArea")
        if (self.orig_path is not None) != (self.change is GitChange.RENAMED):
            raise ValueError("git.entry.orig_path is given exactly for a rename")
        if self.orig_path is not None:
            _check_relative(self.orig_path, "git.entry.orig_path")
        for name in ("conflict", "binary", "oversized"):
            _check_bool(getattr(self, name), f"git.entry.{name}")
        if self.area is GitArea.UNTRACKED and (self.change is not GitChange.ADDED or self.conflict):
            raise ValueError("an untracked entry is an added path without a conflict")
        if (self.added_lines is None) != (self.deleted_lines is None):
            raise ValueError("git.entry's line counts are given together")
        if self.added_lines is not None:
            check_non_negative_int(self.added_lines, "git.entry.added_lines")
            check_non_negative_int(self.deleted_lines, "git.entry.deleted_lines")
            if self.binary:
                raise ValueError("a binary entry has no line counts")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "path": self.path,
            "orig_path": self.orig_path,
            "change": self.change.value,
            "area": self.area.value,
            "conflict": self.conflict,
            "binary": self.binary,
            "oversized": self.oversized,
            "added_lines": self.added_lines,
            "deleted_lines": self.deleted_lines,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git.entry"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            path=read_str(document, "path", what),
            orig_path=read_optional_str(document, "orig_path", what),
            change=read_enum(document, "change", GitChange, what),
            area=read_enum(document, "area", GitArea, what),
            conflict=read_bool(document, "conflict", what),
            binary=read_bool(document, "binary", what),
            oversized=read_bool(document, "oversized", what),
            added_lines=read_optional_int(document, "added_lines", what),
            deleted_lines=read_optional_int(document, "deleted_lines", what),
        )


@dataclass(frozen=True, slots=True)
class GitPreview:
    """The start of an untracked file confined to the worktree's root; ``truncated`` when the
    file goes on."""

    data: bytes
    truncated: bool

    REQUIRED: ClassVar[tuple[str, ...]] = ("data", "truncated")

    def __post_init__(self) -> None:
        if not isinstance(self.data, bytes):
            raise ValueError("git.preview.data must be bytes")
        _check_bool(self.truncated, "git.preview.truncated")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the bytes in base64."""
        return {"data": encode_base64(self.data), "truncated": self.truncated}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git.preview"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            data=decode_base64(document["data"], f"{what}.data"),
            truncated=read_bool(document, "truncated", what),
        )


@dataclass(frozen=True, slots=True)
class GitPatch:
    """A file's patch (read-only ``diff``, ``--no-ext-diff --no-textconv``), cut at
    ``cap_bytes``; ``truncated`` when it was cut."""

    data: bytes
    truncated: bool
    cap_bytes: int

    REQUIRED: ClassVar[tuple[str, ...]] = ("data", "truncated", "cap_bytes")

    def __post_init__(self) -> None:
        if not isinstance(self.data, bytes):
            raise ValueError("git.patch.data must be bytes")
        _check_bool(self.truncated, "git.patch.truncated")
        check_non_negative_int(self.cap_bytes, "git.patch.cap_bytes")
        if self.cap_bytes == 0:
            raise ValueError("git.patch.cap_bytes must be at least 1")
        if len(self.data) > self.cap_bytes:
            raise ValueError("git.patch.data must not exceed cap_bytes")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the bytes in base64."""
        return {
            "data": encode_base64(self.data),
            "truncated": self.truncated,
            "cap_bytes": self.cap_bytes,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git.patch"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        cap_bytes = read_int(document, "cap_bytes", what)
        return cls(
            data=decode_base64(document["data"], f"{what}.data", limit=max(cap_bytes, 0)),
            truncated=read_bool(document, "truncated", what),
            cap_bytes=cap_bytes,
        )


@dataclass(frozen=True, slots=True)
class GitView:
    """The reply of ``GET /m1/git/<agent>`` and, with ``view`` ``summary``, the snapshot's Git
    summaries.

    The worktree is located again on each refresh, from the newest provider record, so the
    view follows the agent into a linked worktree or a new ``cwd``. ``path`` is given exactly
    for the ``file`` view, whose entries are that path's and which carries the file's patch
    or its preview, never both. An area view lists only its area's entries, each path once.
    Without a repository there is no HEAD and nothing is listed; an unavailable worktree has
    no location; before the first commit HEAD is an unborn branch.
    """

    agent: Agent
    view: GitViewKind
    path: str | None
    state: GitState
    location: GitLocation | None
    head: GitHead | None
    entries: tuple[GitEntry, ...]
    preview: GitPreview | None
    patch: GitPatch | None
    refreshed_at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "agent",
        "view",
        "path",
        "state",
        "location",
        "head",
        "entries",
        "preview",
        "patch",
        "refreshed_at",
    )

    def __post_init__(self) -> None:
        if not isinstance(self.agent, Agent):
            raise ValueError("git.agent must be an Agent")
        if not isinstance(self.view, GitViewKind):
            raise ValueError("git.view must be a GitViewKind")
        if not isinstance(self.state, GitState):
            raise ValueError("git.state must be a GitState")
        if (self.path is not None) != (self.view is GitViewKind.FILE):
            raise ValueError("git.path is given exactly for the file view")
        if self.path is not None:
            _check_relative(self.path, "git.path")
        self._check_location()
        if not isinstance(self.entries, tuple) or not all(
            isinstance(item, GitEntry) for item in self.entries
        ):
            raise ValueError("git.entries must be a tuple of GitEntry")
        if self.preview is not None and not isinstance(self.preview, GitPreview):
            raise ValueError("git.preview must be a GitPreview or None")
        if self.patch is not None and not isinstance(self.patch, GitPatch):
            raise ValueError("git.patch must be a GitPatch or None")
        self._check_listing()
        check_time(self.refreshed_at, "git.refreshed_at")

    def _check_location(self) -> None:
        if self.state is GitState.WORKTREE_UNAVAILABLE:
            if self.location is not None:
                raise ValueError("an unavailable worktree has no location")
        elif not isinstance(self.location, GitLocation):
            raise ValueError("git.location must be a GitLocation")
        elif self.location.is_repository != (self.state in _REPOSITORY_STATES):
            raise ValueError(f"git.location does not match the state {self.state}")
        if self.state not in _REPOSITORY_STATES:
            if self.head is not None:
                raise ValueError("git.head is given only for a repository")
        elif not isinstance(self.head, GitHead):
            raise ValueError("git.head must be a GitHead")
        elif self.state is GitState.NO_FIRST_COMMIT and self.head.branch is None:
            raise ValueError("before the first commit HEAD is an unborn branch")

    def _check_listing(self) -> None:
        if self.state not in _REPOSITORY_STATES and (
            self.entries or self.preview is not None or self.patch is not None
        ):
            raise ValueError("nothing is listed without a repository")
        keys = [(item.area, item.path) for item in self.entries]
        if len(set(keys)) != len(keys):
            raise ValueError("git.entries lists each path once per area")
        area = AREA_VIEWS.get(self.view)
        if area is not None and any(item.area is not area for item in self.entries):
            raise ValueError(f"the {self.view} view lists only {area} entries")
        if self.view is GitViewKind.FILE:
            if any(item.path != self.path for item in self.entries):
                raise ValueError("the file view lists only its path's entries")
            if self.preview is not None and self.patch is not None:
                raise ValueError("the file view carries a patch or a preview, never both")
        elif self.preview is not None or self.patch is not None:
            raise ValueError("only the file view carries a patch or a preview")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "agent": self.agent.value,
            "view": self.view.value,
            "path": self.path,
            "state": self.state.value,
            "location": None if self.location is None else self.location.to_dict(),
            "head": None if self.head is None else self.head.to_dict(),
            "entries": [item.to_dict() for item in self.entries],
            "preview": None if self.preview is None else self.preview.to_dict(),
            "patch": None if self.patch is None else self.patch.to_dict(),
            "refreshed_at": format_time(self.refreshed_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "git"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        location = read_optional_object(document, "location", what)
        head = read_optional_object(document, "head", what)
        preview = read_optional_object(document, "preview", what)
        patch = read_optional_object(document, "patch", what)
        return cls(
            agent=read_enum(document, "agent", Agent, what),
            view=read_enum(document, "view", GitViewKind, what),
            path=read_optional_str(document, "path", what),
            state=read_enum(document, "state", GitState, what),
            location=None if location is None else GitLocation.from_dict(location),
            head=None if head is None else GitHead.from_dict(head),
            entries=tuple(
                GitEntry.from_dict(item) for item in read_list(document, "entries", what)
            ),
            preview=None if preview is None else GitPreview.from_dict(preview),
            patch=None if patch is None else GitPatch.from_dict(patch),
            refreshed_at=read_time(document, "refreshed_at", what),
        )
