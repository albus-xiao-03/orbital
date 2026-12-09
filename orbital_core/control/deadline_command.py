"""``orbital-control deadline extend TASK_ID --to TIME``: extend a running task's deadline by a
signed ``extend_deadline`` decision (plan R1a 6.6, 7.5; D30).

The host renders the document with the task's dispatch, the deadline it has now (the one you
see) and the new one, and you sign exactly those bytes. The host refuses an extension of a task
that is not running, one whose deadline you saw is no longer the current one, one past that
deadline by the host's clock (``deadline_passed``) and a second one while another is still
unknown (``extension_pending``). The launcher's record is the one outcome: the command follows
it for up to ``--wait`` seconds (default 30) and shows it, ``applied``, ``refused``, ``not
propagated`` or ``application unknown`` while it cannot be read, with each side's enforced
deadline and exit and a late freeze or an effect observed after the deadline on either side, as
section 6.6 defines them. It exits 0 only for ``applied``.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Mapping
from datetime import tzinfo
from typing import Any

from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.utils import is_task_id, new_task_id, parse_time
from orbital_core.bridges.utils import EXTENSION_DOCUMENT_PATH, V2_TASKS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.decision_signer import read_issued, sign_and_send
from orbital_core.control.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    CommandContext,
    order_time,
    parse_moment,
    show_moment,
)

DEFAULT_WAIT_SECONDS = 30.0
POLL_SECONDS = 0.5
SENT = "sent"
OUTCOME_TEXT = {
    "applied": "applied",
    "refused": "refused",
    "not_propagated": "not propagated",
    SENT: "application unknown",
}


def register(commands: Any) -> None:
    parser = commands.add_parser("deadline", help="extend a running task's deadline (signed)")
    actions = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
    extend = actions.add_parser("extend", help="sign an extend_deadline and show its outcome")
    extend.add_argument("task_id", metavar="TASK_ID")
    extend.add_argument(
        "--to", required=True, metavar="TIME", help="the new deadline, with its offset"
    )
    extend.add_argument(
        "--wait",
        type=float,
        default=DEFAULT_WAIT_SECONDS,
        metavar="SECONDS",
        help="how long to follow the outcome (default 30)",
    )
    extend.set_defaults(run=run_extend)


def run_extend(args: argparse.Namespace, context: CommandContext) -> int:
    task_id = args.task_id
    if not is_task_id(task_id):
        raise ControlError(f"{task_id} is not a task id")
    try:
        to = parse_moment(args.to, "--to")
    except ValueError as exc:
        raise ControlError(str(exc)) from None
    if args.wait < 0:
        raise ControlError("--wait must not be negative")
    decision_id = new_task_id()
    order = {
        "task": task_id,
        "to": order_time(to),
        "decision_id": decision_id,
        "decided_by": context.config.identity,
    }
    answer = context.client.get(EXTENSION_DOCUMENT_PATH, order)
    issued = read_issued(
        answer,
        operation=DecisionOperation.EXTEND_DEADLINE,
        decision_id=decision_id,
        identity=context.config.identity,
    )
    spec = issued.decision.extension
    if spec is None or spec.task_id != task_id or order_time(spec.new_deadline) != order["to"]:
        raise ControlError(
            "the host issued another extension than the one asked for; nothing was signed",
            code="decision_mismatch",
        )
    result = sign_and_send(context, issued)
    if result is None:
        return EXIT_FAILED
    context.say(
        f"Decision {result.get('decision_id')} {result.get('state')}: the extension of task "
        f"{task_id} is recorded; the launcher's record decides it."
    )
    view = follow(context, task_id, decision_id, args.wait)
    for line in render_deadline(view, decision_id, context.zone):
        context.say(line)
    return EXIT_SUCCEEDED if _outcome(view, decision_id) == "applied" else EXIT_FAILED


def follow(
    context: CommandContext, task_id: str, decision_id: str, wait_seconds: float
) -> dict[str, Any]:
    """The task's deadline as the host shows it, read until the extension's outcome is known
    or *wait_seconds* passed."""
    until = time.monotonic() + wait_seconds
    path = f"{V2_TASKS_PATH}/{task_id}/deadline"
    while True:
        view = context.client.get(path)
        if _outcome(view, decision_id) != SENT or time.monotonic() >= until:
            return view
        time.sleep(POLL_SECONDS)


def _extension(view: Mapping[str, Any], decision_id: str) -> Mapping[str, Any] | None:
    found = view.get("extensions")
    items = found if isinstance(found, list) else []
    return next(
        (
            item
            for item in items
            if isinstance(item, dict) and item.get("decision_id") == decision_id
        ),
        None,
    )


def _outcome(view: Mapping[str, Any], decision_id: str) -> str:
    item = _extension(view, decision_id)
    return SENT if item is None else str(item.get("outcome"))


def _moment(value: object, zone: tzinfo | None) -> str:
    if not isinstance(value, str):
        return "unknown"
    try:
        return show_moment(parse_time(value, "a time"), zone)
    except ValueError:
        return value


def render_deadline(view: Mapping[str, Any], decision_id: str, zone: tzinfo | None) -> list[str]:
    """The extension's outcome and what each side enforces, then each endpoint's enforcement
    (section 6.6's two failures of the cutoff kept apart)."""
    item = _extension(view, decision_id) or {}
    outcome = _outcome(view, decision_id)
    shown = OUTCOME_TEXT.get(outcome, outcome)
    reason = item.get("reason")
    lines = [f"Extension {decision_id}: {shown}" + (f" ({reason})" if reason else "")]
    lines.append(f"  {view.get('text')}")
    lines.append(f"  the task's deadline: {_moment(view.get('deadline_at'), zone)}")
    facts = item.get("facts")
    facts = facts if isinstance(facts, dict) else {}
    for side, deadline_key, exit_key in (
        ("launch side", "launcher_deadline", "launcher_exit"),
        ("worker side", "worker_deadline", "worker_exit"),
    ):
        deadline = facts.get(deadline_key)
        exit_state = facts.get(exit_key)
        lines.append(
            f"  {side}: enforces {_moment(deadline, zone) if deadline else 'unknown'}; "
            f"exit {exit_state or 'not confirmed yet'}"
        )
    enforcement = view.get("enforcement")
    for endpoint, value in sorted((enforcement or {}).items()):
        if not isinstance(value, dict):
            continue
        state = value.get("state")
        line = f"  {endpoint} enforcement: {state}"
        lateness = value.get("lateness_ns")
        if isinstance(lateness, int):
            line += f", {lateness / 1e9:.3f} s after the deadline ({value.get('cause')})"
        if state in {"freeze_late", "cutoff_breach"}:
            line += ": a failure of the cutoff"
        lines.append(line)
        if value.get("evidence"):
            lines.append(f"    evidence: {value.get('evidence')}")
    return lines
