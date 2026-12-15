"""``orbital-bridge events TASK_ID [--after SEQ] [--follow] [--until actionable|settled]
[--max-wait S]``: read a task's events (plan R2 sections 7.1, 7.4).

It prints one NDJSON line per event, ``{"type": "event", ...the envelope...,
"client_received_at"}``: the envelope as the host keeps it (its ``received_at`` is the
executor's receipt) and this client's UTC clock when the page arrived. It ends with
``{"type": "summary", "task_id", "next_after", "task_status", "settled", "reports_state",
"actionable", "host_instance_id", "gaps"}``; read on with ``--after`` set to its ``next_after``.
A failure prints ``{"type": "error", "status", "error"}`` first, and the summary only if a read
succeeded. Exit codes: 0 read; 4 a communication error; 5 refused, ``capability_missing``
included when the host service offers no events (``events.v1``, asked once a read is answered
``404``).

Without ``--follow`` it reads once, the host waiting up to ``--max-wait`` seconds (default 0,
at most 25) for an actionable event: a question, a blocker or the settlement. ``--follow`` reads
on from its own cursor until an actionable event (``--until actionable``, the default) or the
task's settlement (``--until settled``), until the task's stream ends, or until ``--max-wait``
(default 25 s) has passed, retrying a transient failure each second. Reading never changes the
task.

A cursor whose events the host no longer holds (``410 cursor_expired``, once the task's record
is reduced to its tombstone) is read again once from the recovery cursor the host names, and
the expired range is reported among the summary's ``gaps``; a second ``cursor_expired`` is the
error (5). A host restart while ``--follow`` reads keeps its cursor, since the events are kept:
it is noted on standard error, and the summary's ``host_instance_id`` is the last read's (plan
R2 section 6.6).
"""

from __future__ import annotations

import argparse
import math
import os
import sys

from orbital_core.bridges.cli.utils import (
    EXIT_SUCCEEDED,
    add_client_options,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.client.session_client import EventFollow
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS, EventPage
from orbital_core.bridges.models.utils import format_time, is_task_id, utc_now

UNTIL_ACTIONABLE = "actionable"
UNTIL_SETTLED = "settled"


class EventsCommand:
    """Read a task's events, once or following them."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "events",
            allow_abbrev=False,
            help="read a delegated task's events",
            description="Print the task's events after a cursor as NDJSON, then a summary "
            "with the cursor to read on from. --follow reads on until an actionable event (or "
            "the task's settlement) or until the wait ends. Reading never changes the task.",
        )
        parser.add_argument("task_id", metavar="TASK_ID", help="the id delegate printed")
        parser.add_argument(
            "--after",
            type=int,
            default=0,
            metavar="SEQ",
            help="print the events after this sequence number (default 0: from the first); "
            "read on with the last summary's next_after",
        )
        parser.add_argument(
            "--follow",
            action="store_true",
            help="read on until --until is met, the task's events end or --max-wait passes",
        )
        parser.add_argument(
            "--until",
            choices=(UNTIL_ACTIONABLE, UNTIL_SETTLED),
            default=None,
            help="with --follow: stop at the first actionable event (a question, a blocker or "
            "the settlement; the default) or once the task is settled",
        )
        parser.add_argument(
            "--max-wait",
            type=float,
            default=None,
            metavar="SECONDS",
            help="with --follow, how long to read on (default 25); otherwise how long the "
            "one read waits for an actionable event (default 0, at most 25)",
        )
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        if not is_task_id(args.task_id):
            return usage_error("TASK_ID must be a canonical, lowercase UUID version 4")
        if args.after < 0:
            return usage_error("--after must be at least 0")
        if args.until is not None and not args.follow:
            return usage_error("--until needs --follow")
        max_wait = args.max_wait
        if max_wait is None:
            max_wait = float(MAX_WAIT_SECONDS) if args.follow else 0.0
        if not math.isfinite(max_wait) or max_wait < 0:
            return usage_error("--max-wait must be a non-negative number")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        if args.follow:
            return _finish(
                client.follow_events(
                    args.task_id,
                    _print_events,
                    after=args.after,
                    until_settled=args.until == UNTIL_SETTLED,
                    max_wait_seconds=max_wait,
                )
            )
        found = client.events(
            args.task_id, after=args.after, wait=min(max_wait, float(MAX_WAIT_SECONDS))
        )
        if isinstance(found, ErrorDetail):
            return _finish(EventFollow(args.task_id, None, args.after, (), (), found))
        _print_events(found)
        return _finish(
            EventFollow(
                args.task_id,
                found,
                found.next_after,
                found.actionable,
                found.gaps,
                None,
                (found.host_instance_id,),
            )
        )


def _print_events(page: EventPage) -> None:
    """Print *page*'s events, each with this client's clock when the page arrived."""
    received = format_time(utc_now())
    for event in page.events:
        print_json({"type": "event", **event.to_dict(), "client_received_at": received})


def _finish(read: EventFollow) -> int:
    """Print the error that ended the read, if any, then the summary, if a read succeeded;
    return the exit code: 0 read, otherwise the error's (4 communication, 5 rejected). A host
    restart the reads met is noted on standard error first."""
    _note_restarts(read)
    error = read.error
    if error is not None:
        print_json({"type": "error", "status": error.code.category.value, "error": error.to_dict()})
    page = read.page
    if page is not None:
        print_json(
            {
                "type": "summary",
                "task_id": read.task_id,
                "next_after": read.next_after,
                "task_status": page.task_status.value,
                "settled": page.settled,
                "reports_state": page.reports_state.value,
                "actionable": list(read.actionable),
                "host_instance_id": page.host_instance_id,
                "gaps": [[first, last] for first, last in read.gaps],
            }
        )
    return EXIT_SUCCEEDED if error is None else exit_code_for(error.code.category)


def _note_restarts(read: EventFollow) -> None:
    """Say on standard error that the host service restarted while the events were read (plan
    R2 section 6.6): its events are kept, and the read went on from its cursor."""
    if len(read.host_instances) > 1:
        print(
            f"orbital-bridge: note: the host service restarted while task {read.task_id}'s "
            f"events were read (host instance {', then '.join(read.host_instances)}); its "
            "events are kept, and the read went on from its cursor.",
            file=sys.stderr,
        )
