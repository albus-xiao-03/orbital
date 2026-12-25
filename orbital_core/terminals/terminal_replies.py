"""The terminal's own answers to its program's queries, written back in order (plan R3 6.1).

The screen model queues an answer for each query it recognizes as it is fed (the status, the
cursor position, the device attributes). The reader thread feeds it and never writes, since a
blocked write there would stop the output. ``TerminalReplies`` takes the answers from the
reader without waiting and writes each from its own thread through the input arbiter
(``InputArbiter.reply``): whole, between two writes and never inside one. At most
``MAX_WAITING`` answers wait; any more are dropped. The answers written, dropped and not taken
whole are counted, for the terminal's facts.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Protocol

LOG = logging.getLogger(__name__)

MAX_WAITING: Final = 64
"""The most answers that wait to be written; any more are dropped."""
REPLY_SECONDS: Final = 1.0
"""How long one answer may wait for the program to read it."""


class ReplyTarget(Protocol):
    """Where the answers are written (an ``InputArbiter``)."""

    def reply(self, data: bytes, timeout: float) -> bool: ...


@dataclass(frozen=True, slots=True)
class ReplyCounts:
    """The answers so far, for the terminal's facts."""

    written: int
    """Written whole."""
    dropped: int
    """Dropped: ``MAX_WAITING`` were waiting, or the writer had stopped."""
    failed: int
    """Not taken whole: the program had ended or did not read them in time."""


class TerminalReplies:
    """One terminal's answers: the ones waiting, and the thread that writes them."""

    def __init__(
        self,
        target: ReplyTarget,
        *,
        name: str,
        limit: int = MAX_WAITING,
        seconds: float = REPLY_SECONDS,
    ) -> None:
        if limit < 1 or seconds < 0:
            raise ValueError("at least one answer may wait, and the wait is not negative")
        self._target = target
        self._limit = limit
        self._seconds = seconds
        self._changed = threading.Condition(threading.Lock())
        self._waiting: deque[bytes] = deque()
        self._started = False
        self._stopped = False
        self._written = 0
        self._dropped = 0
        self._failed = 0
        self._thread = threading.Thread(
            target=self._run, name=f"terminal-replies-{name}", daemon=True
        )

    def start(self) -> None:
        """Start writing; once."""
        with self._changed:
            if self._started:
                raise RuntimeError("the replies have already started")
            self._started = True
        self._thread.start()

    def offer(self, answers: Iterable[bytes]) -> None:
        """Queue *answers*, oldest first, without waiting. One is dropped when
        ``MAX_WAITING`` are waiting, or once the writer has stopped."""
        with self._changed:
            queued = False
            for answer in answers:
                if self._stopped or len(self._waiting) >= self._limit:
                    self._dropped += 1
                else:
                    self._waiting.append(answer)
                    queued = True
            if queued:
                self._changed.notify()

    def counts(self) -> ReplyCounts:
        with self._changed:
            return ReplyCounts(self._written, self._dropped, self._failed)

    def stop(self, timeout: float | None = None) -> None:
        """Write no more: the answers still waiting are dropped, and the thread ends once an
        answer being written is done (waited for up to *timeout* seconds)."""
        with self._changed:
            self._stopped = True
            self._dropped += len(self._waiting)
            self._waiting.clear()
            self._changed.notify_all()
            started = self._started
        if started and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _run(self) -> None:
        while True:
            with self._changed:
                while not self._waiting and not self._stopped:
                    self._changed.wait()
                if self._stopped:
                    return
                answer = self._waiting.popleft()
            try:
                written = self._target.reply(answer, self._seconds)
            except Exception:
                LOG.exception("an answer to the terminal's program could not be written")
                written = False
            with self._changed:
                if written:
                    self._written += 1
                else:
                    self._failed += 1
