"""A terminal's screen, from the bytes its program writes (plan R3 6.1, D10).

``ScreenModel`` reads a program's output the way a VT500-style terminal does and keeps what a
viewer sees: both screens' cells and attributes, the main screen's scrollback, the cursor, the
modes, the scroll region, the tab stops and the character sets. A terminal's owner feeds it
each chunk as it appends the chunk to the ``OutputRing``, under the ring's lock, so the model
has always consumed exactly up to a ring offset; ``screen_snapshot`` turns it into bytes that
rebuild the same screen in a fresh terminal.

- **Parsing.** A state machine (ground, escape, control sequence, and the OSC, DCS, SOS, PM and
  APC strings, consumed and ignored) runs over text decoded incrementally from UTF-8, invalid
  bytes replaced. Runs of printable characters, and sequences that arrive whole in one chunk,
  are taken in bulk; the outcome never depends on how the output was chunked. Sequences the
  model does not keep are consumed and counted, never echoed.
- **Cells.** SGR attributes, and colours (16, 256 and truecolour) for the foreground, the
  background and the underline. A character of East Asian width W or F takes two cells;
  combining marks join the previous cell, at most four per cell.
- **Bounded memory.** A window is at most 1,000 rows, 1,000 columns and 250,000 cells
  (``window_fits``); a larger size is refused, so no stream and no resize grows the model past
  that. The scrollback keeps at most 10,000 rows or 16 MiB, each row as the bytes the snapshot
  writes for it.
- **Answers.** The model answers the queries a program waits on: the status and cursor position
  reports (DSR 5 and 6, DECXCPR) and the primary and secondary device attributes. It queues
  each reply, at most 64, for the owner to write; every other query gets none.
- **No reflow.** A resize cuts or pads rows, the scrollback's too. Rows a shorter window cannot
  show go, those below the cursor first and then those at the top, which go to the
  scrollback; a taller window takes them back.

Where terminals differ, the model follows SwiftTerm, the terminal the app shows and restores a
screen in. It departs from it only where programs do not rely on the difference: it does not
reflow; it keeps one set of tab stops for both screens, back to the defaults when the width
changes; the alternate screen starts cleared, with the whole screen as its region, on every
entry; a cursor restore with nothing saved turns autowrap on; and the saved cursor holds the
character set designations rather than only the active set. Not thread-safe: the owner feeds
the model and takes snapshots under the output ring's lock.
"""

from __future__ import annotations

import codecs
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import groupby
from typing import Final, NamedTuple

MAX_ROWS: Final = 1_000
MAX_COLUMNS: Final = 1_000
MAX_CELLS: Final = 250_000
"""A window's bounds. ``terminals.utils`` accepts up to 10,000 rows or columns, but a model of
that size would hold 10^8 cells; a 4K display at a small font is about 550 by 155."""
WINDOW_TOO_LARGE: Final = "window_too_large"
"""The reason a size beyond the bounds is refused with, by the owner and by the host."""
SCROLLBACK_ROWS: Final = 10_000
SCROLLBACK_BYTES: Final = 16 * 1024 * 1024
MAX_COMBINING: Final = 4
MAX_ANSWERS: Final = 64
MAX_PARAMETER: Final = 65_535
MAX_PARAMETERS: Final = 32
MAX_SEQUENCE_LENGTH: Final = 256
"""A control sequence whose parameters and intermediates are longer is consumed and ignored:
bounded memory, and the same outcome however the output was chunked."""
TAB_WIDTH: Final = 8

DEFAULT_COLOUR: Final = -1
RGB: Final = 1 << 24
"""A truecolour value is ``RGB | 0xRRGGBB``; 0 to 255 are palette indexes."""
UNDERLINE_SINGLE: Final = 1
UNDERLINE_DASHED: Final = 5


class Style(NamedTuple):
    """A cell's attributes, as SGR sets them.

    A colour is ``DEFAULT_COLOUR``, a palette index (0 to 255: SGR 30-37 give 0-7, and 90-97
    give 8-15) or ``RGB | 0xRRGGBB``. ``underline`` is 0 (none), 1 (single), 2 (double),
    3 (curly), 4 (dotted) or 5 (dashed).
    """

    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: int = 0
    blink: bool = False
    inverse: bool = False
    hidden: bool = False
    strike: bool = False
    overline: bool = False
    foreground: int = DEFAULT_COLOUR
    background: int = DEFAULT_COLOUR
    underline_colour: int = DEFAULT_COLOUR


DEFAULT_STYLE: Final = Style()

_BOLD, _DIM, _ITALIC, _UNDERLINE, _BLINK, _INVERSE, _HIDDEN, _STRIKE, _OVERLINE = range(9)
_FOREGROUND, _BACKGROUND, _UNDERLINE_COLOUR = range(9, 12)
_COLOUR_FIELDS: Final = {38: _FOREGROUND, 48: _BACKGROUND, 58: _UNDERLINE_COLOUR}
_SGR_SETS: Final[dict[int, tuple[int, int]]] = {
    1: (_BOLD, True),
    2: (_DIM, True),
    3: (_ITALIC, True),
    4: (_UNDERLINE, UNDERLINE_SINGLE),
    5: (_BLINK, True),
    6: (_BLINK, True),
    7: (_INVERSE, True),
    8: (_HIDDEN, True),
    9: (_STRIKE, True),
    21: (_UNDERLINE, 2),
    23: (_ITALIC, False),
    24: (_UNDERLINE, 0),
    25: (_BLINK, False),
    27: (_INVERSE, False),
    28: (_HIDDEN, False),
    29: (_STRIKE, False),
    39: (_FOREGROUND, DEFAULT_COLOUR),
    49: (_BACKGROUND, DEFAULT_COLOUR),
    53: (_OVERLINE, True),
    55: (_OVERLINE, False),
    59: (_UNDERLINE_COLOUR, DEFAULT_COLOUR),
}


def apply_sgr(style: Style, parameters: str) -> Style:
    """*style* after ``CSI parameters m``. Both forms of the extended colours are read, the
    semicolon one (``38;5;n``, ``38;2;r;g;b``) and sub-parameters (``38:2::r:g:b``), and
    ``4:n`` sets the underline's style."""
    fields: list[int] = list(style)
    groups = parameters.split(";")
    index = 0
    while index < len(groups):
        group = groups[index]
        index += 1
        if ":" in group:
            _apply_subparameters(fields, group.split(":"))
            continue
        code = _number(group)
        if code == 0:
            fields = list(DEFAULT_STYLE)
        elif 30 <= code <= 37:
            fields[_FOREGROUND] = code - 30
        elif 40 <= code <= 47:
            fields[_BACKGROUND] = code - 40
        elif 90 <= code <= 97:
            fields[_FOREGROUND] = code - 82
        elif 100 <= code <= 107:
            fields[_BACKGROUND] = code - 92
        elif code in _COLOUR_FIELDS:
            colour, used = _semicolon_colour(groups, index)
            index += used
            if colour is not None:
                fields[_COLOUR_FIELDS[code]] = colour
        elif code == 22:
            fields[_BOLD] = fields[_DIM] = False
        elif code in _SGR_SETS:
            field, value = _SGR_SETS[code]
            fields[field] = value
    return Style._make(fields)


def _apply_subparameters(fields: list[int], parts: list[str]) -> None:
    code = _number(parts[0])
    if code == 4:
        kind = _number(parts[1]) if len(parts) > 1 else UNDERLINE_SINGLE
        if kind <= UNDERLINE_DASHED:
            fields[_UNDERLINE] = kind
    elif code in _COLOUR_FIELDS:
        colour = _subparameter_colour(parts[1:])
        if colour is not None:
            fields[_COLOUR_FIELDS[code]] = colour


def _semicolon_colour(groups: list[str], index: int) -> tuple[int | None, int]:
    """The colour after 38, 48 or 58 in the semicolon form, and how many groups it took."""
    remaining = len(groups) - index
    kind = _number(groups[index]) if remaining else -1
    if kind == 5:
        if remaining < 2:
            return None, remaining
        value = _number(groups[index + 1])
        return (value if value <= 255 else None), 2
    if kind == 2:
        if remaining < 4:
            return None, remaining
        return _rgb([_number(groups[index + offset]) for offset in (1, 2, 3)]), 4
    return None, min(remaining, 1)


def _subparameter_colour(parts: list[str]) -> int | None:
    """``5:n``, or ``2:r:g:b`` with or without a colour space before the channels."""
    if not parts:
        return None
    kind = _number(parts[0])
    if kind == 5 and len(parts) > 1:
        value = _number(parts[1])
        return value if value <= 255 else None
    if kind == 2:
        channels = parts[2:5] if len(parts) >= 5 else parts[1:4]
        if len(channels) == 3:
            return _rgb([_number(part) for part in channels])
    return None


def _rgb(channels: list[int]) -> int | None:
    red, green, blue = channels
    if max(channels) > 255:
        return None
    return RGB | red << 16 | green << 8 | blue


def _number(text: str) -> int:
    """A parameter's value: empty or not a number is 0, and values stop at 65,535."""
    text = text.lstrip("0")
    if not text.isdigit():
        return 0
    if len(text) > 5:
        return MAX_PARAMETER
    return min(int(text), MAX_PARAMETER)


def _numbers(body: str) -> list[int]:
    return [_number(part) for part in body.split(";")[:MAX_PARAMETERS]] if body else []


def _first(numbers: list[int]) -> int:
    """The first parameter, where a missing or zero value means 1."""
    return numbers[0] if numbers and numbers[0] else 1


@lru_cache(maxsize=4096)
def sgr_sequence(style: Style) -> str:
    """``CSI 0 ; ... m``, which sets *style* whatever the attributes were."""
    parts = ["0"]
    for present, code in (
        (style.bold, "1"),
        (style.dim, "2"),
        (style.italic, "3"),
        (style.underline == UNDERLINE_SINGLE, "4"),
        (style.underline > UNDERLINE_SINGLE, f"4:{style.underline}"),
        (style.blink, "5"),
        (style.inverse, "7"),
        (style.hidden, "8"),
        (style.strike, "9"),
        (style.overline, "53"),
    ):
        if present:
            parts.append(code)
    parts.extend(_colour_parameters(style.foreground, 30, 90, "38"))
    parts.extend(_colour_parameters(style.background, 40, 100, "48"))
    parts.extend(_colour_parameters(style.underline_colour, -1, -1, "58"))
    return "\x1b[" + ";".join(parts) + "m"


def _colour_parameters(colour: int, base: int, bright: int, extended: str) -> list[str]:
    """SGR parameters for *colour*; *base* and *bright* are -1 where only the extended form
    exists (the underline)."""
    if colour == DEFAULT_COLOUR:
        return []
    if colour >= RGB:
        value = colour - RGB
        return [f"{extended};2;{value >> 16};{value >> 8 & 0xFF};{value & 0xFF}"]
    if colour < 8 and base >= 0:
        return [str(base + colour)]
    if colour < 16 and bright >= 0:
        return [str(bright + colour - 8)]
    return [f"{extended};5;{colour}"]


@lru_cache(maxsize=16_384)
def char_width(char: str) -> int:
    """The cells *char* takes: 0 for a combining or format character (it joins the previous
    cell), 2 for an East Asian wide or fullwidth one, else 1."""
    code = ord(char)
    if code < 0x300:
        return 1
    if (
        unicodedata.category(char) in ("Mn", "Me", "Cf")
        or 0x1160 <= code <= 0x11FF
        or 0xD7B0 <= code <= 0xD7FF
    ):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


_DEC_GRAPHICS: Final = str.maketrans(
    {
        character: chr(code)
        for character, code in zip(
            "`abcdefghijklmnopqrstuvwxyz{|}~",
            (
                0x25C6, 0x2592, 0x2409, 0x240C, 0x240D, 0x240A, 0x00B0, 0x00B1,
                0x2424, 0x240B, 0x2518, 0x2510, 0x250C, 0x2514, 0x253C, 0x23BA,
                0x23BB, 0x2500, 0x23BC, 0x23BD, 0x251C, 0x2524, 0x2534, 0x252C,
                0x2502, 0x2264, 0x2265, 0x03C0, 0x2260, 0x00A3, 0x00B7,
            ),
            strict=True,
        )
    }
)  # fmt: skip
"""DEC special graphics (``ESC ( 0``), as xterm and SwiftTerm map it; every character it gives
takes one cell."""


def window_fits(rows: int, columns: int) -> bool:
    """A window the model takes: 1 to 1,000 rows and columns, and at most 250,000 cells."""
    return 0 < rows <= MAX_ROWS and 0 < columns <= MAX_COLUMNS and rows * columns <= MAX_CELLS


def check_window(rows: int, columns: int) -> None:
    """Refuse a window beyond ``window_fits`` with ``WINDOW_TOO_LARGE``."""
    if not window_fits(rows, columns):
        raise ValueError(WINDOW_TOO_LARGE)


def default_tab_stops(columns: int) -> list[int]:
    """Every eighth column, from column 8 (counted from 0)."""
    return list(range(TAB_WIDTH, columns, TAB_WIDTH))


@dataclass(frozen=True, slots=True)
class Charsets:
    """G0 and G1 (``B`` ASCII, ``0`` DEC special graphics), and whether GL holds G1 (after
    SO) rather than G0 (after SI)."""

    g0: str = "B"
    g1: str = "B"
    shifted: bool = False


@dataclass(frozen=True, slots=True)
class Modes:
    """The modes a snapshot restores."""

    cursor_keys: bool = False
    """DECCKM (``?1``): application cursor keys."""
    keypad: bool = False
    """DECKPAM (``ESC =``) rather than DECKPNM (``ESC >``)."""
    autowrap: bool = True
    """DECAWM (``?7``)."""
    cursor_visible: bool = True
    """DECTCEM (``?25``)."""
    insert: bool = False
    """IRM (``4``)."""
    origin: bool = False
    """DECOM (``?6``): the cursor's rows count from the scroll region's top, within it."""
    bracketed_paste: bool = False
    """``?2004``."""
    mouse: int = 0
    """0, or the mouse tracking mode set: 1000, 1002 or 1003."""
    mouse_sgr: bool = False
    """``?1006``: SGR mouse reports."""
    focus: bool = False
    """``?1004``: focus reports."""
    synchronized: bool = False
    """``?2026``: synchronized output."""


@dataclass(frozen=True, slots=True)
class SavedCursor:
    """What DECSC saves, per screen: the position (from 0, absolute), whether a printed
    character would have wrapped first, the attributes, origin mode, the character sets and
    the autowrap mode (as the DEC manuals and SwiftTerm have it). DECRC restores all but the
    pending wrap: the cursor comes back at the last column at most. A wider window moves a
    cursor saved with its wrap pending to the column after the old last one. Before any DECSC,
    DECRC restores these defaults."""

    row: int = 0
    column: int = 0
    pending_wrap: bool = False
    style: Style = DEFAULT_STYLE
    origin: bool = False
    charsets: Charsets = Charsets()
    autowrap: bool = True


DEFAULT_SAVED: Final = SavedCursor()


class Cursor(NamedTuple):
    """The cursor's row and column (from 0), and whether a printed character wraps first."""

    row: int
    column: int
    pending_wrap: bool


class HistoryRow(NamedTuple):
    """A scrollback row: the bytes the snapshot writes for it (its cells up to the last that is
    not a blank in the default attributes, with SGR runs, from and back to the default
    attributes), how many cells those are, and whether it continued onto the next row."""

    data: bytes
    cells: int
    wrapped: bool


@dataclass(frozen=True, slots=True)
class ScreenCounters:
    """What the model consumed without keeping, for the terminal's facts."""

    unhandled: int
    """Sequences consumed without effect: unknown, malformed, cancelled, or not kept."""
    strings: int
    """OSC, DCS, SOS, PM and APC strings, consumed and ignored."""
    dropped_marks: int
    """Combining marks beyond four in a cell, or with no cell to join."""
    answers: int
    """Replies queued for the owner to write."""
    dropped_answers: int
    """Replies dropped because 64 were waiting."""


class Line:
    """One row: a string per cell (``""`` for the second cell of a wide character) and a style
    per cell; ``wrapped`` when the row continued onto the next by autowrap. Read-only outside
    the model."""

    __slots__ = ("chars", "styles", "wrapped")

    def __init__(self, columns: int, style: Style = DEFAULT_STYLE) -> None:
        self.chars: list[str] = [" "] * columns
        self.styles: list[Style] = [style] * columns
        self.wrapped = False

    def text(self) -> str:
        return "".join(self.chars)

    def trimmed_end(self) -> int:
        """The index after the last cell that is not a blank in the default attributes."""
        chars, styles = self.chars, self.styles
        width = len(chars)
        joined = "".join(chars)
        if len(joined) == width and "" not in chars:
            end = len(joined.rstrip(" "))
            tail = styles[end:]
            if tail.count(DEFAULT_STYLE) == len(tail):
                return end
        end = width
        while end and chars[end - 1] == " " and styles[end - 1] == DEFAULT_STYLE:
            end -= 1
        return end


class _Screen:
    __slots__ = ("lines", "saved")

    def __init__(self, rows: int, columns: int) -> None:
        self.lines = [Line(columns) for _ in range(rows)]
        self.saved = DEFAULT_SAVED


def _is_wide(cell: str) -> bool:
    return bool(cell) and char_width(cell[0]) == 2


def _repair(line: Line, index: int) -> None:
    """Blank the half of a wide character that lost its other half at the boundary before
    *index* (a boundary of a change to *line*)."""
    chars = line.chars
    if index < len(chars) and chars[index] == "" and (index == 0 or not _is_wide(chars[index - 1])):
        chars[index] = " "
    if index > 0 and _is_wide(chars[index - 1]) and (index == len(chars) or chars[index] != ""):
        chars[index - 1] = " "


def _insert_blanks(line: Line, column: int, count: int, style: Style) -> None:
    """Shift the cells from *column* right by *count*, blanks in their place; cells pushed
    past the last column are lost."""
    width = len(line.chars)
    line.chars[column:column] = [" "] * count
    line.styles[column:column] = [style] * count
    del line.chars[width:]
    del line.styles[width:]
    _repair(line, column)
    _repair(line, column + count)
    _repair(line, width)


def _fit_line(line: Line, columns: int) -> None:
    width = len(line.chars)
    if columns < width:
        del line.chars[columns:]
        del line.styles[columns:]
        _repair(line, columns)
    else:
        line.chars.extend([" "] * (columns - width))
        line.styles.extend([DEFAULT_STYLE] * (columns - width))


def encode_cells(line: Line, start: int, end: int, *, plain: bool = False) -> bytes:
    """Cells *start* to *end* of *line* as UTF-8 text with SGR runs, from and back to the
    default attributes; with *plain*, the text alone."""
    chars = line.chars
    if plain:
        return "".join(chars[start:end]).encode()
    out: list[str] = []
    current = DEFAULT_STYLE
    position = start
    for style, run in groupby(line.styles[start:end]):
        count = len(list(run))
        if style != current:
            out.append(sgr_sequence(style))
            current = style
        out.append("".join(chars[position : position + count]))
        position += count
    if current != DEFAULT_STYLE:
        out.append(sgr_sequence(DEFAULT_STYLE))
    return "".join(out).encode()


_ROW_SGR: Final = re.compile(r"\x1b\[([0-9;:]*)m")


def decode_row(data: bytes, columns: int) -> Line:
    """The row a scrollback row's bytes hold, cut or padded to *columns* cells."""
    chars: list[str] = []
    styles: list[Style] = []
    style = DEFAULT_STYLE
    text = data.decode()
    position = 0
    for match in _ROW_SGR.finditer(text):
        _append_cells(chars, styles, text[position : match.start()], style)
        style = apply_sgr(style, match.group(1))
        position = match.end()
    _append_cells(chars, styles, text[position:], style)
    count = min(len(chars), columns)
    if count < len(chars) and chars[count] == "":
        chars[count - 1] = " "
    line = Line(columns)
    line.chars[:count] = chars[:count]
    line.styles[:count] = styles[:count]
    return line


def _append_cells(chars: list[str], styles: list[Style], text: str, style: Style) -> None:
    if text.isascii():
        chars.extend(text)
        styles.extend([style] * len(text))
        return
    for char in text:
        width = char_width(char)
        if width == 0:
            if chars:
                chars[-2 if chars[-1] == "" else -1] += char
            continue
        chars.append(char)
        styles.append(style)
        if width == 2:
            chars.append("")
            styles.append(style)


def _cut_row(row: HistoryRow, columns: int) -> HistoryRow:
    line = decode_row(row.data, columns)
    end = line.trimmed_end()
    return HistoryRow(encode_cells(line, 0, end), end, row.wrapped)


def _saved_at_width(saved: SavedCursor, columns: int) -> SavedCursor:
    """*saved* once the window is *columns* wide: a cursor saved with its wrap pending stood
    one column past the last, so a wider window keeps it there (as SwiftTerm does)."""
    column = min(saved.column + (1 if saved.pending_wrap else 0), columns - 1)
    if column == saved.column and not saved.pending_wrap:
        return saved
    return replace(saved, column=column, pending_wrap=False)


def _saved_at_rows(saved: SavedCursor, shift: int, rows: int) -> SavedCursor:
    """*saved* moved *shift* rows with its screen's rows, and kept on a screen *rows* high."""
    row = min(max(saved.row + shift, 0), rows - 1)
    return saved if row == saved.row else replace(saved, row=row)


def _first_difference(mine: Sequence[object], theirs: Sequence[object]) -> int:
    for index, (left, right) in enumerate(zip(mine, theirs, strict=False)):
        if left != right:
            return index
    return min(len(mine), len(theirs))


def _compare_lines(name: str, mine: Sequence[Line], theirs: Sequence[Line], out: list[str]) -> None:
    if len(mine) != len(theirs):
        out.append(f"{name}: {len(mine)} rows != {len(theirs)}")
        return
    for index, (left, right) in enumerate(zip(mine, theirs, strict=True)):
        if left.chars != right.chars:
            column = _first_difference(left.chars, right.chars)
            out.append(f"{name} row {index}, column {column}: {left.text()!r} != {right.text()!r}")
        elif left.styles != right.styles:
            column = _first_difference(left.styles, right.styles)
            out.append(
                f"{name} row {index}, column {column}: "
                f"{left.styles[column]!r} != {right.styles[column]!r}"
            )
        if left.wrapped != right.wrapped:
            out.append(f"{name} row {index}: wrapped {left.wrapped} != {right.wrapped}")


_GROUND, _ESCAPE, _CONTROL, _CONTROL_IGNORE, _OSC, _STRING, _STRING_ESCAPE = range(7)
_PRINTABLE: Final = re.compile(r"[^\x00-\x1f\x7f-\x9f]+")
_CONTROL_SEQUENCE: Final = re.compile(r"\x1b\[([0-?]*)([ -/]*)([@-~])")
_ESCAPE_SEQUENCE: Final = re.compile(r"\x1b([ -/]*)([0-~])")
_OSC_STRING: Final = re.compile(r"\x1b\][^\x07\x18\x1a\x1b]*(?:\x07|\x1b\\)")
_STRING_STOP: Final = re.compile(r"[\x07\x18\x1a\x1b]")
_PARAMETER_BODY: Final = re.compile(r"[0-9;:]*")
_PRIVATE_MARKERS: Final = ("<", "=", ">", "?")
_STATUS_OK: Final = "\x1b[0n"
_PRIMARY_ATTRIBUTES: Final = "\x1b[?62;22c"
"""A VT220 with ANSI colour."""
_SECONDARY_ATTRIBUTES: Final = "\x1b[>1;10;0c"


class ScreenModel:
    """A terminal's screens, as the bytes a program writes leave them (see the module)."""

    _rows: int
    _columns: int
    _main: _Screen
    _alternate: _Screen | None
    _alternate_mode: int | None
    _screen: _Screen
    _row: int
    _col: int
    _pending: bool
    _style: Style
    _top: int
    _bottom: int
    _main_row: int
    _main_region: tuple[int, int]
    _tabs: list[int]
    _g0: str
    _g1: str
    _shifted: bool
    _graphics: bool
    _cursor_keys: bool
    _keypad: bool
    _autowrap: bool
    _cursor_visible: bool
    _insert: bool
    _origin: bool
    _bracketed_paste: bool
    _mouse: int
    _mouse_sgr: bool
    _focus: bool
    _synchronized: bool
    _last_printed: str | None

    def __init__(
        self,
        rows: int = 24,
        columns: int = 80,
        *,
        scrollback_rows: int = SCROLLBACK_ROWS,
        scrollback_bytes: int = SCROLLBACK_BYTES,
    ) -> None:
        check_window(rows, columns)
        if scrollback_rows < 0 or scrollback_bytes < 0:
            raise ValueError("the scrollback's bounds must not be negative")
        self._rows = rows
        self._columns = columns
        self._scrollback_rows = scrollback_rows
        self._scrollback_bytes = scrollback_bytes
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._state = _GROUND
        self._parameters = ""
        self._intermediates = ""
        self._overflow = False
        self._history: deque[HistoryRow] = deque()
        self._history_size = 0
        self._answers: list[bytes] = []
        self._unhandled = 0
        self._strings = 0
        self._dropped_marks = 0
        self._answered = 0
        self._dropped_answers = 0
        self._erase_cache = DEFAULT_STYLE
        self._controls: dict[str, Callable[[list[int]], None]] = {
            "@": self._insert_characters,
            "A": self._cursor_up,
            "B": self._cursor_down,
            "C": self._cursor_forward,
            "D": self._cursor_backward,
            "E": self._next_line,
            "F": self._previous_line,
            "G": self._column_absolute,
            "H": self._cursor_position,
            "I": self._tab_forward_command,
            "J": self._erase_display,
            "K": self._erase_line,
            "L": self._insert_lines,
            "M": self._delete_lines,
            "P": self._delete_characters,
            "S": self._scroll_up_command,
            "T": self._scroll_down_command,
            "X": self._erase_characters,
            "Z": self._tab_backward_command,
            "`": self._column_absolute,
            "a": self._cursor_forward,
            "c": self._device_attributes,
            "d": self._row_absolute,
            "e": self._row_relative,
            "f": self._cursor_position,
            "g": self._clear_tab_stops,
            "h": self._set_ansi_modes,
            "l": self._reset_ansi_modes,
            "n": self._device_status,
            "r": self._set_scroll_region,
            "s": self._save_cursor_command,
            "u": self._restore_cursor_command,
        }
        self._reset()

    # Reads

    @property
    def rows(self) -> int:
        return self._rows

    @property
    def columns(self) -> int:
        return self._columns

    @property
    def cursor(self) -> Cursor:
        return Cursor(self._row, self._col, self._pending)

    @property
    def style(self) -> Style:
        """The attributes the next printed character takes."""
        return self._style

    @property
    def modes(self) -> Modes:
        return Modes(
            cursor_keys=self._cursor_keys,
            keypad=self._keypad,
            autowrap=self._autowrap,
            cursor_visible=self._cursor_visible,
            insert=self._insert,
            origin=self._origin,
            bracketed_paste=self._bracketed_paste,
            mouse=self._mouse,
            mouse_sgr=self._mouse_sgr,
            focus=self._focus,
            synchronized=self._synchronized,
        )

    @property
    def charsets(self) -> Charsets:
        return Charsets(self._g0, self._g1, self._shifted)

    @property
    def scroll_region(self) -> tuple[int, int]:
        """The region's top and bottom rows, from 0, inclusive."""
        return self._top, self._bottom

    @property
    def tab_stops(self) -> tuple[int, ...]:
        return tuple(self._tabs)

    @property
    def alternate_on(self) -> bool:
        return self._alternate is not None

    @property
    def alternate_mode(self) -> int | None:
        """The mode that entered the alternate screen (47, 1047 or 1049), while it is on."""
        return self._alternate_mode

    @property
    def main_cursor_row(self) -> int | None:
        """While the alternate screen is on, the main screen's cursor row: where the cursor was
        when the alternate screen came on, moved with the main screen's rows when the window's
        height changes. It anchors the main screen in a resize, as the cursor does while the
        main screen is shown. None while the main screen is shown."""
        return None if self._alternate is None else self._main_row

    @property
    def main_scroll_region(self) -> tuple[int, int] | None:
        """While the alternate screen is on, the main screen's scroll region, which comes back
        with it (each screen has its own, as in SwiftTerm); None while the main screen is
        shown."""
        return None if self._alternate is None else self._main_region

    def lines(self, *, alternate: bool = False) -> Sequence[Line]:
        """The main screen's rows, or the alternate screen's while it is on."""
        if not alternate:
            return self._main.lines
        if self._alternate is None:
            raise LookupError("the alternate screen is not on")
        return self._alternate.lines

    def saved_cursor(self, *, alternate: bool = False) -> SavedCursor:
        """The main or the alternate screen's saved cursor (the defaults while the alternate
        screen is off: each entry starts it afresh)."""
        if not alternate:
            return self._main.saved
        return DEFAULT_SAVED if self._alternate is None else self._alternate.saved

    def history(self) -> Sequence[HistoryRow]:
        """The scrollback, oldest row first."""
        return self._history

    def row_text(self, row: int) -> str:
        """The text of the shown screen's row *row*."""
        return self._screen.lines[row].text()

    def screen_text(self) -> list[str]:
        return [line.text() for line in self._screen.lines]

    def history_text(self) -> list[str]:
        """The scrollback rows' text, trailing blanks removed."""
        return [decode_row(row.data, max(row.cells, 1)).text().rstrip(" ") for row in self._history]

    def counters(self) -> ScreenCounters:
        return ScreenCounters(
            unhandled=self._unhandled,
            strings=self._strings,
            dropped_marks=self._dropped_marks,
            answers=self._answered,
            dropped_answers=self._dropped_answers,
        )

    def take_answers(self) -> list[bytes]:
        """The replies queued since the last call, oldest first, for the owner to write."""
        answers, self._answers = self._answers, []
        return answers

    def pending_input(self) -> bytes:
        """Bytes that leave a fresh model's parser where this one's is: the start of a sequence
        the output so far ended inside, then the first bytes of a character split the same way.
        A snapshot ends with them, so the output after its offset completes them."""
        state = self._state
        extra = " " if self._overflow else ""
        if state == _ESCAPE:
            text = "\x1b" + self._intermediates + extra
        elif state == _CONTROL:
            text = "\x1b[" + self._parameters + self._intermediates + extra
        elif state == _CONTROL_IGNORE:
            text = "\x1b[ 0"
        elif state == _OSC:
            text = "\x1b]"
        elif state == _STRING:
            text = "\x1bP"
        elif state == _STRING_ESCAPE:
            text = "\x1bP\x1b"
        else:
            text = ""
        buffered, _ = self._decoder.getstate()
        return text.encode() + buffered

    def differences(self, other: ScreenModel, limit: int = 20) -> list[str]:
        """How *other*'s state differs from this one's: the size, both screens' cells, styles and
        wrap flags, the scrollback, the cursor and its pending wrap, the saved cursors, the
        modes, the attributes, the regions, the tab stops, the character sets, and the main
        screen's cursor row while the alternate screen is on. Empty when they are equal; at
        most *limit* entries."""
        found: list[str] = [
            f"{name}: {mine!r} != {theirs!r}"
            for name, mine, theirs in (
                ("size", (self._rows, self._columns), (other._rows, other._columns)),
                ("cursor", self.cursor, other.cursor),
                ("modes", self.modes, other.modes),
                ("style", self._style, other._style),
                ("charsets", self.charsets, other.charsets),
                ("scroll region", self.scroll_region, other.scroll_region),
                ("tab stops", self._tabs, other._tabs),
                ("alternate mode", self._alternate_mode, other._alternate_mode),
                ("main cursor row", self.main_cursor_row, other.main_cursor_row),
                ("main scroll region", self.main_scroll_region, other.main_scroll_region),
                ("main saved cursor", self._main.saved, other._main.saved),
                (
                    "alternate saved cursor",
                    self.saved_cursor(alternate=True),
                    other.saved_cursor(alternate=True),
                ),
            )
            if mine != theirs
        ]
        _compare_lines("main", self._main.lines, other._main.lines, found)
        if self._alternate is not None and other._alternate is not None:
            _compare_lines("alternate", self._alternate.lines, other._alternate.lines, found)
        if len(self._history) != len(other._history):
            found.append(f"scrollback: {len(self._history)} rows != {len(other._history)}")
        else:
            found.extend(
                f"scrollback row {index}: {mine!r} != {theirs!r}"
                for index, (mine, theirs) in enumerate(
                    zip(self._history, other._history, strict=True)
                )
                if mine != theirs
            )
        return found[:limit]

    # Input

    def feed(self, data: bytes) -> None:
        """Take the next bytes of the program's output."""
        text = self._decoder.decode(data)
        position = 0
        length = len(text)
        while position < length:
            if self._state != _GROUND:
                position = self._step(text, position)
                continue
            printable = _PRINTABLE.match(text, position)
            if printable is not None:
                self._print(printable.group())
                position = printable.end()
                continue
            if text[position] == "\x1b" and position + 1 < length:
                taken = self._take_sequence(text, position)
                if taken:
                    position = taken
                    continue
            position = self._step(text, position)

    def resize(self, rows: int, columns: int) -> None:
        """Take the window's new size (``check_window`` refuses one beyond the bounds). Rows
        are cut or padded, not reflowed, and the scrollback's rows are cut to a narrower
        width; both screens' scroll regions reset, and the tab stops too when the width
        changes. Saved cursors move with their screen's rows."""
        check_window(rows, columns)
        if columns != self._columns:
            self._resize_columns(columns)
        if rows != self._rows:
            self._resize_rows(rows)
        self._top, self._bottom = 0, rows - 1
        self._main_region = (0, rows - 1)
        self._row = min(self._row, rows - 1)
        self._col = min(self._col, columns - 1)

    # Parsing

    def _take_sequence(self, text: str, position: int) -> int:
        """Take the whole sequence at *position* (an ESC) and return the position after it,
        or 0 when it is not whole in *text* or not one the bulk path takes."""
        following = text[position + 1]
        if following == "[":
            match = _CONTROL_SEQUENCE.match(text, position)
            if match is None:
                return 0
            parameters, intermediates, final = match.groups()
            if len(parameters) + len(intermediates) > MAX_SEQUENCE_LENGTH:
                self._ignore()
            else:
                self._dispatch_control(parameters, intermediates, final)
            return match.end()
        if following == "]":
            match = _OSC_STRING.match(text, position)
            if match is None:
                return 0
            self._strings += 1
            self._last_printed = None
            return match.end()
        if following in "PX^_":
            return 0
        match = _ESCAPE_SEQUENCE.match(text, position)
        if match is None:
            return 0
        intermediates, final = match.groups()
        if len(intermediates) > MAX_SEQUENCE_LENGTH:
            self._ignore()
        else:
            self._dispatch_escape(intermediates, final)
        return match.end()

    def _step(self, text: str, position: int) -> int:
        """Take characters from *position* one at a time (a string: up to its next stop
        character) until the parser is back in the ground state or *text* ends; the position
        after the last one taken."""
        length = len(text)
        while position < length:
            state = self._state
            if state in (_OSC, _STRING):
                stop = _STRING_STOP.search(text, position)
                if stop is None:
                    return length
                position = stop.end()
                char = stop.group()
                if char == "\x1b":
                    self._state = _STRING_ESCAPE
                elif char != "\x07" or state == _OSC:
                    self._end_string()
                    return position
                continue
            char = text[position]
            position += 1
            if state == _GROUND:
                if char == "\x1b":
                    self._begin_escape()
                    continue
                if _PRINTABLE.match(char):
                    self._print(char)
                else:
                    self._execute(char)
                return position
            if state == _STRING_ESCAPE:
                self._end_string()
                if char == "\\":
                    return position
                self._begin_escape()
            code = ord(char)
            if code < 0x20:
                if code == 0x1B:
                    self._begin_escape()
                elif code in (0x18, 0x1A):
                    self._state = _GROUND
                    self._ignore()
                    return position
                else:
                    self._execute(char)
            elif code != 0x7F:
                if self._state == _ESCAPE:
                    self._escape_character(char)
                else:
                    self._control_character(char)
                if self._state == _GROUND:
                    return position
        return position

    def _begin_escape(self) -> None:
        self._state = _ESCAPE
        self._parameters = ""
        self._intermediates = ""
        self._overflow = False

    def _escape_character(self, char: str) -> None:
        code = ord(char)
        if 0x20 <= code <= 0x2F:
            self._collect_intermediate(char)
        elif not self._intermediates and char == "[":
            self._state = _CONTROL
        elif not self._intermediates and char == "]":
            self._state = _OSC
        elif not self._intermediates and char in "PX^_":
            self._state = _STRING
        else:
            self._state = _GROUND
            if 0x30 <= code <= 0x7E and not self._overflow:
                self._dispatch_escape(self._intermediates, char)
            else:
                self._ignore()

    def _control_character(self, char: str) -> None:
        code = ord(char)
        if 0x40 <= code <= 0x7E:
            ignored = self._state == _CONTROL_IGNORE or self._overflow
            self._state = _GROUND
            if ignored:
                self._ignore()
            else:
                self._dispatch_control(self._parameters, self._intermediates, char)
            return
        if self._state == _CONTROL_IGNORE:
            return
        if 0x30 <= code <= 0x3F and not self._intermediates:
            self._collect_parameter(char)
        elif 0x20 <= code <= 0x2F:
            self._collect_intermediate(char)
        else:
            self._state = _CONTROL_IGNORE

    def _collect_parameter(self, char: str) -> None:
        if len(self._parameters) + len(self._intermediates) >= MAX_SEQUENCE_LENGTH:
            self._overflow = True
        else:
            self._parameters += char

    def _collect_intermediate(self, char: str) -> None:
        if len(self._parameters) + len(self._intermediates) >= MAX_SEQUENCE_LENGTH:
            self._overflow = True
        else:
            self._intermediates += char

    def _end_string(self) -> None:
        self._state = _GROUND
        self._strings += 1
        self._last_printed = None

    def _ignore(self) -> None:
        self._unhandled += 1
        self._last_printed = None

    def _execute(self, char: str) -> None:
        """A control character: C0, DEL, or a C1 control in the decoded text."""
        self._last_printed = None
        code = ord(char)
        if 0x0A <= code <= 0x0C:
            self._pending = False
            self._index()
        elif code == 0x0D:
            self._col = 0
            self._pending = False
        elif code == 0x08:
            self._pending = False
            self._col = max(self._col - 1, 0)
        elif code == 0x09:
            self._tab_forward(1)
        elif code in (0x0E, 0x0F):
            self._shifted = code == 0x0E
            self._update_graphics()
        elif code >= 0x80:
            self._unhandled += 1

    def _dispatch_escape(self, intermediates: str, final: str) -> None:
        self._last_printed = None
        if intermediates in ("(", ")") and final in ("0", "B"):
            if intermediates == "(":
                self._g0 = final
            else:
                self._g1 = final
            self._update_graphics()
        elif intermediates:
            self._unhandled += 1
        elif final == "7":
            self._save_cursor()
        elif final == "8":
            self._restore_cursor()
        elif final in ("D", "E"):
            if final == "E":
                self._col = 0
            self._pending = False
            self._index()
        elif final == "H":
            self._set_tab_stop()
        elif final == "M":
            self._reverse_index()
        elif final == "c":
            self._reset()
        elif final in ("=", ">"):
            self._keypad = final == "="
        elif final != "\\":
            self._unhandled += 1

    def _dispatch_control(self, parameters: str, intermediates: str, final: str) -> None:
        last = self._last_printed
        self._last_printed = None
        marker = parameters[:1] if parameters[:1] in _PRIVATE_MARKERS else ""
        body = parameters[len(marker) :]
        if not _PARAMETER_BODY.fullmatch(body):
            self._unhandled += 1
        elif intermediates:
            if intermediates == "!" and final == "p" and not parameters:
                self._soft_reset()
            else:
                self._unhandled += 1
        elif marker == "?":
            self._private(body, final)
        elif marker == ">" and final == "c" and body in ("", "0"):
            self._answer(_SECONDARY_ATTRIBUTES)
        elif marker:
            self._unhandled += 1
        elif final == "m":
            self._style = apply_sgr(self._style, body)
        elif ":" in body:
            self._unhandled += 1
        elif final == "b":
            self._repeat(last, _numbers(body))
        else:
            handler = self._controls.get(final)
            if handler is None:
                self._unhandled += 1
            else:
                handler(_numbers(body))

    def _private(self, body: str, final: str) -> None:
        if ":" in body:
            self._unhandled += 1
            return
        numbers = _numbers(body)
        if final in ("h", "l"):
            for number in numbers:
                self._private_mode(number, enable=final == "h")
        elif final == "n" and numbers == [6]:
            self._answer(f"\x1b[?{self._report_row()};{self._col + 1};1R")
        elif final == "J":
            self._erase_display(numbers)
        elif final == "K":
            self._erase_line(numbers)
        else:
            self._unhandled += 1

    def _private_mode(self, number: int, *, enable: bool) -> None:
        if number == 1:
            self._cursor_keys = enable
        elif number == 6:
            self._origin = enable
            self._row = self._top if enable else 0
            self._col = 0
            self._pending = False
        elif number == 7:
            self._autowrap = enable
            self._pending = self._pending and enable
        elif number == 25:
            self._cursor_visible = enable
        elif number in (47, 1047, 1049):
            if enable:
                self._enter_alternate(number)
            else:
                self._leave_alternate(number)
        elif number == 1048:
            if enable:
                self._save_cursor()
            else:
                self._restore_cursor()
        elif number in (1000, 1002, 1003):
            self._mouse = number if enable else 0
        elif number == 1001 and not enable:
            self._mouse = 0
        elif number == 1004:
            self._focus = enable
        elif number == 1006:
            self._mouse_sgr = enable
        elif number == 2004:
            self._bracketed_paste = enable
        elif number == 2026:
            self._synchronized = enable
        else:
            self._unhandled += 1

    # Printing

    def _print(self, text: str) -> None:
        narrow = text.isascii()
        if self._graphics:
            text = text.translate(_DEC_GRAPHICS)
        if narrow:
            self._put_narrow(text)
        else:
            self._put_mixed(text)

    def _put_narrow(self, text: str) -> None:
        """Print characters that each take one cell, a row's worth at a time."""
        columns = self._columns
        autowrap = self._autowrap
        style = self._style
        start = 0
        total = len(text)
        while start < total:
            if self._pending:
                self._wrap()
            line = self._screen.lines[self._row]
            column = self._col
            space = columns - column
            if total - start > space and not autowrap:
                # Without autowrap, each character that does not fit lands in the last column.
                chunk = text[start : start + space - 1] + text[-1]
                start = total
            else:
                chunk = text[start : start + space]
                start += len(chunk)
            end = column + len(chunk)
            if self._insert:
                _insert_blanks(line, column, len(chunk), style)
            line.chars[column:end] = chunk
            line.styles[column:end] = [style] * len(chunk)
            _repair(line, column)
            _repair(line, end)
            if end >= columns:
                self._col = columns - 1
                self._pending = autowrap
            else:
                self._col = end
        self._last_printed = text[-1]

    def _put_mixed(self, text: str) -> None:
        """Print characters of any width, combining marks included, one at a time."""
        columns = self._columns
        style = self._style
        last = self._last_printed
        for char in text:
            width = char_width(char)
            if width == 0:
                self._combine(char)
                continue
            if self._pending:
                self._wrap()
            if width == 2 and self._col > columns - 2:
                if not self._autowrap or columns < 2:
                    continue
                self._wrap()
            line = self._screen.lines[self._row]
            column = self._col
            if self._insert:
                _insert_blanks(line, column, width, style)
            line.chars[column] = char
            line.styles[column] = style
            if width == 2:
                line.chars[column + 1] = ""
                line.styles[column + 1] = style
            _repair(line, column)
            _repair(line, column + width)
            if column + width >= columns:
                self._col = columns - 1
                self._pending = self._autowrap
            else:
                self._col = column + width
            last = char
        self._last_printed = last

    def _combine(self, mark: str) -> None:
        """Join a combining mark to the cell before the cursor (the cursor's, when a wrap is
        pending), at most four per cell."""
        if self._pending:
            index = self._col
        elif self._col:
            index = self._col - 1
        else:
            self._dropped_marks += 1
            return
        chars = self._screen.lines[self._row].chars
        if chars[index] == "" and index:
            index -= 1
        if len(chars[index]) > MAX_COMBINING:
            self._dropped_marks += 1
            return
        chars[index] += mark

    def _repeat(self, last: str | None, numbers: list[int]) -> None:
        """REP: print the last printed character again."""
        if last is None:
            return
        text = last * _first(numbers)
        if last.isascii():
            self._put_narrow(text)
        else:
            self._put_mixed(text)

    def _wrap(self) -> None:
        self._screen.lines[self._row].wrapped = True
        self._col = 0
        self._pending = False
        self._index()

    def _update_graphics(self) -> None:
        self._graphics = (self._g1 if self._shifted else self._g0) == "0"

    # Cursor

    def _index(self) -> None:
        """Down a row, the region scrolling up at its bottom margin; below the region, the
        cursor stops at the last row."""
        if self._row == self._bottom:
            self._scroll_up(1)
        elif self._row < self._rows - 1:
            self._row += 1

    def _reverse_index(self) -> None:
        self._pending = False
        if self._row == self._top:
            self._scroll_down(1)
        elif self._row > 0:
            self._row -= 1

    def _move_to(self, row: int, column: int) -> None:
        """Place the cursor at *row* and *column*, from 0; under origin mode *row* counts from
        the region's top and stays within the region."""
        if self._origin:
            row = min(row + self._top, self._bottom)
        self._row = min(row, self._rows - 1)
        self._col = min(column, self._columns - 1)
        self._pending = False

    def _report_row(self) -> int:
        return self._row - (self._top if self._origin else 0) + 1

    def _cursor_up(self, numbers: list[int]) -> None:
        limit = self._top if self._row >= self._top else 0
        self._row = max(self._row - _first(numbers), limit)
        self._pending = False

    def _cursor_down(self, numbers: list[int]) -> None:
        limit = self._bottom if self._row <= self._bottom else self._rows - 1
        self._row = min(self._row + _first(numbers), limit)
        self._pending = False

    def _cursor_forward(self, numbers: list[int]) -> None:
        self._col = min(self._col + _first(numbers), self._columns - 1)
        self._pending = False

    def _cursor_backward(self, numbers: list[int]) -> None:
        self._col = max(self._col - _first(numbers), 0)
        self._pending = False

    def _next_line(self, numbers: list[int]) -> None:
        self._cursor_down(numbers)
        self._col = 0

    def _previous_line(self, numbers: list[int]) -> None:
        self._cursor_up(numbers)
        self._col = 0

    def _column_absolute(self, numbers: list[int]) -> None:
        self._col = min(_first(numbers), self._columns) - 1
        self._pending = False

    def _row_absolute(self, numbers: list[int]) -> None:
        self._move_to(_first(numbers) - 1, self._col)

    def _row_relative(self, numbers: list[int]) -> None:
        self._move_to(self._row - (self._top if self._origin else 0) + _first(numbers), self._col)

    def _cursor_position(self, numbers: list[int]) -> None:
        column = numbers[1] if len(numbers) > 1 and numbers[1] else 1
        self._move_to(_first(numbers) - 1, column - 1)

    def _save_cursor(self) -> None:
        self._screen.saved = SavedCursor(
            self._row,
            self._col,
            self._pending,
            self._style,
            self._origin,
            self.charsets,
            self._autowrap,
        )

    def _restore_cursor(self) -> None:
        """DECRC, as SwiftTerm does it: everything saved comes back but the pending wrap (the
        cursor stands at the last column at most)."""
        saved = self._screen.saved
        self._style = saved.style
        charsets = saved.charsets
        self._g0, self._g1, self._shifted = charsets.g0, charsets.g1, charsets.shifted
        self._update_graphics()
        self._origin = saved.origin
        self._autowrap = saved.autowrap
        row = min(saved.row, self._rows - 1)
        if saved.origin:
            row = min(max(row, self._top), self._bottom)
        self._row = row
        self._col = min(saved.column, self._columns - 1)
        self._pending = False

    def _save_cursor_command(self, _numbers: list[int]) -> None:
        """``CSI s``, whatever its parameters (left and right margins are not kept)."""
        self._save_cursor()

    def _restore_cursor_command(self, _numbers: list[int]) -> None:
        """``CSI u``, whatever its parameters."""
        self._restore_cursor()

    # Tabs

    def _tab_forward(self, count: int) -> None:
        self._pending = False
        for _ in range(count):
            index = bisect_right(self._tabs, self._col)
            if index == len(self._tabs):
                self._col = self._columns - 1
                return
            self._col = self._tabs[index]

    def _tab_backward(self, count: int) -> None:
        self._pending = False
        for _ in range(count):
            index = bisect_left(self._tabs, self._col) - 1
            if index < 0:
                self._col = 0
                return
            self._col = self._tabs[index]

    def _tab_forward_command(self, numbers: list[int]) -> None:
        self._tab_forward(_first(numbers))

    def _tab_backward_command(self, numbers: list[int]) -> None:
        self._tab_backward(_first(numbers))

    def _set_tab_stop(self) -> None:
        index = bisect_left(self._tabs, self._col)
        if index == len(self._tabs) or self._tabs[index] != self._col:
            self._tabs.insert(index, self._col)

    def _clear_tab_stops(self, numbers: list[int]) -> None:
        mode = numbers[0] if numbers else 0
        if mode == 0:
            index = bisect_left(self._tabs, self._col)
            if index < len(self._tabs) and self._tabs[index] == self._col:
                del self._tabs[index]
        elif mode == 3:
            self._tabs.clear()
        else:
            self._unhandled += 1

    # Editing

    def _erase_style(self) -> Style:
        """Erased and inserted cells take the current background, and nothing else."""
        background = self._style.background
        if background == DEFAULT_COLOUR:
            return DEFAULT_STYLE
        if self._erase_cache.background != background:
            self._erase_cache = Style(background=background)
        return self._erase_cache

    def _blank_line(self) -> Line:
        return Line(self._columns, self._erase_style())

    def _erase_cells(self, line: Line, start: int, end: int) -> None:
        line.chars[start:end] = [" "] * (end - start)
        line.styles[start:end] = [self._erase_style()] * (end - start)
        _repair(line, start)
        _repair(line, end)

    def _erase_line(self, numbers: list[int]) -> None:
        mode = numbers[0] if numbers else 0
        line = self._screen.lines[self._row]
        if mode == 0:
            self._erase_cells(line, self._col, self._columns)
            line.wrapped = False
        elif mode == 1:
            self._erase_cells(line, 0, self._col + 1)
        elif mode == 2:
            self._erase_cells(line, 0, self._columns)
            line.wrapped = False
        else:
            self._unhandled += 1
            return
        self._pending = False

    def _erase_display(self, numbers: list[int]) -> None:
        mode = numbers[0] if numbers else 0
        lines = self._screen.lines
        if mode == 3:
            self._history.clear()
            self._history_size = 0
            return
        if mode == 0:
            self._erase_line([0])
            rows = range(self._row + 1, self._rows)
        elif mode == 1:
            self._erase_line([1])
            rows = range(self._row)
        elif mode == 2:
            rows = range(self._rows)
        else:
            self._unhandled += 1
            return
        for index in rows:
            lines[index] = self._blank_line()
        self._pending = False

    def _erase_characters(self, numbers: list[int]) -> None:
        line = self._screen.lines[self._row]
        self._erase_cells(line, self._col, min(self._col + _first(numbers), self._columns))
        self._pending = False

    def _insert_characters(self, numbers: list[int]) -> None:
        count = min(_first(numbers), self._columns - self._col)
        _insert_blanks(self._screen.lines[self._row], self._col, count, self._erase_style())
        self._pending = False

    def _delete_characters(self, numbers: list[int]) -> None:
        line = self._screen.lines[self._row]
        column = self._col
        count = min(_first(numbers), self._columns - column)
        del line.chars[column : column + count]
        del line.styles[column : column + count]
        line.chars.extend([" "] * count)
        line.styles.extend([self._erase_style()] * count)
        _repair(line, column)
        _repair(line, self._columns - count)
        self._pending = False

    def _insert_lines(self, numbers: list[int]) -> None:
        if self._top <= self._row <= self._bottom:
            lines = self._screen.lines
            row, bottom = self._row, self._bottom
            count = min(_first(numbers), bottom - row + 1)
            lines[row : bottom + 1] = [
                *(self._blank_line() for _ in range(count)),
                *lines[row : bottom + 1 - count],
            ]
            self._col = 0
            self._pending = False

    def _delete_lines(self, numbers: list[int]) -> None:
        if self._top <= self._row <= self._bottom:
            lines = self._screen.lines
            row, bottom = self._row, self._bottom
            count = min(_first(numbers), bottom - row + 1)
            lines[row : bottom + 1] = [
                *lines[row + count : bottom + 1],
                *(self._blank_line() for _ in range(count)),
            ]
            self._col = 0
            self._pending = False

    def _scroll_up(self, count: int) -> None:
        """Scroll the region up *count* rows at its bottom margin, the rows that come in blank in
        the current background. Rows leaving the main screen's top (the region's top at the
        first row, as in SwiftTerm and xterm) go to the scrollback."""
        top, bottom = self._top, self._bottom
        count = min(count, bottom - top + 1)
        lines = self._screen.lines
        if top == 0 and self._alternate is None:
            for line in lines[:count]:
                self._push_history(line)
        lines[top : bottom + 1] = [
            *lines[top + count : bottom + 1],
            *(self._blank_line() for _ in range(count)),
        ]

    def _scroll_down(self, count: int) -> None:
        top, bottom = self._top, self._bottom
        count = min(count, bottom - top + 1)
        lines = self._screen.lines
        lines[top : bottom + 1] = [
            *(self._blank_line() for _ in range(count)),
            *lines[top : bottom + 1 - count],
        ]

    def _scroll_up_command(self, numbers: list[int]) -> None:
        """SU, as SwiftTerm does it: the region's rows move up within the screen, none to the
        scrollback, and the rows that come in are blank in the default attributes."""
        top, bottom = self._top, self._bottom
        count = min(_first(numbers), bottom - top + 1)
        lines = self._screen.lines
        lines[top : bottom + 1] = [
            *lines[top + count : bottom + 1],
            *(Line(self._columns) for _ in range(count)),
        ]

    def _scroll_down_command(self, numbers: list[int]) -> None:
        """SD, as SwiftTerm does it: the rows that come in are blank in the default attributes.
        With more parameters it is xterm's mouse highlight tracking, which is not kept."""
        if len(numbers) > 1:
            self._unhandled += 1
            return
        top, bottom = self._top, self._bottom
        count = min(_first(numbers), bottom - top + 1)
        lines = self._screen.lines
        lines[top : bottom + 1] = [
            *(Line(self._columns) for _ in range(count)),
            *lines[top : bottom + 1 - count],
        ]

    def _set_scroll_region(self, numbers: list[int]) -> None:
        top = _first(numbers) - 1
        bottom = min(numbers[1] if len(numbers) > 1 and numbers[1] else self._rows, self._rows) - 1
        if top >= bottom:
            self._unhandled += 1
            return
        self._top, self._bottom = top, bottom
        self._move_to(0, 0)

    # Modes and reports

    def _set_ansi_modes(self, numbers: list[int]) -> None:
        self._ansi_modes(numbers, enable=True)

    def _reset_ansi_modes(self, numbers: list[int]) -> None:
        self._ansi_modes(numbers, enable=False)

    def _ansi_modes(self, numbers: list[int], *, enable: bool) -> None:
        for number in numbers:
            if number == 4:
                self._insert = enable
            else:
                self._unhandled += 1

    def _device_attributes(self, numbers: list[int]) -> None:
        if numbers in ([], [0]):
            self._answer(_PRIMARY_ATTRIBUTES)
        else:
            self._unhandled += 1

    def _device_status(self, numbers: list[int]) -> None:
        if numbers == [5]:
            self._answer(_STATUS_OK)
        elif numbers == [6]:
            self._answer(f"\x1b[{self._report_row()};{self._col + 1}R")
        else:
            self._unhandled += 1

    def _answer(self, reply: str) -> None:
        if len(self._answers) >= MAX_ANSWERS:
            self._dropped_answers += 1
            return
        self._answers.append(reply.encode("ascii"))
        self._answered += 1

    # Screens and scrollback

    def _screens(self) -> list[_Screen]:
        return [self._main] if self._alternate is None else [self._main, self._alternate]

    def _enter_alternate(self, mode: int) -> None:
        """Enter the alternate screen: cleared, with a fresh saved cursor and the whole screen
        as its scroll region, the cursor where it is (tmux clears it on every entry; SwiftTerm
        and xterm keep what mode 47 left there). 1049 first saves the cursor, as SwiftTerm does
        even when the alternate screen is already on, where the save is the alternate
        screen's. The main screen keeps its region and its cursor's row."""
        if mode == 1049:
            self._save_cursor()
        if self._alternate is not None:
            return
        self._main_row = self._row
        self._main_region = (self._top, self._bottom)
        self._top, self._bottom = 0, self._rows - 1
        self._alternate = _Screen(self._rows, self._columns)
        self._alternate_mode = mode
        self._screen = self._alternate

    def _leave_alternate(self, mode: int) -> None:
        """Back to the main screen and its scroll region, the cursor where it is; 1049 then
        restores the main screen's saved cursor, even when the alternate screen was not on (as
        SwiftTerm and xterm do)."""
        if self._alternate is not None:
            self._alternate = None
            self._alternate_mode = None
            self._screen = self._main
            self._top, self._bottom = self._main_region
        if mode == 1049:
            self._restore_cursor()

    def _push_history(self, line: Line) -> None:
        end = line.trimmed_end()
        row = HistoryRow(encode_cells(line, 0, end), end, line.wrapped)
        self._history.append(row)
        self._history_size += len(row.data)
        while self._history and (
            len(self._history) > self._scrollback_rows
            or self._history_size > self._scrollback_bytes
        ):
            self._history_size -= len(self._history.popleft().data)

    def _resize_columns(self, columns: int) -> None:
        self._columns = columns
        for screen in self._screens():
            for line in screen.lines:
                _fit_line(line, columns)
            screen.saved = _saved_at_width(screen.saved, columns)
        if any(row.cells > columns for row in self._history):
            self._history = deque(
                _cut_row(row, columns) if row.cells > columns else row for row in self._history
            )
            self._history_size = sum(len(row.data) for row in self._history)
        self._tabs = default_tab_stops(columns)
        # A cursor with its wrap pending stands one column past the last, so a wider window
        # keeps it there, as SwiftTerm does.
        self._col = min(self._col + (1 if self._pending else 0), columns - 1)
        self._pending = False

    def _resize_rows(self, rows: int) -> None:
        """Fit both screens to *rows*, each anchored on its cursor (the main screen, while the
        alternate one is shown, on where its cursor was). The main screen's saved cursor moves
        with its rows, as SwiftTerm keeps it; the alternate screen's stays on the screen."""
        self._rows = rows
        main = self._main
        if self._alternate is None:
            old = self._row
            self._row = self._fit_rows(main.lines, rows, old, keep=True)
            main.saved = _saved_at_rows(main.saved, self._row - old, rows)
            return
        alternate = self._alternate
        self._row = self._fit_rows(alternate.lines, rows, self._row, keep=False)
        alternate.saved = _saved_at_rows(alternate.saved, 0, rows)
        old = self._main_row
        self._main_row = self._fit_rows(main.lines, rows, old, keep=True)
        main.saved = _saved_at_rows(main.saved, self._main_row - old, rows)

    def _fit_rows(self, lines: list[Line], rows: int, anchor: int, *, keep: bool) -> int:
        """Cut or pad *lines* to *rows*, keeping the row *anchor* (the cursor's) shown, and
        return where it is now. A shorter screen loses rows below the anchor first, then rows
        from the top, which go to the scrollback when *keep*; a taller one takes rows back from
        the scrollback when *keep*, then adds blank rows below."""
        old = len(lines)
        if rows < old:
            below = min(old - rows, old - 1 - anchor)
            del lines[old - below :]
            needed = old - rows - below
            if keep:
                for line in lines[:needed]:
                    self._push_history(line)
            del lines[:needed]
            return anchor - needed
        pulled: list[Line] = []
        while keep and len(pulled) < rows - old and self._history:
            row = self._history.pop()
            self._history_size -= len(row.data)
            line = decode_row(row.data, self._columns)
            line.wrapped = row.wrapped
            pulled.append(line)
        pulled.reverse()
        lines[:0] = pulled
        lines.extend(Line(self._columns) for _ in range(rows - old - len(pulled)))
        return anchor + len(pulled)

    def _reset(self) -> None:
        """RIS: everything as at the start, the scrollback emptied, the size kept."""
        self._main = _Screen(self._rows, self._columns)
        self._alternate = None
        self._alternate_mode = None
        self._screen = self._main
        self._history.clear()
        self._history_size = 0
        self._row = self._col = 0
        self._pending = False
        self._style = DEFAULT_STYLE
        self._top, self._bottom = 0, self._rows - 1
        self._main_row = 0
        self._main_region = (0, self._rows - 1)
        self._tabs = default_tab_stops(self._columns)
        self._g0 = self._g1 = "B"
        self._shifted = self._graphics = False
        self._cursor_keys = self._keypad = False
        self._autowrap = self._cursor_visible = True
        self._insert = self._origin = False
        self._bracketed_paste = False
        self._mouse = 0
        self._mouse_sgr = self._focus = self._synchronized = False
        self._last_printed = None

    def _soft_reset(self) -> None:
        """DECSTR, as SwiftTerm does it: the cursor shown, insert, origin and the application
        keys off, autowrap on, the shown screen's region whole and its saved cursor reset, the
        attributes default, and G0 shifted in (the designations stay); the cursor stays where
        it is, and the other modes as they are."""
        self._cursor_visible = self._autowrap = True
        self._insert = self._origin = self._cursor_keys = self._keypad = False
        self._top, self._bottom = 0, self._rows - 1
        self._style = DEFAULT_STYLE
        self._shifted = False
        self._update_graphics()
        self._screen.saved = DEFAULT_SAVED
