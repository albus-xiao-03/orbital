"""Helpers of the CLI commands: exit codes, JSON output, logging, client construction, the
attested form's input and operands, and the stop after a changed selection.

R1's commands build a :class:`BridgeClient` from ``ORBITAL_BRIDGE_KEY``; the Codex-side commands
(``delegate``, ``task``, ``selection``, ``propose``) build a :class:`SessionClient` from the
coordinator credential's file (plan R1a section 7.8), with the retry store of
``ORBITAL_RETRY_RECORD_*`` (plan R2 section 6.7)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, assert_never

from orbital_core.bridges.client.bridge_client import BridgeClient
from orbital_core.bridges.client.client_config import ClientConfig
from orbital_core.bridges.client.retry_record import (
    NewlineMode,
    RetryRecord,
    RetryStore,
    RetryStoreError,
    StaleSelection,
    stopped_line_for,
)
from orbital_core.bridges.client.session_client import SessionClient
from orbital_core.bridges.client.utils.session_client import (
    TaskOutcome,
    brief_ending,
    selection_fields,
)
from orbital_core.bridges.models.attestation import AttestedContent
from orbital_core.bridges.models.error_detail import ErrorDetail
from orbital_core.bridges.models.task_status import TaskStatus
from orbital_core.bridges.models.utils import utc_now

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_TIMED_OUT = 3
EXIT_COMMUNICATION_ERROR = 4
EXIT_REJECTED = 5
EXIT_RUNNING = 6
EXIT_STOPPED = 7
EXIT_CODES_HELP = """exit codes (the last printed status; 2 for a usage or configuration error):
  0  succeeded (as reported by Claude Code), ping ok, serve stopped cleanly, or the deferred line
  1  failed
  2  usage or configuration error; no request is sent
  3  timed_out, confirmed by the Claude side
  4  communication_error: the outcome is unknown
  5  rejected
  6  running: not finished, or the wait budget ran out
  7  stopped: the selection changed (stale_selection, resend_stale); see the stopped line"""


def exit_code_for(status: TaskStatus) -> int:
    """The exit code that reports *status*."""
    match status:
        case TaskStatus.SUCCEEDED:
            return EXIT_SUCCEEDED
        case TaskStatus.FAILED:
            return EXIT_FAILED
        case TaskStatus.TIMED_OUT:
            return EXIT_TIMED_OUT
        case TaskStatus.COMMUNICATION_ERROR:
            return EXIT_COMMUNICATION_ERROR
        case TaskStatus.REJECTED:
            return EXIT_REJECTED
        case TaskStatus.RUNNING:
            return EXIT_RUNNING
        case _:
            assert_never(status)


def print_json(document: Mapping[str, Any]) -> None:
    """Print *document* as one line of JSON on stdout.

    Text is UTF-8; a lone surrogate (which UTF-8 cannot encode) is printed as its JSON
    ``\\uXXXX`` escape, so the output always stays valid JSON.
    """
    data = (json.dumps(document, ensure_ascii=False) + "\n").encode("utf-8", "backslashreplace")
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:
        sys.stdout.write(data.decode("utf-8"))
        sys.stdout.flush()
        return
    sys.stdout.flush()
    buffer.write(data)
    buffer.flush()


def usage_error(message: str) -> int:
    """Report a usage or configuration error on stderr and return its exit code."""
    print(f"orbital-bridge: error: {message}", file=sys.stderr)
    return EXIT_USAGE


def configure_logging(level: str) -> None:
    """Send log records at *level* and above to stderr."""
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def add_client_options(parser: argparse.ArgumentParser, *, inherited: bool = False) -> None:
    """The options shared by the ChatGPT-side commands. *inherited*: a subcommand's copy of its
    parent's options, which leaves a value given before the subcommand as it is."""
    parser.add_argument(
        "--url",
        default=argparse.SUPPRESS if inherited else None,
        help="bridge server URL, http://host[:port] (default: $ORBITAL_BRIDGE_URL)",
    )
    parser.add_argument(
        "--no-proxy",
        action="store_true",
        default=argparse.SUPPRESS if inherited else False,
        help="connect directly instead of through $HTTP_PROXY (for loopback use)",
    )


# A brief read from standard input (the attested form's one positional argument).
STDIN = "-"


def read_brief(text: str, *, heredoc: bool) -> bytes:
    """The brief's bytes: standard input's for ``-`` (*heredoc* removes exactly the one newline
    a here-document adds before its delimiter), else the argument's UTF-8 encoding."""
    return read_brief_ending(text, heredoc=heredoc)[0]


def read_brief_ending(text: str, *, heredoc: bool) -> tuple[bytes, NewlineMode]:
    """The brief's bytes, as :func:`read_brief` reads them, and how their ending was treated
    (the retry record's newline mode, plan R2 section 6.7)."""
    if text == STDIN:
        return brief_ending(sys.stdin.buffer.read(), heredoc=heredoc)
    return text.encode("utf-8"), NewlineMode.EXACT


def attested_content(
    argv: Sequence[str] | None, body: bytes, *, from_stdin: bool
) -> AttestedContent | None:
    """The content of this command as the relay attests it: its tokens after
    ``orbital-bridge`` and, for a brief read from standard input, the brief's bytes. ``None``
    when the invocation is not one the attested form can describe."""
    if argv is None:
        return None
    try:
        return AttestedContent.from_argv(list(argv), body if from_stdin else None)
    except ValueError:
        return None


class OperandParser(argparse.ArgumentParser):
    """A command's parser, which matches its operands as Python 3.12 and later do.

    On Python 3.11 an optional operand that follows another one matches nothing, together with
    it, when an option comes next, so an attested form with operands on both sides of its
    options (``reply TASK_ID --question EVENT_ID ... - --heredoc``, ``propose switch SESSION_ID
    --purpose P ... - --heredoc``) would end with its ``-`` unrecognized. From 3.12 an operand
    that would match nothing just before an option is left for the operands after it; this does
    the same on 3.11 and changes nothing later.
    """

    def _match_arguments_partial(
        self, actions: Sequence[argparse.Action], arg_strings_pattern: str
    ) -> list[int]:
        counts = super()._match_arguments_partial(actions, arg_strings_pattern)
        end = sum(counts)
        if end < len(arg_strings_pattern) and arg_strings_pattern[end] == "O":
            while counts and not counts[-1]:
                counts.pop()
        return counts


def build_client(args: argparse.Namespace, env: Mapping[str, str]) -> BridgeClient:
    """A client from ``ORBITAL_BRIDGE_*`` variables and the command-line options.

    Raises ``ValueError`` for a missing or invalid setting, before any network traffic.
    """
    config = ClientConfig.from_env(env)
    changes: dict[str, Any] = {}
    if args.url is not None:
        changes["url"] = args.url
    if args.no_proxy:
        changes["use_env_proxy"] = False
    return BridgeClient(replace(config, **changes) if changes else config)


def build_session_client(args: argparse.Namespace, env: Mapping[str, str]) -> SessionClient:
    """A Codex-side client from the coordinator credential, ``ORBITAL_BRIDGE_*`` and
    ``ORBITAL_CODEX_THREAD_ID``, and the command-line options, with the retry store
    ``ORBITAL_RETRY_RECORD_*`` name (which is created on its first use).

    Raises ``ValueError`` for a missing or invalid setting, before any network traffic.
    """
    config = ClientConfig.from_session_env(env)
    changes: dict[str, Any] = {}
    if args.url is not None:
        changes["url"] = args.url
    if args.no_proxy:
        changes["use_env_proxy"] = False
    return SessionClient(
        replace(config, **changes) if changes else config, retries=RetryStore.from_env(env)
    )


def current_selection(client: SessionClient, at: datetime) -> StaleSelection:
    """The selection found current at *at*, after the selection changed under a task (each part
    null when it cannot be read)."""
    snapshot = client.selection()
    if isinstance(snapshot, ErrorDetail):
        return StaleSelection.found(None, None, None, at)
    session, revision = selection_fields(snapshot)
    return StaleSelection.found(session, revision, snapshot.get("last_transition"), at)


def stop_for_stale_selection(
    client: SessionClient, outcome: TaskOutcome, retry: RetryRecord | None = None
) -> int:
    """Stop after the selection changed under a task (``stale_selection``: refused, or taken in
    and closed before it started; plan R2 sections 6.6, 6.7; D13): mark its retry record, if one
    is kept here, so that no resend sends the brief again (``resend_stale``); print the final
    ``stopped`` line, naming the selection the task was authorized for (a closed record's
    binding, or for a refusal the command's own, from *retry*) and the current one; return
    exit 7. A retry record that cannot be updated is reported on standard error; the line and
    the exit stand."""
    store = client.retries
    stale = current_selection(client, utc_now() if store is None else store.now())
    marked: RetryRecord | None = None
    if store is not None:
        try:
            marked = store.mark_stale(outcome.task_id, stale)
        except RetryStoreError as exc:
            warn_retry_record(outcome.task_id, exc)
    authorized: tuple[str | None, int | None] = (None, None)
    command = retry if retry is not None else marked
    if outcome.record is not None:
        authorized = (outcome.record.claude_session_id, outcome.record.selection_revision)
    elif command is not None:
        authorized = (command.expected_session_id, command.expected_selection_revision)
    print_json(stopped_line_for("stale_selection", outcome.task_id, authorized, stale))
    return EXIT_STOPPED


def warn_retry_record(task_id: str, problem: Exception) -> None:
    """Report on standard error a retry record that was not updated; the answer stands."""
    print(
        f"orbital-bridge: warning: the retry record of task {task_id} was not updated: {problem}",
        file=sys.stderr,
    )
