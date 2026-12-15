"""``orbital-control executor [--json]``: the executor link and, per task, the reports the
executor has received and the host service has ingested, by class (plan R2 sections 6.2, 7.4).

``GET /v2/operator/executor`` is the executor link as the host keeps it (reachable, instance,
epoch, the commands still unanswered, the executor's hello) and ``tasks``: every task whose
reports are still pending, then the most recently finished, each with the executor's counts as
the host last read them beside the host's own, its reporting state and why, the final sequence
by class, and the reports cut off or refused. A report the executor holds and the host has not
ingested shows as received above ingested. R2 (section 6.6): ``outbox`` is the executor
outbox's free capacity as its last answer stated it, and ``grants`` the executor grants the
host has not settled, by state, with whether they are reconciled since the last restart (until
they are, nothing is dispatched). ``--json`` prints the answer as the host gives it. Reading
changes nothing.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.models.event_class import EventClass
from orbital_core.bridges.utils import OPERATOR_EXECUTOR_PATH
from orbital_core.control.launcher_command import render_link
from orbital_core.control.utils import EXIT_SUCCEEDED, CommandContext, print_json


def register(commands: Any) -> None:
    parser = commands.add_parser(
        "executor", help="the executor link and each task's reports, received and ingested"
    )
    parser.add_argument("--json", action="store_true", help="print the answer as JSON")
    parser.set_defaults(run=run_executor)


def run_executor(args: argparse.Namespace, context: CommandContext) -> int:
    document = context.client.get(OPERATOR_EXECUTOR_PATH)
    if args.json:
        print_json(document, context.out)
        return EXIT_SUCCEEDED
    for line in render_link(document):
        context.say(line)
    hello = document.get("hello")
    if isinstance(hello, Mapping):
        versions = hello.get("versions")
        version = versions.get("executor") if isinstance(versions, Mapping) else None
        context.say(
            f"  executor {version or '-'}, started {hello.get('started_at')}, test profile "
            f"{'on' if hello.get('test_profile') else 'off'}"
        )
    for line in render_capacity(document):
        context.say(line)
    tasks = [item for item in document.get("tasks") or [] if isinstance(item, Mapping)]
    context.say(f"  tasks: {len(tasks)} (reports pending first, then the latest finished)")
    for task in tasks:
        for line in render_task(task):
            context.say(line)
    return EXIT_SUCCEEDED


def render_capacity(document: Mapping[str, Any]) -> list[str]:
    """R2 (section 6.6): the outbox's free capacity as the executor last stated it, and the
    executor grants the host has not settled, with whether they are reconciled."""
    lines: list[str] = []
    outbox = document.get("outbox")
    if isinstance(outbox, Mapping):
        free = outbox.get("free")
        stated = f"stated at {outbox.get('at')}"
        if outbox.get("epoch") != document.get("epoch"):
            stated += " under an earlier executor epoch"
        if isinstance(free, int) and not isinstance(free, bool):
            lines.append(f"  outbox: {free // 1024} KiB free ({free} bytes), {stated}")
        else:
            lines.append(
                "  outbox: free capacity unknown (the executor could not read its record), "
                + stated
            )
    else:
        lines.append("  outbox: no answer has stated its free capacity yet")
    grants = document.get("grants")
    if isinstance(grants, Mapping):
        settled = (
            "reconciled"
            if grants.get("reconciled")
            else "not reconciled since a restart: nothing is dispatched until they are"
        )
        lines.append(
            f"  grants not settled: {grants.get('requested')} asked for, "
            f"{grants.get('granted')} granted, {grants.get('cancelling')} to cancel; {settled}"
        )
    return lines


def render_task(task: Mapping[str, Any]) -> list[str]:
    """One task's reports: its state and why, each class received, ingested and final, and the
    reports cut off or refused."""
    reason = task.get("reason")
    lines = [
        f"    {task.get('task_id')}  reports {task.get('reports_state')}"
        + (f" ({reason})" if reason else "")
    ]
    received = task.get("received")
    ingested = task.get("ingested")
    final = task.get("final_sequence")
    for name in (EventClass.CONTROL.value, EventClass.PROGRESS.value):
        held = received.get(name) if isinstance(received, Mapping) else None
        kept = ingested.get(name, 0) if isinstance(ingested, Mapping) else 0
        last = final.get(name) if isinstance(final, Mapping) else None
        text = f"      {name}: received {'-' if held is None else held}, ingested {kept}"
        if isinstance(held, int) and isinstance(kept, int) and held > kept:
            text += f" ({held - kept} not ingested)"
        if last is not None:
            text += f", final sequence {last}"
        lines.append(text)
    lines.append(
        f"      cut off {task.get('cut_off')}, refused {task.get('refused_reports')} "
        f"(late {task.get('refused_late')})"
    )
    return lines
