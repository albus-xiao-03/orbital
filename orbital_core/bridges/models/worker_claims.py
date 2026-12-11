"""What the worker claimed about a task, from its admitted reports (R2 section 6.5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.objective_statement import ObjectiveStatement
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    check_uuid,
    read_bool,
    read_enum,
    read_int,
    read_optional_str,
    read_optional_uuid,
    require_exact_keys,
    require_object,
)


@dataclass(frozen=True, slots=True)
class WorkerClaims:
    """The worker's claims, computed from the reports admitted before the reporting cutoff.

    They are the worker's own statements, never the outcome: the launcher's ``result``
    record settles a task (``executor_report``), and reply receipts are separate fields. The
    claims are provisional until the task's ``events.reports_state`` is ``complete``.

    * ``reports``: the worker reports admitted before the cutoff.
    * ``questions``, ``open_questions``: the questions asked, and those left without a reply.
    * ``handoff_event_id``: the ``handoff`` report the objective and reason come from.
    * ``completion_claimed``: whether the worker claimed the task complete.
    * ``objective``, ``reason``: the handoff's statement; ``not_stated`` without a handoff.
    """

    reports: int
    questions: int
    open_questions: int
    handoff_event_id: str | None
    completion_claimed: bool
    objective: ObjectiveStatement
    reason: str | None

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "reports",
            "questions",
            "open_questions",
            "handoff_event_id",
            "completion_claimed",
            "objective",
            "reason",
        }
    )

    def __post_init__(self) -> None:
        for name in ("reports", "questions", "open_questions"):
            check_non_negative_int(getattr(self, name), f"worker_claims.{name}")
        if self.open_questions > self.questions:
            raise ValueError("worker_claims.open_questions cannot exceed its questions")
        check_uuid(self.handoff_event_id, "worker_claims.handoff_event_id", optional=True)
        if not isinstance(self.completion_claimed, bool):
            raise ValueError("worker_claims.completion_claimed must be a boolean")
        if not isinstance(self.objective, ObjectiveStatement):
            raise ValueError("worker_claims.objective must be an ObjectiveStatement")
        if self.reason is not None and not isinstance(self.reason, str):
            raise ValueError("worker_claims.reason must be a string or None")
        if self.handoff_event_id is None and (
            self.objective is not ObjectiveStatement.NOT_STATED or self.reason is not None
        ):
            raise ValueError("an objective statement and its reason come from a handoff report")

    def to_dict(self) -> dict[str, Any]:
        """Wire form."""
        return {
            "reports": self.reports,
            "questions": self.questions,
            "open_questions": self.open_questions,
            "handoff_event_id": self.handoff_event_id,
            "completion_claimed": self.completion_claimed,
            "objective": self.objective.value,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, value: object) -> Self:
        """Strictly parse the wire form."""
        what = "worker_claims"
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        return cls(
            reports=read_int(document, "reports", what),
            questions=read_int(document, "questions", what),
            open_questions=read_int(document, "open_questions", what),
            handoff_event_id=read_optional_uuid(document, "handoff_event_id", what),
            completion_claimed=read_bool(document, "completion_claimed", what),
            objective=read_enum(document, "objective", ObjectiveStatement, what),
            reason=read_optional_str(document, "reason", what),
        )
