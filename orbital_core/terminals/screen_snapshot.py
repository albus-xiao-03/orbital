"""Bytes that rebuild a terminal's screen in a fresh terminal (plan R3 6.1, D10).

``take_snapshot(model)`` writes, for a terminal of the model's size:

1. ``ESC c``, then 1047 on and off, which empties the alternate screen of a terminal whose full
   reset leaves it (SwiftTerm's does); then the main screen's scrollback rows and its rows, in
   order, so the terminal's own scrolling puts exactly the scrollback rows into its history. A
   soft-wrapped row is written to its last column, and the next row starts with a blank that
   wraps onto it in the default attributes and a carriage return, so the terminal marks the
   row wrapped as the model does; other rows end with CR LF.
2. If the alternate screen is on: the main screen's saved cursor (or, for 1049, which saves
   the cursor itself, its state at the end), its scroll region, and the mode that entered the
   alternate screen, at the main screen's cursor row; then the alternate screen's rows from
   its top, so nothing scrolls, and its saved cursor. Otherwise the main screen's saved
   cursor.
3. The tab stops, the scroll region, origin mode, the cursor (a pending wrap by rewriting the
   last cell), the character sets, the modes and the current attributes.
4. What the model's parser holds of an unfinished sequence or character
   (``ScreenModel.pending_input``), so the output after the snapshot's offset completes it.

Fed to a fresh ``ScreenModel`` of the same size, the bytes give a model equal to the original
(``ScreenModel.differences``), with two exceptions: the character ``REP`` would repeat is not
carried, and on a screen of fewer than three rows a wrap flag on the bottom row is lost.

A snapshot never exceeds 4 MiB (``MAX_SNAPSHOT_BYTES``): 5.34 MiB in base64, which leaves room
in a link response of at most 8 MiB. Over it, the snapshot gives up, in order: the oldest
scrollback rows, whole; the attributes of the screens' rows; their text. The state and the
cursor are always kept, and ``Snapshot`` says what was given up. Only content beyond any real
TUI's (the largest window, every cell long and differently styled) needs the last two steps.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from orbital_core.terminals.screen_model import (
    DEFAULT_SAVED,
    DEFAULT_STYLE,
    HistoryRow,
    Line,
    Modes,
    SavedCursor,
    ScreenModel,
    default_tab_stops,
    encode_cells,
    sgr_sequence,
)

MAX_SNAPSHOT_BYTES: Final = 4 * 1024 * 1024
MIN_SNAPSHOT_LIMIT: Final = 64 * 1024
"""The state alone (a full reset, the line breaks, both saved cursors, a tab stop in every
column, the modes) stays far below this, so a snapshot always fits."""

_RESET_TERMINAL: Final = b"\x1bc\x1b[?1047h\x1b[?1047l"
_RESET_ATTRIBUTES: Final = b"\x1b[0m"
_WRAP: Final = b" \r"
"""Written after a soft-wrapped row: the blank wraps onto the next row in the default
attributes (a scroll it causes clears the new row to the default background), and the
carriage return goes back to the row's start."""
_LINE_BREAK: Final = b"\r\n"
_CLEAN_SCREEN: Final = b"\x1b[0m\x1b[2J\x1b[H"
_PLAIN_CHARSETS: Final = b"\x0f\x1b(B\x1b)B"


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A snapshot's bytes, and what it gave up to stay within its limit."""

    data: bytes
    scrollback_rows: int
    """Scrollback rows written."""
    scrollback_dropped: int
    """The oldest scrollback rows left out."""
    attributes_dropped: bool
    """The screens' rows were written without their attributes."""
    text_dropped: bool
    """The screens' rows were not written."""

    @property
    def complete(self) -> bool:
        """Nothing was given up: the bytes rebuild the model exactly."""
        return not (self.scrollback_dropped or self.attributes_dropped or self.text_dropped)


def take_snapshot(model: ScreenModel, limit: int = MAX_SNAPSHOT_BYTES) -> Snapshot:
    """The bytes that rebuild *model* in a fresh terminal of its size, at most *limit*."""
    if limit < MIN_SNAPSHOT_LIMIT:
        raise ValueError(f"a snapshot's limit must be at least {MIN_SNAPSHOT_LIMIT} bytes")
    rows = list(model.history())
    columns = model.columns
    pending = model.pending_input()
    if rows:
        screens = _screens(model, previous_wrapped=rows[-1].wrapped) + pending
        first = _first_kept(rows, columns, limit - len(_RESET_TERMINAL) - len(screens))
        if first < len(rows):
            data = b"".join([_RESET_TERMINAL, *_scrollback(rows[first:], columns), screens])
            return Snapshot(data, len(rows) - first, first, False, False)
    for plain in (False, True):
        data = _RESET_TERMINAL + _screens(model, previous_wrapped=False, plain=plain) + pending
        if len(data) <= limit:
            return Snapshot(data, 0, len(rows), plain, False)
    data = _RESET_TERMINAL + _screens(model, previous_wrapped=False, plain=True, blank=True)
    return Snapshot(data + pending, 0, len(rows), True, True)


def _first_kept(rows: Sequence[HistoryRow], columns: int, budget: int) -> int:
    """The oldest scrollback row from which the rest fit in *budget* bytes (the first one
    written follows no wrapped row); ``len(rows)`` when not even the newest fits."""
    first = len(rows)
    total = 0
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        if total + _row_size(row, columns, previous_wrapped=False) > budget:
            break
        first = index
        total += _row_size(row, columns, previous_wrapped=index > 0 and rows[index - 1].wrapped)
    return first


def _row_size(row: HistoryRow, columns: int, *, previous_wrapped: bool) -> int:
    size = len(_WRAP) if previous_wrapped else 0
    if row.wrapped:
        return size + len(row.data) + max(columns - row.cells, 0)
    return size + len(row.data) + len(_LINE_BREAK)


def _scrollback(rows: Sequence[HistoryRow], columns: int) -> list[bytes]:
    out: list[bytes] = []
    previous_wrapped = False
    for row in rows:
        if previous_wrapped:
            out.append(_WRAP)
        if row.wrapped:
            out.append(row.data + b" " * max(columns - row.cells, 0))
        else:
            out.append(row.data + _LINE_BREAK)
        previous_wrapped = row.wrapped
    return out


def _screens(
    model: ScreenModel, *, previous_wrapped: bool, plain: bool = False, blank: bool = False
) -> bytes:
    """Everything after the scrollback: both screens, the saved cursors and the state."""
    out: list[bytes] = []
    columns = model.columns
    main = model.lines()
    if not blank:
        _write_rows(out, main, columns, previous_wrapped=previous_wrapped, plain=plain)
    mode = model.alternate_mode
    region = model.main_scroll_region
    row = model.main_cursor_row
    saved = model.saved_cursor()
    if mode is None or region is None or row is None:
        out.append(_saved_cursor(saved, main, columns, plain=plain))
    else:
        top, bottom = region
        set_region = (
            b"" if region == (0, model.rows - 1) else f"\x1b[{top + 1};{bottom + 1}r".encode()
        )
        if mode == 1049:
            # 1049 saved the cursor as it entered, within the region under origin mode.
            setup, undo = _cursor_state(saved, main, columns, top=top, plain=plain)
            out.extend((set_region, setup, b"\x1b[?1049h", undo))
        else:
            # Saved before the region is set: a region set since may leave it outside.
            out.append(_saved_cursor(saved, main, columns, plain=plain))
            out.extend((set_region, _position(row, 0), f"\x1b[?{mode}h".encode()))
        out.append(_CLEAN_SCREEN)
        alternate = model.lines(alternate=True)
        if not blank:
            _write_rows(out, alternate, columns, previous_wrapped=False, plain=plain)
        saved = model.saved_cursor(alternate=True)
        out.append(_saved_cursor(saved, alternate, columns, plain=plain))
    out.append(_state(model, plain=plain))
    return b"".join(out)


def _write_rows(
    out: list[bytes],
    lines: Sequence[Line],
    columns: int,
    *,
    previous_wrapped: bool,
    plain: bool,
) -> None:
    """*lines* from where the cursor stands (the first column of the first row, or right after
    a wrapped row): each row's cells, to the last column when the row is wrapped."""
    last = len(lines) - 1
    for index, line in enumerate(lines):
        if index == last and line.wrapped and len(lines) >= 3:
            out.append(_bottom_row(line, len(lines), columns, previous_wrapped, plain=plain))
            return
        if previous_wrapped:
            out.append(_WRAP)
        end = columns if line.wrapped else line.trimmed_end()
        out.append(encode_cells(line, 0, end, plain=plain))
        if index < last and not line.wrapped:
            out.append(_LINE_BREAK)
        previous_wrapped = line.wrapped


def _bottom_row(
    line: Line, rows: int, columns: int, previous_wrapped: bool, *, plain: bool
) -> bytes:
    """A wrapped bottom row: a wrap there would scroll, so the row is written below a scroll
    region that leaves it out; wrapping onto itself then marks it without moving anything, and
    the first cell, which the wrap rewrites, is written again."""
    first = 2 if columns > 1 and line.chars[1] == "" else 1
    out = [_WRAP] if previous_wrapped else []
    out.append(f"\x1b[1;{rows - 1}r\x1b[{rows};1H".encode())
    out.append(encode_cells(line, 0, columns, plain=plain))
    out.append(encode_cells(line, 0, first, plain=plain))
    out.append(b"\x1b[r")
    return b"".join(out)


def _position(row: int, column: int) -> bytes:
    return f"\x1b[{row + 1};{column + 1}H".encode()


def _rewrite_last(line: Line, row: int, columns: int, *, plain: bool) -> bytes:
    """Rewrite *line*'s last cell (or the wide character ending there) at *row*: the cursor is
    left with its wrap pending, as printing there left it."""
    start = columns - 2 if columns > 1 and line.chars[columns - 1] == "" else columns - 1
    return _position(row, start) + encode_cells(line, start, columns, plain=plain)


def _designations(g0: str, g1: str, shifted: bool) -> bytes:
    return (
        (b"\x1b(0" if g0 == "0" else b"")
        + (b"\x1b)0" if g1 == "0" else b"")
        + (b"\x0e" if shifted else b"")
    )


def _cursor_state(
    saved: SavedCursor, lines: Sequence[Line], columns: int, *, top: int = 0, plain: bool
) -> tuple[bytes, bytes]:
    """Bytes that bring the terminal to *saved*'s state (its screen's rows written, its scroll
    region's top at *top*), and bytes that bring it back to plain writing."""
    setup: list[bytes] = []
    undo: list[bytes] = []
    row = saved.row - top if saved.origin else saved.row
    if saved.origin:
        setup.append(b"\x1b[?6h")
    if saved.pending_wrap:
        setup.append(_rewrite_last(lines[saved.row], row, columns, plain=plain))
    else:
        setup.append(_position(row, saved.column))
    if not saved.autowrap:
        setup.append(b"\x1b[?7l")
        undo.append(b"\x1b[?7h")
    if saved.style != DEFAULT_STYLE:
        setup.append(sgr_sequence(saved.style).encode())
        undo.append(_RESET_ATTRIBUTES)
    designations = _designations(saved.charsets.g0, saved.charsets.g1, saved.charsets.shifted)
    if designations:
        setup.append(designations)
        undo.append(_PLAIN_CHARSETS)
    if saved.origin:
        undo.append(b"\x1b[?6l")
    return b"".join(setup), b"".join(undo)


def _saved_cursor(saved: SavedCursor, lines: Sequence[Line], columns: int, *, plain: bool) -> bytes:
    """DECSC at *saved*'s state; nothing for the defaults, which a fresh terminal has."""
    if saved == DEFAULT_SAVED:
        return b""
    setup, undo = _cursor_state(saved, lines, columns, plain=plain)
    return setup + b"\x1b7" + undo


def _state(model: ScreenModel, *, plain: bool) -> bytes:
    out: list[bytes] = []
    columns = model.columns
    tabs = list(model.tab_stops)
    if tabs != default_tab_stops(columns):
        out.append(b"\x1b[3g")
        out.extend(f"\x1b[1;{stop + 1}H\x1bH".encode() for stop in tabs)
    top, bottom = model.scroll_region
    if (top, bottom) != (0, model.rows - 1):
        out.append(f"\x1b[{top + 1};{bottom + 1}r".encode())
    modes = model.modes
    if modes.origin:
        out.append(b"\x1b[?6h")
    cursor = model.cursor
    row = cursor.row - (top if modes.origin else 0)
    if cursor.pending_wrap:
        line = model.lines(alternate=model.alternate_on)[cursor.row]
        out.append(_rewrite_last(line, row, columns, plain=plain))
    else:
        out.append(_position(row, cursor.column))
    charsets = model.charsets
    out.append(_designations(charsets.g0, charsets.g1, charsets.shifted))
    out.append(_mode_bytes(modes))
    if model.style != DEFAULT_STYLE:
        out.append(sgr_sequence(model.style).encode())
    return b"".join(out)


def _mode_bytes(modes: Modes) -> bytes:
    """The modes that differ from a fresh terminal's, origin mode aside (set before the
    cursor, since setting it moves the cursor)."""
    out = [
        sequence
        for differs, sequence in (
            (modes.cursor_keys, b"\x1b[?1h"),
            (modes.keypad, b"\x1b="),
            (not modes.autowrap, b"\x1b[?7l"),
            (not modes.cursor_visible, b"\x1b[?25l"),
            (modes.insert, b"\x1b[4h"),
            (modes.bracketed_paste, b"\x1b[?2004h"),
            (modes.mouse_sgr, b"\x1b[?1006h"),
            (modes.focus, b"\x1b[?1004h"),
            (modes.synchronized, b"\x1b[?2026h"),
        )
        if differs
    ]
    if modes.mouse:
        out.append(f"\x1b[?{modes.mouse}h".encode())
    return b"".join(out)
