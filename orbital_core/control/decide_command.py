"""``orbital-control approve REQUEST_ID`` and ``orbital-control deny REQUEST_ID``: your signed
answer to a Codex request (plan R1a 6.4, 7.3, 7.5, 8.3).

Each asks the host for a fresh document answering the pending request, renders every field from
its exact bytes (``approve`` as ``show`` does), asks you to type the first 8 characters of its
decision id, signs those bytes and sends them. ``approve`` takes ``show``'s options: the cutoff,
the approval expiry and the instruction sources you include. An approval is consumed once: the
transition is recorded at ``decision_verified`` and waits, and the selection changes only when
the target's first prompt is admitted. A denial closes the request and changes nothing else.
"""

from __future__ import annotations

import argparse
from typing import Any

from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.control.decision_signer import answer_document, sign_and_send
from orbital_core.control.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    CommandContext,
    add_cutoff_options,
    cutoff_order,
)


def register(commands: Any) -> None:
    approve = commands.add_parser("approve", help="approve a Codex request (signed)")
    approve.add_argument("request_id", metavar="REQUEST_ID")
    add_cutoff_options(approve)
    approve.set_defaults(run=run_approve)
    deny = commands.add_parser("deny", help="deny a Codex request (signed)")
    deny.add_argument("request_id", metavar="REQUEST_ID")
    deny.set_defaults(run=run_deny)


def run_approve(args: argparse.Namespace, context: CommandContext) -> int:
    issued = answer_document(context, args.request_id, DecisionVerdict.APPROVE, cutoff_order(args))
    result = sign_and_send(context, issued)
    if result is None:
        return EXIT_FAILED
    transition = result.get("transition") or {}
    first = result.get("first_task") or {}
    context.say(
        f"Decision {result.get('decision_id')} {result.get('state')}: request "
        f"{args.request_id} approved; transition {transition.get('transition_id')} "
        f"({transition.get('kind')}) at {transition.get('event')}, target "
        f"{transition.get('to_session_id')}, first task {first.get('task_id')}, cutoff "
        f"{first.get('execution_cutoff_at')}."
    )
    return EXIT_SUCCEEDED


def run_deny(args: argparse.Namespace, context: CommandContext) -> int:
    issued = answer_document(context, args.request_id, DecisionVerdict.DENY, {})
    result = sign_and_send(context, issued)
    if result is None:
        return EXIT_FAILED
    context.say(
        f"Decision {result.get('decision_id')} {result.get('state')}: request "
        f"{args.request_id} denied."
    )
    return EXIT_SUCCEEDED
