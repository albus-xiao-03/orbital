"""``GET /m1/terminals/<id>/screen``: a terminal's screen snapshot and the offset it
reproduces (plan R3 6.1, 9.2, D10)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    read_int,
    read_time,
    read_uuid,
    require_keys,
    require_object,
)
from orbital_core.bridges.utils import decode_base64, encode_base64
from orbital_core.terminals.utils import check_window_size


@dataclass(frozen=True, slots=True)
class ScreenState:
    """A terminal's screen as one escape sequence, and where in its output it stands.

    ``data`` reproduces, from a reset terminal of ``rows`` by ``cols``, the scrollback, the
    visible screen, the alternate screen's state, the cursor and the modes as they were after
    the byte before ``offset``; the bytes from ``offset`` on continue it.
    """

    terminal_id: str
    offset: int
    data: bytes
    rows: int
    cols: int
    taken_at: datetime

    REQUIRED: ClassVar[tuple[str, ...]] = (
        "terminal_id",
        "offset",
        "data",
        "rows",
        "cols",
        "taken_at",
    )

    def __post_init__(self) -> None:
        check_uuid(self.terminal_id, "screen.terminal_id")
        check_non_negative_int(self.offset, "screen.offset")
        if not isinstance(self.data, bytes):
            raise ValueError("screen.data must be bytes")
        for name in ("rows", "cols"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"screen.{name} must be an integer")
        check_window_size(self.rows, self.cols)
        check_time(self.taken_at, "screen.taken_at")

    def to_dict(self) -> dict[str, Any]:
        """Wire form: the escape sequence in standard base64."""
        return {
            "terminal_id": self.terminal_id,
            "offset": self.offset,
            "data": encode_base64(self.data),
            "rows": self.rows,
            "cols": self.cols,
            "taken_at": format_time(self.taken_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Parse the wire form: required keys strict, unknown keys ignored (R1a D14)."""
        what = "screen"
        document = require_object(value, what)
        require_keys(document, cls.REQUIRED, what)
        return cls(
            terminal_id=read_uuid(document, "terminal_id", what),
            offset=read_int(document, "offset", what),
            data=decode_base64(document["data"], "screen.data"),
            rows=read_int(document, "rows", what),
            cols=read_int(document, "cols", what),
            taken_at=read_time(document, "taken_at", what),
        )
