"""``orbital-control events TASK_ID [--after SEQ] [--follow] [--json]``: a task's events, read
through the operator socket (plan R2 sections 7.1, 7.4).

``GET /v2/tasks/<id>/events`` is read page after page from ``--after`` until every event is
read. Each event is shown as its sequence number, its time, its kind, its origin and class,
``late`` when it was ingested after its window, ``compacted`` when its payload is its summary
(its text replaced by the body's digest, size and receipt), and its payload (``key=value``,
sorted); then the task's status, its reporting state and the cursor to read on from.
``--follow`` reads on, each read waiting up to 2 s so that a milestone shows soon after it
arrives, until the task's events end: the task settled, its reports final and every event read.
``--json`` prints each page that holds events, and the last, as the host answers it. Reading
changes nothing.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.models.event_page import MAX_PAGE_EVENTS, TASK_EVENTS
from orbital_core.bridges.models.task_record import ReportsState
from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.utils import V2_TASKS_PATH, join_path
from orbital_core.control.control_client import ControlError
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json

FOLLOW_WAIT_SECONDS = 2
"""How long each ``--follow`` read waits once every event is read: the host holds
events that are not actionable until its wait ends (D7), and you are watching."""

FOLLOW_PAUSE_SECONDS = 1.0
"""``--follow`` reads at most once a second while nothing arrives."""


def register(commands: Any) -> None:
    parser = commands.add_parser("events", help="a task's events, read through the host")
    parser.add_argument("task_id", metavar="TASK_ID")
    parser.add_argument(
        "--after",
        metavar="SEQ",
        type=int,
        default=0,
        help="show the events after this sequence number (default 0: from the first)",
    )
    parser.add_argument("--follow", action="store_true", help="read on until the task's events end")
    parser.add_argument("--json", action="store_true", help="print each page as JSON")
    parser.set_defaults(run=run_events)


def run_events(args: argparse.Namespace, context: CommandContext) -> int:
    if not is_task_id(args.task_id):
        raise ControlError(f"TASK_ID must be a task id, not {args.task_id!r}")
    if args.after < 0:
        raise ControlError("--after must be at least 0")
    path = join_path(V2_TASKS_PATH, args.task_id, TASK_EVENTS)
    after = args.after
    wait = 0
    while True:
        began = time.monotonic()
        page = context.client.get(path, {"after": after, "limit": MAX_PAGE_EVENTS, "wait": wait})
        events = [item for item in page.get("events") or [] if isinstance(item, Mapping)]
        following = page.get("next_after")
        if not isinstance(following, int) or following < after:
            raise ControlError(f"the host's page has no usable next_after ({following!r})")
        after = following
        latest = page.get("latest_seq")
        caught_up = not events or not isinstance(latest, int) or after >= latest
        done = caught_up and (not args.follow or _ended(page))
        if args.json:
            if events or done:
                print_json(page, context.out)
        else:
            for event in events:
                context.say(render_event(event))
        if done:
            break
        if caught_up:
            wait = FOLLOW_WAIT_SECONDS
            pause = began + FOLLOW_PAUSE_SECONDS - time.monotonic()
            if not events and pause > 0:
                time.sleep(pause)
    if not args.json:
        for line in render_summary(page):
            context.say(line)
    return EXIT_SUCCEEDED


def _ended(page: Mapping[str, Any]) -> bool:
    """Whether the task's events have ended: settled, its reports final."""
    return page.get("settled") is True and page.get("reports_state") not in (
        None,
        ReportsState.PENDING.value,
    )


def render_event(event: Mapping[str, Any]) -> str:
    """One event: sequence, time, kind, origin and class, ``late`` and ``compacted``, then its
    payload."""
    payload = event.get("payload")
    parts = [
        str(event.get("seq")),
        str(event.get("at")),
        str(event.get("kind")),
        f"{event.get('origin')}/{event.get('class')}",
    ]
    if event.get("late"):
        parts.append("late")
    if event.get("compacted"):
        parts.append("compacted")
    if isinstance(payload, Mapping) and payload:
        parts.append(_pairs(payload))
    return "  ".join(parts)


def render_summary(page: Mapping[str, Any]) -> list[str]:
    """Where the task's events are: its status, its reporting state and the next cursor."""
    lines = [
        f"task {page.get('task_id')}: {page.get('task_status')}"
        f"{', settled' if page.get('settled') else ''}, reports {page.get('reports_state')}",
        f"  events {page.get('earliest_retained_seq')} to {page.get('latest_seq')}; read on "
        f"with --after {page.get('next_after')}; host instance {page.get('host_instance_id')}",
    ]
    gaps = page.get("gaps") or []
    if gaps:
        lines.append(
            "  missing: "
            + ", ".join(
                f"{gap[0]} to {gap[1]}" for gap in gaps if isinstance(gap, list) and len(gap) == 2
            )
        )
    return lines


def _pairs(detail: Mapping[str, Any]) -> str:
    """The payload as sorted ``key=value`` pairs, a value other than text as compact JSON."""
    return " ".join(
        f"{key}={value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))}"
        for key, value in sorted(detail.items())
    )
