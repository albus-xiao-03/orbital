"""Entry point of the ``orbital-control`` command: your command line on the host (plan R1a 7.5).

Configured by ``ORBITAL_HOST_STATE_DIR``, ``ORBITAL_HOST_SOCKET_PATH``,
``ORBITAL_HOST_SANDBOX_MOUNTS``, ``ORBITAL_OPERATOR_SIGNING_KEY`` and
``ORBITAL_OPERATOR_IDENTITY``; it talks only to the host service's operator socket.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from orbital_core.control import (
    cancel_command,
    create_command,
    deadline_command,
    decide_command,
    engagement_command,
    events_command,
    executor_command,
    history_command,
    launcher_command,
    mode_command,
    receipt_command,
    recover_command,
    requests_command,
    select_command,
    sessions_command,
    skills_command,
    status_command,
    timeline_command,
    transition_command,
)
from orbital_core.control.control_client import ControlClient, ControlError
from orbital_core.control.control_config import ControlConfig
from orbital_core.control.decision_signer import DecisionSigner
from orbital_core.control.utils import EXIT_FAILED, EXIT_USAGE, CommandContext

EXIT_INTERRUPTED = 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orbital-control",
        description=(
            "ORBITAL's operator command line: the engagement, the sessions, Codex's requests, "
            "your signed decisions, the worker skill's enrolment, the tasks' events, the "
            "replies' receipts, the executor's reports and the execution mode, through the "
            "host service's operator socket."
        ),
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    status_command.register(commands)
    engagement_command.register(commands)
    sessions_command.register(commands)
    select_command.register(commands)
    create_command.register(commands)
    requests_command.register(commands)
    decide_command.register(commands)
    deadline_command.register(commands)
    cancel_command.register(commands)
    transition_command.register(commands)
    launcher_command.register(commands)
    recover_command.register(commands)
    history_command.register(commands)
    timeline_command.register(commands)
    skills_command.register(commands)
    events_command.register(commands)
    receipt_command.register(commands)
    executor_command.register(commands)
    mode_command.register(commands)
    return parser


def main(argv: Sequence[str] | None = None, *, context: CommandContext | None = None) -> int:
    """Parse *argv* (default: ``sys.argv``), run the command and return its exit code;
    *context* replaces the one built from the environment (tests)."""
    args = build_parser().parse_args(argv)
    if context is None:
        try:
            config = ControlConfig.from_env()
        except ValueError as exc:
            print(f"orbital-control: error: {exc}", file=sys.stderr)
            return EXIT_USAGE
        context = CommandContext(
            config=config,
            client=ControlClient(config.socket_path, timeout_seconds=config.timeout_seconds),
            signer=DecisionSigner(config.signing_key, config.ssh_keygen),
        )
    try:
        return int(args.run(args, context))
    except ControlError as exc:
        context.warn(f"orbital-control: error: {exc}")
        return EXIT_FAILED
    except KeyboardInterrupt:
        context.warn("orbital-control: interrupted")
        return EXIT_INTERRUPTED
