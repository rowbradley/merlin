from datetime import datetime, timedelta, timezone

import pytest

from merlin_server.schema import (
    MAX_KEY_DOCUMENTS,
    SCHEMA_VERSION,
    MerlinError,
    derive_key_document,
    empty_state,
    project_state,
    validate_backup_config,
    validate_backup_receipt,
)


NOW = datetime(2026, 8, 17, 16, 0, tzinfo=timezone.utc)


def raw_document(**overrides) -> dict:
    document = {
        "source": "gdrive",
        "locator": "https://docs.google.com/document/d/abc123/edit",
        "title": "Merlin product spec",
        "purpose": "Authoritative product boundaries and onboarding intent.",
        "project": "Merlin",
    }
    document.update(overrides)
    return document


def raw_backup_config(**overrides) -> dict:
    config = {
        "provider": "google_drive",
        "account_email": "owner@example.com",
        "folder_id": "folder-1",
        "folder_url": "https://drive.google.com/drive/folders/folder-1",
        "cadence_days": 7,
    }
    config.update(overrides)
    return config


def raw_backup_receipt(**overrides) -> dict:
    receipt = {
        "provider": "google_drive",
        "account_email": "owner@example.com",
        "folder_id": "folder-1",
        "database_file_id": "database-file-1",
        "metadata_file_id": "metadata-file-1",
        "snapshot_filename": "merlin-20260817.sqlite3",
        "snapshot_created_at": (NOW - timedelta(minutes=1)).isoformat(),
        "verified_at": NOW.isoformat(),
        "size_bytes": 2_269_184,
        "sha256": "a" * 64,
    }
    receipt.update(overrides)
    return receipt


def test_schema_version_is_five_and_empty_state_has_key_document_user_config_and_backup_fields() -> None:
    assert SCHEMA_VERSION == 5
    assert MAX_KEY_DOCUMENTS == 10
    state = empty_state()
    assert state["schema_version"] == 5
    assert state["key_documents"] == []
    assert state["key_documents_prompted_at"] is None
    assert state["user_config"] == {
        "canonical_meeting_content_source": None,
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }
    assert state["backup_receipt"] is None


def test_derive_key_document_adds_a_stable_id_from_source_and_locator() -> None:
    derived = derive_key_document(raw_document())
    assert set(derived) == {"source", "locator", "title", "purpose", "project", "document_id"}
    assert derived["document_id"] == derive_key_document(raw_document(title="Renamed"))["document_id"]
    assert derived["document_id"] != derive_key_document(raw_document(locator="https://docs.google.com/document/d/other/edit"))["document_id"]
    assert len(derived["document_id"]) == 16


def test_derive_key_document_defaults_project_to_null() -> None:
    raw = raw_document()
    del raw["project"]
    assert derive_key_document(raw)["project"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": ""},
        {"title": "x" * 201},
        {"source": "x" * 51},
        {"locator": "x" * 501},
        {"purpose": ""},
        {"purpose": "x" * 301},
        {"project": "x" * 201},
        {"project": 7},
        {"unexpected": "field"},
    ],
)
def test_derive_key_document_rejects_invalid_shapes(overrides) -> None:
    with pytest.raises(MerlinError) as error:
        derive_key_document(raw_document(**overrides))
    assert error.value.code == "invalid_key_document"


def test_derive_key_document_rejects_non_dict_input() -> None:
    with pytest.raises(MerlinError) as error:
        derive_key_document(["not", "a", "dict"])
    assert error.value.code == "invalid_key_document"


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider": "dropbox"},
        {"account_email": "not-an-email"},
        {"cadence_days": 0},
        {"cadence_days": 366},
        {"folder_url": "https://drive.google.com/drive/folders/other"},
        {"unexpected": "field"},
    ],
)
def test_backup_config_rejects_unsupported_or_mismatched_values(overrides) -> None:
    with pytest.raises(ValueError):
        validate_backup_config(raw_backup_config(**overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider": "dropbox"},
        {"account_email": "not-an-email"},
        {"metadata_file_id": "database-file-1"},
        {"snapshot_filename": "merlin.sqlite3/other"},
        {"snapshot_created_at": (NOW + timedelta(minutes=1)).isoformat()},
        {"size_bytes": 0},
        {"sha256": "not-a-digest"},
        {"unexpected": "field"},
    ],
)
def test_backup_receipt_rejects_invalid_evidence(overrides) -> None:
    with pytest.raises(ValueError):
        validate_backup_receipt(raw_backup_receipt(**overrides))


def test_projections_include_user_config_while_item_projection_omits_key_documents() -> None:
    state = empty_state()
    state["key_documents"] = [{**derive_key_document(raw_document()), "added_at": NOW.isoformat(), "last_verified_at": NOW.isoformat()}]
    state["key_documents_prompted_at"] = NOW.isoformat()
    state["user_config"]["canonical_meeting_content_source"] = "granola"

    brief = project_state(3, state, NOW, "brief", None)
    refresh = project_state(3, state, NOW, "refresh", None)
    item = project_state(3, state, NOW, "item", "missing")

    assert brief["key_documents"][0]["title"] == "Merlin product spec"
    assert brief["key_documents_prompted_at"] == NOW.isoformat()
    assert refresh["key_documents"] == brief["key_documents"]
    assert brief["user_config"] == {
        "canonical_meeting_content_source": "granola",
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }
    assert brief["backup_status"]["reason"] == "not_configured"
    assert refresh["user_config"] == brief["user_config"]
    assert item["user_config"] == brief["user_config"]
    assert "key_documents" not in item
    assert "key_documents_prompted_at" not in item
