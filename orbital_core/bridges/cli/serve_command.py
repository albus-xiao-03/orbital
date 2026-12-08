"""``orbital-bridge serve``: the executor in the worker sandbox (plan R1a 5.3, 5.7, 7.4, 7.8)."""

from __future__ import annotations

import argparse
import logging
import os
import signal
from typing import Any

from orbital_core.bridges.cli.utils import (
    EXIT_FAILED,
    EXIT_SUCCEEDED,
    configure_logging,
    print_json,
    usage_error,
)
from orbital_core.bridges.server.bridge_server import BridgeServer
from orbital_core.bridges.server.errors import ExecutorStartError
from orbital_core.bridges.server.server_config import (
    DEFAULT_EXEC_USER,
    DEFAULT_TOOL_USER,
    KEY_VARIABLE,
    ServerConfig,
)
from orbital_core.bridges.server.tool_tree import cgroup_problem
from orbital_core.bridges.server.utils import EXECUTOR_SERVICE, RELEASE, profile_report
from orbital_core.bridges.utils import env_path, env_text


class ServeCommand:
    """Run the executor until ``SIGINT``, ``SIGTERM`` or ``SIGHUP`` (a graceful stop: every
    dispatch's tools are ended first), or report the worker profile (``--check``).

    ``SIGHUP`` (the terminal closed) stays ignored if it was ignored when the executor started,
    as under ``nohup``.
    """

    def configure(self, commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = commands.add_parser(
            "serve",
            help="run the executor of Claude Code's tool commands (the worker side)",
            description=(
                "Run the executor: the host's executor link (/x1/, under the executor key) and "
                "the exec service (/e1/, under each dispatch's own tokens), which runs the "
                "commands Claude Code's tools issue as the tool user. Settings come from "
                "ORBITAL_EXECUTOR_*, ORBITAL_EXEC_* and ORBITAL_TOOL_USER; the key only from "
                f"{KEY_VARIABLE}, which leaves the environment at once. Stop it with Ctrl-C, "
                "SIGTERM or by closing its terminal (SIGHUP): every dispatch's tools are ended "
                "first. Under nohup, SIGHUP stays ignored."
            ),
        )
        parser.add_argument(
            "--check",
            action="store_true",
            help="report what the executor can see of the worker profile and exit "
            "(0 when it holds; the executor refuses dispatches otherwise)",
        )
        parser.add_argument(
            "--test-profile",
            action="store_true",
            help="serve dispatches where the worker profile does not hold (the .tmp/ harness "
            "only; hello reports it)",
        )
        parser.add_argument(
            "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
        )
        parser.set_defaults(handler=self.run)

    def run(self, args: argparse.Namespace) -> int:
        configure_logging(args.log_level)
        if args.check:
            return self.check()
        log = logging.getLogger("orbital_core.bridges.cli")
        try:
            config = ServerConfig.from_env(test_profile=args.test_profile)
        except ValueError as exc:
            return usage_error(str(exc))
        finally:
            # D18: the key is in this process's memory only, never in what it starts.
            os.environ.pop(KEY_VARIABLE, None)
        server = BridgeServer(config, log=logging.getLogger("orbital_core.bridges.server"))
        try:
            server.start()
        except ExecutorStartError as exc:
            log.error("the executor did not start: %s", exc)
            return EXIT_FAILED
        except OSError as exc:
            log.error(
                "the executor cannot listen on %s:%s or %s:%s: %s",
                config.bind,
                config.port,
                config.exec_bind,
                config.exec_port,
                exc,
            )
            return EXIT_FAILED

        stop_signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        received: list[str] = []

        def interrupt(signum: int, frame: Any) -> None:
            # Ignore further stop signals at once: none may interrupt the graceful stop.
            for stop_signal in stop_signals:
                signal.signal(stop_signal, signal.SIG_IGN)
            received.append(signal.Signals(signum).name)
            server.request_stop()

        previous_int = signal.signal(signal.SIGINT, interrupt)
        previous_term = signal.signal(signal.SIGTERM, interrupt)
        # Closing the terminal (SIGHUP) is a graceful stop as well, unless SIGHUP was already
        # ignored when the executor started (as under nohup): that choice is kept.
        previous_hup = signal.getsignal(signal.SIGHUP)
        if previous_hup is not signal.SIG_IGN:
            signal.signal(signal.SIGHUP, interrupt)
        try:
            server.serve_forever()
        finally:
            for stop_signal in stop_signals:
                signal.signal(stop_signal, signal.SIG_IGN)
            if received:
                log.info("stopping (%s); every dispatch's tools are ended first", received[0])
            server.stop()
            signal.signal(signal.SIGHUP, previous_hup)
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous_int)
        log.info("stopped")
        return EXIT_SUCCEEDED

    @staticmethod
    def check() -> int:
        """``serve --check`` (section 5.7): what the executor can see of the worker profile;
        S-LW verifies the rest. Needs no key."""
        env = os.environ
        cgroup = env_path(env, "ORBITAL_EXECUTOR_CGROUP", None)
        report = profile_report(
            exec_user=env_text(env, "ORBITAL_EXEC_USER", DEFAULT_EXEC_USER),
            tool_user=env_text(env, "ORBITAL_TOOL_USER", DEFAULT_TOOL_USER),
            cgroup=cgroup,
        )
        print_json(
            {
                "service": EXECUTOR_SERVICE,
                "release": RELEASE,
                "profile": report.to_dict(),
                "cgroup_problem": None if cgroup is None else cgroup_problem(cgroup),
            }
        )
        return EXIT_SUCCEEDED if report.holds else EXIT_FAILED
