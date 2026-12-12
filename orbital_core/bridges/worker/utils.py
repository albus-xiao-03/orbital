"""Shared pieces of the helper: exit codes, its NDJSON output, usage errors, flag parsing
(R2 section 7.4)."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from typing import Any, TextIO

from orbital_core.bridges.models.task_event import check_event_id
from orbital_core.bridges.models.utils import new_id

EXIT_STORED = 0
"""Stored by the executor (an identical retry included)."""

EXIT_REFUSED = 1
"""Refused, the reason printed."""

EXIT_USAGE = 2
"""A usage error; nothing was sent."""

EXIT_UNCONFIRMED = 4
"""Storage not confirmed: no capability, the socket unreachable, the answer lost or
malformed, or a server error. Re-running with the printed ``--event-id`` can never create a
second event."""


class UsageError(Exception):
    """The command line cannot be acted on (exit 2)."""


def emit(document: Mapping[str, Any], stream: TextIO | None = None) -> None:
    """One NDJSON line, flushed at once, so a caller killed right after still has it."""
    out = sys.stdout if stream is None else stream
    out.write(json.dumps(dict(document), ensure_ascii=False, separators=(",", ":")) + "\n")
    out.flush()


def parse_check(text: str) -> dict[str, str]:
    """``--check NAME=OUTCOME``: split at the first ``=``; both sides non-empty."""
    name, separator, outcome = text.partition("=")
    if not separator or not name or not outcome:
        raise UsageError(f"--check takes NAME=OUTCOME, got {text!r}")
    return {"name": name, "outcome": outcome}


def event_id_from(flag: str | None) -> str:
    """``--event-id``, else a fresh UUIDv4: the origin chooses it before any I/O."""
    if flag is None:
        return new_id()
    try:
        check_event_id(flag, "--event-id")
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    return flag
