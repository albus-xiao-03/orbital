"""The host's reader of the executor's progress stream (R2 section 6.2).

Milestones travel apart from everything a coordinator may act on: ``GET /x1/progress`` is read by
a thread of its own, from ``ORBITAL_EXECUTOR_PROGRESS_URL`` (the executor link's address unless
set), so a backlog of progress delays no control event, no command and no settlement. The
progress cursor may lag while the state stream keeps up; a task's reports are complete only once
both cursors have reached its final sequence.
"""

from __future__ import annotations

from urllib.parse import urlencode

from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.models.event_page import (
    EXECUTOR_PROGRESS_PATH,
    MAX_PAGE_EVENTS,
    MAX_WAIT_SECONDS,
)
from orbital_core.host.executor_link import ExecutorStream


class ProgressRelay(ExecutorStream):
    """The executor's progress events (milestones), read from ``GET /x1/progress``."""

    stream = EventClass.PROGRESS
    thread_name = "orbital-host-progress"

    def path(self, after: int) -> str:
        query = [
            ("after", str(after)),
            ("limit", str(MAX_PAGE_EVENTS)),
            ("wait", str(MAX_WAIT_SECONDS)),
        ]
        return f"{EXECUTOR_PROGRESS_PATH}?{urlencode(query)}"
