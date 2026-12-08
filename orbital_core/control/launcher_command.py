"""``orbital-control launcher record`` and ``orbital-control relay attestations``: the records of
the two enforcement points outside the host, read through the host (plan R1a 7.3, 7.5).

``launcher record [--dispatch ID] [--transition ID] [--since T]``: the launcher link, its
hello (versions, the qualification records that apply), the commands still unanswered and the
launcher's record: ids, digests, gate decisions, freezes, admissions and times.
``relay attestations [--thread ID]``: the relay link and its attestation ledger. Neither holds
text or credentials.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.models.utils import is_uuid
from orbital_core.bridges.utils import OPERATOR_LAUNCHER_PATH, OPERATOR_RELAY_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.utils import (
    EXIT_SUCCEEDED,
    CommandContext,
    order_time,
    parse_moment,
    print_json,
)


def register(commands: Any) -> None:
    launcher = commands.add_parser("launcher", help="the launcher's record")
    actions = launcher.add_subparsers(dest="action", metavar="ACTION", required=True)
    record = actions.add_parser("record", help="the launcher's record, read through the host")
    record.add_argument("--dispatch", metavar="ID")
    record.add_argument("--transition", metavar="ID")
    record.add_argument("--since", metavar="T", help="a time with its offset")
    record.add_argument("--after", metavar="SEQUENCE", type=int, default=0)
    record.add_argument("--limit", metavar="N", type=int, default=100)
    record.add_argument("--json", action="store_true", help="print the answer as JSON")
    record.set_defaults(run=run_launcher_record)
    relay = commands.add_parser("relay", help="the relay's attestations")
    relay_actions = relay.add_subparsers(dest="action", metavar="ACTION", required=True)
    attestations = relay_actions.add_parser(
        "attestations", help="the relay's attestation ledger, read through the host"
    )
    attestations.add_argument("--thread", metavar="ID")
    attestations.add_argument("--json", action="store_true", help="print the answer as JSON")
    attestations.set_defaults(run=run_relay_attestations)


def _id(value: str | None, option: str) -> str | None:
    if value is not None and not is_uuid(value):
        raise ControlError(f"{option} must be an id, not {value!r}")
    return value


def run_launcher_record(args: argparse.Namespace, context: CommandContext) -> int:
    since = None
    if args.since:
        try:
            since = order_time(parse_moment(args.since, "--since"))
        except ValueError as exc:
            raise ControlError(str(exc)) from None
    document = context.client.get(
        OPERATOR_LAUNCHER_PATH,
        {
            "dispatch": _id(args.dispatch, "--dispatch"),
            "transition": _id(args.transition, "--transition"),
            "since": since,
            "after": args.after or None,
            "limit": args.limit,
        },
    )
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    for line in render_link(document):
        context.say(line)
    hello = document.get("hello")
    if isinstance(hello, Mapping):
        versions = hello.get("versions") or {}
        context.say(
            f"  launcher {versions.get('launcher')}, Claude Code {versions.get('claude_code')}, "
            f"Landlock ABI {versions.get('landlock_abi')}, test profile "
            f"{'on' if hello.get('test_profile') else 'off'}"
        )
        context.say(f"  managed settings: sha256 {versions.get('managed_settings_sha256')}")
        qualification = hello.get("qualification") or []
        if not qualification:
            context.say("  qualified modes: none (real briefs are refused, D32)")
        for item in qualification:
            if isinstance(item, Mapping):
                context.say(
                    f"  qualification: {item.get('mode')} on {item.get('claude_code')}: "
                    f"{'qualified' if item.get('qualified') else 'not qualified'} "
                    f"({item.get('basis')}; runs {', '.join(item.get('run_ids') or []) or '-'})"
                )
    record = document.get("record")
    if not isinstance(record, Mapping):
        context.say(f"  record: unavailable ({document.get('record_error') or 'no answer'})")
        return EXIT_SUCCEEDED
    entries = record.get("records") or []
    context.say(f"  record: {len(entries)} entries (last sequence {record.get('last_sequence')})")
    for entry in entries:
        if isinstance(entry, Mapping):
            context.say("    " + render_entry(entry))
    return EXIT_SUCCEEDED


def run_relay_attestations(args: argparse.Namespace, context: CommandContext) -> int:
    document = context.client.get(OPERATOR_RELAY_PATH, {"thread": _id(args.thread, "--thread")})
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    for line in render_link(document):
        context.say(line)
    attestations = document.get("attestations")
    if attestations is None:
        context.say(
            f"  attestations: unavailable ({document.get('attestations_error') or 'no answer'})"
        )
        return EXIT_SUCCEEDED
    context.say(f"  attestations: {len(attestations)}")
    for item in attestations:
        if not isinstance(item, Mapping):
            continue
        context.say(
            f"    {item.get('attestation_id')} {item.get('state')} {item.get('operation')} "
            f"digest {item.get('content_digest')}"
        )
        context.say(
            f"      thread {item.get('codex_thread_id')} item {item.get('item_id')}, observed "
            f"{item.get('observed_at')}, valid until {item.get('valid_until')}"
            + (
                f", consumed by {item.get('bound_kind')} {item.get('consumed_by')}"
                if item.get("consumed_by")
                else ""
            )
        )
    return EXIT_SUCCEEDED


def render_link(document: Mapping[str, Any]) -> list[str]:
    """A component link as the host keeps it."""
    lines = [
        f"{document.get('link')} link: "
        f"{'reachable' if document.get('reachable') else 'unreachable'}, instance "
        f"{document.get('instance_id') or '-'}, epoch {document.get('epoch') or '-'}",
        f"  last sequence sent {document.get('last_sequence_sent')}, updated "
        f"{document.get('updated_at')}",
    ]
    unanswered = document.get("unanswered_commands") or []
    for command in unanswered:
        if isinstance(command, Mapping):
            lines.append(
                f"  unanswered: {command.get('command_id')} #{command.get('sequence')} "
                f"{command.get('kind')} since {command.get('recorded_at')}"
            )
    return lines


def render_entry(entry: Mapping[str, Any]) -> str:
    """One record entry: sequence, time, kind, the ids it concerns and its detail."""
    ids = [
        f"{name} {entry.get(key)}"
        for name, key in (
            ("dispatch", "dispatch_id"),
            ("transition", "transition_id"),
            ("session", "session_id"),
        )
        if entry.get(key)
    ]
    detail = entry.get("detail") or {}
    text = json.dumps(detail, sort_keys=True, separators=(",", ":")) if detail else ""
    head = (f"#{entry.get('sequence')}", str(entry.get("at")), str(entry.get("kind")))
    return " ".join(part for part in (*head, *ids, text) if part)
