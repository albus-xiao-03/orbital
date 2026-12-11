"""``orbital-bridge task TASK_ID [--max-wait S]``: read a task's record (plan R1a 7.5).

It prints the host's record of the task as one JSON object: its status, its response or error,
its session and revision, its dispatch and its delivery. ``--max-wait`` waits for it to settle
(default 0: one read); stopping waiting never cancels the task. A read that shows the task
settled deletes its retry record, if ``delegate`` kept one here (plan R2 section 6.7).
"""

from __future__ import annotations

import argparse
import math
import os

from orbital_core.bridges.cli.utils import (
    add_client_options,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.models.utils import is_task_id


class TaskCommand:
    """Read a task's record, waiting up to ``--max-wait`` for it to settle."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "task",
            allow_abbrev=False,
            help="read a delegated task's record",
            description="Print the host's record of the task, waiting until it settles or "
            "the wait budget runs out. Stopping waiting never cancels the task.",
        )
        parser.add_argument("task_id", metavar="TASK_ID", help="the id delegate printed")
        parser.add_argument(
            "--max-wait",
            type=float,
            default=0.0,
            metavar="SECONDS",
            help="how long to wait for the task to settle (default 0: one read)",
        )
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        if not is_task_id(args.task_id):
            return usage_error("TASK_ID must be a canonical, lowercase UUID version 4")
        if not math.isfinite(args.max_wait) or args.max_wait < 0:
            return usage_error("--max-wait must be a non-negative number")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        outcome = client.task(args.task_id, max_wait_seconds=args.max_wait)
        print_json(outcome.to_dict())
        return exit_code_for(outcome.status)
