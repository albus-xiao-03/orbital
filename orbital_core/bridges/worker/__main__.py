"""Entry point of ``python -m orbital_core.bridges.worker``: the ``orbital-report`` command line."""

import sys

from orbital_core.bridges.worker.main import main

if __name__ == "__main__":
    sys.exit(main())
