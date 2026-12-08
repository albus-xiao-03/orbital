"""What every ``orbital-control`` command shares (plan R1a 6.4, 7.5).

- :class:`CommandContext`: the settings, the host client, the signer, the output streams, the
  clock and the time zone, and how you confirm a signature.
- :func:`render_decision`: a decision document rendered from its exact bytes, every field of
  it: the Codex thread and the source selection, the target (an existing session, or the
  fresh session's allocated id), the full brief with its size and digest, every element of
  the context in full, and each time in your time zone and in UTC, a cutoff with the time
  left if the task started now (section 6.4).
- Parsing of the times and durations you give (``--cutoff``, ``--cutoff-in``,
  ``--approval-expires``, ``--since``), and the options of the commands that order a document
  with a first task: the brief (``--brief-file``, ``--purpose``), its cutoff, the approval
  expiry and the instruction sources you include.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from orbital_core.bridges.models.decision_context import DecisionContext, HistoryKind
from orbital_core.bridges.models.operator_decision import OperatorDecision
from orbital_core.bridges.models.utils import format_time, sha256_hex, utc_now
from orbital_core.control.control_client import ControlError

if TYPE_CHECKING:
    from orbital_core.control.control_client import ControlClient
    from orbital_core.control.control_config import ControlConfig
    from orbital_core.control.decision_signer import DecisionSigner

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
CONFIRM_LENGTH = 8
MAX_BRIEF_FILE_BYTES = 1024 * 1024
DURATION_PATTERN = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
TIME_WITH_OFFSET = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})"
)


@dataclass
class CommandContext:
    """What a command needs; tests build one with their own streams and confirmation."""

    config: ControlConfig
    client: ControlClient
    signer: DecisionSigner
    out: IO[str] = field(default_factory=lambda: sys.stdout)
    err: IO[str] = field(default_factory=lambda: sys.stderr)
    confirm: Callable[[str, IO[str]], bool] | None = None
    now: Callable[[], datetime] = utc_now
    zone: tzinfo | None = None

    def say(self, line: str = "") -> None:
        print(line, file=self.out)

    def warn(self, line: str) -> None:
        print(line, file=self.err)

    def confirmed(self, decision_id: str) -> bool:
        """Ask you to type the decision id's first 8 characters (section 7.5)."""
        ask = self.confirm or confirm_on_terminal
        return ask(decision_id, self.err)


def confirm_on_terminal(decision_id: str, err: IO[str]) -> bool:
    """Read the first 8 characters of *decision_id* from standard input."""
    expected = decision_id[:CONFIRM_LENGTH]
    print(
        f"Type the first {CONFIRM_LENGTH} characters of the decision id to sign these bytes: ",
        end="",
        file=err,
        flush=True,
    )
    try:
        typed = sys.stdin.readline()
    except (OSError, KeyboardInterrupt):
        return False
    return typed.strip() == expected


def print_json(document: Mapping[str, Any], out: IO[str]) -> None:
    print(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False), file=out)


# --- times you give ----------------------------------------------------------------------------


def parse_moment(text: str, what: str) -> datetime:
    """An absolute time with its offset (``2026-12-01T10:30:00Z``, ``2026-12-01 11:30+01:00``),
    as UTC; raises ``ValueError``."""
    value = text.strip()
    if not TIME_WITH_OFFSET.fullmatch(value):
        raise ValueError(f"{what} must be a time with its offset, such as 2026-12-01T10:30:00Z")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{what} {text!r} is not a valid time") from None
    return moment.astimezone(UTC)


def parse_duration(text: str, what: str) -> int:
    """``90m``, ``1h30m``, ``45s``, ``2h`` or plain seconds, as whole seconds."""
    value = text.strip()
    if value.isdigit():
        return int(value)
    match = DURATION_PATTERN.fullmatch(value)
    if not value or match is None or not any(match.groups()):
        raise ValueError(f"{what} must be a duration such as 30m, 1h30m or 90s")
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def order_time(moment: datetime) -> str:
    """A time as the host's documents take it (UTC, at most millisecond precision)."""
    return format_time(moment.replace(microsecond=moment.microsecond - moment.microsecond % 1000))


# --- the options of a document with a first task -----------------------------------------------


def add_cutoff_options(parser: argparse.ArgumentParser) -> None:
    """The cutoff (``--cutoff`` or ``--cutoff-in``), the approval expiry and the instruction
    sources you include."""
    cutoff = parser.add_mutually_exclusive_group()
    cutoff.add_argument("--cutoff", metavar="TIME", help="the absolute cutoff, with its offset")
    cutoff.add_argument("--cutoff-in", metavar="DURATION", help="such as 45m or 1h30m")
    parser.add_argument("--approval-expires", metavar="TIME")
    parser.add_argument(
        "--allow-instructions",
        metavar="PATH|all",
        action="append",
        default=[],
        help="include an instruction source the session would load (repeatable)",
    )


def cutoff_order(args: argparse.Namespace) -> dict[str, Any]:
    """The order fields of the cutoff options. Raises ``ControlError``."""
    order: dict[str, Any] = {}
    try:
        if args.cutoff:
            order["cutoff"] = order_time(parse_moment(args.cutoff, "--cutoff"))
        if args.cutoff_in:
            order["cutoff_in_seconds"] = parse_duration(args.cutoff_in, "--cutoff-in")
        if args.approval_expires:
            order["approval_expires"] = order_time(
                parse_moment(args.approval_expires, "--approval-expires")
            )
    except ValueError as exc:
        raise ControlError(str(exc)) from None
    allowed = list(dict.fromkeys(args.allow_instructions))
    if "all" in allowed:
        order["instructions"] = "all"
    elif allowed:
        order["instructions"] = allowed
    return order


def add_brief_options(parser: argparse.ArgumentParser) -> None:
    """``--brief-file``, ``--purpose``, the cutoff, the approval expiry, the instructions."""
    parser.add_argument("--brief-file", metavar="F", type=Path, required=True)
    parser.add_argument("--purpose", metavar="P")
    add_cutoff_options(parser)


def brief_order(args: argparse.Namespace) -> dict[str, Any]:
    """The order fields of the brief options. Raises ``ControlError``."""
    path: Path = args.brief_file
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ControlError(f"the brief file {path} cannot be read ({exc.strerror})") from None
    if len(raw) > MAX_BRIEF_FILE_BYTES:
        raise ControlError(f"the brief file {path} is larger than {MAX_BRIEF_FILE_BYTES} bytes")
    try:
        brief = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ControlError(f"the brief file {path} is not UTF-8") from None
    if not brief.strip():
        raise ControlError(f"the brief file {path} is empty")
    order: dict[str, Any] = {"brief": brief}
    if args.purpose:
        order["purpose"] = args.purpose
    order.update(cutoff_order(args))
    return order


# --- rendering ---------------------------------------------------------------------------------


def show_moment(moment: datetime, zone: tzinfo | None) -> str:
    """*moment* in your time zone and in UTC."""
    local = moment.astimezone(zone)
    return f"{local.strftime('%Y-%m-%d %H:%M:%S %Z').strip()} ({format_time(moment)})"


def show_left(moment: datetime, now: datetime) -> str:
    """The time from *now* to *moment*, or how long ago it passed."""
    seconds = int((moment - now).total_seconds())
    text = show_span(abs(seconds))
    return f"{text} from now" if seconds >= 0 else f"passed {text} ago"


def show_span(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{hours} h"] if hours else []
    if minutes or hours:
        parts.append(f"{minutes} min")
    parts.append(f"{secs} s")
    return " ".join(parts)


def _indented(text: str, prefix: str = "    | ") -> list[str]:
    lines = text.split("\n")
    return [prefix + line for line in lines]


def _dash(value: object) -> str:
    return "-" if value is None else str(value)


def render_decision(
    decision: OperatorDecision, raw: bytes, *, now: datetime, zone: tzinfo | None
) -> list[str]:
    """Every field of the parsed bytes, for you to read before you sign them (section 6.4)."""
    lines = [
        f"Decision {decision.decision_id}",
        f"  operation: {decision.operation.value}    verdict: {decision.verdict.value}",
        f"  document: {len(raw)} bytes, sha256 {sha256_hex(raw)}",
        f"  engagement: {decision.engagement_id}",
        f"  authorization epoch: {decision.authorization_epoch}",
        f"  request: {_dash(decision.request_id)}    transition: {_dash(decision.transition_id)}",
    ]
    spec = decision.engagement
    if spec is not None:
        lines.append(
            f"  new engagement: mode {spec.mode.value}, Codex thread {_dash(spec.codex_thread_id)}"
        )
        lines.append(f"    working root: {spec.workdir}    label: {_dash(spec.label)}")
    source = decision.source
    if source is not None:
        lines.append(f"  Codex thread: {_dash(source.codex_thread_id)}")
        lines.append(
            f"  source selection: session {_dash(source.claude_session_id)}, "
            f"revision {source.selection_revision}"
        )
    target = decision.target
    if target is not None:
        kind = "a fresh session, its id allocated for it" if target.fresh else "existing session"
        lines.append(f"  target: {target.session_id} ({kind})")
    if decision.purpose is not None:
        lines.append(f"  purpose: {decision.purpose}")
    first = decision.first_task
    if first is not None:
        lines.append(f"  first task: {first.task_id}")
        cutoff = first.execution_cutoff_at
        lines.append(f"  cutoff: {show_moment(cutoff, zone)}")
        lines.append(f"    if the task started now: {show_left(cutoff, now)}")
    if decision.hold_id is not None:
        lines.append(f"  hold: {decision.hold_id}    resolution: {_dash(decision.resolution)}")
    extension = decision.extension
    if extension is not None:
        lines.append(f"  task: {extension.task_id}    dispatch: {extension.dispatch_id}")
        lines.append(f"  deadline you saw: {show_moment(extension.deadline_seen, zone)}")
        lines.append(f"  new deadline: {show_moment(extension.new_deadline, zone)}")
    lines.append(
        f"  approval expires: {show_moment(decision.approval_expires_at, zone)}, "
        f"{show_left(decision.approval_expires_at, now)}"
    )
    lines.append(f"  decided by: {decision.decided_by}")
    lines.append(f"  decided at: {show_moment(decision.decided_at, zone)}")
    if decision.brief is not None:
        lines.append(
            f"  brief: {decision.brief_bytes} bytes, sha256 {decision.brief_sha256}, in full:"
        )
        lines.extend(_indented(decision.brief))
    if decision.context is not None:
        lines.extend(render_context(decision.context))
    return lines


def render_context(context: DecisionContext) -> list[str]:
    """Every element of the context, each instruction in full from its signed text."""
    lines = [
        "  context (version 1), everything the session loads beyond the brief and Claude "
        f"Code {context.claude_code}'s own system prompt:",
        f"    built-in tools: sha256 {context.builtin_tools_sha256}",
    ]
    lines.extend(
        _listing("instructions", context.instructions, lambda item: f"{item.source} {item.path}")
    )
    for piece in context.instructions:
        lines.append(f"    instruction {piece.path} ({piece.source}), sha256 {piece.sha256}:")
        lines.extend(_indented(piece.text, "      | "))
    lines.extend(
        _listing(
            "skills",
            context.skills,
            lambda item: f"{item.install_id} revision {item.revision}, {len(item.files)} files",
        )
    )
    for skill in context.skills:
        for entry in skill.files:
            lines.append(
                f"      {skill.install_id}: {entry.path} {entry.bytes} bytes {entry.sha256}"
            )
    lines.extend(
        _listing("MCP servers", context.mcp_servers, lambda item: f"{item.name} {item.sha256}")
    )
    lines.extend(_listing("agents", context.agents, lambda item: f"{item.name} {item.sha256}"))
    for agent in context.agents:
        lines.append(f"    agent {agent.name}:")
        lines.extend(_indented(agent.text, "      | "))
    lines.append(f"    output style: {context.output_style}")
    lines.append(f"    hooks: {context.managed_hooks}")
    lines.extend(
        _listing(
            "context added by hooks",
            context.added_context,
            lambda item: f"{item.name} {item.sha256}",
        )
    )
    for added in context.added_context:
        lines.append(f"    added by {added.name}:")
        lines.extend(_indented(added.text, "      | "))
    history = context.history
    if history is None:
        lines.append("    history: none (a fresh session)")
    else:
        lines.append(
            f"    history: {history.kind.value}, sha256 {history.sha256}, through {history.through}"
        )
        if history.kind is HistoryKind.PINNED_AT_ENROLLMENT:
            lines.append(
                "      This transcript was not produced by ORBITAL: what it held before it was "
                "enrolled is only as trustworthy as its source."
            )
    return lines


def _listing(name: str, items: Iterable[Any], describe: Callable[[Any], str]) -> list[str]:
    values = list(items)
    if not values:
        return [f"    {name}: none"]
    return [f"    {name}:"] + [f"      - {describe(item)}" for item in values]


def render_sources(sources: Iterable[Mapping[str, Any]]) -> list[str]:
    """Every instruction source the session would load, marked included or not."""
    values = list(sources)
    if not values:
        return ["  instruction sources the session would load: none"]
    lines = ["  instruction sources the session would load:"]
    for source in values:
        included = bool(source.get("included"))
        mark = "included (shown in full in the context)" if included else "not included"
        lines.append(
            f"    - {source.get('path')} ({source.get('source')}), sha256 {source.get('sha256')}: "
            f"{mark}"
        )
        text = source.get("text")
        if not included and isinstance(text, str):
            lines.extend(_indented(text, "      | "))
    return lines
