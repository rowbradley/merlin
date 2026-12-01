from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from merlin_server.store import MerlinError, MerlinStore


NOW = datetime.now(timezone.utc).replace(microsecond=0)


def store(tmp_path) -> MerlinStore:
    return MerlinStore(tmp_path / "merlin.sqlite3")


def context(**overrides) -> dict:
    value = {
        "assessment_version": "issue-preparation/v1",
        "eligibility_basis": "assigned_to_user",
        "assessment_status": "ready",
        "essential_context": "The issue has a clear, bounded implementation path.",
        "decision_qualifiers": ["Keep the existing approval boundary."],
        "next_action": "Implement the bounded validation path.",
        "material_facts": {"issue": "MER-1", "obligation": "preserve approval"},
        "assessed_at": NOW.isoformat(),
        "source_refs": [{"source": "linear", "id": "MER-1", "label": "Prepared issue"}],
        "source_versions": [{"source": "linear", "id": "MER-1", "version": "updated-1"}],
    }
    value.update(overrides)
    return value


def candidate(subject="linear:issue:MER-1") -> dict:
    return {
        "subject_key": subject,
        "material_facts": {"issue": "MER-1", "status": "open"},
        "title": "Prepare Merlin issue",
        "why_now": "It is ready for an engineering decision.",
        "next_action": "Review the implementation path.",
        "source_refs": [{"source": "linear", "id": "MER-1", "label": "Merlin issue"}],
    }


def coverage() -> dict:
    return {
        source: {"status": "success", "scanned_at": NOW.isoformat(), "query_scope": "daily"}
        for source in ("calendar", "gmail", "slack")
    }


def test_legacy_state_and_unknown_subject_have_no_preparation(tmp_path) -> None:
    merlin = store(tmp_path)

    result = merlin.read_preparation("linear:issue:unknown", now=NOW)

    assert result == {
        "revision": 0,
        "subject_key": "linear:issue:unknown",
        "prepared_context": None,
        "time_expired": None,
        "current_item": None,
        "working_record": None,
        "disposition": None,
        "has_prior_disposition": False,
        "later_until": None,
    }


def test_completed_preparation_cannot_offer_a_current_action(tmp_path) -> None:
    merlin = store(tmp_path)
    with pytest.raises(MerlinError) as error:
        merlin.save_prepared_context(0, "linear:issue:MER-1", context(
            assessment_status="no_remaining_work", next_action="Proceed with the closed checkpoint."
        ))
    assert error.value.code == "invalid_prepared_context"
    result = merlin.save_prepared_context(0, "linear:issue:MER-1", context(
        assessment_status="no_remaining_work", next_action=None,
        decision_qualifiers=["Spend controls are unverified; reassess before broader beta."],
    ))
    assert result["prepared_context"]["next_action"] is None


def test_unranked_preparation_saves_and_exact_read_preserves_human_memory(tmp_path) -> None:
    merlin = store(tmp_path)
    brief = merlin.commit_refresh(0, "success", NOW, coverage(), items=[candidate()])
    item_id = brief["visible_items"][0]["item_id"]
    recorded = merlin.save_working_record(1, item_id, "human context", "human decision", "human next", [])
    merlin.set_item_state(recorded["revision"], item_id, "done")
    prepared = merlin.save_prepared_context(3, "linear:issue:MER-2", context())

    assert prepared["subject_key"] == "linear:issue:MER-2"
    assert prepared["prepared_context"] == context()
    saved = merlin.read_preparation("linear:issue:MER-1", now=NOW)
    assert saved["working_record"]["essential_context"] == "human context"
    assert saved["disposition"]["state"] == "done"
    assert saved["current_item"]["item_id"] == item_id


def test_preparation_expiry_list_and_item_projection_are_bounded(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.save_prepared_context(0, "linear:issue:MER-1", context())
    merlin.commit_refresh(1, "success", NOW, coverage(), items=[candidate()])

    exact = merlin.read_preparation("linear:issue:MER-1", now=NOW + timedelta(hours=4))
    assert exact["time_expired"] is True
    listed = merlin.read_preparation(offset=0, now=NOW)
    assert listed["prepared_items"] == [{
        "subject_key": "linear:issue:MER-1",
        "assessment_status": "ready",
        "eligibility_basis": "assigned_to_user",
        "next_action": "Implement the bounded validation path.",
        "assessed_at": NOW.isoformat(),
        "time_expired": False,
    }]
    item = merlin.read(scope="item", item_id=merlin.read(now=NOW)["visible_items"][0]["item_id"], now=NOW)
    assert item["prepared_context"] == context()
    assert item["preparation_time_expired"] is False


def test_preparation_rejects_stale_revision_stale_assessment_and_unbounded_metadata(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.save_prepared_context(0, "linear:issue:MER-1", context())
    with pytest.raises(MerlinError) as revision:
        merlin.save_prepared_context(0, "linear:issue:MER-2", context())
    assert revision.value.code == "revision_conflict"
    with pytest.raises(MerlinError) as stale:
        merlin.save_prepared_context(1, "linear:issue:MER-1", context(assessed_at=(NOW - timedelta(seconds=1)).isoformat()))
    assert stale.value.code == "stale_preparation"
    with pytest.raises(MerlinError) as metadata:
        merlin.save_prepared_context(1, "linear:issue:MER-2", context(material_facts={"observed_at": "2026-01-01"}))
    assert metadata.value.code == "invalid_prepared_context"


@pytest.mark.parametrize(
    "invalid",
    [
        context(next_action=None),
        context(source_versions=[]),
        context(source_versions=[{"source": "linear", "id": "OTHER", "version": "v1"}]),
        context(decision_qualifiers=["x"] * 6),
        context(material_facts={"fact": "x" * 4_001}),
    ],
)
def test_preparation_enforces_the_bounded_contract(tmp_path, invalid) -> None:
    with pytest.raises(MerlinError) as error:
        store(tmp_path).save_prepared_context(0, "linear:issue:MER-1", invalid)
    assert error.value.code == "invalid_prepared_context"


def test_corrupt_persisted_preparation_fails_closed(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.save_prepared_context(0, "linear:issue:MER-1", context())
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state WHERE singleton = 1").fetchone()[0])
        payload["subjects"]["linear:issue:MER-1"]["prepared_context"]["source_versions"] = []
        connection.execute("UPDATE merlin_state SET payload = ? WHERE singleton = 1", (json.dumps(payload),))
    with pytest.raises(MerlinError) as error:
        merlin.read_preparation("linear:issue:MER-1", now=NOW)
    assert error.value.code == "state_unreadable"


@pytest.mark.parametrize("offset_hours", [0, -6])
def test_capacity_prefers_old_empty_history_to_fresh_unranked_preparation(tmp_path, monkeypatch, offset_hours) -> None:
    monkeypatch.setattr("merlin_server.store.MAX_SUBJECTS", 3)
    merlin = store(tmp_path)
    old = NOW - timedelta(hours=3)
    newer = (NOW - timedelta(hours=2)).astimezone(timezone(timedelta(hours=offset_hours)))
    prepared = context(assessed_at=newer.isoformat())
    merlin.commit_refresh(0, "success", old, coverage(), items=[candidate("old:1"), candidate("old:2")])
    merlin.commit_refresh(1, "success", old, coverage(), items=[])
    merlin.save_prepared_context(2, "fresh:1", prepared)
    merlin.save_prepared_context(3, "fresh:2", prepared)
    # Reopen the persisted database, as a separate consuming session would.
    consumer = store(tmp_path)
    assert consumer.read_preparation("fresh:1")["prepared_context"] == prepared
    assert consumer.read_preparation("fresh:2")["prepared_context"] == prepared


def test_capacity_evicts_preparation_only_subjects_but_never_human_memory(tmp_path, monkeypatch) -> None:
    merlin = store(tmp_path)
    started = NOW - timedelta(days=1)
    for index in range(100):
        merlin.save_prepared_context(index, f"linear:issue:{index}", context(assessed_at=(started + timedelta(seconds=index)).isoformat()))
    added = merlin.save_prepared_context(100, "linear:issue:new", context(assessed_at=(started + timedelta(seconds=101)).isoformat()))
    assert added["revision"] == 101
    assert merlin.read_preparation("linear:issue:0", now=NOW)["prepared_context"] is None

    monkeypatch.setattr("merlin_server.store.MAX_SUBJECTS", 1)
    protected = store(tmp_path / "protected")
    first = protected.commit_refresh(0, "success", NOW, coverage(), items=[candidate("linear:issue:human")])
    protected.set_item_state(1, first["visible_items"][0]["item_id"], "done")
    with pytest.raises(MerlinError) as full:
        protected.save_prepared_context(2, "linear:issue:overflow", context(assessed_at=(started + timedelta(seconds=200)).isoformat()))
    assert full.value.code == "subject_memory_full"


def test_preparation_never_evicts_human_memory_that_left_the_brief(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("merlin_server.store.MAX_SUBJECTS", 2)
    merlin = store(tmp_path)
    first = merlin.commit_refresh(
        0, "success", NOW, coverage(), items=[candidate("linear:issue:done"), candidate("linear:issue:recorded")]
    )
    done, recorded = (item["item_id"] for item in first["visible_items"])
    merlin.set_item_state(1, done, "done")
    merlin.save_working_record(2, recorded, "context", "decision", "next", [])
    merlin.commit_refresh(3, "success", NOW, coverage(), items=[])

    with pytest.raises(MerlinError) as full:
        merlin.save_prepared_context(4, "linear:issue:overflow", context())

    assert full.value.code == "subject_memory_full"
    assert merlin.read_preparation("linear:issue:done")["has_prior_disposition"] is True
    assert merlin.read_preparation("linear:issue:recorded")["working_record"] is not None


def test_preparation_recovers_matching_dismissal_after_item_rotation(tmp_path) -> None:
    merlin = store(tmp_path)
    first = merlin.commit_refresh(0, "success", NOW, coverage(), items=[candidate()])
    item_id = first["visible_items"][0]["item_id"]
    merlin.set_item_state(1, item_id, "dismiss")
    merlin.commit_refresh(2, "success", NOW + timedelta(minutes=1), coverage(), items=[])
    saved = merlin.save_prepared_context(
        3,
        "linear:issue:MER-1",
        context(
            material_facts={"issue": "MER-1", "status": "open"},
            source_versions=[{"source": "linear", "id": "MER-1", "version": "updated-2"}],
        ),
    )

    assert saved["disposition"]["state"] == "dismissed"
    assert saved["has_prior_disposition"] is True
    restored = merlin.commit_refresh(4, "success", NOW + timedelta(minutes=2), coverage(), items=[candidate()])
    assert restored["visible_items"] == []


@pytest.mark.parametrize(
    "invalid",
    [
        context(source_versions=[None]),
        context(eligibility_basis=[]),
        context(assessment_status=[]),
    ],
)
def test_preparation_rejects_malformed_versions_and_enums_as_controlled_errors(tmp_path, invalid) -> None:
    with pytest.raises(MerlinError) as error:
        store(tmp_path).save_prepared_context(0, "linear:issue:MER-1", invalid)
    assert error.value.code == "invalid_prepared_context"
