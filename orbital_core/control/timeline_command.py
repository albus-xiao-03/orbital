"""``orbital-control timeline [--json]``: the host's timeline, every entry oldest first (plan R1a
7.5, 8.7; R1a-07).

The timeline records what section 8.7 lists: admissions and attestation consumptions, dispatches
opened and closed, gate refusals and freezes, commands, launches, settlements, leftovers and their
termination, requests, decisions, transition events, A's drain hold, each task's intake and
commitment, deferrals, expiries, cutoffs passed, extensions, supersession at a new epoch,
cancellations, holds, epochs, starts and stops. Each entry holds ids, sizes, states and times,
never a prompt, a brief, a response, a credential or a signature.

``GET /v2/operator/timeline`` is read through the operator socket, page after page. Each entry is
shown as its sequence number, its time, its kind, its subject and its detail (``key=value``,
sorted); ``--json`` exports every entry as one JSON object. Reading it changes nothing.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.utils import TIMELINE_PATH
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json

# The host's largest page (section 7.3's reads, ``MAX_PAGE``).
PAGE = 500


def register(commands: Any) -> None:
    parser = commands.add_parser("timeline", help="the host's timeline, oldest first")
    parser.add_argument("--json", action="store_true", help="export the timeline as JSON")
    parser.set_defaults(run=run_timeline)


def read_timeline(context: CommandContext) -> list[dict[str, Any]]:
    """Every timeline entry, oldest first, every page read."""
    entries: list[dict[str, Any]] = []
    after = 0
    while True:
        page = context.client.get(TIMELINE_PATH, {"after": after, "limit": PAGE})
        found = [item for item in page.get("entries") or [] if isinstance(item, dict)]
        entries.extend(found)
        following = page.get("next_after")
        if len(found) < PAGE or not isinstance(following, int) or following <= after:
            break
        after = following
    return entries


def run_timeline(args: argparse.Namespace, context: CommandContext) -> int:
    entries = read_timeline(context)
    if args.json:
        print_json({"entries": entries}, context.out)
        return EXIT_SUCCEEDED
    if not entries:
        context.say("The timeline is empty.")
        return EXIT_SUCCEEDED
    for entry in entries:
        detail = entry.get("detail")
        shown = _pairs(detail) if isinstance(detail, Mapping) else ""
        context.say(
            f"{entry.get('seq')}  {entry.get('at')}  {entry.get('kind')}  "
            f"{entry.get('subject') or '-'}{'  ' + shown if shown else ''}"
        )
    return EXIT_SUCCEEDED


def _pairs(detail: Mapping[str, Any]) -> str:
    """The detail as sorted ``key=value`` pairs, a value other than text as compact JSON."""
    return " ".join(
        f"{key}={value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))}"
        for key, value in sorted(detail.items())
    )
