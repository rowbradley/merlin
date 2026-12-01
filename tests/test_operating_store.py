from copy import deepcopy
from hashlib import sha256
import json
import sqlite3
from threading import Event, Thread, current_thread

import pytest

from merlin_server.operating_store import (
    OperatingError, OperatingStore, compact_operating_projection, current_native_reconciliations,
    default_operating_database_path,
)
from merlin_server.store import MerlinStore
from scripts.validate_compact_operating_state import validate_compact_operating_state


SOURCE = {
    "kind": "direct_file",
    "locator": "/absolute/path/transcript.txt",
    "occurred_at": "2026-08-06T12:00:00-06:00",
    "sharing_scope": "private",
}

MANDATE = {
    "key": "onboarding-flow-aug-10-demo",
    "outcome": "Prepare the August 10 Onboarding Flow product-team demo packet.",
    "scope": "August 6 transcript and current Onboarding Flow project evidence only.",
    "authority": "Read approved sources; prepare shared writes; do not create Jira work.",
    "completion": "Verified packet plus read-back of approved Linear and GitHub reconciliation.",
    "stop_conditions": "Conflict, stale authority, failed verification, or scope expansion.",
}

CANDIDATE = {
    "kind": "commitment",
    "title": "Prepare August 10 Onboarding Flow product-team demo",
    "summary": "Sam asked Alex to present Onboarding Flow on August 10 and Alex accepted.",
    "owner": "owner@example.com",
    "due_date": "2026-08-10",
    "project_scope": "example-app",
    "evidence_locator": "transcript.txt:1739-1763",
}

DESTINATION = {
    "system": "linear",
    "operation": "create_project_and_issue",
    "target": "Example (ENG)",
    "payload": {
        "project_name": "Onboarding Flow",
        "issue_title": "Prepare August 10 Onboarding Flow product-team demo",
        "description_label": "Improvement",
        "description": (
            "Prepare the evidence-backed product-team demo described in the approved handoff.\n\n"
            "Deliverable: `runs/qa/product-team-onboarding-flow-demo-2026-08-10.md`"
        ),
        "assignee": "owner@example.com",
        "priority": "high",
        "due_date": "2026-08-10",
        "artifact": "runs/qa/product-team-onboarding-flow-demo-2026-08-10.md",
    },
    "consequence": "Creates the first shared Onboarding Flow product project and time-bound issue in Linear.",
}


def workspace_import_arguments():
    return {
        "sources": [
            {
                "system": "jira",
                "locator": "https://example.atlassian.net/jira/software/projects/EP/boards/369",
                "version": "10-issues:2026-08-06T01:56:25.778+0800",
                "observed_at": "2026-08-07T01:40:00Z",
            },
            {
                "system": "google_drive",
                "locator": "https://docs.google.com/document/d/doc-1/edit?tab=t.0#heading=h.theme",
                "version": "docs-revision-1",
                "observed_at": "2026-08-07T01:40:00Z",
            },
        ],
        "destination_snapshot": {
            "observed_at": "2026-08-07T01:41:00Z",
            "team": {"id": "team-1", "key": "ENG", "name": "Example"},
            "labels": [
                {"id": "label-design", "name": "Design"},
                {"id": "label-experiment", "name": "Experiment"},
            ],
            "projects": [
                {
                    "id": "project-123",
                    "name": "Onboarding Flow",
                    "url": "https://linear.app/example-team/project/project-123",
                    "team_id": "team-1",
                }
            ],
            "issues": [],
        },
        "proposal": {
            "title": "Import the Engagement Pod product workspace",
            "summary": "Create a curated Linear product workspace from Jira work and durable document themes.",
            "consequence": "Reuses one Linear project, creates one project, and prepares two issue creates.",
            "operating_principles": ["Ship smaller slices with tighter evidence loops."],
            "exclusions": ["Exclude personal, health, travel, and PTO context."],
            "projects": [
                {
                    "name": "Onboarding Flow",
                    "summary": "Personalized learning-path product work.",
                    "description": "Coordinate Onboarding Flow product decisions and design work.",
                    "action": "reuse",
                    "existing_project_id": "project-123",
                    "issues": [
                        {
                            "source_key": "EP-7",
                            "source_url": "https://example.atlassian.net/browse/EP-7",
                            "title": "Onboarding flow design",
                            "description_label": "Design",
                            "description": (
                                "Product-planning record curated from Jira.\n\n"
                                "Source: [EP-7](https://example.atlassian.net/browse/EP-7)\n\n"
                                "Jira remains the historical source."
                            ),
                            "source_status": "In Progress",
                            "target_status": "In Progress",
                            "priority": 0,
                            "assignee": None,
                            "due_date": None,
                            "decision_note": None,
                            "action": "create",
                        }
                    ],
                },
                {
                    "name": "AI Learning Experiences",
                    "summary": "Small, measured experiments with new learning formats.",
                    "description": "Coordinate AI Arcade and adjacent format experiments.",
                    "action": "create",
                    "existing_project_id": None,
                    "issues": [
                        {
                            "source_key": "EP-12",
                            "source_url": "https://example.atlassian.net/browse/EP-12",
                            "title": "Checklist Widget",
                            "description_label": "Experiment",
                            "description": (
                                "Product-planning record curated from Jira.\n\n"
                                "Source: [EP-12](https://example.atlassian.net/browse/EP-12)\n\n"
                                "Jira remains the historical source."
                            ),
                            "source_status": "In Progress",
                            "target_status": "In Progress",
                            "priority": 0,
                            "assignee": None,
                            "due_date": None,
                            "decision_note": None,
                            "action": "create",
                        }
                    ],
                },
            ],
        },
    }


def workspace_import_read_back():
    args = workspace_import_arguments()
    proposals = {
        issue["title"]: issue
        for project in args["proposal"]["projects"]
        for issue in project["issues"]
    }
    return {
        "observed_at": "2026-08-07T01:50:00Z",
        "projects": [
            {
                "id": "project-123",
                "name": "Onboarding Flow",
                "url": "https://linear.app/example-team/project/project-123",
                "team_id": "team-1",
            },
            {
                "id": "project-456",
                "name": "AI Learning Experiences",
                "url": "https://linear.app/example-team/project/project-456",
                "team_id": "team-1",
            },
        ],
        "issues": [
            {
                "id": "issue-7",
                "identifier": "ENG-7",
                "title": "Onboarding flow design",
                "description": proposals["Onboarding flow design"]["description"].replace(
                    "](https://example.atlassian.net/browse/EP-7)",
                    "](<https://example.atlassian.net/browse/EP-7>)",
                ),
                "url": "https://linear.app/example-team/issue/ENG-7/onboarding-flow-design",
                "project_id": "project-123",
                "team_id": "team-1",
                "status": "In Progress",
                "priority": 0,
                "assignee": None,
                "due_date": None,
                "labels": ["Design"],
            },
            {
                "id": "issue-8",
                "identifier": "ENG-8",
                "title": "Checklist Widget",
                "description": proposals["Checklist Widget"]["description"].replace(
                    "](https://example.atlassian.net/browse/EP-12)",
                    "](<https://example.atlassian.net/browse/EP-12>)",
                ),
                "url": "https://linear.app/example-team/issue/ENG-8/checklist-widget",
                "project_id": "project-456",
                "team_id": "team-1",
                "status": "In Progress",
                "priority": 0,
                "assignee": None,
                "due_date": None,
                "labels": ["Experiment"],
            },
        ],
        "error": None,
    }


def native_reconciliation_arguments():
    human_description = "Human-authored project context."
    managed_description = (
        f"{human_description}\n\n"
        "<!-- merlin:brief:start -->\n"
        "Outcome: Ship the Onboarding Flow alpha.\n"
        "Now: Reconcile product and delivery truth.\n"
        "Holds: Preserve human-owned context.\n"
        "Success: Linear and GitHub agree.\n"
        "Sources: Sam meeting; current Linear and GitHub state.\n"
        "<!-- merlin:brief:end -->"
    )
    return {
        "source_versions": [
            {
                "system": "codex_thread",
                "locator": "codex://thread/00000000-0000-7000-8000-000000000001",
                "version": "latest-turn:42",
                "observed_at": "2026-08-07T15:00:00Z",
            },
            {
                "system": "linear",
                "locator": "https://linear.app/example-team/project/onboarding-flow",
                "version": "project-updated:2026-08-07T14:59:00Z",
                "observed_at": "2026-08-07T15:00:00Z",
            },
            {
                "system": "github",
                "locator": "https://github.com/example-org/example-app",
                "version": "project-items:55",
                "observed_at": "2026-08-07T15:00:00Z",
            },
        ],
        "coverage": [
            {
                "source": "meeting_transcripts",
                "status": "partial",
                "connector_state": "available",
                "permission_state": "sufficient",
                "authority_state": "authorized",
                "query_boundary": "2026-07-31T00:00:00Z/2026-08-07T15:00:00Z",
                "found_count": 4,
                "read_count": 1,
                "substitution": "Used the user-supplied Sam transcript for the current meeting.",
                "error": None,
            },
            {
                "source": "linear",
                "status": "complete",
                "connector_state": "available",
                "permission_state": "sufficient",
                "authority_state": "authorized",
                "query_boundary": "Onboarding Flow project and its active issues",
                "found_count": 8,
                "read_count": 8,
                "substitution": None,
                "error": None,
            },
            {
                "source": "github",
                "status": "complete",
                "connector_state": "available",
                "permission_state": "sufficient",
                "authority_state": "authorized",
                "query_boundary": "Onboarding Flow repository and Example Platform Execution project",
                "found_count": 6,
                "read_count": 6,
                "substitution": None,
                "error": None,
            },
        ],
        "proposal": {
            "title": "Reconcile the Onboarding Flow operating loop",
            "summary": "Bring the shared product brief and delivery status in line with approved evidence.",
            "consequence": "Updates one Linear project brief, links one pull request, and sets one final GitHub Project status.",
        },
        "operations": [
            {
                "id": "linear-project-brief",
                "provider": "linear",
                "action": "update_project_brief",
                "target": {
                    "id": "linear-project-1",
                    "url": "https://linear.app/example-team/project/onboarding-flow",
                },
                "before": {"summary": "Old summary", "description": human_description},
                "after": {"summary": "Onboarding Flow alpha operating truth", "description": managed_description},
                "depends_on": [],
                "risk": "high",
                "consequence": "Changes the shared Linear project summary and Merlin-managed brief block.",
            },
            {
                "id": "github-link-pr",
                "provider": "github",
                "action": "link_pull_request_issue",
                "target": {
                    "id": "example-org/example-app#51",
                    "url": "https://github.com/example-org/example-app/pull/51",
                },
                "before": {
                    "repository": "example-org/example-app",
                    "pr_number": 51,
                    "issue_number": 54,
                    "linked": False,
                },
                "after": {
                    "repository": "example-org/example-app",
                    "pr_number": 51,
                    "issue_number": 54,
                    "linked": True,
                },
                "depends_on": ["linear-project-brief"],
                "risk": "routine",
                "consequence": "Links the implementation pull request to its exact Cope lane issue.",
            },
            {
                "id": "github-final-status",
                "provider": "github",
                "action": "set_project_item_status",
                "target": {
                    "id": "PVTI_lADOBF123",
                    "url": "https://github.com/users/user/projects/4",
                },
                "before": {
                    "project_id": "PVT_kwHOBF123",
                    "item_id": "PVTI_lADOBF123",
                    "status_option_id": "todo-option",
                    "status_name": "Todo",
                },
                "after": {
                    "project_id": "PVT_kwHOBF123",
                    "item_id": "PVTI_lADOBF123",
                    "status_option_id": "done-option",
                    "status_name": "Done",
                },
                "depends_on": ["github-link-pr"],
                "risk": "high",
                "consequence": "Sets the final approved GitHub Project status after relationship automation settles.",
            },
        ],
    }


def native_target_observations(arguments=None):
    args = arguments or native_reconciliation_arguments()
    return [
        {
            "operation_id": operation["id"],
            "observed_at": "2026-08-07T15:05:00Z",
            "target": deepcopy(operation["target"]),
            "values": deepcopy(operation["before"]),
        }
        for operation in args["operations"]
    ]


def native_operation_read_back(arguments, operation_id, *, observed_at="2026-08-07T15:10:00Z"):
    operation = next(entry for entry in arguments["operations"] if entry["id"] == operation_id)
    return {
        "observed_at": observed_at,
        "observed_target_id": operation["target"]["id"],
        "values": deepcopy(operation["after"]),
        "error": None,
    }


def checkout_reconciliation_arguments():
    arguments = native_reconciliation_arguments()
    arguments["proposal"] = {
        "title": "Check out ENG-38",
        "summary": "Mark the exact issue as actively being worked.",
        "consequence": "Other agents will skip ENG-38 until it is checked in.",
    }
    arguments["operations"] = [
        {
            "id": "linear-eng-38-checkout",
            "provider": "linear",
            "action": "update_issue",
            "target": {
                "id": "ENG-38",
                "url": "https://linear.app/example-team/issue/ENG-38/soft-checkout",
            },
            "before": {"labels": ["Improvement"]},
            "after": {"labels": ["Improvement", "Checked out"]},
            "depends_on": [],
            "risk": "routine",
            "consequence": "Adds the cooperative Checked out signal without changing issue status.",
        }
    ]
    return arguments


def test_default_operating_database_path_uses_the_merlin_state_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("MERLIN_STATE_DIR", str(tmp_path))

    assert default_operating_database_path() == tmp_path / "merlin.sqlite3"


def prepared_store(tmp_path):
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    return store, {
        "source": {**SOURCE, "locator": str(transcript)},
        "mandate": deepcopy(MANDATE),
        "candidate": deepcopy(CANDIDATE),
        "destination": deepcopy(DESTINATION),
    }


def empty_linear_snapshot():
    return {
        "observed_at": "2026-08-06T20:55:00Z",
        "team": {"id": "team-1", "key": "ENG", "name": "Example"},
        "labels": [{"id": "label-improvement", "name": "Improvement"}],
        "assignee": {
            "id": "user-1",
            "email": "owner@example.com",
            "name": "Alex Rivera",
        },
        "project_matches": [],
        "issue_matches": [],
    }


def verified_linear_result():
    return {
        "observed_at": "2026-08-06T21:00:00Z",
        "project": {
            "id": "project-123",
            "name": "Onboarding Flow",
            "url": "https://linear.app/example-team/project/project-123",
            "team_id": "team-1",
        },
        "issue": {
            "id": "issue-456",
            "identifier": "ENG-1",
            "title": "Prepare August 10 Onboarding Flow product-team demo",
            "description": DESTINATION["payload"]["description"],
            "url": "https://linear.app/example-team/issue/ENG-1",
            "project_id": "project-123",
            "team_id": "team-1",
            "assignee_id": "user-1",
            "priority": "high",
            "due_date": "2026-08-10",
            "labels": ["Improvement"],
        },
        "error": None,
    }


def provider_canonical_issue_markup(
    identifier: str,
    *,
    workspace: str = "example-team",
) -> str:
    return (
        '<issue id="38326d17-771e-4f8d-b787-ef4ef0c6ee48" '
        f'href="https://linear.app/{workspace}/issue/{identifier}/canonical-reference">'
        f"{identifier}</issue>"
    )


def expanded_provider_description(required_line: str) -> tuple[str, str]:
    expected = (
        "## Outcome\n\n"
        + ("Keep the approved human context readable. " * 38)
        + "\n\nReferences: ENG-20, ENG-20, ENG-20, ENG-20, and ENG-20.\n\n"
        + required_line
    )
    actual = expected.replace(
        "ENG-20",
        provider_canonical_issue_markup("ENG-20"),
    )
    assert len(expected) <= 2_000
    assert 2_048 < len(actual) <= 20_000
    return expected, actual


def test_context_promotion_rejects_an_unlabeled_issue(tmp_path):
    store, arguments = prepared_store(tmp_path)
    unlabeled_destination = deepcopy(arguments["destination"])
    unlabeled_destination["payload"].pop("description_label", None)

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(
            0,
            source=arguments["source"],
            mandate=arguments["mandate"],
            candidate=arguments["candidate"],
            destination=unlabeled_destination,
        )

    assert caught.value.code == "invalid_destination"


def test_context_promotion_accepts_a_description_label_from_the_fresh_team_inventory(tmp_path):
    store, arguments = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **arguments)
    snapshot = empty_linear_snapshot()
    snapshot["labels"] = [{"id": "label-improvement", "name": "Improvement"}]

    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], snapshot
    )

    assert approved["preview"]["status"] == "approved"
    assert approved["preview"]["application"]["destination_snapshot"]["labels"] == [
        {"id": "label-improvement", "name": "Improvement"}
    ]


def test_context_promotion_keeps_a_bad_description_label_read_back_unknown(tmp_path):
    store, arguments = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **arguments)
    snapshot = empty_linear_snapshot()
    snapshot["labels"] = [{"id": "label-improvement", "name": "Improvement"}]
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], snapshot
    )
    read_back = verified_linear_result()
    read_back["issue"]["labels"] = ["Bug"]

    reconciled = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], read_back
    )

    assert reconciled["preview"]["status"] == "unknown"
    assert reconciled["preview"]["application"]["read_backs"][-1]["mismatches"] == [
        "issue.labels"
    ]


def test_prepare_records_hashes_and_bounded_context_without_source_body(tmp_path):
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    store = OperatingStore(tmp_path / "merlin.sqlite3")

    result = store.prepare_context_promotion(
        0,
        source={**SOURCE, "locator": str(transcript)},
        mandate=MANDATE,
        candidate=CANDIDATE,
        destination=DESTINATION,
    )

    assert result["revision"] == 1
    assert result["source"]["content_hash"] == sha256(b"private transcript body").hexdigest()
    assert result["preview"]["status"] == "prepared"
    assert result["preview"]["destination"]["consequence"] == DESTINATION["consequence"]
    assert "private transcript body" not in (tmp_path / "merlin.sqlite3").read_bytes().decode("utf-8", errors="ignore")


def test_prepare_workspace_import_records_a_revisioned_preview(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")

    result = store.prepare_workspace_import(0, **workspace_import_arguments())

    assert result["revision"] == 1
    assert result["duplicate"] is False
    assert result["workspace_import"]["status"] == "prepared"
    assert [project["action"] for project in result["workspace_import"]["proposal"]["projects"]] == [
        "reuse",
        "create",
    ]
    assert len(result["workspace_import"]["proposal"]["projects"]) == 2
    assert sum(
        len(project["issues"])
        for project in result["workspace_import"]["proposal"]["projects"]
    ) == 2


def test_workspace_import_rejects_an_unlabeled_issue(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = workspace_import_arguments()
    arguments["proposal"]["projects"][0]["issues"][0].pop(
        "description_label", None
    )

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **arguments)

    assert caught.value.code == "invalid_workspace_proposal"


def test_workspace_import_accepts_description_labels_from_the_team_inventory(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = workspace_import_arguments()
    arguments["destination_snapshot"]["labels"] = [
        {"id": "label-design", "name": "Design"},
        {"id": "label-experiment", "name": "Experiment"},
    ]

    prepared = store.prepare_workspace_import(0, **arguments)

    assert prepared["workspace_import"]["destination_snapshot"]["labels"] == [
        {"id": "label-design", "name": "Design"},
        {"id": "label-experiment", "name": "Experiment"},
    ]


def test_prepare_native_reconciliation_is_idempotent_and_hashes_the_exact_manifest(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()

    prepared = store.prepare_native_reconciliation(0, **arguments)
    replayed = store.prepare_native_reconciliation(prepared["revision"], **arguments)

    native = prepared["native_reconciliation"]
    assert native["status"] == "prepared"
    assert native["manifest_hash"] == sha256(
        json.dumps(arguments["operations"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert native["high_consequence_diffs"] == [
        {
            "operation_id": "linear-project-brief",
            "provider": "linear",
            "action": "update_project_brief",
            "before": arguments["operations"][0]["before"],
            "after": arguments["operations"][0]["after"],
            "consequence": arguments["operations"][0]["consequence"],
        },
        {
            "operation_id": "github-final-status",
            "provider": "github",
            "action": "set_project_item_status",
            "before": arguments["operations"][2]["before"],
            "after": arguments["operations"][2]["after"],
            "consequence": arguments["operations"][2]["consequence"],
        },
    ]
    assert native["coverage"][0]["status"] == "partial"
    assert replayed["duplicate"] is True
    assert replayed["revision"] == prepared["revision"]
    assert b"Used the user-supplied Sam transcript" in (tmp_path / "merlin.sqlite3").read_bytes()
    assert b"private transcript body" not in (tmp_path / "merlin.sqlite3").read_bytes()


def test_compact_native_read_selects_summary_columns_without_manifest_or_read_back_bodies(
    tmp_path,
):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    prepared = store.prepare_native_reconciliation(0, **native_reconciliation_arguments())
    statements = []

    class TracedOperatingStore(OperatingStore):
        def _read_connection(self):
            connection = super()._read_connection()
            connection.set_trace_callback(statements.append)
            return connection

    compact = TracedOperatingStore(database).read_compact()
    native_selects = [
        statement.lower()
        for statement in statements
        if "from operating_native_reconciliations n" in statement.lower()
    ]

    assert native_selects
    assert all("n.manifest," not in statement for statement in native_selects)
    assert all("json_array_length(n.manifest)" not in statement for statement in native_selects)
    assert all("a.operations" not in statement for statement in native_selects)
    assert all(
        "from operating_native_reconciliation_operations" not in statement
        for statement in native_selects
    )
    assert compact["native_reconciliations"] == [
        {
            "id": prepared["native_reconciliation"]["id"],
            "title": "Reconcile the Onboarding Flow operating loop",
            "consequence": (
                "Updates one Linear project brief, links one pull request, and sets one final "
                "GitHub Project status."
            ),
            "status": "prepared",
            "created_at": prepared["native_reconciliation"]["created_at"],
            "updated_at": prepared["native_reconciliation"]["updated_at"],
        }
    ]


def test_native_reconciliation_checks_out_an_issue_and_verifies_label_read_back(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_sources = [
        {**source, "observed_at": "2026-08-07T15:05:00Z"}
        for source in arguments["source_versions"]
    ]
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_sources,
        native_target_observations(arguments),
    )

    applied = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-eng-38-checkout",
        native_operation_read_back(arguments, "linear-eng-38-checkout"),
    )

    assert applied["native_reconciliation"]["status"] == "applied"
    assert applied["native_reconciliation"]["application"]["operations"][0][
        "read_back"
    ]["values"]["labels"] == ["Checked out", "Improvement"]


def test_native_reconciliation_checks_an_issue_in_without_losing_its_description_label(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    operation = arguments["operations"][0]
    operation["id"] = "linear-eng-38-checkin"
    operation["before"], operation["after"] = operation["after"], operation["before"]
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_sources = [
        {**source, "observed_at": "2026-08-07T15:05:00Z"}
        for source in arguments["source_versions"]
    ]
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_sources,
        native_target_observations(arguments),
    )

    applied = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        operation["id"],
        native_operation_read_back(arguments, operation["id"]),
    )

    assert applied["native_reconciliation"]["status"] == "applied"
    assert applied["native_reconciliation"]["application"]["operations"][0][
        "read_back"
    ]["values"]["labels"] == ["Improvement"]


@pytest.mark.parametrize(
    ("target_id", "observed_description", "expected_outcome", "expected_mismatches"),
    [
        (
            "ENG-44",
            "Resume <issue id=\"4f6d1849-b81d-4a56-a074-27225181a0f2\" "
            "href=\"https://linear.app/example-team/issue/ENG-44/"
            "re-evaluate-obsolete-preview-settlement\">ENG-44</issue> only if recurrence earns it.",
            "applied",
            [],
        ),
        (
            "4f6d1849-b81d-4a56-a074-27225181a0f2",
            "Resume <issue id=\"4f6d1849-b81d-4a56-a074-27225181a0f2\" "
            "href=\"https://linear.app/example-team/issue/ENG-44/"
            "re-evaluate-obsolete-preview-settlement\">ENG-44</issue> only if recurrence earns it.",
            "applied",
            [],
        ),
        (
            "ENG-44",
            "Resume <issue id=\"4f6d1849-b81d-4a56-a074-27225181a0f2\" "
            "href=\"https://linear.app/example-team/issue/ENG-45/"
            "permit-supervised-label-repair\">ENG-44</issue> only if recurrence earns it.",
            "unknown",
            ["values.description"],
        ),
        (
            "ENG-44",
            "Resume <issue id=\"4f6d1849-b81d-4a56-a074-27225181a0f2\" "
            "href=\"https://linear.app/other-workspace/issue/ENG-44/"
            "re-evaluate-obsolete-preview-settlement\">ENG-44</issue> only if recurrence earns it.",
            "unknown",
            ["values.description"],
        ),
        (
            "4f6d1849-b81d-4a56-a074-27225181a0f2",
            "Resume <issue id=\"00000000-0000-0000-0000-000000000000\" "
            "href=\"https://linear.app/example-team/issue/ENG-44/"
            "re-evaluate-obsolete-preview-settlement\">ENG-44</issue> only if recurrence earns it.",
            "unknown",
            ["values.description"],
        ),
    ],
)
def test_native_reconciliation_compares_linear_issue_link_markup_without_losing_identity(
    tmp_path, target_id, observed_description, expected_outcome, expected_mismatches
):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    arguments["proposal"] = {
        "title": "Hold ENG-44 unless recurrence earns it",
        "summary": "Keep the obsolete-preview implementation available without merging it.",
        "consequence": "Updates only the current decision recorded on ENG-44.",
    }
    arguments["operations"] = [
        {
            "id": "linear-eng-44-hold",
            "provider": "linear",
            "action": "update_issue",
            "target": {
                "id": target_id,
                "url": (
                    "https://linear.app/example-team/issue/ENG-44/"
                    "re-evaluate-obsolete-preview-settlement"
                ),
            },
            "before": {"description": "Merge ENG-44 after review."},
            "after": {"description": "Resume ENG-44 only if recurrence earns it."},
            "depends_on": [],
            "risk": "high",
            "consequence": "Records the current hold without changing lifecycle state.",
        }
    ]
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_sources = [
        {**source, "observed_at": "2026-08-07T15:05:00Z"}
        for source in arguments["source_versions"]
    ]
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_sources,
        native_target_observations(arguments),
    )
    read_back = native_operation_read_back(arguments, "linear-eng-44-hold")
    read_back["values"]["description"] = observed_description

    result = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-eng-44-hold",
        read_back,
    )

    operation = result["native_reconciliation"]["application"]["operations"][0]
    assert result["native_reconciliation"]["status"] == expected_outcome
    assert operation["outcome"] == expected_outcome
    assert operation["mismatches"] == expected_mismatches


def test_native_reconciliation_accepts_non_target_linear_issue_markup_in_same_workspace(
    tmp_path,
):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]
    operation.update(
        id="linear-eng-54-close",
        action="update_issue",
        target={
            "id": "ENG-54",
            "url": "https://linear.app/example-team/issue/ENG-54/close-obsolete-preview",
        },
        before={"description": "Keep ENG-54 open while ENG-21 is active."},
        after={"description": "Close ENG-54 and supersede ENG-21."},
    )
    arguments["operations"] = [operation]
    prepared = store.prepare_native_reconciliation(0, **arguments)
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        [
            {**source, "observed_at": "2026-08-07T15:05:00Z"}
            for source in arguments["source_versions"]
        ],
        native_target_observations(arguments),
    )
    read_back = native_operation_read_back(arguments, operation["id"])
    read_back["values"]["description"] = (
        "Close <issue id=\"54f6d184-b81d-4a56-a074-27225181a054\" "
        "href=\"https://linear.app/example-team/issue/ENG-54/close-obsolete-preview\">"
        "ENG-54</issue> and supersede "
        "<issue id=\"21f6d184-b81d-4a56-a074-27225181a021\" "
        "href=\"https://linear.app/example-team/issue/ENG-21/original-preview\">"
        "ENG-21</issue>."
    )

    result = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        operation["id"],
        read_back,
    )

    assert result["native_reconciliation"]["status"] == "applied", result[
        "native_reconciliation"
    ]["application"]["operations"]
    assert result["native_reconciliation"]["application"]["operations"][0][
        "mismatches"
    ] == []


def test_native_reconciliation_rejects_directory_as_direct_file_source(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    repository = tmp_path / "active-repository"
    repository.mkdir()
    arguments["source_versions"].append(
        {
            "system": "direct_file",
            "locator": str(repository),
            "version": "status-sha256:unrelated-worktree-drift",
            "observed_at": "2026-08-07T15:00:00Z",
        }
    )

    with pytest.raises(OperatingError) as caught:
        store.prepare_native_reconciliation(0, **arguments)

    assert caught.value.code == "invalid_native_sources"


def test_native_project_description_has_a_project_specific_capacity(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    human = "H" * 2_100
    arguments["operations"][0]["before"]["description"] = human
    after_description = (
        human
        + "\n\n<!-- merlin:brief:start -->\n"
        + "Outcome: Keep the current decision legible.\n"
        + "<!-- merlin:brief:end -->"
    )
    arguments["operations"][0]["after"]["description"] = after_description

    prepared = store.prepare_native_reconciliation(0, **arguments)

    assert (
        prepared["native_reconciliation"]["operations"][0]["after"]["description"]
        == after_description
    )


def test_native_reconciliation_approval_rebinds_versions_and_exact_before_values(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_versions = deepcopy(arguments["source_versions"])
    for source in fresh_versions:
        source["observed_at"] = "2026-08-07T15:05:00Z"

    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )

    assert approved["native_reconciliation"]["status"] == "approved"
    assert [result["outcome"] for result in approved["native_reconciliation"]["application"]["operations"]] == [
        "pending", "pending", "pending"
    ]

    changed_versions = deepcopy(fresh_versions)
    changed_versions[0]["version"] = "latest-turn:43"
    another = OperatingStore(tmp_path / "changed.sqlite3")
    prepared_changed = another.prepare_native_reconciliation(0, **arguments)
    with pytest.raises(OperatingError) as source_error:
        another.begin_native_reconciliation_apply(
            prepared_changed["revision"],
            prepared_changed["native_reconciliation"]["id"],
            prepared_changed["native_reconciliation"]["id"],
            prepared_changed["native_reconciliation"]["manifest_hash"],
            changed_versions,
            native_target_observations(arguments),
        )
    assert source_error.value.code == "source_changed"

    changed_observations = native_target_observations(arguments)
    changed_observations[0]["values"]["summary"] = "Someone edited this after preview."
    third = OperatingStore(tmp_path / "target-changed.sqlite3")
    prepared_third = third.prepare_native_reconciliation(0, **arguments)
    with pytest.raises(OperatingError) as target_error:
        third.begin_native_reconciliation_apply(
            prepared_third["revision"],
            prepared_third["native_reconciliation"]["id"],
            prepared_third["native_reconciliation"]["id"],
            prepared_third["native_reconciliation"]["manifest_hash"],
            fresh_versions,
            changed_observations,
        )
    assert target_error.value.code == "target_changed"

    stale = OperatingStore(tmp_path / "stale-sources.sqlite3")
    prepared_stale = stale.prepare_native_reconciliation(0, **arguments)
    with pytest.raises(OperatingError) as stale_source_error:
        stale.begin_native_reconciliation_apply(
            prepared_stale["revision"],
            prepared_stale["native_reconciliation"]["id"],
            prepared_stale["native_reconciliation"]["id"],
            prepared_stale["native_reconciliation"]["manifest_hash"],
            arguments["source_versions"],
            native_target_observations(arguments),
        )
    assert stale_source_error.value.code == "source_changed"


def test_identical_manifest_can_bind_fresh_recomputed_sources_without_new_decision(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    original_arguments = native_reconciliation_arguments()
    original = store.prepare_native_reconciliation(0, **original_arguments)

    refreshed_arguments = deepcopy(original_arguments)
    refreshed_arguments["source_versions"][0]["version"] = "latest-turn:43"
    refreshed_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:05:00Z"
    refreshed = store.prepare_native_reconciliation(
        original["revision"], **refreshed_arguments
    )

    assert refreshed["native_reconciliation"]["id"] != original["native_reconciliation"]["id"]
    assert (
        refreshed["native_reconciliation"]["manifest_hash"]
        == original["native_reconciliation"]["manifest_hash"]
    )

    fresh_sources = deepcopy(refreshed_arguments["source_versions"])
    for source in fresh_sources:
        source["observed_at"] = "2026-08-07T15:10:00Z"
    fresh_observations = native_target_observations(refreshed_arguments)
    for observation in fresh_observations:
        observation["observed_at"] = "2026-08-07T15:11:00Z"

    approved = store.begin_native_reconciliation_apply(
        refreshed["revision"],
        refreshed["native_reconciliation"]["id"],
        original["native_reconciliation"]["id"],
        original["native_reconciliation"]["manifest_hash"],
        fresh_sources,
        fresh_observations,
    )

    assert approved["native_reconciliation"]["status"] == "approved"
    assert (
        approved["native_reconciliation"]["application"][
            "approved_native_reconciliation_id"
        ]
        == original["native_reconciliation"]["id"]
    )


def test_changed_manifest_cannot_inherit_an_earlier_approval(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    original_arguments = native_reconciliation_arguments()
    original = store.prepare_native_reconciliation(0, **original_arguments)

    changed_arguments = deepcopy(original_arguments)
    changed_arguments["source_versions"][0]["version"] = "latest-turn:43"
    changed_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:05:00Z"
    changed_arguments["operations"][0]["after"]["summary"] = "A different shared outcome"
    changed = store.prepare_native_reconciliation(original["revision"], **changed_arguments)

    with pytest.raises(OperatingError) as caught:
        store.begin_native_reconciliation_apply(
            changed["revision"],
            changed["native_reconciliation"]["id"],
            original["native_reconciliation"]["id"],
            original["native_reconciliation"]["manifest_hash"],
            [
                dict(source, observed_at="2026-08-07T15:10:00Z")
                for source in changed_arguments["source_versions"]
            ],
            native_target_observations(changed_arguments),
        )

    assert caught.value.code == "manifest_changed"


def test_degraded_coverage_cannot_inherit_an_earlier_approval(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    original_arguments = native_reconciliation_arguments()
    original = store.prepare_native_reconciliation(0, **original_arguments)

    refreshed_arguments = deepcopy(original_arguments)
    refreshed_arguments["source_versions"][1]["version"] = "project-updated:later"
    refreshed_arguments["source_versions"][1]["observed_at"] = "2026-08-07T15:05:00Z"
    refreshed_arguments["coverage"][1].update(
        status="partial",
        read_count=7,
        error="One relevant Linear issue could not be read.",
    )
    refreshed = store.prepare_native_reconciliation(
        original["revision"], **refreshed_arguments
    )

    with pytest.raises(OperatingError) as caught:
        store.begin_native_reconciliation_apply(
            refreshed["revision"],
            refreshed["native_reconciliation"]["id"],
            original["native_reconciliation"]["id"],
            original["native_reconciliation"]["manifest_hash"],
            [
                dict(source, observed_at="2026-08-07T15:10:00Z")
                for source in refreshed_arguments["source_versions"]
            ],
            native_target_observations(refreshed_arguments),
        )

    assert caught.value.code == "coverage_degraded"


def test_native_reconciliation_persists_each_operation_and_blocks_dependents(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_versions = deepcopy(arguments["source_versions"])
    for source in fresh_versions:
        source["observed_at"] = "2026-08-07T15:05:00Z"
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )

    with pytest.raises(OperatingError) as blocked:
        store.record_native_reconciliation_operation(
            approved["revision"],
            prepared["native_reconciliation"]["id"],
            "github-link-pr",
            native_operation_read_back(arguments, "github-link-pr"),
        )
    assert blocked.value.code == "dependency_not_applied"

    with pytest.raises(OperatingError) as stale_read_back:
        store.record_native_reconciliation_operation(
            approved["revision"],
            prepared["native_reconciliation"]["id"],
            "linear-project-brief",
            native_operation_read_back(
                arguments, "linear-project-brief", observed_at="2026-08-07T14:00:00Z"
            ),
        )
    assert stale_read_back.value.code == "stale_read_back"

    first = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-project-brief",
        native_operation_read_back(arguments, "linear-project-brief"),
    )
    assert first["native_reconciliation"]["application"]["operations"][0]["outcome"] == "applied"
    assert first["native_reconciliation"]["application"]["operations"][0]["observed_target_id"] == "linear-project-1"

    mismatch = native_operation_read_back(
        arguments, "github-link-pr", observed_at="2026-08-07T15:11:00Z"
    )
    mismatch["values"]["linked"] = False
    unknown = store.record_native_reconciliation_operation(
        first["revision"],
        prepared["native_reconciliation"]["id"],
        "github-link-pr",
        mismatch,
    )
    outcomes = [result["outcome"] for result in unknown["native_reconciliation"]["application"]["operations"]]
    assert outcomes == ["applied", "unknown", "skipped"]
    assert unknown["native_reconciliation"]["status"] == "unknown"

    reopened = OperatingStore(tmp_path / "merlin.sqlite3").read(
        native_reconciliation_id=prepared["native_reconciliation"]["id"]
    )["native_reconciliations"][0]
    assert [result["outcome"] for result in reopened["application"]["operations"]] == outcomes

    recovered = store.record_native_reconciliation_operation(
        unknown["revision"],
        prepared["native_reconciliation"]["id"],
        "github-link-pr",
        native_operation_read_back(arguments, "github-link-pr", observed_at="2026-08-07T15:12:00Z"),
    )
    assert [result["outcome"] for result in recovered["native_reconciliation"]["application"]["operations"]] == [
        "applied", "applied", "pending"
    ]
    recovered_middle = recovered["native_reconciliation"]["application"]["operations"][1]
    assert [receipt["values"]["linked"] for receipt in recovered_middle["read_backs"]] == [
        False, True
    ]

    replayed = store.record_native_reconciliation_operation(
        recovered["revision"],
        prepared["native_reconciliation"]["id"],
        "github-link-pr",
        native_operation_read_back(arguments, "github-link-pr", observed_at="2026-08-07T15:12:00Z"),
    )
    assert replayed["duplicate"] is True
    assert replayed["revision"] == recovered["revision"]

    applied = store.record_native_reconciliation_operation(
        recovered["revision"],
        prepared["native_reconciliation"]["id"],
        "github-final-status",
        native_operation_read_back(arguments, "github-final-status", observed_at="2026-08-07T15:13:00Z"),
    )
    assert applied["native_reconciliation"]["status"] == "applied"


def test_native_project_brief_read_back_requires_exact_human_text(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_versions = [
        dict(source, observed_at="2026-08-07T15:05:00Z")
        for source in arguments["source_versions"]
    ]
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )
    read_back = native_operation_read_back(arguments, "linear-project-brief")
    read_back["values"]["description"] = read_back["values"]["description"].replace(
        "Human-authored project context.\n",
        "Human-authored project context. \n",
        1,
    )

    result = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-project-brief",
        read_back,
    )

    operation = result["native_reconciliation"]["application"]["operations"][0]
    assert operation["outcome"] == "unknown"
    assert operation["mismatches"] == ["values.description"]


def test_native_project_brief_normalizes_linear_markup_only_in_the_managed_block(
    tmp_path,
):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    arguments["operations"][0]["after"]["description"] = arguments["operations"][
        0
    ]["after"]["description"].replace(
        "Now: Reconcile product and delivery truth.",
        "Now: ENG-82 records the approved ownership contract.",
    )
    prepared = store.prepare_native_reconciliation(0, **arguments)
    approved = _approve(store, arguments, prepared)
    read_back = native_operation_read_back(arguments, "linear-project-brief")
    read_back["values"]["description"] = read_back["values"]["description"].replace(
        "ENG-82",
        '<issue id="d04a7081-2201-4909-ae83-96b87fc4ed65" '
        'href="https://linear.app/example-team/issue/ENG-82/ownership-contract">'
        "ENG-82</issue>",
    )

    result = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-project-brief",
        read_back,
    )

    operation = result["native_reconciliation"]["application"]["operations"][0]
    assert operation["outcome"] == "applied"
    assert operation["mismatches"] == []


@pytest.mark.parametrize(
    "change",
    ["formatting", "wording", "link", "human_prefix", "human_suffix", "boundary", "target", "error"],
)
def test_native_project_brief_start_spacing_preserves_reconciliation_guards(tmp_path, change):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]
    prefix = "Human-authored project context.\n\n"
    suffix = "\n\nHuman-authored footer."
    start = "<!-- merlin:brief:start -->\n"
    end = "<!-- merlin:brief:end -->"
    operation["before"]["description"] = prefix + start + "Old status.\n" + end + suffix
    operation["after"]["description"] = (
        prefix + start + "## Current delivery status\n\n"
        "Now: Alpha verified. [Evidence](https://example.com/approved).\n" + end + suffix
    )
    prepared = store.prepare_native_reconciliation(0, **arguments)
    approved = _approve(store, arguments, prepared)
    native_id = prepared["native_reconciliation"]["id"]
    read_back = native_operation_read_back(arguments, "linear-project-brief")
    # Linear's observed serialization adds a blank line after the opening marker.
    description = read_back["values"]["description"].replace(start, start + "\n", 1)
    if change == "wording":
        description = description.replace("Alpha verified", "Beta verified")
    elif change == "link":
        description = description.replace("example.com/approved", "example.com/unapproved")
    elif change == "human_prefix":
        description = description.replace(prefix, prefix + "\n")
    elif change == "human_suffix":
        description += "\n"
    elif change == "boundary":
        description = description.replace(end, "<!-- merlin:brief:stop -->")
    elif change == "target":
        read_back["observed_target_id"] = "another-project"
    elif change == "error":
        read_back["error"] = "Provider read timed out."
    read_back["values"]["description"] = description

    result = store.record_native_reconciliation_operation(
        approved["revision"], native_id, "linear-project-brief", read_back
    )
    receipt = result["native_reconciliation"]["application"]["operations"][0]
    if change != "formatting":
        assert receipt["outcome"] == "unknown"
        with pytest.raises(OperatingError) as blocked:
            store.record_native_reconciliation_operation(
                result["revision"], native_id, "github-link-pr",
                native_operation_read_back(arguments, "github-link-pr"),
            )
        assert blocked.value.code == "dependency_not_applied"
        return

    assert receipt["outcome"] == "applied"
    assert receipt["mismatches"] == []
    for minute, dependent in enumerate(("github-link-pr", "github-final-status"), start=11):
        result = store.record_native_reconciliation_operation(
            result["revision"], native_id, dependent,
            native_operation_read_back(
                arguments, dependent, observed_at=f"2026-08-07T15:{minute}:00Z"
            ),
        )
    assert result["native_reconciliation"]["status"] == "applied"
    reopened = OperatingStore(tmp_path / "merlin.sqlite3").read(
        native_reconciliation_id=native_id
    )["native_reconciliations"][0]
    assert reopened["status"] == "applied"


def test_native_approval_reference_migrates_from_the_previous_schema(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    arguments = native_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_versions = [
        dict(source, observed_at="2026-08-07T15:05:00Z")
        for source in arguments["source_versions"]
    ]
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )

    with sqlite3.connect(database) as connection:
        connection.execute(
            "ALTER TABLE operating_native_reconciliation_applications "
            "DROP COLUMN approved_native_reconciliation_id"
        )
        connection.execute("PRAGMA user_version = 0")

    legacy_read = store.read(
        native_reconciliation_id=prepared["native_reconciliation"]["id"]
    )
    legacy_native = legacy_read["native_reconciliations"][0]
    assert legacy_native["status"] == "approved"
    assert (
        legacy_native["application"]["approved_native_reconciliation_id"]
        == prepared["native_reconciliation"]["id"]
    )

    replayed = store.begin_native_reconciliation_apply(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )

    assert (
        replayed["native_reconciliation"]["application"][
            "approved_native_reconciliation_id"
        ]
        == prepared["native_reconciliation"]["id"]
    )
    assert replayed["duplicate"] is True


def test_native_reconciliation_rejects_unmanaged_project_description_replacement(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    arguments["operations"][0]["after"]["description"] = (
        "Replacement that drops the human-authored context.\n\n"
        "<!-- merlin:brief:start -->\nOutcome: Ship.\n<!-- merlin:brief:end -->"
    )

    with pytest.raises(OperatingError) as caught:
        store.prepare_native_reconciliation(0, **arguments)

    assert caught.value.code == "invalid_native_operation"


def test_native_reconciliation_preserves_exact_human_description_whitespace(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    arguments["operations"][0]["before"]["description"] = "Human-authored context. "
    arguments["operations"][0]["after"]["description"] = (
        "Human-authored context.\n\n"
        "<!-- merlin:brief:start -->\nOutcome: Ship.\n<!-- merlin:brief:end -->"
    )

    with pytest.raises(OperatingError) as caught:
        store.prepare_native_reconciliation(0, **arguments)

    assert caught.value.code == "invalid_native_operation"


def test_native_reconciliation_rejects_relationship_work_after_final_github_status(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    arguments["operations"].append(
        {
            "id": "github-late-link",
            "provider": "github",
            "action": "link_pull_request_issue",
            "target": {
                "id": "example-org/example-app#45",
                "url": "https://github.com/example-org/example-app/pull/45",
            },
            "before": {
                "repository": "example-org/example-app",
                "pr_number": 45,
                "issue_number": 55,
                "linked": False,
            },
            "after": {
                "repository": "example-org/example-app",
                "pr_number": 45,
                "issue_number": 55,
                "linked": True,
            },
            "depends_on": ["github-final-status"],
            "risk": "routine",
            "consequence": "This relationship is incorrectly ordered after final status.",
        }
    )

    with pytest.raises(OperatingError) as caught:
        store.prepare_native_reconciliation(0, **arguments)

    assert caught.value.code == "invalid_native_operation"


def test_native_reconciliation_accepts_a_status_only_github_project_change(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    status_operation = deepcopy(arguments["operations"][2])
    status_operation["depends_on"] = []
    arguments["operations"] = [status_operation]

    prepared = store.prepare_native_reconciliation(0, **arguments)

    assert prepared["native_reconciliation"]["operations"] == [status_operation]


def test_native_reconciliation_verifies_an_exact_linear_duplicate_transition(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    arguments["source_versions"] = [arguments["source_versions"][1]]
    arguments["coverage"] = [arguments["coverage"][1]]
    arguments["operations"] = [
        {
            "id": "linear-exact-duplicate",
            "provider": "linear",
            "action": "mark_issue_duplicate",
            "target": {
                "id": "linear-issue-1",
                "url": "https://linear.app/example-team/issue/ENG-19/example",
            },
            "before": {"duplicate_of_id": None, "status": "In Progress"},
            "after": {"duplicate_of_id": "linear-issue-2", "status": "Duplicate"},
            "depends_on": [],
            "risk": "high",
            "consequence": "Marks one exact existing Linear issue as a duplicate.",
        }
    ]

    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_sources = deepcopy(arguments["source_versions"])
    fresh_sources[0]["observed_at"] = "2026-08-07T15:05:00Z"
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_sources,
        native_target_observations(arguments),
    )
    applied = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-exact-duplicate",
        native_operation_read_back(arguments, "linear-exact-duplicate"),
    )

    assert applied["native_reconciliation"]["status"] == "applied"


def test_workspace_import_replay_is_a_revision_stable_no_op(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    first = store.prepare_workspace_import(0, **args)

    replayed = store.prepare_workspace_import(first["revision"], **args)

    assert replayed["revision"] == first["revision"]
    assert replayed["workspace_import"]["id"] == first["workspace_import"]["id"]
    assert replayed["duplicate"] is True


def test_workspace_import_replay_ignores_fresh_observation_timestamps(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    first = store.prepare_workspace_import(0, **args)
    args["sources"][0]["observed_at"] = "2026-08-07T02:00:00Z"
    args["sources"][1]["observed_at"] = "2026-08-07T02:00:00Z"
    args["destination_snapshot"]["observed_at"] = "2026-08-07T02:01:00Z"

    replayed = store.prepare_workspace_import(0, **args)

    assert replayed["revision"] == first["revision"]
    assert replayed["workspace_import"]["id"] == first["workspace_import"]["id"]
    assert replayed["duplicate"] is True


def test_workspace_import_accepts_multiple_issues_from_one_declared_google_document(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    document_url = "https://docs.google.com/document/d/doc-1/edit"
    args["sources"] = [
        {
            "system": "google_drive",
            "locator": document_url,
            "version": "revision-1",
            "observed_at": "2026-08-07T01:00:00Z",
        }
    ]
    first_issue = args["proposal"]["projects"][0]["issues"][0]
    first_issue["source_key"] = "meeting:publish-pilot"
    first_issue["source_url"] = f"{document_url}?tab=t.0#heading=h.publish"
    second_issue = deepcopy(first_issue)
    second_issue["source_key"] = "meeting:portable-handoff"
    second_issue["source_url"] = f"{document_url}#heading=h.handoff"
    second_issue["title"] = "Create a portable execution-context handoff"
    args["proposal"]["projects"][0]["issues"].append(second_issue)
    third_issue = args["proposal"]["projects"][1]["issues"][0]
    third_issue["source_key"] = "meeting:figma-scout"
    third_issue["source_url"] = document_url

    prepared = store.prepare_workspace_import(0, **args)
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        args["destination_snapshot"],
    )

    assert prepared["workspace_import"]["issue_count"] == 3
    assert approved["workspace_import"]["status"] == "approved"


def test_workspace_import_rejects_issue_from_an_undeclared_google_document(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    args = workspace_import_arguments()
    args["sources"] = [
        {
            "system": "google_drive",
            "locator": "https://docs.google.com/document/d/doc-1/edit",
            "version": "revision-1",
            "observed_at": "2026-08-07T01:00:00Z",
        }
    ]
    for project in args["proposal"]["projects"]:
        for issue in project["issues"]:
            issue["source_url"] = "https://docs.google.com/document/d/doc-2/edit"

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "invalid_workspace_proposal"
    assert not database.exists()


def test_workspace_import_rejects_jira_issue_from_an_undeclared_tenant(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    args = workspace_import_arguments()
    args["proposal"]["projects"][0]["issues"][0]["source_url"] = (
        "https://another-team.atlassian.net/browse/EP-7"
    )

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "invalid_workspace_proposal"
    assert not database.exists()


def test_workspace_import_revalidates_declared_sources_before_approval(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    args = workspace_import_arguments()
    prepared = store.prepare_workspace_import(0, **args)
    undeclared_sources = deepcopy(args["sources"])
    undeclared_sources[0]["locator"] = (
        "https://another-team.atlassian.net/jira/software/projects/EP/boards/369"
    )
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE operating_workspace_imports SET sources = ? WHERE id = ?",
            (
                json.dumps(undeclared_sources, sort_keys=True, separators=(",", ":")),
                prepared["workspace_import"]["id"],
            ),
        )

    with pytest.raises(OperatingError) as caught:
        store.begin_workspace_import_apply(
            prepared["revision"],
            prepared["workspace_import"]["id"],
            args["destination_snapshot"],
        )

    assert caught.value.code == "invalid_workspace_proposal"


def test_workspace_import_summary_stays_compact_until_exact_preview_is_requested(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())

    summary = store.read()["workspace_imports"][0]
    exact = store.read(prepared["workspace_import"]["id"])["workspace_imports"][0]

    assert summary["project_count"] == 2
    assert summary["issue_count"] == 2
    assert "proposal" not in summary
    assert exact["proposal"] == prepared["workspace_import"]["proposal"]
    assert len(exact["sources"]) == 2


def test_workspace_import_snapshot_accepts_unprojected_linear_inventory(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    args["destination_snapshot"]["issues"] = [
        {
            "id": "issue-1",
            "identifier": "ENG-1",
            "title": "Get familiar with Linear",
            "url": "https://linear.app/example-team/issue/ENG-1/get-familiar-with-linear",
            "project_id": None,
            "team_id": "team-1",
            "source_key": None,
        }
    ]

    result = store.prepare_workspace_import(0, **args)

    assert result["workspace_import"]["destination_snapshot"]["issues"][0]["project_id"] is None


def test_workspace_import_rejects_source_bodies_before_creating_state(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    args = workspace_import_arguments()
    args["sources"][0]["body"] = "private Jira body"

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "invalid_workspace_sources"
    assert not database.exists()


def test_workspace_import_rejects_a_project_action_that_conflicts_with_linear_snapshot(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    args["proposal"]["projects"][0]["action"] = "create"

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "destination_changed"
    assert store.read()["revision"] == 0


def test_workspace_import_reuse_must_bind_the_exact_linear_project_id(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    args["proposal"]["projects"][0]["existing_project_id"] = "another-project"

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "destination_changed"
    assert store.read()["revision"] == 0


def test_workspace_import_rejects_an_issue_already_linked_to_the_source_key(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    args["destination_snapshot"]["issues"] = [
        {
            "id": "issue-7",
            "identifier": "ENG-7",
            "title": "A renamed issue",
            "url": "https://linear.app/example-team/issue/ENG-7/a-renamed-issue",
            "project_id": "project-123",
            "team_id": "team-1",
            "source_key": "EP-7",
        }
    ]

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "destination_changed"
    assert store.read()["revision"] == 0


def test_workspace_import_rejects_duplicate_issue_titles_within_one_project(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    args = workspace_import_arguments()
    duplicate = deepcopy(args["proposal"]["projects"][1]["issues"][0])
    duplicate["source_key"] = "EP-13"
    duplicate["source_url"] = "https://example.atlassian.net/browse/EP-13"
    args["proposal"]["projects"][1]["issues"].append(duplicate)

    with pytest.raises(OperatingError) as caught:
        store.prepare_workspace_import(0, **args)

    assert caught.value.code == "invalid_workspace_proposal"
    assert store.read()["revision"] == 0


def test_begin_workspace_import_apply_binds_a_fresh_safe_snapshot_and_is_idempotent(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    fresh_snapshot = deepcopy(workspace_import_arguments()["destination_snapshot"])
    fresh_snapshot["observed_at"] = "2026-08-07T01:45:00Z"
    fresh_snapshot["issues"].append(
        {
            "id": "issue-unrelated",
            "identifier": "ENG-6",
            "title": "Unrelated existing issue",
            "url": "https://linear.app/example-team/issue/ENG-6/unrelated-existing-issue",
            "project_id": None,
            "team_id": "team-1",
            "source_key": None,
        }
    )

    approved = store.begin_workspace_import_apply(
        prepared["revision"], prepared["workspace_import"]["id"], fresh_snapshot
    )
    replayed = store.begin_workspace_import_apply(
        approved["revision"], prepared["workspace_import"]["id"], fresh_snapshot
    )

    assert approved["revision"] == prepared["revision"] + 1
    assert approved["workspace_import"]["status"] == "approved"
    assert approved["workspace_import"]["application"]["destination_snapshot"]["issues"][0][
        "identifier"
    ] == "ENG-6"
    assert approved["duplicate"] is False
    assert replayed["revision"] == approved["revision"]
    assert replayed["duplicate"] is True


def test_begin_workspace_import_apply_rejects_a_new_matching_issue(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    changed_snapshot = deepcopy(workspace_import_arguments()["destination_snapshot"])
    changed_snapshot["observed_at"] = "2026-08-07T01:45:00Z"
    changed_snapshot["issues"] = [
        {
            "id": "issue-7",
            "identifier": "ENG-7",
            "title": "Onboarding flow design",
            "url": "https://linear.app/example-team/issue/ENG-7/onboarding-flow-design",
            "project_id": "project-123",
            "team_id": "team-1",
            "source_key": "EP-7",
        }
    ]

    with pytest.raises(OperatingError) as caught:
        store.begin_workspace_import_apply(
            prepared["revision"], prepared["workspace_import"]["id"], changed_snapshot
        )

    assert caught.value.code == "destination_changed"
    assert store.read()["workspace_imports"][0]["status"] == "prepared"


def test_begin_workspace_import_apply_revalidates_legacy_stored_proposals(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    legacy_proposal = deepcopy(prepared["workspace_import"]["proposal"])
    duplicate = deepcopy(legacy_proposal["projects"][1]["issues"][0])
    duplicate["source_key"] = "EP-13"
    duplicate["source_url"] = "https://example.atlassian.net/browse/EP-13"
    legacy_proposal["projects"][1]["issues"].append(duplicate)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute(
            "UPDATE operating_workspace_imports SET proposal = ? WHERE id = ?",
            (json.dumps(legacy_proposal), prepared["workspace_import"]["id"]),
        )

    with pytest.raises(OperatingError) as caught:
        store.begin_workspace_import_apply(
            prepared["revision"],
            prepared["workspace_import"]["id"],
            workspace_import_arguments()["destination_snapshot"],
        )

    assert caught.value.code == "invalid_workspace_proposal"
    assert store.read()["workspace_imports"][0]["status"] == "prepared"


def test_reconcile_workspace_import_verifies_the_complete_batch_and_is_idempotent(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )

    applied = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], workspace_import_read_back()
    )
    replayed = store.reconcile_workspace_import(
        applied["revision"], prepared["workspace_import"]["id"], workspace_import_read_back()
    )

    assert applied["revision"] == approved["revision"] + 1
    assert applied["workspace_import"]["status"] == "applied"
    assert applied["workspace_import"]["reconciliation"]["mismatches"] == []
    assert len(applied["workspace_import"]["reconciliation"]["issues"]) == 2
    assert replayed["revision"] == applied["revision"]
    assert replayed["duplicate"] is True


def test_workspace_import_accepts_expanded_provider_descriptions(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = workspace_import_arguments()
    issue = arguments["proposal"]["projects"][0]["issues"][0]
    expected, actual = expanded_provider_description(
        f"Source: [EP-7]({issue['source_url']})"
    )
    issue["description"] = expected
    prepared = store.prepare_workspace_import(0, **arguments)
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        arguments["destination_snapshot"],
    )
    read_back = workspace_import_read_back()
    read_back["issues"][0]["description"] = actual

    applied = store.reconcile_workspace_import(
        approved["revision"],
        prepared["workspace_import"]["id"],
        read_back,
    )

    assert applied["workspace_import"]["status"] == "applied"
    assert applied["workspace_import"]["reconciliation"]["mismatches"] == []


def test_workspace_import_rejects_provider_descriptions_above_native_limit(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = workspace_import_arguments()
    prepared = store.prepare_workspace_import(0, **arguments)
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        arguments["destination_snapshot"],
    )
    read_back = workspace_import_read_back()
    read_back["issues"][0]["description"] = "x" * 20_001

    with pytest.raises(OperatingError) as caught:
        store.reconcile_workspace_import(
            approved["revision"],
            prepared["workspace_import"]["id"],
            read_back,
        )

    assert caught.value.code == "invalid_workspace_read_back"


def test_reconcile_workspace_import_stays_visible_on_mismatch_then_recovers(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )
    mismatched = workspace_import_read_back()
    mismatched["issues"][1]["status"] = "Backlog"

    unknown = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], mismatched
    )
    verified = workspace_import_read_back()
    verified["observed_at"] = "2026-08-07T01:51:00Z"
    recovered = store.reconcile_workspace_import(
        unknown["revision"], prepared["workspace_import"]["id"], verified
    )

    assert unknown["workspace_import"]["status"] == "unknown"
    assert unknown["workspace_import"]["reconciliation"]["mismatches"] == [
        "issue:Checklist Widget.status"
    ]
    assert recovered["workspace_import"]["status"] == "applied"


def test_reconcile_workspace_import_keeps_a_bad_description_label_unknown(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )
    mismatched = workspace_import_read_back()
    mismatched["issues"][1]["labels"] = ["Bug"]

    unknown = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], mismatched
    )

    assert unknown["workspace_import"]["status"] == "unknown"
    assert unknown["workspace_import"]["reconciliation"]["mismatches"] == [
        "issue:Checklist Widget.labels"
    ]


def test_reconcile_workspace_import_rejects_an_older_read_back_after_newer_evidence(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )
    newer_unknown = workspace_import_read_back()
    newer_unknown["observed_at"] = "2026-08-07T02:00:00Z"
    newer_unknown["issues"][0]["status"] = "Todo"
    unknown = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], newer_unknown
    )
    older_match = workspace_import_read_back()
    older_match["observed_at"] = "2026-08-07T01:55:00Z"

    still_unknown = store.reconcile_workspace_import(
        unknown["revision"], prepared["workspace_import"]["id"], older_match
    )

    assert still_unknown["workspace_import"]["status"] == "unknown"
    assert still_unknown["workspace_import"]["reconciliation"]["mismatches"] == [
        "read_back.out_of_order"
    ]
    later_but_still_old = workspace_import_read_back()
    later_but_still_old["observed_at"] = "2026-08-07T01:56:00Z"

    still_out_of_order = store.reconcile_workspace_import(
        still_unknown["revision"],
        prepared["workspace_import"]["id"],
        later_but_still_old,
    )

    assert still_out_of_order["workspace_import"]["status"] == "unknown"
    assert still_out_of_order["workspace_import"]["reconciliation"]["mismatches"] == [
        "read_back.out_of_order"
    ]


def test_reconcile_workspace_import_retains_high_water_evidence_when_history_rolls_over(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )
    high_water = workspace_import_read_back()
    high_water["observed_at"] = "2026-08-07T03:00:00Z"
    high_water["issues"][0]["status"] = "Todo"
    current = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], high_water
    )
    for minute in range(1, 21):
        older = workspace_import_read_back()
        older["observed_at"] = f"2026-08-07T02:{minute:02d}:00Z"
        current = store.reconcile_workspace_import(
            current["revision"], prepared["workspace_import"]["id"], older
        )
        assert current["workspace_import"]["status"] == "unknown"

    still_older = workspace_import_read_back()
    still_older["observed_at"] = "2026-08-07T02:21:00Z"
    result = store.reconcile_workspace_import(
        current["revision"], prepared["workspace_import"]["id"], still_older
    )

    assert result["workspace_import"]["status"] == "unknown"
    assert result["workspace_import"]["reconciliation"]["mismatches"] == [
        "read_back.out_of_order"
    ]


def test_reconcile_workspace_import_rejects_changed_evidence_at_the_same_timestamp(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )
    first = workspace_import_read_back()
    first["observed_at"] = "2026-08-07T02:00:00Z"
    first["issues"][0]["status"] = "Todo"
    unknown = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], first
    )
    contradictory = workspace_import_read_back()
    contradictory["observed_at"] = "2026-08-07T02:00:00Z"

    still_unknown = store.reconcile_workspace_import(
        unknown["revision"], prepared["workspace_import"]["id"], contradictory
    )

    assert still_unknown["workspace_import"]["status"] == "unknown"
    assert still_unknown["workspace_import"]["reconciliation"]["mismatches"] == [
        "read_back.conflicting_time"
    ]
    replayed_contradiction = store.reconcile_workspace_import(
        still_unknown["revision"],
        prepared["workspace_import"]["id"],
        contradictory,
    )

    assert replayed_contradiction["workspace_import"]["status"] == "unknown"
    assert replayed_contradiction["workspace_import"]["reconciliation"]["mismatches"] == [
        "read_back.conflicting_time"
    ]
    current = replayed_contradiction
    for second in range(1, 21):
        older = workspace_import_read_back()
        older["observed_at"] = f"2026-08-07T01:41:{second:02d}Z"
        current = store.reconcile_workspace_import(
            current["revision"], prepared["workspace_import"]["id"], older
        )
    conflict_after_rollover = store.reconcile_workspace_import(
        current["revision"], prepared["workspace_import"]["id"], contradictory
    )

    assert conflict_after_rollover["workspace_import"]["status"] == "unknown"
    assert conflict_after_rollover["workspace_import"]["reconciliation"]["mismatches"] == [
        "read_back.conflicting_time"
    ]


def test_reconcile_workspace_import_rejects_duplicate_linear_project_identity(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    prepared = store.prepare_workspace_import(0, **workspace_import_arguments())
    approved = store.begin_workspace_import_apply(
        prepared["revision"],
        prepared["workspace_import"]["id"],
        workspace_import_arguments()["destination_snapshot"],
    )
    duplicate_identity = workspace_import_read_back()
    duplicate_identity["projects"][1]["id"] = "project-123"
    duplicate_identity["projects"][1]["url"] = duplicate_identity["projects"][0]["url"]
    duplicate_identity["issues"][1]["project_id"] = "project-123"

    result = store.reconcile_workspace_import(
        approved["revision"], prepared["workspace_import"]["id"], duplicate_identity
    )

    assert result["workspace_import"]["status"] == "unknown"
    assert result["workspace_import"]["reconciliation"]["mismatches"][:2] == [
        "projects.duplicate_id",
        "projects.duplicate_url",
    ]


def test_prepare_accepts_a_versioned_codex_thread_without_an_intermediate_file(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    locator = (
        "codex://thread/00000000-0000-7000-8000-000000000001"
        "?latest_turn=00000000-0000-7000-8000-000000000002"
    )

    result = store.prepare_context_promotion(
        0,
        source={
            "kind": "codex_thread",
            "locator": locator,
            "occurred_at": "2026-08-06T18:58:46-06:00",
            "sharing_scope": "private",
        },
        mandate=MANDATE,
        candidate=CANDIDATE,
        destination=DESTINATION,
    )

    assert result["source"]["kind"] == "codex_thread"
    assert result["source"]["locator"] == locator
    assert result["source"]["content_hash"] == sha256(locator.encode()).hexdigest()


def test_codex_thread_source_requires_a_latest_turn_version(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(
            0,
            source={
                "kind": "codex_thread",
                "locator": "codex://thread/00000000-0000-7000-8000-000000000001",
                "occurred_at": "2026-08-06T18:58:46-06:00",
                "sharing_scope": "private",
            },
            mandate=MANDATE,
            candidate=CANDIDATE,
            destination=DESTINATION,
        )

    assert caught.value.code == "invalid_source"
    assert store.read()["revision"] == 0


def test_identical_replay_is_a_revision_stable_no_op(tmp_path):
    store, args = prepared_store(tmp_path)
    first = store.prepare_context_promotion(0, **args)
    second = store.prepare_context_promotion(first["revision"], **args)

    assert second["revision"] == first["revision"]
    assert second["source"]["id"] == first["source"]["id"]
    assert second["preview"]["id"] == first["preview"]["id"]
    assert second["duplicate"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sharing_scope", "shared"),
        ("occurred_at", "2026-08-06T13:00:00-06:00"),
    ],
)
def test_reusing_source_identity_with_changed_provenance_is_rejected(tmp_path, field, value):
    store, args = prepared_store(tmp_path)
    store.prepare_context_promotion(0, **args)
    changed = deepcopy(args)
    changed["source"][field] = value

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(1, **changed)

    assert caught.value.code == "source_metadata_conflict"
    state = store.read()
    assert state["revision"] == 1
    assert state["sources"][0][field] == args["source"][field]


def test_read_returns_one_stable_snapshot_when_a_write_interleaves(tmp_path, monkeypatch):
    store, args = prepared_store(tmp_path)
    store.prepare_context_promotion(0, **args)
    second_transcript = tmp_path / "second-transcript.txt"
    second_transcript.write_text("second private transcript body", encoding="utf-8")
    second_args = deepcopy(args)
    second_args["source"]["locator"] = str(second_transcript)
    second_args["candidate"]["summary"] = "A separate supported commitment."

    with sqlite3.connect(store.database_path) as connection:
        assert connection.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"

    read_paused = Event()
    release_read = Event()
    write_done = Event()
    results = {}
    errors = []
    original_source_projection = OperatingStore._source_projection

    def pause_reader_after_sources_begin(row):
        if current_thread().name == "operating-snapshot-reader" and not read_paused.is_set():
            read_paused.set()
            if not release_read.wait(timeout=5):
                raise AssertionError("timed out waiting to release the snapshot read")
        return original_source_projection(row)

    monkeypatch.setattr(OperatingStore, "_source_projection", staticmethod(pause_reader_after_sources_begin))

    def read_state():
        try:
            results["read"] = store.read()
        except Exception as error:
            errors.append(error)

    def write_state():
        try:
            store.prepare_context_promotion(1, **second_args)
        except Exception as error:
            errors.append(error)
        finally:
            write_done.set()

    reader = Thread(target=read_state, name="operating-snapshot-reader")
    reader.start()
    assert read_paused.wait(timeout=5)
    writer = Thread(target=write_state, name="operating-snapshot-writer")
    writer.start()
    assert write_done.wait(timeout=5)
    release_read.set()
    reader.join(timeout=5)
    writer.join(timeout=5)

    assert errors == []
    assert not reader.is_alive()
    assert not writer.is_alive()
    projection = results["read"]
    source_ids = {source["id"] for source in projection["sources"]}
    mandate_ids = {mandate["id"] for mandate in projection["mandates"]}
    assert {preview["source_id"] for preview in projection["previews"]} <= source_ids
    assert {preview["mandate_id"] for preview in projection["previews"]} <= mandate_ids
    assert projection["revision"] == len(projection["previews"])


def test_stale_revision_rejects_a_different_write(tmp_path):
    store, args = prepared_store(tmp_path)
    store.prepare_context_promotion(0, **args)
    changed = deepcopy(args)
    changed["candidate"]["summary"] = "A materially changed candidate."

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(0, **changed)

    assert caught.value.code == "revision_conflict"
    assert caught.value.current_revision == 1


def test_missing_source_file_fails_without_mutating_state(tmp_path):
    store, args = prepared_store(tmp_path)
    args["source"]["locator"] = str(tmp_path / "missing.txt")

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(0, **args)

    assert caught.value.code == "source_unavailable"
    assert store.read()["revision"] == 0


def test_contract_rejects_unknown_fields_and_unbounded_text(tmp_path):
    store, args = prepared_store(tmp_path)
    args["candidate"]["hidden_reasoning"] = "not allowed"

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(0, **args)

    assert caught.value.code == "invalid_candidate"

    too_long = deepcopy(args)
    del too_long["candidate"]["hidden_reasoning"]
    too_long["candidate"]["summary"] = "x" * 2_001

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(0, **too_long)

    assert caught.value.code == "invalid_candidate"


def test_prepare_accepts_an_unassigned_unscheduled_linear_request(tmp_path):
    store, args = prepared_store(tmp_path)
    args["candidate"]["owner"] = "Jordan"
    args["candidate"]["due_date"] = None
    args["destination"]["payload"]["assignee"] = None
    args["destination"]["payload"]["due_date"] = None
    args["destination"]["payload"]["description"] = (
        "Complete the path-summary design request in the linked handoff.\n\n"
        "Deliverable: `runs/qa/product-team-onboarding-flow-demo-2026-08-10.md`"
    )

    result = store.prepare_context_promotion(0, **args)

    assert result["preview"]["candidate"]["due_date"] is None
    assert result["preview"]["destination"]["payload"]["assignee"] is None
    assert result["preview"]["destination"]["payload"]["due_date"] is None
    assert result["preview"]["destination"]["payload"]["description"].startswith("Complete the path-summary")


def test_destination_description_must_expose_the_artifact_path(tmp_path):
    store, args = prepared_store(tmp_path)
    args["destination"]["payload"]["description"] = "A request with no durable deliverable link."

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(0, **args)

    assert caught.value.code == "invalid_destination"

def test_legacy_merlin_state_row_remains_unchanged(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    legacy = MerlinStore(database)
    before = legacy.read()
    store, args = prepared_store(tmp_path)
    store.prepare_context_promotion(0, **args)

    assert MerlinStore(database).read() == before


def test_reading_a_fully_initialized_empty_operating_state_does_not_mutate_it(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    MerlinStore(database).read()
    before = database.read_bytes()

    projection = OperatingStore(database).read()

    assert projection == {
        "revision": 0,
        "sources": [],
        "mandates": [],
        "previews": [],
        "workspace_imports": [],
        "native_reconciliations": [],
    }
    assert database.read_bytes() == before
    with sqlite3.connect(database) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"operating_meta", "operating_sources", "operating_mandates", "operating_previews"} <= tables


def test_reading_a_partially_initialized_operating_schema_fails_closed_without_mutation(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE operating_meta (singleton INTEGER PRIMARY KEY, revision INTEGER NOT NULL)")
    before = database.read_bytes()

    with pytest.raises(OperatingError) as caught:
        OperatingStore(database).read()

    assert caught.value.code == "state_unreadable"
    assert database.read_bytes() == before


def test_read_after_reopen_restores_current_preview(tmp_path):
    store, args = prepared_store(tmp_path)
    written = store.prepare_context_promotion(0, **args)

    reopened = OperatingStore(store.database_path).read()

    assert reopened["revision"] == written["revision"]
    assert reopened["previews"][0]["id"] == written["preview"]["id"]


def test_compact_shadow_validation_is_read_only_and_red_capable(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store = OperatingStore(database)
    revision = 0
    for index in range(20):
        source_path = tmp_path / f"resolved-{index}.txt"
        source_path.write_text(f"private resolved source {index}", encoding="utf-8")
        source = {**SOURCE, "locator": str(source_path)}
        mandate = {**MANDATE, "key": f"resolved-{index}"}
        prepared = store.prepare_context_promotion(
            revision,
            source=source,
            mandate=mandate,
            candidate=CANDIDATE,
            destination=DESTINATION,
        )
        approved = store.begin_context_promotion_apply(
            prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
        )
        applied = store.reconcile_context_promotion(
            approved["revision"], approved["preview"]["id"], verified_linear_result()
        )
        revision = applied["revision"]

    pending_path = tmp_path / "pending.txt"
    pending_path.write_text("private pending source", encoding="utf-8")
    pending = store.prepare_context_promotion(
        revision,
        source={**SOURCE, "locator": str(pending_path)},
        mandate={**MANDATE, "key": "pending"},
        candidate=CANDIDATE,
        destination=DESTINATION,
    )
    first_import_arguments = workspace_import_arguments()
    first_import = store.prepare_workspace_import(
        pending["revision"], **first_import_arguments
    )
    second_import_arguments = deepcopy(first_import_arguments)
    second_import_arguments["sources"][0]["version"] = (
        "10-issues:2026-08-07T01:56:25.778+0800"
    )
    second_import_arguments["sources"][0]["observed_at"] = (
        "2026-08-08T01:40:00Z"
    )
    second_import_arguments["proposal"]["title"] = (
        "Import the refreshed Engagement Pod workspace"
    )
    second_import = store.prepare_workspace_import(
        first_import["revision"], **second_import_arguments
    )
    before = database.read_bytes()

    result = validate_compact_operating_state(
        database,
        max_compact_characters=25_000,
        min_reduction_percent=95.0,
    )
    forced_failure = validate_compact_operating_state(
        database,
        max_compact_characters=1,
        min_reduction_percent=95.0,
    )

    assert result["passed"] is True
    assert result["revision"] == second_import["revision"]
    assert result["actionable_counts"] == {
        "previews": 1,
        "workspace_imports": 2,
        "native_reconciliations": 0,
    }
    assert result["checks"] == {
        "actionable_ids_match": True,
        "counts_match": True,
        "database_unchanged": True,
        "exact_records_available": True,
        "revision_stable": True,
        "within_character_budget": True,
        "within_reduction_target": True,
    }
    assert database.read_bytes() == before
    assert forced_failure["passed"] is False
    assert forced_failure["checks"]["within_character_budget"] is False


def test_pre_label_preview_still_loads_and_fails_closed_before_apply(tmp_path):
    store, args = prepared_store(tmp_path)
    written = store.prepare_context_promotion(0, **args)
    with sqlite3.connect(store.database_path) as connection:
        destination = deepcopy(written["preview"]["destination"])
        del destination["payload"]["description_label"]
        connection.execute(
            "UPDATE operating_previews SET destination = ? WHERE id = ?",
            (
                json.dumps(destination, sort_keys=True, separators=(",", ":")),
                written["preview"]["id"],
            ),
        )
    before_read = store.database_path.read_bytes()

    reopened = OperatingStore(store.database_path).read()

    assert store.database_path.read_bytes() == before_read
    assert "description_label" not in reopened["previews"][0]["destination"]["payload"]
    with pytest.raises(OperatingError) as caught:
        store.begin_context_promotion_apply(
            reopened["revision"], written["preview"]["id"], empty_linear_snapshot()
        )
    assert caught.value.code == "invalid_destination"


def test_existing_operating_state_without_workspace_import_table_remains_readable(tmp_path):
    store, args = prepared_store(tmp_path)
    written = store.prepare_context_promotion(0, **args)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("DROP TABLE operating_workspace_imports")
    before = store.database_path.read_bytes()

    reopened = OperatingStore(store.database_path).read()

    assert reopened["revision"] == written["revision"]
    assert reopened["workspace_imports"] == []
    assert store.database_path.read_bytes() == before


def test_source_timestamp_requires_an_explicit_timezone(tmp_path):
    store, args = prepared_store(tmp_path)
    args["source"]["occurred_at"] = "2026-08-06T12:00:00"

    with pytest.raises(OperatingError) as caught:
        store.prepare_context_promotion(0, **args)

    assert caught.value.code == "invalid_source"


def test_begin_apply_binds_the_exact_prepared_preview_and_is_idempotent(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)

    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    replayed = store.begin_context_promotion_apply(
        approved["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )

    assert approved["revision"] == prepared["revision"] + 1
    assert approved["preview"]["status"] == "approved"
    assert approved["preview"]["destination"] == DESTINATION
    assert approved["preview"]["application"]["destination_snapshot"] == {
        **empty_linear_snapshot(), "observed_at": "2026-08-06T20:55:00+00:00"
    }
    assert approved["duplicate"] is False
    assert replayed["revision"] == approved["revision"]
    assert replayed["preview"]["status"] == "approved"
    assert replayed["duplicate"] is True


def test_begin_apply_rejects_a_stale_revision_without_approving_the_preview(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)

    with pytest.raises(OperatingError) as caught:
        store.begin_context_promotion_apply(0, prepared["preview"]["id"], empty_linear_snapshot())

    assert caught.value.code == "revision_conflict"
    assert store.read()["previews"][0]["status"] == "prepared"


def test_begin_apply_rejects_existing_linear_matches_without_approval(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    changed = empty_linear_snapshot()
    changed["project_matches"] = [
        {
            "id": "project-123",
            "name": "Onboarding Flow",
            "url": "https://linear.app/example-team/project/project-123",
            "team_id": "team-1",
        }
    ]

    with pytest.raises(OperatingError) as caught:
        store.begin_context_promotion_apply(
            prepared["revision"], prepared["preview"]["id"], changed
        )

    assert caught.value.code == "destination_changed"
    assert store.read()["previews"][0]["status"] == "prepared"


def test_ensure_project_operation_reuses_one_exact_project_but_requires_a_new_issue(tmp_path):
    store, args = prepared_store(tmp_path)
    args["destination"]["operation"] = "ensure_project_and_create_issue"
    prepared = store.prepare_context_promotion(0, **args)
    snapshot = empty_linear_snapshot()
    snapshot["project_matches"] = [
        {
            "id": "project-123",
            "name": "Onboarding Flow",
            "url": "https://linear.app/example-team/project/project-123",
            "team_id": "team-1",
        }
    ]

    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], snapshot
    )

    assert approved["preview"]["status"] == "approved"
    assert approved["preview"]["application"]["destination_snapshot"]["project_matches"][0]["id"] == "project-123"


def test_ensure_project_operation_rejects_a_same_named_project_from_another_team(tmp_path):
    store, args = prepared_store(tmp_path)
    args["destination"]["operation"] = "ensure_project_and_create_issue"
    prepared = store.prepare_context_promotion(0, **args)
    snapshot = empty_linear_snapshot()
    snapshot["project_matches"] = [
        {
            "id": "project-123",
            "name": "Onboarding Flow",
            "url": "https://linear.app/example-team/project/project-123",
            "team_id": "another-team",
        }
    ]

    with pytest.raises(OperatingError) as caught:
        store.begin_context_promotion_apply(
            prepared["revision"], prepared["preview"]["id"], snapshot
        )

    assert caught.value.code == "destination_changed"


def test_reconciliation_must_use_the_exact_project_bound_at_approval(tmp_path):
    store, args = prepared_store(tmp_path)
    args["destination"]["operation"] = "ensure_project_and_create_issue"
    prepared = store.prepare_context_promotion(0, **args)
    snapshot = empty_linear_snapshot()
    snapshot["project_matches"] = [
        {
            "id": "bound-project",
            "name": "Onboarding Flow",
            "url": "https://linear.app/example-team/project/bound-project",
            "team_id": "team-1",
        }
    ]
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], snapshot
    )
    wrong_project = verified_linear_result()

    result = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], wrong_project
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == ["project.bound_id"]


def test_reconcile_records_verified_linear_refs_and_identical_replay_is_a_no_op(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    read_back = verified_linear_result()

    applied = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], read_back
    )
    replayed = store.reconcile_context_promotion(
        applied["revision"], prepared["preview"]["id"], read_back
    )

    assert applied["revision"] == approved["revision"] + 1
    assert applied["preview"]["status"] == "applied"
    assert applied["preview"]["reconciliation"]["outcome"] == "applied"
    assert applied["preview"]["reconciliation"]["mismatches"] == []
    assert applied["preview"]["application"]["read_backs"] == [
        applied["preview"]["reconciliation"]
    ]
    assert applied["duplicate"] is False
    assert replayed["revision"] == applied["revision"]
    assert replayed["duplicate"] is True


def test_reconciliation_accepts_linear_markdown_canonicalization(tmp_path):
    store, args = prepared_store(tmp_path)
    args["destination"]["payload"]["description"] = (
        "## Request\n"
        "Turn the selected design into implementation-ready screens.\n\n"
        "## Preserve\n"
        "- Keep the approved hierarchy.\n"
        "- Keep one primary action.\n\n"
        "Mockup: https://example.com/mockup\n\n"
        "Deliverable: `runs/qa/path-summary-design.md`"
    )
    args["destination"]["payload"]["artifact"] = "runs/qa/path-summary-design.md"
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = (
        "## Request\n\n"
        "Turn the selected design into implementation-ready screens.\n\n"
        "## Preserve\n\n"
        "* Keep the approved hierarchy.\n"
        "* Keep one primary action.\n\n"
        "Mockup: [https://example.com/mockup](<https://example.com/mockup>)\n\n"
        "Deliverable: `runs/qa/path-summary-design.md`"
    )

    result = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], read_back
    )

    assert result["preview"]["status"] == "applied"
    assert result["preview"]["reconciliation"]["mismatches"] == []


def test_context_promotion_recovers_capacity_unknown_with_expanded_provider_description(
    tmp_path,
):
    store, args = prepared_store(tmp_path)
    expected, actual = expanded_provider_description(
        f"Deliverable: `{args['destination']['payload']['artifact']}`"
    )
    args["destination"]["payload"]["description"] = expected
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"],
        prepared["preview"]["id"],
        empty_linear_snapshot(),
    )
    unknown = store.reconcile_context_promotion(
        approved["revision"],
        prepared["preview"]["id"],
        {
            "observed_at": "2026-08-06T21:00:00Z",
            "project": None,
            "issue": None,
            "error": (
                "Linear description exceeds Merlin's 2,048-character "
                "promotion read-back contract."
            ),
        },
    )
    read_back = verified_linear_result()
    read_back["observed_at"] = "2026-08-06T21:05:00Z"
    read_back["issue"]["description"] = actual

    result = store.reconcile_context_promotion(
        unknown["revision"],
        prepared["preview"]["id"],
        read_back,
    )

    assert unknown["preview"]["status"] == "unknown"
    assert unknown["preview"]["reconciliation"]["mismatches"] == ["connector_error"]
    assert result["preview"]["status"] == "applied"
    assert result["preview"]["reconciliation"]["mismatches"] == []
    assert len(result["preview"]["application"]["read_backs"]) == 2


def test_context_promotion_accepts_linear_space_inside_bold_boundary(tmp_path):
    store, args = prepared_store(tmp_path)
    artifact = args["destination"]["payload"]["artifact"]
    args["destination"]["payload"]["description"] = (
        "## Agent pickup\n\n"
        "- **Baseline:** ENG-20 and the Merlin project.\n\n"
        f"Deliverable: `{artifact}`"
    )
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"],
        prepared["preview"]["id"],
        empty_linear_snapshot(),
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = (
        "## Agent pickup\n\n"
        "* **Baseline: **"
        f"{provider_canonical_issue_markup('ENG-20')} and the Merlin project.\n\n"
        f"Deliverable: `{artifact}`"
    )

    result = store.reconcile_context_promotion(
        approved["revision"],
        prepared["preview"]["id"],
        read_back,
    )

    assert result["preview"]["status"] == "applied"
    assert result["preview"]["reconciliation"]["mismatches"] == []


@pytest.mark.parametrize(
    "provider_line",
    [
        (
            "**Authority: **"
            f"{provider_canonical_issue_markup('ENG-20')} and the Merlin project."
        ),
        (
            "**Baseline: "
            f"{provider_canonical_issue_markup('ENG-20')}** and the Merlin project."
        ),
    ],
)
def test_context_promotion_rejects_semantic_bold_changes_at_provider_boundary(
    tmp_path,
    provider_line,
):
    store, args = prepared_store(tmp_path)
    artifact = args["destination"]["payload"]["artifact"]
    args["destination"]["payload"]["description"] = (
        "## Agent pickup\n\n"
        "- **Baseline:** ENG-20 and the Merlin project.\n\n"
        f"Deliverable: `{artifact}`"
    )
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"],
        prepared["preview"]["id"],
        empty_linear_snapshot(),
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = (
        "## Agent pickup\n\n"
        f"* {provider_line}\n\n"
        f"Deliverable: `{artifact}`"
    )

    result = store.reconcile_context_promotion(
        approved["revision"],
        prepared["preview"]["id"],
        read_back,
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == [
        "issue.description"
    ]


def test_context_promotion_rejects_provider_descriptions_above_native_limit(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"],
        prepared["preview"]["id"],
        empty_linear_snapshot(),
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = "x" * 20_001

    with pytest.raises(OperatingError) as caught:
        store.reconcile_context_promotion(
            approved["revision"],
            prepared["preview"]["id"],
            read_back,
        )

    assert caught.value.code == "invalid_read_back"


@pytest.mark.parametrize(
    ("workspace", "identifier"),
    [
        ("another-workspace", "ENG-20"),
        ("example-team", "ENG-21"),
    ],
)
def test_context_promotion_rejects_changed_provider_issue_references(
    tmp_path,
    workspace,
    identifier,
):
    store, args = prepared_store(tmp_path)
    expected, _ = expanded_provider_description(
        f"Deliverable: `{args['destination']['payload']['artifact']}`"
    )
    args["destination"]["payload"]["description"] = expected
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"],
        prepared["preview"]["id"],
        empty_linear_snapshot(),
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = expected.replace(
        "ENG-20",
        provider_canonical_issue_markup(identifier, workspace=workspace),
    )

    result = store.reconcile_context_promotion(
        approved["revision"],
        prepared["preview"]["id"],
        read_back,
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == [
        "issue.description"
    ]


def test_reconciliation_rejects_a_semantic_description_change_after_normalization(tmp_path):
    store, args = prepared_store(tmp_path)
    args["destination"]["payload"]["description"] = (
        "## Request\n"
        "Keep the approved hierarchy.\n\n"
        "Deliverable: `runs/qa/path-summary-design.md`"
    )
    args["destination"]["payload"]["artifact"] = "runs/qa/path-summary-design.md"
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = (
        "## Request\n\n"
        "Replace the approved hierarchy.\n\n"
        "Deliverable: `runs/qa/path-summary-design.md`"
    )

    result = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], read_back
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == ["issue.description"]


def test_unknown_outcome_stays_recoverable_and_can_be_upgraded_after_readback(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    unknown = store.reconcile_context_promotion(
        approved["revision"],
        prepared["preview"]["id"],
        {
            "observed_at": "2026-08-06T21:00:00Z",
            "project": None,
            "issue": None,
            "error": "Linear returned no conclusive result; read-back is still required.",
        },
    )

    recovered = store.reconcile_context_promotion(
        unknown["revision"],
        prepared["preview"]["id"],
        {
            **verified_linear_result(),
            "observed_at": "2026-08-06T21:05:00Z",
        },
    )

    assert unknown["preview"]["status"] == "unknown"
    assert unknown["preview"]["reconciliation"]["outcome"] == "unknown"
    assert unknown["preview"]["reconciliation"]["mismatches"] == ["connector_error"]
    assert recovered["preview"]["status"] == "applied"
    assert recovered["preview"]["reconciliation"]["issue"]["identifier"] == "ENG-1"
    assert len(recovered["preview"]["application"]["read_backs"]) == 2


def test_applied_reconciliation_must_match_the_approved_linear_payload(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    mismatched = verified_linear_result()
    mismatched["issue"]["title"] = "A different request"

    result = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], mismatched
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["outcome"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == ["issue.title"]


def test_read_back_older_than_the_approved_snapshot_remains_unknown(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    stale = verified_linear_result()
    stale["observed_at"] = "2026-08-06T20:54:59Z"

    result = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], stale
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == ["read_back.stale"]


def test_four_table_legacy_preview_requires_its_artifact_in_linear_read_back(tmp_path):
    store, args = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **args)
    with sqlite3.connect(store.database_path) as connection:
        destination = deepcopy(prepared["preview"]["destination"])
        del destination["payload"]["description"]
        connection.execute(
            "UPDATE operating_previews SET destination = ? WHERE id = ?",
            (json.dumps(destination, sort_keys=True, separators=(",", ":")), prepared["preview"]["id"]),
        )
        connection.execute("DROP TABLE operating_promotion_applications")
        connection.execute("PRAGMA user_version = 0")
    before_read = store.database_path.read_bytes()

    reopened = OperatingStore(store.database_path).read()

    assert store.database_path.read_bytes() == before_read
    assert reopened["previews"][0]["application"] is None
    approved = store.begin_context_promotion_apply(
        reopened["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    read_back = verified_linear_result()
    read_back["issue"]["description"] = "Legacy request without its approved deliverable path."
    result = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], read_back
    )

    assert result["preview"]["status"] == "unknown"
    assert result["preview"]["reconciliation"]["mismatches"] == ["issue.artifact"]


def _approved_checkout(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    fresh_versions = deepcopy(arguments["source_versions"])
    for source in fresh_versions:
        source["observed_at"] = "2026-08-07T15:05:00Z"
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )
    return store, arguments, prepared["native_reconciliation"]["id"], approved


@pytest.mark.parametrize(
    "observed_target_id, expected_mismatch",
    [
        (None, "observed_target_id.missing (expected ENG-38)"),
        ("owner@example.com", "observed_target_id.changed (expected ENG-38, observed owner@example.com)"),
        ("ENG-39", "observed_target_id.changed (expected ENG-38, observed ENG-39)"),
    ],
)
def test_native_read_back_names_the_expected_target_when_identity_is_wrong(tmp_path, observed_target_id, expected_mismatch):
    store, arguments, native_id, approved = _approved_checkout(tmp_path)
    assert approved["native_reconciliation"]["application"]["operations"][0]["expected_target_id"] == "ENG-38"
    read_back = native_operation_read_back(arguments, "linear-eng-38-checkout")
    read_back["observed_target_id"] = observed_target_id

    result = store.record_native_reconciliation_operation(approved["revision"], native_id, "linear-eng-38-checkout", read_back)

    operation = result["native_reconciliation"]["application"]["operations"][0]
    assert operation["outcome"] == "unknown"
    assert operation["mismatches"] == [expected_mismatch]
    assert operation["expected_target_id"] == "ENG-38"
    assert operation["observed_target_id"] == observed_target_id


def test_native_read_back_with_the_exact_target_verifies_and_reports_it(tmp_path):
    store, arguments, native_id, approved = _approved_checkout(tmp_path)

    result = store.record_native_reconciliation_operation(
        approved["revision"], native_id, "linear-eng-38-checkout", native_operation_read_back(arguments, "linear-eng-38-checkout")
    )

    operation = result["native_reconciliation"]["application"]["operations"][0]
    assert operation["outcome"] == "applied"
    assert operation["observed_target_id"] == "ENG-38"
    assert operation["expected_target_id"] == "ENG-38"
    assert "provider_identity" not in operation


def test_native_read_back_rejects_the_legacy_provider_identity_field(tmp_path):
    store, arguments, native_id, approved = _approved_checkout(tmp_path)
    read_back = native_operation_read_back(arguments, "linear-eng-38-checkout")
    read_back["provider_identity"] = read_back.pop("observed_target_id")

    with pytest.raises(OperatingError) as error:
        store.record_native_reconciliation_operation(approved["revision"], native_id, "linear-eng-38-checkout", read_back)
    assert error.value.code == "invalid_native_read_back"


def test_legacy_provider_identity_column_is_renamed_on_open(tmp_path):
    database = tmp_path / "merlin.sqlite3"
    store, arguments, native_id, approved = _approved_checkout(tmp_path)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "ALTER TABLE operating_native_reconciliation_operations RENAME COLUMN observed_target_id TO provider_identity"
        )
        connection.execute("PRAGMA user_version = 0")

    reopened = OperatingStore(database)
    reopened.record_native_reconciliation_operation(
        approved["revision"], native_id, "linear-eng-38-checkout", native_operation_read_back(arguments, "linear-eng-38-checkout")
    )
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(operating_native_reconciliation_operations)")}
    assert "observed_target_id" in columns and "provider_identity" not in columns


def _prepared_native(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    return store, arguments, prepared


def _approve(store, arguments, prepared):
    fresh_versions = deepcopy(arguments["source_versions"])
    for source in fresh_versions:
        source["observed_at"] = "2026-08-07T15:05:00Z"
    return store.begin_native_reconciliation_apply(
        prepared["revision"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["id"],
        prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions,
        native_target_observations(arguments),
    )


def test_prepared_records_of_every_kind_can_be_abandoned(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    workspace = store.prepare_workspace_import(prepared["revision"], **workspace_import_arguments())
    workspace_id = workspace["workspace_import"]["id"]
    _, promotion_args = prepared_store(tmp_path)
    promotion = store.prepare_context_promotion(workspace["revision"], **promotion_args)
    preview_id = promotion["preview"]["id"]

    settled = store.settle_operating_record(promotion["revision"], "native_reconciliation", native_id, "abandoned", "Superseded by the August 17 check-in.")
    assert settled["revision"] == promotion["revision"] + 1
    record = settled["native_reconciliation"]
    assert record["status"] == "abandoned"
    assert record["settlement"] == {
        "resolution": "abandoned",
        "prior_status": "prepared",
        "reason": "Superseded by the August 17 check-in.",
        "superseded_by": None,
        "evidence": [],
        "settled_at": record["settlement"]["settled_at"],
    }

    settled = store.settle_operating_record(settled["revision"], "workspace_import", workspace_id, "abandoned", "Old plan.")
    assert settled["workspace_import"]["status"] == "abandoned"
    settled = store.settle_operating_record(settled["revision"], "prepared_change", preview_id, "abandoned", "Old capture.")
    assert settled["preview"]["status"] == "abandoned"

    projection = store.read()
    assert {entry["status"] for entry in projection["native_reconciliations"]} == {"abandoned"}
    assert projection["workspace_imports"][0]["status"] == "abandoned"
    assert projection["previews"][0]["status"] == "abandoned"
    assert current_native_reconciliations(projection["native_reconciliations"]) == []
    compact = compact_operating_projection(projection)
    assert compact["previews"] == [] and compact["workspace_imports"] == [] and compact["native_reconciliations"] == []

    with pytest.raises(OperatingError) as twice:
        store.settle_operating_record(settled["revision"], "prepared_change", preview_id, "abandoned", "Again.")
    assert twice.value.code == "invalid_transition"


def test_superseded_by_must_reference_an_existing_record_of_the_same_kind(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    newer_arguments = checkout_reconciliation_arguments()
    newer_arguments["proposal"]["title"] = "Check out ENG-38 (refreshed)"
    newer = store.prepare_native_reconciliation(prepared["revision"], **newer_arguments)
    newer_id = newer["native_reconciliation"]["id"]

    with pytest.raises(OperatingError) as missing:
        store.settle_operating_record(newer["revision"], "native_reconciliation", native_id, "abandoned", "Refreshed.", superseded_by="0" * 64)
    assert missing.value.code == "native_reconciliation_not_found"

    settled = store.settle_operating_record(newer["revision"], "native_reconciliation", native_id, "abandoned", "Refreshed.", superseded_by=newer_id)
    assert settled["native_reconciliation"]["settlement"]["superseded_by"] == newer_id
    assert [entry["id"] for entry in current_native_reconciliations(store.read()["native_reconciliations"])] == [newer_id]


def test_approved_native_reconciliation_abandons_only_before_any_receipt(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)

    with pytest.raises(OperatingError) as no_proof:
        store.settle_operating_record(approved["revision"], "native_reconciliation", native_id, "abandoned", "Decided not to check out.")
    assert no_proof.value.code == "observation_required"

    proof = {"operation_id": "linear-eng-38-checkout", "read_back": {"observed_at": "2026-08-07T15:05:00Z", "observed_target_id": "ENG-38", "values": {"labels": ["Improvement"]}, "error": None}}
    with pytest.raises(OperatingError) as not_newer_than_approval:
        store.settle_operating_record(approved["revision"], "native_reconciliation", native_id, "abandoned", "Decided not to check out.", observations=[proof])
    assert not_newer_than_approval.value.code == "stale_read_back"

    proof["read_back"]["observed_at"] = "2026-08-07T15:20:00Z"
    landed = deepcopy(proof)
    landed["read_back"]["values"] = {"labels": ["Improvement", "Checked out"]}
    with pytest.raises(OperatingError) as should_record:
        store.settle_operating_record(approved["revision"], "native_reconciliation", native_id, "abandoned", "Decided not to check out.", observations=[landed])
    assert should_record.value.code == "record_as_applied"
    assert store.read_compact()["native_reconciliations"][0]["status"] == "approved"

    settled = store.settle_operating_record(approved["revision"], "native_reconciliation", native_id, "abandoned", "Decided not to check out.", observations=[proof])
    assert settled["native_reconciliation"]["status"] == "abandoned"
    assert settled["native_reconciliation"]["settlement"]["prior_status"] == "approved"
    assert settled["native_reconciliation"]["settlement"]["evidence"][0]["operation_id"] == "linear-eng-38-checkout"

    store2, arguments2, prepared2 = _prepared_native(tmp_path / "second")
    native_id2 = prepared2["native_reconciliation"]["id"]
    approved2 = _approve(store2, arguments2, prepared2)
    recorded = store2.record_native_reconciliation_operation(
        approved2["revision"], native_id2, "linear-eng-38-checkout", native_operation_read_back(arguments2, "linear-eng-38-checkout")
    )
    assert recorded["native_reconciliation"]["status"] == "applied"
    with pytest.raises(OperatingError) as applied:
        store2.settle_operating_record(recorded["revision"], "native_reconciliation", native_id2, "abandoned", "Too late.")
    assert applied.value.code == "invalid_transition"


def test_unknown_native_reconciliation_needs_fresh_before_state_proof_to_abandon(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    wrong = native_operation_read_back(arguments, "linear-eng-38-checkout")
    wrong["observed_target_id"] = None
    unknown = store.record_native_reconciliation_operation(approved["revision"], native_id, "linear-eng-38-checkout", wrong)
    assert unknown["native_reconciliation"]["status"] == "unknown"

    with pytest.raises(OperatingError) as no_proof:
        store.settle_operating_record(unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.")
    assert no_proof.value.code == "observation_required"

    stale = {"operation_id": "linear-eng-38-checkout", "read_back": {"observed_at": "2026-08-07T15:10:00Z", "observed_target_id": "ENG-38", "values": {"labels": ["Improvement"]}, "error": None}}
    with pytest.raises(OperatingError) as too_old:
        store.settle_operating_record(unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.", observations=[stale])
    assert too_old.value.code == "stale_read_back"

    landed = {"operation_id": "linear-eng-38-checkout", "read_back": {"observed_at": "2026-08-07T15:20:00Z", "observed_target_id": "ENG-38", "values": {"labels": ["Improvement", "Checked out"]}, "error": None}}
    with pytest.raises(OperatingError) as should_record:
        store.settle_operating_record(unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.", observations=[landed])
    assert should_record.value.code == "record_as_applied"

    wrong_identity = {"operation_id": "linear-eng-38-checkout", "read_back": {"observed_at": "2026-08-07T15:20:00Z", "observed_target_id": None, "values": {"labels": ["Improvement"]}, "error": None}}
    with pytest.raises(OperatingError) as inconclusive:
        store.settle_operating_record(unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.", observations=[wrong_identity])
    assert inconclusive.value.code == "observation_inconclusive"

    proof = {"operation_id": "linear-eng-38-checkout", "read_back": {"observed_at": "2026-08-07T15:20:00Z", "observed_target_id": "ENG-38", "values": {"labels": ["Improvement"]}, "error": None}}
    settled = store.settle_operating_record(unknown["revision"], "native_reconciliation", native_id, "abandoned", "Write never landed.", observations=[proof])
    record = settled["native_reconciliation"]
    assert record["status"] == "abandoned"
    assert record["settlement"]["prior_status"] == "unknown"
    assert record["settlement"]["evidence"][0]["operation_id"] == "linear-eng-38-checkout"
    assert record["settlement"]["evidence"][0]["read_back"]["values"] == {"labels": ["Improvement"]}


def test_unknown_native_before_state_cannot_be_mislabeled_superseded(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    unknown_read_back = native_operation_read_back(
        arguments, "linear-eng-38-checkout"
    )
    unknown_read_back["observed_target_id"] = None
    unknown = store.record_native_reconciliation_operation(
        approved["revision"], native_id, "linear-eng-38-checkout", unknown_read_back
    )
    before = {
        "operation_id": "linear-eng-38-checkout",
        "read_back": {
            "observed_at": "2026-08-07T15:20:00Z",
            "observed_target_id": "ENG-38",
            "values": {"labels": ["Improvement"]},
            "error": None,
        },
    }

    with pytest.raises(OperatingError) as error:
        store.settle_operating_record(
            unknown["revision"],
            "native_reconciliation",
            native_id,
            "superseded",
            "This is still the before-state.",
            observations=[before],
        )
    assert error.value.code == "record_as_abandoned"


def test_unknown_prepared_change_can_be_superseded_by_a_fresh_third_state(tmp_path):
    store, arguments = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **arguments)
    snapshot = empty_linear_snapshot()
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], snapshot
    )
    first_read_back = verified_linear_result()
    first_read_back["issue"]["description"] = "A later approved ownership contract."
    unknown = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], first_read_back
    )
    assert unknown["preview"]["status"] == "unknown"

    with pytest.raises(OperatingError) as missing:
        store.settle_operating_record(
            unknown["revision"],
            "prepared_change",
            prepared["preview"]["id"],
            "superseded",
            "A later verified contract replaced this capture.",
        )
    assert missing.value.code == "observation_required"

    fresh_read_back = deepcopy(first_read_back)
    fresh_read_back["observed_at"] = "2026-08-06T21:05:00Z"
    fresh_read_back["issue"]["description"] = (
        "The current ownership contract supersedes the captured proposal."
    )
    settled = store.settle_operating_record(
        unknown["revision"],
        "prepared_change",
        prepared["preview"]["id"],
        "superseded",
        "A later verified contract replaced this capture.",
        provider_read_back=fresh_read_back,
    )

    record = settled["preview"]
    assert record["status"] == "superseded"
    assert record["settlement"]["prior_status"] == "unknown"
    assert record["settlement"]["evidence"][0]["classification"] == "superseded"
    assert record["settlement"]["evidence"][0]["read_back"]["observed_at"] == (
        "2026-08-06T21:05:00+00:00"
    )
    assert record["settlement"]["evidence"][0]["read_back"]["issue"][
        "description"
    ] == fresh_read_back["issue"]["description"]
    assert record["application"]["read_backs"][-1]["issue"]["description"] == (
        "A later approved ownership contract."
    )
    assert store.read_compact()["previews"] == []


def test_unknown_prepared_change_before_state_is_abandoned_not_superseded(tmp_path):
    store, arguments = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **arguments)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    first_read_back = verified_linear_result()
    first_read_back["issue"]["description"] = "An unresolved third state."
    unknown = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], first_read_back
    )
    before_read_back = {
        "observed_at": "2026-08-06T21:05:00Z",
        "project": None,
        "issue": None,
        "error": None,
    }

    with pytest.raises(OperatingError) as wrong_resolution:
        store.settle_operating_record(
            unknown["revision"],
            "prepared_change",
            prepared["preview"]["id"],
            "superseded",
            "The write did not land.",
            provider_read_back=before_read_back,
        )
    assert wrong_resolution.value.code == "record_as_abandoned"

    settled = store.settle_operating_record(
        unknown["revision"],
        "prepared_change",
        prepared["preview"]["id"],
        "abandoned",
        "The write did not land.",
        provider_read_back=before_read_back,
    )
    assert settled["preview"]["status"] == "abandoned"
    assert settled["preview"]["settlement"]["evidence"][0]["classification"] == (
        "before"
    )


def test_unknown_prepared_change_supersession_fails_closed_on_identity_or_read_error(
    tmp_path,
):
    store, arguments = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **arguments)
    approved = store.begin_context_promotion_apply(
        prepared["revision"], prepared["preview"]["id"], empty_linear_snapshot()
    )
    first_read_back = verified_linear_result()
    first_read_back["issue"]["description"] = "An unresolved third state."
    unknown = store.reconcile_context_promotion(
        approved["revision"], prepared["preview"]["id"], first_read_back
    )

    wrong_identity = deepcopy(first_read_back)
    wrong_identity["observed_at"] = "2026-08-06T21:05:00Z"
    wrong_identity["issue"]["id"] = "different-issue"
    with pytest.raises(OperatingError) as identity_error:
        store.settle_operating_record(
            unknown["revision"],
            "prepared_change",
            prepared["preview"]["id"],
            "superseded",
            "A different issue is not proof.",
            provider_read_back=wrong_identity,
        )
    assert identity_error.value.code == "observation_inconclusive"

    failed_read = deepcopy(first_read_back)
    failed_read["observed_at"] = "2026-08-06T21:05:00Z"
    failed_read["error"] = "Linear read failed."
    with pytest.raises(OperatingError) as read_error:
        store.settle_operating_record(
            unknown["revision"],
            "prepared_change",
            prepared["preview"]["id"],
            "superseded",
            "A failed read is not proof.",
            provider_read_back=failed_read,
        )
    assert read_error.value.code == "observation_inconclusive"
    assert store.read(preview_id=prepared["preview"]["id"])["previews"][0][
        "status"
    ] == "unknown"


def test_unknown_native_reconciliation_can_be_superseded_without_losing_receipts(
    tmp_path,
):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = native_reconciliation_arguments()
    prepared = store.prepare_native_reconciliation(0, **arguments)
    approved = _approve(store, arguments, prepared)
    first = store.record_native_reconciliation_operation(
        approved["revision"],
        prepared["native_reconciliation"]["id"],
        "linear-project-brief",
        native_operation_read_back(arguments, "linear-project-brief"),
    )
    unknown_read_back = native_operation_read_back(
        arguments, "github-link-pr", observed_at="2026-08-07T15:11:00Z"
    )
    unknown_read_back["values"] = deepcopy(arguments["operations"][1]["before"])
    unknown = store.record_native_reconciliation_operation(
        first["revision"],
        prepared["native_reconciliation"]["id"],
        "github-link-pr",
        unknown_read_back,
    )
    assert [
        operation["outcome"]
        for operation in unknown["native_reconciliation"]["application"]["operations"]
    ] == ["applied", "unknown", "skipped"]

    link_observation = {
        "operation_id": "github-link-pr",
        "read_back": {
            **unknown_read_back,
            "observed_at": "2026-08-07T15:20:00Z",
        },
    }
    status_observation = {
        "operation_id": "github-final-status",
        "read_back": {
            "observed_at": "2026-08-07T15:20:00Z",
            "observed_target_id": arguments["operations"][2]["target"]["id"],
            "values": {
                **arguments["operations"][2]["after"],
                "status_option_id": "blocked-option",
                "status_name": "Blocked",
            },
            "error": None,
        },
    }
    with pytest.raises(OperatingError) as missing:
        store.settle_operating_record(
            unknown["revision"],
            "native_reconciliation",
            prepared["native_reconciliation"]["id"],
            "superseded",
            "The project moved to a newer verified status.",
            observations=[link_observation],
        )
    assert missing.value.code == "observation_required"

    settled = store.settle_operating_record(
        unknown["revision"],
        "native_reconciliation",
        prepared["native_reconciliation"]["id"],
        "superseded",
        "The project moved to a newer verified status.",
        observations=[link_observation, status_observation],
    )

    record = settled["native_reconciliation"]
    assert record["status"] == "superseded"
    assert record["application"]["operations"][0]["outcome"] == "applied"
    assert record["application"]["operations"][0]["read_back"] is not None
    assert [entry["classification"] for entry in record["settlement"]["evidence"]] == [
        "before",
        "superseded",
    ]
    assert current_native_reconciliations(store.read()["native_reconciliations"]) == []


def test_approved_or_unknown_imports_and_previews_cannot_be_abandoned(tmp_path):
    store, promotion_args = prepared_store(tmp_path)
    promotion = store.prepare_context_promotion(0, **promotion_args)
    preview_id = promotion["preview"]["id"]
    snapshot = empty_linear_snapshot()
    snapshot["labels"] = [{"id": "label-improvement", "name": "Improvement"}]
    approved = store.begin_context_promotion_apply(promotion["revision"], preview_id, snapshot)

    with pytest.raises(OperatingError) as error:
        store.settle_operating_record(approved["revision"], "prepared_change", preview_id, "abandoned", "Changed my mind.")
    assert error.value.code == "invalid_transition"


def test_settlement_validates_inputs_and_revision(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    for kwargs, code in [
        (dict(record_kind="issue", record_id=native_id, resolution="abandoned", reason="x"), "invalid_settlement"),
        (dict(record_kind="native_reconciliation", record_id=native_id, resolution="deleted", reason="x"), "invalid_settlement"),
        (dict(record_kind="native_reconciliation", record_id=native_id, resolution="abandoned", reason=""), "invalid_settlement"),
        (dict(record_kind="native_reconciliation", record_id="0" * 64, resolution="abandoned", reason="x"), "native_reconciliation_not_found"),
    ]:
        with pytest.raises(OperatingError) as error:
            store.settle_operating_record(prepared["revision"], **kwargs)
        assert error.value.code == code
    with pytest.raises(OperatingError) as stale:
        store.settle_operating_record(prepared["revision"] + 5, "native_reconciliation", native_id, "abandoned", "x")
    assert stale.value.code == "revision_conflict"


def test_settled_records_cannot_be_approved_applied_or_reconciled_afterwards(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    settled = store.settle_operating_record(prepared["revision"], "native_reconciliation", native_id, "abandoned", "Old.")
    with pytest.raises(OperatingError) as reapprove:
        _approve(store, arguments, {"revision": settled["revision"], "native_reconciliation": prepared["native_reconciliation"]})
    assert reapprove.value.code == "invalid_transition"
    assert "abandoned" in str(reapprove.value)

    _, promotion_args = prepared_store(tmp_path)
    promotion = store.prepare_context_promotion(settled["revision"], **promotion_args)
    preview_id = promotion["preview"]["id"]
    settled = store.settle_operating_record(promotion["revision"], "prepared_change", preview_id, "abandoned", "Old capture.")
    snapshot = empty_linear_snapshot()
    snapshot["labels"] = [{"id": "label-improvement", "name": "Improvement"}]
    with pytest.raises(OperatingError) as reapply:
        store.begin_context_promotion_apply(settled["revision"], preview_id, snapshot)
    assert reapply.value.code == "invalid_transition"
    with pytest.raises(OperatingError) as rereconcile:
        store.reconcile_context_promotion(settled["revision"], preview_id, verified_linear_result())
    assert rereconcile.value.code == "invalid_transition"

    workspace = store.prepare_workspace_import(settled["revision"], **workspace_import_arguments())
    workspace_id = workspace["workspace_import"]["id"]
    settled = store.settle_operating_record(workspace["revision"], "workspace_import", workspace_id, "abandoned", "Old plan.")
    with pytest.raises(OperatingError) as reimport:
        store.begin_workspace_import_apply(settled["revision"], workspace_id, workspace_import_arguments()["destination_snapshot"])
    assert reimport.value.code == "invalid_transition"


def test_unknown_abandon_freezes_later_operation_receipts(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    wrong = native_operation_read_back(arguments, "linear-eng-38-checkout")
    wrong["observed_target_id"] = None
    unknown = store.record_native_reconciliation_operation(approved["revision"], native_id, "linear-eng-38-checkout", wrong)
    proof = {"operation_id": "linear-eng-38-checkout", "read_back": {"observed_at": "2026-08-07T15:20:00Z", "observed_target_id": "ENG-38", "values": {"labels": ["Improvement"]}, "error": None}}
    settled = store.settle_operating_record(unknown["revision"], "native_reconciliation", native_id, "abandoned", "Never landed.", observations=[proof])

    with pytest.raises(OperatingError) as late:
        store.record_native_reconciliation_operation(
            settled["revision"], native_id, "linear-eng-38-checkout",
            native_operation_read_back(arguments, "linear-eng-38-checkout", observed_at="2026-08-07T15:15:00Z"),
        )
    assert late.value.code == "invalid_transition"


def test_a_record_cannot_supersede_itself(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    with pytest.raises(OperatingError) as error:
        store.settle_operating_record(prepared["revision"], "native_reconciliation", native_id, "abandoned", "x", superseded_by=native_id)
    assert error.value.code == "invalid_settlement"


def _approved_workspace_import(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = workspace_import_arguments()
    arguments["destination_snapshot"]["projects"][0]["name"] = "Example Project"
    arguments["proposal"]["projects"][0]["name"] = "Example Project"
    prepared = store.prepare_workspace_import(0, **arguments)
    workspace_id = prepared["workspace_import"]["id"]
    approved = store.begin_workspace_import_apply(
        prepared["revision"], workspace_id, arguments["destination_snapshot"]
    )
    return store, arguments, workspace_id, approved


def _workspace_result(observed_at):
    read_back = workspace_import_read_back()
    read_back["observed_at"] = observed_at
    read_back["projects"][0]["name"] = "Example Project"
    return read_back


def _workspace_before_state(observed_at):
    return {**_workspace_result(observed_at), "projects": _workspace_result(observed_at)["projects"][:1], "issues": []}


def _abandon_workspace(store, revision, workspace_id, read_back=None):
    return store.settle_operating_record(
        revision, "workspace_import", workspace_id, "abandoned", "No longer wanted.", provider_read_back=read_back
    )


def test_approved_workspace_import_reaches_abandoned_only_through_read_back_evidence(tmp_path):
    store, _, workspace_id, approved = _approved_workspace_import(tmp_path)
    proof = _workspace_before_state("2026-08-07T01:55:00Z")
    for evidence, code in [(None, "invalid_transition"), (proof, "invalid_settlement")]:
        with pytest.raises(OperatingError) as rejected:
            _abandon_workspace(store, approved["revision"], workspace_id, evidence)
        assert rejected.value.code == code
    assert store.read_compact()["workspace_imports"][0]["status"] == "approved"

    unknown = store.reconcile_workspace_import(
        approved["revision"], workspace_id, _workspace_before_state("2026-08-07T01:50:00Z")
    )
    assert store.read_compact()["workspace_imports"][0]["status"] == "unknown"
    settled = _abandon_workspace(store, unknown["revision"], workspace_id, proof)

    record = settled["workspace_import"]
    assert record["status"] == "abandoned"
    assert record["settlement"]["prior_status"] == "unknown"
    assert record["settlement"]["evidence"] == [
        {"classification": "before", "read_back": {**proof, "observed_at": "2026-08-07T01:55:00+00:00"}}
    ]
    assert store.read_compact()["workspace_imports"] == []


@pytest.mark.parametrize(
    "change, code",
    [
        (None, "observation_required"),
        ({"observed_at": "2026-08-07T01:50:00Z"}, "stale_read_back"),
        ({"error": "Linear read failed."}, "observation_inconclusive"),
        ({"projects": []}, "observation_inconclusive"),
        ({"projects": _workspace_result("2026-08-07T01:55:00Z")["projects"]}, "observation_inconclusive"),
        ({"issues": _workspace_result("2026-08-07T01:55:00Z")["issues"][:1]}, "observation_inconclusive"),
        (_workspace_result("2026-08-07T01:55:00Z"), "record_as_applied"),
        ({"issue": None}, "invalid_workspace_read_back"),
    ],
    ids=[
        "missing", "stale", "failed", "reused_project_missing", "project_landed", "issue_landed", "all_landed",
        "wrong_shape",
    ],
)
def test_unknown_workspace_import_stays_unknown_without_exact_before_state(tmp_path, change, code):
    store, _, workspace_id, approved = _approved_workspace_import(tmp_path)
    failed_read = {"observed_at": "2026-08-07T01:50:00Z", "projects": [], "issues": [], "error": "timeout"}
    unknown = store.reconcile_workspace_import(approved["revision"], workspace_id, failed_read)
    read_back = None if change is None else {**_workspace_before_state("2026-08-07T01:55:00Z"), **change}

    with pytest.raises(OperatingError) as rejected:
        _abandon_workspace(store, unknown["revision"], workspace_id, read_back)

    assert rejected.value.code == code
    assert store.read_compact()["workspace_imports"][0]["status"] == "unknown"


def test_prepared_change_settlement_rejects_a_read_older_than_its_approval(tmp_path):
    store, arguments = prepared_store(tmp_path)
    prepared = store.prepare_context_promotion(0, **arguments)
    preview_id = prepared["preview"]["id"]
    approved = store.begin_context_promotion_apply(prepared["revision"], preview_id, empty_linear_snapshot())
    before_approval = {"observed_at": "2026-08-06T20:00:00Z", "project": None, "issue": None, "error": None}
    unknown = store.reconcile_context_promotion(approved["revision"], preview_id, before_approval)

    with pytest.raises(OperatingError) as rejected:
        store.settle_operating_record(
            unknown["revision"], "prepared_change", preview_id, "abandoned", "Never landed.",
            provider_read_back={**before_approval, "observed_at": "2026-08-06T20:30:00Z"},
        )

    assert rejected.value.code == "stale_read_back"
    assert store.read_compact()["previews"][0]["status"] == "unknown"


def _native_before_state(operation, observed_at="2026-08-07T15:20:00Z"):
    return {
        "operation_id": operation["id"],
        "read_back": {
            "observed_at": observed_at,
            "observed_target_id": operation["target"]["id"],
            "values": deepcopy(operation["before"]),
            "error": None,
        },
    }


def test_abandoned_native_change_can_be_prepared_and_applied_as_a_new_record(tmp_path):
    store, arguments, first = _prepared_native(tmp_path)
    first_id = first["native_reconciliation"]["id"]
    settled = store.settle_operating_record(
        first["revision"], "native_reconciliation", first_id, "abandoned", "Not now."
    )
    with pytest.raises(OperatingError) as stale:
        store.prepare_native_reconciliation(first["revision"], **arguments)
    assert stale.value.code == "revision_conflict"

    fresh = store.prepare_native_reconciliation(settled["revision"], **arguments)
    replayed = store.prepare_native_reconciliation(settled["revision"], **arguments)

    fresh_id = fresh["native_reconciliation"]["id"]
    assert fresh_id != first_id
    assert fresh["native_reconciliation"]["application"] is None
    assert (replayed["duplicate"], replayed["native_reconciliation"]["id"]) == (True, fresh_id)
    attention = store.read_compact()["native_reconciliations"]
    assert [(entry["id"], entry["status"]) for entry in attention] == [(fresh_id, "prepared")]
    approved = _approve(store, arguments, fresh)
    applied = store.record_native_reconciliation_operation(
        approved["revision"], fresh_id, "linear-eng-38-checkout",
        native_operation_read_back(arguments, "linear-eng-38-checkout"),
    )
    assert applied["native_reconciliation"]["status"] == "applied"
    assert store.read(native_reconciliation_id=first_id)["native_reconciliations"][0]["status"] == "abandoned"


def test_abandoned_prepared_change_can_be_prepared_again_more_than_once(tmp_path):
    store, arguments = prepared_store(tmp_path)
    current = store.prepare_context_promotion(0, **arguments)
    preview_ids = {current["preview"]["id"]}
    for _ in range(2):
        settled = store.settle_operating_record(
            current["revision"], "prepared_change", current["preview"]["id"], "abandoned", "Not now."
        )
        current = store.prepare_context_promotion(settled["revision"], **arguments)
        assert current["preview"]["status"] == "prepared"
        preview_ids.add(current["preview"]["id"])
    assert len(preview_ids) == 3

    preview_id = current["preview"]["id"]
    approved = store.begin_context_promotion_apply(current["revision"], preview_id, empty_linear_snapshot())
    applied = store.reconcile_context_promotion(approved["revision"], preview_id, verified_linear_result())
    assert applied["preview"]["status"] == "applied"


def _reprepared_workspace_import(tmp_path):
    store, arguments, first_id, approved = _approved_workspace_import(tmp_path)
    unknown = store.reconcile_workspace_import(
        approved["revision"], first_id, _workspace_before_state("2026-08-07T01:50:00Z")
    )
    settled = _abandon_workspace(
        store, unknown["revision"], first_id, _workspace_before_state("2026-08-07T01:55:00Z")
    )
    fresh = store.prepare_workspace_import(settled["revision"], **arguments)
    return store, arguments["destination_snapshot"], first_id, fresh


def test_abandoned_workspace_import_can_be_prepared_and_applied_as_a_new_record(tmp_path):
    store, snapshot, first_id, fresh = _reprepared_workspace_import(tmp_path)
    fresh_id = fresh["workspace_import"]["id"]
    assert fresh_id != first_id
    assert fresh["workspace_import"]["status"] == "prepared"
    approved = store.begin_workspace_import_apply(
        fresh["revision"], fresh_id, {**snapshot, "observed_at": "2026-08-07T02:00:00Z"}
    )
    applied = store.reconcile_workspace_import(
        approved["revision"], fresh_id, _workspace_result("2026-08-07T02:05:00Z")
    )
    assert applied["workspace_import"]["status"] == "applied"


def test_new_native_record_cannot_reuse_the_settled_approval_or_its_evidence(tmp_path):
    store, arguments, first = _prepared_native(tmp_path)
    first_id = first["native_reconciliation"]["id"]
    operation = arguments["operations"][0]
    approved = _approve(store, arguments, first)
    failed = {**native_operation_read_back(arguments, operation["id"]), "error": "timeout"}
    unknown = store.record_native_reconciliation_operation(approved["revision"], first_id, operation["id"], failed)
    settled = store.settle_operating_record(
        unknown["revision"], "native_reconciliation", first_id, "abandoned", "Never landed.",
        observations=[_native_before_state(operation)],
    )
    fresh = store.prepare_native_reconciliation(settled["revision"], **arguments)
    fresh_id = fresh["native_reconciliation"]["id"]

    def begin(approved_id, observed_at):
        return store.begin_native_reconciliation_apply(
            fresh["revision"], fresh_id, approved_id, fresh["native_reconciliation"]["manifest_hash"],
            [{**source, "observed_at": observed_at} for source in arguments["source_versions"]],
            [{**entry, "observed_at": observed_at} for entry in native_target_observations(arguments)],
        )

    for approved_id, observed_at, code in [
        (first_id, "2026-08-07T15:25:00Z", "invalid_transition"),
        (fresh_id, "2026-08-07T15:05:00Z", "stale_read_back"),
    ]:
        with pytest.raises(OperatingError) as rejected:
            begin(approved_id, observed_at)
        assert rejected.value.code == code
        assert store.read_compact()["native_reconciliations"][0]["status"] == "prepared"
    assert begin(fresh_id, "2026-08-07T15:25:00Z")["native_reconciliation"]["status"] == "approved"


def test_new_prepared_change_cannot_reuse_the_superseded_record_snapshot(tmp_path):
    store, arguments = prepared_store(tmp_path)
    first = store.prepare_context_promotion(0, **arguments)
    first_id = first["preview"]["id"]
    approved = store.begin_context_promotion_apply(first["revision"], first_id, empty_linear_snapshot())
    landed = verified_linear_result()
    landed["issue"]["description"] = "Edited after it landed."
    unknown = store.reconcile_context_promotion(approved["revision"], first_id, landed)
    settled = store.settle_operating_record(
        unknown["revision"], "prepared_change", first_id, "superseded", "Edited by its owner.",
        provider_read_back={**landed, "observed_at": "2026-08-06T21:05:00Z"},
    )
    fresh = store.prepare_context_promotion(settled["revision"], **arguments)

    with pytest.raises(OperatingError) as rejected:
        store.begin_context_promotion_apply(fresh["revision"], fresh["preview"]["id"], empty_linear_snapshot())
    assert rejected.value.code == "stale_read_back"


def test_new_workspace_import_cannot_reuse_the_abandoned_record_snapshot(tmp_path):
    store, snapshot, _, fresh = _reprepared_workspace_import(tmp_path)

    with pytest.raises(OperatingError) as rejected:
        store.begin_workspace_import_apply(fresh["revision"], fresh["workspace_import"]["id"], snapshot)
    assert rejected.value.code == "stale_read_back"


def test_unknown_native_reconciliation_needs_proof_for_pending_operations_too(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    first = arguments["operations"][0]
    target = {"id": "ENG-40", "url": "https://linear.app/example-team/issue/ENG-40/example-issue"}
    independent = {**deepcopy(first), "id": "linear-eng-40-checkout", "target": target}
    arguments["operations"].append(independent)
    prepared = store.prepare_native_reconciliation(0, **arguments)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    failed = {**native_operation_read_back(arguments, first["id"]), "error": "timeout"}
    unknown = store.record_native_reconciliation_operation(approved["revision"], native_id, first["id"], failed)
    outcomes = [entry["outcome"] for entry in unknown["native_reconciliation"]["application"]["operations"]]
    assert outcomes == ["unknown", "pending"]
    proofs = [_native_before_state(first), _native_before_state(independent)]

    with pytest.raises(OperatingError) as missing:
        store.settle_operating_record(
            unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.", observations=proofs[:1]
        )
    assert missing.value.code == "observation_required"
    assert independent["id"] in str(missing.value)

    settled = store.settle_operating_record(
        unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.", observations=proofs
    )
    assert len(settled["native_reconciliation"]["settlement"]["evidence"]) == 2


def test_legacy_abandonment_without_evidence_does_not_allow_a_new_record(tmp_path):
    store, arguments, first = _prepared_native(tmp_path)
    first_id = first["native_reconciliation"]["id"]
    approved = _approve(store, arguments, first)
    settled = store.settle_operating_record(
        approved["revision"], "native_reconciliation", first_id, "abandoned", "Old.",
        observations=[_native_before_state(arguments["operations"][0])],
    )
    with sqlite3.connect(store.database_path) as connection:
        connection.execute("UPDATE operating_settlements SET evidence = '[]'")

    again = store.prepare_native_reconciliation(settled["revision"], **arguments)

    assert (again["duplicate"], again["native_reconciliation"]["id"]) == (True, first_id)
    assert again["native_reconciliation"]["status"] == "abandoned"


def test_abandoning_needs_proof_newer_than_the_dependency_a_pending_operation_waited_on(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    first = arguments["operations"][0]
    independent = {
        **deepcopy(first),
        "id": "linear-eng-40-checkout",
        "target": {"id": "ENG-40", "url": "https://linear.app/example-team/issue/ENG-40/example-issue"},
    }
    dependent = {
        **deepcopy(first),
        "id": "linear-eng-41-checkout",
        "target": {"id": "ENG-41", "url": "https://linear.app/example-team/issue/ENG-41/example-issue"},
        "depends_on": [first["id"]],
    }
    arguments["operations"] += [independent, dependent]
    prepared = store.prepare_native_reconciliation(0, **arguments)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    applied = store.record_native_reconciliation_operation(
        approved["revision"], native_id, first["id"], native_operation_read_back(arguments, first["id"])
    )
    failed = {
        **native_operation_read_back(arguments, independent["id"], observed_at="2026-08-07T15:11:00Z"),
        "error": "timeout",
    }
    unknown = store.record_native_reconciliation_operation(applied["revision"], native_id, independent["id"], failed)
    read_before_dependency_finished = _native_before_state(dependent, observed_at="2026-08-07T15:06:00Z")

    with pytest.raises(OperatingError) as stale:
        store.settle_operating_record(
            unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.",
            observations=[_native_before_state(independent), read_before_dependency_finished],
        )
    assert stale.value.code == "stale_read_back"

    settled = store.settle_operating_record(
        unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.",
        observations=[_native_before_state(independent), _native_before_state(dependent)],
    )
    assert settled["native_reconciliation"]["status"] == "abandoned"


def test_approved_native_reconciliation_whose_target_moved_on_is_superseded_with_proof(tmp_path):
    store, arguments, prepared = _prepared_native(tmp_path)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    moved_on = _native_before_state(arguments["operations"][0])
    moved_on["read_back"]["values"] = {"labels": ["Bug"]}

    with pytest.raises(OperatingError) as not_before_state:
        store.settle_operating_record(
            approved["revision"], "native_reconciliation", native_id, "abandoned", "Changed elsewhere.",
            observations=[moved_on],
        )
    assert not_before_state.value.code == "observation_inconclusive"
    with pytest.raises(OperatingError) as no_proof:
        store.settle_operating_record(
            approved["revision"], "native_reconciliation", native_id, "superseded", "Changed elsewhere."
        )
    assert no_proof.value.code == "observation_required"

    settled = store.settle_operating_record(
        approved["revision"], "native_reconciliation", native_id, "superseded", "Changed elsewhere.",
        observations=[moved_on],
    )
    assert settled["native_reconciliation"]["status"] == "superseded"
    assert settled["native_reconciliation"]["settlement"]["prior_status"] == "approved"


def test_abandoning_needs_proof_newer_than_every_read_the_record_retains(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    first = arguments["operations"][0]
    second = {
        **deepcopy(first),
        "id": "linear-eng-40-checkout",
        "target": {"id": "ENG-40", "url": "https://linear.app/example-team/issue/ENG-40/example-issue"},
        "depends_on": [first["id"]],
    }
    third = {
        **deepcopy(first),
        "id": "linear-eng-41-checkout",
        "target": {"id": "ENG-41", "url": "https://linear.app/example-team/issue/ENG-41/example-issue"},
        "depends_on": [second["id"]],
    }
    arguments["operations"] += [second, third]
    prepared = store.prepare_native_reconciliation(0, **arguments)
    native_id = prepared["native_reconciliation"]["id"]
    approved = _approve(store, arguments, prepared)
    failed = {**native_operation_read_back(arguments, first["id"], observed_at="2026-08-07T15:11:00Z"), "error": "timeout"}
    unknown = store.record_native_reconciliation_operation(approved["revision"], native_id, first["id"], failed)
    fresh = [_native_before_state(first), _native_before_state(second)]
    read_before_the_first_result = _native_before_state(third, observed_at="2026-08-07T15:06:00Z")

    with pytest.raises(OperatingError) as stale:
        store.settle_operating_record(
            unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.",
            observations=[*fresh, read_before_the_first_result],
        )
    assert stale.value.code == "stale_read_back"

    settled = store.settle_operating_record(
        unknown["revision"], "native_reconciliation", native_id, "abandoned", "Old.",
        observations=[*fresh, _native_before_state(third)],
    )
    assert settled["native_reconciliation"]["status"] == "abandoned"


def test_abandoning_an_approved_record_needs_proof_newer_than_its_whole_approval(tmp_path):
    store = OperatingStore(tmp_path / "merlin.sqlite3")
    arguments = checkout_reconciliation_arguments()
    first = arguments["operations"][0]
    second = {
        **deepcopy(first),
        "id": "linear-eng-40-checkout",
        "target": {"id": "ENG-40", "url": "https://linear.app/example-team/issue/ENG-40/example-issue"},
        "depends_on": [first["id"]],
    }
    arguments["operations"].append(second)
    prepared = store.prepare_native_reconciliation(0, **arguments)
    native_id = prepared["native_reconciliation"]["id"]
    observations = native_target_observations(arguments)
    observations[0]["observed_at"] = "2026-08-07T15:08:00Z"
    fresh_versions = deepcopy(arguments["source_versions"])
    for source in fresh_versions:
        source["observed_at"] = "2026-08-07T15:05:00Z"
    approved = store.begin_native_reconciliation_apply(
        prepared["revision"], native_id, native_id, prepared["native_reconciliation"]["manifest_hash"],
        fresh_versions, observations,
    )
    read_before_approval_finished = _native_before_state(second, observed_at="2026-08-07T15:06:00Z")

    with pytest.raises(OperatingError) as stale:
        store.settle_operating_record(
            approved["revision"], "native_reconciliation", native_id, "abandoned", "Old.",
            observations=[_native_before_state(first), read_before_approval_finished],
        )
    assert stale.value.code == "stale_read_back"

