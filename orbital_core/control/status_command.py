"""``orbital-control status``: the engagement, the selection, the working state, holds and the
enforcement points, from the host's selection snapshot (plan R1a 7.2, 7.5, 7.6). R2 (section
6.6, D20): while the host store defers new tasks, its measurement, and below the free-space
floor the processes holding its files open."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.utils import SELECTION_PATH
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json


def register(commands: Any) -> None:
    parser = commands.add_parser(
        "status", help="the engagement, the selection, holds and the enforcement points"
    )
    parser.add_argument("--json", action="store_true", help="print the snapshot as JSON")
    parser.set_defaults(run=run_status)


def run_status(args: argparse.Namespace, context: CommandContext) -> int:
    snapshot = context.client.get(SELECTION_PATH)
    if args.json:
        print_json(snapshot, context.out)
        return EXIT_SUCCEEDED
    for line in render_snapshot(snapshot):
        context.say(line)
    return EXIT_SUCCEEDED


def _get(document: Any, *keys: str) -> Any:
    value = document
    for key in keys:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def render_snapshot(snapshot: Mapping[str, Any]) -> list[str]:
    """The snapshot, as lines."""
    lines = [
        f"Host service {snapshot.get('host_instance_id')}, as of {snapshot.get('as_of')}",
        f"  authorization epoch: {snapshot.get('authorization_epoch')}",
    ]
    engagement = snapshot.get("engagement")
    if not isinstance(engagement, Mapping):
        lines.append("  engagement: none (orbital-control engagement create)")
    else:
        lines.append(
            f"  engagement: {engagement.get('engagement_id')} ({engagement.get('mode')}), "
            f"Codex thread {engagement.get('codex_thread_id') or '-'}"
        )
        lines.append(f"    working root: {engagement.get('workdir')}")
    selection = snapshot.get("selection")
    if isinstance(selection, Mapping):
        lines.append(
            f"  selection: session {selection.get('claude_session_id')}, revision "
            f"{selection.get('revision')}, committed {selection.get('committed_at')}"
        )
    else:
        lines.append("  selection: none")
    working = snapshot.get("working")
    if isinstance(working, Mapping):
        task = working.get("task_id")
        reason = working.get("reason")
        lines.append(
            f"  working: {working.get('state')} since {working.get('since')}"
            + (f", task {task}" if task else "")
            + (f" ({reason})" if reason else "")
        )
        leftovers = working.get("leftover_pids") or []
        if leftovers:
            lines.append(f"    leftover processes: {', '.join(str(pid) for pid in leftovers)}")
    pending = snapshot.get("pending_request")
    if isinstance(pending, Mapping):
        lines.append(
            f"  pending request: {pending.get('request_id')} ({pending.get('kind')}), "
            f"expires {pending.get('request_expires_at') or '-'}"
        )
    holds = snapshot.get("holds") or []
    lines.append(f"  holds: {len(holds)}")
    for hold in holds:
        if isinstance(hold, Mapping):
            lines.append(
                f"    - {hold.get('hold_id')} {hold.get('kind')} since {hold.get('opened_at')}"
            )
    transition = snapshot.get("transition")
    if isinstance(transition, Mapping):
        lines.append(
            f"  transition in progress: {transition.get('transition_id')} at "
            f"{transition.get('event')}"
        )
    last = snapshot.get("last_transition")
    if isinstance(last, Mapping):
        lines.append(
            f"  last transition: {last.get('transition_id')} {last.get('kind')} {last.get('event')}"
        )
    failure = snapshot.get("last_activation_failure")
    if isinstance(failure, Mapping):
        lines.append(
            f"  last activation failure: {failure.get('code')} ({failure.get('transition_id')})"
        )
    executor = snapshot.get("executor")
    lines.append(
        f"  executor: {'reachable' if _get(executor, 'reachable') else 'unreachable'}, epoch "
        f"{_get(executor, 'epoch') or '-'}, last applied {_get(executor, 'last_applied_sequence')}"
    )
    launcher = _get(snapshot, "enforcement", "launcher")
    lines.append(
        f"  launcher: {'reachable' if _get(launcher, 'reachable') else 'unreachable'}, instance "
        f"{_get(launcher, 'instance') or '-'}, Claude Code {_get(launcher, 'claude_code') or '-'}, "
        f"open dispatch {_get(launcher, 'open_dispatch') or '-'}, gate refusals since start "
        f"{_get(launcher, 'gate_refusals_since_start')}"
    )
    relay = _get(snapshot, "enforcement", "relay")
    lines.append(f"  relay: {'reachable' if _get(relay, 'reachable') else 'unreachable'}")
    for name, condition in (
        ("host", _get(snapshot, "enforcement", "host", "store")),
        ("launcher", _get(launcher, "store")),
        ("executor", _get(executor, "store")),
    ):
        if _get(condition, "writable") is False:
            lines.append(
                f"  {name} store: cannot be written since {_get(condition, 'since')} "
                f"({_get(condition, 'detail')}); nothing is taken in or dispatched"
            )
    lines.extend(_physical_lines(_get(snapshot, "enforcement", "host", "physical")))
    return lines


def _physical_lines(physical: Any) -> list[str]:
    """R2 section 6.6 (D20): the host store as last measured, while it defers new tasks
    (``store_physical``); below the free-space floor, what is still written and the processes
    reported holding the store's files open."""
    if not isinstance(physical, Mapping) or physical.get("admits") is not False:
        return []
    measured = physical.get("measured")
    lines = [
        f"  host store measured {_get(measured, 'at')}: {_get(measured, 'used_bytes')} bytes "
        f"in use (limit {physical.get('limit_bytes')}), {_get(measured, 'volume_free_bytes')} "
        f"bytes free on its volume (floor {physical.get('free_space_min_bytes')}); new tasks "
        "are deferred (store_physical)"
    ]
    if physical.get("at_floor") is True:
        lines.append(
            "    below the free-space floor: only settlement, receipts and lifecycle events "
            "are written"
        )
    pinned = physical.get("reader_pinned")
    if isinstance(pinned, Mapping):
        holders = [item for item in pinned.get("holders") or [] if isinstance(item, Mapping)]
        names = ", ".join(f"{item.get('pid')} ({item.get('command') or '?'})" for item in holders)
        lines.append(
            f"    processes holding its files open since {pinned.get('since')}: "
            f"{names or 'none found'}; end the reader that pins its log"
        )
    return lines
