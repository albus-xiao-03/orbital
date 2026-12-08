"""The git shim: ``git`` for Claude Code in the launch sandbox (plan R1a 5.7, 7.4).

The per-launch ``bin`` directory comes first on Claude Code's ``PATH``, so a ``git`` it runs
itself, outside the Bash tool and the prefix, is this program. Repository configuration
(``core.fsmonitor``, ``core.hooksPath``, filters, ``diff.external``) is evaluated only in the
worker sandbox: the call runs there, as ``git`` with the same arguments in the same working
directory, through :func:`orbital_core.launcher.exec_client.forward`.
"""

from __future__ import annotations

import os
import sys

from orbital_core.launcher.exec_client import forward


def main(argv: list[str] | None = None) -> int:
    """``git ARGUMENT ...``, run in the worker sandbox."""
    args = sys.argv[1:] if argv is None else argv
    return forward({"argv": ["git", *args]}, os.environ)


if __name__ == "__main__":
    sys.exit(main())
