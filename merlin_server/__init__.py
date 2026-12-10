"""Merlin's local transactional state package."""

import sys

__version__ = "0.23.0"

if sys.version_info < (3, 11):
    raise SystemExit(
        "Merlin requires Python 3.11 or newer; found "
        f"{sys.version_info.major}.{sys.version_info.minor}. "
        "Install a newer python3 and make sure it is first on PATH."
    )
