"""The context inspector: what an activation's session would load beyond the brief and Claude
Code's own system prompt, and its comparison with your signed context (plan R1a 6.4, 8.2 step
3; D28).

The derivation (section 6.4, step 1) comes from what the launcher controls:

- Instruction pieces. Every ``CLAUDE.md`` and ``CLAUDE.local.md`` under the project tree, at the
  root and nested, is listed with its full text (``source`` ``project`` or ``local``). The
  managed settings exclude them all (``claudeMdExcludes``), so none loads unless you sign it, and
  an activation then receives the exact signed text through ``--append-system-prompt``, each
  piece headed by its path, never the file: no read can differ from what you signed. The run
  user's ``~/.claude/CLAUDE.md`` and ``~/.claude/rules/**/*.md`` are user sources the exclusion
  does not cover (``source`` ``user``): they would load, so they join the derivation and must be
  signed.
- Loader locations. ``skills``, ``commands``, ``agents`` and ``output-styles`` under every
  ``.claude`` directory of the project tree, at the root and nested, and under the run user's
  ``~/.claude``: the names they define, each with the digest of its file. A location the
  launcher cannot scan (a symbolic link, an unreadable directory) may define any name.

The comparison refuses an activation with:

- ``context_shadowed``: a project loader location defines a name your context lists (a skill,
  an agent, the output style), so no same-named or hidden copy can compete with a signed one;
- ``context_changed``: a user source that is not signed as it is now (an instruction file,
  anything a user loader location defines, a source that cannot be listed); a file the session
  reports it loaded (``InstructionsLoaded``) that is not a signed piece as it is now; ``init``
  reporting built-in tools other than the signed set, an MCP server or plugin you did not sign,
  an agent, skill or slash command a scanned location defines that you did not sign, or another
  output style; a derived file whose digest changed between the launch and the gate.

A name ``init`` reports that no scanned location defines is taken as the pinned version's own:
no qualification record lists those yet, and under the launch's settings every other
definition comes from a location the derivation scans.

R2 (section 8.1) adds the worker skill. Your signed ``context.skills`` names it by its
revision's skill, bare and namespaced (``orbital-worker``, ``orbital:orbital-worker``), so a
project copy of either name is ``context_shadowed``; a project skill is listed under its
directory's name and under every ``name:`` of its front matter, so a copy under another
directory name, a hidden one included, is found too. ``init`` may report the plugin
``orbital`` only from the run's own plugin directory, and the worker skill neither from
another path nor without that plugin. At the run's end the transcript's skill expansions and
the gate's ``Skill`` calls give the labels *selected* and *invoked*
(:func:`skill_labels`).
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orbital_core.bridges.installation.utils import (
    front_matter_names,
    parse_identity,
    read_front_matter_names,
    strip_front_matter,
)
from orbital_core.bridges.models.decision_context import DecisionContext, InstructionPiece
from orbital_core.bridges.models.skill_installation import (
    PLUGIN_NAME,
    WORKER_SKILL,
    WORKER_SKILL_NAMESPACED,
    revision_skill,
)
from orbital_core.bridges.models.utils import canonical_json, sha256_hex, text_sha256
from orbital_core.launcher.utils import read_regular_file

SOURCE_PROJECT = "project"
SOURCE_LOCAL = "local"
SOURCE_USER = "user"
# The sources the managed settings exclude: they reach a session only as signed text.
EXCLUDED_SOURCES = frozenset({SOURCE_PROJECT, SOURCE_LOCAL})
INSTRUCTION_FILES = {"CLAUDE.md": SOURCE_PROJECT, "CLAUDE.local.md": SOURCE_LOCAL}
LOADER_KINDS = ("skills", "commands", "agents", "output-styles")
KIND_NAMES = {
    "skills": "skill",
    "commands": "command",
    "agents": "agent",
    "output-styles": "output style",
    "*": "definition",
}
SKILL_FILE = "SKILL.md"
# A location that cannot be scanned: it may define any name of any kind.
ANY = "*"
SKIPPED_DIRECTORIES = frozenset({".git"})
MAX_PIECES = 64
MAX_PIECE_BYTES = 256 * 1024
MAX_DEFINITION_BYTES = 1024 * 1024
MAX_WALK_DIRECTORIES = 100_000
# One launch argument holds at most 128 KiB (MAX_ARG_STRLEN); the signed pieces stay below.
MAX_SYSTEM_PROMPT_BYTES = 96 * 1024
MCP_TOOL_PREFIX = "mcp__"
# R2 section 8.1: the worker skill's names, how a transcript records a skill's expansion (K1's
# assumption until F-1 or T-0 runs: a ``user`` entry the CLI marks ``isMeta``, after the
# assistant's ``Skill`` tool call, whose text begins with this line), how much of a run's
# transcript is read for it, and the evidence labels.
WORKER_NAMES = frozenset({WORKER_SKILL, WORKER_SKILL_NAMESPACED})
EXPANSION_PREFIX = "Base directory for this skill: "
SKILL_TOOL = "Skill"
MAX_TRANSCRIPT_SCAN = 32 * 1024 * 1024
VERIFIED = "verified"
UNVERIFIED = "unverified"
FAILED = "failed"
NOT_OBSERVED = "not_observed"


@dataclass(frozen=True, slots=True)
class Definition:
    """A name a loader location defines: its kind, the file it comes from and that file's
    digest (empty when it cannot be read), in the project tree or the run user's home."""

    kind: str
    name: str
    path: str
    sha256: str
    user: bool

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "kind": self.kind,
            "name": self.name,
            "path": self.path,
            "sha256": self.sha256,
            "user": self.user,
        }


@dataclass(frozen=True, slots=True)
class Derivation:
    """What a session would load beyond the brief, as the launcher derived it."""

    pieces: tuple[InstructionPiece, ...]
    definitions: tuple[Definition, ...]
    problems: tuple[str, ...]

    def digest(self) -> str:
        """SHA-256 over every piece and definition (by digest) and every problem."""
        document = {
            "pieces": [[piece.source, piece.path, piece.sha256] for piece in self.pieces],
            "definitions": [item.to_dict() for item in self.definitions],
            "problems": list(self.problems),
        }
        return sha256_hex(canonical_json(document))

    def to_dict(self) -> dict[str, Any]:
        """What ``GET /l1/context`` reports besides the pieces: the definitions found, the
        sources that cannot be listed, and the derivation's digest."""
        return {
            "definitions": [item.to_dict() for item in self.definitions],
            "problems": list(self.problems),
            "sha256": self.digest(),
        }


# --- the derivation ----------------------------------------------------------------------------


def derive(project_root: Path, home: Path | None) -> Derivation:
    """Section 6.4's step 1 over the project tree and the run user's ``~/.claude``."""
    pieces: list[InstructionPiece] = []
    definitions: list[Definition] = []
    problems: list[str] = []
    unreadable: list[str] = []
    tree = os.walk(
        project_root, followlinks=False, onerror=lambda error: unreadable.append(error.filename)
    )
    for walked, (directory, names, files) in enumerate(tree, start=1):
        if walked > MAX_WALK_DIRECTORIES:
            definitions.append(Definition(ANY, ANY, str(directory), "", False))
            problems.append(
                f"the project tree holds more than {MAX_WALK_DIRECTORIES} directories; "
                "the rest cannot be scanned"
            )
            break
        here = Path(directory)
        names[:] = sorted(name for name in names if name not in SKIPPED_DIRECTORIES)
        for name in sorted(files):
            source = INSTRUCTION_FILES.get(name)
            if source is not None and len(pieces) < MAX_PIECES:
                piece = read_piece(here / name, source)
                if piece is not None:
                    pieces.append(piece)
        for name in list(names):
            if name == ".claude" and (here / name).is_symlink():
                definitions.append(Definition(ANY, ANY, str(here / name), "", False))
        if here.name == ".claude":
            definitions.extend(_definitions(here, user=False))
    definitions.extend(Definition(ANY, ANY, str(path), "", False) for path in unreadable)
    if home is not None:
        claude = home / ".claude"
        _user_piece(claude / "CLAUDE.md", pieces, problems)
        rules, broken = _markdown_files(claude / "rules")
        for path in rules:
            _user_piece(path, pieces, problems)
        problems.extend(f"{path} would load and cannot be scanned" for path in broken)
        definitions.extend(_definitions(claude, user=True))
    return Derivation(tuple(pieces), tuple(definitions), tuple(problems))


def read_piece(path: Path, source: str) -> InstructionPiece | None:
    """The instruction file at *path* as a piece, or ``None`` when it is not a regular UTF-8
    file within the size a piece may have."""
    try:
        text = read_regular_file(path, MAX_PIECE_BYTES, "the instruction file").decode("utf-8")
    except (OSError, ValueError):
        return None
    return InstructionPiece(source, str(path), text_sha256(text), text)


def file_sha256(path: Path, limit: int = MAX_DEFINITION_BYTES) -> str | None:
    """SHA-256 of the regular file at *path* (not through a symbolic link), or ``None``."""
    try:
        return sha256_hex(read_regular_file(path, limit, "the file"))
    except (OSError, ValueError):
        return None


def normal_path(value: str) -> str:
    """*value* with its directory resolved, the last component kept as named."""
    directory, name = os.path.split(value)
    return str(Path(os.path.realpath(directory or ".")) / name)


def _user_piece(path: Path, pieces: list[InstructionPiece], problems: list[str]) -> None:
    try:
        path.lstat()
    except FileNotFoundError:
        return
    except OSError:
        problems.append(f"{path} would load and cannot be read")
        return
    piece = read_piece(path, SOURCE_USER)
    if piece is None:
        problems.append(f"{path} would load and cannot be listed")
    elif len(pieces) >= MAX_PIECES:
        problems.append(f"{path} would load beyond the {MAX_PIECES} pieces a context lists")
    else:
        pieces.append(piece)


def _markdown_files(root: Path) -> tuple[list[Path], list[Path]]:
    """The ``.md`` files under *root*, and the entries there that cannot be scanned (a
    symbolic link, an unreadable directory)."""
    found: list[Path] = []
    broken: list[Path] = []
    try:
        info = root.lstat()
    except FileNotFoundError:
        return found, broken
    except OSError:
        return found, [root]
    if not stat.S_ISDIR(info.st_mode):
        return found, [root]
    for directory, names, files in os.walk(
        root, followlinks=False, onerror=lambda error: broken.append(Path(error.filename))
    ):
        here = Path(directory)
        for name in sorted(names):
            if (here / name).is_symlink():
                broken.append(here / name)
        names[:] = sorted(name for name in names if not (here / name).is_symlink())
        found.extend(here / name for name in sorted(files) if name.endswith(".md"))
    return found, broken


def _definitions(claude: Path, *, user: bool) -> list[Definition]:
    """The names the loader locations under one ``.claude`` directory define."""
    found: list[Definition] = []
    for kind in LOADER_KINDS:
        location = claude / kind
        try:
            info = location.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            found.append(Definition(kind, ANY, str(location), "", user))
            continue
        if not stat.S_ISDIR(info.st_mode):
            found.append(Definition(kind, ANY, str(location), "", user))
            continue
        if kind == "skills":
            found.extend(_skills(location, user))
            continue
        files, broken = _markdown_files(location)
        found.extend(Definition(kind, ANY, str(path), "", user) for path in broken)
        for path in files:
            try:
                data = read_regular_file(path, MAX_DEFINITION_BYTES, "the definition")
            except (OSError, ValueError):
                found.append(Definition(kind, path.stem, str(path), "", user))
                continue
            name = path.stem if kind == "commands" else front_matter_name(data) or path.stem
            found.append(Definition(kind, name, str(path), sha256_hex(data), user))
    return found


def _skills(location: Path, user: bool) -> list[Definition]:
    found: list[Definition] = []
    try:
        with os.scandir(location) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
    except OSError:
        return [Definition("skills", ANY, str(location), "", user)]
    for entry in entries:
        path = Path(entry.path)
        if entry.is_symlink():
            # A loader may follow it to a skill of any name (R2 section 8.1: hidden copies).
            found.append(Definition("skills", ANY, str(path), "", user))
        elif entry.is_dir(follow_symlinks=False):
            skill = path / SKILL_FILE
            digest = file_sha256(skill) or ""
            found.append(Definition("skills", entry.name, str(skill), digest, user))
            names = _skill_names(path)
            if names is None:
                found.append(Definition("skills", ANY, str(skill), digest, user))
            else:
                found.extend(
                    Definition("skills", name, str(skill), digest, user)
                    for name in sorted(names - {entry.name})
                )
    return found


def _skill_names(directory: Path) -> frozenset[str] | None:
    """Every ``name:`` in the front matter of the skill file in *directory* (none without
    one); ``None`` when a loader could read a name this scan cannot: the file is a symbolic
    link, not a regular file, larger than :data:`MAX_DEFINITION_BYTES` or unreadable, its
    front matter is not read with certainty, or there is no ``SKILL.md`` but a file of that
    name in another case."""
    path = directory / SKILL_FILE
    try:
        data = read_regular_file(path, MAX_DEFINITION_BYTES, "the skill file")
    except FileNotFoundError:
        try:
            with os.scandir(directory) as listing:
                variant = any(item.name.lower() == SKILL_FILE.lower() for item in listing)
        except OSError:
            return None
        return None if variant else frozenset()
    except (OSError, ValueError):
        return None
    return front_matter_names(data.decode("utf-8", errors="replace"))


def front_matter_name(data: bytes) -> str | None:
    """The top-level ``name:`` of a definition's front matter, or ``None`` without one;
    :data:`ANY` when a loader could read a name this parse cannot (a front matter not read
    with certainty, or more than one top-level ``name:``)."""
    found = read_front_matter_names(data.decode("utf-8", errors="replace"))
    if found is None:
        return None
    if not found.certain or len(found.top) > 1:
        return ANY
    return found.top[0] if found.top else None


# --- the comparison ----------------------------------------------------------------------------


def signed_names(context: DecisionContext) -> set[tuple[str, str]]:
    """The loader names your context lists: its agents, its output style, and each skill by
    the name its revision gives, bare and namespaced by the plugin ``orbital`` (R2)."""
    names = {("agents", agent.name) for agent in context.agents}
    for skill in context.skills:
        name = revision_skill(skill.revision)
        if name is not None:
            names |= {("skills", name), ("skills", f"{PLUGIN_NAME}:{name}")}
    names.add(("output-styles", context.output_style))
    return names


def shadowed(derivation: Derivation, context: DecisionContext) -> list[str]:
    """Project loader locations defining a name your context lists (``context_shadowed``)."""
    listed = signed_names(context)
    kinds = {kind for kind, _ in listed}
    found = []
    for item in derivation.definitions:
        if item.user:
            continue
        kind_matches = item.kind == ANY or item.kind in kinds
        if kind_matches and (item.name == ANY or (item.kind, item.name) in listed):
            found.append(f"{item.path} defines {_what(item.kind)} {item.name!r}")
    return found


def unsigned(derivation: Derivation, context: DecisionContext) -> list[str]:
    """What would load though it is not signed as it is now (``context_changed``): a user
    instruction source, anything the run user's loader locations define, or a source that
    cannot be listed."""
    pieces = {(piece.path, piece.sha256) for piece in context.instructions}
    agents = {(agent.name, agent.sha256) for agent in context.agents}
    found = list(derivation.problems)
    for piece in derivation.pieces:
        if piece.source not in EXCLUDED_SOURCES and (piece.path, piece.sha256) not in pieces:
            found.append(f"{piece.path} would load and is not signed as it is")
    for item in derivation.definitions:
        if not item.user:
            continue
        if item.kind == "agents" and (item.name, item.sha256) in agents:
            continue
        found.append(f"{item.path} would load {_what(item.kind)} {item.name!r}, not signed")
    return found


def changed_files(derivation: Derivation) -> list[str]:
    """Files of the derivation whose digest is no longer the derived one (step 2)."""
    found = []
    for piece in derivation.pieces:
        current = read_piece(Path(piece.path), piece.source)
        if current is None or current.sha256 != piece.sha256:
            found.append(piece.path)
    for item in derivation.definitions:
        if item.sha256 and file_sha256(Path(item.path)) != item.sha256:
            found.append(item.path)
    return found


def loaded_problems(loaded: Iterable[Mapping[str, Any]], context: DecisionContext) -> list[str]:
    """``InstructionsLoaded`` records whose file is not a signed piece as it was when the
    session loaded it."""
    pieces = {(normal_path(piece.path), piece.sha256) for piece in context.instructions}
    found = []
    for record in loaded:
        path = record.get("path")
        digest = record.get("sha256")
        if not isinstance(path, str):
            found.append("the session reports a loaded instruction file it does not name")
        elif not isinstance(digest, str):
            found.append(f"the session loaded {path}, which cannot be read")
        elif (normal_path(path), digest) not in pieces:
            found.append(f"the session loaded {path}, which is not signed as it is")
    return found


def init_problems(
    init: Mapping[str, Any] | None,
    derivation: Derivation,
    context: DecisionContext,
    plugin_dir: str | None = None,
) -> list[str]:
    """What ``init`` reports beyond the signed context (*init*: its lists of names, as the
    admission tracker keeps them); *plugin_dir* is the worker plugin the run carries (R2)."""
    if init is None:
        return []
    found = []
    tools = _names(init.get("tools"))
    builtin = [name for name in tools if not name.startswith(MCP_TOOL_PREFIX)]
    if tools_digest(builtin) != context.builtin_tools_sha256:
        found.append("init reports built-in tools other than the signed set")
    servers = {server.name for server in context.mcp_servers}
    for name in tools:
        if name.startswith(MCP_TOOL_PREFIX):
            server = name[len(MCP_TOOL_PREFIX) :].split("__", 1)[0]
            if server not in servers:
                found.append(f"init reports the tool {name!r} of an MCP server not signed")
    found.extend(
        f"init reports the MCP server {name!r}, not signed"
        for name in _names(init.get("mcp_servers"))
        if name not in servers
    )
    found.extend(plugin_problems(init, plugin_dir))
    defined = {(item.kind, item.name) for item in derivation.definitions}
    listed = signed_names(context)
    for key, kind in (("agents", "agents"), ("skills", "skills"), ("slash_commands", "commands")):
        for name in _names(init.get(key)):
            if (kind, name) in defined and (kind, name) not in listed:
                found.append(f"init reports the {_what(kind)} {name!r} a scanned location defines")
    style = init.get("output_style")
    if isinstance(style, str) and style != context.output_style:
        found.append(f"init reports the output style {style!r}, not {context.output_style!r}")
    return found


def plugin_problems(init: Mapping[str, Any] | None, plugin_dir: str | None) -> list[str]:
    """What ``init`` reports of plugins and of the worker skill against the worker plugin the
    run carries (*plugin_dir*, ``None`` for none; R2 section 8.1): the plugin ``orbital`` only
    from that directory, no other plugin, and the worker skill neither from another path nor
    without the plugin. A plugin ``init`` reports without a path is taken as the run's own; the
    label *selected* checks the directory the CLI read the skill from."""
    if init is None:
        return []
    root = None if plugin_dir is None else os.path.normpath(plugin_dir)
    paths = init.get("paths")
    paths = paths if isinstance(paths, Mapping) else {}
    found = [
        f"init reports the plugin {name!r}, not signed"
        for name in _names(init.get("plugins"))
        if name != PLUGIN_NAME or root is None
    ]
    if root is not None:
        found.extend(
            f"init reports the plugin {name!r} from {path}, not the engagement's plugin directory"
            for name, path in _pairs(paths.get("plugins"))
            if name == PLUGIN_NAME and os.path.normpath(path) != root
        )
    found.extend(
        f"init reports the skill {name!r} from {path}, outside the engagement's plugin directory"
        for name, path in _pairs(paths.get("skills"))
        if name in WORKER_NAMES and (root is None or not _within(path, root))
    )
    if root is None:
        found.extend(
            f"init reports the skill {name!r}, and the run carries no worker plugin"
            for name in _names(init.get("skills"))
            if name in WORKER_NAMES
        )
    return found


def tools_digest(names: Iterable[str]) -> str:
    """The digest of a built-in tool set: SHA-256 of the canonical JSON of its sorted names
    (``context.tools.builtin_sha256``, as a qualification record states it)."""
    return sha256_hex(canonical_json({"tools": sorted(set(names))}))


def system_prompt(context: DecisionContext) -> str | None:
    """The signed pieces an activation receives through ``--append-system-prompt``: each
    piece of an excluded source you signed, its exact text headed by its path; ``None`` when
    there is none. Raises ``ValueError`` when no launch argument can carry them."""
    parts = [
        f"Contents of {piece.path} ({piece.source} instructions, signed by you):\n\n{piece.text}"
        for piece in context.instructions
        if piece.source in EXCLUDED_SOURCES
    ]
    if not parts:
        return None
    text = "\n\n".join(parts)
    if "\x00" in text:
        raise ValueError("a signed instruction piece holds a NUL byte")
    if len(text.encode("utf-8")) > MAX_SYSTEM_PROMPT_BYTES:
        raise ValueError(
            f"the signed instruction pieces exceed {MAX_SYSTEM_PROMPT_BYTES} bytes, more "
            "than one launch argument carries"
        )
    return text


# --- the worker skill's evidence (R2 section 8.1) ---------------------------------------------


@dataclass(frozen=True, slots=True)
class SkillExpansion:
    """A skill's text as the CLI recorded it expanded: the directory it names, the text after
    that line, and the ids of the ``Skill`` tool calls the transcript recorded before it."""

    directory: str
    body: str
    after_calls: frozenset[str]


def skill_expansions(path: Path, offset: int) -> tuple[list[SkillExpansion], str | None]:
    """The skill expansions a transcript records from byte *offset* on (the run's own
    entries): each ``user`` entry the CLI marks ``isMeta`` whose text begins ``Base directory
    for this skill: <dir>``, with the ``Skill`` tool calls of the assistant entries before it.
    Text the model wrote (an assistant entry), a prompt and a tool's output never count: only
    the CLI writes meta entries. The form is K1's assumption until F-1 or T-0 runs. Returns
    them and why the transcript could not be read (``None`` when it was)."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return [], "the transcript does not exist"
    except OSError as exc:
        return [], f"the transcript cannot be read ({exc.strerror})"
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            return [], "the transcript is not a regular file"
        if offset > info.st_size:
            return [], "the transcript is shorter than when the run was launched"
        os.lseek(descriptor, max(offset, 0), os.SEEK_SET)
        chunks: list[bytes] = []
        remaining = MAX_TRANSCRIPT_SCAN
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 1024 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError as exc:
        return [], f"the transcript cannot be read ({exc.strerror})"
    finally:
        os.close(descriptor)
    found: list[SkillExpansion] = []
    calls: set[str] = set()
    for line in b"".join(chunks).split(b"\n"):
        try:
            entry = json.loads(line)
        except (UnicodeDecodeError, ValueError):
            continue
        if not isinstance(entry, Mapping):
            continue
        if entry.get("type") == "assistant":
            calls.update(_skill_calls(entry))
            continue
        if entry.get("type") != "user" or entry.get("isMeta") is not True:
            continue
        for text in _entry_texts(entry):
            first, _, rest = text.lstrip().partition("\n")
            if first.startswith(EXPANSION_PREFIX):
                directory = first[len(EXPANSION_PREFIX) :].strip()
                found.append(SkillExpansion(directory, rest, frozenset(calls)))
    return found, None


def skill_labels(
    plugin_dir: str,
    skill_text: str,
    expansions: Iterable[SkillExpansion],
    calls: Iterable[Mapping[str, Any]],
) -> dict[str, str]:
    """The labels *selected* and *invoked* of a run that carried the worker plugin at
    *plugin_dir*, whose ``SKILL.md`` read *skill_text* when the launcher checked it.

    *selected* is ``verified`` when the CLI recorded the worker skill expanded at an
    invocation: an expansion after a ``Skill`` call the gate let run naming
    ``orbital:orbital-worker`` (by its ``tool_use_id``), naming the plugin's skill directory,
    its text that ``SKILL.md`` without its front matter (surrounding whitespace aside).
    ``failed`` when any expansion of the worker skill the CLI recorded names another directory
    or holds another text; ``unverified`` otherwise, a name ``init`` lists proving nothing
    about bytes. *invoked* is *selected*'s ``verified`` or ``failed`` when the gate let such a
    call run, its expanded text checked one way or the other; ``not_observed`` without one, or
    with no expanded text to check it by (section 6.1 gives *invoked* no ``unverified``).
    """
    expected_dir = os.path.normpath(str(Path(plugin_dir) / "skills" / WORKER_SKILL))
    expected = strip_front_matter(skill_text).strip()
    allowed = [
        call
        for call in calls
        if call.get("skill") == WORKER_SKILL_NAMESPACED and call.get("allowed") is True
    ]
    allowed_ids = {
        call["tool_use_id"] for call in allowed if isinstance(call.get("tool_use_id"), str)
    }
    matched = failed = False
    for expansion in expansions:
        if not _names_worker(expansion.directory, expansion.body):
            continue
        if (
            os.path.normpath(expansion.directory) == expected_dir
            and expansion.body.strip() == expected
        ):
            matched = matched or bool(allowed_ids & expansion.after_calls)
        else:
            failed = True
    selected = FAILED if failed else VERIFIED if matched else UNVERIFIED
    invoked = selected if allowed and selected != UNVERIFIED else NOT_OBSERVED
    return {"selected": selected, "invoked": invoked}


def _names_worker(directory: str, body: str) -> bool:
    """Whether an expansion is of the worker skill: its directory is named ``orbital-worker``,
    or its text carries an ``orbital-worker`` identity line."""
    if Path(os.path.normpath(directory)).name == WORKER_SKILL:
        return True
    identity = parse_identity(body)
    return identity is not None and revision_skill(identity[0]) == WORKER_SKILL


def _skill_calls(entry: Mapping[str, Any]) -> list[str]:
    """The ids of the ``Skill`` tool calls one assistant entry makes."""
    message = entry.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if not isinstance(content, list):
        return []
    return [
        block["id"]
        for block in content
        if isinstance(block, Mapping)
        and block.get("type") == "tool_use"
        and block.get("name") == SKILL_TOOL
        and isinstance(block.get("id"), str)
    ]


def _entry_texts(entry: object) -> list[str]:
    """The texts of one transcript entry's message: its content as a string, or its text
    blocks."""
    message = entry.get("message") if isinstance(entry, Mapping) else None
    content = message.get("content") if isinstance(message, Mapping) else None
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [
        block["text"]
        for block in content
        if isinstance(block, Mapping)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]


def _pairs(value: object) -> list[tuple[str, str]]:
    """``[name, path]`` pairs as the admission tracker keeps them."""
    if not isinstance(value, list):
        return []
    return [
        (item[0], item[1])
        for item in value
        if isinstance(item, list)
        and len(item) == 2
        and isinstance(item[0], str)
        and isinstance(item[1], str)
    ]


def _within(path: str, root: str) -> bool:
    """Whether the absolute *path* lies in the directory *root* once normalized."""
    if not path.startswith("/"):
        return False
    normal = os.path.normpath(path)
    return normal == root or normal.startswith(root + "/")


def _names(value: object) -> list[str]:
    """A list of names from ``init``: strings as they are, objects by their ``name``."""
    if not isinstance(value, list):
        return []
    names = []
    for item in value:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, Mapping) and isinstance(item.get("name"), str):
            names.append(item["name"])
    return names


def _what(kind: str) -> str:
    return KIND_NAMES.get(kind, kind)
