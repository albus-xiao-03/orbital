"""Render the ORBITAL skills and write, read and check their installations (R2 section 8.1;
D1, D2, D4).

* A Codex installation is ``<root>/orbital-coordinator/``: ``SKILL.md``, ``reference.md`` and
  ``MANIFEST.json``.
* The worker plugin is ``<root>/orbital/``: ``.claude-plugin/plugin.json``,
  ``skills/orbital-worker/SKILL.md``, ``skills/orbital-worker/reference.md`` and
  ``MANIFEST.json``. The launcher writes one per engagement in the launch sandbox;
  ``orbital-bridge skills install --agent claude --target DIR`` writes one for enrolment.

Only ``SKILL.md`` is rendered: its two markers become the revision and the install id.
``reference.md`` is copied unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from orbital_core.bridges.installation.utils import (
    IDENTITY_TEMPLATE,
    INSTALL_ID_MARKER,
    MARKER_PREFIX,
    REVISION_MARKER,
    SKILLS_DIR,
    VERSION_PATTERN,
    InstallationError,
    TreeContents,
    decode_text,
    entries_of,
    exact_set_problems,
    files_digest,
    front_matter_names,
    package_version,
    parse_identity,
    read_tree,
    top_level_name,
    write_tree,
)
from orbital_core.bridges.models.decision_context import SkillEntry, SkillFile
from orbital_core.bridges.models.skill_installation import (
    COORDINATOR_SKILL,
    MANIFEST_NAME,
    PLUGIN_NAME,
    WORKER_SKILL,
    WORKER_SKILL_NAMESPACED,
    SkillAgent,
    SkillManifest,
    SkillScope,
)
from orbital_core.bridges.models.utils import is_uuid, new_id

SKILL_FILE = "SKILL.md"
REFERENCE_FILE = "reference.md"
SOURCE_FILES = frozenset({SKILL_FILE, REFERENCE_FILE})
PLUGIN_MANIFEST = ".claude-plugin/plugin.json"
WORKER_DIRECTORY = f"skills/{WORKER_SKILL}"
PLUGIN_DESCRIPTION = "ORBITAL's worker skill, for tasks delegated to Claude Code through ORBITAL."
# What plugin.json holds, and nothing else: a key Claude Code reads as a hook, a server, an
# agent, command or skill path, or anything more, gives the plugin more than its one skill.
PLUGIN_KEYS = frozenset({"name", "version", "description"})
# The brief's first line that invokes the worker skill. F-1 did not run, so the form is an
# assumption (K1): natural language, never a line the CLI interprets locally (R1a 8.2 step 3).
WORKER_INVOCATION = (
    f"Use the {WORKER_SKILL_NAMESPACED} skill: this task is delegated to you through ORBITAL."
)
LAYOUTS: Mapping[SkillAgent, frozenset[str]] = MappingProxyType(
    {
        SkillAgent.CODEX: frozenset({SKILL_FILE, REFERENCE_FILE}),
        SkillAgent.CLAUDE: frozenset(
            {
                PLUGIN_MANIFEST,
                f"{WORKER_DIRECTORY}/{SKILL_FILE}",
                f"{WORKER_DIRECTORY}/{REFERENCE_FILE}",
            }
        ),
    }
)
DIRECTORY_NAMES: Mapping[SkillAgent, str] = MappingProxyType(
    {SkillAgent.CODEX: COORDINATOR_SKILL, SkillAgent.CLAUDE: PLUGIN_NAME}
)


def skill_file_path(agent: SkillAgent) -> str:
    """Where ``SKILL.md`` lies in *agent*'s installation layout."""
    return SKILL_FILE if agent is SkillAgent.CODEX else f"{WORKER_DIRECTORY}/{SKILL_FILE}"


# --- sources and rendering ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SkillSource:
    """A skill's packaged sources (``SKILL.md`` and ``reference.md``), unrendered, and the
    package version they belong to."""

    skill: str
    version: str
    files: Mapping[str, bytes]

    @property
    def digest(self) -> str:
        """The packaged-text digest (:func:`files_digest`)."""
        return files_digest(self.files)

    @property
    def revision(self) -> str:
        """``<skill>@<package version>+<the digest's first 12 hex digits>``."""
        return f"{self.skill}@{self.version}+{self.digest[:12]}"


def source_problems(skill: str, skill_text: str, reference_text: str) -> list[str]:
    """How a skill's sources break the rendering rules: ``SKILL.md``'s front matter names
    *skill* at its top level and nothing else, and it holds each marker and the identity line,
    and no other marker; ``reference.md`` holds no marker."""
    problems: list[str] = []
    if front_matter_names(skill_text) != frozenset({skill}) or top_level_name(skill_text) != skill:
        problems.append(f"SKILL.md's front matter must name {skill} and nothing else")
    for marker in (REVISION_MARKER, INSTALL_ID_MARKER):
        if marker not in skill_text:
            problems.append(f"SKILL.md lacks the marker {marker}")
    if MARKER_PREFIX in skill_text.replace(REVISION_MARKER, "").replace(INSTALL_ID_MARKER, ""):
        problems.append("SKILL.md holds a marker other than the revision and the install id")
    if IDENTITY_TEMPLATE not in skill_text:
        problems.append("SKILL.md lacks the identity line")
    if MARKER_PREFIX in reference_text:
        problems.append("reference.md holds a marker; it is copied unchanged")
    return problems


def load_source(
    skill: str, *, skills_dir: Path | None = None, version: str | None = None
) -> SkillSource:
    """The packaged sources of *skill* (``skills_dir`` defaults to the package data; the
    launcher passes its release copy's), checked against the rendering rules. Raises
    :class:`InstallationError` (``invalid_source`` or ``version_unknown``)."""
    if skill not in (COORDINATOR_SKILL, WORKER_SKILL):
        raise InstallationError("invalid_source", f"{skill!r} is not an ORBITAL skill")
    directory = (SKILLS_DIR if skills_dir is None else skills_dir) / skill
    contents = read_tree(directory)
    problems = list(contents.problems)
    if contents.directories:
        problems.append("it holds a directory")
    if set(contents.files) != SOURCE_FILES and not contents.problems:
        problems.append(
            f"it must hold exactly SKILL.md and reference.md, not {sorted(contents.files)}"
        )
    if not problems:
        try:
            skill_text = decode_text(contents.files[SKILL_FILE], "SKILL.md")
            reference_text = decode_text(contents.files[REFERENCE_FILE], "reference.md")
        except InstallationError as exc:
            problems.append(exc.message)
        else:
            problems.extend(source_problems(skill, skill_text, reference_text))
    if problems:
        raise InstallationError(
            "invalid_source",
            f"the packaged skill at {directory} is invalid: " + "; ".join(problems),
        )
    chosen = package_version() if version is None else version
    if VERSION_PATTERN.fullmatch(chosen) is None:
        raise InstallationError("version_unknown", f"{chosen!r} is not a package version")
    return SkillSource(skill, chosen, MappingProxyType(dict(contents.files)))


def render_skill(source: SkillSource, install_id: str) -> dict[str, bytes]:
    """``SKILL.md`` with the revision and *install_id* written in, and ``reference.md``
    unchanged."""
    if not is_uuid(install_id):
        raise ValueError("install_id must be a canonical, lowercase UUID")
    text = source.files[SKILL_FILE].decode("utf-8")
    rendered = text.replace(REVISION_MARKER, source.revision).replace(INSTALL_ID_MARKER, install_id)
    if parse_identity(rendered) != (source.revision, install_id):
        raise InstallationError(
            "invalid_source", f"the rendered {source.skill} SKILL.md holds no single identity line"
        )
    return {
        SKILL_FILE: rendered.encode("utf-8"),
        REFERENCE_FILE: bytes(source.files[REFERENCE_FILE]),
    }


def plugin_manifest(version: str) -> bytes:
    """``.claude-plugin/plugin.json``: the plugin ``orbital``, so the worker skill's
    namespaced name is ``orbital:orbital-worker``."""
    document = {"name": PLUGIN_NAME, "version": version, "description": PLUGIN_DESCRIPTION}
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


@dataclass(frozen=True, slots=True)
class RenderedInstallation:
    """An installation ready to write: its manifest and every entry's bytes, by path."""

    manifest: SkillManifest
    files: Mapping[str, bytes]

    def tree(self) -> dict[str, bytes]:
        """Every file to write, ``MANIFEST.json`` included."""
        return {**self.files, MANIFEST_NAME: self.manifest.to_bytes()}

    def entry(self) -> SkillEntry:
        """The installation as a decision's ``context.skills`` entry lists it."""
        return self.manifest.entry()


def render_files(agent: SkillAgent, source: SkillSource, install_id: str) -> dict[str, bytes]:
    """Every entry's bytes, by path, of *source* rendered with *install_id* in *agent*'s
    layout (``MANIFEST.json`` aside)."""
    if source.skill != agent.skill:
        raise ValueError(f"the {agent.value} skill is {agent.skill}, not {source.skill}")
    rendered = render_skill(source, install_id)
    if agent is SkillAgent.CODEX:
        return rendered
    return {
        PLUGIN_MANIFEST: plugin_manifest(source.version),
        f"{WORKER_DIRECTORY}/{SKILL_FILE}": rendered[SKILL_FILE],
        f"{WORKER_DIRECTORY}/{REFERENCE_FILE}": rendered[REFERENCE_FILE],
    }


def render_installation(
    agent: SkillAgent,
    source: SkillSource,
    *,
    install_id: str,
    engagement_id: str | None,
    scope: SkillScope,
) -> RenderedInstallation:
    """*source* rendered with *install_id* in *agent*'s layout, with its manifest."""
    files = render_files(agent, source, install_id)
    manifest = SkillManifest(
        agent, source.skill, source.revision, install_id, engagement_id, scope, entries_of(files)
    )
    return RenderedInstallation(manifest, MappingProxyType(files))


def expected_files(
    agent: SkillAgent, install_id: str, *, source: SkillSource | None = None
) -> tuple[SkillFile, ...]:
    """The per-file entries this package's own copy gives for an installation of *agent*'s skill
    with *install_id* (the host service's expectation for a registration)."""
    chosen = load_source(agent.skill) if source is None else source
    return entries_of(render_files(agent, chosen, install_id))


# --- reading and checking an installation -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InstalledCopy:
    """An installation as found on disk, checked against its own manifest and its agent's
    layout.

    ``files`` are the entries found, ``MANIFEST.json`` left out, so an extra file shows there
    too. ``identity`` is the ``(revision, install id)`` of ``SKILL.md``'s identity line, and
    ``skill_text`` that file's text as this read found it (the launcher compares a run's skill
    expansion with it).
    """

    path: Path
    agent: SkillAgent
    manifest: SkillManifest | None
    files: tuple[SkillFile, ...]
    identity: tuple[str, str] | None
    problems: tuple[str, ...]
    skill_text: str | None = None

    @property
    def ok(self) -> bool:
        """``True`` when the files are exactly the manifest's, in the agent's layout, and the
        identity line agrees with the manifest."""
        return self.manifest is not None and not self.problems


def _plugin_problems(found: TreeContents) -> list[str]:
    """How ``plugin.json`` differs from what :func:`plugin_manifest` writes: an object of
    exactly :data:`PLUGIN_KEYS`, naming the plugin ``orbital``, its version a package version
    and its description a string (D1-1: the plugin gains no hooks, servers, agents or commands
    unnoticed)."""
    data = found.files.get(PLUGIN_MANIFEST)
    if data is None:
        return []
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [f"{PLUGIN_MANIFEST} is not JSON"]
    if not isinstance(document, dict) or set(document) != PLUGIN_KEYS:
        keys = sorted(document) if isinstance(document, dict) else []
        return [
            f"{PLUGIN_MANIFEST} must hold exactly description, name and version, not "
            f"{', '.join(keys) or 'that'}"
        ]
    if document["name"] != PLUGIN_NAME:
        return [f"{PLUGIN_MANIFEST} must name the plugin {PLUGIN_NAME!r}"]
    version, description = document["version"], document["description"]
    if not isinstance(version, str) or VERSION_PATTERN.fullmatch(version) is None:
        return [f"{PLUGIN_MANIFEST}'s version must be a package version"]
    if not isinstance(description, str):
        return [f"{PLUGIN_MANIFEST}'s description must be a string"]
    return []


def inspect_installation(path: Path, agent: SkillAgent) -> InstalledCopy:
    """Read the installation at *path* exactly and check it (D1-1's exact set): any missing,
    changed or extra file, directory, symbolic link or special file is a problem."""
    contents = read_tree(path)
    found = contents.without(MANIFEST_NAME)
    files = entries_of(found.files)
    problems: list[str] = []
    manifest: SkillManifest | None = None
    raw = contents.files.get(MANIFEST_NAME)
    if raw is None:
        if not contents.problems:
            problems.append(f"{MANIFEST_NAME} is missing")
    else:
        try:
            manifest = SkillManifest.from_bytes(raw)
        except ValueError as exc:
            problems.append(f"{MANIFEST_NAME} is invalid ({exc})")
    if manifest is None:
        problems.extend(contents.problems)
    else:
        if manifest.agent is not agent:
            problems.append(f"{MANIFEST_NAME} is for {manifest.agent.value}, not {agent.value}")
        listed = {item.path for item in manifest.files}
        if listed != LAYOUTS[agent]:
            problems.append(
                f"{MANIFEST_NAME} lists {sorted(listed)}, not the layout {sorted(LAYOUTS[agent])}"
            )
        problems.extend(exact_set_problems(found, manifest.files))
    identity: tuple[str, str] | None = None
    skill_text: str | None = None
    skill_path = skill_file_path(agent)
    data = found.files.get(skill_path)
    if data is not None:
        try:
            text = decode_text(data, skill_path)
        except InstallationError as exc:
            problems.append(exc.message)
        else:
            skill_text = text
            identity = parse_identity(text)
            # The name a loader reads is the top-level one: exactly the skill, nothing else.
            only = frozenset({agent.skill})
            if front_matter_names(text) != only or top_level_name(text) != agent.skill:
                problems.append(
                    f"{skill_path}'s front matter must name {agent.skill} at its top level, and "
                    "nothing else"
                )
            if identity is None:
                problems.append(f"{skill_path} holds no single identity line")
            elif manifest is not None and identity != (manifest.revision, manifest.install_id):
                problems.append(
                    f"{skill_path}'s identity line names revision {identity[0]} and install id "
                    f"{identity[1]}, {MANIFEST_NAME} {manifest.revision} and {manifest.install_id}"
                )
    elif manifest is None:
        problems.append(f"{skill_path} is missing")
    if agent is SkillAgent.CLAUDE:
        problems.extend(_plugin_problems(found))
    return InstalledCopy(path, agent, manifest, files, identity, tuple(problems), skill_text)


def entry_problems(found: tuple[SkillFile, ...], expected: tuple[SkillFile, ...]) -> list[str]:
    """How the entries *found* differ from *expected*, path by path."""
    have = {item.path: item for item in found}
    want = {item.path: item for item in expected}
    problems = [f"missing file: {path}" for path in sorted(set(want) - set(have))]
    problems.extend(
        f"changed file: {path}"
        for path in sorted(set(want) & set(have))
        if have[path] != want[path]
    )
    problems.extend(f"extra file: {path}" for path in sorted(set(have) - set(want)))
    return problems


def compare_installation(
    path: Path, agent: SkillAgent, entry: SkillEntry
) -> tuple[InstalledCopy, list[str]]:
    """The installation at *path* read exactly (:func:`inspect_installation`) and compared with
    *entry*, the per-file entries recorded for it (the launcher's record of a worker plugin):
    its manifest must name the entry's install id and revision, and its files must be exactly
    the entry's. Returns the copy and every problem found, each once; none means the copy is
    exactly the recorded installation."""
    copy = inspect_installation(path, agent)
    problems = list(copy.problems)
    manifest = copy.manifest
    if manifest is not None:
        if manifest.install_id != entry.install_id:
            problems.append(
                f"{MANIFEST_NAME} names install id {manifest.install_id}, not {entry.install_id}"
            )
        if manifest.revision != entry.revision:
            problems.append(
                f"{MANIFEST_NAME} names revision {manifest.revision}, not {entry.revision}"
            )
    problems.extend(entry_problems(copy.files, entry.files))
    return copy, list(dict.fromkeys(problems))


# --- installing ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class InstallOutcome:
    """What :func:`install` did: the installation's directory and rendering, whether it wrote
    anything (``False``: an identical copy was already there), and the manifest of a different
    installation it replaced."""

    path: Path
    installation: RenderedInstallation
    written: bool
    replaced: SkillManifest | None


def install(
    agent: SkillAgent,
    root: Path,
    *,
    engagement_id: str | None,
    scope: SkillScope,
    replace: bool = False,
    source: SkillSource | None = None,
    directory_mode: int = 0o755,
    file_mode: int = 0o644,
) -> InstallOutcome:
    """Write *agent*'s skill as ``<root>/orbital-coordinator/`` (Codex) or ``<root>/orbital/``
    (the worker plugin), creating *root* if needed.

    * A directory there that holds no ORBITAL manifest, or another engagement's installation,
      is refused (``skill_installation_conflict``) unless *replace* is given.
    * An installation of the same engagement and revision keeps its install id; it is
      rewritten only if its files differ. Otherwise a fresh install id is drawn.
    * What was written is read back and checked before this returns.
    """
    chosen = load_source(agent.skill) if source is None else source
    target = root / DIRECTORY_NAMES[agent]
    previous: InstalledCopy | None = None
    install_id: str | None = None
    if target.is_symlink() or target.exists():
        previous = inspect_installation(target, agent)
        earlier = previous.manifest
        if earlier is None:
            if not replace:
                raise InstallationError(
                    "skill_installation_conflict",
                    f"{target} exists and holds no ORBITAL installation; --replace overwrites it",
                )
        elif earlier.engagement_id != engagement_id:
            if not replace:
                owner = earlier.engagement_id or "none (written for enrolment)"
                raise InstallationError(
                    "skill_installation_conflict",
                    f"{target} holds another engagement's installation (engagement {owner}); "
                    "--replace overwrites it",
                )
        elif earlier.agent is agent and earlier.revision == chosen.revision:
            install_id = earlier.install_id
    rendered = render_installation(
        agent,
        chosen,
        install_id=new_id() if install_id is None else install_id,
        engagement_id=engagement_id,
        scope=scope,
    )
    if previous is not None and previous.ok and previous.manifest == rendered.manifest:
        return InstallOutcome(target, rendered, written=False, replaced=None)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise InstallationError("write_failed", f"{root} cannot be created: {exc}") from None
    write_tree(target, rendered.tree(), directory_mode=directory_mode, file_mode=file_mode)
    after = inspect_installation(target, agent)
    if not after.ok or after.manifest != rendered.manifest:
        raise InstallationError(
            "write_failed",
            f"{target} does not read back as written: " + "; ".join(after.problems or ("differs",)),
        )
    replaced = None
    earlier = None if previous is None else previous.manifest
    if earlier is not None and earlier.install_id != rendered.manifest.install_id:
        replaced = earlier
    return InstallOutcome(target, rendered, written=True, replaced=replaced)
