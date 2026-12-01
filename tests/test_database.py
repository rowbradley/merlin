from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

import pytest

from merlin_server.database import (
    CURRENT_DATABASE_SCHEMA_VERSION,
    StorageError,
    backup_database,
    default_backup_directory,
    initialize_database,
    inspect_database,
    restore_database,
)
from merlin_server.operating_store import OperatingStore
from merlin_server.store import MerlinStore


NOW = datetime(2026, 8, 18, 18, 30, tzinfo=timezone.utc)


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def _legacy_payload() -> dict:
    return {
        "schema_version": 1,
        "brief": None,
        "latest_attempt": None,
        "subjects": {},
    }


def _create_legacy_database(database: Path) -> None:
    database.parent.mkdir(parents=True, mode=0o755)
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE merlin_state (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                revision INTEGER NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE operating_native_reconciliation_applications (
                native_reconciliation_id TEXT PRIMARY KEY,
                source_versions TEXT NOT NULL,
                target_observations TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE operating_native_reconciliation_operations (
                native_reconciliation_id TEXT NOT NULL,
                operation_id TEXT NOT NULL,
                outcome TEXT NOT NULL,
                provider_identity TEXT,
                read_back TEXT,
                mismatches TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (native_reconciliation_id, operation_id)
            );
            CREATE TABLE operating_native_reconciliations (
                id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL UNIQUE,
                source_versions TEXT NOT NULL,
                coverage TEXT NOT NULL,
                proposal TEXT NOT NULL,
                manifest TEXT NOT NULL,
                manifest_hash TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status = 'prepared'),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        connection.execute(
            "INSERT INTO merlin_state(singleton, revision, payload) VALUES (1, 4, ?)",
            (json.dumps(_legacy_payload()),),
        )
        connection.execute(
            "INSERT INTO operating_native_reconciliations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-reconciliation",
                "legacy-fingerprint",
                "[]",
                "[]",
                '{"title":"Legacy","consequence":"Preserve it"}',
                "[]",
                "legacy-manifest-hash",
                "prepared",
                NOW.isoformat(),
                NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO operating_native_reconciliation_applications VALUES (?, ?, ?, ?, ?, ?)",
            (
                "legacy-reconciliation",
                "[]",
                "[]",
                "approved",
                NOW.isoformat(),
                NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO operating_native_reconciliation_operations VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-reconciliation",
                "operation-1",
                "applied",
                "linear:ENG-1",
                None,
                "[]",
                NOW.isoformat(),
            ),
        )
    database.parent.chmod(0o755)
    database.chmod(0o644)


def _downgrade_to_version_one(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "ALTER TABLE operating_settlements RENAME TO operating_settlements_v2"
        )
        connection.execute(
            """
            CREATE TABLE operating_settlements (
                record_kind TEXT NOT NULL CHECK (record_kind IN (
                    'native_reconciliation', 'workspace_import', 'prepared_change'
                )),
                record_id TEXT NOT NULL,
                resolution TEXT NOT NULL CHECK (resolution IN ('abandoned')),
                prior_status TEXT NOT NULL,
                reason TEXT NOT NULL,
                superseded_by TEXT,
                evidence TEXT NOT NULL,
                settled_at TEXT NOT NULL,
                PRIMARY KEY (record_kind, record_id)
            )
            """
        )
        connection.execute(
            "INSERT INTO operating_settlements VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "prepared_change",
                "old-preview",
                "abandoned",
                "prepared",
                "No longer needed.",
                None,
                "[]",
                NOW.isoformat(),
            ),
        )
        connection.execute("DROP TABLE operating_settlements_v2")
        connection.execute("PRAGMA user_version = 1")


def test_existing_database_is_backed_up_before_one_transactional_migration(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    _create_legacy_database(database)

    result = initialize_database(database, now=NOW)

    assert result["migrated"] is True
    assert result["from_version"] == 0
    assert result["to_version"] == CURRENT_DATABASE_SCHEMA_VERSION
    assert result["validation"] == "full"
    snapshot = Path(result["backup_path"])
    assert snapshot.parent == default_backup_directory(database)
    assert snapshot.exists()
    assert _mode(database.parent) == 0o700
    assert _mode(database) == 0o600
    assert _mode(snapshot.parent) == 0o700
    assert _mode(snapshot) == 0o600

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == CURRENT_DATABASE_SCHEMA_VERSION
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state").fetchone()[0])
        operation_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(operating_native_reconciliation_operations)"
            )
        }
        application_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(operating_native_reconciliation_applications)"
            )
        }
        intent_key = connection.execute(
            "SELECT intent_key FROM operating_native_reconciliations "
            "WHERE id = 'legacy-reconciliation'"
        ).fetchone()[0]
        migrated_application = connection.execute(
            "SELECT approved_native_reconciliation_id "
            "FROM operating_native_reconciliation_applications "
            "WHERE native_reconciliation_id = 'legacy-reconciliation'"
        ).fetchone()[0]
        observed_target = connection.execute(
            "SELECT observed_target_id FROM operating_native_reconciliation_operations "
            "WHERE native_reconciliation_id = 'legacy-reconciliation'"
        ).fetchone()[0]
    assert payload["schema_version"] == 1
    assert "observed_target_id" in operation_columns
    assert "provider_identity" not in operation_columns
    assert "approved_native_reconciliation_id" in application_columns
    assert intent_key is None
    assert migrated_application == "legacy-reconciliation"
    assert observed_target == "linear:ENG-1"
    with sqlite3.connect(database) as connection:
        application_info = {
            row[1]: {"type": row[2], "not_null": row[3], "primary_key": row[5]}
            for row in connection.execute(
                "PRAGMA table_info(operating_native_reconciliation_applications)"
            )
        }
    assert application_info["approved_native_reconciliation_id"] == {
        "type": "TEXT",
        "not_null": 1,
        "primary_key": 0,
    }

    with sqlite3.connect(snapshot) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        snapshot_payload = json.loads(connection.execute("SELECT payload FROM merlin_state").fetchone()[0])
    assert snapshot_payload["schema_version"] == 1

    metadata_path = Path(f"{snapshot}.json")
    metadata = json.loads(metadata_path.read_text())
    assert metadata["reason"] == "schema_migration"
    assert metadata["from_database_schema"] == 0
    assert metadata["to_database_schema"] == CURRENT_DATABASE_SCHEMA_VERSION
    assert metadata["payload_schema"] == 1
    assert metadata["integrity_check"] == "ok"
    assert len(metadata["sha256"]) == 64
    assert _mode(metadata_path) == 0o600


def test_failed_migration_preserves_the_original_and_a_valid_snapshot(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE operating_meta (singleton INTEGER PRIMARY KEY)")

    with pytest.raises(StorageError) as caught:
        initialize_database(database, now=NOW)

    assert caught.value.code == "database_migration_failed"
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        columns = {row[1] for row in connection.execute("PRAGMA table_info(operating_meta)")}
    assert columns == {"singleton"}
    snapshots = list(default_backup_directory(database).glob("*.sqlite3"))
    assert len(snapshots) == 1
    with sqlite3.connect(snapshots[0]) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_newer_database_schema_fails_closed(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA user_version = 99")

    with pytest.raises(StorageError) as caught:
        initialize_database(database, now=NOW)

    assert caught.value.code == "database_schema_newer"
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99


def test_current_database_version_rejects_a_weakened_schema(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)
    with sqlite3.connect(database) as connection:
        connection.execute("DROP INDEX operating_previews_status_updated_idx")

    with pytest.raises(StorageError) as caught:
        initialize_database(database, now=NOW)

    assert caught.value.code == "database_schema_invalid"


def test_repeated_initialization_uses_a_schema_identity_cache_without_hiding_ddl_changes(
    tmp_path: Path,
) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"

    first = initialize_database(database, now=NOW)
    second = initialize_database(database, now=NOW)

    assert first["validation"] == "full"
    assert second["validation"] == "cached"
    with sqlite3.connect(database) as connection:
        connection.execute("DROP INDEX operating_previews_status_updated_idx")
    with pytest.raises(StorageError) as caught:
        initialize_database(database, now=NOW)
    assert caught.value.code == "database_schema_invalid"


def test_migration_preserves_active_and_legacy_unprojected_records(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(
            "INSERT INTO merlin_update_notices VALUES (?, ?, ?, ?)",
            ("codex", "2026-08-19T00:00:00+00:00", "0.7.0", None),
        )
        connection.execute(
            "INSERT INTO operating_sources VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "source-1",
                "direct_file",
                "/tmp/source",
                "hash",
                NOW.isoformat(),
                "private",
                NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO operating_mandates VALUES (?, ?, ?, ?, ?, ?)",
            ("mandate-1", "key", "version", "{}", "active", NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO operating_previews VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "preview-1",
                "source-1",
                "mandate-1",
                "fingerprint",
                "{}",
                "{}",
                "rejected",
                NOW.isoformat(),
                NOW.isoformat(),
            ),
        )
        connection.execute(
            "INSERT INTO operating_preview_settlements VALUES (?, ?, ?, ?, ?)",
            ("preview-1", "superseded_by_destination", "{}", "{}", NOW.isoformat()),
        )
        connection.execute(
            "INSERT INTO operating_native_reconciliations"
            "(id, fingerprint, intent_key, source_versions, coverage, proposal, manifest, "
            "manifest_hash, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "reconciliation-1",
                "reconciliation-fingerprint",
                "legacy-lineage-key",
                "[]",
                "[]",
                '{"title":"Legacy record","consequence":"Retained for audit"}',
                "[]",
                "manifest-hash",
                "prepared",
                NOW.isoformat(),
                NOW.isoformat(),
            ),
        )
        connection.execute("PRAGMA user_version = 0")

    migrated = initialize_database(database, now=NOW)

    assert migrated["migrated"] is True
    with sqlite3.connect(database) as connection:
        notice = connection.execute(
            "SELECT last_notified_version FROM merlin_update_notices WHERE host = 'codex'"
        ).fetchone()
        settlement = connection.execute(
            "SELECT reason FROM operating_preview_settlements WHERE preview_id = 'preview-1'"
        ).fetchone()
        lineage = connection.execute(
            "SELECT intent_key FROM operating_native_reconciliations WHERE id = 'reconciliation-1'"
        ).fetchone()
    assert notice == ("0.7.0",)
    assert settlement == ("superseded_by_destination",)
    assert lineage == ("legacy-lineage-key",)
    compact = OperatingStore(database).read_compact()
    assert "legacy-lineage-key" not in json.dumps(compact)
    assert "superseded_by_destination" not in json.dumps(compact)


def test_version_two_migration_preserves_settlements_and_allows_superseded(
    tmp_path: Path,
) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)
    _downgrade_to_version_one(database)

    migrated = initialize_database(database, now=NOW)

    assert migrated["from_version"] == 1
    assert migrated["to_version"] == CURRENT_DATABASE_SCHEMA_VERSION
    with sqlite3.connect(database) as connection:
        preserved = connection.execute(
            "SELECT resolution, reason FROM operating_settlements "
            "WHERE record_kind = 'prepared_change' AND record_id = 'old-preview'"
        ).fetchone()
        connection.execute(
            "INSERT INTO operating_settlements VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "native_reconciliation",
                "new-reconciliation",
                "superseded",
                "unknown",
                "A later verified state replaced it.",
                None,
                "[]",
                NOW.isoformat(),
            ),
        )
    assert preserved == ("abandoned", "No longer needed.")


def test_corrupt_database_stops_initialization_without_overwriting_evidence(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    database.parent.mkdir()
    database.write_bytes(b"not a sqlite database")

    with pytest.raises(StorageError) as caught:
        initialize_database(database, now=NOW)

    assert caught.value.code == "database_unreadable"
    assert database.read_bytes() == b"not a sqlite database"


def test_manual_backup_and_explicit_restore_recover_the_pre_upgrade_database(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    _create_legacy_database(database)
    migrated = initialize_database(database, now=NOW)
    migration_snapshot = Path(migrated["backup_path"])

    MerlinStore(database).mark_key_documents_prompted(4)
    current_backup = backup_database(database, reason="manual", now=NOW)
    assert Path(current_backup["backup_path"]).exists()

    with pytest.raises(StorageError) as caught:
        restore_database(database, migration_snapshot, now=NOW)
    assert caught.value.code == "restore_requires_replace"

    restored = restore_database(database, migration_snapshot, replace=True, now=NOW)

    assert restored["database_schema_version"] == 0
    assert restored["payload_schema_version"] == 1
    assert restored["integrity_check"] == "ok"
    assert Path(restored["protective_backup_path"]).exists()
    assert _mode(database) == 0o600
    with sqlite3.connect(database) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state").fetchone()[0])
        assert payload["schema_version"] == 1
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0


def test_restore_migrates_an_older_snapshot_and_preserves_its_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    database = tmp_path / "state" / "merlin.sqlite3"
    MerlinStore(database).mark_key_documents_prompted(0)
    expected = MerlinStore(database).read()
    _downgrade_to_version_one(database)
    snapshot = Path(initialize_database(database, now=NOW)["backup_path"])
    snapshot_bytes = snapshot.read_bytes()
    MerlinStore(database).set_user_config(expected["revision"], "zoom")
    assert MerlinStore(database).read() != expected

    restored = restore_database(database, snapshot, replace=True, now=NOW)

    assert restored["database_schema_version"] == CURRENT_DATABASE_SCHEMA_VERSION
    assert restored["integrity_check"] == "ok"
    assert restored["snapshot"] == str(snapshot)
    assert restored["snapshot_metadata"]["from_database_schema"] == 1
    assert Path(restored["protective_backup_path"]).exists()
    assert snapshot.read_bytes() == snapshot_bytes
    assert _mode(database) == 0o600
    assert [path.name for path in database.parent.iterdir()] == [database.name]
    assert list(scratch.iterdir()) == []
    reopened = initialize_database(database, now=NOW)
    assert reopened["migrated"] is False
    assert reopened["validation"] == "full"
    assert MerlinStore(database).read() == expected
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT resolution, reason FROM operating_settlements "
            "WHERE record_kind = 'prepared_change' AND record_id = 'old-preview'"
        ).fetchone() == ("abandoned", "No longer needed.")


@pytest.mark.parametrize(
    "damage",
    [
        "ALTER TABLE operating_settlements DROP COLUMN evidence",
        "DROP INDEX operating_previews_status_updated_idx",
    ],
    ids=["migration-step-fails", "migrated-schema-is-invalid"],
)
def test_failed_snapshot_migration_leaves_live_state_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    source = tmp_path / "source" / "merlin.sqlite3"
    initialize_database(source, now=NOW)
    _downgrade_to_version_one(source)
    with sqlite3.connect(source) as connection:
        connection.execute(damage)
    snapshot = Path(backup_database(source, reason="transfer", now=NOW)["backup_path"])
    database = tmp_path / "state" / "merlin.sqlite3"
    MerlinStore(database).mark_key_documents_prompted(0)
    live_bytes = database.read_bytes()

    with pytest.raises(StorageError) as caught:
        restore_database(
            database,
            snapshot,
            replace=True,
            now=NOW,
            backup_directory=tmp_path / "restore-backups",
        )

    assert caught.value.code == "database_schema_invalid"
    assert database.read_bytes() == live_bytes
    assert [path.name for path in database.parent.iterdir()] == [database.name]
    assert not (tmp_path / "restore-backups").exists()
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("newer_payload", [False, True])
def test_restore_names_a_snapshot_from_a_newer_schema(
    tmp_path: Path, newer_payload: bool
) -> None:
    source = tmp_path / "source" / "merlin.sqlite3"
    initialize_database(source, now=NOW)
    with sqlite3.connect(source) as connection:
        connection.execute(f"PRAGMA user_version = {CURRENT_DATABASE_SCHEMA_VERSION + 1}")
    snapshot = Path(backup_database(source, reason="manual", now=NOW)["backup_path"])
    if newer_payload:
        with sqlite3.connect(snapshot) as connection:
            connection.execute(
                "INSERT INTO merlin_state VALUES (1, 1, ?)",
                (json.dumps({"schema_version": 99}),),
            )
    database = tmp_path / "state" / "merlin.sqlite3"
    MerlinStore(database).mark_key_documents_prompted(0)
    live_bytes = database.read_bytes()

    with pytest.raises(StorageError) as caught:
        restore_database(database, snapshot, replace=True, now=NOW)

    assert caught.value.code == "snapshot_schema_newer"
    assert database.read_bytes() == live_bytes


def test_restore_accepts_a_supported_snapshot_taken_before_a_newer_migration(
    tmp_path: Path,
) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)
    snapshot = Path(backup_database(database, reason="manual", now=NOW)["backup_path"])
    metadata_path = Path(f"{snapshot}.json")
    metadata = json.loads(metadata_path.read_text())
    metadata["reason"] = "schema_migration"
    metadata["to_database_schema"] = CURRENT_DATABASE_SCHEMA_VERSION + 1
    metadata_path.write_text(json.dumps(metadata))

    restored = restore_database(database, snapshot, replace=True, now=NOW)

    assert restored["database_schema_version"] == CURRENT_DATABASE_SCHEMA_VERSION


def test_unavailable_backup_directory_is_named_and_leaves_the_database_unmigrated(
    tmp_path: Path,
) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    _create_legacy_database(database)
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    backup_directory = blocker / "backups"

    with pytest.raises(StorageError) as caught:
        initialize_database(database, now=NOW, backup_directory=backup_directory)

    assert caught.value.code == "backup_directory_unavailable"
    assert str(backup_directory) in str(caught.value)
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0


def test_backup_refuses_the_live_database_directory_and_its_descendants(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)

    with pytest.raises(StorageError) as caught:
        backup_database(
            database,
            reason="manual",
            now=NOW,
            backup_directory=database.parent / "backups",
        )

    assert caught.value.code == "backup_location_unsafe"


def test_restore_preserves_a_corrupt_live_database_for_diagnosis(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)
    snapshot = Path(backup_database(database, reason="manual", now=NOW)["backup_path"])
    database.write_bytes(b"not a sqlite database")

    restored = restore_database(database, snapshot, replace=True, now=NOW)

    assert restored["integrity_check"] == "ok"
    assert restored["protective_backup_path"] is None
    preserved = [Path(path) for path in restored["preserved_damaged_files"]]
    assert len(preserved) == 1
    assert preserved[0].read_bytes() == b"not a sqlite database"
    assert _mode(preserved[0]) == 0o600


def test_restore_requires_snapshot_metadata_bound_to_the_selected_file(tmp_path: Path) -> None:
    source = tmp_path / "source" / "merlin.sqlite3"
    initialize_database(source, now=NOW)
    snapshot = Path(backup_database(source, reason="manual", now=NOW)["backup_path"])
    unbound = tmp_path / "unbound.sqlite3"
    unbound.write_bytes(snapshot.read_bytes())

    with pytest.raises(StorageError) as caught:
        restore_database(tmp_path / "target" / "merlin.sqlite3", unbound, now=NOW)

    assert caught.value.code == "snapshot_metadata_missing"


def test_restore_refuses_to_treat_the_live_database_as_a_snapshot(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)

    with pytest.raises(StorageError) as caught:
        restore_database(database, database, replace=True, now=NOW)

    assert caught.value.code == "snapshot_is_live_database"


def test_restore_rejects_an_integrity_clean_non_merlin_snapshot(tmp_path: Path) -> None:
    unrelated = tmp_path / "unrelated" / "not-merlin.sqlite3"
    unrelated.parent.mkdir()
    with sqlite3.connect(unrelated) as connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    snapshot = Path(backup_database(unrelated, reason="manual", now=NOW)["backup_path"])

    with pytest.raises(StorageError) as caught:
        restore_database(tmp_path / "target" / "merlin.sqlite3", snapshot, now=NOW)

    assert caught.value.code == "snapshot_not_merlin"


def test_inspection_reports_recovery_and_private_mode_status(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)

    status = inspect_database(database)

    assert status == {
        "database": str(database),
        "exists": True,
        "database_schema_version": CURRENT_DATABASE_SCHEMA_VERSION,
        "payload_schema_version": None,
        "integrity_check": "ok",
        "directory_mode": "0700",
        "database_mode": "0600",
        "backup_directory": str(default_backup_directory(database)),
    }


def test_live_sqlite_wal_sidecars_are_restricted_when_the_store_opens(tmp_path: Path) -> None:
    database = tmp_path / "state" / "merlin.sqlite3"
    initialize_database(database, now=NOW)
    wal = Path(f"{database}-wal")
    shm = Path(f"{database}-shm")
    writer = sqlite3.connect(database)
    try:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
        writer.execute(
            "UPDATE operating_meta SET revision = revision + 1 WHERE singleton = 1"
        )
        writer.commit()
        assert wal.exists()
        assert shm.exists()
        wal.chmod(0o644)
        shm.chmod(0o644)

        MerlinStore(database)

        assert _mode(wal) == 0o600
        assert _mode(shm) == 0o600
    finally:
        writer.close()


def test_state_cli_exposes_status_migration_backup_and_explicit_restore(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    database = tmp_path / "state" / "merlin.sqlite3"
    backup_directory = tmp_path / "snapshots"

    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "merlin_server.state_cli",
                "--database",
                str(database),
                "--backup-directory",
                str(backup_directory),
                *arguments,
            ],
            cwd=root,
            text=True,
            capture_output=True,
            check=False,
        )

    missing = run("status")
    assert missing.returncode == 0
    assert json.loads(missing.stdout)["exists"] is False

    migrated = run("migrate")
    assert migrated.returncode == 0
    assert json.loads(migrated.stdout)["database_schema_version"] == CURRENT_DATABASE_SCHEMA_VERSION

    backed_up = run("backup", "--reason", "transfer")
    assert backed_up.returncode == 0
    snapshot = Path(json.loads(backed_up.stdout)["backup_path"])
    assert snapshot.exists()
    assert snapshot.parent == backup_directory

    refused = run("restore", "--snapshot", str(snapshot))
    assert refused.returncode == 1
    assert json.loads(refused.stderr)["error"]["code"] == "restore_requires_replace"

    restored = run("restore", "--snapshot", str(snapshot), "--replace")
    assert restored.returncode == 0
    assert json.loads(restored.stdout)["integrity_check"] == "ok"


def test_a_database_holding_only_the_update_notice_table_migrates_without_a_snapshot(tmp_path: Path) -> None:
    state_directory = tmp_path / "state"
    state_directory.mkdir()
    database = state_directory / "merlin.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE merlin_update_notices (host TEXT PRIMARY KEY, next_check_after TEXT, "
            "last_notified_version TEXT, next_notice_after TEXT)"
        )
    backups = tmp_path / "backups"

    result = initialize_database(database, now=NOW, backup_directory=backups)

    assert result["migrated"] is True
    assert result["backup_path"] is None
    assert not backups.exists() or not list(backups.iterdir())
