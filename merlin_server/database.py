"""Private SQLite lifecycle: schema migration, snapshots, and recovery."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from threading import Lock
from typing import Any

from . import __version__
from .schema import MerlinError, decode_state


CURRENT_DATABASE_SCHEMA_VERSION = 2
_DIRECTORY_MODE = 0o700
_FILE_MODE = 0o600
_VALIDATION_CACHE: dict[Path, tuple[int, int, int, int]] = {}
_VALIDATION_CACHE_LOCK = Lock()


class StorageError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.current_revision = None


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS merlin_state (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        revision INTEGER NOT NULL,
        payload TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_meta (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        revision INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_sources (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        locator TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        sharing_scope TEXT NOT NULL CHECK (sharing_scope IN ('private', 'shared')),
        created_at TEXT NOT NULL,
        UNIQUE(kind, locator, content_hash)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_mandates (
        id TEXT PRIMARY KEY,
        mandate_key TEXT NOT NULL,
        version_hash TEXT NOT NULL,
        payload TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'completed', 'revoked')),
        created_at TEXT NOT NULL,
        UNIQUE(mandate_key, version_hash)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_previews (
        id TEXT PRIMARY KEY,
        source_id TEXT NOT NULL REFERENCES operating_sources(id),
        mandate_id TEXT NOT NULL REFERENCES operating_mandates(id),
        fingerprint TEXT NOT NULL UNIQUE,
        candidate TEXT NOT NULL,
        destination TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('prepared', 'approved', 'applied', 'rejected', 'unknown')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_promotion_applications (
        preview_id TEXT PRIMARY KEY REFERENCES operating_previews(id),
        destination_snapshot TEXT NOT NULL,
        read_backs TEXT NOT NULL,
        started_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_workspace_imports (
        id TEXT PRIMARY KEY,
        fingerprint TEXT NOT NULL UNIQUE,
        sources TEXT NOT NULL,
        destination_snapshot TEXT NOT NULL,
        proposal TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status = 'prepared'),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_workspace_import_applications (
        workspace_import_id TEXT PRIMARY KEY REFERENCES operating_workspace_imports(id),
        destination_snapshot TEXT NOT NULL,
        read_backs TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('approved', 'applied', 'unknown')),
        started_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_native_reconciliations (
        id TEXT PRIMARY KEY,
        fingerprint TEXT NOT NULL UNIQUE,
        source_versions TEXT NOT NULL,
        coverage TEXT NOT NULL,
        proposal TEXT NOT NULL,
        manifest TEXT NOT NULL,
        manifest_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status = 'prepared'),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        intent_key TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_native_reconciliation_applications (
        native_reconciliation_id TEXT PRIMARY KEY REFERENCES operating_native_reconciliations(id),
        approved_native_reconciliation_id TEXT NOT NULL REFERENCES operating_native_reconciliations(id),
        source_versions TEXT NOT NULL,
        target_observations TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('approved', 'applied', 'unknown')),
        started_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_native_reconciliation_operations (
        native_reconciliation_id TEXT NOT NULL REFERENCES operating_native_reconciliations(id),
        operation_id TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('pending', 'applied', 'unknown', 'skipped')),
        observed_target_id TEXT,
        read_back TEXT,
        mismatches TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (native_reconciliation_id, operation_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operating_settlements (
        record_kind TEXT NOT NULL CHECK (record_kind IN ('native_reconciliation', 'workspace_import', 'prepared_change')),
        record_id TEXT NOT NULL,
        resolution TEXT NOT NULL CHECK (resolution IN ('abandoned', 'superseded')),
        prior_status TEXT NOT NULL,
        reason TEXT NOT NULL,
        superseded_by TEXT,
        evidence TEXT NOT NULL,
        settled_at TEXT NOT NULL,
        PRIMARY KEY (record_kind, record_id)
    )
    """,
    # Retained read-only compatibility records. They are not projected into
    # normal Merlin reads, but dropping them would discard pre-0.7 audit data.
    """
    CREATE TABLE IF NOT EXISTS operating_preview_settlements (
        preview_id TEXT PRIMARY KEY REFERENCES operating_previews(id),
        reason TEXT NOT NULL CHECK (reason IN ('duplicate_destination', 'superseded_by_destination')),
        evidence TEXT NOT NULL,
        read_back TEXT NOT NULL,
        settled_at TEXT NOT NULL
    )
    """,
    # The updater shares Merlin's database and remains an active writer.
    """
    CREATE TABLE IF NOT EXISTS merlin_update_notices (
        host TEXT PRIMARY KEY,
        next_check_after TEXT,
        last_notified_version TEXT,
        next_notice_after TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS operating_previews_status_updated_idx ON operating_previews(status, updated_at DESC, id)",
    "CREATE INDEX IF NOT EXISTS operating_workspace_imports_status_updated_idx ON operating_workspace_imports(status, updated_at DESC, id)",
    "CREATE INDEX IF NOT EXISTS operating_native_reconciliations_hash_updated_idx ON operating_native_reconciliations(manifest_hash, updated_at DESC, id)",
)

def default_backup_directory(database_path: str | Path) -> Path:
    configured = os.environ.get("MERLIN_BACKUP_DIR")
    if configured:
        return Path(configured).expanduser()
    state_directory = Path(database_path).expanduser().parent
    return state_directory.with_name(f"{state_directory.name}-backups")


def secure_existing_database(database_path: str | Path) -> None:
    path = Path(database_path)
    if path.parent.exists():
        path.parent.chmod(_DIRECTORY_MODE)
    for candidate in _database_files(path):
        if candidate.exists():
            candidate.chmod(_FILE_MODE)


def initialize_database(
    database_path: str | Path,
    *,
    now: datetime | None = None,
    backup_directory: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(database_path)
    _ensure_private_directory(path.parent)
    _create_private_file(path)
    secure_existing_database(path)
    cached_version = _cached_validation_version(path)
    if cached_version is not None:
        return {
            "migrated": False,
            "from_version": cached_version,
            "to_version": cached_version,
            "backup_path": None,
            "validation": "cached",
        }
    timestamp = _utc(now or datetime.now(timezone.utc))
    connection = sqlite3.connect(path, timeout=30)
    backup_path: str | None = None
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        from_version = _user_version(connection)
        if from_version > CURRENT_DATABASE_SCHEMA_VERSION:
            raise StorageError(
                "database_schema_newer",
                f"database schema {from_version} is newer than supported schema {CURRENT_DATABASE_SCHEMA_VERSION}",
            )
        if from_version == CURRENT_DATABASE_SCHEMA_VERSION:
            _validate_current_database(connection)
            connection.commit()
            _remember_validation(path, connection)
            return {
                "migrated": False,
                "from_version": from_version,
                "to_version": from_version,
                "backup_path": None,
                "validation": "full",
            }

        if _has_application_tables(connection):
            snapshot = _backup_while_locked(
                path,
                reason="schema_migration",
                now=timestamp,
                from_database_schema=from_version,
                to_database_schema=CURRENT_DATABASE_SCHEMA_VERSION,
                backup_directory=backup_directory,
            )
            backup_path = snapshot["backup_path"]
        try:
            for target_version in range(from_version + 1, CURRENT_DATABASE_SCHEMA_VERSION + 1):
                _migration_for(target_version)(connection)
            _validate_current_database(connection)
            connection.execute(f"PRAGMA user_version = {CURRENT_DATABASE_SCHEMA_VERSION}")
            connection.commit()
            _remember_validation(path, connection)
        except Exception as error:
            connection.rollback()
            if isinstance(error, StorageError):
                raise
            raise StorageError("database_migration_failed", f"database migration failed: {error}") from error
        return {
            "migrated": True,
            "from_version": from_version,
            "to_version": CURRENT_DATABASE_SCHEMA_VERSION,
            "backup_path": backup_path,
            "validation": "full",
        }
    except sqlite3.DatabaseError as error:
        connection.rollback()
        raise StorageError("database_unreadable", f"could not read SQLite database: {error}") from error
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
        secure_existing_database(path)


def backup_database(
    database_path: str | Path,
    *,
    reason: str,
    now: datetime | None = None,
    backup_directory: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(database_path)
    if not path.exists():
        raise StorageError("database_missing", f"database does not exist: {path}")
    if reason not in {"manual", "pre_restore", "schema_migration", "transfer"}:
        raise StorageError("invalid_backup_reason", "backup reason is not supported")
    secure_existing_database(path)
    connection = sqlite3.connect(path, timeout=30)
    try:
        connection.execute("BEGIN IMMEDIATE")
        version = _user_version(connection)
        return _backup_while_locked(
            path,
            reason=reason,
            now=_utc(now or datetime.now(timezone.utc)),
            from_database_schema=version,
            to_database_schema=version,
            backup_directory=backup_directory,
        )
    except sqlite3.DatabaseError as error:
        raise StorageError("database_unreadable", f"could not read SQLite database: {error}") from error
    finally:
        connection.rollback()
        connection.close()
        secure_existing_database(path)


def snapshot_before_payload_upgrade(database_path: str | Path) -> dict[str, Any]:
    """Save a verified snapshot of the committed database while the caller holds its write lock.

    A payload schema change leaves the database schema as it is, so no database migration protects
    the stored payload. The caller takes this snapshot before it first stores a newer payload schema.
    """
    return _backup_while_locked(
        Path(database_path),
        reason="schema_migration",
        now=datetime.now(timezone.utc),
        from_database_schema=CURRENT_DATABASE_SCHEMA_VERSION,
        to_database_schema=CURRENT_DATABASE_SCHEMA_VERSION,
    )


def restore_database(
    database_path: str | Path,
    snapshot_path: str | Path,
    *,
    replace: bool = False,
    now: datetime | None = None,
    backup_directory: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(database_path)
    snapshot = Path(snapshot_path)
    if snapshot.resolve() == path.resolve():
        raise StorageError("snapshot_is_live_database", "snapshot must not be the live database")
    if not snapshot.exists() or not snapshot.is_file():
        raise StorageError("snapshot_missing", f"snapshot does not exist: {snapshot}")
    _refuse_newer_snapshot(snapshot)
    snapshot_status = _inspect_sqlite(snapshot)
    snapshot_metadata = _read_snapshot_metadata(snapshot, snapshot_status)
    if snapshot_status["integrity_check"] != "ok":
        raise StorageError("snapshot_invalid", "snapshot failed SQLite integrity validation")
    needs_migration = (
        0 < snapshot_status["database_schema_version"] < CURRENT_DATABASE_SCHEMA_VERSION
    )
    if not needs_migration:
        _validate_snapshot_contract(snapshot, snapshot_status)
    if path.exists() and not replace:
        raise StorageError(
            "restore_requires_replace",
            "the live database exists; pass replace=True only after stopping the Merlin host",
        )

    timestamp = _utc(now or datetime.now(timezone.utc))
    if needs_migration:
        with tempfile.TemporaryDirectory(prefix="merlin-restore-") as working_directory:
            migrated = _migrate_snapshot_copy(snapshot, Path(working_directory), now=timestamp)
            installed = _install_snapshot(
                path,
                migrated,
                _inspect_sqlite(migrated),
                timestamp=timestamp,
                backup_directory=backup_directory,
            )
    else:
        installed = _install_snapshot(
            path,
            snapshot,
            snapshot_status,
            timestamp=timestamp,
            backup_directory=backup_directory,
        )
    return {
        **installed,
        "snapshot": str(snapshot),
        "snapshot_metadata": snapshot_metadata,
    }


def _migrate_snapshot_copy(snapshot: Path, working_directory: Path, *, now: datetime) -> Path:
    migrated = working_directory / "state" / snapshot.name
    _ensure_private_directory(migrated.parent)
    _create_private_file(migrated)
    shutil.copyfile(snapshot, migrated)
    # The pre-migration snapshot of this copy is disposable: the selected
    # snapshot itself stays unchanged.
    initialize_database(
        migrated,
        now=now,
        backup_directory=working_directory / "backups",
    )
    return migrated


def _install_snapshot(
    path: Path,
    snapshot: Path,
    snapshot_status: dict[str, Any],
    *,
    timestamp: datetime,
    backup_directory: str | Path | None,
) -> dict[str, Any]:
    _forget_validation(path)
    protective_backup_path: str | None = None
    preserved_damaged_files: list[str] = []
    if path.exists():
        try:
            live_status = _inspect_sqlite(path)
        except StorageError:
            live_status = None
        if live_status is not None and live_status["integrity_check"] == "ok":
            protective = backup_database(
                path,
                reason="pre_restore",
                now=timestamp,
                backup_directory=backup_directory,
            )
            protective_backup_path = protective["backup_path"]
        else:
            preserved_damaged_files = _preserve_damaged_database(
                path,
                now=timestamp,
                backup_directory=backup_directory,
            )

    _ensure_private_directory(path.parent)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=".merlin-restore-", suffix=".sqlite3", dir=path.parent
    )
    os.close(file_descriptor)
    temporary = Path(temporary_name)
    temporary.chmod(_FILE_MODE)
    displaced: list[tuple[Path, Path]] = []
    try:
        source = _read_connection(snapshot)
        destination = sqlite3.connect(temporary)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        if _inspect_sqlite(temporary)["integrity_check"] != "ok":
            raise StorageError("restore_verification_failed", "restored temporary database failed integrity validation")
        _validate_snapshot_contract(temporary, snapshot_status)

        for candidate in _database_files(path):
            if candidate.exists():
                hold_stamp = timestamp.strftime("%Y%m%dT%H%M%S%fZ")
                held = candidate.with_name(f".{candidate.name}.pre-restore-{hold_stamp}")
                os.replace(candidate, held)
                displaced.append((candidate, held))
        os.replace(temporary, path)
        secure_existing_database(path)
        restored = inspect_database(path, backup_directory=backup_directory)
        if restored["integrity_check"] != "ok":
            raise StorageError("restore_verification_failed", "restored database failed final integrity validation")
        for _, held in displaced:
            held.unlink(missing_ok=True)
        return {
            **restored,
            "protective_backup_path": protective_backup_path,
            "preserved_damaged_files": preserved_damaged_files,
        }
    except Exception:
        temporary.unlink(missing_ok=True)
        for original, held in reversed(displaced):
            if original.exists():
                original.unlink()
            if held.exists():
                os.replace(held, original)
        raise


def inspect_database(
    database_path: str | Path,
    *,
    backup_directory: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(database_path)
    selected_backup_directory = (
        Path(backup_directory).expanduser()
        if backup_directory is not None
        else default_backup_directory(path)
    )
    if not path.exists():
        return {
            "database": str(path),
            "exists": False,
            "database_schema_version": None,
            "payload_schema_version": None,
            "integrity_check": None,
            "directory_mode": _mode_text(path.parent) if path.parent.exists() else None,
            "database_mode": None,
            "backup_directory": str(selected_backup_directory),
        }
    status = _inspect_sqlite(path)
    return {
        "database": str(path),
        "exists": True,
        **status,
        "directory_mode": _mode_text(path.parent),
        "database_mode": _mode_text(path),
        "backup_directory": str(selected_backup_directory),
    }


def _migrate_to_version_one(connection: sqlite3.Connection) -> None:
    for statement in _SCHEMA_STATEMENTS:
        connection.execute(statement)
    reconciliation_columns = _columns(
        connection, "operating_native_reconciliations"
    )
    if "intent_key" not in reconciliation_columns:
        connection.execute(
            "ALTER TABLE operating_native_reconciliations ADD COLUMN intent_key TEXT"
        )
    _rebuild_native_application_table(connection)
    _rebuild_native_operation_table(connection)
    connection.execute("INSERT OR IGNORE INTO operating_meta(singleton, revision) VALUES (1, 0)")


def _migrate_to_version_two(connection: sqlite3.Connection) -> None:
    _rebuild_settlement_table(connection)


def _migration_for(target_version: int):
    migrations = {1: _migrate_to_version_one, 2: _migrate_to_version_two}
    try:
        return migrations[target_version]
    except KeyError as error:
        raise StorageError(
            "database_migration_missing",
            f"no ordered migration is defined for database schema {target_version}",
        ) from error


def _rebuild_native_application_table(connection: sqlite3.Connection) -> None:
    table = "operating_native_reconciliation_applications"
    if _table_matches_canonical(connection, table):
        return
    columns = _columns(connection, table)
    required = {
        "native_reconciliation_id", "source_versions", "target_observations",
        "status", "started_at", "updated_at",
    }
    missing = required - columns
    if missing:
        raise StorageError(
            "database_schema_invalid",
            f"legacy table {table} is missing columns: {', '.join(sorted(missing))}",
        )
    legacy = f"{table}_merlin_v0"
    if legacy in _table_names(connection):
        raise StorageError("database_schema_invalid", f"temporary migration table already exists: {legacy}")
    connection.execute(f"ALTER TABLE {table} RENAME TO {legacy}")
    connection.execute(_schema_statement_for_table(table))
    approved = (
        "COALESCE(approved_native_reconciliation_id, native_reconciliation_id)"
        if "approved_native_reconciliation_id" in columns
        else "native_reconciliation_id"
    )
    connection.execute(
        f"""
        INSERT INTO {table}(
            native_reconciliation_id, approved_native_reconciliation_id,
            source_versions, target_observations, status, started_at, updated_at
        )
        SELECT native_reconciliation_id, {approved}, source_versions,
               target_observations, status, started_at, updated_at
        FROM {legacy}
        """
    )
    connection.execute(f"DROP TABLE {legacy}")


def _rebuild_native_operation_table(connection: sqlite3.Connection) -> None:
    table = "operating_native_reconciliation_operations"
    if _table_matches_canonical(connection, table):
        return
    columns = _columns(connection, table)
    required = {
        "native_reconciliation_id", "operation_id", "outcome", "read_back",
        "mismatches", "updated_at",
    }
    missing = required - columns
    if missing:
        raise StorageError(
            "database_schema_invalid",
            f"legacy table {table} is missing columns: {', '.join(sorted(missing))}",
        )
    if "observed_target_id" in columns:
        observed_target = "observed_target_id"
    elif "provider_identity" in columns:
        observed_target = "provider_identity"
    else:
        raise StorageError(
            "database_schema_invalid",
            f"legacy table {table} has no observed target column",
        )
    legacy = f"{table}_merlin_v0"
    if legacy in _table_names(connection):
        raise StorageError("database_schema_invalid", f"temporary migration table already exists: {legacy}")
    connection.execute(f"ALTER TABLE {table} RENAME TO {legacy}")
    connection.execute(_schema_statement_for_table(table))
    connection.execute(
        f"""
        INSERT INTO {table}(
            native_reconciliation_id, operation_id, outcome, observed_target_id,
            read_back, mismatches, updated_at
        )
        SELECT native_reconciliation_id, operation_id, outcome, {observed_target},
               read_back, mismatches, updated_at
        FROM {legacy}
        """
    )
    connection.execute(f"DROP TABLE {legacy}")


def _rebuild_settlement_table(connection: sqlite3.Connection) -> None:
    table = "operating_settlements"
    if _table_matches_canonical(connection, table):
        return
    columns = _columns(connection, table)
    required = {
        "record_kind",
        "record_id",
        "resolution",
        "prior_status",
        "reason",
        "superseded_by",
        "evidence",
        "settled_at",
    }
    missing = required - columns
    if missing:
        raise StorageError(
            "database_schema_invalid",
            f"legacy table {table} is missing columns: {', '.join(sorted(missing))}",
        )
    legacy = f"{table}_merlin_v1"
    if legacy in _table_names(connection):
        raise StorageError(
            "database_schema_invalid",
            f"temporary migration table already exists: {legacy}",
        )
    connection.execute(f"ALTER TABLE {table} RENAME TO {legacy}")
    connection.execute(_schema_statement_for_table(table))
    connection.execute(
        f"""
        INSERT INTO {table}(
            record_kind, record_id, resolution, prior_status, reason,
            superseded_by, evidence, settled_at
        )
        SELECT record_kind, record_id, resolution, prior_status, reason,
               superseded_by, evidence, settled_at
        FROM {legacy}
        """
    )
    connection.execute(f"DROP TABLE {legacy}")


def _validate_current_database(connection: sqlite3.Connection) -> None:
    actual = _schema_descriptor(connection)
    expected = _canonical_schema_descriptor()
    if actual != expected:
        missing = sorted(
            f"{kind}:{name}" for kind, name in expected.keys() - actual.keys()
        )
        unexpected = sorted(
            f"{kind}:{name}" for kind, name in actual.keys() - expected.keys()
        )
        changed = sorted(
            f"{kind}:{name}"
            for kind, name in expected.keys() & actual.keys()
            if expected[(kind, name)] != actual[(kind, name)]
        )
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if unexpected:
            details.append("unexpected " + ", ".join(unexpected))
        if changed:
            details.append("changed " + ", ".join(changed))
        raise StorageError(
            "database_schema_invalid",
            "database schema differs from Merlin's contract: " + "; ".join(details),
        )
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise StorageError("database_schema_invalid", "database contains invalid foreign-key references")
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise StorageError("database_integrity_failed", "database failed SQLite integrity validation")


@lru_cache(maxsize=1)
def _canonical_schema_descriptor() -> dict[tuple[str, str], str]:
    connection = sqlite3.connect(":memory:")
    try:
        for statement in _SCHEMA_STATEMENTS:
            connection.execute(statement)
        return _schema_descriptor(connection)
    finally:
        connection.close()


def _schema_descriptor(connection: sqlite3.Connection) -> dict[tuple[str, str], str]:
    rows = connection.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE type IN ('table', 'index') AND name NOT LIKE 'sqlite_%'"
    )
    return {
        (row[0], row[1]): _normalize_sql(row[2])
        for row in rows
        if row[2] is not None
    }


def _normalize_sql(statement: str) -> str:
    normalized = re.sub(r"\s+", " ", statement.strip()).casefold()
    return re.sub(r"\s*([(),])\s*", r"\1", normalized)


def _table_matches_canonical(connection: sqlite3.Connection, table: str) -> bool:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    expected = _canonical_schema_descriptor().get(("table", table))
    return row is not None and row[0] is not None and _normalize_sql(row[0]) == expected


def _schema_statement_for_table(table: str) -> str:
    pattern = re.compile(
        rf"^\s*CREATE TABLE IF NOT EXISTS {re.escape(table)}\s*\(",
        re.IGNORECASE,
    )
    for statement in _SCHEMA_STATEMENTS:
        if pattern.search(statement):
            return statement
    raise StorageError("database_migration_missing", f"canonical table schema is missing for {table}")


def _cached_validation_version(path: Path) -> int | None:
    key = path.resolve()
    with _VALIDATION_CACHE_LOCK:
        expected = _VALIDATION_CACHE.get(key)
    if expected is None:
        return None
    try:
        stat = path.stat()
        connection = _read_connection(path)
        try:
            observed = (
                stat.st_dev,
                stat.st_ino,
                _user_version(connection),
                int(connection.execute("PRAGMA schema_version").fetchone()[0]),
            )
        finally:
            connection.close()
    except (OSError, sqlite3.DatabaseError):
        _forget_validation(path)
        return None
    if observed != expected:
        _forget_validation(path)
        return None
    return observed[2]


def _remember_validation(path: Path, connection: sqlite3.Connection) -> None:
    stat = path.stat()
    identity = (
        stat.st_dev,
        stat.st_ino,
        _user_version(connection),
        int(connection.execute("PRAGMA schema_version").fetchone()[0]),
    )
    with _VALIDATION_CACHE_LOCK:
        _VALIDATION_CACHE[path.resolve()] = identity


def _forget_validation(path: Path) -> None:
    with _VALIDATION_CACHE_LOCK:
        _VALIDATION_CACHE.pop(path.resolve(), None)


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


def _backup_while_locked(
    database_path: Path,
    *,
    reason: str,
    now: datetime,
    from_database_schema: int,
    to_database_schema: int,
    backup_directory: str | Path | None = None,
) -> dict[str, Any]:
    directory = _validated_backup_directory(database_path, backup_directory)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    snapshot = directory / (
        f"merlin-{stamp}-db-v{from_database_schema}-to-v{to_database_schema}-{reason}.sqlite3"
    )
    metadata_path = Path(f"{snapshot}.json")
    _create_private_file(snapshot, exclusive=True)
    try:
        source = _read_connection(database_path)
        destination = sqlite3.connect(snapshot)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        snapshot.chmod(_FILE_MODE)
        status = _inspect_sqlite(snapshot)
        if status["integrity_check"] != "ok":
            raise StorageError("database_backup_failed", "snapshot failed SQLite integrity validation")
        metadata = {
            "application_version": __version__,
            "created_at": now.isoformat(),
            "reason": reason,
            "from_database_schema": from_database_schema,
            "to_database_schema": to_database_schema,
            "payload_schema": status["payload_schema_version"],
            "integrity_check": status["integrity_check"],
            "sha256": _file_sha256(snapshot),
            "database_filename": database_path.name,
            "snapshot_filename": snapshot.name,
        }
        _write_private_json(metadata_path, metadata)
        return {
            "backup_path": str(snapshot),
            "metadata_path": str(metadata_path),
            **metadata,
        }
    except Exception as error:
        snapshot.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        if isinstance(error, StorageError):
            raise
        raise StorageError("database_backup_failed", f"could not create SQLite snapshot: {error}") from error


def _preserve_damaged_database(
    database_path: Path,
    *,
    now: datetime,
    backup_directory: str | Path | None,
) -> list[str]:
    directory = _validated_backup_directory(database_path, backup_directory)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    preserved: list[str] = []
    for source in _database_files(database_path):
        if not source.exists():
            continue
        destination = directory / f"damaged-{stamp}-{source.name}"
        shutil.copy2(source, destination)
        destination.chmod(_FILE_MODE)
        preserved.append(str(destination))
    metadata_path = directory / f"damaged-{stamp}.json"
    _write_private_json(
        metadata_path,
        {
            "application_version": __version__,
            "created_at": now.isoformat(),
            "reason": "corrupt_live_database_before_restore",
            "preserved_files": [Path(path).name for path in preserved],
        },
    )
    return preserved


def _validated_backup_directory(
    database_path: Path,
    backup_directory: str | Path | None,
) -> Path:
    directory = Path(backup_directory) if backup_directory else default_backup_directory(database_path)
    directory = directory.expanduser()
    state_directory = database_path.parent.resolve()
    if directory.resolve().is_relative_to(state_directory):
        raise StorageError(
            "backup_location_unsafe",
            "backup directory must be outside the live Merlin state directory",
        )
    try:
        _ensure_private_directory(directory)
    except OSError as error:
        raise StorageError(
            "backup_directory_unavailable",
            f"could not create or secure backup directory {directory}: {error.strerror}",
        ) from error
    return directory


def _refuse_newer_snapshot(snapshot: Path) -> None:
    # This release may not understand a newer snapshot's payload or metadata,
    # so the schema version is checked before either is read.
    try:
        connection = _read_connection(snapshot)
        try:
            version = _user_version(connection)
        finally:
            connection.close()
    except sqlite3.DatabaseError as error:
        raise StorageError("database_unreadable", f"could not inspect SQLite database: {error}") from error
    if version > CURRENT_DATABASE_SCHEMA_VERSION:
        raise StorageError("snapshot_schema_newer", "snapshot schema is newer than this Merlin installation")


def _read_snapshot_metadata(snapshot: Path, status: dict[str, Any]) -> dict[str, Any]:
    metadata_path = Path(f"{snapshot}.json")
    if not metadata_path.exists():
        raise StorageError(
            "snapshot_metadata_missing",
            f"snapshot metadata does not exist: {metadata_path}",
        )
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise StorageError("snapshot_metadata_invalid", f"could not read snapshot metadata: {error}") from error
    required = {
        "application_version", "created_at", "reason", "from_database_schema",
        "to_database_schema", "payload_schema", "integrity_check", "sha256",
        "database_filename", "snapshot_filename",
    }
    if not isinstance(metadata, dict) or not required <= set(metadata):
        raise StorageError("snapshot_metadata_invalid", "snapshot metadata is incomplete")
    try:
        created_at = datetime.fromisoformat(metadata["created_at"])
    except (TypeError, ValueError) as error:
        raise StorageError("snapshot_metadata_invalid", "snapshot metadata has an invalid timestamp") from error
    if created_at.tzinfo is None:
        raise StorageError("snapshot_metadata_invalid", "snapshot metadata timestamp has no timezone")
    matches = (
        isinstance(metadata["application_version"], str)
        and isinstance(metadata["reason"], str)
        and metadata["reason"] in {"manual", "pre_restore", "schema_migration", "transfer"}
        and metadata["integrity_check"] == "ok"
        and isinstance(metadata["database_filename"], str)
        and bool(metadata["database_filename"])
        and metadata["snapshot_filename"] == snapshot.name
        and metadata["from_database_schema"] == status["database_schema_version"]
        and isinstance(metadata["to_database_schema"], int)
        and metadata["from_database_schema"] <= metadata["to_database_schema"]
        and metadata["payload_schema"] == status["payload_schema_version"]
        and metadata["sha256"] == _file_sha256(snapshot)
    )
    if not matches:
        raise StorageError(
            "snapshot_metadata_mismatch",
            "snapshot contents do not match their recorded schema, payload, filename, and digest",
        )
    return metadata


def _validate_snapshot_contract(snapshot: Path, status: dict[str, Any]) -> None:
    connection = _read_connection(snapshot)
    try:
        database_schema = status["database_schema_version"]
        if database_schema == CURRENT_DATABASE_SCHEMA_VERSION:
            _validate_current_database(connection)
            return
        if database_schema != 0:
            raise StorageError(
                "snapshot_schema_newer",
                f"snapshot database schema {database_schema} is not supported",
            )
        if "merlin_state" not in _table_names(connection):
            raise StorageError("snapshot_not_merlin", "snapshot does not contain Merlin state")
        if {"singleton", "revision", "payload"} - _columns(connection, "merlin_state"):
            raise StorageError("snapshot_not_merlin", "snapshot has an invalid legacy Merlin state table")
        row = connection.execute(
            "SELECT payload FROM merlin_state WHERE singleton = 1"
        ).fetchone()
        if row is None:
            raise StorageError("snapshot_not_merlin", "snapshot has no legacy Merlin state payload")
        decode_state(row[0])
    except MerlinError as error:
        raise StorageError(
            "snapshot_not_merlin", "snapshot has an invalid Merlin payload"
        ) from error
    finally:
        connection.close()


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inspect_sqlite(path: Path) -> dict[str, Any]:
    try:
        connection = _read_connection(path)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            database_schema = _user_version(connection)
            payload_schema = None
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if "merlin_state" in tables:
                row = connection.execute(
                    "SELECT payload FROM merlin_state WHERE singleton = 1"
                ).fetchone()
                if row is not None:
                    payload = json.loads(row[0])
                    if isinstance(payload, dict) and isinstance(payload.get("schema_version"), int):
                        payload_schema = payload["schema_version"]
                    decode_state(row[0])
            return {
                "database_schema_version": database_schema,
                "payload_schema_version": payload_schema,
                "integrity_check": integrity,
            }
        finally:
            connection.close()
    except (OSError, sqlite3.DatabaseError, json.JSONDecodeError, MerlinError) as error:
        raise StorageError("database_unreadable", f"could not inspect SQLite database: {error}") from error


def _read_connection(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _has_application_tables(connection: sqlite3.Connection) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "AND name != 'merlin_update_notices' LIMIT 1"
    ).fetchone() is not None


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def _user_version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _ensure_private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=_DIRECTORY_MODE)
    path.chmod(_DIRECTORY_MODE)


def _create_private_file(path: Path, *, exclusive: bool = False) -> None:
    flags = os.O_CREAT | os.O_WRONLY
    if exclusive:
        flags |= os.O_EXCL
    descriptor = os.open(path, flags, _FILE_MODE)
    os.close(descriptor)
    path.chmod(_FILE_MODE)


def _write_private_json(path: Path, value: dict[str, Any]) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, _FILE_MODE)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(value, output, sort_keys=True, separators=(",", ":"))
        output.write("\n")


def _database_files(path: Path) -> tuple[Path, ...]:
    return path, Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}-journal")


def _mode_text(path: Path) -> str:
    return f"{path.stat().st_mode & 0o777:04o}"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise StorageError("invalid_time", "timestamps must include a timezone")
    return value.astimezone(timezone.utc)
