"""``orbital-report``: its command line (R2 section 7.4).

Every command takes ``--task ID`` (else ``ORBITAL_TASK_ID``) and ``--event-id ID`` (else a
fresh one, printed first); ``whoami`` needs neither, and ``wait-reply`` creates no event.
Output is NDJSON on standard output. Exit codes: 0 stored (for ``question --wait`` and
``wait-reply``, the reply received), 1 refused, 2 usage, 4 storage not confirmed, 6 no reply
before the wait or the deadline ended.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TextIO

from orbital_core.bridges.models.event_kind import EventKind
from orbital_core.bridges.worker import question_command, whoami_command
from orbital_core.bridges.worker.question_command import DEFAULT_WAIT_SECONDS
from orbital_core.bridges.worker.reply_used_command import reply_used_payload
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
    "reply-used": (EventKind.REPLY_USED, reply_used_payload),
    "handoff": (EventKind.HANDOFF, handoff_payload),
    "skill-loaded": (EventKind.SKILL_LOADED, skill_loaded_payload),
}

MAX_WAIT_DIGITS = 9
"""``--wait`` takes whole seconds, at most nine digits: the task's deadline ends any wait
long before."""


def _seconds(text: str) -> int:
    """``--wait S``: whole seconds, 0 or more."""
    if not (text.isascii() and text.isdigit()) or len(text) > MAX_WAIT_DIGITS:
        raise argparse.ArgumentTypeError(f"takes whole seconds, 0 or more, not {text!r}")
    return int(text)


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
    question = commands.add_parser(
        "question",
        parents=[common],
        help="a question for the coordinator; with --wait, its reply, printed and acknowledged",
    )
    question.add_argument("--text", required=True, metavar="Q")
    question.add_argument("--option", action="append", metavar="O")
    question.add_argument("--context", metavar="C")
    question.add_argument(
        "--wait",
        type=_seconds,
        metavar="S",
        help="then wait up to S seconds, never past the deadline, for the reply",
    )
    wait_reply = commands.add_parser(
        "wait-reply", parents=[common], help="wait again for the reply to a question"
    )
    wait_reply.add_argument("--question", required=True, metavar="EVENT_ID")
    wait_reply.add_argument(
        "--wait",
        type=_seconds,
        default=DEFAULT_WAIT_SECONDS,
        metavar="S",
        help=f"wait up to S seconds, never past the deadline (default {DEFAULT_WAIT_SECONDS}; "
        "0 asks once)",
    )
    used = commands.add_parser(
        "reply-used", parents=[common], help="the statement that a reply was used, and how"
    )
    used.add_argument("--reply", required=True, metavar="REPLY_ID")
    used.add_argument("--summary", required=True, metavar="S")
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
        task_id = task_from(args.task, environment)
        if args.command == "wait-reply":
            return question_command.wait_reply(
                task_id,
                question_command.question_id_from(args.question),
                seconds=args.wait,
                env=environment,
                stream=stream,
            )
        event_id = event_id_from(args.event_id)
        if args.command == "question":
            return question_command.ask(
                question_command.question_payload(args.text, args.option, args.context),
                task_id=task_id,
                event_id=event_id,
                wait=args.wait,
                env=environment,
                stream=stream,
            )
        kind, build = _REPORTS[args.command]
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
