"""``GET /m1/terminals/<id>/output``: a terminal's bytes from an offset (plan R3 6.1, 9.1,
9.2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_uuid,
    read_bool,
    read_enum,
    read_int,
    read_optional_object,
    read_optional_str,
    read_uuid,
    require_keys,
    require_object,
)
from orbital_core.bridges.utils import decode_base64, encode_base64
from orbital_core.host.messages.screen_state import ScreenState
from orbital_core.host.messages.terminal_state import TerminalStatus


@dataclass(frozen=True, slots=True)
class TerminalChunk:
    """The bytes from ``offset`` to ``next_offset``, and where the stream stands.

    Offsets count from the PTY's first byte and never restart. When the offset asked for has
    expired, ``gap`` is true and ``screen`` holds a screen snapshot: ``data`` then starts at
    the snapshot's offset, so the snapshot and the bytes together reproduce the terminal
    (plan R3 6.1). ``ended`` says the program's output has ended; nothing follows
    ``next_offset``. ``status`` and ``reason`` are the terminal's, as in its state.
    """

    terminal_id: str
    data: bytes
    offset: int
    next_offset: int
    earliest_offset: int
    gap: bool
    ended: bool
    status: TerminalStatus
    reason: str | None
    screen: ScreenState | None

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "terminal_id",
        "data",
        "offset",
        "next_offset",
        "earliest_offset",
        "gap",
        "ended",
        "status",
        "reason",
        "screen",
    )

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "chunk.terminal_id")
        if not isinstance(self.data, bytes):
            raise ValueError("chunk.data must be bytes")
        for name in ("offset", "next_offset", "earliest_offset"):
            check_non_negative_int(getattr(self, name), f"chunk.{name}")
        if self.next_offset != self.offset + len(self.data):
            raise ValueError("chunk.next_offset must follow the chunk's last byte")
        if self.earliest_offset > self.offset:
            raise ValueError("chunk.offset must not be before earliest_offset")
        for name in ("gap", "ended"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"chunk.{name} must be a boolean")
        if not isinstance(self.status, TerminalStatus):
            raise ValueError("chunk.status must be a TerminalStatus")
        if self.reason is not None and not isinstance(self.reason, str):
            raise ValueError("chunk.reason must be a string or None")
        if self.screen is not None and not isinstance(self.screen, ScreenState):
            raise ValueError("chunk.screen must be a ScreenState or None")
        if self.gap != (self.screen is not None):
            raise ValueError("chunk.screen is sent exactly with a gap")
        if self.screen is not None:
            if self.screen.terminal_id != self.terminal_id:
                raise ValueError("chunk.screen must be this terminal's")
            if self.screen.offset != self.offset:
                raise ValueError("after a gap, chunk.data starts at the screen's offset")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the bytes in standard base64."""
        return {
            "terminal_id": self.terminal_id,
            "data": encode_base64(self.data),
            "offset": self.offset,
            "next_offset": self.next_offset,
            "earliest_offset": self.earliest_offset,
            "gap": self.gap,
            "ended": self.ended,
            "status": self.status.value,
            "reason": self.reason,
            "screen": None if self.screen is None else self.screen.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "chunk"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        screen = read_optional_object(document, "screen", what)
        return cls(
            terminal_id=read_uuid(document, "terminal_id", what),
            data=decode_base64(document["data"], "chunk.data"),
            offset=read_int(document, "offset", what),
            next_offset=read_int(document, "next_offset", what),
            earliest_offset=read_int(document, "earliest_offset", what),
            gap=read_bool(document, "gap", what),
            ended=read_bool(document, "ended", what),
            status=read_enum(document, "status", TerminalStatus, what),
            reason=read_optional_str(document, "reason", what),
            screen=None if screen is None else ScreenState.from_dict(screen),
        )
