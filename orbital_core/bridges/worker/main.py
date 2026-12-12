"""``orbital-report``: its command line (R2 section 7.4).

Every command takes ``--task ID`` (else ``ORBITAL_TASK_ID``) and ``--event-id ID`` (else a
fresh one, printed first); ``whoami`` needs neither. Output is NDJSON on standard output.
Exit codes: 0 stored, 1 refused, 2 usage, 4 storage not confirmed.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TextIO

from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.worker import whoami_command
from orbital_core.bridges.worker.report_command import (
    blocker_payload,
    handoff_payload,
    milestone_payload,
    send,
)
from orbital_core.bridges.worker.skill_loaded_command import skill_loaded_payload
from orbital_core.bridges.worker.utils import EXIT_USAGE, UsageError, event_id_from
from orbital_core.bridges.worker.worker_config import task_from

_REPORTS: Mapping[str, tuple[EventKind, Callable[[argparse.Namespace], dict[str, Any]]]] = {
    "milestone": (EventKind.MILESTONE, milestone_payload),
    "blocker": (EventKind.BLOCKER, blocker_payload),
    "handoff": (EventKind.HANDOFF, handoff_payload),
    "skill-loaded": (EventKind.SKILL_LOADED, skill_loaded_payload),
}


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--task", metavar="ID", help="the task (default: $ORBITAL_TASK_ID)")
    common.add_argument(
        "--event-id",
        metavar="ID",
        help="the event's id, to send a report again without a second event "
        "(default: a fresh one, printed first)",
    )
    parser = argparse.ArgumentParser(
        prog="orbital-report",
        description="Report to ORBITAL from a task's commands, through the executor's "
        "worker socket.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("whoami", parents=[common], help="the capability's task and time left")
    milestone = commands.add_parser("milestone", parents=[common], help="progress")
    milestone.add_argument("--activity", required=True, metavar="A")
    milestone.add_argument("--summary", required=True, metavar="S")
    milestone.add_argument("--changed", action="append", metavar="PATH")
    milestone.add_argument("--check", action="append", metavar="NAME=OUTCOME")
    milestone.add_argument("--next", metavar="N")
    blocker = commands.add_parser("blocker", parents=[common], help="a blocker")
    blocker.add_argument("--activity", required=True, metavar="A")
    blocker.add_argument("--blocked-by", required=True, metavar="B")
    blocker.add_argument("--next", metavar="N")
    handoff = commands.add_parser(
        "handoff", parents=[common], help="hand-off evidence and the objective statement"
    )
    handoff.add_argument("--summary", required=True, metavar="S")
    handoff.add_argument("--file", action="append", metavar="PATH")
    handoff.add_argument("--check", action="append", metavar="NAME=OUTCOME")
    objective = handoff.add_mutually_exclusive_group()
    objective.add_argument("--objective-met", action="store_true")
    objective.add_argument("--objective-unmet", metavar="REASON")
    skill = commands.add_parser(
        "skill-loaded", parents=[common], help="the skill revision the worker loaded"
    )
    skill.add_argument("--skill", required=True, metavar="NAME")
    skill.add_argument("--revision", required=True, metavar="REV")
    skill.add_argument("--install-id", required=True, metavar="ID")
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    stream: TextIO | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    environment = os.environ if env is None else env
    try:
        if args.command == "whoami":
            return whoami_command.run(environment, stream)
        kind, build = _REPORTS[args.command]
        task_id = task_from(args.task, environment)
        event_id = event_id_from(args.event_id)
        return send(
            kind,
            build(args),
            task_id=task_id,
            event_id=event_id,
            env=environment,
            stream=stream,
        )
    except UsageError as exc:
        print(f"orbital-report {args.command}: {exc}", file=sys.stderr)
        return EXIT_USAGE
