"""Entry point of ``python -m orbital_core.codex``: the ``orbital-codex`` command line."""

import sys

from orbital_core.codex.main import main

if __name__ == "__main__":
    sys.exit(main())
