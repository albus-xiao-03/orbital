"""``orbital-control cancel REQUEST_ID``: cancel an approved change that is still waiting, by a
signed ``cancel_deferred`` decision (plan R1a 8.4 step 2, 7.5; D4-9).

An approved transition waits for the selected session A to become quiescent before the
authority to end A is recorded. Until then a cancellation closes the transition ``cancelled``
with its request: A keeps working, accepts its next task, and the target never starts. Once the
authority is recorded the cancellation is refused (``transition_pending``): the drain stands,
and ``orbital-control transition abort`` is the control that stops the target.
"""

from __future__ import annotations

import argparse
from typing import Any

from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.utils import is_uuid, new_task_id
from orbital_core.bridges.utils import DECISION_DOCUMENTS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.decision_signer import read_issued, sign_and_send
from orbital_core.control.utils import EXIT_FAILED, EXIT_SUCCEEDED, CommandContext


def register(commands: Any) -> None:
    parser = commands.add_parser("cancel", help="cancel an approved change still waiting (signed)")
    parser.add_argument("request_id", metavar="REQUEST_ID")
    parser.set_defaults(run=run_cancel)


def run_cancel(args: argparse.Namespace, context: CommandContext) -> int:
    request_id = args.request_id
    if not is_uuid(request_id):
        raise ControlError(f"{request_id} is not a request id")
    decision_id = new_task_id()
    order = {
        "operation": DecisionOperation.CANCEL_DEFERRED.value,
        "request_id": request_id,
        "decision_id": decision_id,
        "decided_by": context.config.identity,
    }
    answer = context.client.post(DECISION_DOCUMENTS_PATH, order)
    issued = read_issued(
        answer,
        operation=DecisionOperation.CANCEL_DEFERRED,
        decision_id=decision_id,
        identity=context.config.identity,
    )
    if issued.decision.request_id != request_id:
        raise ControlError(
            "the host issued the cancellation of another request; nothing was signed",
            code="decision_mismatch",
        )
    result = sign_and_send(context, issued)
    if result is None:
        return EXIT_FAILED
    transition = result.get("transition") or {}
    context.say(
        f"Decision {result.get('decision_id')} {result.get('state')}: request {request_id} "
        f"cancelled; transition {transition.get('transition_id')} closed "
        f"{transition.get('closure')}. The selection is unchanged."
    )
    return EXIT_SUCCEEDED
