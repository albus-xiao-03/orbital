"""Entry point of the ``orbital-codex`` command: ``serve`` and ``attach-token``."""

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
from orbital_core.codex.relay_config import (
    KEY_VARIABLE,
    RelayConfig,
    attach_socket_path,
    relay_state_dir,
)
from orbital_core.codex.relay_service import RelayService, RelayStartError
from orbital_core.codex.relay_store import RelayStoreError
from orbital_core.codex.tui_proxy import ProxyError, request_attach_token

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def main(argv: Sequence[str] | None = None) -> int:
    """Parse *argv* (default: ``sys.argv``), run the command and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="orbital-codex",
        description=(
            "ORBITAL's relay in the Codex sandbox: Codex's app-server on thread C, the TUI "
            "proxy and the attestation ledger. Configured by ORBITAL_RELAY_* and "
            "ORBITAL_CODEX_THREAD_ID; logs go to stderr."
        ),
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    serve = commands.add_parser("serve", help="run the relay until it is stopped")
    serve.add_argument("--log-level", choices=LEVELS, default="INFO", help="default INFO")
    attach = commands.add_parser(
        "attach-token",
        help="print a one-time code, and the command that attaches the Codex TUI with it",
    )
    attach.add_argument("--json", action="store_true", help="print the answer as JSON")
    args = parser.parse_args(argv)
    if args.command == "serve":
        return serve_command(args.log_level)
    return attach_token_command(as_json=args.json)


def serve_command(level: str) -> int:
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
        config = RelayConfig.from_env(environment)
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


def attach_token_command(*, as_json: bool) -> int:
    try:
        state_dir = relay_state_dir(os.environ)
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
    print(f"One-time attach code: {answer.get('code')} (valid until {answer.get('expires_at')})")
    print("Attach the Codex TUI to thread C with:")
    print(f"  {answer.get('command')}")
    return EXIT_SUCCEEDED
