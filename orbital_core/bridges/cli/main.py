"""Entry point of the ``orbital-bridge`` command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence

from orbital_core.bridges.cli.delegate_command import DelegateCommand
from orbital_core.bridges.cli.events_command import EventsCommand
from orbital_core.bridges.cli.ping_command import PingCommand
from orbital_core.bridges.cli.propose_command import ProposeCommand
from orbital_core.bridges.cli.receipt_command import ReceiptCommand
from orbital_core.bridges.cli.reply_command import ReplyCommand
from orbital_core.bridges.cli.retries_command import RetriesCommand
from orbital_core.bridges.cli.selection_command import SelectionCommand
from orbital_core.bridges.cli.serve_command import ServeCommand
from orbital_core.bridges.cli.skills_command import SkillsCommand
from orbital_core.bridges.cli.submit_command import SubmitCommand
from orbital_core.bridges.cli.task_command import TaskCommand
from orbital_core.bridges.cli.utils import EXIT_CODES_HELP, OperandParser
from orbital_core.bridges.cli.wait_command import WaitCommand


def main(argv: Sequence[str] | None = None) -> int:
    """Parse *argv* (default: ``sys.argv``), run the chosen command, return its exit code."""
    parser = argparse.ArgumentParser(
        prog="orbital-bridge",
        description=(
            "Network bridge that delegates tasks to Claude Code: R1's submit and wait, and "
            "the Codex-side delegate, task, events, reply, receipt, selection, propose, skills "
            "and retries. Results are printed as JSON on stdout (delegate, reply and propose "
            "print NDJSON, the task, reply or request id first; events, skills and retries "
            "print NDJSON); logs go to stderr."
        ),
        epilog=EXIT_CODES_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # Every command's parser matches its operands as Python 3.12 and later do (OperandParser):
    # reply's attested form has operands on both sides of its options.
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True, parser_class=OperandParser
    )
    ServeCommand().configure(commands)
    SubmitCommand().configure(commands)
    WaitCommand().configure(commands)
    PingCommand().configure(commands)
    DelegateCommand().configure(commands)
    TaskCommand().configure(commands)
    EventsCommand().configure(commands)
    ReplyCommand().configure(commands)
    ReceiptCommand().configure(commands)
    SelectionCommand().configure(commands)
    ProposeCommand().configure(commands)
    SkillsCommand().configure(commands)
    RetriesCommand().configure(commands)
    tokens = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(tokens)
    # The tokens after the program's name, as the shell passed them: delegate, propose and
    # reply rebuild their attested content from them (section 7.5).
    args.argv = tokens
    handler: Callable[[argparse.Namespace], int] = args.handler
    return handler(args)
