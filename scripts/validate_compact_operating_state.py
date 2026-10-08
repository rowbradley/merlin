#!/usr/bin/env python3
"""Validate compact Merlin operating reads against one SQLite database without writing it."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from merlin_server.operating_store import (  # noqa: E402
    OperatingStore,
    current_native_reconciliations,
)


_ACTIONABLE_STATUSES = {"prepared", "approved", "unknown"}


def _canonical_characters(value: dict) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    )


def _database_state_digest(database_path: Path) -> dict[str, str]:
    state_files = (
        database_path,
        Path(f"{database_path}-wal"),
        Path(f"{database_path}-shm"),
    )
    return {
        path.name: sha256(path.read_bytes()).hexdigest()
        for path in state_files
        if path.exists()
    }


def validate_compact_operating_state(
    database_path: str | Path,
    *,
    max_compact_characters: int = 25_000,
    min_reduction_percent: float = 95.0,
) -> dict:
    database = Path(database_path)
    if not database.is_file():
        raise FileNotFoundError(f"Merlin database does not exist: {database}")
    if max_compact_characters < 1:
        raise ValueError("max_compact_characters must be positive")
    if not 0 <= min_reduction_percent <= 100:
        raise ValueError("min_reduction_percent must be between 0 and 100")

    digest_before = _database_state_digest(database)
    store = OperatingStore(database)
    full = store.read()
    compact = store.read_compact()

    expected_ids = {
        "previews": {
            entry["id"]
            for entry in full["previews"]
            if entry["status"] in _ACTIONABLE_STATUSES
        },
        "workspace_imports": {
            entry["id"]
            for entry in full["workspace_imports"]
            if entry["status"] in _ACTIONABLE_STATUSES
        },
        "native_reconciliations": {
            entry["id"]
            for entry in current_native_reconciliations(
                full["native_reconciliations"]
            )
        },
    }
    compact_ids = {
        key: {entry["id"] for entry in compact[key]}
        for key in expected_ids
    }

    exact_revisions: list[int] = []
    exact_records_available = True
    detail_contracts = {
        "previews": ("preview_id", "candidate", "destination"),
        "workspace_imports": (
            "workspace_import_id",
            "proposal",
            "destination_snapshot",
        ),
        "native_reconciliations": (
            "native_reconciliation_id",
            "operations",
            "source_versions",
        ),
    }
    for collection, ids in compact_ids.items():
        selector, *required_fields = detail_contracts[collection]
        for record_id in ids:
            exact = store.read(**{selector: record_id})
            exact_revisions.append(exact["revision"])
            matching_records = [
                record
                for record in exact[collection]
                if record["id"] == record_id
            ]
            if (
                len(matching_records) != 1
                or any(
                    field not in matching_records[0]
                    for field in required_fields
                )
            ):
                exact_records_available = False

    final_revision = store.read()["revision"]
    digest_after = _database_state_digest(database)
    full_characters = _canonical_characters(full)
    compact_characters = _canonical_characters(compact)
    reduction_percent = 100.0 * (1.0 - compact_characters / full_characters)
    expected_counts = {
        "sources": len(full["sources"]),
        "mandates": len(full["mandates"]),
        "previews": len(full["previews"]),
        "workspace_imports": len(full["workspace_imports"]),
        "native_reconciliations": len(full["native_reconciliations"]),
    }
    checks = {
        "actionable_ids_match": compact_ids == expected_ids,
        "counts_match": compact["counts"] == expected_counts,
        "database_unchanged": digest_before == digest_after,
        "exact_records_available": exact_records_available,
        "revision_stable": (
            compact["revision"] == full["revision"] == final_revision
            and all(revision == full["revision"] for revision in exact_revisions)
        ),
        "within_character_budget": compact_characters <= max_compact_characters,
        "within_reduction_target": reduction_percent >= min_reduction_percent,
    }
    return {
        "passed": all(checks.values()),
        "revision": full["revision"],
        "full_characters": full_characters,
        "compact_characters": compact_characters,
        "reduction_percent": round(reduction_percent, 1),
        "counts": expected_counts,
        "actionable_counts": {
            key: len(ids) for key, ids in compact_ids.items()
        },
        "thresholds": {
            "max_compact_characters": max_compact_characters,
            "min_reduction_percent": min_reduction_percent,
        },
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        required=True,
        help="Exact SQLite database to inspect read-only.",
    )
    parser.add_argument("--max-compact-characters", type=int, default=25_000)
    parser.add_argument("--min-reduction-percent", type=float, default=95.0)
    arguments = parser.parse_args()
    result = validate_compact_operating_state(
        arguments.database,
        max_compact_characters=arguments.max_compact_characters,
        min_reduction_percent=arguments.min_reduction_percent,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
