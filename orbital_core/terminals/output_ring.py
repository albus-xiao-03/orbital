"""A terminal's recent output, by absolute offset (plan R3 6.1).

The reader thread appends every byte the program writes. Offsets count from the session's
first byte and never restart, so a client keeps reading from its own offset whatever was
dropped meanwhile. The ring keeps at least the last ``capacity`` bytes (4 MiB by default) and
at most an eighth more: it trims back to ``capacity`` only once that slack is used, so a busy
terminal does not move the whole buffer on every write. A read from
an offset that has expired starts at the earliest byte still held and says so (``gap``), so
the client knows it missed output and can ask for a snapshot (``Snapshot``, ``screen_snapshot``).

The ring's lock can be held for a block (:meth:`OutputRing.locked`): the reader appends each
chunk and feeds the terminal's screen model in one such block, and a snapshot of the model is
taken with the ring's end in another, so every byte after the snapshot's offset is in the ring
at that moment, or reported as a gap (plan R3 D10).

Thread-safe: one writer (the reader thread), any number of readers and waiters.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

DEFAULT_CAPACITY = 4 * 1024 * 1024
DEFAULT_READ_LIMIT = 256 * 1024


@dataclass(frozen=True, slots=True)
class RingRead:
    """What one read returned.

    - ``data``: the bytes from ``offset`` to ``next_offset``.
    - ``offset``: where ``data`` starts: the offset asked for, or ``earliest`` if that had
      expired.
    - ``earliest``: the earliest offset the ring still holds.
    - ``gap``: the offset asked for had expired, so bytes were missed.
    - ``ended``: the program's output has ended; nothing follows ``next_offset``.
    """

    data: bytes
    offset: int
    next_offset: int
    earliest: int
    gap: bool
    ended: bool


class OutputRing:
    """The last *capacity* bytes of a terminal's output, by absolute offset."""

    def __init__(self, capacity: int = DEFAULT_CAPACITY) -> None:
        if capacity <= 0:
            raise ValueError(f"capacity must be positive, not {capacity}")
        self._capacity = capacity
        self._slack = max(capacity // 8, 1)
        self._buffer = bytearray()
        self._start = 0
        """The absolute offset of ``_buffer[0]``."""
        self._ended = False
        self._changed = threading.Condition()

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def earliest(self) -> int:
        """The earliest offset still held."""
        with self._changed:
            return self._start

    @property
    def end(self) -> int:
        """The offset after the last byte appended: the total written so far."""
        with self._changed:
            return self._start + len(self._buffer)

    @property
    def ended(self) -> bool:
        with self._changed:
            return self._ended

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the ring's lock for a block: no byte is appended meanwhile, so the block reads
        the end (:attr:`end`) and whatever was built from the bytes before it together. The
        lock is reentrant, so the block may append and read; it must not wait, since a wait
        releases the lock."""
        with self._changed:
            yield

    def append(self, data: bytes) -> int:
        """Add *data* and drop what no longer fits; the new end offset. Refused once the
        output has ended."""
        with self._changed:
            if self._ended:
                raise ValueError("the output has ended")
            if data:
                self._buffer += data
                excess = len(self._buffer) - self._capacity
                if excess > self._slack or len(data) >= self._capacity:
                    del self._buffer[:excess]
                    self._start += excess
                self._changed.notify_all()
            return self._start + len(self._buffer)

    def close(self) -> None:
        """Mark the output ended (the program exited, or its PTY closed); waiters wake."""
        with self._changed:
            self._ended = True
            self._changed.notify_all()

    def read(self, offset: int, limit: int = DEFAULT_READ_LIMIT) -> RingRead:
        """Up to *limit* bytes from *offset*. An offset past the end is refused: no client
        can have been given it."""
        if offset < 0 or limit <= 0:
            raise ValueError(f"offset {offset} and limit {limit} must be >= 0 and > 0")
        with self._changed:
            return self._read_locked(offset, limit)

    def wait(self, offset: int, timeout: float) -> bool:
        """Wait up to *timeout* seconds for a byte at or after *offset*, or the end of the
        output. ``True`` when there is something to read, or the output has ended."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while self._start + len(self._buffer) <= offset and not self._ended:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._changed.wait(remaining)
            return True

    def read_wait(self, offset: int, timeout: float, limit: int = DEFAULT_READ_LIMIT) -> RingRead:
        """``wait`` then ``read``: what follows *offset*, empty if nothing came in time."""
        self.wait(offset, timeout)
        return self.read(offset, limit)

    def _read_locked(self, offset: int, limit: int) -> RingRead:
        end = self._start + len(self._buffer)
        if offset > end:
            raise ValueError(f"offset {offset} is past the end ({end})")
        gap = offset < self._start
        begin = self._start if gap else offset
        stop = min(end, begin + limit)
        data = bytes(self._buffer[begin - self._start : stop - self._start])
        return RingRead(
            data=data,
            offset=begin,
            next_offset=stop,
            earliest=self._start,
            gap=gap,
            ended=self._ended and stop == end,
        )
