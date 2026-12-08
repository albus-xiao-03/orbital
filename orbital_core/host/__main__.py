"""Entry point of ``python -m orbital_core.host``: the ``orbital-host`` command line."""

import sys

from orbital_core.host.main import main

if __name__ == "__main__":
    sys.exit(main())
