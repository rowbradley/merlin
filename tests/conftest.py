"""Keep every test away from real Merlin state, whatever the caller's environment says."""

import pytest


@pytest.fixture(autouse=True)
def isolated_merlin_directories(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("merlin")
    monkeypatch.setenv("MERLIN_STATE_DIR", str(root / "state"))
    monkeypatch.setenv("MERLIN_BACKUP_DIR", str(root / "backups"))
