"""``orbital-control mode [interactive|headless] [--json]``: the engagement's execution mode,
shown, or switched by you (plan R3 D9, section 5.4).

``orbital-control mode`` reads ``GET /v2/operator/mode``: the open engagement and its mode; the
four values a switch is checked against, which are the selected session and the selection's
revision, and the launcher's live terminal (else the last one whose run was over) with its
writer's generation, shown whether or not a session is selected; and that terminal's state as
the host shows it. ``--json`` prints the answer as the host gives it. Reading changes nothing.

``orbital-control mode interactive`` (or ``headless``) reads the same document, then asks the
host to switch (``POST /v2/operator/mode``) with the engagement, the mode and those four
values, under a new request id. The host records the request as the app's
``engagement.set_mode`` and checks the values as it records it: a switch from another state
than the one read is denied ``stale_fence``, and the command can be run again. A switch to
interactive from headless, with a session selected and no live process, starts the interactive
process; a switch to headless while a process is live ends it through the launcher's ordinary
end; any other switch only sets the mode. The host sets the mode when it commits the switch and
records a timeline entry of kind ``execution_mode`` whose detail names the request: the command
prints the host's answer, then that entry. A start or an end is then the launcher's, and
``orbital-control mode`` shows where it stands. ``--json`` prints the answer and the entry as
one object.

Exit 0 once the switch is committed, 1 when it is denied or the host refuses the request.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from orbital_core.bridges.models.execution_mode import ExecutionMode
from orbital_core.bridges.models.utils import format_time, new_task_id
from orbital_core.bridges.utils import OPERATOR_MODE_PATH
from orbital_core.control.control_client import ControlError
from orbital_core.control.timeline_command import read_timeline
from orbital_core.control.utils import EXIT_FAILED, EXIT_SUCCEEDED, CommandContext, print_json
from orbital_core.host.messages.command_outcome import (
    COMMITTED_STATES,
    CommandOutcome,
    CommandState,
    Endpoint,
)
from orbital_core.host.messages.command_request import CommandName, SetModeArgs

MODES = (ExecutionMode.INTERACTIVE.value, ExecutionMode.HEADLESS.value)
"""The modes a switch names, in the order the help lists them."""
TIMELINE_KIND = "execution_mode"
"""The kind of the timeline entry the host records with a committed switch."""
STALE_FENCE = "stale_fence"
"""The reason of a switch denied because the state changed after it was read."""


def register(commands: Any) -> None:
    parser = commands.add_parser(
        "mode", help="the engagement's execution mode: show it, or switch it"
    )
    parser.add_argument(
        "mode", nargs="?", choices=MODES, help="switch to this mode (without it: show the mode)"
    )
    parser.add_argument("--json", action="store_true", help="print the host's answer as JSON")
    parser.set_defaults(run=run_mode)


def run_mode(args: argparse.Namespace, context: CommandContext) -> int:
    document = context.client.get(OPERATOR_MODE_PATH)
    if args.mode is None:
        if args.json:
            print_json(document, context.out)
            return EXIT_SUCCEEDED
        for line in render_mode(document):
            context.say(line)
        return EXIT_SUCCEEDED
    return switch_mode(context, document, ExecutionMode(args.mode), as_json=args.json)


def switch_mode(
    context: CommandContext, document: Mapping[str, Any], mode: ExecutionMode, *, as_json: bool
) -> int:
    """Switch to *mode* from the state *document* shows: post the switch, then print the host's
    answer and, once the switch is committed, its timeline entry."""
    switch = switch_args(document, mode)
    request_id = new_task_id()
    answer = context.client.post(
        OPERATOR_MODE_PATH, {"request_id": request_id, "args": switch.to_dict()}
    )
    outcome = read_outcome(answer, request_id)
    committed = outcome.state in COMMITTED_STATES
    if as_json:
        entry = timeline_entry(context, request_id) if committed else None
        print_json({"answer": answer, "timeline_entry": entry}, context.out)
    else:
        for line in render_switch(outcome, mode):
            context.say(line)
        if committed:
            entry = timeline_entry(context, request_id)
            if entry is not None:
                context.say(render_entry(entry))
    return EXIT_SUCCEEDED if committed else EXIT_FAILED


def switch_args(document: Mapping[str, Any], mode: ExecutionMode) -> SetModeArgs:
    """The switch's arguments: *mode*, with the engagement and the four values *document*
    shows, a terminal without a session included."""
    if document.get("engagement_id") is None:
        raise ControlError("no engagement is open, so there is no mode to switch")
    values = {key: document.get(key) for key in SetModeArgs.KEYS}
    values["mode"] = mode.value
    try:
        return SetModeArgs.from_dict(values)
    except ValueError as exc:
        raise ControlError(f"the host's mode document cannot be switched from ({exc})") from None


def read_outcome(answer: Mapping[str, Any], request_id: str) -> CommandOutcome:
    """The switch's outcome in the host's *answer*; :class:`ControlError` when the answer is
    not a command's outcome, or is another command's."""
    try:
        outcome = CommandOutcome.from_dict(answer)
    except ValueError as exc:
        raise ControlError(f"the host's answer is not a command's outcome ({exc})") from None
    if outcome.request_id != request_id or outcome.command is not CommandName.ENGAGEMENT_SET_MODE:
        raise ControlError(
            f"the host answered for {outcome.command} {outcome.request_id}, not for the switch "
            f"{request_id}"
        )
    return outcome


def timeline_entry(context: CommandContext, request_id: str) -> dict[str, Any] | None:
    """The timeline entry of kind ``execution_mode`` whose detail names *request_id*, read as
    ``orbital-control timeline`` reads the timeline; ``None``, with a warning, when the timeline
    cannot be read or holds none."""
    try:
        entries = read_timeline(context)
    except ControlError as exc:
        context.warn(f"The switch is committed, but the timeline could not be read: {exc}")
        return None
    for entry in entries[::-1]:
        detail = entry.get("detail")
        if (
            entry.get("kind") == TIMELINE_KIND
            and isinstance(detail, Mapping)
            and detail.get("request_id") == request_id
        ):
            return entry
    context.warn(
        f"The switch is committed, but the timeline holds no {TIMELINE_KIND} entry for "
        f"request {request_id}."
    )
    return None


def render_mode(document: Mapping[str, Any]) -> list[str]:
    """The mode document: the engagement and its mode, the selection, and the terminal a switch
    names, with its state as the host shows it."""
    engagement_id = document.get("engagement_id")
    if engagement_id is None:
        return ["No engagement is open: the execution mode is an open engagement's."]
    lines = [f"Engagement {engagement_id}: execution mode {document.get('mode')}"]
    session_id = document.get("claude_session_id")
    if session_id is None:
        lines.append("  selection: no session selected")
    else:
        lines.append(
            f"  selection: session {session_id}, revision {document.get('selection_revision')}"
        )
    terminal_id = document.get("terminal_id")
    if terminal_id is None:
        lines.append("  terminal: none")
        return lines
    lines.append(
        f"  terminal: {terminal_id}, writer generation {document.get('writer_generation')}"
    )
    lines.extend(render_terminal(document.get("terminal")))
    return lines


def render_terminal(state: object) -> list[str]:
    """A terminal's state as the host shows it: its status and why, its place in the
    selection with its label, its writer, and the session and task it runs."""
    if not isinstance(state, Mapping):
        return ["    status: not shown by the host yet"]
    reason = state.get("reason")
    lines = [
        f"    status: {state.get('status')}" + (f" ({reason})" if reason else ""),
        f"    role: {state.get('role')} ({state.get('label')})",
    ]
    note = state.get("switch_note")
    if note:
        lines.append(f"    switch: {note}")
    writer = state.get("writer")
    if isinstance(writer, Mapping):
        lines.append(
            f"    writer: {writer.get('owner')} ({writer.get('label')}), generation "
            f"{writer.get('generation')}, since {writer.get('since')}"
        )
    for key, name in (("claude_session_id", "session"), ("task_id", "task")):
        value = state.get(key)
        if value is not None:
            lines.append(f"    {name}: {value}")
    return lines


def render_switch(outcome: CommandOutcome, mode: ExecutionMode) -> list[str]:
    """The host's answer to a switch to *mode*: its state, when, and what follows from it (a
    later state than ``committed`` comes only with a copy of an earlier request)."""
    reason = f" ({outcome.reason})" if outcome.reason else ""
    lines = [
        f"Switch to {mode.value} {outcome.state.value}{reason} at "
        f"{format_time(outcome.history[-1].at)} (request {outcome.request_id})."
    ]
    if outcome.state not in COMMITTED_STATES:
        if outcome.reason == STALE_FENCE:
            lines.append(
                "The engagement, its selection or the terminal changed after the mode was "
                "read; run the command again to switch from the state shown now."
            )
        return lines
    if outcome.state is not CommandState.COMMITTED:
        lines.append(f"The engagement's mode is {mode.value}.")
    elif outcome.endpoint is Endpoint.HOST:
        lines.append(
            f"The engagement's mode is {mode.value}; no process is started or ended for it."
        )
    elif mode is ExecutionMode.INTERACTIVE:
        lines.append(
            "The engagement's mode is interactive; the launcher starts the interactive "
            "process, and orbital-control mode shows its terminal."
        )
    else:
        lines.append(
            "The engagement's mode is headless; the launcher ends the interactive process, "
            "and orbital-control mode shows its terminal."
        )
    return lines


def render_entry(entry: Mapping[str, Any]) -> str:
    """The switch's timeline entry, as ``orbital-control timeline`` shows an entry."""
    detail = entry.get("detail")
    shown = detail if isinstance(detail, Mapping) else {}
    return (
        f"Timeline: {entry.get('seq')}  {entry.get('at')}  {entry.get('kind')}  "
        f"{entry.get('subject') or '-'}  mode={shown.get('mode')} "
        f"request_id={shown.get('request_id')}"
    )
