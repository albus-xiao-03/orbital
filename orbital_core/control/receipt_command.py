"""``orbital-control receipt TASK_ID REPLY_ID [--json]``: a reply's receipt, read through the
operator socket (plan R2 sections 6.3, 7.1, 7.4).

``GET /v2/tasks/<id>/replies/<reply_id>`` is read once. The receipt is shown as the reply, its
task and its level; its question and body (size and digest, never the text); each level
recorded, with its time and what established it; the forward's state; the served count the
host last learned; the refusals recorded beside the levels; and, when the host took in the
executor's receipt (``imported``: its own record lost and the receipt imported, or facts that
a reply sent again added), when and from which executor store. ``--json`` prints the host's
answer as it is. Reading changes nothing.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.models.receipt_level import ReceiptLevel
from orbital_core.bridges.models.reply_receipt import TASK_REPLIES
from orbital_core.bridges.models.utils import is_task_id
from orbital_core.bridges.utils import V2_TASKS_PATH, join_path
from orbital_core.control.control_client import ControlError
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json


def register(commands: Any) -> None:
    parser = commands.add_parser("receipt", help="a reply's receipt, read through the host")
    parser.add_argument("task_id", metavar="TASK_ID")
    parser.add_argument("reply_id", metavar="REPLY_ID")
    parser.add_argument("--json", action="store_true", help="print the host's answer as JSON")
    parser.set_defaults(run=run_receipt)


def run_receipt(args: argparse.Namespace, context: CommandContext) -> int:
    if not is_task_id(args.task_id):
        raise ControlError(f"TASK_ID must be a task id, not {args.task_id!r}")
    if not is_task_id(args.reply_id):
        raise ControlError(f"REPLY_ID must be a reply id, not {args.reply_id!r}")
    document = context.client.get(
        join_path(V2_TASKS_PATH, args.task_id, TASK_REPLIES, args.reply_id)
    )
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    receipt = document.get("receipt")
    if not isinstance(receipt, Mapping):
        raise ControlError("the host's answer holds no receipt")
    for line in render_receipt(receipt):
        context.say(line)
    return EXIT_SUCCEEDED


def render_receipt(receipt: Mapping[str, Any]) -> list[str]:
    """The reply and its level, its question and body, each level recorded, the forward, the
    served count, the refusals and any import."""
    lines = [
        f"reply {receipt.get('reply_id')} of task {receipt.get('task_id')}: {receipt.get('level')}",
        f"  question {receipt.get('question_event_id')}; body {receipt.get('body_bytes')} bytes, "
        f"sha256 {receipt.get('body_sha256')}",
    ]
    levels = receipt.get("levels")
    if isinstance(levels, Mapping):
        for level in ReceiptLevel:
            record = levels.get(level.value)
            if isinstance(record, Mapping):
                detail = {key: value for key, value in record.items() if key != "at"}
                lines.append(
                    f"  {level.value}  {record.get('at')}"
                    + (f"  {_pairs(detail)}" if detail else "")
                )
    forwarding = receipt.get("forwarding")
    if isinstance(forwarding, Mapping):
        reason = forwarding.get("reason")
        at = forwarding.get("at")
        lines.append(
            f"  forward {forwarding.get('state')}"
            + (f" ({reason})" if reason else "")
            + f", command {forwarding.get('command_id')}"
            + (f", learned at {at}" if at else "")
        )
    if receipt.get("served_count"):
        lines.append(
            f"  served {receipt.get('served_count')} times, as learned at "
            f"{receipt.get('served_count_at')}"
        )
    for refusal in receipt.get("refusals") or []:
        if isinstance(refusal, Mapping):
            lines.append(
                f"  refused {refusal.get('kind')} ({refusal.get('reason')}) at {refusal.get('at')}"
            )
    imported = receipt.get("imported")
    if isinstance(imported, Mapping):
        source = imported.get("receipt")
        executor = source if isinstance(source, Mapping) else {}
        lines.append(
            f"  imported at {imported.get('at')} from the executor's receipt (store "
            f"{executor.get('instance_id')}, epoch {executor.get('epoch')}, stored at "
            f"{executor.get('stored_at')})"
        )
    return lines


def _pairs(detail: Mapping[str, Any]) -> str:
    """The record as sorted ``key=value`` pairs, a value other than text as compact JSON."""
    return " ".join(
        f"{key}={value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))}"
        for key, value in sorted(detail.items())
    )
