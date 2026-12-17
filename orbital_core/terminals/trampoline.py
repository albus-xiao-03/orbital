"""The trampoline a terminal program starts through (plan R3 6.1).

``python3 -I -c <bootstrap> --parent <pid> -- <program> [args…]`` runs in the child
``PtySession`` creates, with the PTY's slave as its standard input, output and error, in a
new session (``setsid``). It then:

1. makes the slave its controlling terminal (``TIOCSCTTY``), so Ctrl-C reaches the program as
   ``SIGINT`` and a resize as ``SIGWINCH``, as in a real terminal;
2. arms ``PR_SET_PDEATHSIG`` (``SIGTERM``), so the program does not outlive the thread that
   started it, which ``execve`` keeps; and checks that its parent is still *pid*, since the
   parent may have ended before the signal was armed;
3. replaces itself with the program (``execv``), which so keeps the pid and the start time the
   relay recorded: the proxy admits the TUI by both (R3 7.1).

It runs nothing else and reads no setting: its environment is the one ``PtySession`` gave the
child. A failure is written to the terminal, where whoever attaches sees it, and ends the child
with 125 (set-up) or 127 (the program could not be run).
"""

from __future__ import annotations

import contextlib
import ctypes
import fcntl
import os
import signal
import sys
import termios
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

MODULE = "orbital_core.terminals.trampoline"
EXIT_SETUP_FAILED = 125
EXIT_CANNOT_RUN = 127
_PR_SET_PDEATHSIG = 1


def bootstrap_argv(python: str, release: Path, parent: int, program: Sequence[str]) -> list[str]:
    """The child's argv: *python* in isolated mode (no ``PYTHON*`` variable, no user site),
    with *release* (the directory ``orbital_core`` is imported from) first on ``sys.path``, the
    way R2's ``orbital-report`` shim runs its module."""
    if not program:
        raise ValueError("no program to run")
    code = (
        "import runpy, sys; "
        f"sys.path.insert(0, {str(release)!r}); "
        f"runpy.run_module({MODULE!r}, run_name='__main__', alter_sys=True)"
    )
    return [python, "-I", "-c", code, "--parent", str(parent), "--", *program]


def release_root() -> Path:
    """The directory this release's ``orbital_core`` is imported from."""
    return Path(__file__).resolve().parents[2]


def _fail(code: int, message: str) -> NoReturn:
    with contextlib.suppress(OSError):
        os.write(2, f"orbital terminal: {message}\r\n".encode("utf-8", "replace"))
    os._exit(code)


def _parse(argv: Sequence[str]) -> tuple[int, list[str]]:
    if len(argv) < 4 or argv[0] != "--parent" or argv[2] != "--":
        _fail(EXIT_SETUP_FAILED, "usage: trampoline --parent PID -- PROGRAM [ARG...]")
    if not argv[1].isdigit():
        _fail(EXIT_SETUP_FAILED, f"the parent pid {argv[1]!r} is not a number")
    return int(argv[1]), list(argv[3:])


def _arm_parent_death_signal() -> bool:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return int(libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)) == 0
    except (OSError, AttributeError):
        return False


def main(argv: Sequence[str] | None = None) -> NoReturn:
    parent, program = _parse(sys.argv[1:] if argv is None else argv)
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except OSError as exc:
        _fail(EXIT_SETUP_FAILED, f"cannot take the terminal as controlling terminal ({exc})")
    if not _arm_parent_death_signal():
        _fail(EXIT_SETUP_FAILED, "cannot arm the parent-death signal")
    if os.getppid() != parent:
        _fail(EXIT_SETUP_FAILED, "the terminal's owner has ended")
    try:
        os.execv(program[0], program)  # noqa: S606 - the program PtySession resolved
    except OSError as exc:
        _fail(EXIT_CANNOT_RUN, f"cannot run {program[0]} ({exc.strerror or exc})")


if __name__ == "__main__":
    main()
