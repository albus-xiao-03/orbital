"""Entry point of the ``orbital-codex`` command: ``serve`` (``--probe``: F-C's probe mode),
``attach-token``, ``attach`` (this terminal on the relay's PTY) and ``probe`` (F-C's probe client
on the relay's structured path); plan R3 7.1, 12.5."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
from collections.abc import Sequence
from typing import Any

from orbital_core.bridges.utils import LockHeldError
from orbital_core.codex.attach_command import attach_command
from orbital_core.codex.probe_command import add_arguments as add_probe_arguments
from orbital_core.codex.probe_command import probe_command
from orbital_core.codex.relay_config import (
    KEY_VARIABLE,
    RelayConfig,
    attach_socket_path,
    probe_state_dir,
    relay_state_dir,
)
from orbital_core.codex.relay_service import RelayService, RelayStartError
from orbital_core.codex.relay_store import RelayStoreError
from orbital_core.codex.tui_proxy import ProxyError, request_attach_token

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
PROBE_SERVE_HELP = (
    "F-C's probe mode: a scratch thread in ORBITAL_CODEX_PROBE_STATE_DIR (ORBITAL_CODEX_THREAD_ID "
    "is not read), the probe log, and the raw-answer route"
)
PROBE_RELAY_HELP = "the probe relay's (ORBITAL_CODEX_PROBE_STATE_DIR), not the relay's"


def main(argv: Sequence[str] | None = None) -> int:
    """Parse *argv* (default: ``sys.argv``), run the command and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="orbital-codex",
        description=(
            "ORBITAL's relay in the Codex sandbox: Codex's app-server on thread C, the genuine "
            "TUI in the relay's PTY behind its proxy, and the attestation ledger. Configured by "
            "ORBITAL_RELAY_* and ORBITAL_CODEX_THREAD_ID (serve --probe: "
            "ORBITAL_CODEX_PROBE_STATE_DIR); logs go to stderr."
        ),
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    serve = commands.add_parser("serve", help="run the relay until it is stopped")
    serve.add_argument("--log-level", choices=LEVELS, default="INFO", help="default INFO")
    serve.add_argument("--probe", action="store_true", help=PROBE_SERVE_HELP)
    token = commands.add_parser(
        "attach-token",
        help="print a one-time code, and the command that attaches this terminal with it",
    )
    token.add_argument("--json", action="store_true", help="print the answer as JSON")
    token.add_argument("--probe", action="store_true", help=PROBE_RELAY_HELP)
    attach = commands.add_parser(
        "attach",
        help="attach this terminal to the relay's Codex TUI (asks for the one-time code)",
    )
    attach.add_argument("--probe", action="store_true", help=PROBE_RELAY_HELP)
    probe = commands.add_parser(
        "probe",
        help="F-C's probe client on the relay's structured path (serve --probe only)",
        description=(
            "F-C's probe client on the relay's structured path. Needs ORBITAL_RELAY_KEY, "
            "ORBITAL_CODEX_PROBE_STATE_DIR and the relay's address variables."
        ),
    )
    add_probe_arguments(probe)
    args = parser.parse_args(argv)
    if args.command == "serve":
        return serve_command(args.log_level, probe=args.probe)
    if args.command == "attach-token":
        return attach_token_command(as_json=args.json, probe=args.probe)
    if args.command == "attach":
        return attach_command(probe=args.probe)
    return probe_command(args)


def serve_command(level: str, *, probe: bool = False) -> int:
    # The key leaves the environment before anything else runs (D18): no child inherits it.
    environment = dict(os.environ)
    os.environ.pop(KEY_VARIABLE, None)
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("orbital.codex")
    try:
        config = RelayConfig.from_env(environment, probe=probe)
    except ValueError as exc:
        print(f"orbital-codex: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    environment.pop(KEY_VARIABLE, None)
    service = RelayService(config, log=log, environment=environment)
    try:
        service.start()
    except (LockHeldError, RelayStartError, RelayStoreError, OSError, ValueError) as exc:
        print(f"orbital-codex: error: {exc}", file=sys.stderr)
        return EXIT_FAILED

    stop_signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def interrupt(signum: int, frame: Any) -> None:
        for stop_signal in stop_signals:
            signal.signal(stop_signal, signal.SIG_IGN)
        log.info("stopping (%s)", signal.Signals(signum).name)
        raise KeyboardInterrupt

    previous_hup = signal.getsignal(signal.SIGHUP)
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    if previous_hup is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, interrupt)
    try:
        service.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for stop_signal in stop_signals:
            signal.signal(stop_signal, signal.SIG_IGN)
        service.stop()
    log.info("stopped")
    return EXIT_SUCCEEDED


def attach_token_command(*, as_json: bool, probe: bool = False) -> int:
    try:
        state_dir = probe_state_dir(os.environ) if probe else relay_state_dir(os.environ)
    except ValueError as exc:
        print(f"orbital-codex: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        answer = request_attach_token(attach_socket_path(state_dir))
    except ProxyError as exc:
        print(f"orbital-codex: error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    if as_json:
        print(json.dumps(answer, indent=2))
        return EXIT_SUCCEEDED
    seconds = answer.get("expires_in_seconds")
    print(f"One-time attach code: {answer.get('code')} (valid for {seconds} s, once)")
    print("Attach this terminal to the relay's Codex TUI with:")
    print(f"  {answer.get('command')}")
    return EXIT_SUCCEEDED
