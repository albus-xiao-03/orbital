"""``orbital-bridge reply TASK_ID --question EVENT_ID [--reply-id ID] (- [--heredoc] | --text T |
--file F)`` and ``orbital-bridge reply --print-delimiter``: answer a worker's question (plan R2
sections 6.3, 7.1, 7.4).

Output is NDJSON. The first line, ``{"reply_id": ...}``, is printed before any I/O, so the
caller always learns the reply's id; then one line, the host's answer: ``{"receipt", "event"}``
when the host accepted the reply (``202``), ``{"receipt"}`` when it already held this reply (the
same reply id, task, question and body sent again, in any task state), or the refusal. The
reply is standard input for ``-`` (``--heredoc`` removes exactly the one newline a here-document
adds before its delimiter), the text of ``--text`` or the bytes of ``--file``: non-blank UTF-8
text of at most 64 KiB, whose bytes the host digests as it receives them.

On a thread-bound engagement only the attested form thread C's model emitted is admitted::

    orbital-bridge reply TASK_ID --question EVENT_ID --reply-id R - --heredoc <<'D'
    <the reply>
    D

with ``R`` and ``D`` from ``reply --print-delimiter``, which prints a fresh delimiter
(``ORBITAL_BRIEF_`` and 32 random hex digits) and a fresh reply id, without any I/O. The CLI
rebuilds the attested content from its own argument vector and the reply's bytes and sends it
with the reply; the host's digest covers the task id, ``--question``, ``--reply-id`` and the
reply. Options are never abbreviated, so what the CLI acts on is exactly what was attested.

A reply names no session or revision: its task binds them. A reply to a task that has settled
is refused ``task_settled`` and delivered nowhere; the task's work is carried on by a
follow-up, ``orbital-bridge delegate --follow-up-of TASK_ID``. A reply whose outcome is unknown
(exit 4) is never sent again by this command: running the same command again, with the same
``--reply-id`` and reply, returns the original's receipt when the host holds it.

A reply that contains the coordinator credential this CLI holds is refused before it is sent
(``payload_contains_credential``, exit 5); the host refuses a reply that carries any
credential it holds the same way, and keeps nothing of it (plan R2 section 6.7).

Exit codes: 0 accepted, or the original's receipt; 5 refused; 4 unknown,
``reply_outcome_unknown`` included (the reply may have reached Claude); 2 usage.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from orbital_core.bridges.cli.utils import (
    EXIT_COMMUNICATION_ERROR,
    EXIT_REJECTED,
    EXIT_SUCCEEDED,
    EXIT_USAGE,
    STDIN,
    add_client_options,
    attested_content,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.client.utils.session_client import (
    ReplyOutcome,
    brief_bytes,
    new_delimiter,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.reply_receipt import REPLY_BODY_LIMIT, ReplyRequest
from orbital_core.bridges.models.utils import is_task_id, new_task_id

READ_LIMIT = REPLY_BODY_LIMIT + 2
"""The most bytes read from standard input or ``--file``: enough to tell a reply over its limit
once the ``--heredoc`` rule has removed its newline."""


class ReplyCommand:
    """Answer a worker's question; print NDJSON, the reply id first."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "reply",
            allow_abbrev=False,
            help="answer a worker's question (NDJSON, the reply id first)",
            description=(
                "Send the reply to one of a running task's questions and print NDJSON: the "
                "reply id first, then the host's receipt or the refusal. Sending the same "
                "reply again (the same --reply-id and reply) returns the original's receipt. "
                "Follow the receipt with 'orbital-bridge receipt TASK_ID REPLY_ID'."
            ),
        )
        parser.add_argument("task_id", nargs="?", metavar="TASK_ID", help="the task that asked")
        parser.add_argument(
            "source", nargs="?", metavar="-", help="read the reply from standard input"
        )
        parser.add_argument("--question", metavar="EVENT_ID", help="the question's event id")
        parser.add_argument(
            "--reply-id", metavar="ID", help="the reply's id (default: a fresh one)"
        )
        parser.add_argument(
            "--heredoc",
            action="store_true",
            help="remove the one newline a here-document adds (with -)",
        )
        parser.add_argument("--text", metavar="T", help="the reply, as this argument")
        parser.add_argument("--file", metavar="F", help="the reply, as this UTF-8 file")
        parser.add_argument(
            "--print-delimiter",
            action="store_true",
            help="print a fresh delimiter and a fresh reply id",
        )
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        if args.print_delimiter:
            return _print_delimiter(args)
        problem = _argument_problem(args)
        if problem is not None:
            return usage_error(problem)
        reply_id: str = args.reply_id or new_task_id()
        print_json({"reply_id": reply_id})
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return _refuse(reply_id, str(exc))
        try:
            data = _read_reply(args)
        except (OSError, UnicodeError) as exc:
            return _refuse(reply_id, f"cannot read the reply: {exc}")
        if len(data) > REPLY_BODY_LIMIT:
            return _refuse_with(
                reply_id,
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"The reply is over its {REPLY_BODY_LIMIT}-byte limit; it was not sent.",
                EXIT_REJECTED,
            )
        try:
            body = data.decode("utf-8")
        except UnicodeError as exc:
            return _refuse(reply_id, f"the reply is not UTF-8 text: {exc}")
        if not body.strip():
            return _refuse(reply_id, "the reply is empty")
        attested = attested_content(
            getattr(args, "argv", None), data, from_stdin=args.source == STDIN
        )
        try:
            request = ReplyRequest(
                reply_id=reply_id,
                question_event_id=args.question,
                body=body,
                thread_hint=client.config.thread_hint,
                attested=attested,
            )
        except ValueError as exc:
            return _refuse(reply_id, str(exc))
        outcome = client.reply(args.task_id, request)
        print_json(outcome.to_dict())
        return reply_exit_code(outcome)


def reply_exit_code(outcome: ReplyOutcome) -> int:
    """0 for a receipt; 4 for ``reply_outcome_unknown``, whose outcome is unknown although the
    code, like every code R2 adds, is ``rejected`` (plan R2 sections 6.8, 7.4); otherwise the
    code its category gives (5 refused, 4 communication error)."""
    error = outcome.error
    if error is None:
        return EXIT_SUCCEEDED
    if error.code is ErrorCode.REPLY_OUTCOME_UNKNOWN:
        return EXIT_COMMUNICATION_ERROR
    return exit_code_for(error.code.category)


def _print_delimiter(args: argparse.Namespace) -> int:
    """A fresh delimiter and reply id, for writing the attested form; no I/O."""
    given = [
        name
        for name in ("task_id", "source", "question", "reply_id", "text", "file")
        if getattr(args, name) is not None
    ]
    if given or args.heredoc:
        return usage_error("--print-delimiter takes no reply and no reply option")
    print_json({"delimiter": new_delimiter(), "reply_id": new_task_id()})
    return EXIT_SUCCEEDED


def _argument_problem(args: argparse.Namespace) -> str | None:
    """What makes the invocation unusable, found before anything is printed or sent."""
    if args.task_id is None:
        return "give the task's id as TASK_ID"
    if not is_task_id(args.task_id):
        return "TASK_ID must be a canonical, lowercase UUID version 4"
    if args.question is None:
        return "--question names the question's event id"
    if not is_task_id(args.question):
        return "--question must be an event id, a canonical, lowercase UUID version 4"
    if args.reply_id is not None and not is_task_id(args.reply_id):
        return "--reply-id must be a canonical, lowercase UUID version 4"
    if args.source is not None and args.source != STDIN:
        return f"the reply is read from standard input (-), --text or --file, not {args.source!r}"
    if [args.source, args.text, args.file].count(None) != 2:
        return "give the reply exactly one way: - (standard input), --text T or --file F"
    if args.heredoc and args.source != STDIN:
        return "--heredoc applies to a reply read from standard input (-)"
    return None


def _read_reply(args: argparse.Namespace) -> bytes:
    """The reply's bytes: the text's UTF-8 encoding, the file's bytes, or standard input's
    after the ``--heredoc`` rule. At most :data:`READ_LIMIT` bytes are read from a file or
    standard input. Raises ``OSError`` or ``UnicodeError``."""
    text: str | None = args.text
    if text is not None:
        return text.encode("utf-8")
    if args.file is not None:
        with Path(args.file).open("rb") as handle:
            return handle.read(READ_LIMIT)
    return brief_bytes(sys.stdin.buffer.read(READ_LIMIT), heredoc=args.heredoc)


def _refuse_with(reply_id: str, code: ErrorCode, message: str, exit_code: int) -> int:
    """A refusal found after the reply id was printed: one NDJSON error line; nothing was
    sent."""
    print_json(ReplyOutcome.failure(reply_id, code, message).to_dict())
    return exit_code


def _refuse(reply_id: str, message: str) -> int:
    """A usage or configuration problem found after the reply id was printed (exit 2)."""
    return _refuse_with(reply_id, ErrorCode.INVALID_REQUEST, message, EXIT_USAGE)
