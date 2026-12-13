"""``orbital-bridge receipt TASK_ID REPLY_ID [--wait-for acknowledged|used] [--max-wait S]``:
a reply's receipt (plan R2 sections 6.3, 7.1, 7.4).

It prints one line, ``{"task_id", "receipt"}``: the host's receipt for the reply, as the host
keeps it. The receipt shows each level recorded, with its time and what established it
(``accepted``; ``forwarded``; ``served``, with the count then; ``acknowledged``, with the digest
the worker's helper confirmed; ``not_delivered``, with its reason; ``used``, with the worker's
summary) and ``level``, the highest; the forward's state (``unconfirmed``, ``confirmed``,
``refused`` or ``unknown``, with its reason); the last served count the host learned; the
refusals recorded beside the levels; and the executor's receipt when the host's record was
imported from it. ``served`` is diagnostic: ``acknowledged`` shows that the worker received the
reply, and ``used`` is the worker's own statement that it used it.

``--wait-for`` reads until the receipt shows that level itself, until it can no longer show it
(``not_delivered``) or until ``--max-wait`` (default 25 s) has passed, each read waiting on the
host for at most 25 s, and prints the last receipt read. A failure prints ``{"task_id",
"reply_id", "status", "error"}``, after the last receipt read if there is one. Reading never
changes the reply.

Exit codes: 0 read (with ``--wait-for``, the level reached); 6 the level not reached in time;
4 communication error; 5 refused (``reply_not_found``: the host holds no such reply of this
task); 2 usage.
"""

from __future__ import annotations

import argparse
import math
import os

from orbital_core.bridges.cli.utils import (
    EXIT_RUNNING,
    EXIT_SUCCEEDED,
    add_client_options,
    build_session_client,
    exit_code_for,
    print_json,
    usage_error,
)
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.event_page import MAX_WAIT_SECONDS
from orbital_core.bridges.models.receipt_level import WAITABLE_LEVELS, ReceiptLevel
from orbital_core.bridges.models.reply_receipt import ReplyReceipt
from orbital_core.bridges.models.utils import is_task_id

WAITABLE = tuple(sorted(level.value for level in WAITABLE_LEVELS))
"""``--wait-for``'s choices: ``acknowledged`` and ``used``."""


class ReceiptCommand:
    """Show a reply's receipt, once or waiting for a level."""

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "receipt",
            allow_abbrev=False,
            help="show a reply's receipt",
            description="Print the host's receipt for a reply: its levels with their times, "
            "the forward's state and what was refused. --wait-for reads until that level is "
            "recorded or --max-wait passes. Reading never changes the reply.",
        )
        parser.add_argument("task_id", metavar="TASK_ID", help="the task the reply answers")
        parser.add_argument("reply_id", metavar="REPLY_ID", help="the id reply printed")
        parser.add_argument(
            "--wait-for",
            choices=WAITABLE,
            default=None,
            help="read until the receipt shows this level (acknowledged: the worker received "
            "the reply; used: the worker says it used it)",
        )
        parser.add_argument(
            "--max-wait",
            type=float,
            default=None,
            metavar="SECONDS",
            help="with --wait-for, how long to read on (default 25)",
        )
        add_client_options(parser)
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        if not is_task_id(args.task_id):
            return usage_error("TASK_ID must be a canonical, lowercase UUID version 4")
        if not is_task_id(args.reply_id):
            return usage_error("REPLY_ID must be a canonical, lowercase UUID version 4")
        if args.max_wait is not None and args.wait_for is None:
            return usage_error("--max-wait needs --wait-for")
        max_wait = float(MAX_WAIT_SECONDS) if args.max_wait is None else args.max_wait
        if not math.isfinite(max_wait) or max_wait < 0:
            return usage_error("--max-wait must be a non-negative number")
        try:
            client = build_session_client(args, os.environ)
        except ValueError as exc:
            return usage_error(str(exc))
        if args.wait_for is None:
            found = client.receipt(args.task_id, args.reply_id)
            if isinstance(found, ErrorDetail):
                return _failed(args, found)
            _print_receipt(args.task_id, found)
            return EXIT_SUCCEEDED
        waited = client.wait_receipt(
            args.task_id,
            args.reply_id,
            ReceiptLevel(args.wait_for),
            max_wait_seconds=max_wait,
        )
        if waited.receipt is not None:
            _print_receipt(args.task_id, waited.receipt)
        if waited.error is not None:
            return _failed(args, waited.error)
        return EXIT_SUCCEEDED if waited.reached else EXIT_RUNNING


def _print_receipt(task_id: str, receipt: ReplyReceipt) -> None:
    print_json({"task_id": task_id, "receipt": receipt.to_dict()})


def _failed(args: argparse.Namespace, error: ErrorDetail) -> int:
    """The failure's line; its category's exit code (4 communication error, 5 refused)."""
    print_json(
        {
            "task_id": args.task_id,
            "reply_id": args.reply_id,
            "status": error.code.category.value,
            "error": error.to_dict(),
        }
    )
    return exit_code_for(error.code.category)
