"""Entry point of ``python -m orbital_core.control``: the ``orbital-control`` command line."""

import sys

from orbital_core.control.main import main

if __name__ == "__main__":
    sys.exit(main())
