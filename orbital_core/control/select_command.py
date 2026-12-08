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
    add_brief_options,
    brief_order,
)


def register(commands: Any) -> None:
    parser = commands.add_parser("select", help="select an existing session (signed)")
    parser.add_argument("session_id", metavar="SESSION_ID")
    add_brief_options(parser)
    parser.set_defaults(run=run_select)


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
