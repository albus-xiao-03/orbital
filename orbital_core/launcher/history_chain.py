"""The history chain (plan R1a 6.4, 8.4; D31).

For every session ORBITAL runs in the launch sandbox the launcher keeps its transcript's trusted
head in its record, as a ``session`` document: the SHA-256 of the transcript's complete lines,
the ``uuid`` of the last entry they hold (``through``), and how many bytes and entries that is.

- A transcript ORBITAL did not produce is pinned the first time it is described
  (``pinned_at_enrollment``): what it held before is only as trustworthy as its source.
- After every turn ORBITAL ran in the session, once its process has ended, the head is
  appended as ``preserved``. Each link carries the SHA-256 of the link before it, so the chain
  shows every head in order; the document keeps the latest :data:`MAX_LINKS`.
- Your adoption of an attempt left uncertain (section 8.4 step 8, ``--as adopt``) appends the
  transcript as it is, what the attempt may have added included, as ``pinned_at_enrollment``:
  nothing verified the addition. The link names the attempt and your decision.
- ``GET /l1/context?session=`` reports the latest head, which a decision for a return signs
  (``context.history``). Before ``--resume`` the signed head must be the latest one and the
  transcript must still have exactly it (``history_mismatch`` otherwise).

An attempt on an existing target that closed without admission never moves the head: what it
appended is moved to quarantine and the transcript is left at the head (D31).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.decision_context import HistoryHead, HistoryKind
from orbital_core.bridges.models.utils import canonical_json, format_time, sha256_hex
from orbital_core.launcher.launcher_store import ObjectRow
from orbital_core.launcher.utils import TranscriptHead, transcript_head

KIND_SESSION = "session"
STATE_PINNED = "pinned"
STATE_PRESERVED = "preserved"
MAX_LINKS = 64


@dataclass(frozen=True, slots=True)
class TrustedHead:
    """A session's latest trusted head as the launcher's record holds it."""

    session_id: str
    history: HistoryHead
    size: int
    entries: int
    link: str | None

    @classmethod
    def from_row(cls, row: ObjectRow | None) -> TrustedHead | None:
        """The head of a ``session`` document, or ``None`` when there is none or it is not
        readable."""
        if row is None:
            return None
        document = row.document
        try:
            history = HistoryHead.from_dict(document.get("history"))
        except ValueError:
            return None
        size = document.get("bytes")
        entries = document.get("entries")
        if not isinstance(size, int) or not isinstance(entries, int):
            return None
        if not _count(size) or not _count(entries):
            return None
        link = document.get("link")
        return cls(row.object_id, history, size, entries, link if isinstance(link, str) else None)

    def covers(self, head: TranscriptHead) -> bool:
        """``True`` when *head* is this trusted head."""
        return (
            head.sha256 == self.history.sha256
            and head.through == self.history.through
            and head.size == self.size
        )


def pinned_document(head: TranscriptHead, at: datetime) -> dict[str, Any]:
    """The ``session`` document of a transcript enrolled as found."""
    history = HistoryHead(HistoryKind.PINNED_AT_ENROLLMENT, head.sha256, head.through)
    link = _link(None, history, head, None)
    return {
        "history": history.to_dict(),
        "pinned_at": format_time(at),
        "bytes": head.size,
        "entries": head.entries,
        "link": link,
        "chain": [_entry(history, head, None, at, link)],
    }


def preserved_document(
    previous: ObjectRow | None, head: TranscriptHead, dispatch_id: str, at: datetime
) -> dict[str, Any]:
    """The ``session`` document after a turn ORBITAL ran: *head* appended to the chain."""
    history = HistoryHead(HistoryKind.PRESERVED, head.sha256, head.through)
    document: Mapping[str, Any] = {} if previous is None else previous.document
    before = document.get("link")
    link = _link(before if isinstance(before, str) else None, history, head, dispatch_id)
    chain = document.get("chain")
    links = [item for item in chain if isinstance(item, dict)] if isinstance(chain, list) else []
    links.append(_entry(history, head, dispatch_id, at, link))
    return {
        **{key: value for key, value in document.items() if key in {"pinned_at"}},
        "history": history.to_dict(),
        "preserved_at": format_time(at),
        "dispatch_id": dispatch_id,
        "bytes": head.size,
        "entries": head.entries,
        "link": link,
        "chain": links[-MAX_LINKS:],
    }


def adopted_document(
    previous: ObjectRow | None,
    head: TranscriptHead,
    dispatch_id: str,
    decision_id: str,
    at: datetime,
) -> dict[str, Any]:
    """The ``session`` document once you adopted the transcript an uncertain attempt
    (*dispatch_id*) left: *head* appended to the chain as ``pinned_at_enrollment``, the link
    naming your decision (section 8.4 step 8)."""
    history = HistoryHead(HistoryKind.PINNED_AT_ENROLLMENT, head.sha256, head.through)
    document: Mapping[str, Any] = {} if previous is None else previous.document
    before = document.get("link")
    link = _link(before if isinstance(before, str) else None, history, head, dispatch_id)
    chain = document.get("chain")
    links = [item for item in chain if isinstance(item, dict)] if isinstance(chain, list) else []
    links.append({**_entry(history, head, dispatch_id, at, link), "decision_id": decision_id})
    return {
        "history": history.to_dict(),
        "pinned_at": format_time(at),
        "adopted_by": decision_id,
        "dispatch_id": dispatch_id,
        "bytes": head.size,
        "entries": head.entries,
        "link": link,
        "chain": links[-MAX_LINKS:],
    }


def history_problem(
    transcript: Path, signed: HistoryHead, trusted: TrustedHead | None
) -> str | None:
    """Why a return to the session of *transcript* may not resume it (``history_mismatch``),
    or ``None``: the signed head must be the launcher's latest, and the transcript must be at
    it, byte for byte."""
    if trusted is None:
        return "the launcher holds no trusted head for the session"
    if (signed.kind, signed.sha256, signed.through) != (
        trusted.history.kind,
        trusted.history.sha256,
        trusted.history.through,
    ):
        return "the signed history is not the session's latest trusted head"
    try:
        head = transcript_head(transcript)
    except (OSError, ValueError) as exc:
        return f"the transcript cannot be read ({exc})"
    if head is None:
        return "the transcript holds no complete entry"
    if not trusted.covers(head):
        return "the transcript is not at its trusted head"
    return None


def _link(
    previous: str | None, history: HistoryHead, head: TranscriptHead, dispatch_id: str | None
) -> str:
    return sha256_hex(
        canonical_json(
            {
                "previous": previous,
                "kind": history.kind.value,
                "sha256": history.sha256,
                "through": history.through,
                "bytes": head.size,
                "entries": head.entries,
                "dispatch_id": dispatch_id,
            }
        )
    )


def _entry(
    history: HistoryHead,
    head: TranscriptHead,
    dispatch_id: str | None,
    at: datetime,
    link: str,
) -> dict[str, Any]:
    return {
        "kind": history.kind.value,
        "sha256": history.sha256,
        "through": history.through,
        "bytes": head.size,
        "entries": head.entries,
        "dispatch_id": dispatch_id,
        "at": format_time(at),
        "link": link,
    }


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0
