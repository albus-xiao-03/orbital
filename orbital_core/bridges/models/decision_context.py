"""The effective context a new or returning session loads, as you sign it (R1a section 6.4, D20)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    canonical_json,
    is_sha256,
    read_int,
    read_list,
    read_object,
    read_sha256,
    read_str,
    read_text,
    require_object,
    sha256_hex,
    text_sha256,
)

CONTEXT_VERSION = 1
HISTORY_VERSION = 1
MANAGED_HOOKS = "orbital-hooks/1"


class DecisionUnsupportedError(ValueError):
    """A must-understand violation: an unknown field, or a document, ``context`` or
    ``history`` version this release does not implement (``decision_unsupported``).

    Any other malformation is a plain ``ValueError`` (``decision_invalid``).
    """


def must_understand(document: Mapping[str, Any], keys: frozenset[str], what: str) -> None:
    """Refuse unknown keys as :class:`DecisionUnsupportedError` and missing keys as ``ValueError``.

    Every field of a decision document is security-relevant (section 6.4), so a field this
    release does not implement is refused before any action, never ignored.
    """
    unknown = sorted(set(document) - keys)
    if unknown:
        raise DecisionUnsupportedError(
            f"{what} has field(s) this release does not implement: {unknown}"
        )
    missing = sorted(keys - set(document))
    if missing:
        raise ValueError(f"{what} is missing {', '.join(missing)}")


def require_version(document: Mapping[str, Any], expected: int, what: str) -> None:
    """Refuse a missing, malformed or unimplemented ``version`` before reading anything else."""
    if "version" not in document:
        raise ValueError(f"{what} has no version")
    version = read_int(document, "version", what)
    if version != expected:
        raise DecisionUnsupportedError(
            f"{what} version {version} is not implemented (this release implements {expected})"
        )


class HistoryKind(StrEnum):
    """``preserved``: the launcher's own digest chain over every turn ORBITAL ran.
    ``pinned_at_enrollment``: the digest of a transcript ORBITAL did not produce, pinned when
    you enrolled it; what it holds before enrollment is only as trustworthy as its source."""

    PRESERVED = "preserved"
    PINNED_AT_ENROLLMENT = "pinned_at_enrollment"


@dataclass(frozen=True, slots=True)
class HistoryHead:
    """The trusted head of a switch's, return's or adoption's history (version 1).

    ``through`` names the last transcript entry the digest covers.
    """

    kind: HistoryKind
    sha256: str
    through: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"version", "kind", "sha256", "through"})

    def __post_init__(self) -> None:
        if not isinstance(self.kind, HistoryKind):
            raise ValueError("history.kind must be a HistoryKind")
        if not is_sha256(self.sha256):
            raise ValueError("history.sha256 must be a SHA-256 digest")
        if not isinstance(self.through, str) or not self.through.strip():
            raise ValueError("history.through must be a non-blank string")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "version": HISTORY_VERSION,
            "kind": self.kind.value,
            "sha256": self.sha256,
            "through": self.through,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "context.history"
        document = require_object(value, what)
        require_version(document, HISTORY_VERSION, what)
        must_understand(document, cls.KEYS, what)
        kind = read_str(document, "kind", what)
        try:
            parsed = HistoryKind(kind)
        except ValueError:
            raise DecisionUnsupportedError(f"{what}.kind {kind!r} is not implemented") from None
        return cls(
            parsed, read_sha256(document, "sha256", what), read_text(document, "through", what)
        )


@dataclass(frozen=True, slots=True)
class InstructionPiece:
    """One instruction source the session loads, with its full text, so you sign what you read."""

    source: str
    path: str
    sha256: str
    text: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"source", "path", "sha256", "text"})

    def __post_init__(self) -> None:
        for name in ("source", "path"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"instruction.{name} must be a non-blank string")
        if not isinstance(self.text, str) or text_sha256(self.text) != self.sha256:
            raise ValueError(f"instruction {self.path!r}: sha256 is not the digest of its text")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"source": self.source, "path": self.path, "sha256": self.sha256, "text": self.text}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "context.instructions[]"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_str(document, "source", what),
            read_str(document, "path", what),
            read_sha256(document, "sha256", what),
            read_str(document, "text", what),
        )


@dataclass(frozen=True, slots=True)
class SkillFile:
    """A file a registered skill ships or references (R2), by digest and size."""

    path: str
    sha256: str
    bytes: int

    KEYS: ClassVar[frozenset[str]] = frozenset({"path", "sha256", "bytes"})

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.strip():
            raise ValueError("skill file path must be a non-blank string")
        if not is_sha256(self.sha256):
            raise ValueError("skill file sha256 must be a SHA-256 digest")
        size = self.bytes
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("skill file bytes must be an integer of at least 0")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"path": self.path, "sha256": self.sha256, "bytes": self.bytes}

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "context.skills[].files[]"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_str(document, "path", what),
            read_sha256(document, "sha256", what),
            read_int(document, "bytes", what),
        )


@dataclass(frozen=True, slots=True)
class SkillEntry:
    """A registered skill (R2): its install id, revision and every file."""

    install_id: str
    revision: str
    files: tuple[SkillFile, ...]

    KEYS: ClassVar[frozenset[str]] = frozenset({"install_id", "revision", "files"})

    def __post_init__(self) -> None:
        for name in ("install_id", "revision"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"skill.{name} must be a non-blank string")
        if not isinstance(self.files, tuple) or not all(
            isinstance(item, SkillFile) for item in self.files
        ):
            raise ValueError("skill.files must be a tuple of SkillFile")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "install_id": self.install_id,
            "revision": self.revision,
            "files": [item.to_dict() for item in self.files],
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules."""
        what = "context.skills[]"
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_str(document, "install_id", what),
            read_str(document, "revision", what),
            tuple(SkillFile.from_dict(item) for item in read_list(document, "files", what)),
        )


@dataclass(frozen=True, slots=True)
class NamedDigest:
    """An element named and pinned by digest: an enrolled MCP server's configuration."""

    name: str
    sha256: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"name", "sha256"})

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("name must be a non-blank string")
        if not is_sha256(self.sha256):
            raise ValueError(f"{self.name!r}: sha256 must be a SHA-256 digest")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"name": self.name, "sha256": self.sha256}

    @classmethod
    def from_dict(cls, value: object, what: str) -> Self:
        """Parse with the must-understand rules."""
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(read_str(document, "name", what), read_sha256(document, "sha256", what))


@dataclass(frozen=True, slots=True)
class NamedText:
    """An element rendered in full: a subagent definition, or context a hook adds."""

    name: str
    sha256: str
    text: str

    KEYS: ClassVar[frozenset[str]] = frozenset({"name", "sha256", "text"})

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("name must be a non-blank string")
        if not isinstance(self.text, str) or text_sha256(self.text) != self.sha256:
            raise ValueError(f"{self.name!r}: sha256 is not the digest of its text")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {"name": self.name, "sha256": self.sha256, "text": self.text}

    @classmethod
    def from_dict(cls, value: object, what: str) -> Self:
        """Parse with the must-understand rules."""
        document = require_object(value, what)
        must_understand(document, cls.KEYS, what)
        return cls(
            read_str(document, "name", what),
            read_sha256(document, "sha256", what),
            read_str(document, "text", what),
        )


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """``context`` version 1: everything the session loads beyond the brief and Claude Code's
    own system prompt for the pinned version.

    The launcher compares its own derivation (and ``init`` where it arrives before the gate)
    with this before it releases the first prompt (D28). By default R1a authorizes nothing
    beyond the brief: no instructions, skills, MCP servers, agents or added context.
    """

    claude_code: str
    builtin_tools_sha256: str
    instructions: tuple[InstructionPiece, ...] = ()
    skills: tuple[SkillEntry, ...] = ()
    mcp_servers: tuple[NamedDigest, ...] = ()
    agents: tuple[NamedText, ...] = ()
    output_style: str = "default"
    managed_hooks: str = MANAGED_HOOKS
    added_context: tuple[NamedText, ...] = ()
    history: HistoryHead | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "version",
            "claude_code",
            "instructions",
            "skills",
            "tools",
            "agents",
            "output_style",
            "hooks",
            "history",
        }
    )
    TOOLS_KEYS: ClassVar[frozenset[str]] = frozenset({"builtin_sha256", "mcp_servers"})
    HOOKS_KEYS: ClassVar[frozenset[str]] = frozenset({"managed", "added_context"})

    def __post_init__(self) -> None:
        if not isinstance(self.claude_code, str) or not self.claude_code.strip():
            raise ValueError("context.claude_code must name the pinned Claude Code version")
        if not is_sha256(self.builtin_tools_sha256):
            raise ValueError("context.tools.builtin_sha256 must be a SHA-256 digest")
        for name, kind in (
            ("instructions", InstructionPiece),
            ("skills", SkillEntry),
            ("mcp_servers", NamedDigest),
            ("agents", NamedText),
            ("added_context", NamedText),
        ):
            values = getattr(self, name)
            if not isinstance(values, tuple) or not all(isinstance(item, kind) for item in values):
                raise ValueError(f"context.{name} must be a tuple of {kind.__name__}")
        for name in ("output_style", "managed_hooks"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"context.{name} must be a non-blank string")
        if self.history is not None and not isinstance(self.history, HistoryHead):
            raise ValueError("context.history must be a HistoryHead or None")

    def to_dict(self) -> dict[str, Any]:
        """Wire form, as it appears in the decision document."""
        return {
            "version": CONTEXT_VERSION,
            "claude_code": self.claude_code,
            "instructions": [item.to_dict() for item in self.instructions],
            "skills": [item.to_dict() for item in self.skills],
            "tools": {
                "builtin_sha256": self.builtin_tools_sha256,
                "mcp_servers": [item.to_dict() for item in self.mcp_servers],
            },
            "agents": [item.to_dict() for item in self.agents],
            "output_style": self.output_style,
            "hooks": {
                "managed": self.managed_hooks,
                "added_context": [item.to_dict() for item in self.added_context],
            },
            "history": None if self.history is None else self.history.to_dict(),
        }

    def digest(self) -> str:
        """SHA-256 of the canonical form: the context digest admission records bind."""
        return sha256_hex(canonical_json(self.to_dict()))

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse with the must-understand rules: the version first, then every field."""
        what = "context"
        document = require_object(value, what)
        require_version(document, CONTEXT_VERSION, what)
        must_understand(document, cls.KEYS, what)
        tools = read_object(document, "tools", what)
        must_understand(tools, cls.TOOLS_KEYS, "context.tools")
        hooks = read_object(document, "hooks", what)
        must_understand(hooks, cls.HOOKS_KEYS, "context.hooks")
        history = document["history"]
        return cls(
            claude_code=read_str(document, "claude_code", what),
            builtin_tools_sha256=read_sha256(tools, "builtin_sha256", "context.tools"),
            instructions=tuple(
                InstructionPiece.from_dict(item)
                for item in read_list(document, "instructions", what)
            ),
            skills=tuple(
                SkillEntry.from_dict(item) for item in read_list(document, "skills", what)
            ),
            mcp_servers=tuple(
                NamedDigest.from_dict(item, "context.tools.mcp_servers[]")
                for item in read_list(tools, "mcp_servers", "context.tools")
            ),
            agents=tuple(
                NamedText.from_dict(item, "context.agents[]")
                for item in read_list(document, "agents", what)
            ),
            output_style=read_str(document, "output_style", what),
            managed_hooks=read_str(hooks, "managed", "context.hooks"),
            added_context=tuple(
                NamedText.from_dict(item, "context.hooks.added_context[]")
                for item in read_list(hooks, "added_context", "context.hooks")
            ),
            history=None if history is None else HistoryHead.from_dict(history),
        )
