"""An installed copy of an ORBITAL skill: the manifest beside its files, its registration with
the host service, and the launcher's account of an engagement's worker plugin (R2 sections 7.1,
7.2, 8.1; D1, D2, D4).

An installation is identified by its revision (``<skill>@<package version>+<12 hex>``), a fresh
install id and its per-file entries (R1a's :class:`SkillFile`), sorted by path. Paths are relative
to the skill directory for Codex (``SKILL.md``, ``reference.md``) and to the plugin root for
Claude Code (``.claude-plugin/plugin.json``, ``skills/orbital-worker/SKILL.md``, ...).
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.decision_context import SkillEntry, SkillFile
from orbital_core.bridges.models.utils import (
    canonical_json,
    check_time,
    check_uuid,
    decode_canonical_json,
    format_time,
    optional_time,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_optional_object,
    read_optional_str,
    read_optional_time,
    read_optional_uuid,
    read_str,
    read_time,
    read_uuid,
    require_exact_keys,
    require_keys,
    require_object,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillScope

COORDINATOR_SKILL = "orbital-coordinator"
WORKER_SKILL = "orbital-worker"
PLUGIN_NAME = "orbital"
WORKER_SKILL_NAMESPACED = f"{PLUGIN_NAME}:{WORKER_SKILL}"
MANIFEST_NAME = "MANIFEST.json"
MANIFEST_FORMAT = 1
MAX_SKILL_FILES = 16
MAX_SKILL_PATH = 4096

REVISION_PATTERN = re.compile(
    r"(?P<skill>orbital-coordinator|orbital-worker)"
    r"@(?P<version>[0-9A-Za-z][0-9A-Za-z.!+_-]{0,63})\+(?P<digest>[0-9a-f]{12})"
)
ENTRY_COMPONENT = re.compile(r"\.?[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


class SkillAgent(StrEnum):
    """The agent a skill is for; each has exactly one ORBITAL skill."""

    CODEX = "codex"
    CLAUDE = "claude"

    @property
    def skill(self) -> str:
        """``orbital-coordinator`` for Codex, ``orbital-worker`` for Claude Code."""
        return COORDINATOR_SKILL if self is SkillAgent.CODEX else WORKER_SKILL

    @property
    def scopes(self) -> frozenset[SkillScope]:
        """The scopes an installation for this agent may have."""
        if self is SkillAgent.CODEX:
            return frozenset({SkillScope.ENGAGEMENT, SkillScope.REPOSITORY, SkillScope.USER})
        return frozenset({SkillScope.ENGAGEMENT, SkillScope.EXTERNAL})


class SkillScope(StrEnum):
    """Where an installation lives.

    * ``engagement``: Codex: ``~/.local/share/orbital/skills/<engagement>/``; Claude Code: the
      launcher's plugin for the engagement, in the launch sandbox.
    * ``repository``: Codex: ``.agents/skills/`` in the workspace's repository.
    * ``user``: Codex: ``$CODEX_HOME/skills/``.
    * ``external``: Claude Code: an installation you enrolled (``orbital-control skills
      enroll``), which the launcher hashes and passes.
    """

    ENGAGEMENT = "engagement"
    REPOSITORY = "repository"
    USER = "user"
    EXTERNAL = "external"


class InstallationState(StrEnum):
    """``active``: the registration in force. ``replaced``: a later registration of the same
    path, or of the engagement's worker skill, took its place; kept for the timeline."""

    ACTIVE = "active"
    REPLACED = "replaced"


def revision_skill(revision: object) -> str | None:
    """The skill a well-formed revision names, or ``None`` if *revision* is malformed."""
    if not isinstance(revision, str):
        return None
    match = REVISION_PATTERN.fullmatch(revision)
    return None if match is None else match.group("skill")


def is_entry_path(path: object) -> bool:
    """``True`` for a relative path of plain components (``SKILL.md``,
    ``.claude-plugin/plugin.json``): no ``.`` or ``..``, no empty component, no leading ``/``."""
    if not isinstance(path, str) or not path or len(path) > MAX_SKILL_PATH:
        return False
    return all(ENTRY_COMPONENT.fullmatch(part) is not None for part in path.split("/"))


def check_files(files: object, what: str) -> None:
    """Raise ``ValueError`` unless *files* is a non-empty tuple of :class:`SkillFile` whose
    paths are entry paths, sorted and unique (the canonical order of every per-file list)."""
    if not isinstance(files, tuple) or not all(isinstance(item, SkillFile) for item in files):
        raise ValueError(f"{what} must be a tuple of SkillFile")
    if not files or len(files) > MAX_SKILL_FILES:
        raise ValueError(f"{what} must list between 1 and {MAX_SKILL_FILES} files")
    paths = [item.path for item in files]
    for path in paths:
        if not is_entry_path(path):
            raise ValueError(f"{what}: {path!r} is not a relative path of plain components")
    if paths != sorted(set(paths)):
        raise ValueError(f"{what} must be sorted by path, each path once")


def sorted_files(files: Iterable[SkillFile]) -> tuple[SkillFile, ...]:
    """*files* in the canonical order (by path)."""
    return tuple(sorted(files, key=lambda item: item.path))


def read_files(document: Mapping[str, Any], key: str, what: str) -> tuple[SkillFile, ...]:
    """The per-file entries at *key*, strictly parsed, in the order given."""
    items = read_list(document, key, what)
    if len(items) > MAX_SKILL_FILES:
        raise ValueError(f"{what}.{key} lists more than {MAX_SKILL_FILES} files")
    return tuple(SkillFile.from_dict(item) for item in items)


def check_absolute_path(path: object, what: str) -> None:
    """Raise ``ValueError`` unless *path* is an absolute, normalized path."""
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or len(path) > MAX_SKILL_PATH
        or "\x00" in path
        or posixpath.normpath(path) != path
    ):
        raise ValueError(f"{what} must be an absolute, normalized path")


def _check_identity(agent: object, skill: object, revision: object, install_id: object) -> None:
    if not isinstance(agent, SkillAgent):
        raise ValueError("agent must be a SkillAgent")
    if skill != agent.skill:
        raise ValueError(f"the {agent.value} skill is {agent.skill!r}, not {skill!r}")
    if revision_skill(revision) != skill:
        raise ValueError(
            f"revision must be {skill}@<package version>+<12 hex digits>, not {revision!r}"
        )
    check_uuid(install_id, "install_id")


def _check_scope(agent: SkillAgent, scope: object) -> None:
    if not isinstance(scope, SkillScope):
        raise ValueError("scope must be a SkillScope")
    if scope not in agent.scopes:
        raise ValueError(f"a {agent.value} installation cannot have the scope {scope.value!r}")


@dataclass(frozen=True, slots=True)
class SkillManifest:
    """``MANIFEST.json``, beside the files it lists (format 1).

    It is not itself an entry: an installation check requires the file to hold exactly
    :meth:`to_bytes` of the entries it found. ``engagement_id`` is ``None`` only for an
    installation written for enrolment, which the enrolment binds to its engagement.
    """

    agent: SkillAgent
    skill: str
    revision: str
    install_id: str
    engagement_id: str | None
    scope: SkillScope
    files: tuple[SkillFile, ...]

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"format", "agent", "skill", "revision", "install_id", "engagement_id", "scope", "files"}
    )

    def __post_init__(self) -> None:
        _check_identity(self.agent, self.skill, self.revision, self.install_id)
        _check_scope(self.agent, self.scope)
        check_uuid(self.engagement_id, "engagement_id", optional=True)
        if self.engagement_id is None and self.scope is not SkillScope.EXTERNAL:
            raise ValueError("only an installation for enrolment has no engagement")
        check_files(self.files, "manifest.files")

    def entry(self) -> SkillEntry:
        """The installation as a decision's ``context.skills`` entry lists it."""
        return SkillEntry(self.install_id, self.revision, self.files)

    def to_dict(self) -> dict[str, Any]:
        """The manifest's JSON form."""
        return {
            "format": MANIFEST_FORMAT,
            "agent": self.agent.value,
            "skill": self.skill,
            "revision": self.revision,
            "install_id": self.install_id,
            "engagement_id": self.engagement_id,
            "scope": self.scope.value,
            "files": [item.to_dict() for item in self.files],
        }

    def to_bytes(self) -> bytes:
        """The file's exact bytes: canonical JSON (sorted keys, no whitespace)."""
        return canonical_json(self.to_dict())

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse :meth:`to_dict`'s form; another format is refused."""
        what = "manifest"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        if read_int(document, "format", what) != MANIFEST_FORMAT:
            raise ValueError(f"{what} format {document['format']} is not implemented")
        return cls(
            agent=read_enum(document, "agent", SkillAgent, what),
            skill=read_str(document, "skill", what),
            revision=read_str(document, "revision", what),
            install_id=read_uuid(document, "install_id", what),
            engagement_id=read_optional_uuid(document, "engagement_id", what),
            scope=read_enum(document, "scope", SkillScope, what),
            files=read_files(document, "files", what),
        )

    @classmethod
    def from_bytes(cls, raw: bytes) -> Self:
        """Parse the file's bytes, which must be canonical JSON."""
        return cls.from_dict(decode_canonical_json(raw, MANIFEST_NAME))


@dataclass(frozen=True, slots=True)
class SkillSubmission:
    """``POST /v2/skills/installations``: a Codex-side installation to register for the open
    engagement (section 7.1). Unknown keys are ignored (R1a D14); ``replace`` defaults to false.
    """

    agent: SkillAgent
    skill: str
    revision: str
    install_id: str
    scope: SkillScope
    path: str
    files: tuple[SkillFile, ...]
    replace: bool = False

    REQUIRED: ClassVar[frozenset[str]] = frozenset(
        {"agent", "skill", "revision", "install_id", "scope", "path", "files"}
    )

    def __post_init__(self) -> None:
        _check_identity(self.agent, self.skill, self.revision, self.install_id)
        if self.agent is not SkillAgent.CODEX:
            raise ValueError("only a Codex installation is registered this way")
        _check_scope(self.agent, self.scope)
        check_absolute_path(self.path, "path")
        check_files(self.files, "files")
        if not isinstance(self.replace, bool):
            raise ValueError("replace must be a boolean")

    def entry(self) -> SkillEntry:
        """The submitted installation as a ``context.skills`` entry."""
        return SkillEntry(self.install_id, self.revision, self.files)

    def to_dict(self) -> dict[str, Any]:
        """The request body."""
        return {
            "agent": self.agent.value,
            "skill": self.skill,
            "revision": self.revision,
            "install_id": self.install_id,
            "scope": self.scope.value,
            "path": self.path,
            "files": [item.to_dict() for item in self.files],
            "replace": self.replace,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the request body."""
        what = "request"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            agent=read_enum(document, "agent", SkillAgent, what),
            skill=read_str(document, "skill", what),
            revision=read_str(document, "revision", what),
            install_id=read_uuid(document, "install_id", what),
            scope=read_enum(document, "scope", SkillScope, what),
            path=read_str(document, "path", what),
            files=read_files(document, "files", what),
            replace=read_bool(document, "replace", what) if "replace" in document else False,
        )


@dataclass(frozen=True, slots=True)
class SkillInstallation:
    """A registration the host service keeps (``skill_installations``).

    * A Codex installation is registered by ``orbital-bridge skills install``; its entries are
      the host's own rendering of its package copy with the submitted install id.
    * The engagement's worker skill is registered from the launcher's answer to
      ``register_engagement`` (scope ``engagement``) or ``enroll_skill`` (scope ``external``);
      ``invocation`` is the brief's first line that invokes it.

    One worker registration per engagement and one path per agent are ``active`` at a time.
    """

    registration_id: str
    engagement_id: str
    agent: SkillAgent
    skill: str
    revision: str
    install_id: str
    scope: SkillScope
    path: str
    files: tuple[SkillFile, ...]
    invocation: str | None
    state: InstallationState
    registered_at: datetime
    replaced_at: datetime | None = None
    replaced_by: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "registration_id",
            "engagement_id",
            "agent",
            "skill",
            "revision",
            "install_id",
            "scope",
            "path",
            "files",
            "invocation",
            "state",
            "registered_at",
            "replaced_at",
            "replaced_by",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.registration_id, "registration_id")
        check_uuid(self.engagement_id, "engagement_id")
        _check_identity(self.agent, self.skill, self.revision, self.install_id)
        _check_scope(self.agent, self.scope)
        check_absolute_path(self.path, "path")
        check_files(self.files, "files")
        if self.agent is SkillAgent.CLAUDE:
            if not isinstance(self.invocation, str) or not self.invocation.strip():
                raise ValueError("a worker registration names its invocation")
        elif self.invocation is not None:
            raise ValueError("a Codex registration has no invocation")
        if not isinstance(self.state, InstallationState):
            raise ValueError("state must be an InstallationState")
        check_time(self.registered_at, "registered_at")
        check_time(self.replaced_at, "replaced_at", optional=True)
        check_uuid(self.replaced_by, "replaced_by", optional=True)
        replaced = self.state is InstallationState.REPLACED
        if replaced != (self.replaced_at is not None):
            raise ValueError("replaced_at is set exactly when the registration was replaced")
        if self.replaced_by is not None and not replaced:
            raise ValueError("replaced_by is set only on a replaced registration")

    @property
    def is_active(self) -> bool:
        """``True`` while no later registration took this one's place."""
        return self.state is InstallationState.ACTIVE

    def entry(self) -> SkillEntry:
        """The registration as a decision's ``context.skills`` entry lists it."""
        return SkillEntry(self.install_id, self.revision, self.files)

    def matches(self, entry: SkillEntry) -> bool:
        """``True`` when *entry* names this installation with exactly these files."""
        return entry == self.entry()

    def replaced(self, at: datetime, by: str | None) -> Self:
        """This registration, replaced at *at* by registration *by* (``None``: none named)."""
        return replace(self, state=InstallationState.REPLACED, replaced_at=at, replaced_by=by)

    def to_dict(self) -> dict[str, Any]:
        """The full record, as the host store keeps it and the listing returns it."""
        return {
            "registration_id": self.registration_id,
            "engagement_id": self.engagement_id,
            "agent": self.agent.value,
            "skill": self.skill,
            "revision": self.revision,
            "install_id": self.install_id,
            "scope": self.scope.value,
            "path": self.path,
            "files": [item.to_dict() for item in self.files],
            "invocation": self.invocation,
            "state": self.state.value,
            "registered_at": format_time(self.registered_at),
            "replaced_at": optional_time(self.replaced_at),
            "replaced_by": self.replaced_by,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse :meth:`to_dict`'s form."""
        what = "skill installation"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            registration_id=read_uuid(document, "registration_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            agent=read_enum(document, "agent", SkillAgent, what),
            skill=read_str(document, "skill", what),
            revision=read_str(document, "revision", what),
            install_id=read_uuid(document, "install_id", what),
            scope=read_enum(document, "scope", SkillScope, what),
            path=read_str(document, "path", what),
            files=read_files(document, "files", what),
            invocation=read_optional_str(document, "invocation", what),
            state=read_enum(document, "state", InstallationState, what),
            registered_at=read_time(document, "registered_at", what),
            replaced_at=read_optional_time(document, "replaced_at", what),
            replaced_by=read_optional_uuid(document, "replaced_by", what),
        )


@dataclass(frozen=True, slots=True)
class WorkerPlugin:
    """The launcher's account of an engagement's worker plugin (section 7.2): the copy it wrote
    from its release copy (scope ``engagement``) or the external installation you enrolled
    (scope ``external``), with the per-file entries it computed itself, the directory it passes
    with ``--plugin-dir`` and the brief's first line that invokes the skill.

    The launcher answers ``register_engagement`` and ``enroll_skill`` with it and lists the
    newest in its hello; the host service registers it as the engagement's worker skill.
    """

    engagement_id: str
    scope: SkillScope
    skill: str
    revision: str
    install_id: str
    plugin_dir: str
    files: tuple[SkillFile, ...]
    invocation: str
    recorded_at: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "engagement_id",
            "scope",
            "skill",
            "revision",
            "install_id",
            "plugin_dir",
            "files",
            "invocation",
            "recorded_at",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.engagement_id, "engagement_id")
        _check_identity(SkillAgent.CLAUDE, self.skill, self.revision, self.install_id)
        _check_scope(SkillAgent.CLAUDE, self.scope)
        check_absolute_path(self.plugin_dir, "plugin_dir")
        check_files(self.files, "files")
        if not isinstance(self.invocation, str) or not self.invocation.strip():
            raise ValueError("invocation must be a non-blank string")
        if "\n" in self.invocation or "\r" in self.invocation:
            raise ValueError("invocation must be a single line")
        check_time(self.recorded_at, "recorded_at")

    def entry(self) -> SkillEntry:
        """The plugin as a decision's ``context.skills`` entry lists it."""
        return SkillEntry(self.install_id, self.revision, self.files)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "engagement_id": self.engagement_id,
            "scope": self.scope.value,
            "skill": self.skill,
            "revision": self.revision,
            "install_id": self.install_id,
            "plugin_dir": self.plugin_dir,
            "files": [item.to_dict() for item in self.files],
            "invocation": self.invocation,
            "recorded_at": format_time(self.recorded_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "worker plugin"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            engagement_id=read_uuid(document, "engagement_id", what),
            scope=read_enum(document, "scope", SkillScope, what),
            skill=read_str(document, "skill", what),
            revision=read_str(document, "revision", what),
            install_id=read_uuid(document, "install_id", what),
            plugin_dir=read_str(document, "plugin_dir", what),
            files=read_files(document, "files", what),
            invocation=read_str(document, "invocation", what),
            recorded_at=read_time(document, "recorded_at", what),
        )


# The plugin scope each launcher scope gives; ``off`` gives none.
PLUGIN_SCOPES = {
    WorkerSkillScope.ENGAGEMENT: SkillScope.ENGAGEMENT,
    WorkerSkillScope.EXTERNAL: SkillScope.EXTERNAL,
}
# The newest plugins a hello lists.
MAX_HELLO_PLUGINS = 16


def _check_plugin_scope(scope: WorkerSkillScope, plugin: WorkerPlugin | None) -> None:
    if plugin is not None and PLUGIN_SCOPES.get(scope) is not plugin.scope:
        raise ValueError(f"a launcher of scope {scope.value} holds no {plugin.scope.value} plugin")


@dataclass(frozen=True, slots=True)
class WorkerSkillAnswer:
    """The ``detail`` of the launcher's answer to ``register_engagement`` and ``enroll_skill``:
    its scope (``ORBITAL_WORKER_SKILL_SCOPE``) and the engagement's plugin, ``None`` when none
    applies (scope ``off``, or ``external`` with nothing enrolled)."""

    engagement_id: str
    scope: WorkerSkillScope
    plugin: WorkerPlugin | None

    KEYS: ClassVar[frozenset[str]] = frozenset({"engagement_id", "scope", "plugin"})

    def __post_init__(self) -> None:
        check_uuid(self.engagement_id, "engagement_id")
        if not isinstance(self.scope, WorkerSkillScope):
            raise ValueError("scope must be a WorkerSkillScope")
        if self.plugin is not None:
            if not isinstance(self.plugin, WorkerPlugin):
                raise ValueError("plugin must be a WorkerPlugin")
            if self.plugin.engagement_id != self.engagement_id:
                raise ValueError("the plugin belongs to another engagement")
        _check_plugin_scope(self.scope, self.plugin)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "engagement_id": self.engagement_id,
            "scope": self.scope.value,
            "plugin": None if self.plugin is None else self.plugin.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "worker skill answer"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        plugin = read_optional_object(document, "plugin", what)
        return cls(
            engagement_id=read_uuid(document, "engagement_id", what),
            scope=read_enum(document, "scope", WorkerSkillScope, what),
            plugin=None if plugin is None else WorkerPlugin.from_dict(plugin),
        )


@dataclass(frozen=True, slots=True)
class WorkerSkillFacts:
    """The launcher hello's ``worker_skill`` (section 7.2): its scope, the worker skill's
    revision in its release copy and the invocation form, and the newest engagement plugins it
    holds (at most :data:`MAX_HELLO_PLUGINS`). ``problem`` says why the release copy cannot be
    rendered (``release_revision`` is then ``None``)."""

    scope: WorkerSkillScope
    release_revision: str | None
    invocation: str
    plugins: tuple[WorkerPlugin, ...]
    problem: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {"scope", "release_revision", "invocation", "plugins", "problem"}
    )

    def __post_init__(self) -> None:
        if not isinstance(self.scope, WorkerSkillScope):
            raise ValueError("scope must be a WorkerSkillScope")
        if self.release_revision is not None and revision_skill(self.release_revision) != (
            WORKER_SKILL
        ):
            raise ValueError("release_revision must be an orbital-worker revision")
        if (self.release_revision is None) == (self.problem is None):
            raise ValueError("a release copy has a revision or a problem, never both")
        if not isinstance(self.invocation, str) or not self.invocation.strip():
            raise ValueError("invocation must be a non-blank string")
        if not isinstance(self.plugins, tuple) or len(self.plugins) > MAX_HELLO_PLUGINS:
            raise ValueError(f"plugins must be a tuple of at most {MAX_HELLO_PLUGINS} plugins")
        for plugin in self.plugins:
            if not isinstance(plugin, WorkerPlugin):
                raise ValueError("plugins must be WorkerPlugin records")

    def plugin_of(self, engagement_id: str) -> WorkerPlugin | None:
        """The plugin listed for *engagement_id*, if the hello lists one."""
        return next((item for item in self.plugins if item.engagement_id == engagement_id), None)

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "scope": self.scope.value,
            "release_revision": self.release_revision,
            "invocation": self.invocation,
            "plugins": [item.to_dict() for item in self.plugins],
            "problem": self.problem,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "worker_skill"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            scope=read_enum(document, "scope", WorkerSkillScope, what),
            release_revision=read_optional_str(document, "release_revision", what),
            invocation=read_str(document, "invocation", what),
            plugins=tuple(
                WorkerPlugin.from_dict(item) for item in read_list(document, "plugins", what)
            ),
            problem=read_optional_str(document, "problem", what),
        )
