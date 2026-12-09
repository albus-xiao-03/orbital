"""``orbital-control transition show X`` and ``orbital-control transition abort X`` (plan R1a
8.4, 7.5; D27, D31, D33).

``show`` renders a transition from the host's record: its events in order, A's process as its
end left it, A's drain hold with its release evidence, and the three outcomes of the activation
kept apart: the selection (committed or not), the target's process (live or not) and the first
prompt's delivery. It only reads, so it answers while a drain hold refuses everything else.

``abort`` aborts X before its admission. The host orders it against the authority to end A
and against B's dispatch: before the authority X closes and A stays usable; after it, with B's
dispatch never opened, the abort is acknowledged at once and A's drain hold keeps A fenced until
its release evidence. Once the dispatch is open the launcher decides: ``aborted`` (B frozen,
then ended), or ``not_applied: admitted`` when the admission came first, which never becomes a
Stop. The answer names the same three outcomes; it exits 0 only when X was aborted.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import tzinfo
from typing import Any

from orbital_core.bridges.models.utils import is_uuid, parse_time
from orbital_core.bridges.utils import ABORT, OPERATOR_TRANSITIONS_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    CommandContext,
    print_json,
    show_moment,
)

PROCESS_TEXT = {
    "none_live": "none live",
    "not_started": "not started",
    "running": "running",
    "frozen": "frozen",
    "exit_confirmed": "exit confirmed",
    "exit_unknown": "exit unknown",
}
DELIVERY_TEXT = {
    None: "not decided yet",
    "not_released": "not released (the brief never left)",
    "admitted": "admitted",
    "provider_error": "provider error (answered with an error, no response)",
    "unknown": "unknown (the provider may have received it; it is never sent again)",
}
APPLIED_TEXT = {
    "before_authority": "before the authority to end A: X closed, A usable",
    "after_authority": (
        "after the authority to end A, B's dispatch never opened: X closed, A's drain completes "
        "to its evidence"
    ),
    "launcher": "by the launcher: B frozen, then ended",
}


def register(commands: Any) -> None:
    parser = commands.add_parser("transition", help="show or abort a transition")
    actions = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
    show = actions.add_parser("show", help="a transition's events, holds and three outcomes")
    show.add_argument("transition_id", metavar="X")
    show.add_argument("--json", action="store_true", help="print the host's answer as JSON")
    show.set_defaults(run=run_show)
    abort = actions.add_parser("abort", help="abort a transition before its admission (D27)")
    abort.add_argument("transition_id", metavar="X")
    abort.set_defaults(run=run_abort)


def _transition_id(value: str) -> str:
    if not is_uuid(value):
        raise ControlError(f"{value} is not a transition id")
    return value


def run_show(args: argparse.Namespace, context: CommandContext) -> int:
    transition_id = _transition_id(args.transition_id)
    document = context.client.get(f"{OPERATOR_TRANSITIONS_PATH}/{transition_id}")
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    for line in render_transition(document, context.zone):
        context.say(line)
    return EXIT_SUCCEEDED


def run_abort(args: argparse.Namespace, context: CommandContext) -> int:
    transition_id = _transition_id(args.transition_id)
    answer = context.client.post(f"{OPERATOR_TRANSITIONS_PATH}/{transition_id}/{ABORT}", {})
    aborted = answer.get("aborted")
    if aborted is True:
        how = APPLIED_TEXT.get(str(answer.get("applied")), str(answer.get("applied")))
        context.say(f"Transition {transition_id} aborted {how}.")
        if answer.get("drain_pending"):
            context.say("  A's drain hold stays until its release evidence: A is fenced meanwhile.")
    elif aborted is False:
        context.say(
            f"Transition {transition_id}: the abort was not applied ({answer.get('not_applied')})."
        )
    else:
        context.say(f"Transition {transition_id}: {answer.get('message')}")
    transition = answer.get("transition")
    if isinstance(transition, Mapping):
        for line in render_outcomes(transition):
            context.say(line)
    return EXIT_SUCCEEDED if aborted is True else EXIT_FAILED


def _moment(value: object, zone: tzinfo | None) -> str:
    if not isinstance(value, str):
        return "unknown"
    try:
        return show_moment(parse_time(value, "a time"), zone)
    except ValueError:
        return value


def render_outcomes(transition: Mapping[str, Any]) -> list[str]:
    """The three outcomes of the activation, kept apart (section 8.4 step 5)."""
    revision = transition.get("revision")
    if transition.get("event") == "committed":
        selection = f"committed at revision {revision}: {transition.get('to_session_id')} selected"
    else:
        source = transition.get("from_session_id") or "no session"
        selection = (
            f"not committed: {source} still selected (revision {transition.get('from_revision')})"
        )
    target = str(transition.get("target_process"))
    delivery = transition.get("delivery")
    return [
        "  outcomes:",
        f"    selection: {selection}",
        f"    the target's process: {PROCESS_TEXT.get(target, target)}",
        f"    the first prompt's delivery: {DELIVERY_TEXT.get(delivery, str(delivery))}",
    ]


def _hold_line(hold: Mapping[str, Any], zone: tzinfo | None) -> str:
    kind = hold.get("kind")
    if hold.get("released_at") is None:
        state = f"held since {_moment(hold.get('opened_at'), zone)}"
    else:
        evidence = hold.get("release_evidence") or hold.get("resolution") or "released"
        state = f"released at {_moment(hold.get('released_at'), zone)}, evidence {evidence}"
        if hold.get("released_by_decision_id"):
            state += f" (decision {hold.get('released_by_decision_id')})"
    return f"    {kind} {hold.get('hold_id')}: {state}"


def render_transition(document: Mapping[str, Any], zone: tzinfo | None) -> list[str]:
    """A transition's record: what it is, its events, A's process and drain hold, and the
    three outcomes."""
    transition = document.get("transition")
    if not isinstance(transition, Mapping):
        raise ControlError("the host's answer carries no transition")
    event = transition.get("event")
    closure = transition.get("closure")
    state = f"closed {closure}" if event == "closed" else str(event)
    fresh = " (fresh)" if transition.get("fresh") else ""
    lines = [
        f"Transition {transition.get('transition_id')} ({transition.get('kind')}): {state}",
        f"  decision {transition.get('decision_id')}, request {transition.get('request_id')}",
        f"  from {transition.get('from_session_id') or 'no session'} (revision "
        f"{transition.get('from_revision')}) to {transition.get('to_session_id')}{fresh}",
        f"  first task {transition.get('first_task_id')}, dispatch "
        f"{transition.get('dispatch_id') or 'none recorded'}",
        "  events:",
    ]
    events = document.get("events")
    for entry in events if isinstance(events, list) else []:
        if not isinstance(entry, Mapping):
            continue
        detail = entry.get("detail")
        reason = detail.get("reason") if isinstance(detail, Mapping) else None
        suffix = f" ({reason})" if reason else ""
        lines.append(f"    {entry.get('event')} at {_moment(entry.get('at'), zone)}{suffix}")
    source = str(transition.get("source_process"))
    lines.append(f"  A's process, as its end left it: {PROCESS_TEXT.get(source, source)}")
    drains = document.get("drains")
    for drain in drains if isinstance(drains, list) else []:
        if isinstance(drain, Mapping):
            lines.append(f"  A's drain {drain.get('drain_id')}: {drain.get('state')}")
    holds = document.get("holds")
    held = [hold for hold in holds if isinstance(hold, Mapping)] if isinstance(holds, list) else []
    lines.append("  holds:" if held else "  holds: none")
    lines.extend(_hold_line(hold, zone) for hold in held)
    lines.extend(render_outcomes(transition))
    return lines
