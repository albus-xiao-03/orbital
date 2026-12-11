"""One dispatch's authority, as the host sends it to the launcher and the executor (§8.2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.utils import (
    check_time,
    check_uuid,
    format_time,
    is_sha256,
    read_bool,
    read_enum,
    read_int,
    read_optional_sha256,
    read_optional_str,
    read_optional_uuid,
    read_sha256,
    read_time,
    read_uuid,
    require_exact_keys,
    require_object,
)
from orbital_core.bridges.models.worker_skill_mode import WorkerSkillMode


class LaunchMode(StrEnum):
    """``print``: ``claude -p`` with stream-json output (R1a). ``terminal``: R3's PTY."""

    PRINT = "print"
    TERMINAL = "terminal"


@dataclass(frozen=True, slots=True)
class DispatchGrant:
    """The binding a dispatch carries: what the launcher may start and the exec service run.

    ``fresh_session`` starts the target with ``--session-id`` (a creation), otherwise with
    ``--resume``. For an activation (a creation, switch, return or adoption) the signed
    decision travels with it, as base64 of the exact bytes and the armored signature, so the
    launcher verifies it itself before starting anything (section 6.4). ``deadline_at`` is
    the canonical deadline; the launcher and the exec service enforce it by their own time
    bounds. ``exec_token_sha256`` is the digest of the per-dispatch exec token, which the
    host gives the launcher and announces to the executor.

    From R2, a grant to a launcher that reports a worker skill carries four more fields (R2
    section 7.2), all four or none: ``worker_reports`` (whether the worker may report),
    ``worker_skill`` (the task's mode), and the engagement's registered worker skill,
    ``engagement_skill_install_id`` and its ``plugin_dir`` (``None`` when none is
    registered). A grant without them is R1a's, and reads as before.
    """

    dispatch_id: str
    task_id: str
    engagement_id: str
    codex_thread_id: str | None
    session_id: str
    fresh_session: bool
    selection_revision: int
    prompt_sha256: str
    prompt_bytes: int
    deadline_at: datetime
    exec_token_sha256: str
    mode: LaunchMode = LaunchMode.PRINT
    transition_id: str | None = None
    context_sha256: str | None = None
    decision: str | None = None
    signature: str | None = None
    worker_reports: bool | None = None
    worker_skill: WorkerSkillMode | None = None
    engagement_skill_install_id: str | None = None
    plugin_dir: str | None = None

    SKILL_KEYS: ClassVar[frozenset[str]] = frozenset(
        {"worker_reports", "worker_skill", "engagement_skill_install_id", "plugin_dir"}
    )
    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "dispatch_id",
            "task_id",
            "engagement_id",
            "codex_thread_id",
            "session_id",
            "fresh_session",
            "selection_revision",
            "prompt_sha256",
            "prompt_bytes",
            "deadline_at",
            "exec_token_sha256",
            "mode",
            "transition_id",
            "context_sha256",
            "decision",
            "signature",
        }
    )

    def __post_init__(self) -> None:
        for name in ("dispatch_id", "task_id", "engagement_id", "session_id"):
            check_uuid(getattr(self, name), name)
        check_uuid(self.codex_thread_id, "codex_thread_id", optional=True)
        check_uuid(self.transition_id, "transition_id", optional=True)
        if not isinstance(self.fresh_session, bool):
            raise ValueError("fresh_session must be a boolean")
        rev = self.selection_revision
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise ValueError("selection_revision must be an integer of at least 0")
        for name in ("prompt_sha256", "exec_token_sha256"):
            if not is_sha256(getattr(self, name)):
                raise ValueError(f"{name} must be a SHA-256 digest")
        size = self.prompt_bytes
        if isinstance(size, bool) or not isinstance(size, int) or size < 1:
            raise ValueError("prompt_bytes must be a positive integer")
        check_time(self.deadline_at, "deadline_at")
        if not isinstance(self.mode, LaunchMode):
            raise ValueError("mode must be a LaunchMode")
        activation = self.transition_id is not None
        if activation != (self.decision is not None) or activation != (self.signature is not None):
            raise ValueError("an activation carries its transition, decision and signature")
        if activation and not is_sha256(self.context_sha256):
            raise ValueError("an activation carries its authorized context's digest")
        if self.fresh_session and not activation:
            raise ValueError("only an approved creation starts a fresh session")
        self._check_skill_fields()

    def _check_skill_fields(self) -> None:
        if self.worker_reports is None:
            if (
                self.worker_skill is not None
                or self.engagement_skill_install_id is not None
                or self.plugin_dir is not None
            ):
                raise ValueError("a grant carries its worker skill fields all four or none")
            return
        if not isinstance(self.worker_reports, bool):
            raise ValueError("worker_reports must be a boolean")
        if not isinstance(self.worker_skill, WorkerSkillMode):
            raise ValueError("worker_skill must be a WorkerSkillMode")
        check_uuid(self.engagement_skill_install_id, "engagement_skill_install_id", optional=True)
        directory = self.plugin_dir
        if (directory is None) != (self.engagement_skill_install_id is None):
            raise ValueError("a registered worker skill comes with its plugin directory")
        if directory is not None and (not isinstance(directory, str) or not directory):
            raise ValueError("plugin_dir must be a non-empty string or None")

    @property
    def carries_skill_fields(self) -> bool:
        """``True`` for a grant in R2's form (the four worker skill fields)."""
        return self.worker_reports is not None

    @property
    def is_activation(self) -> bool:
        """``True`` for the first task of an approved transition."""
        return self.transition_id is not None

    def to_dict(self) -> dict[str, Any]:
        """Wire form: R1a's keys, and the four worker skill fields when it carries them."""
        document = self._r1a_dict()
        if self.carries_skill_fields:
            document.update(
                {
                    "worker_reports": self.worker_reports,
                    "worker_skill": None if self.worker_skill is None else self.worker_skill.value,
                    "engagement_skill_install_id": self.engagement_skill_install_id,
                    "plugin_dir": self.plugin_dir,
                }
            )
        return document

    def _r1a_dict(self) -> dict[str, Any]:
        return {
            "dispatch_id": self.dispatch_id,
            "task_id": self.task_id,
            "engagement_id": self.engagement_id,
            "codex_thread_id": self.codex_thread_id,
            "session_id": self.session_id,
            "fresh_session": self.fresh_session,
            "selection_revision": self.selection_revision,
            "prompt_sha256": self.prompt_sha256,
            "prompt_bytes": self.prompt_bytes,
            "deadline_at": format_time(self.deadline_at),
            "exec_token_sha256": self.exec_token_sha256,
            "mode": self.mode.value,
            "transition_id": self.transition_id,
            "context_sha256": self.context_sha256,
            "decision": self.decision,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "dispatch"
        document = require_object(value, what)
        skill = document.keys() >= cls.SKILL_KEYS
        require_exact_keys(document, cls.KEYS | cls.SKILL_KEYS if skill else cls.KEYS, what)
        return cls(
            dispatch_id=read_uuid(document, "dispatch_id", what),
            task_id=read_uuid(document, "task_id", what),
            engagement_id=read_uuid(document, "engagement_id", what),
            codex_thread_id=read_optional_uuid(document, "codex_thread_id", what),
            session_id=read_uuid(document, "session_id", what),
            fresh_session=read_bool(document, "fresh_session", what),
            selection_revision=read_int(document, "selection_revision", what),
            prompt_sha256=read_sha256(document, "prompt_sha256", what),
            prompt_bytes=read_int(document, "prompt_bytes", what),
            deadline_at=read_time(document, "deadline_at", what),
            exec_token_sha256=read_sha256(document, "exec_token_sha256", what),
            mode=read_enum(document, "mode", LaunchMode, what),
            transition_id=read_optional_uuid(document, "transition_id", what),
            context_sha256=read_optional_sha256(document, "context_sha256", what),
            decision=read_optional_str(document, "decision", what),
            signature=read_optional_str(document, "signature", what),
            worker_reports=read_bool(document, "worker_reports", what) if skill else None,
            worker_skill=read_enum(document, "worker_skill", WorkerSkillMode, what)
            if skill
            else None,
            engagement_skill_install_id=read_optional_uuid(
                document, "engagement_skill_install_id", what
            )
            if skill
            else None,
            plugin_dir=read_optional_str(document, "plugin_dir", what) if skill else None,
        )
