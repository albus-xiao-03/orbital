"""Entry point of ``python -m orbital_core.bridges``: the ``orbital-bridge`` command line."""

import sys

from orbital_core.bridges.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
