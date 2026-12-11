"""``orbital-bridge retries list`` · ``retries purge [TASK_ID]``: show or delete ``delegate``'s
retry records (plan R2 sections 6.7, 7.4).

``list`` prints one NDJSON line per record, oldest first (``{"type": "record", ...}`` with the
record's fields; a file that cannot be used is ``{"type": "unreadable", "task_id",
"problem"}``), then ``{"type": "summary", "records", "pending", "unreadable", "directory"}``.
``purge`` deletes the record of TASK_ID, or every record (files that cannot be used included),
and prints ``{"type": "purged", "count"}``. Both first delete the expired records, as every use
of the store does. Exit 0; 2 for a usage or configuration error, an unusable directory
included. Neither contacts the host.
"""

from __future__ import annotations

import argparse
import os

from orbital_core.bridges.cli.utils import EXIT_SUCCEEDED, print_json, usage_error
from orbital_core.bridges.client.retry_record import RetryState, RetryStore
from orbital_core.bridges.models.utils import is_task_id


class RetriesCommand:
    """Show or delete the retry records ``delegate`` keeps."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "retries",
            allow_abbrev=False,
            help="show or delete delegate's retry records (NDJSON)",
            description=(
                "Show or delete the retry records delegate writes before it sends a task. A "
                "record holds the brief's size and digest, never its text; it is deleted once "
                "its settled task is read, after 24 hours while its outcome is unknown, or "
                "7 days after its outcome was learned. The directory is "
                "$ORBITAL_RETRY_RECORD_DIR (default ~/.local/state/orbital/retries)."
            ),
        )
        actions = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
        listing = actions.add_parser(
            "list",
            allow_abbrev=False,
            help="the records, oldest first, then a summary",
            description="Print one NDJSON line per retry record, oldest first, then a summary.",
        )
        listing.set_defaults(handler=self.run_list)
        purge = actions.add_parser(
            "purge",
            allow_abbrev=False,
            help="delete one record, or every record",
            description="Delete the retry record of TASK_ID, or every retry record.",
        )
        purge.add_argument(
            "task_id",
            nargs="?",
            metavar="TASK_ID",
            help="the task whose record is deleted (default: every record)",
        )
        purge.set_defaults(handler=self.run_purge)

    def run_list(self, args: argparse.Namespace) -> int:
        try:
            store = RetryStore.from_env(os.environ)
            records, unreadable = store.listing()
        except ValueError as exc:
            return usage_error(str(exc))
        for record in records:
            print_json({"type": "record", **record.to_dict()})
        for item in unreadable:
            print_json(item.to_dict())
        print_json(
            {
                "type": "summary",
                "records": len(records),
                "pending": sum(1 for record in records if record.state is RetryState.PENDING),
                "unreadable": len(unreadable),
                "directory": str(store.directory),
            }
        )
        return EXIT_SUCCEEDED

    def run_purge(self, args: argparse.Namespace) -> int:
        if args.task_id is not None and not is_task_id(args.task_id):
            return usage_error("TASK_ID must be a canonical, lowercase UUID version 4")
        try:
            count = RetryStore.from_env(os.environ).purge(args.task_id)
        except ValueError as exc:
            return usage_error(str(exc))
        print_json({"type": "purged", "count": count})
        return EXIT_SUCCEEDED
