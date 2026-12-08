"""``orbital-bridge selection [--transitions] [--sessions]``: read the selection (plan R1a 7.5).

It prints ``GET /v2/selection`` as one JSON object: the engagement, the selected session and
its revision, the working state, a pending request, holds and the last transition.
``--transitions`` adds the selection's transitions and ``--sessions`` the engagement's
sessions, under those keys.
"""

from __future__ import annotations

import argparse
import os
from typing import Any

from orbital_core.bridges.cli.utils import (
    EXIT_SUCCEEDED,
    add_client_options,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.client.session_client import MAX_TRANSITIONS_PAGE
from orbital_core.bridges.models.error_detail import ErrorDetail


class SelectionCommand:
    """Read the selection, and optionally its transitions and the sessions."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "selection",
            allow_abbrev=False,
            help="read the selected session, its revision and the working state",
            description="Print the selection as one JSON object.",
        )
        parser.add_argument(
            "--transitions", action="store_true", help="add the selection's transitions"
        )
        parser.add_argument("--sessions", action="store_true", help="add the engagement's sessions")
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        snapshot = client.selection()
        if isinstance(snapshot, ErrorDetail):
            return _failed(snapshot)
        document: dict[str, Any] = dict(snapshot)
        if args.transitions:
            entries: list[Any] = []
            after = 0
            while True:
                page = client.transitions(after=after, limit=MAX_TRANSITIONS_PAGE)
                if isinstance(page, ErrorDetail):
                    return _failed(page)
                found = page.get("transitions")
                if not isinstance(found, list):
                    break
                entries.extend(found)
                following = page.get("next_after")
                if len(found) < MAX_TRANSITIONS_PAGE or not isinstance(following, int):
                    break
                after = following
            document["transitions"] = entries
        if args.sessions:
            sessions = client.sessions()
            if isinstance(sessions, ErrorDetail):
                return _failed(sessions)
            document["sessions"] = sessions.get("sessions")
        print_json(document)
        return EXIT_SUCCEEDED


def _failed(detail: ErrorDetail) -> int:
    print_json({"status": detail.code.category.value, "error": detail.to_dict()})
    return exit_code_for(detail.code.category)
