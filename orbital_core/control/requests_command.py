"""``orbital-control requests`` and ``orbital-control show REQUEST_ID``: Codex's session requests,
and the document approving one (plan R1a 6.3, 6.4, 7.3, 7.5).

``requests`` lists them, newest first (``--state`` filters them): each one's state, kind,
target, purpose, source selection, brief size and first task. ``show`` renders the document
approving a pending request from its exact bytes, as ``approve`` does before you sign: the Codex
thread and the source session and revision, the target (the named session, or the fresh
session's allocated id), the first task, the full brief with its size and digest, every element
of the context and every instruction source the session would load, each in full with its
digest and marked included or not, the approval expiry and the exact cutoff in your time zone
and in UTC with the time left if the task started now. It signs and sends nothing.

The cutoff is by default the duration Codex asked for, counted from when the document is
generated and rounded up to the minute; ``--cutoff`` or ``--cutoff-in`` sets it,
``--approval-expires`` the approval's expiry (by default 30 minutes, never after the cutoff),
and ``--allow-instructions`` includes an instruction source by path, or ``all``.
"""

from __future__ import annotations

import argparse
from typing import Any

from orbital_core.bridges.models.decision_verdict import DecisionVerdict
from orbital_core.bridges.models.request_state import RequestState
from orbital_core.bridges.utils import OPERATOR_REQUESTS_PATH
from orbital_core.control.decision_signer import answer_document, show_issued
from orbital_core.control.utils import (
    EXIT_SUCCEEDED,
    CommandContext,
    add_cutoff_options,
    cutoff_order,
    print_json,
)


def register(commands: Any) -> None:
    listing = commands.add_parser("requests", help="Codex's session requests")
    listing.add_argument(
        "--state",
        choices=[state.value for state in RequestState],
        help="only the requests in this state",
    )
    listing.add_argument("--json", action="store_true", help="print the answer as JSON")
    listing.set_defaults(run=run_requests)
    show = commands.add_parser(
        "show", help="render the document approving a request (signs nothing)"
    )
    show.add_argument("request_id", metavar="REQUEST_ID")
    add_cutoff_options(show)
    show.set_defaults(run=run_show)


def run_requests(args: argparse.Namespace, context: CommandContext) -> int:
    document = context.client.get(OPERATOR_REQUESTS_PATH, {"state": args.state})
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    requests = [item for item in document.get("requests") or [] if isinstance(item, dict)]
    if not requests:
        context.say("No requests." if args.state is None else f"No {args.state} requests.")
        return EXIT_SUCCEEDED
    for item in requests:
        target = item.get("target_session_id") or item.get("new_session_id")
        fresh = "" if item.get("target_session_id") else " (fresh)"
        context.say(
            f"{item.get('request_id')}  {item.get('state')}  {item.get('kind')}  "
            f"target {target}{fresh}  created {item.get('created_at')}"
        )
        context.say(f"    purpose: {item.get('purpose')}")
        context.say(
            f"    from session {item.get('expected_session_id') or '-'} at revision "
            f"{item.get('expected_selection_revision')}; brief {item.get('brief_bytes')} bytes; "
            f"first task {item.get('first_task_id')}"
        )
        if item.get("state") == RequestState.PENDING.value:
            context.say(f"    expires {item.get('request_expires_at')}")
        elif item.get("closed_reason"):
            context.say(f"    closed: {item.get('closed_reason')}")
    return EXIT_SUCCEEDED


def run_show(args: argparse.Namespace, context: CommandContext) -> int:
    issued = answer_document(context, args.request_id, DecisionVerdict.APPROVE, cutoff_order(args))
    show_issued(context, issued)
    context.say(
        f"Nothing was signed or sent; approve it with: orbital-control approve "
        f"{args.request_id} (the same options give the same cutoff and instructions)."
    )
    return EXIT_SUCCEEDED
