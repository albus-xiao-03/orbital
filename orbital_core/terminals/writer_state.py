"""A terminal's writer: who may type into it now (plan R3 6.6).

Each PTY's input arbiter keeps one ``WriterState``: the owner of the writer role (``codex``,
``human`` or ``none``), a generation that grows by one at every change, the owner's label as
shown, and since when the owner holds the role. A command touching the terminal carries the
generation its sender saw in its fence, so bytes meant for an earlier writer are refused.

A new terminal's writer is Codex at generation 0: Codex holds the role until you take
control. Take Control makes you the writer, Hand back makes Codex the writer again and Release
leaves nobody; each change adds one to the generation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Final, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    format_time,
    read_enum,
    read_int,
    read_str,
    read_time,
    require_exact_keys,
    require_object,
)


class WriterOwner(StrEnum):
    """Who holds a terminal's writer role (plan R3 6.6).

    * ``codex``: Codex, through the launcher's delivery; you watch.
    * ``human``: you, after Take Control; input from Codex is refused.
    * ``none``: nobody, after a Release.
    """

    CODEX = "codex"
    HUMAN = "human"
    NONE = "none"


LABELS: Final[dict[WriterOwner, str]] = {
    WriterOwner.CODEX: "Codex",
    WriterOwner.HUMAN: "you",
    WriterOwner.NONE: "nobody",
}
"""Each owner's label as shown, unless a change names another one."""


@dataclass(frozen=True, slots=True)
class WriterState:
    """A terminal's writer record, the input arbiter's (plan R3 6.6).

    ``generation`` grows by one at every change, so a fence that carries an earlier one is
    stale; ``label`` names the owner as shown, never the terminal; ``since`` is when the owner
    took the role.
    """

    owner: WriterOwner
    generation: int
    label: str
    since: datetime

    KEYS: ClassVar[frozenset[str]] = frozenset({"owner", "generation", "label", "since"})

    def __post_init__(self) -> None:
        if not isinstance(self.owner, WriterOwner):
            raise ValueError("writer.owner must be a WriterOwner")
        check_non_negative_int(self.generation, "writer.generation")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("writer.label must be a non-blank string")
        check_time(self.since, "writer.since")

    @classmethod
    def initial(cls, at: datetime) -> Self:
        """A new terminal's writer: Codex, at generation 0."""
        return cls(WriterOwner.CODEX, 0, LABELS[WriterOwner.CODEX], at)

    def changed(self, owner: WriterOwner, at: datetime, *, label: str | None = None) -> Self:
        """The writer after a change to *owner* at *at*. The generation grows by one even
        when the owner stays, so every fence taken before the change is stale."""
        return replace(
            self,
            owner=owner,
            generation=self.generation + 1,
            label=LABELS[owner] if label is None else label,
            since=at,
        )

    def holds(self, owner: WriterOwner, generation: int) -> bool:
        """``True`` if *owner* holds the role at *generation*."""
        return self.owner is owner and self.generation == generation

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "owner": self.owner.value,
            "generation": self.generation,
            "label": self.label,
            "since": format_time(self.since),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "writer"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            owner=read_enum(document, "owner", WriterOwner, what),
            generation=read_int(document, "generation", what),
            label=read_str(document, "label", what),
            since=read_time(document, "since", what),
        )
