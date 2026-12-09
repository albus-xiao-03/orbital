"""``orbital-control history``: the selection's history, one committed transition per change,
oldest first (plan R1a 7.5, R1a-07).

Each revision shows its kind, the session it left and the one it selected, when it committed, and
the transition and decision that made it. The host's ``GET /v2/transitions`` is read through the
operator socket, page after page, to the last revision. Reading it changes nothing: the
selection, its revision and the timeline stay as they are. ``--json`` prints the engagement and
every entry as one JSON object.
"""

from __future__ import annotations

import argparse
from typing import Any

from orbital_core.bridges.utils import TRANSITIONS_PATH
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json

# The host's largest page (section 7.3's reads, ``MAX_PAGE``).
PAGE = 500


def register(commands: Any) -> None:
    parser = commands.add_parser(
        "history", help="the selection's history, one committed transition per change"
    )
    parser.add_argument("--json", action="store_true", help="print the history as JSON")
    parser.set_defaults(run=run_history)


def read_history(context: CommandContext) -> dict[str, Any]:
    """The open engagement's committed transitions, oldest first, every page read."""
    engagement: object = None
    entries: list[dict[str, Any]] = []
    after = 0
    while True:
        page = context.client.get(TRANSITIONS_PATH, {"after": after, "limit": PAGE})
        engagement = page.get("engagement_id")
        found = [item for item in page.get("transitions") or [] if isinstance(item, dict)]
        entries.extend(found)
        following = page.get("next_after")
        if len(found) < PAGE or not isinstance(following, int) or following <= after:
            break
        after = following
    return {"engagement_id": engagement, "transitions": entries}


def run_history(args: argparse.Namespace, context: CommandContext) -> int:
    document = read_history(context)
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    if document["engagement_id"] is None:
        context.say("No engagement is open.")
        return EXIT_SUCCEEDED
    context.say(f"Engagement {document['engagement_id']}")
    transitions = document["transitions"]
    if not transitions:
        context.say("  no transition committed yet")
    for item in transitions:
        source = item.get("from_session_id") or "(none)"
        context.say(
            f"  revision {item.get('revision')}  {item.get('kind') or '-'}  {source} -> "
            f"{item.get('to_session_id')}  committed {item.get('committed_at') or '-'}"
        )
        decision = item.get("decision_id") or "-"
        context.say(f"      transition {item.get('transition_id')}  decision {decision}")
    return EXIT_SUCCEEDED
