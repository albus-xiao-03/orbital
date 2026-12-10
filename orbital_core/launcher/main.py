"""Entry point of the ``orbital-launcher`` command: ``serve`` and ``check`` (plan R1a 5.7, D32).

``serve`` runs the launcher until it is stopped. ``check`` reports what the launcher would start
with (the record of qualification, Landlock's ABI, the cgroup, the owner and digest of every
protected path, and that none lies under the project root) and exits non-zero on any problem it
finds: a protected path under the project root, no version from the pinned Claude Code, no
valid managed settings, no trusted signers, a run user it cannot resolve, or no Landlock.
``serve`` refuses to start only on the first of these, or on its state, its ``claude_args`` or
its listener, and starts without the others. ``--test-profile`` enables the test profile (D32),
only from this flag at the launcher's start: the host link can never select it.
"""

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
from orbital_core.launcher.launcher_config import KEY_VARIABLE, LauncherConfig
from orbital_core.launcher.launcher_service import LauncherService, LauncherStartError, check_report
from orbital_core.launcher.launcher_store import LauncherStoreError

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def main(argv: Sequence[str] | None = None) -> int:
    """Parse *argv* (default: ``sys.argv``), run the command and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="orbital-launcher",
        description=(
            "ORBITAL's launcher in the launch sandbox: the only start of Claude Code, its "
            "confinement and its session gates. Configured by ORBITAL_LAUNCHER_*; logs go to "
            "stderr."
        ),
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    serve = commands.add_parser("serve", help="run the launcher until it is stopped")
    serve.add_argument("--log-level", choices=LEVELS, default="INFO", help="default INFO")
    serve.add_argument(
        "--test-profile",
        action="store_true",
        help="enable the test profile (D32): harmless test prompts on unqualified modes, for "
        "the .tmp/ harness only",
    )
    check = commands.add_parser(
        "check", help="report the launcher's configuration; exit non-zero on any problem it finds"
    )
    check.add_argument("--test-profile", action="store_true", help="check the test profile")
    args = parser.parse_args(argv)
    if args.command == "serve":
        return serve_command(args.log_level, test_profile=args.test_profile)
    return check_command(test_profile=args.test_profile)


def serve_command(level: str, *, test_profile: bool) -> int:
    # The key leaves the environment before anything else runs (D18): no child inherits it.
    environment = dict(os.environ)
    os.environ.pop(KEY_VARIABLE, None)
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("orbital.launcher")
    try:
        config = LauncherConfig.from_env(environment, test_profile=test_profile)
    except ValueError as exc:
        print(f"orbital-launcher: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    environment.clear()
    service = LauncherService(config, log=log)
    try:
        service.start()
    except (LockHeldError, LauncherStartError, LauncherStoreError, OSError, ValueError) as exc:
        print(f"orbital-launcher: error: {exc}", file=sys.stderr)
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


def check_command(*, test_profile: bool) -> int:
    environment = dict(os.environ)
    os.environ.pop(KEY_VARIABLE, None)
    try:
        config = LauncherConfig.from_env(environment, test_profile=test_profile)
    except ValueError as exc:
        print(f"orbital-launcher: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    environment.clear()
    ready, report = check_report(config)
    print(json.dumps(report, indent=2, sort_keys=True))
    if not ready:
        for problem in report["problems"]:
            print(f"orbital-launcher: refused: {problem}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_SUCCEEDED
