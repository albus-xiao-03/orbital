"""Entry point of the ``orbital-host`` command: ``orbital-host serve``."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from collections.abc import Sequence
from typing import Any

from orbital_core.host.authority_store import StorageUnavailableError, StoreIntegrityError
from orbital_core.host.host_config import HostConfig
from orbital_core.host.host_lock import HostLockError
from orbital_core.host.host_service import HostService, HostStartError
from orbital_core.host.store_schema import StoreVersionError

EXIT_SUCCEEDED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def main(argv: Sequence[str] | None = None) -> int:
    """Parse *argv* (default: ``sys.argv``), run the command and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="orbital-host",
        description=(
            "ORBITAL's host service: the authority over engagements, selections, your signed "
            "decisions and tasks. Configured by the ORBITAL_HOST_* variables; logs go to stderr."
        ),
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    serve = commands.add_parser("serve", help="run the host service until it is stopped")
    serve.add_argument("--log-level", choices=LEVELS, default="INFO", help="default INFO")
    args = parser.parse_args(argv)
    return serve_command(args.log_level)


def serve_command(level: str) -> int:
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("orbital.host")
    try:
        config = HostConfig.from_env()
    except ValueError as exc:
        print(f"orbital-host: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    service = HostService(config, log=log)
    try:
        service.start()
    except (
        HostLockError,
        HostStartError,
        StoreVersionError,
        StorageUnavailableError,
        StoreIntegrityError,
        OSError,
        ValueError,
    ) as exc:
        print(f"orbital-host: error: {exc}", file=sys.stderr)
        return EXIT_FAILED

    stop_signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def interrupt(signum: int, frame: Any) -> None:
        # Ignore further stop signals at once: none may interrupt the graceful stop.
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
