"""``orbital-bridge propose``: Codex's requests for a new session or a switch (plan R1a 6.3, 7.5,
8.1, 8.3).

- ``propose create [BRIEF | -] --purpose P`` asks for a fresh session for independent work, and
  ``propose switch SESSION_ID [BRIEF | -] --purpose P`` to switch (or return) to a known session.
  Both carry the next input, the brief, which becomes the target's first task;
  ``--execution-timeout`` is the duration asked for, which your decision turns into an absolute
  cutoff.
- ``propose status ID`` reads a request: its state and, once it is decided, the decision, with
  the signed cutoff and approval expiry of an approval, or ``cutoff_passed`` if the cutoff
  passes first.
- ``propose withdraw ID`` withdraws a request, until the host records its authority to end the
  current session.
- ``propose --print-delimiter`` prints a fresh delimiter, a fresh request id and the current
  selection, for writing the attested command.

Output is NDJSON. ``create`` and ``switch`` print ``{"request_id": ...}`` first, before any I/O,
then the host's account of the request (or the refusal); with ``--wait`` they, and ``status``,
follow the request until it is final, one line per change of its state. A pending request
expires 900 s after it was made; an approved one ends at its signed cutoff at the latest.

On a thread-bound engagement a request names ``--request-id``, ``--session`` and ``--revision``
(``--revision 0`` alone while no session is selected), and the command is the attested form
thread C's model emitted::

    orbital-bridge propose create --purpose P --request-id R --session S --revision N \\
        - --heredoc <<'D'
    <the brief>
    D

(on one line); ``withdraw`` is attested as its command line alone. The CLI rebuilds the attested
content from its own argument vector and the brief's bytes and sends it with the request; the
host compares its digest with the relay's attestation. Options are never abbreviated, so what
the CLI acts on is exactly what was attested. If the selection has moved on, the request is
refused (``stale_selection``).
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from typing import Any

from orbital_core.bridges.cli.utils import (
    EXIT_COMMUNICATION_ERROR,
    EXIT_FAILED,
    EXIT_REJECTED,
    EXIT_RUNNING,
    EXIT_SUCCEEDED,
    EXIT_USAGE,
    STDIN,
    add_client_options,
    attested_content,
    build_session_client,
    exit_code_for,
    print_json,
    read_brief,
    usage_error,
)
from orbital_core.bridges.client.utils.session_client import (
    RequestOutcome,
    new_delimiter,
    selection_fields,
)
from orbital_core.bridges.models.error_code import ErrorCode
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.request_kind import RequestKind
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.models.utils import is_task_id, is_uuid, new_task_id

PROPOSALS = {"create": RequestKind.CREATE_AND_SELECT, "switch": RequestKind.SWITCH}
EXIT_HELP = """exit codes (from the last printed state):
  0  applied; a withdraw that left the request withdrawn
  1  failed
  2  usage or configuration error; no request is sent
  4  unknown, or a communication error: the outcome is unknown
  5  denied, expired, stale, withdrawn, cancelled or cutoff_passed
  6  pending or approved: not final yet"""


class ProposeCommand:
    """Make, read and withdraw session requests; print NDJSON, a new request's id first."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "propose",
            allow_abbrev=False,
            help="ask for a new session or a switch (NDJSON, the request id first)",
            description=(
                "Ask the operator for a new session (create) or a switch to a known one\n"
                "(switch), each with its next input, the brief; read (status) or withdraw a\n"
                "request. The operator's signed decision is the only consent: an approval\n"
                "sets the first task's cutoff, and the selection changes only when the\n"
                "target's first prompt is admitted."
            ),
            epilog=EXIT_HELP,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        parser.add_argument(
            "--print-delimiter",
            action="store_true",
            help="print a fresh delimiter, a fresh request id and the current selection",
        )
        add_client_options(parser)
        actions = parser.add_subparsers(dest="action", metavar="ACTION", parser_class=_ActionParser)
        for name, kind in PROPOSALS.items():
            proposal = actions.add_parser(
                name,
                allow_abbrev=False,
                help="ask for a fresh session"
                if kind is RequestKind.CREATE_AND_SELECT
                else "ask to switch to a known session",
            )
            if kind is RequestKind.SWITCH:
                proposal.add_argument("target", metavar="SESSION_ID", help="the session to select")
            proposal.add_argument(
                "brief", nargs="?", metavar="BRIEF", help="the next input; - reads standard input"
            )
            proposal.add_argument("--purpose", required=True, metavar="P", help="what it is for")
            proposal.add_argument(
                "--request-id", metavar="ID", help="the request's id (default: a fresh one)"
            )
            proposal.add_argument("--session", metavar="S", help="the selected session")
            proposal.add_argument(
                "--revision",
                type=int,
                metavar="N",
                help="the selection's revision (0, without --session, while none is selected)",
            )
            proposal.add_argument(
                "--execution-timeout",
                type=int,
                metavar="SECONDS",
                help="the duration asked for the first task; the decision sets its cutoff "
                "(default $ORBITAL_BRIDGE_EXECUTION_TIMEOUT or 1800)",
            )
            proposal.add_argument(
                "--wait", action="store_true", help="follow the request until it is final"
            )
            proposal.add_argument(
                "--heredoc",
                action="store_true",
                help="remove the one newline a here-document adds (with -)",
            )
            add_client_options(proposal, inherited=True)
            proposal.set_defaults(proposal=kind)
        status = actions.add_parser("status", allow_abbrev=False, help="read a request")
        status.add_argument("request_id", metavar="ID", help="the id propose printed")
        status.add_argument(
            "--wait", action="store_true", help="follow the request until it is final"
        )
        add_client_options(status, inherited=True)
        withdraw = actions.add_parser("withdraw", allow_abbrev=False, help="withdraw a request")
        withdraw.add_argument("request_id", metavar="ID", help="the id propose printed")
        add_client_options(withdraw, inherited=True)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        action = args.action
        if args.print_delimiter:
            if action is not None:
                return usage_error("--print-delimiter takes no action")
            return self._print_delimiter(args)
        if action is None:
            return usage_error("give an action: create, switch, status or withdraw")
        if action in PROPOSALS:
            return self._propose(args)
        if not is_task_id(args.request_id):
            return usage_error("ID must be a canonical, lowercase UUID version 4")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        if action == "status":
            outcome = client.request(args.request_id)
            print_json(outcome.to_dict())
            if args.wait and not outcome.final:
                outcome = client.follow(args.request_id, _report, last=outcome.state)
            return request_exit_code(outcome)
        attested = attested_content(getattr(args, "argv", None), b"", from_stdin=False)
        outcome = client.withdraw(
            args.request_id,
            {
                "engagement_id": None,
                "thread_hint": client.config.thread_hint,
                "attested": None if attested is None else attested.to_dict(),
            },
        )
        print_json(outcome.to_dict())
        if outcome.state is RequestState.WITHDRAWN:
            return EXIT_SUCCEEDED
        return request_exit_code(outcome)

    def _propose(self, args: argparse.Namespace) -> int:
        problem = _argument_problem(args)
        if problem is not None:
            return usage_error(problem)
        request_id: str = args.request_id or new_task_id()
        print_json({"request_id": request_id})
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return _refuse(request_id, str(exc))
        try:
            body = read_brief(args.brief, heredoc=args.heredoc)
            brief = body.decode("utf-8")
        except (OSError, UnicodeError) as exc:
            return _refuse(request_id, f"cannot read the brief: {exc}")
        if not brief.strip():
            return _refuse(request_id, "the brief is empty")
        timeout = (
            client.config.execution_timeout_seconds
            if args.execution_timeout is None
            else args.execution_timeout
        )
        kind: RequestKind = args.proposal
        submission: dict[str, Any] = {
            "kind": kind.value,
            "request_id": request_id,
            "purpose": args.purpose,
            "target_session_id": getattr(args, "target", None),
            "brief": brief,
            "execution_timeout_seconds": timeout,
            "engagement_id": None,
            "thread_hint": client.config.thread_hint,
            "expected_session_id": args.session,
            "expected_selection_revision": args.revision,
            "attested": None,
        }
        attested = attested_content(
            getattr(args, "argv", None), body, from_stdin=args.brief == STDIN
        )
        if attested is not None:
            submission["attested"] = attested.to_dict()
        outcome = client.propose(submission)
        print_json(outcome.to_dict())
        if args.wait and not outcome.final:
            outcome = client.follow(request_id, _report, last=outcome.state)
        return request_exit_code(outcome)

    def _print_delimiter(self, args: argparse.Namespace) -> int:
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
                "request_id": new_task_id(),
                "session_id": session,
                "revision": 0 if revision is None else revision,
            }
        )
        return EXIT_SUCCEEDED


def request_exit_code(outcome: RequestOutcome) -> int:
    """The exit code that reports *outcome*: its state, or its error's status."""
    if outcome.error is not None:
        return exit_code_for(outcome.error.code.category)
    state = outcome.state
    if state is None or state is RequestState.UNKNOWN:
        return EXIT_COMMUNICATION_ERROR
    if state is RequestState.APPLIED:
        return EXIT_SUCCEEDED
    if state.is_open:
        return EXIT_RUNNING
    if state is RequestState.FAILED:
        return EXIT_FAILED
    return EXIT_REJECTED


def _argument_problem(args: argparse.Namespace) -> str | None:
    """What makes a ``create`` or ``switch`` unusable, found before anything is printed or
    sent."""
    if args.brief is None:
        return "give the brief as BRIEF, or - to read it from standard input"
    if not args.purpose.strip():
        return "--purpose must not be blank"
    target = getattr(args, "target", None)
    if target is not None and not is_uuid(target):
        return "SESSION_ID must be a canonical session id"
    if args.request_id is not None and not is_task_id(args.request_id):
        return "--request-id must be a canonical, lowercase UUID version 4"
    if args.session is not None and not is_uuid(args.session):
        return "--session must be a canonical session id"
    if args.session is not None and args.revision is None:
        return "--session goes with --revision"
    if args.revision is not None and args.revision < 0:
        return "--revision cannot be negative"
    if args.revision == 0 and args.session is not None:
        return "revision 0 is the selection without a session: give --revision 0 alone"
    if args.revision and args.session is None:
        return "--revision N names its session with --session (only revision 0 has none)"
    if args.heredoc and args.brief != STDIN:
        return "--heredoc applies to a brief read from standard input (-)"
    if args.execution_timeout is not None and args.execution_timeout < 1:
        return "--execution-timeout must be at least 1"
    return None


def _report(outcome: RequestOutcome) -> None:
    print_json(outcome.to_dict())


def _refuse(request_id: str, message: str) -> int:
    """A usage problem found after the request id was printed: one NDJSON error line; nothing
    was sent."""
    print_json(RequestOutcome.failure(request_id, ErrorCode.INVALID_REQUEST, message).to_dict())
    return EXIT_USAGE


class _ActionParser(argparse.ArgumentParser):
    """An action's parser, which matches its operands as Python 3.12 and later do.

    On Python 3.11 an optional operand that follows another one matches nothing, together with
    it, when an option comes next, so ``switch SESSION_ID --purpose P ... - --heredoc`` (the
    attested form) would end with its ``-`` unrecognized. From 3.12 an operand that would match
    nothing just before an option is left for the operands after it; this does the same on 3.11
    and changes nothing later.
    """

    def _match_arguments_partial(
        self, actions: Sequence[argparse.Action], arg_strings_pattern: str
    ) -> list[int]:
        counts = super()._match_arguments_partial(actions, arg_strings_pattern)
        end = sum(counts)
        if end < len(arg_strings_pattern) and arg_strings_pattern[end] == "O":
            while counts and not counts[-1]:
                counts.pop()
        return counts
