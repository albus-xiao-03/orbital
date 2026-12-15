"""One page of a task's events, as ``GET /v2/tasks/<id>/events`` answers (R2 section 7.1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Self

from orbital_core.bridges.models.task_event import TaskEvent, check_event_id
from orbital_core.bridges.models.task_record import ReportsState
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import (
    check_non_negative_int,
    is_task_id,
    read_bool,
    read_enum,
    read_int,
    read_list,
    read_str,
    require_exact_keys,
    require_object,
)

MAX_PAGE_EVENTS = 500
"""``limit``'s ceiling; its default is 100."""

DEFAULT_PAGE_EVENTS = 100

MAX_WAIT_SECONDS = 25
"""A read's long-poll ceiling (D7)."""

EXECUTOR_PROGRESS_PATH = "/x1/progress"
"""The executor's progress stream (section 6.2), read in pages of this shape and limits."""

TASK_EVENTS = "events"
"""A task's events under its path, ``/v2/tasks/<id>/events``, at the agent gateway and the
operator socket (section 7.1)."""


def _ranges(value: object, what: str) -> tuple[tuple[int, int], ...]:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list of [first, last] ranges")
    ranges: list[tuple[int, int]] = []
    for index, item in enumerate(value):
        if (
            not isinstance(item, list)
            or len(item) != 2
            or not all(isinstance(n, int) and not isinstance(n, bool) for n in item)
        ):
            raise ValueError(f"{what}[{index}] must be [first, last]")
        ranges.append((item[0], item[1]))
    return tuple(ranges)


@dataclass(frozen=True, slots=True)
class EventPage:
    """The events after a cursor, at most ``limit``, in ``seq`` order, and where the stream is.

    * ``next_after``: the cursor for the next read, the last returned ``seq``; when nothing
      was returned, the read's own cursor, moved past the gaps that follow it.
    * ``earliest_retained_seq``, ``latest_seq``: the task's sequence range at the host; a read
      from below ``earliest_retained_seq`` - 1 is ``410 cursor_expired`` (section 6.6).
    * ``gaps``: the ``seq`` ranges between the read's cursor and ``next_after`` that the host
      no longer holds: events its retention deleted, or pruned on their arrival (section 6.6).
    * ``task_status``, ``settled``, ``reports_state``: the task's outcome and reporting state,
      apart (section 6.2).
    * ``actionable``: the ids of the returned events whose kind is actionable (D7).
    * ``host_instance_id``: changes when the host service restarted (section 6.6).
    """

    task_id: str
    host_instance_id: str
    events: tuple[TaskEvent, ...]
    next_after: int
    earliest_retained_seq: int
    latest_seq: int
    gaps: tuple[tuple[int, int], ...]
    task_status: TaskStatus
    settled: bool
    reports_state: ReportsState
    actionable: tuple[str, ...]

    KEYS: ClassVar[frozenset[str]] = frozenset(
        {
            "task_id",
            "host_instance_id",
            "events",
            "next_after",
            "earliest_retained_seq",
            "latest_seq",
            "gaps",
            "task_status",
            "settled",
            "reports_state",
            "actionable",
        }
    )

    def __post_init__(self) -> None:
        if not is_task_id(self.task_id):
            raise ValueError("page.task_id must be a task id")
        if not isinstance(self.host_instance_id, str) or not self.host_instance_id:
            raise ValueError("page.host_instance_id must be a non-empty string")
        for name in ("next_after", "earliest_retained_seq", "latest_seq"):
            check_non_negative_int(getattr(self, name), f"page.{name}")
        if not isinstance(self.task_status, TaskStatus):
            raise ValueError("page.task_status must be a TaskStatus")
        if not isinstance(self.settled, bool):
            raise ValueError("page.settled must be a boolean")
        if not isinstance(self.reports_state, ReportsState):
            raise ValueError("page.reports_state must be a ReportsState")
        if len(self.events) > MAX_PAGE_EVENTS:
            raise ValueError(f"a page holds at most {MAX_PAGE_EVENTS} events")
        previous = 0
        for event in self.events:
            if not isinstance(event, TaskEvent) or event.task_id != self.task_id:
                raise ValueError("a page holds only its own task's events")
            if event.seq <= previous:
                raise ValueError("a page's events are in ascending seq order")
            previous = event.seq
        if self.events and self.next_after != self.events[-1].seq:
            raise ValueError("page.next_after is the last returned seq")
        if self.next_after > self.latest_seq:
            raise ValueError("page.next_after cannot pass page.latest_seq")
        low = 0
        for first, last in self.gaps:
            if not low < first <= last:
                raise ValueError("page.gaps holds ascending, disjoint [first, last] ranges")
            low = last
        for event_id in self.actionable:
            check_event_id(event_id, "page.actionable[]")
        expected = tuple(event.event_id for event in self.events if event.actionable)
        if self.actionable != expected:
            raise ValueError("page.actionable lists exactly the returned actionable events")

    def to_dict(self) -> dict[str, Any]:
        """Wire form (section 7.1)."""
        return {
            "task_id": self.task_id,
            "host_instance_id": self.host_instance_id,
            "events": [event.to_dict() for event in self.events],
            "next_after": self.next_after,
            "earliest_retained_seq": self.earliest_retained_seq,
            "latest_seq": self.latest_seq,
            "gaps": [[first, last] for first, last in self.gaps],
            "task_status": self.task_status.value,
            "settled": self.settled,
            "reports_state": self.reports_state.value,
            "actionable": list(self.actionable),
        }

    @classmethod
    def from_dict(cls, value: object, what: str = "page") -> Self:
        """Parse the wire form; every key is required and no other is accepted."""
        document = require_object(value, what)
        require_exact_keys(document, cls.KEYS, what)
        events = tuple(
            TaskEvent.from_dict(item, f"{what}.events[{index}]")
            for index, item in enumerate(read_list(document, "events", what))
        )
        actionable = read_list(document, "actionable", what)
        if not all(isinstance(item, str) for item in actionable):
            raise ValueError(f"{what}.actionable must be a list of event ids")
        return cls(
            task_id=read_str(document, "task_id", what),
            host_instance_id=read_str(document, "host_instance_id", what),
            events=events,
            next_after=read_int(document, "next_after", what),
            earliest_retained_seq=read_int(document, "earliest_retained_seq", what),
            latest_seq=read_int(document, "latest_seq", what),
            gaps=_ranges(document["gaps"], f"{what}.gaps"),
            task_status=read_enum(document, "task_status", TaskStatus, what),
            settled=read_bool(document, "settled", what),
            reports_state=read_enum(document, "reports_state", ReportsState, what),
            actionable=tuple(actionable),
        )
