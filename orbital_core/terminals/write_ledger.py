"""The write ledger: each write into a terminal is recorded before it happens (plan R3 6.10).

Before the input arbiter writes a command into a PTY, the ledger commits the command's entry,
keyed by the command id, in its own transaction: the terminal, the kind, the writer
generation, the number of bytes and their SHA-256, never the bytes themselves, since you may
type a secret into the pane. After each chunk but the last it records the bytes the PTY has
accepted so far, and at the end the result: ``applied`` (every byte), ``partial`` (some, the
rest discarded) or ``refused`` (none), with the bytes discarded and the reason.

A crash, or a failed write of the command's own record, between the intent and the result
leaves an entry without a result. A copy of the command then finds it, is answered
"application unknown", and its bytes are never written again: raw keystrokes are never
replayed. At start-up the owner marks every such entry ``unknown``.

The entries are documents of the kind ``write_ledger`` in the owner's store of current
documents (the launcher's), in the state ``writing`` until their result.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Final, Protocol, Self

from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    optional_time,
    read_enum,
    read_int,
    read_optional_enum,
    read_optional_int,
    read_optional_str,
    read_optional_time,
    read_sha256,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
    sha256_hex,
    utc_now,
)

KIND: Final = "write_ledger"
"""The kind of the ledger's documents in the owner's store."""
WRITING: Final = "writing"
"""The state of an entry whose result is not recorded yet."""

_REASON: Final = re.compile(r"[a-z][a-z0-9_]*")


class WriteKind(StrEnum):
    """What an entry writes: bytes into the PTY, or the PTY's window size."""

    INPUT = "input"
    RESIZE = "resize"


class WriteResult(StrEnum):
    """How a write ended.

    * ``applied``: the PTY accepted every byte (for a resize: the size was set).
    * ``partial``: it accepted some bytes; the rest were discarded, never to be written.
    * ``refused``: it accepted none (a recheck refused the write, or the PTY took nothing).
    * ``unknown``: a crash came between the intent and the result; of the bytes accepted,
      only the count last recorded is known.
    """

    APPLIED = "applied"
    PARTIAL = "partial"
    REFUSED = "refused"
    UNKNOWN = "unknown"


def resize_payload(rows: int, columns: int) -> bytes:
    """What a resize's entry digests: the size, as ``<rows>x<columns>``."""
    return f"{rows}x{columns}".encode("ascii")


def result_of(total_bytes: int, accepted_bytes: int, reason: str | None) -> WriteResult:
    """The result of a write that ended with *accepted_bytes* of its *total_bytes* accepted:
    ``applied`` when it ended with no *reason* (every byte accepted), else ``partial`` or
    ``refused``."""
    if reason is None:
        if accepted_bytes != total_bytes:
            raise ValueError("a write ends without a reason only when every byte was accepted")
        return WriteResult.APPLIED
    if total_bytes and accepted_bytes == total_bytes:
        raise ValueError("a write whose every byte was accepted was applied")
    return WriteResult.PARTIAL if accepted_bytes else WriteResult.REFUSED


@dataclass(frozen=True, slots=True)
class WriteEntry:
    """One write's ledger entry.

    ``total_bytes`` is the number of bytes to write into the PTY (none for a resize) and
    ``sha256`` the digest of the command's payload: its bytes, or a resize's
    :func:`resize_payload`. ``accepted_bytes`` is the count of bytes the PTY accepted, as last
    recorded. Once ``result`` is set, so is ``result_at``, and ``discarded_bytes`` holds the
    bytes never written (``None`` for ``unknown``, where the count is not known); ``reason``
    says why a write was not applied in full.
    """

    command_id: str
    terminal_id: str
    kind: WriteKind
    writer_generation: int
    total_bytes: int
    sha256: str
    intent_at: datetime
    accepted_bytes: int = 0
    result: WriteResult | None = None
    discarded_bytes: int | None = None
    reason: str | None = None
    result_at: datetime | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "command_id",
            "terminal_id",
            "kind",
            "writer_generation",
            "total_bytes",
            "sha256",
            "intent_at",
            "accepted_bytes",
            "result",
            "discarded_bytes",
            "reason",
            "result_at",
        }
    )

    def __post_init__(self) -> None:
        check_uuid(self.command_id, "write.command_id")
        check_uuid(self.terminal_id, "write.terminal_id")
        if not isinstance(self.kind, WriteKind):
            raise ValueError("write.kind must be a WriteKind")
        for name in ("writer_generation", "total_bytes", "accepted_bytes"):
            check_non_negative_int(getattr(self, name), f"write.{name}")
        if not is_sha256(self.sha256):
            raise ValueError("write.sha256 must be a lowercase hex SHA-256 digest")
        check_time(self.intent_at, "write.intent_at")
        if (self.kind is WriteKind.INPUT) != (self.total_bytes > 0):
            raise ValueError("an input writes at least one byte, and a resize none")
        if self.accepted_bytes > self.total_bytes:
            raise ValueError("write.accepted_bytes cannot exceed write.total_bytes")
        if self.result is not None and not isinstance(self.result, WriteResult):
            raise ValueError("write.result must be a WriteResult or None")
        if self.discarded_bytes is not None:
            check_non_negative_int(self.discarded_bytes, "write.discarded_bytes")
        if self.reason is not None and (
            not isinstance(self.reason, str) or not _REASON.fullmatch(self.reason)
        ):
            raise ValueError("write.reason must be a snake_case reason or None")
        check_time(self.result_at, "write.result_at", optional=True)
        self._check_result()

    def _check_result(self) -> None:
        result = self.result
        if result is None:
            if (self.discarded_bytes, self.reason, self.result_at) != (None, None, None):
                raise ValueError(
                    "a write without its result has no discarded bytes, reason or time"
                )
            return
        if self.result_at is None:
            raise ValueError("a write's result has its time")
        if result is WriteResult.UNKNOWN:
            if self.discarded_bytes is not None or self.reason is not None:
                raise ValueError("an unknown write has no discarded bytes and no reason")
            return
        if self.discarded_bytes != self.total_bytes - self.accepted_bytes:
            raise ValueError("a write discards exactly the bytes the PTY did not accept")
        if result is not result_of(self.total_bytes, self.accepted_bytes, self.reason):
            raise ValueError(f"a {result} write does not have these counts and this reason")

    @property
    def state(self) -> str:
        """The entry's state in the store: ``writing``, or its result."""
        return WRITING if self.result is None else self.result.value

    def to_dict(self) -> dict[str, Any]:
        """Stored form."""
        return {
            "command_id": self.command_id,
            "terminal_id": self.terminal_id,
            "kind": self.kind.value,
            "writer_generation": self.writer_generation,
            "total_bytes": self.total_bytes,
            "sha256": self.sha256,
            "intent_at": format_time(self.intent_at),
            "accepted_bytes": self.accepted_bytes,
            "result": None if self.result is None else self.result.value,
            "discarded_bytes": self.discarded_bytes,
            "reason": self.reason,
            "result_at": optional_time(self.result_at),
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the stored form."""
        what = "write"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            command_id=read_uuid(document, "command_id", what),
            terminal_id=read_uuid(document, "terminal_id", what),
            kind=read_enum(document, "kind", WriteKind, what),
            writer_generation=read_int(document, "writer_generation", what),
            total_bytes=read_int(document, "total_bytes", what),
            sha256=read_sha256(document, "sha256", what),
            intent_at=read_time(document, "intent_at", what),
            accepted_bytes=read_int(document, "accepted_bytes", what),
            result=read_optional_enum(document, "result", WriteResult, what),
            discarded_bytes=read_optional_int(document, "discarded_bytes", what),
            reason=read_optional_str(document, "reason", what),
            result_at=read_optional_time(document, "result_at", what),
        )


class StoredDocument(Protocol):
    """A document as the owner's store returns it."""

    @property
    def state(self) -> str: ...

    @property
    def document(self) -> dict[str, Any]: ...


class DocumentStore(Protocol):
    """The owner's store of current documents, each kept by kind and id with its state."""

    def get(self, kind: str, object_id: str) -> StoredDocument | None: ...

    def put(
        self, kind: str, object_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> object: ...

    def insert(
        self, kind: str, object_id: str, state: str, document: Mapping[str, Any], at: datetime
    ) -> bool: ...

    def objects(
        self, kind: str, *, states: Sequence[str] = (), limit: int = 500
    ) -> Sequence[StoredDocument]: ...


class WriteLedger:
    """A terminal owner's write ledger, kept in its store of documents. Holds no state of its
    own; the owner's input arbiter makes one write at a time."""

    def __init__(self, store: DocumentStore, *, clock: Callable[[], datetime] = utc_now) -> None:
        self._store = store
        self._clock = clock

    def entry(self, command_id: str) -> WriteEntry | None:
        """The command's entry, if it has one."""
        row = self._store.get(KIND, command_id)
        return None if row is None else WriteEntry.from_dict(row.document)

    def begin(
        self,
        command_id: str,
        terminal_id: str,
        kind: WriteKind,
        writer_generation: int,
        payload: bytes,
    ) -> tuple[WriteEntry, bool]:
        """Commit the intent to apply *payload* (the bytes, or a resize's payload) before any
        of it is written. The entry, and whether it was recorded now: a command that has an
        entry already is a copy, and its existing entry is returned."""
        entry = WriteEntry(
            command_id=command_id,
            terminal_id=terminal_id,
            kind=kind,
            writer_generation=writer_generation,
            total_bytes=len(payload) if kind is WriteKind.INPUT else 0,
            sha256=sha256_hex(payload),
            intent_at=self._clock(),
        )
        if self._store.insert(KIND, command_id, WRITING, entry.to_dict(), entry.intent_at):
            return entry, True
        existing = self.entry(command_id)
        if existing is None:
            raise RuntimeError(f"the entry of command {command_id} could not be recorded")
        return existing, False

    def progress(self, entry: WriteEntry, accepted_bytes: int) -> WriteEntry:
        """Record that the PTY has accepted *accepted_bytes* of *entry*'s bytes so far."""
        if entry.result is not None:
            raise ValueError("a write with its result makes no more progress")
        if accepted_bytes < entry.accepted_bytes:
            raise ValueError("the count of accepted bytes never decreases")
        updated = replace(entry, accepted_bytes=accepted_bytes)
        self._store.put(KIND, entry.command_id, WRITING, updated.to_dict(), self._clock())
        return updated

    def finish(self, entry: WriteEntry, accepted_bytes: int, reason: str | None) -> WriteEntry:
        """Record *entry*'s result: *accepted_bytes* accepted in all, the rest discarded, and
        the *reason* the write stopped early (``None`` when every byte was accepted)."""
        if entry.result is not None:
            raise ValueError("a write's result is recorded once")
        if accepted_bytes < entry.accepted_bytes:
            raise ValueError("the count of accepted bytes never decreases")
        at = self._clock()
        settled = replace(
            entry,
            accepted_bytes=accepted_bytes,
            result=result_of(entry.total_bytes, accepted_bytes, reason),
            discarded_bytes=entry.total_bytes - accepted_bytes,
            reason=reason,
            result_at=at,
        )
        self._store.put(KIND, entry.command_id, settled.state, settled.to_dict(), at)
        return settled

    def mark_unknown(self) -> list[WriteEntry]:
        """At start-up, before any write: every entry without a result becomes ``unknown``.
        The entries changed."""
        changed: list[WriteEntry] = []
        marked: set[str] = set()
        while rows := self._store.objects(KIND, states=(WRITING,)):
            for row in rows:
                entry = WriteEntry.from_dict(row.document)
                if entry.command_id in marked:
                    raise RuntimeError(f"the entry of command {entry.command_id} stays open")
                at = self._clock()
                unknown = replace(entry, result=WriteResult.UNKNOWN, result_at=at)
                self._store.put(KIND, entry.command_id, unknown.state, unknown.to_dict(), at)
                marked.add(entry.command_id)
                changed.append(unknown)
        return changed
