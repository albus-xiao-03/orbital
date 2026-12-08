"""``orbital-control sessions``: the engagement's Claude sessions and which one is selected
(plan R1a 6.2, 7.5)."""

from __future__ import annotations

import argparse
from typing import Any

from orbital_core.bridges.utils import SESSIONS_PATH
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json


def register(commands: Any) -> None:
    parser = commands.add_parser("sessions", help="the engagement's sessions")
    parser.add_argument("--json", action="store_true", help="print the answer as JSON")
    parser.set_defaults(run=run_sessions)


def run_sessions(args: argparse.Namespace, context: CommandContext) -> int:
    document = context.client.get(SESSIONS_PATH)
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    if document.get("engagement_id") is None:
        context.say("No engagement is open.")
        return EXIT_SUCCEEDED
    selection = document.get("selection") or {}
    selected = selection.get("claude_session_id") if isinstance(selection, dict) else None
    context.say(f"Engagement {document.get('engagement_id')}")
    sessions = document.get("sessions") or []
    if not sessions:
        context.say("  no sessions yet (orbital-control create, or select an existing one)")
    for session in sessions:
        if not isinstance(session, dict):
            continue
        mark = "*" if session.get("session_id") == selected else " "
        context.say(
            f" {mark} {session.get('session_id')}  {session.get('state')}  {session.get('origin')}"
            f"  created {session.get('created_at')}  last used {session.get('last_used_at') or '-'}"
        )
        if session.get("purpose"):
            context.say(f"      {session.get('purpose')}")
    if selected is not None:
        context.say(f"  * selected, revision {selection.get('revision')}")
    return EXIT_SUCCEEDED
