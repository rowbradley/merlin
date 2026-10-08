"""Launch Merlin from the installed Claude plugin without project-local imports."""

from pathlib import Path
import sys


plugin_root = Path(__file__).resolve().parent
sys.path.insert(0, str(plugin_root))

from merlin_server.server import run_stdio  # noqa: E402


if __name__ == "__main__":
    run_stdio()
