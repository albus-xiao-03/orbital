"""``orbital-control recover list`` and ``orbital-control recover resolve HOLD_ID --as RESOLUTION``
(plan R1a 7.5, 8.4 step 8, 8.6).

``list`` renders the open holds from the host's record: kind, what each is about, since when and
why. It only reads, so it answers while a hold refuses everything else.

``resolve`` resolves one hold by a signed decision. The host renders the document, you type the
first characters of its decision id, and exactly those bytes are signed and sent:

- ``--as discard`` (``activation_uncertain``): the previous selection is kept and the transition
  closes; a fresh target's id is retired, an existing target keeps its trusted history, what the
  attempt added quarantined (D31). A launcher record showing the prompt admitted refuses it.
- ``--as adopt`` (``activation_uncertain``) takes ``--brief-file``, the cutoff options and
  ``--allow-instructions`` like ``create``: a new decision and a new transition adopting that
  session with the first input you give, its history the transcript as it is, whatever the
  attempt may have added included, shown before you sign.
- ``--as release`` (every other kind except ``drain_pending``, which only its evidence
  releases): your decision lifting the hold. Nothing is inferred, re-sent or started; an
  outcome that was unknown stays unknown, and a hold that kept the root slot frees it.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import tzinfo
from pathlib import Path
from typing import Any

from orbital_core.bridges.models.operator_decision import DecisionOperation
from orbital_core.bridges.models.utils import is_uuid, new_task_id, parse_time
from orbital_core.bridges.utils import DECISION_DOCUMENTS_PATH, HOLDS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.decision_signer import read_issued, sign_and_send
from orbital_core.control.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    CommandContext,
    add_cutoff_options,
    brief_order,
    cutoff_order,
    print_json,
    show_moment,
)

RESOLUTIONS = ("discard", "adopt", "release")
SUBJECTS = ("engagement_id", "transition_id", "task_id", "dispatch_id", "session_id", "drain_id")


def register(commands: Any) -> None:
    parser = commands.add_parser("recover", help="list the open holds, or resolve one (signed)")
    actions = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
    listing = actions.add_parser("list", help="the open holds")
    listing.add_argument("--json", action="store_true", help="print the host's answer as JSON")
    listing.set_defaults(run=run_list)
    resolve = actions.add_parser("resolve", help="resolve a hold by a signed decision")
    resolve.add_argument("hold_id", metavar="HOLD_ID")
    resolve.add_argument("--as", dest="resolution", choices=RESOLUTIONS, required=True)
    resolve.add_argument("--brief-file", metavar="F", type=Path, help="--as adopt: the input")
    resolve.add_argument("--purpose", metavar="P", help="--as adopt: the session's purpose")
    add_cutoff_options(resolve)
    resolve.set_defaults(run=run_resolve)


def run_list(args: argparse.Namespace, context: CommandContext) -> int:
    document = context.client.get(HOLDS_PATH)
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    holds = document.get("holds")
    entries = (
        [hold for hold in holds if isinstance(hold, Mapping)] if isinstance(holds, list) else []
    )
    if not entries:
        context.say("No hold is open.")
        return EXIT_SUCCEEDED
    for hold in entries:
        for line in render_hold(hold, context.zone):
            context.say(line)
    return EXIT_SUCCEEDED


def render_hold(hold: Mapping[str, Any], zone: tzinfo | None) -> list[str]:
    """One open hold: its id and kind, since when, why, and what it is about."""
    lines = [
        f"Hold {hold.get('hold_id')}: {hold.get('kind')}, open since "
        f"{_moment(hold.get('opened_at'), zone)}",
        f"  {hold.get('detail')}",
    ]
    subjects = [f"{name[:-3]} {hold[name]}" for name in SUBJECTS if hold.get(name)]
    if subjects:
        lines.append("  about: " + ", ".join(subjects))
    if hold.get("engagement_id") is None:
        lines.append("  it holds every engagement: nothing is admitted until you resolve it")
    return lines


def run_resolve(args: argparse.Namespace, context: CommandContext) -> int:
    if not is_uuid(args.hold_id):
        raise ControlError(f"{args.hold_id} is not a hold id")
    adopt = args.resolution == "adopt"
    if adopt and args.brief_file is None:
        raise ControlError("--as adopt takes the adoption's first input: --brief-file F")
    if not adopt and (
        args.brief_file is not None
        or args.purpose
        or args.cutoff
        or args.cutoff_in
        or args.allow_instructions
    ):
        raise ControlError(
            "only --as adopt takes a brief, a purpose, a cutoff or instruction sources"
        )
    order: dict[str, Any] = {
        "operation": DecisionOperation.RECOVER_RESOLVE.value,
        "decision_id": new_task_id(),
        "decided_by": context.config.identity,
        "hold_id": args.hold_id,
        "resolution": args.resolution,
        **(brief_order(args) if adopt else cutoff_order(args)),
    }
    answer = context.client.post(DECISION_DOCUMENTS_PATH, order)
    issued = read_issued(
        answer,
        operation=DecisionOperation.SELECT_EXISTING if adopt else DecisionOperation.RECOVER_RESOLVE,
        decision_id=order["decision_id"],
        identity=context.config.identity,
    )
    if adopt:
        for line in render_adoption(answer):
            context.say(line)
    result = sign_and_send(context, issued)
    if result is None:
        return EXIT_FAILED
    context.say(f"Decision {result.get('decision_id')} {result.get('state')}.")
    if adopt:
        transition = result.get("transition") or {}
        first = result.get("first_task") or {}
        context.say(
            f"  Hold {args.hold_id} released by the adoption: transition "
            f"{transition.get('transition_id')} ({transition.get('kind')}) at "
            f"{transition.get('event')}, first task {first.get('task_id')}."
        )
    elif result.get("slot_freed") is True:
        context.say("  The root slot it kept is free; the task's termination stays unverified.")
    return EXIT_SUCCEEDED


def render_adoption(answer: Mapping[str, Any]) -> list[str]:
    """What an adoption's document resolves, and its history note, before you sign."""
    resolves = answer.get("resolves")
    lines = []
    if isinstance(resolves, Mapping):
        lines.append(
            f"This adoption resolves hold {resolves.get('hold_id')} ({resolves.get('kind')}): "
            f"transition {resolves.get('transition_id')}, dispatch {resolves.get('dispatch_id')}."
        )
        trusted = resolves.get("trusted_history")
        if isinstance(trusted, Mapping):
            lines.append(
                f"  The session's last trusted head: {trusted.get('kind')} {trusted.get('sha256')}"
                f" through {trusted.get('through')}."
            )
    note = answer.get("history_note")
    if isinstance(note, str):
        lines.append(f"  {note}")
    return lines


def _moment(value: object, zone: tzinfo | None) -> str:
    if not isinstance(value, str):
        return "unknown"
    try:
        return show_moment(parse_time(value, "a time"), zone)
    except ValueError:
        return value
