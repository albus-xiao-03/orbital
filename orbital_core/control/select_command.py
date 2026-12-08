"""``orbital-control select SESSION_ID --brief-file F``: select an existing session, by a signed
``select_existing`` decision (plan R1a 6.4, 7.3, 7.5, 8.4).

The host asks the launcher for the session's context and history head (a session ORBITAL did
not run is pinned when it is first described: its enrollment), renders the document with the
next input (the brief), its cutoff and the instruction sources you include, and you sign
exactly those bytes. ``--cutoff`` or ``--cutoff-in`` sets the cutoff (default 30 minutes,
rounded up to the minute); ``--allow-instructions`` includes an instruction source by path, or
``all``.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.utils import is_uuid, new_task_id
from orbital_core.bridges.utils import DECISION_DOCUMENTS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.decision_signer import read_issued, sign_and_send
from orbital_core.control.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    CommandContext,
    order_time,
    parse_duration,
    parse_moment,
)

MAX_BRIEF_FILE_BYTES = 1024 * 1024


def register(commands: Any) -> None:
    parser = commands.add_parser("select", help="select an existing session (signed)")
    parser.add_argument("session_id", metavar="SESSION_ID")
    add_brief_options(parser)
    parser.set_defaults(run=run_select)


def add_brief_options(parser: argparse.ArgumentParser) -> None:
    """``--brief-file``, ``--purpose``, the cutoff, the approval expiry, the instructions."""
    parser.add_argument("--brief-file", metavar="F", type=Path, required=True)
    parser.add_argument("--purpose", metavar="P")
    cutoff = parser.add_mutually_exclusive_group()
    cutoff.add_argument("--cutoff", metavar="TIME", help="the absolute cutoff, with its offset")
    cutoff.add_argument("--cutoff-in", metavar="DURATION", help="such as 45m or 1h30m")
    parser.add_argument("--approval-expires", metavar="TIME")
    parser.add_argument(
        "--allow-instructions",
        metavar="PATH|all",
        action="append",
        default=[],
        help="include an instruction source the session would load (repeatable)",
    )


def brief_order(args: argparse.Namespace) -> dict[str, Any]:
    """The order fields of the brief options."""
    path: Path = args.brief_file
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ControlError(f"the brief file {path} cannot be read ({exc.strerror})") from None
    if len(raw) > MAX_BRIEF_FILE_BYTES:
        raise ControlError(f"the brief file {path} is larger than {MAX_BRIEF_FILE_BYTES} bytes")
    try:
        brief = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ControlError(f"the brief file {path} is not UTF-8") from None
    if not brief.strip():
        raise ControlError(f"the brief file {path} is empty")
    order: dict[str, Any] = {"brief": brief}
    if args.purpose:
        order["purpose"] = args.purpose
    try:
        if args.cutoff:
            order["cutoff"] = order_time(parse_moment(args.cutoff, "--cutoff"))
        if args.cutoff_in:
            order["cutoff_in_seconds"] = parse_duration(args.cutoff_in, "--cutoff-in")
        if args.approval_expires:
            order["approval_expires"] = order_time(
                parse_moment(args.approval_expires, "--approval-expires")
            )
    except ValueError as exc:
        raise ControlError(str(exc)) from None
    allowed = list(dict.fromkeys(args.allow_instructions))
    if "all" in allowed:
        order["instructions"] = "all"
    elif allowed:
        order["instructions"] = allowed
    return order


def run_select(args: argparse.Namespace, context: CommandContext) -> int:
    if not is_uuid(args.session_id):
        raise ControlError(f"{args.session_id} is not a session id")
    order = {
        "operation": DecisionOperation.SELECT_EXISTING.value,
        "decision_id": new_task_id(),
        "decided_by": context.config.identity,
        "session_id": args.session_id,
        **brief_order(args),
    }
    answer = context.client.post(DECISION_DOCUMENTS_PATH, order)
    issued = read_issued(
        answer,
        operation=DecisionOperation.SELECT_EXISTING,
        decision_id=order["decision_id"],
        identity=context.config.identity,
    )
    result = sign_and_send(context, issued)
    if result is None:
        return EXIT_FAILED
    transition = result.get("transition") or {}
    first = result.get("first_task") or {}
    context.say(
        f"Decision {result.get('decision_id')} {result.get('state')}: transition "
        f"{transition.get('transition_id')} ({transition.get('kind')}) at "
        f"{transition.get('event')}, first task {first.get('task_id')}."
    )
    return EXIT_SUCCEEDED
