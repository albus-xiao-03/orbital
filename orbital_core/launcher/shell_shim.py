"""The shell shim: ``SHELL`` for Claude Code in the launch sandbox (plan R1a 5.7, 7.4).

Claude Code runs shell commands with ``SHELL`` (``<launch>/bin/orbital-shell``): ``-c`` with a
command line, ``-l`` and other options in either order, and any arguments after the command.
The shim runs the same invocation with the worker sandbox's ``bash`` at the exec service, its
arguments unchanged, through :func:`orbital_core.launcher.exec_client.forward`. An invocation
whose command line only wraps a call through the prefix is unwrapped first. Without a command
(an interactive shell) it refuses: there is no terminal in print mode.
"""

from __future__ import annotations

import os
import sys

from orbital_core.launcher.exec_client import (
    EXIT_USAGE,
    WORKER_SHELL,
    forward,
    normalize,
)


def main(argv: list[str] | None = None) -> int:
    """``orbital-shell [OPTION ...] -c COMMAND [NAME [ARGUMENT ...]]`` or ``orbital-shell FILE``."""
    args = sys.argv[1:] if argv is None else argv
    if not args:
        sys.stderr.write("orbital-shell: no interactive shell; pass -c COMMAND\n")
        return EXIT_USAGE
    command = command_string(args)
    if command is not None:
        index, text = command
        if len(args) == index + 1 and _only_c(args[:index]):
            inner = normalize([text], os.environ)
            if inner != {"shell": text}:
                return forward(inner, os.environ)
    return forward({"argv": [WORKER_SHELL, *args]}, os.environ)


def command_string(args: list[str]) -> tuple[int, str] | None:
    """The position and text of the command line given with ``-c``, or ``None``."""
    seen_c = False
    for index, arg in enumerate(args):
        if arg == "--":
            return (index + 1, args[index + 1]) if seen_c and index + 1 < len(args) else None
        if arg.startswith(("-", "+")) and len(arg) > 1 and not arg.startswith("--"):
            if "c" in arg[1:] and arg.startswith("-"):
                seen_c = True
            continue
        if arg.startswith("--"):
            continue
        return (index, arg) if seen_c else None
    return None


def _only_c(options: list[str]) -> bool:
    """``True`` when the options before the command are ``-c`` (and ``-l``) alone, so the
    command can run as its own invocation without changing what the shell would do."""
    return all(option in {"-c", "-l", "-lc", "-cl", "--login"} for option in options)


if __name__ == "__main__":
    sys.exit(main())
