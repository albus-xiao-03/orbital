"""The launcher's record that the provider answered a released prompt (D26, section 8.4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.process_incarnation import ProcessIncarnation
from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    read_enum,
    read_int,
    read_object,
    read_optional_sha256,
    read_optional_str,
    read_optional_uuid,
    read_sha256,
    read_text,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)


class AdmissionSource(StrEnum):
    """``stream``: the main conversation's first ``message_start`` after the release (print
    mode). ``transcript``: the assistant entry answering the released prompt id, with the
    provider's message and request ids (a terminal, R3)."""

    STREAM = "stream"
    TRANSCRIPT = "transcript"


@dataclass(frozen=True, slots=True)
class AdmissionRecord:
    """A provider-originated response start to the released prompt, bound to its transition.

    Only this admits: start-up, ``init``, ``SessionStart``, the release, a terminal write, a
    hook or a self-written transcript entry carrying the prompt id without provider ids, and
    silence never do. ``sequence`` is the launcher record's gap-free sequence number.
    """

    dispatch_id: str
    task_id: str
    engagement_id: str
    codex_thread_id: str | None
    selection_revision: int
    session_id: str
    process: ProcessIncarnation
    prompt_id: str
    prompt_sha256: str
    deadline_at: datetime
    provider_message_id: str
    source: AdmissionSource
    recorded_at: datetime
    sequence: int
    provider_request_id: str | None = None
    transition_id: str | None = None
    context_sha256: str | None = None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "dispatch_id",
            "task_id",
            "engagement_id",
            "codex_thread_id",
            "selection_revision",
            "session_id",
            "process",
            "prompt_id",
            "prompt_sha256",
            "deadline_at",
            "provider_message_id",
            "source",
            "recorded_at",
            "sequence",
            "provider_request_id",
            "transition_id",
            "context_sha256",
        }
    )

    def __post_init__(self) -> None:
        for name in ("dispatch_id", "task_id", "engagement_id", "session_id"):
            check_uuid(getattr(self, name), name)
        check_uuid(self.codex_thread_id, "codex_thread_id", optional=True)
        check_uuid(self.transition_id, "transition_id", optional=True)
        rev = self.selection_revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise ValueError("selection_revision must be an integer of at least 0")
        if not isinstance(self.process, ProcessIncarnation):
            raise ValueError("process must be a ProcessIncarnation")
        for name in ("prompt_id", "provider_message_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-blank string")
        if self.provider_request_id is not None and (
            not isinstance(self.provider_request_id, str) or not self.provider_request_id.strip()
        ):
            raise ValueError("provider_request_id must be a non-blank string or None")
        if not is_sha256(self.prompt_sha256):
            raise ValueError("prompt_sha256 must be a SHA-256 digest")
        if self.context_sha256 is not None and not is_sha256(self.context_sha256):
            raise ValueError("context_sha256 must be a SHA-256 digest or None")
        if (self.transition_id is None) != (self.context_sha256 is None):
            raise ValueError("an activation's admission binds its context digest")
        check_time(self.deadline_at, "deadline_at")
        check_time(self.recorded_at, "recorded_at")
        if not isinstance(self.source, AdmissionSource):
            raise ValueError("source must be an AdmissionSource")
        if self.source is AdmissionSource.TRANSCRIPT and self.provider_request_id is None:
            raise ValueError("a transcript admission carries the provider's request id")
        seq = self.sequence
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError("sequence must be a positive integer")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "dispatch_id": self.dispatch_id,
            "task_id": self.task_id,
            "engagement_id": self.engagement_id,
            "codex_thread_id": self.codex_thread_id,
            "selection_revision": self.selection_revision,
            "session_id": self.session_id,
            "process": self.process.to_dict(),
            "prompt_id": self.prompt_id,
            "prompt_sha256": self.prompt_sha256,
            "deadline_at": format_time(self.deadline_at),
            "provider_message_id": self.provider_message_id,
            "source": self.source.value,
            "recorded_at": format_time(self.recorded_at),
            "sequence": self.sequence,
            "provider_request_id": self.provider_request_id,
            "transition_id": self.transition_id,
            "context_sha256": self.context_sha256,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "admission"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            dispatch_id=read_uuid(document, "dispatch_id", what),
            task_id=read_uuid(document, "task_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            codex_thread_id=read_optional_uuid(document, "codex_thread_id", what),
            selection_revision=read_int(document, "selection_revision", what),
            session_id=read_uuid(document, "session_id", what),
            process=ProcessIncarnation.from_dict(read_object(document, "process", what)),
            prompt_id=read_text(document, "prompt_id", what),
            prompt_sha256=read_sha256(document, "prompt_sha256", what),
            deadline_at=read_time(document, "deadline_at", what),
            provider_message_id=read_text(document, "provider_message_id", what),
            source=read_enum(document, "source", AdmissionSource, what),
            recorded_at=read_time(document, "recorded_at", what),
            sequence=read_int(document, "sequence", what),
            provider_request_id=read_optional_str(document, "provider_request_id", what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            context_sha256=read_optional_sha256(document, "context_sha256", what),
        )
