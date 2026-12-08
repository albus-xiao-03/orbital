"""Entry point of ``python -m orbital_core.launcher``: the ``orbital-launcher`` command line."""

import sys

from orbital_core.launcher.main import main

if __name__ == "__main__":
    sys.exit(main())
