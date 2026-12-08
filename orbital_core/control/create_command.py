"""``orbital-control create --purpose P --brief-file F``: start a new session, by a signed
``create`` decision (plan R1a 6.4, 7.3, 7.5, 8.4).

The host asks the launcher what a new session would load, allocates the new session's id and
renders the document with its purpose, the first input (the brief), its cutoff and the
instruction sources you include; you sign exactly those bytes. Verifying it reserves the id
and records the transition at ``decision_verified``; the selection changes only when the new
session's first prompt is admitted. ``--cutoff`` or ``--cutoff-in`` sets the cutoff (default
30 minutes, rounded up to the minute); ``--allow-instructions`` includes an instruction source
by path, or ``all``.
"""

from __future__ import annotations

import argparse
from typing import Any

from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.utils import new_task_id
from orbital_core.bridges.utils import DECISION_DOCUMENTS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.decision_signer import read_issued, sign_and_send
from orbital_core.control.select_command import add_brief_options, brief_order
from orbital_core.control.utils import EXIT_FAILED, EXIT_SUCCEEDED, CommandContext


def register(commands: Any) -> None:
    parser = commands.add_parser("create", help="start a new session (signed)")
    add_brief_options(parser)
    parser.set_defaults(run=run_create)


def run_create(args: argparse.Namespace, context: CommandContext) -> int:
    if not args.purpose or not args.purpose.strip():
        raise ControlError("a new session needs its purpose (--purpose)")
    order = {
        "operation": DecisionOperation.CREATE.value,
        "decision_id": new_task_id(),
        "decided_by": context.config.identity,
        **brief_order(args),
    }
    answer = context.client.post(DECISION_DOCUMENTS_PATH, order)
    issued = read_issued(
        answer,
        operation=DecisionOperation.CREATE,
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
        f"{transition.get('event')}, new session {transition.get('to_session_id')}, first "
        f"task {first.get('task_id')}."
    )
    return EXIT_SUCCEEDED
