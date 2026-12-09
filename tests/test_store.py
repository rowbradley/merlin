from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from merlin_server.database import StorageError, default_backup_directory
from merlin_server.schema import empty_state
from merlin_server.store import MerlinError, MerlinStore


NOW = datetime(2026, 7, 27, 16, 0, tzinfo=timezone.utc)


def candidate(*, subject="gmail:thread:t1", deadline="2026-07-28") -> dict:
    return {
        "subject_key": subject,
        "material_facts": {
            "request": "Verify the Google account sign-in",
            "owner": "Alex",
            "deadline": deadline,
            "status": "open",
        },
        "title": "Verify the Google account sign-in",
        "why_now": "The request is waiting for confirmation.",
        "next_action": "Open the sign-in email and verify the account.",
        "source_refs": [{"source": "gmail", "id": "t1", "label": "Sign-in thread"}],
    }


def complete_coverage() -> dict:
    return {
        source: {"status": "success", "scanned_at": NOW.isoformat(), "query_scope": "daily"}
        for source in ("calendar", "gmail", "slack")
    }


def linear_coverage() -> dict:
    return {
        source: {"status": "success", "scanned_at": NOW.isoformat(), "query_scope": "daily"}
        for source in ("linear", "calendar", "gmail", "slack")
    }


def store(tmp_path) -> MerlinStore:
    return MerlinStore(tmp_path / "merlin.sqlite3")


def backup_config(**overrides) -> dict:
    config = {
        "provider": "google_drive",
        "account_email": "owner@example.com",
        "folder_id": "drive-folder-1",
        "folder_url": "https://drive.google.com/drive/folders/drive-folder-1",
        "cadence_days": 7,
    }
    config.update(overrides)
    return config


def backup_receipt_arguments(**overrides) -> dict:
    arguments = {
        "provider": "google_drive",
        "account_email": "owner@example.com",
        "folder_id": "drive-folder-1",
        "database_file_id": "database-file-1",
        "metadata_file_id": "metadata-file-1",
        "snapshot_filename": "merlin-20260727.sqlite3",
        "snapshot_created_at": NOW - timedelta(minutes=1),
        "size_bytes": 2_269_184,
        "sha256": "a" * 64,
        "now": NOW,
    }
    arguments.update(overrides)
    return arguments


def refresh(store: MerlinStore, items: list[dict], *, now: datetime = NOW) -> dict:
    return store.commit_refresh(
        0,
        "success",
        now,
        complete_coverage(),
        items=items,
    )


def test_missing_database_reads_as_an_empty_revision_zero_projection(tmp_path) -> None:
    projection = store(tmp_path).read(now=NOW)

    assert projection["revision"] == 0
    assert projection["brief"] is None
    assert projection["visible_items"] == []


def test_first_initialization_saves_the_empty_state_row(tmp_path) -> None:
    store(tmp_path)

    with sqlite3.connect(tmp_path / "merlin.sqlite3") as connection:
        rows = connection.execute("SELECT singleton, revision FROM merlin_state").fetchall()

    assert rows == [(1, 0)]


def test_opening_and_reading_existing_state_does_not_need_the_write_lock(tmp_path) -> None:
    store(tmp_path)
    database = tmp_path / "merlin.sqlite3"
    before = database.read_bytes()
    writer = sqlite3.connect(database)
    try:
        writer.execute("BEGIN IMMEDIATE")
        projection = store(tmp_path).read()
        preparation = store(tmp_path).read_preparation()
    finally:
        writer.rollback()
        writer.close()

    assert projection["revision"] == 0
    assert preparation["revision"] == 0
    assert database.read_bytes() == before


def test_successful_refresh_commits_one_derived_item_with_complete_coverage(tmp_path) -> None:
    projection = refresh(store(tmp_path), [candidate()])

    assert projection["revision"] == 1
    assert len(projection["visible_items"]) == 1
    assert len(projection["visible_items"][0]["item_id"]) == 16
    assert projection["brief"]["coverage"] == complete_coverage()


def test_successful_refresh_rejects_error_payloads(tmp_path) -> None:
    with pytest.raises(MerlinError) as error:
        store(tmp_path).commit_refresh(
            0,
            "success",
            NOW,
            complete_coverage(),
            items=[],
            errors=[{"source": "gmail", "message": "unexpected"}],
        )

    assert error.value.code == "invalid_refresh_errors"


def test_failed_refresh_preserves_the_brief_and_success_requires_complete_coverage(tmp_path) -> None:
    merlin = store(tmp_path)
    first = refresh(merlin, [candidate()])
    failed = merlin.commit_refresh(
        1,
        "failure",
        NOW + timedelta(minutes=5),
        {"calendar": {"status": "success"}},
        errors=[{"source": "slack", "message": "Unavailable"}],
    )

    assert failed["revision"] == 2
    assert failed["latest_attempt"]["outcome"] == "failure"
    assert failed["brief"]["generated_at"] == first["brief"]["generated_at"]
    assert failed["visible_items"] == first["visible_items"]
    with pytest.raises(MerlinError, match="coverage") as error:
        merlin.commit_refresh(2, "success", NOW, {"calendar": {"status": "success"}}, items=[])
    assert error.value.code == "incomplete_coverage"


@pytest.mark.parametrize(
    ("age", "age_minutes", "freshness"),
    [
        (timedelta(hours=1), 60, "fresh"),
        (timedelta(hours=5), 300, "aging"),
        (timedelta(days=9), 12960, "stale"),
    ],
)
def test_brief_reports_its_age_and_freshness(tmp_path, age, age_minutes, freshness) -> None:
    merlin = store(tmp_path)
    refresh(merlin, [candidate()])

    brief = merlin.read(now=NOW + age)["brief"]

    assert brief["age_minutes"] == age_minutes
    assert brief["freshness"] == freshness


def test_a_newer_failed_refresh_does_not_make_an_old_brief_fresh(tmp_path) -> None:
    merlin = store(tmp_path)
    refresh(merlin, [candidate()])
    later = NOW + timedelta(days=9)
    merlin.commit_refresh(
        1,
        "failure",
        later,
        {"calendar": {"status": "success"}},
        errors=[{"source": "slack", "message": "Unavailable"}],
    )

    brief = merlin.read(now=later)["brief"]

    assert brief["freshness"] == "stale"
    assert brief["age_minutes"] == 12960


def test_linear_primary_requires_linear_coverage_and_invalidates_an_older_clear_brief(tmp_path) -> None:
    merlin = store(tmp_path)
    first = merlin.commit_refresh(0, "success", NOW, complete_coverage(), items=[])
    assert first["all_clear"] is True

    configured = merlin.set_user_config(1, primary_work_system="linear")
    assert configured["user_config"]["primary_work_system"] == "linear"
    assert configured["all_clear"] is False

    with pytest.raises(MerlinError) as incomplete:
        merlin.commit_refresh(2, "success", NOW, complete_coverage(), items=[])
    assert incomplete.value.code == "incomplete_coverage"

    refreshed = merlin.commit_refresh(2, "success", NOW, linear_coverage(), items=[])
    assert refreshed["all_clear"] is True

    disabled = merlin.set_user_config(3, primary_work_system="none")
    communication_only = merlin.commit_refresh(
        disabled["revision"], "success", NOW, complete_coverage(), items=[]
    )
    assert communication_only["all_clear"] is True


def coverage_for(*sources: str) -> dict:
    return {source: linear_coverage()[source] for source in sources}


def test_calendar_only_refresh_succeeds_and_reaches_all_clear(tmp_path) -> None:
    merlin = store(tmp_path)
    configured = merlin.set_user_config(0, refresh_sources=["calendar"])
    assert configured["user_config"]["refresh_sources"] == ["calendar"]

    refreshed = merlin.commit_refresh(1, "success", NOW, coverage_for("calendar"), items=[])

    assert refreshed["brief"]["coverage"] == coverage_for("calendar")
    assert refreshed["all_clear"] is True
    assert MerlinStore(merlin.database_path).read(now=NOW)["all_clear"] is True


def test_success_rejects_coverage_for_an_unconfigured_source(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.set_user_config(0, refresh_sources=["calendar"])

    with pytest.raises(MerlinError) as error:
        merlin.commit_refresh(1, "success", NOW, coverage_for("calendar", "slack"), items=[])

    assert error.value.code == "incomplete_coverage"
    assert str(error.value) == "coverage must include exactly Calendar"
    assert merlin.read(now=NOW)["brief"] is None


def test_linear_primary_adds_linear_to_the_configured_sources(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.set_user_config(0, primary_work_system="linear", refresh_sources=["calendar"])

    for incomplete in (coverage_for("calendar"), coverage_for("linear"), linear_coverage()):
        with pytest.raises(MerlinError) as error:
            merlin.commit_refresh(1, "success", NOW, incomplete, items=[])
        assert error.value.code == "incomplete_coverage"

    refreshed = merlin.commit_refresh(1, "success", NOW, coverage_for("linear", "calendar"), items=[])
    assert refreshed["all_clear"] is True


def test_changing_refresh_sources_waits_for_a_new_refresh_before_all_clear(tmp_path) -> None:
    merlin = store(tmp_path)
    assert refresh(merlin, [])["all_clear"] is True

    narrowed = merlin.set_user_config(1, refresh_sources=["calendar"])
    assert narrowed["all_clear"] is False
    assert narrowed["brief"]["coverage"] == complete_coverage()

    merlin.commit_refresh(2, "success", NOW, coverage_for("calendar"), items=[])
    widened = merlin.set_user_config(3, refresh_sources=["calendar", "gmail"])
    assert widened["all_clear"] is False


def test_version_four_state_migrates_and_still_requires_all_three(tmp_path) -> None:
    merlin = store(tmp_path)
    legacy = {
        "schema_version": 4,
        "brief": None,
        "latest_attempt": None,
        "subjects": {},
        "key_documents": [],
        "key_documents_prompted_at": None,
        "user_config": {
            "canonical_meeting_content_source": None,
            "primary_work_system": "none",
            "backup": None,
        },
        "backup_receipt": None,
    }
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute("UPDATE merlin_state SET payload = ?", (json.dumps(legacy),))

    def requires_all_three(revision: int) -> None:
        with pytest.raises(MerlinError) as error:
            merlin.commit_refresh(revision, "success", NOW, coverage_for("calendar"), items=[])
        assert error.value.code == "incomplete_coverage"
        refreshed = merlin.commit_refresh(revision, "success", NOW, complete_coverage(), items=[])
        assert refreshed["all_clear"] is True

    assert merlin.read(now=NOW)["user_config"] == {**legacy["user_config"], "refresh_sources": None}
    requires_all_three(0)
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state").fetchone()[0])
    assert payload["schema_version"] == 5
    assert payload["user_config"] == {**legacy["user_config"], "refresh_sources": None}

    merlin.set_user_config(1, refresh_sources=["calendar"])
    cleared = merlin.set_user_config(2, refresh_sources=None)
    assert cleared["user_config"]["refresh_sources"] is None
    requires_all_three(3)


def test_linear_alone_is_enough_for_a_refresh_and_all_clear(tmp_path) -> None:
    merlin = store(tmp_path)
    configured = merlin.set_user_config(0, primary_work_system="linear", refresh_sources=[])
    assert configured["user_config"]["refresh_sources"] == []

    for incomplete in ({}, coverage_for("linear", "calendar")):
        with pytest.raises(MerlinError) as error:
            merlin.commit_refresh(1, "success", NOW, incomplete, items=[])
        assert error.value.code == "incomplete_coverage"

    refreshed = merlin.commit_refresh(1, "success", NOW, coverage_for("linear"), items=[])
    assert refreshed["all_clear"] is True


@pytest.mark.parametrize("primary_work_system", ["none", None])
def test_user_config_rejects_either_change_that_leaves_no_refresh_source(tmp_path, primary_work_system) -> None:
    merlin = store(tmp_path)
    merlin.set_user_config(0, primary_work_system=primary_work_system)

    with pytest.raises(MerlinError) as emptied:
        merlin.set_user_config(1, refresh_sources=[])
    assert emptied.value.code == "no_refresh_sources"

    linear_only = merlin.set_user_config(1, primary_work_system="linear", refresh_sources=[])
    with pytest.raises(MerlinError) as switched:
        merlin.set_user_config(2, primary_work_system=primary_work_system)
    assert switched.value.code == "no_refresh_sources"
    assert merlin.read(now=NOW)["user_config"] == linear_only["user_config"]

    both = merlin.set_user_config(
        2, primary_work_system=primary_work_system, refresh_sources=["calendar"]
    )
    assert both["user_config"]["refresh_sources"] == ["calendar"]


@pytest.mark.parametrize("primary_work_system", ["linear", "none"])
@pytest.mark.parametrize(
    ("refresh_sources", "message"),
    [
        (["calendar", "notion"], "refresh_sources may contain only calendar, gmail, slack"),
        (["linear"], "refresh_sources may contain only calendar, gmail, slack"),
        (["calendar", {}], "refresh_sources may contain only calendar, gmail, slack"),
        (["calendar", "calendar"], "refresh_sources must not repeat a source"),
        ("calendar", "refresh_sources must be a list or null"),
    ],
    ids=["unknown", "linear", "non_text", "duplicate", "not_a_list"],
)
def test_user_config_rejects_invalid_refresh_sources(
    tmp_path, primary_work_system, refresh_sources, message
) -> None:
    merlin = store(tmp_path)
    before = merlin.set_user_config(0, primary_work_system=primary_work_system)

    with pytest.raises(MerlinError) as error:
        merlin.set_user_config(1, refresh_sources=refresh_sources)

    assert error.value.code == "invalid_user_config"
    assert str(error.value) == message
    assert merlin.read(now=NOW)["user_config"] == before["user_config"]


def test_done_and_dismiss_hide_only_the_current_item_version(tmp_path) -> None:
    merlin = store(tmp_path)
    first = refresh(merlin, [candidate()])
    first_item_id = first["visible_items"][0]["item_id"]
    done = merlin.set_item_state(1, first_item_id, "done")

    assert done["visible_items"] == []
    changed = merlin.commit_refresh(2, "success", NOW, complete_coverage(), items=[candidate(deadline="2026-07-29")])
    changed_item_id = changed["visible_items"][0]["item_id"]
    assert changed_item_id != first_item_id
    dismissed = merlin.set_item_state(3, changed_item_id, "dismiss")
    assert dismissed["visible_items"] == []


def test_later_hides_a_subject_until_its_absolute_timestamp(tmp_path) -> None:
    merlin = store(tmp_path)
    first = refresh(merlin, [candidate()])
    item_id = first["visible_items"][0]["item_id"]
    later_until = datetime.now(timezone.utc) + timedelta(hours=2)

    hidden = merlin.set_item_state(1, item_id, "later", later_until=later_until)
    assert hidden["visible_items"] == []
    changed = merlin.commit_refresh(2, "success", NOW, complete_coverage(), items=[candidate(deadline="2026-07-29")])
    assert changed["visible_items"] == []
    visible = merlin.read(now=later_until + timedelta(seconds=1))
    assert visible["visible_items"][0]["item_id"] != item_id


def test_stale_revision_reports_the_current_revision(tmp_path) -> None:
    merlin = store(tmp_path)
    refresh(merlin, [candidate()])

    with pytest.raises(MerlinError) as error:
        merlin.commit_refresh(0, "success", NOW, complete_coverage(), items=[])

    assert error.value.code == "revision_conflict"
    assert error.value.current_revision == 1


def test_working_record_tracks_previous_context_after_an_item_version_changes(tmp_path) -> None:
    merlin = store(tmp_path)
    first = refresh(merlin, [candidate()])
    item_id = first["visible_items"][0]["item_id"]
    saved = merlin.save_working_record(
        1,
        item_id,
        "x" * 1000,
        "d" * 500,
        "n" * 300,
        [{"source": "gmail", "id": str(index)} for index in range(10)],
    )
    assert saved["working_record"]["label"] == "current_context"
    changed = merlin.commit_refresh(2, "success", NOW, complete_coverage(), items=[candidate(deadline="2026-07-29")])
    changed_id = changed["visible_items"][0]["item_id"]
    assert merlin.read(scope="item", item_id=changed_id, now=NOW)["working_record"]["label"] == "previous_context"
    for context, decision, next_action, refs in (
        ("x" * 1001, "", "", []),
        ("", "d" * 501, "", []),
        ("", "", "n" * 301, []),
        ("", "", "", [{"source": "gmail"}] * 11),
    ):
        with pytest.raises(MerlinError) as error:
            merlin.save_working_record(3, changed_id, context, decision, next_action, refs)
        assert error.value.code == "invalid_working_record"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("subject_key", "s" * 301),
        ("title", "t" * 201),
        ("why_now", "w" * 501),
        ("next_action", "n" * 301),
        ("material_facts", {"nested": {"value": "x" * 4_001}}),
    ],
)
def test_refresh_rejects_oversized_candidate_fields(tmp_path, field, value) -> None:
    oversized = candidate()
    oversized[field] = value

    with pytest.raises(MerlinError) as error:
        refresh(store(tmp_path), [oversized])

    assert error.value.code == "invalid_item"


def test_source_references_are_concise_and_bounded_for_items_and_working_records(tmp_path) -> None:
    merlin = store(tmp_path)
    with_body = candidate()
    with_body["source_refs"] = [{"source": "gmail", "id": "t1", "body": "full message"}]

    with pytest.raises(MerlinError) as item_error:
        refresh(merlin, [with_body])
    assert item_error.value.code == "invalid_source_ref"

    first = refresh(merlin, [candidate()])
    with pytest.raises(MerlinError) as record_error:
        merlin.save_working_record(
            1,
            first["visible_items"][0]["item_id"],
            "",
            "",
            "",
            [{"source": "gmail", "id": "t1", "body": "full message"}],
        )
    assert record_error.value.code == "invalid_working_record"


@pytest.mark.parametrize(
    "errors",
    [
        [{"source": "slack", "message": "x" * 501}],
        [{"source": "slack", "message": "Unavailable", "body": "full response"}],
    ],
)
def test_failed_refresh_rejects_unbounded_error_payloads(tmp_path, errors) -> None:
    with pytest.raises(MerlinError) as error:
        store(tmp_path).commit_refresh(
            0,
            "failure",
            NOW,
            {"slack": {"status": "failure"}},
            errors=errors,
        )

    assert error.value.code == "invalid_refresh_errors"


def test_item_limit_and_all_clear_staleness_boundaries(tmp_path) -> None:
    merlin = store(tmp_path)
    six = [candidate(subject=f"gmail:thread:{index}") for index in range(6)]
    projection = refresh(merlin, six)
    assert len(projection["visible_items"]) == 6
    assert projection["all_clear"] is False
    with pytest.raises(MerlinError) as error:
        merlin.commit_refresh(1, "success", NOW, complete_coverage(), items=six + [candidate(subject="gmail:thread:seven")])
    assert error.value.code == "too_many_items"

    clear = store(tmp_path / "clear").commit_refresh(0, "success", NOW, complete_coverage(), items=[])
    assert clear["all_clear"] is True
    assert store(tmp_path / "clear").read(now=NOW + timedelta(hours=24, seconds=1))["all_clear"] is False


def test_all_clear_allows_a_brief_whose_items_are_all_suppressed(tmp_path) -> None:
    merlin = store(tmp_path)
    now = datetime.now(timezone.utc)
    initial = merlin.commit_refresh(
        0,
        "success",
        now,
        complete_coverage(),
        items=[
            candidate(subject="gmail:thread:done"),
            candidate(subject="gmail:thread:later"),
            candidate(subject="gmail:thread:dismissed"),
        ],
    )

    done = merlin.set_item_state(1, initial["visible_items"][0]["item_id"], "done")
    later = merlin.set_item_state(
        2,
        done["visible_items"][0]["item_id"],
        "later",
        later_until=now + timedelta(days=1),
    )
    dismissed = merlin.set_item_state(3, later["visible_items"][0]["item_id"], "dismiss")

    assert dismissed["visible_items"] == []
    assert dismissed["all_clear"] is True


def test_all_clear_rejects_a_successful_refresh_from_the_future(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.commit_refresh(0, "success", NOW + timedelta(minutes=1), complete_coverage(), items=[])

    assert merlin.read(now=NOW)["all_clear"] is False


def test_refreshing_an_active_subject_prevents_its_memory_from_being_pruned(tmp_path) -> None:
    merlin = store(tmp_path)
    start = datetime.now(timezone.utc)
    active_subject = "gmail:thread:active"
    first = merlin.commit_refresh(0, "success", start, complete_coverage(), items=[candidate(subject=active_subject)])
    merlin.set_item_state(1, first["visible_items"][0]["item_id"], "done")
    revision = 2
    for index in range(1, 100):
        result = merlin.commit_refresh(
            revision,
            "success",
            start + timedelta(seconds=index),
            complete_coverage(),
            items=[candidate(subject=f"gmail:thread:{index}")],
        )
        revision = result["revision"]

    result = merlin.commit_refresh(
        revision,
        "success",
        start + timedelta(seconds=100),
        complete_coverage(),
        items=[candidate(subject=active_subject), candidate(subject="gmail:thread:new")],
    )

    assert [item["subject_key"] for item in result["visible_items"]] == ["gmail:thread:new"]


@pytest.mark.parametrize("outcome", ["success", "failure"])
@pytest.mark.parametrize(
    "invalid_coverage",
    [
        None,
        {**complete_coverage(), "notion": {"status": "success"}},
        {**complete_coverage(), "gmail": {"status": "success", "query_scope": "Q" * 4_001}},
        {**complete_coverage(), "gmail": {"status": "success", "raw_body": "private message"}},
        {**complete_coverage(), "gmail": {"status": "success", "query_scope": {"raw_body": "private message"}}},
    ],
    ids=["null", "unknown_source", "oversized", "unknown_field", "nested_value"],
)
def test_invalid_coverage_is_rejected_and_state_stays_readable(tmp_path, outcome, invalid_coverage) -> None:
    merlin = store(tmp_path)
    before = refresh(merlin, [candidate()])

    with pytest.raises(MerlinError) as error:
        merlin.commit_refresh(1, outcome, NOW, invalid_coverage)

    assert error.value.code == "invalid_coverage"
    assert merlin.read(now=NOW) == before


@pytest.mark.parametrize("partial_coverage", [{}, {"linear": {"status": "failure"}, "slack": {}}])
def test_failed_refresh_accepts_partial_coverage(tmp_path, partial_coverage) -> None:
    merlin = store(tmp_path)

    merlin.commit_refresh(0, "failure", NOW, partial_coverage)

    assert merlin.read(now=NOW)["latest_attempt"]["coverage"] == partial_coverage


def test_coverage_stored_before_field_limits_stays_readable_and_all_clear(tmp_path) -> None:
    merlin = store(tmp_path)
    refresh(merlin, [])
    legacy_coverage = {
        source: {"status": "success", "query_scope": "Q" * 4_001, "result_count": 3}
        for source in complete_coverage()
    }
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state").fetchone()[0])
        payload["brief"]["coverage"] = legacy_coverage
        payload["latest_attempt"]["coverage"] = legacy_coverage
        connection.execute("UPDATE merlin_state SET payload = ?", (json.dumps(payload),))

    projection = merlin.read(now=NOW)

    assert projection["brief"]["coverage"] == legacy_coverage
    assert projection["all_clear"] is True


def test_refresh_rejects_duplicate_items(tmp_path) -> None:
    merlin = store(tmp_path)

    with pytest.raises(MerlinError) as error:
        merlin.commit_refresh(0, "success", NOW, complete_coverage(), items=[candidate(), candidate()])

    assert error.value.code == "duplicate_item"
    assert merlin.read(now=NOW)["revision"] == 0


@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_refresh_rejects_an_attempt_time_well_in_the_future(tmp_path, outcome) -> None:
    merlin = store(tmp_path)
    now = datetime.now(timezone.utc)

    with pytest.raises(MerlinError) as error:
        merlin.commit_refresh(0, outcome, now + timedelta(minutes=10), complete_coverage())

    assert error.value.code == "invalid_time"
    assert merlin.read()["revision"] == 0
    assert merlin.commit_refresh(0, outcome, now + timedelta(minutes=1), complete_coverage())["revision"] == 1


def set_store_clock(monkeypatch, moment: datetime) -> None:
    class StoreClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    monkeypatch.setattr("merlin_server.store.datetime", StoreClock)


def test_state_stays_readable_when_the_clock_moves_back_after_saving_a_context(tmp_path, monkeypatch) -> None:
    merlin = store(tmp_path)
    ahead = datetime.now(timezone.utc) + timedelta(seconds=5)
    context = {
        "assessment_version": "issue-preparation/v1",
        "eligibility_basis": "assigned_to_user",
        "assessment_status": "ready",
        "essential_context": "The issue is ready.",
        "decision_qualifiers": [],
        "next_action": "Implement it.",
        "material_facts": {"status": "open"},
        "assessed_at": ahead.isoformat(),
        "source_refs": [{"source": "linear", "id": "MER-1"}],
        "source_versions": [{"source": "linear", "id": "MER-1", "version": "v1"}],
    }
    with monkeypatch.context() as clock:
        set_store_clock(clock, ahead)
        merlin.save_prepared_context(0, "linear:issue:MER-1", context)

    assert merlin.read()["revision"] == 1
    assert merlin.read_preparation("linear:issue:MER-1")["prepared_context"] == context
    future = {**context, "assessed_at": (ahead + timedelta(hours=1)).isoformat()}
    with pytest.raises(MerlinError) as error:
        merlin.save_prepared_context(1, "linear:issue:MER-1", future)
    assert error.value.code == "invalid_prepared_context"
    assert "future" in str(error.value)


def test_completing_items_across_many_refreshes_never_fills_subject_memory(tmp_path) -> None:
    merlin = store(tmp_path)
    started = datetime.now(timezone.utc) - timedelta(days=1)
    revision = 0
    for batch in range(50):
        refreshed = merlin.commit_refresh(
            revision,
            "success",
            started + timedelta(minutes=batch),
            complete_coverage(),
            items=[candidate(subject=f"linear:issue:{batch * 3 + offset}") for offset in range(3)],
        )
        revision = refreshed["revision"]
        for item in refreshed["visible_items"]:
            revision = merlin.set_item_state(revision, item["item_id"], "done")["revision"]

    assert merlin.read_preparation("linear:issue:149")["has_prior_disposition"] is True
    assert merlin.read_preparation("linear:issue:50")["has_prior_disposition"] is True
    assert merlin.read_preparation("linear:issue:49")["has_prior_disposition"] is False


def test_a_still_snoozed_subject_survives_eviction(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("merlin_server.store.MAX_SUBJECTS", 2)
    merlin = store(tmp_path)
    now = datetime.now(timezone.utc)
    snoozed = candidate(subject="linear:issue:snoozed")
    first = merlin.commit_refresh(
        0, "success", now, complete_coverage(), items=[snoozed, candidate(subject="linear:issue:done")]
    )
    merlin.set_item_state(1, first["visible_items"][0]["item_id"], "later", later_until=now + timedelta(minutes=2))
    merlin.set_item_state(2, first["visible_items"][1]["item_id"], "done")

    # A model-supplied refresh time past the snooze must not expire it.
    merlin.commit_refresh(
        3, "success", now + timedelta(minutes=4), complete_coverage(), items=[candidate(subject="linear:issue:new")]
    )

    assert merlin.read_preparation("linear:issue:done")["has_prior_disposition"] is False
    restored = merlin.commit_refresh(4, "success", now, complete_coverage(), items=[snoozed])
    assert restored["visible_items"] == []


def test_eviction_takes_expired_snoozes_then_completed_items_then_working_records(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("merlin_server.store.MAX_SUBJECTS", 4)
    merlin = store(tmp_path)
    start = datetime.now(timezone.utc) - timedelta(hours=3)
    keys = [f"linear:issue:{name}" for name in ("recorded", "done", "expired", "snoozed")]
    first = merlin.commit_refresh(
        0, "success", start, complete_coverage(), items=[candidate(subject=key) for key in keys]
    )
    recorded, done, expired, snoozed = (item["item_id"] for item in first["visible_items"])
    # Ages run opposite to the eviction order, so only the order can explain the result.
    set_store_clock(monkeypatch, start + timedelta(minutes=1))
    merlin.save_working_record(1, recorded, "context", "decision", "next", [])
    set_store_clock(monkeypatch, start + timedelta(minutes=2))
    merlin.set_item_state(2, done, "done")
    set_store_clock(monkeypatch, start + timedelta(minutes=3))
    merlin.set_item_state(3, expired, "later", later_until=start + timedelta(hours=1))
    merlin.set_item_state(4, snoozed, "later", later_until=start + timedelta(days=1))
    set_store_clock(monkeypatch, start + timedelta(hours=2))

    def remembered() -> list[str]:
        records = {key: merlin.read_preparation(key) for key in keys}
        return [
            key.rsplit(":", 1)[1]
            for key, record in records.items()
            if record["working_record"] or record["has_prior_disposition"] or record["later_until"]
        ]

    def refresh_with_new_items(revision: int, count: int) -> dict:
        items = [candidate(subject=f"linear:issue:new-{index}") for index in range(count)]
        return merlin.commit_refresh(
            revision, "success", start + timedelta(hours=2), complete_coverage(), items=items
        )

    refresh_with_new_items(5, 1)
    assert remembered() == ["recorded", "done", "snoozed"]
    refresh_with_new_items(6, 2)
    assert remembered() == ["recorded", "snoozed"]
    refresh_with_new_items(7, 3)
    assert remembered() == ["snoozed"]
    with pytest.raises(MerlinError) as full:
        refresh_with_new_items(8, 4)
    assert full.value.code == "subject_memory_full"
    assert remembered() == ["snoozed"]


@pytest.mark.parametrize(
    "corrupt_state",
    [
        {"schema_version": 1, "brief": None, "latest_attempt": None, "subjects": []},
        {"schema_version": 1, "brief": {}, "latest_attempt": None, "subjects": {}},
        {"schema_version": 3, "brief": None, "latest_attempt": None, "subjects": {}},
        {"schema_version": 4, "brief": None, "latest_attempt": None, "subjects": {}},
        {**empty_state(), "user_config": {**empty_state()["user_config"], "refresh_sources": []}},
        {**empty_state(), "schema_version": 5, "user_config": {
            "canonical_meeting_content_source": None, "primary_work_system": None, "backup": None,
        }},
    ],
)
def test_semantically_malformed_persisted_state_is_reported_as_unreadable(tmp_path, corrupt_state) -> None:
    merlin = store(tmp_path)
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute("UPDATE merlin_state SET payload = ? WHERE singleton = 1", (json.dumps(corrupt_state),))

    with pytest.raises(MerlinError) as error:
        merlin.read(now=NOW)

    assert error.value.code == "state_unreadable"


def test_unparseable_persisted_later_until_is_reported_as_unreadable(tmp_path) -> None:
    merlin = store(tmp_path)
    refresh(merlin, [candidate()])
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state WHERE singleton = 1").fetchone()[0])
        payload["subjects"]["gmail:thread:t1"]["later_until"] = "tomorrow"
        connection.execute("UPDATE merlin_state SET payload = ? WHERE singleton = 1", (json.dumps(payload),))

    with pytest.raises(MerlinError) as error:
        merlin.read(now=NOW)

    assert error.value.code == "state_unreadable"


def key_document(**overrides) -> dict:
    document = {
        "source": "gdrive",
        "locator": "https://docs.google.com/document/d/abc123/edit",
        "title": "Merlin product spec",
        "purpose": "Authoritative product boundaries and onboarding intent.",
        "project": "Merlin",
    }
    document.update(overrides)
    return document


def test_version_one_state_upgrades_on_read_and_persists_on_next_write(tmp_path) -> None:
    merlin = store(tmp_path)
    legacy = {"schema_version": 1, "brief": None, "latest_attempt": None, "subjects": {}}
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute("UPDATE merlin_state SET revision = 4, payload = ? WHERE singleton = 1", (json.dumps(legacy),))

    projection = merlin.read(now=NOW)
    assert projection["revision"] == 4
    assert projection["key_documents"] == []
    assert projection["key_documents_prompted_at"] is None
    assert projection["user_config"] == {
        "canonical_meeting_content_source": None,
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }
    assert projection["backup_status"]["reason"] == "not_configured"

    merlin.mark_key_documents_prompted(4)
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state WHERE singleton = 1").fetchone()[0])
    assert payload["schema_version"] == 5
    assert payload["key_documents"] == []
    assert isinstance(payload["key_documents_prompted_at"], str)
    assert payload["user_config"] == {
        "canonical_meeting_content_source": None,
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }
    assert payload["backup_receipt"] is None


def test_version_two_state_without_user_config_reads_with_the_default_and_persists_on_write(tmp_path) -> None:
    merlin = store(tmp_path)
    legacy = {
        "schema_version": 2,
        "brief": None,
        "latest_attempt": None,
        "subjects": {},
        "key_documents": [],
        "key_documents_prompted_at": None,
    }
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute("UPDATE merlin_state SET revision = 4, payload = ? WHERE singleton = 1", (json.dumps(legacy),))

    projection = merlin.read(now=NOW)

    assert projection["revision"] == 4
    assert projection["user_config"] == {
        "canonical_meeting_content_source": None,
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }

    merlin.set_user_config(4, "granola")
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state WHERE singleton = 1").fetchone()[0])
    assert payload["schema_version"] == 5
    assert payload["user_config"] == {
        "canonical_meeting_content_source": "granola",
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }


def test_version_three_state_adds_an_unset_primary_work_system(tmp_path) -> None:
    merlin = store(tmp_path)
    legacy = {
        "schema_version": 3,
        "brief": None,
        "latest_attempt": None,
        "subjects": {},
        "key_documents": [],
        "key_documents_prompted_at": None,
        "user_config": {
            "canonical_meeting_content_source": "zoom",
            "backup": None,
        },
        "backup_receipt": None,
    }
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute(
            "UPDATE merlin_state SET revision = 2, payload = ? WHERE singleton = 1",
            (json.dumps(legacy),),
        )

    projection = merlin.read(now=NOW)
    assert projection["user_config"] == {
        "canonical_meeting_content_source": "zoom",
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }

    merlin.set_user_config(2, primary_work_system="linear")
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload FROM merlin_state WHERE singleton = 1"
            ).fetchone()[0]
        )
    assert payload["schema_version"] == 5
    assert payload["user_config"]["primary_work_system"] == "linear"


def test_user_config_persists_a_per_instance_canonical_meeting_source(tmp_path) -> None:
    merlin = store(tmp_path)

    configured = merlin.set_user_config(0, "granola")

    assert configured["revision"] == 1
    assert configured["user_config"] == {
        "canonical_meeting_content_source": "granola",
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }
    assert MerlinStore(merlin.database_path).read(now=NOW)["user_config"] == configured["user_config"]

    cleared = merlin.set_user_config(1, None)
    assert cleared["user_config"] == {
        "canonical_meeting_content_source": None,
        "primary_work_system": None,
        "backup": None,
        "refresh_sources": None,
    }


def test_user_config_persists_and_validates_the_primary_work_system(tmp_path) -> None:
    merlin = store(tmp_path)

    configured = merlin.set_user_config(0, primary_work_system="linear")
    assert configured["user_config"]["primary_work_system"] == "linear"

    disabled = merlin.set_user_config(1, primary_work_system="none")
    assert disabled["user_config"]["primary_work_system"] == "none"

    with pytest.raises(MerlinError) as invalid:
        merlin.set_user_config(2, primary_work_system="jira")
    assert invalid.value.code == "invalid_user_config"


def test_backup_config_and_receipt_drive_the_recency_projection(tmp_path) -> None:
    merlin = store(tmp_path)

    configured = merlin.set_user_config(0, backup=backup_config())
    assert configured["user_config"]["canonical_meeting_content_source"] is None
    assert configured["user_config"]["backup"] == backup_config()
    assert configured["backup_status"] == {
        "configured": True,
        "due": True,
        "reason": "never_backed_up",
        "last_successful_at": None,
        "next_due_at": None,
        "receipt": None,
    }

    recorded = merlin.record_backup_receipt(
        configured["revision"], **backup_receipt_arguments()
    )
    assert recorded["backup_status"]["due"] is False
    assert recorded["backup_status"]["reason"] == "current"
    assert recorded["backup_status"]["last_successful_at"] == NOW.isoformat()
    assert recorded["backup_status"]["next_due_at"] == (
        NOW + timedelta(days=7)
    ).isoformat()
    assert recorded["backup_status"]["receipt"]["database_file_id"] == (
        "database-file-1"
    )

    due = merlin.read(now=NOW + timedelta(days=7))
    assert due["backup_status"]["due"] is True
    assert due["backup_status"]["reason"] == "overdue"


def test_backup_destination_change_is_due_and_mismatched_receipts_fail(tmp_path) -> None:
    merlin = store(tmp_path)
    configured = merlin.set_user_config(0, backup=backup_config())
    recorded = merlin.record_backup_receipt(
        configured["revision"], **backup_receipt_arguments()
    )

    changed = merlin.set_user_config(
        recorded["revision"],
        backup=backup_config(
            folder_id="drive-folder-2",
            folder_url="https://drive.google.com/drive/folders/drive-folder-2",
        ),
    )
    assert changed["backup_status"]["due"] is True
    assert changed["backup_status"]["reason"] == "destination_changed"

    with pytest.raises(MerlinError) as mismatch:
        merlin.record_backup_receipt(
            changed["revision"], **backup_receipt_arguments()
        )
    assert mismatch.value.code == "backup_destination_mismatch"


def test_backup_receipt_requires_a_configured_destination(tmp_path) -> None:
    merlin = store(tmp_path)

    with pytest.raises(MerlinError) as unconfigured:
        merlin.record_backup_receipt(0, **backup_receipt_arguments())

    assert unconfigured.value.code == "backup_not_configured"


def test_user_config_rejects_unknown_sources_and_stale_revisions(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.set_user_config(0, "granola")

    with pytest.raises(MerlinError) as invalid:
        merlin.set_user_config(1, "otter")
    assert invalid.value.code == "invalid_user_config"

    with pytest.raises(MerlinError) as stale:
        merlin.set_user_config(0, "zoom")
    assert stale.value.code == "revision_conflict"


def test_add_update_and_remove_key_documents(tmp_path) -> None:
    merlin = store(tmp_path)

    added = merlin.set_key_document(0, "add", document=key_document())
    assert added["revision"] == 1
    saved = added["key_documents"][0]
    assert saved["title"] == "Merlin product spec"
    assert saved["project"] == "Merlin"
    assert len(saved["document_id"]) == 16
    assert saved["added_at"] == saved["last_verified_at"]

    updated = merlin.set_key_document(
        1, "update", document_id=saved["document_id"], document=key_document(title="Merlin spec v2", project=None)
    )
    entry = updated["key_documents"][0]
    assert entry["title"] == "Merlin spec v2"
    assert entry["project"] is None
    assert entry["document_id"] == saved["document_id"]
    assert entry["added_at"] == saved["added_at"]

    removed = merlin.set_key_document(2, "remove", document_id=saved["document_id"])
    assert removed["revision"] == 3
    assert removed["key_documents"] == []


def test_update_cannot_change_source_or_locator(tmp_path) -> None:
    merlin = store(tmp_path)
    saved = merlin.set_key_document(0, "add", document=key_document())["key_documents"][0]

    with pytest.raises(MerlinError) as error:
        merlin.set_key_document(1, "update", document_id=saved["document_id"], document=key_document(locator="https://example.com/other"))
    assert error.value.code == "invalid_key_document"


def test_duplicate_full_unknown_and_invalid_action_errors(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.set_key_document(0, "add", document=key_document())

    with pytest.raises(MerlinError) as duplicate:
        merlin.set_key_document(1, "add", document=key_document(title="Same locator, new title"))
    assert duplicate.value.code == "duplicate_key_document"

    with pytest.raises(MerlinError) as unknown:
        merlin.set_key_document(1, "remove", document_id="0000000000000000")
    assert unknown.value.code == "unknown_key_document"

    with pytest.raises(MerlinError) as action:
        merlin.set_key_document(1, "archive", document_id="0000000000000000")
    assert action.value.code == "invalid_key_document_action"

    with pytest.raises(MerlinError) as missing:
        merlin.set_key_document(1, "add")
    assert missing.value.code == "invalid_key_document"

    revision = 1
    for index in range(1, 10):
        merlin.set_key_document(revision, "add", document=key_document(locator=f"https://example.com/{index}"))
        revision += 1
    with pytest.raises(MerlinError) as full:
        merlin.set_key_document(revision, "add", document=key_document(locator="https://example.com/eleventh"))
    assert full.value.code == "key_documents_full"


def test_key_document_writes_respect_the_revision_guard(tmp_path) -> None:
    merlin = store(tmp_path)
    merlin.set_key_document(0, "add", document=key_document())

    with pytest.raises(MerlinError) as error:
        merlin.set_key_document(0, "add", document=key_document(locator="https://example.com/2"))
    assert error.value.code == "revision_conflict"
    assert error.value.current_revision == 1

    with pytest.raises(MerlinError) as prompted:
        merlin.mark_key_documents_prompted(0)
    assert prompted.value.code == "revision_conflict"


def test_mark_key_documents_prompted_sets_the_timestamp_once(tmp_path) -> None:
    merlin = store(tmp_path)
    first = merlin.mark_key_documents_prompted(0)
    assert isinstance(first["key_documents_prompted_at"], str)
    second = merlin.mark_key_documents_prompted(1)
    assert second["key_documents_prompted_at"] == first["key_documents_prompted_at"]
    assert second["revision"] == 2


def test_persisted_key_documents_with_bad_shape_are_unreadable(tmp_path) -> None:
    merlin = store(tmp_path)
    corrupt = {"schema_version": 2, "brief": None, "latest_attempt": None, "subjects": {}, "key_documents": {"not": "a list"}, "key_documents_prompted_at": None}
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute("UPDATE merlin_state SET payload = ? WHERE singleton = 1", (json.dumps(corrupt),))

    with pytest.raises(MerlinError) as error:
        merlin.read(now=NOW)
    assert error.value.code == "state_unreadable"


def test_key_document_source_refs_must_match_a_saved_document(tmp_path) -> None:
    merlin = store(tmp_path)
    saved = merlin.set_key_document(0, "add", document=key_document())["key_documents"][0]
    good_ref = {"source": "key_document", "id": saved["document_id"], "label": saved["title"]}
    bad_ref = {"source": "key_document", "id": "0000000000000000", "label": "Ghost"}

    with pytest.raises(MerlinError) as refresh_error:
        merlin.commit_refresh(1, "success", NOW, complete_coverage(), items=[{**candidate(), "source_refs": [bad_ref]}])
    assert refresh_error.value.code == "unknown_key_document"

    projection = merlin.commit_refresh(1, "success", NOW, complete_coverage(), items=[{**candidate(), "source_refs": [good_ref]}])
    item_id = projection["visible_items"][0]["item_id"]

    with pytest.raises(MerlinError) as record_error:
        merlin.save_working_record(2, item_id, "context", "decision", "next", [bad_ref])
    assert record_error.value.code == "unknown_key_document"

    recorded = merlin.save_working_record(2, item_id, "context", "decision", "next", [good_ref])
    assert recorded["working_record"]["source_refs"] == [good_ref]


def test_verify_key_documents_tracks_readable_and_unreadable_state(tmp_path) -> None:
    merlin = store(tmp_path)
    saved = merlin.set_key_document(0, "add", document=key_document())["key_documents"][0]
    assert saved["unreadable_since"] is None and saved["last_error"] is None

    broken = merlin.verify_key_documents(1, [{"document_id": saved["document_id"], "status": "unreadable", "error": "404 from Drive"}])
    entry = broken["key_documents"][0]
    assert isinstance(entry["unreadable_since"], str)
    assert entry["last_error"] == "404 from Drive"
    assert entry["last_verified_at"] == saved["last_verified_at"]
    first_unreadable = entry["unreadable_since"]

    still = merlin.verify_key_documents(2, [{"document_id": saved["document_id"], "status": "unreadable"}])
    assert still["key_documents"][0]["unreadable_since"] == first_unreadable
    assert still["key_documents"][0]["last_error"] == "Merlin could not read this document."

    fixed = merlin.verify_key_documents(3, [{"document_id": saved["document_id"], "status": "readable", "title": "Merlin product spec (v3)"}])
    entry = fixed["key_documents"][0]
    assert entry["unreadable_since"] is None and entry["last_error"] is None
    assert entry["title"] == "Merlin product spec (v3)"
    assert entry["last_verified_at"] >= saved["last_verified_at"]


@pytest.mark.parametrize(
    "results, code",
    [
        ([], "invalid_key_document"),
        ([{"document_id": "0000000000000000", "status": "readable"}], "unknown_key_document"),
        ([{"document_id": "x", "status": "maybe"}], "invalid_key_document"),
        ([{"document_id": "x", "status": "readable", "error": "e" * 201}], "invalid_key_document"),
        ([{"document_id": "x", "status": "readable"}, {"document_id": "x", "status": "readable"}], "invalid_key_document"),
    ],
)
def test_verify_key_documents_rejects_bad_results(tmp_path, results, code) -> None:
    merlin = store(tmp_path)
    merlin.set_key_document(0, "add", document=key_document())
    with pytest.raises(MerlinError) as error:
        merlin.verify_key_documents(1, results)
    assert error.value.code == code


def test_early_version_two_entries_without_staleness_fields_upgrade_on_read(tmp_path) -> None:
    merlin = store(tmp_path)
    saved = merlin.set_key_document(0, "add", document=key_document())["key_documents"][0]
    with sqlite3.connect(merlin.database_path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM merlin_state WHERE singleton = 1").fetchone()[0])
        for entry in payload["key_documents"]:
            del entry["unreadable_since"]
            del entry["last_error"]
        connection.execute("UPDATE merlin_state SET payload = ? WHERE singleton = 1", (json.dumps(payload),))

    entry = merlin.read(now=NOW)["key_documents"][0]
    assert entry["document_id"] == saved["document_id"]
    assert entry["unreadable_since"] is None and entry["last_error"] is None


def test_a_snoozed_then_completed_subject_is_evicted_with_completed_items(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("merlin_server.store.MAX_SUBJECTS", 2)
    merlin = store(tmp_path)
    start = datetime.now(timezone.utc) - timedelta(hours=4)
    first = merlin.commit_refresh(
        0,
        "success",
        start,
        complete_coverage(),
        items=[candidate(subject="linear:issue:old-done"), candidate(subject="linear:issue:snoozed-then-done")],
    )
    old_done, snoozed_then_done = (item["item_id"] for item in first["visible_items"])
    set_store_clock(monkeypatch, start + timedelta(minutes=1))
    merlin.set_item_state(1, old_done, "done")
    merlin.set_item_state(2, snoozed_then_done, "later", later_until=start + timedelta(hours=1))
    set_store_clock(monkeypatch, start + timedelta(hours=2))
    merlin.set_item_state(3, snoozed_then_done, "done")
    set_store_clock(monkeypatch, start + timedelta(hours=3))

    merlin.commit_refresh(
        4, "success", start + timedelta(hours=3), complete_coverage(), items=[candidate(subject="linear:issue:new")]
    )

    assert merlin.read_preparation("linear:issue:old-done")["has_prior_disposition"] is False
    assert merlin.read_preparation("linear:issue:snoozed-then-done")["has_prior_disposition"] is True


def store_with_version_four_payload(tmp_path) -> tuple[MerlinStore, str]:
    merlin = store(tmp_path)
    user_config = {key: value for key, value in empty_state()["user_config"].items() if key != "refresh_sources"}
    payload = json.dumps({**empty_state(), "schema_version": 4, "user_config": user_config})
    with sqlite3.connect(merlin.database_path) as connection:
        connection.execute("UPDATE merlin_state SET payload = ?", (payload,))
    return merlin, payload


def stored_payload(merlin: MerlinStore) -> str:
    with sqlite3.connect(merlin.database_path) as connection:
        return connection.execute("SELECT payload FROM merlin_state").fetchone()[0]


def test_first_write_over_an_older_payload_saves_a_snapshot_the_state_cli_restores(tmp_path) -> None:
    merlin, version_four_payload = store_with_version_four_payload(tmp_path)
    backups = default_backup_directory(merlin.database_path)

    merlin.set_user_config(0, primary_work_system="none")

    assert json.loads(stored_payload(merlin))["schema_version"] == 5
    snapshots = sorted(backups.glob("*.sqlite3"))
    assert len(snapshots) == 1
    metadata = json.loads(Path(f"{snapshots[0]}.json").read_text())
    assert (metadata["reason"], metadata["payload_schema"]) == ("schema_migration", 4)

    restored = subprocess.run(
        [
            sys.executable, "-m", "merlin_server.state_cli",
            "--database", str(merlin.database_path), "--backup-directory", str(backups),
            "restore", "--snapshot", str(snapshots[0]), "--replace",
        ],
        cwd=Path(__file__).parents[1],
        text=True,
        capture_output=True,
        check=False,
    )

    assert restored.returncode == 0, restored.stderr
    assert stored_payload(merlin) == version_four_payload


def test_later_writes_save_no_further_snapshot(tmp_path) -> None:
    merlin, _ = store_with_version_four_payload(tmp_path)
    backups = default_backup_directory(merlin.database_path)

    merlin.set_user_config(0, primary_work_system="none")
    merlin.set_user_config(1, primary_work_system="linear")

    assert len(list(backups.glob("*.sqlite3"))) == 1


def test_a_state_at_the_current_payload_schema_saves_no_snapshot_on_write(tmp_path) -> None:
    merlin = store(tmp_path)

    merlin.set_user_config(0, primary_work_system="none")

    assert not list(default_backup_directory(merlin.database_path).glob("*.sqlite3"))


def test_a_rejected_write_over_an_older_payload_saves_no_snapshot(tmp_path) -> None:
    merlin, version_four_payload = store_with_version_four_payload(tmp_path)

    with pytest.raises(MerlinError):
        merlin.set_user_config(7, primary_work_system="none")

    assert not list(default_backup_directory(merlin.database_path).glob("*.sqlite3"))
    assert stored_payload(merlin) == version_four_payload


def test_an_older_payload_is_not_upgraded_when_its_snapshot_cannot_be_saved(
    tmp_path, tmp_path_factory, monkeypatch
) -> None:
    merlin, version_four_payload = store_with_version_four_payload(tmp_path)
    blocked = tmp_path_factory.mktemp("elsewhere") / "not-a-directory"
    blocked.write_text("")
    monkeypatch.setenv("MERLIN_BACKUP_DIR", str(blocked / "backups"))

    with pytest.raises(StorageError) as error:
        merlin.set_user_config(0, primary_work_system="none")

    assert error.value.code == "backup_directory_unavailable"
    assert stored_payload(merlin) == version_four_payload

