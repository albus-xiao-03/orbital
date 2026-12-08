"""``orbital-bridge delegate``: give the selected session a task (plan R1a 7.5, trace 5.5).

Output is NDJSON. The first line, ``{"task_id": ...}``, is printed before any I/O, so the caller
always learns the task's id; then the host's record of the task (or the refusal); then, while
the command waits (``--max-wait``), the record as it settled or as the wait left it. ``-``
reads the brief from standard input; ``--heredoc`` removes exactly the one newline a
here-document adds before its delimiter.

On a thread-bound engagement the task names ``--task-id``, ``--session`` and ``--revision``,
and the command is the attested form thread C's model emitted::

    orbital-bridge delegate --task-id T --session S --revision N --max-wait 0 - --heredoc <<'D'
    <the brief>
    D

The CLI rebuilds the attested content from its own argument vector and the brief's bytes and
sends it with the task; the host compares its digest with the relay's attestation. Options are
never abbreviated, so what the CLI acts on is exactly what was attested. If the selection has
moved on, the task is refused (``stale_selection``) and runs nowhere.

``--print-delimiter`` prints a fresh delimiter (``ORBITAL_BRIEF_`` and 32 random hex digits), a
fresh task id and the current selection, for writing that command.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from collections.abc import Sequence
from typing import Any

from orbital_core.bridges.cli.utils import (
    EXIT_SUCCEEDED,
    EXIT_USAGE,
    add_client_options,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.client.utils.session_client import (
    TaskOutcome,
    brief_bytes,
    new_delimiter,
    selection_fields,
)
from orbital_core.bridges.models.attestation import AttestedContent
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.utils import is_task_id, is_uuid, new_task_id

STDIN = "-"


class DelegateCommand:
    """Submit a task to the selected session; print NDJSON, the task id first."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "delegate",
            allow_abbrev=False,
            help="give the selected Claude Code session a task (NDJSON, the task id first)",
            description=(
                "Submit a task to the selected session and print NDJSON: the task id first, "
                "then the host's record, then (while waiting) the record as it settles. "
                "'succeeded' means Claude Code reported that it finished; read the response "
                "to judge the work. Continue with 'orbital-bridge task TASK_ID'."
            ),
        )
        parser.add_argument(
            "prompt", nargs="?", metavar="PROMPT", help="the brief; - reads standard input"
        )
        parser.add_argument("--task-id", metavar="ID", help="the task's id (default: a fresh one)")
        parser.add_argument("--session", metavar="S", help="the selected session it is for")
        parser.add_argument("--revision", type=int, metavar="N", help="the selection's revision")
        parser.add_argument(
            "--execution-timeout",
            type=int,
            metavar="SECONDS",
            help="deadline the host enforces (default $ORBITAL_BRIDGE_EXECUTION_TIMEOUT or 1800)",
        )
        parser.add_argument(
            "--max-wait",
            type=float,
            metavar="SECONDS",
            help="how long this command waits; 0 returns straight after submitting "
            "(default: the execution timeout + 60)",
        )
        parser.add_argument(
            "--heredoc",
            action="store_true",
            help="remove the one newline a here-document adds (with -)",
        )
        parser.add_argument(
            "--print-delimiter",
            action="store_true",
            help="print a fresh delimiter, a fresh task id and the current selection",
        )
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        if args.print_delimiter:
            return self._print_delimiter(args)
        problem = _argument_problem(args)
        if problem is not None:
            return usage_error(problem)
        task_id: str = args.task_id or new_task_id()
        print_json({"task_id": task_id})
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return _refuse(task_id, str(exc))
        try:
            if args.prompt == STDIN:
                body = brief_bytes(sys.stdin.buffer.read(), heredoc=args.heredoc)
            else:
                body = str(args.prompt).encode("utf-8")
            prompt = body.decode("utf-8")
        except (OSError, UnicodeError) as exc:
            return _refuse(task_id, f"cannot read the brief: {exc}")
        if not prompt.strip():
            return _refuse(task_id, "the brief is empty")
        timeout = (
            client.config.execution_timeout_seconds
            if args.execution_timeout is None
            else args.execution_timeout
        )
        submission: dict[str, Any] = {
            "task_id": task_id,
            "prompt": prompt,
            "execution_timeout_seconds": timeout,
            "engagement_id": None,
            "thread_hint": client.config.thread_hint,
            "expected_session_id": args.session,
            "expected_selection_revision": args.revision,
            "attested": None,
        }
        attested = attested_content(getattr(args, "argv", None), body, args.prompt == STDIN)
        if attested is not None:
            submission["attested"] = attested.to_dict()
        outcome = client.delegate(submission)
        print_json(outcome.to_dict())
        if outcome.record is not None and not outcome.settled:
            budget = client.config.wait_budget(timeout) if args.max_wait is None else args.max_wait
            if budget > 0:
                outcome = client.task(task_id, max_wait_seconds=budget)
                print_json(outcome.to_dict())
        return exit_code_for(outcome.status)

    def _print_delimiter(self, args: argparse.Namespace) -> int:
        others = [
            name
            for name in ("prompt", "task_id", "session", "revision", "execution_timeout")
            if getattr(args, name) is not None
        ]
        if others or args.heredoc or args.max_wait is not None:
            return usage_error("--print-delimiter takes no brief and no task option")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        snapshot = client.selection()
        if isinstance(snapshot, ErrorDetail):
            print_json({"status": snapshot.code.category.value, "error": snapshot.to_dict()})
            return exit_code_for(snapshot.code.category)
        session, revision = selection_fields(snapshot)
        print_json(
            {
                "delimiter": new_delimiter(),
                "task_id": new_task_id(),
                "session_id": session,
                "revision": revision,
            }
        )
        return EXIT_SUCCEEDED


def _argument_problem(args: argparse.Namespace) -> str | None:
    """What makes the invocation unusable, found before anything is printed or sent."""
    if args.prompt is None:
        return "give the brief as PROMPT, or - to read it from standard input"
    if args.task_id is not None and not is_task_id(args.task_id):
        return "--task-id must be a canonical, lowercase UUID version 4"
    if (args.session is None) != (args.revision is None):
        return "--session and --revision go together"
    if args.session is not None and not is_uuid(args.session):
        return "--session must be a canonical session id"
    if args.revision is not None and args.revision < 0:
        return "--revision cannot be negative"
    if args.heredoc and args.prompt != STDIN:
        return "--heredoc applies to a brief read from standard input (-)"
    if args.execution_timeout is not None and args.execution_timeout < 1:
        return "--execution-timeout must be at least 1"
    if args.max_wait is not None and (not math.isfinite(args.max_wait) or args.max_wait < 0):
        return "--max-wait must be a non-negative number"
    return None


def attested_content(
    argv: Sequence[str] | None, body: bytes, from_stdin: bool
) -> AttestedContent | None:
    """The content of this command as the relay attests it: its tokens after
    ``orbital-bridge`` and, for a brief read from standard input, the brief's bytes. ``None``
    when the invocation is not one the attested form can describe."""
    if argv is None:
        return None
    try:
        return AttestedContent.from_argv(list(argv), body if from_stdin else None)
    except ValueError:
        return None


def _refuse(task_id: str, message: str) -> int:
    """A usage problem found after the task id was printed: one NDJSON error line; nothing
    was sent."""
    print_json(TaskOutcome.failure(task_id, ErrorCode.INVALID_REQUEST, message).to_dict())
    return EXIT_USAGE
