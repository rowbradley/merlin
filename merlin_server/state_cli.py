"""Inspect, migrate, snapshot, or restore Merlin's private SQLite state."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .database import (
    StorageError,
    backup_database,
    initialize_database,
    inspect_database,
    restore_database,
)
from .store import default_database_path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        default=default_database_path(),
        help="SQLite database path (default: MERLIN_STATE_DIR or ~/.merlin/merlin.sqlite3)",
    )
    parser.add_argument(
        "--backup-directory",
        type=Path,
        help="protected snapshot directory (default: sibling <state-directory>-backups)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="inspect schema, integrity, and private file modes")
    commands.add_parser("migrate", help="take any required snapshot and migrate in place")
    backup = commands.add_parser("backup", help="create and integrity-check a consistent snapshot")
    backup.add_argument("--reason", choices=("manual", "transfer"), default="manual")
    restore = commands.add_parser("restore", help="verify and restore one selected snapshot")
    restore.add_argument("--snapshot", type=Path, required=True)
    restore.add_argument(
        "--replace",
        action="store_true",
        help="replace an existing live database after first making a protective snapshot",
    )
    return parser


def main() -> int:
    arguments = _parser().parse_args()
    try:
        if arguments.command == "status":
            result = inspect_database(
                arguments.database,
                backup_directory=arguments.backup_directory,
            )
        elif arguments.command == "migrate":
            migration = initialize_database(
                arguments.database,
                backup_directory=arguments.backup_directory,
            )
            result = {
                **inspect_database(
                    arguments.database,
                    backup_directory=arguments.backup_directory,
                ),
                "migration": migration,
            }
        elif arguments.command == "backup":
            result = backup_database(
                arguments.database,
                reason=arguments.reason,
                backup_directory=arguments.backup_directory,
            )
        else:
            result = restore_database(
                arguments.database,
                arguments.snapshot,
                replace=arguments.replace,
                backup_directory=arguments.backup_directory,
            )
    except StorageError as error:
        print(
            json.dumps({"error": {"code": error.code, "message": str(error)}}),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
