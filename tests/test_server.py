"""Live stdio contract tests for the local Merlin MCP server."""

from __future__ import annotations

from copy import deepcopy
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult, Tool, ToolAnnotations

from merlin_server import server as server_module
from merlin_server.schema import COVERAGE_FIELDS
from merlin_server.store import MerlinStore


NOW = datetime(2026, 7, 27, 16, 0, tzinfo=timezone.utc).isoformat()


def merlin_reference(name: str) -> str:
    return (Path(__file__).parents[1] / "skills" / "merlin" / "references" / f"{name}.md").read_text()


def _install_mcp_legacy_test_alias(model, legacy_name: str, current_name: str) -> None:
    """Keep protocol-contract tests portable across MCP Python field renames."""
    fields = getattr(model, "model_fields", {})
    if legacy_name not in fields and current_name in fields:
        setattr(
            model,
            legacy_name,
            property(lambda instance, name=current_name: getattr(instance, name)),
        )


for _model, _legacy_name, _current_name in (
    (CallToolResult, "structuredContent", "structured_content"),
    (CallToolResult, "isError", "is_error"),
    (Tool, "inputSchema", "input_schema"),
    (ToolAnnotations, "readOnlyHint", "read_only_hint"),
    (ToolAnnotations, "openWorldHint", "open_world_hint"),
    (ToolAnnotations, "destructiveHint", "destructive_hint"),
):
    _install_mcp_legacy_test_alias(_model, _legacy_name, _current_name)


def complete_coverage() -> dict:
    return {
        source: {"status": "success", "scanned_at": NOW, "query_scope": "daily"}
        for source in ("calendar", "gmail", "slack")
    }


def linear_coverage() -> dict:
    return {
        source: {"status": "success", "scanned_at": NOW, "query_scope": "daily"}
        for source in ("linear", "calendar", "gmail", "slack")
    }


def empty_compact_operating_state() -> dict:
    return {
        "view": "compact",
        "revision": 0,
        "counts": {
            "sources": 0,
            "mandates": 0,
            "previews": 0,
            "workspace_imports": 0,
            "native_reconciliations": 0,
        },
        "previews": [],
        "workspace_imports": [],
        "native_reconciliations": [],
    }


def candidate() -> dict:
    return {
        "subject_key": "gmail:thread:t1",
        "material_facts": {"request": "Verify the sign-in", "deadline": "2026-07-28"},
        "title": "Verify the sign-in",
        "why_now": "The request is waiting for confirmation.",
        "next_action": "Open the sign-in email and verify the account.",
        "source_refs": [{"source": "gmail", "id": "t1", "label": "Sign-in thread"}],
    }


def workspace_import_arguments() -> dict:
    return {
        "base_revision": 0,
        "sources": [
            {
                "system": "jira",
                "locator": "https://example.atlassian.net/jira/software/projects/EP/boards/369",
                "version": "one-issue:v1",
                "observed_at": "2026-08-07T01:40:00Z",
            }
        ],
        "destination_snapshot": {
            "observed_at": "2026-08-07T01:41:00Z",
            "team": {"id": "team-1", "key": "ENG", "name": "Example"},
            "labels": [{"id": "label-experiment", "name": "Experiment"}],
            "projects": [],
            "issues": [],
        },
        "proposal": {
            "title": "Import one product-work slice",
            "summary": "Prepare one bounded Jira-to-Linear import preview.",
            "consequence": "Creates one Linear project and one issue if separately approved later.",
            "operating_principles": ["Ship smaller slices with tighter evidence loops."],
            "exclusions": ["Do not copy personal meeting context."],
            "projects": [
                {
                    "name": "AI Learning Experiences",
                    "summary": "Small, measured learning-format experiments.",
                    "description": "Coordinate AI learning-format product experiments.",
                    "action": "create",
                    "existing_project_id": None,
                    "issues": [
                        {
                            "source_key": "EP-1",
                            "source_url": "https://example.atlassian.net/browse/EP-1",
                            "title": "AI learning experiment",
                            "description_label": "Experiment",
                            "description": "Source: EP-1. Jira remains the historical source.",
                            "source_status": "Idea",
                            "target_status": "Backlog",
                            "priority": 0,
                            "assignee": None,
                            "due_date": None,
                            "decision_note": None,
                            "action": "create",
                        }
                    ],
                }
            ],
        },
    }


def workspace_import_read_back() -> dict:
    return {
        "observed_at": "2026-08-07T01:50:00Z",
        "projects": [
            {
                "id": "project-456",
                "name": "AI Learning Experiences",
                "url": "https://linear.app/example-team/project/project-456",
                "team_id": "team-1",
            }
        ],
        "issues": [
            {
                "id": "issue-1",
                "identifier": "ENG-7",
                "title": "AI learning experiment",
                "description": "Source: EP-1. Jira remains the historical source.",
                "url": "https://linear.app/example-team/issue/ENG-7/ai-learning-experiment",
                "project_id": "project-456",
                "team_id": "team-1",
                "status": "Backlog",
                "priority": 0,
                "assignee": None,
                "due_date": None,
                "labels": ["Experiment"],
            }
        ],
        "error": None,
    }


def native_reconciliation_arguments() -> dict:
    return {
        "base_revision": 0,
        "source_versions": [
            {
                "system": "linear",
                "locator": "https://linear.app/example-team/project/onboarding-flow",
                "version": "project:v1",
                "observed_at": "2026-08-07T15:00:00Z",
            }
        ],
        "coverage": [
            {
                "source": "linear",
                "status": "complete",
                "connector_state": "available",
                "permission_state": "sufficient",
                "authority_state": "authorized",
                "query_boundary": "Onboarding Flow project",
                "found_count": 1,
                "read_count": 1,
                "substitution": None,
                "error": None,
            }
        ],
        "proposal": {
            "title": "Reconcile Onboarding Flow",
            "summary": "Refresh the managed Linear project brief.",
            "consequence": "Updates one supervised Linear project brief.",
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
                "before": {"summary": "Old", "description": "Human context."},
                "after": {
                    "summary": "Current",
                    "description": (
                        "Human context.\n\n<!-- merlin:brief:start -->\n"
                        "Outcome: Ship.\nNow: Reconcile.\nHolds: None.\n"
                        "Success: Shared truth.\nSources: Linear.\n"
                        "<!-- merlin:brief:end -->"
                    ),
                },
                "depends_on": [],
                "risk": "high",
                "consequence": "Changes the shared Linear project brief.",
            }
        ],
    }


def promotion_arguments(transcript: Path) -> dict:
    return {
        "base_revision": 0,
        "source": {
            "kind": "direct_file",
            "locator": str(transcript),
            "occurred_at": "2026-08-06T12:00:00-06:00",
            "sharing_scope": "private",
        },
        "mandate": {
            "key": "onboarding-flow-aug-10-demo",
            "outcome": "Prepare the August 10 Onboarding Flow product-team demo packet.",
            "scope": "August 6 transcript and current Onboarding Flow project evidence only.",
            "authority": "Read approved sources; prepare shared writes; do not create Jira work.",
            "completion": "Verified packet plus read-back of approved Linear and GitHub reconciliation.",
            "stop_conditions": "Conflict, stale authority, failed verification, or scope expansion.",
        },
        "candidate": {
            "kind": "commitment",
            "title": "Prepare August 10 Onboarding Flow product-team demo",
            "summary": "Sam asked Alex to present Onboarding Flow on August 10 and Alex accepted.",
            "owner": "owner@example.com",
            "due_date": "2026-08-10",
            "project_scope": "example-app",
            "evidence_locator": "transcript.txt:1739-1763",
        },
        "destination": {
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
        },
    }


def empty_linear_snapshot() -> dict:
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


def verified_linear_read_back() -> dict:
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
            "description": (
                "Prepare the evidence-backed product-team demo described in the approved handoff.\n\n"
                "Deliverable: `runs/qa/product-team-onboarding-flow-demo-2026-08-10.md`"
            ),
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


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_prepared_context_survives_fresh_stdio_session_without_becoming_attention(tmp_path):
    context = {
        "assessment_version": "issue-preparation/v1",
        "eligibility_basis": "unassigned_active_project",
        "assessment_status": "ready",
        "essential_context": "An owner decision is still needed; the old audit was closed by acceptance.",
        "decision_qualifiers": ["Spend controls remain unverified until broader beta."],
        "next_action": "Prepare the publication options for the owner.",
        "material_facts": {"remaining_obligation": "Owner chooses publication behavior"},
        "assessed_at": datetime.now(timezone.utc).isoformat(),
        "source_refs": [{"source": "linear", "id": "fixture-issue"}],
        "source_versions": [{"source": "linear", "id": "fixture-issue", "version": "v2"}],
    }
    async with merlin_session(tmp_path) as producer:
        malformed = await producer.call_tool("save_prepared_context", {
            "base_revision": 0, "subject_key": "linear:issue:fixture-issue",
            "context": {**context, "material_facts": {"observed_at": context["assessed_at"]}},
        })
        assert result_is_error(malformed)
        saved = await producer.call_tool("save_prepared_context", {
            "base_revision": 0, "subject_key": "linear:issue:fixture-issue", "context": context,
        })
        assert not result_is_error(saved), saved.content
    async with merlin_session(tmp_path) as consumer:
        exact = await consumer.call_tool("read_merlin", {
            "scope": "preparation", "subject_key": "linear:issue:fixture-issue",
        })
        brief = await consumer.call_tool("read_merlin", {})
        inventory = await consumer.call_tool("read_merlin", {"scope": "preparation"})
        invalid_scope = await consumer.call_tool("read_merlin", {"subject_key": "linear:issue:fixture-issue"})
    assert not result_is_error(exact)
    assert result_structured_content(exact)["prepared_context"] == context
    assert result_structured_content(exact)["time_expired"] is False
    assert result_structured_content(brief)["attention_items"] == []
    assert result_structured_content(inventory)["prepared_items"][0]["subject_key"] == "linear:issue:fixture-issue"
    assert "essential_context" not in result_structured_content(inventory)["prepared_items"][0]
    assert result_is_error(invalid_scope)


def result_is_error(result) -> bool:
    return getattr(result, "is_error", getattr(result, "isError", False))


def result_structured_content(result) -> dict:
    content = getattr(result, "structured_content", None)
    return content if content is not None else result.structuredContent


def tool_input_schema(tool) -> dict:
    schema = getattr(tool, "input_schema", None)
    return schema if schema is not None else tool.inputSchema


@asynccontextmanager
async def merlin_session(state_dir, *, without_site_packages: bool = False):
    args = ["-m", "merlin_server.server"]
    if without_site_packages:
        args.insert(0, "-S")
    parameters = StdioServerParameters(
        command="python3",
        args=args,
        env={**os.environ, "MERLIN_STATE_DIR": str(state_dir)},
    )
    async with stdio_client(parameters) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session


def test_initialize_advertises_only_the_tools_capability() -> None:
    result = server_module._dispatch("initialize", {})

    assert result["capabilities"] == {"tools": {"listChanged": False}}


def test_refresh_instructions_name_every_accepted_coverage_field() -> None:
    description = next(tool for tool in server_module.TOOLS if tool["name"] == "commit_refresh")["description"]
    skill = merlin_reference("refresh")

    for field in COVERAGE_FIELDS:
        assert f"`{field}`" in description
        assert f"`{field}`" in skill


@pytest.mark.anyio
async def test_stdio_server_initializes_and_exposes_the_merlin_tools(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = (await session.list_tools()).tools

    assert [tool.name for tool in tools] == [
        "read_merlin",
        "commit_refresh",
        "set_item_state",
        "save_working_record",
        "save_prepared_context",
        "set_key_document",
        "set_user_config",
        "record_backup_receipt",
        "mark_key_documents_prompted",
        "verify_key_documents",
        "read_merlin_operating_state",
        "prepare_context_promotion",
        "prepare_workspace_import",
        "begin_workspace_import_apply",
        "reconcile_workspace_import",
        "begin_context_promotion_apply",
        "reconcile_context_promotion",
        "prepare_native_reconciliation",
        "begin_native_reconciliation_apply",
        "record_native_reconciliation_operation",
        "settle_operating_record",
    ]


@pytest.mark.anyio
async def test_stdio_server_initializes_without_third_party_python_packages(tmp_path) -> None:
    async with merlin_session(tmp_path, without_site_packages=True) as session:
        tools = (await session.list_tools()).tools

    assert [tool.name for tool in tools] == [
        "read_merlin",
        "commit_refresh",
        "set_item_state",
        "save_working_record",
        "save_prepared_context",
        "set_key_document",
        "set_user_config",
        "record_backup_receipt",
        "mark_key_documents_prompted",
        "verify_key_documents",
        "read_merlin_operating_state",
        "prepare_context_promotion",
        "prepare_workspace_import",
        "begin_workspace_import_apply",
        "reconcile_workspace_import",
        "begin_context_promotion_apply",
        "reconcile_context_promotion",
        "prepare_native_reconciliation",
        "begin_native_reconciliation_apply",
        "record_native_reconciliation_operation",
        "settle_operating_record",
    ]


@pytest.mark.anyio
async def test_tool_annotations_distinguish_reading_from_local_non_destructive_writes(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    assert tools["read_merlin"].annotations.readOnlyHint is True
    operating_read = tools["read_merlin_operating_state"].annotations
    assert operating_read.readOnlyHint is True
    assert operating_read.openWorldHint is False
    assert operating_read.destructiveHint is False
    operating_schema = tools["read_merlin_operating_state"].inputSchema
    assert operating_schema["additionalProperties"] is False
    assert operating_schema["properties"]["view"] == {
        "type": "string",
        "enum": ["full", "compact"],
        "default": "compact",
    }
    assert set(operating_schema["properties"]) == {
        "view",
        "preview_id",
        "workspace_import_id",
        "native_reconciliation_id",
    }
    promotion = tools["prepare_context_promotion"].annotations
    assert promotion.readOnlyHint is False
    assert promotion.openWorldHint is False
    assert promotion.destructiveHint is False
    workspace_import = tools["prepare_workspace_import"].annotations
    assert workspace_import.readOnlyHint is False
    assert workspace_import.openWorldHint is False
    assert workspace_import.destructiveHint is False
    for name in (
        "begin_context_promotion_apply",
        "reconcile_context_promotion",
        "begin_workspace_import_apply",
        "reconcile_workspace_import",
        "prepare_native_reconciliation",
        "begin_native_reconciliation_apply",
        "record_native_reconciliation_operation",
        "settle_operating_record",
    ):
        application = tools[name].annotations
        assert application.readOnlyHint is False
        assert application.openWorldHint is False
        assert application.destructiveHint is False
    for name in ("commit_refresh", "set_item_state", "save_working_record", "set_key_document", "set_user_config", "mark_key_documents_prompted", "verify_key_documents"):
        annotations = tools[name].annotations
        assert annotations.readOnlyHint is False
        assert annotations.openWorldHint is False
        assert annotations.destructiveHint is False


@pytest.mark.anyio
async def test_prepare_context_promotion_advertises_its_complete_nested_contract(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    schema = tools["prepare_context_promotion"].inputSchema
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == {"base_revision", "source", "mandate", "candidate", "destination"}
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["properties"]["base_revision"] == {"type": "integer", "minimum": 0}

    expected_objects = {
        "source": {
            "kind": {
                "type": "string",
                "enum": ["direct_file", "codex_thread"],
                "minLength": 1,
                "maxLength": 500,
            },
            "locator": {"type": "string", "minLength": 1, "maxLength": 2048},
            "occurred_at": {"type": "string", "minLength": 1, "maxLength": 500, "format": "date-time"},
            "sharing_scope": {"type": "string", "enum": ["private", "shared"], "minLength": 1, "maxLength": 500},
        },
        "mandate": {
            "key": {"type": "string", "minLength": 1, "maxLength": 200},
            "outcome": {"type": "string", "minLength": 1, "maxLength": 2000},
            "scope": {"type": "string", "minLength": 1, "maxLength": 2000},
            "authority": {"type": "string", "minLength": 1, "maxLength": 2000},
            "completion": {"type": "string", "minLength": 1, "maxLength": 2000},
            "stop_conditions": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        "candidate": {
            "kind": {"type": "string", "enum": ["commitment"], "minLength": 1, "maxLength": 500},
            "title": {"type": "string", "minLength": 1, "maxLength": 500},
            "summary": {"type": "string", "minLength": 1, "maxLength": 2000},
            "owner": {"type": "string", "minLength": 1, "maxLength": 500},
            "due_date": {
                "anyOf": [
                    {"type": "string", "minLength": 1, "maxLength": 500, "format": "date"},
                    {"type": "null"},
                ]
            },
            "project_scope": {"type": "string", "minLength": 1, "maxLength": 500},
            "evidence_locator": {"type": "string", "minLength": 1, "maxLength": 1024},
        },
        "destination": {
            "system": {"type": "string", "enum": ["linear"], "minLength": 1, "maxLength": 500},
            "operation": {
                "type": "string",
                "enum": ["create_project_and_issue", "ensure_project_and_create_issue"],
                "minLength": 1,
                "maxLength": 500,
            },
            "target": {"type": "string", "minLength": 1, "maxLength": 500},
            "consequence": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        "payload": {
            "project_name": {"type": "string", "minLength": 1, "maxLength": 500},
            "issue_title": {"type": "string", "minLength": 1, "maxLength": 500},
            "description_label": {"type": "string", "minLength": 1, "maxLength": 500},
            "description": {"type": "string", "minLength": 1, "maxLength": 2000},
            "assignee": {
                "anyOf": [
                    {"type": "string", "minLength": 1, "maxLength": 500},
                    {"type": "null"},
                ]
            },
            "priority": {"type": "string", "minLength": 1, "maxLength": 500},
            "due_date": {
                "anyOf": [
                    {"type": "string", "minLength": 1, "maxLength": 500, "format": "date"},
                    {"type": "null"},
                ]
            },
            "artifact": {"type": "string", "minLength": 1, "maxLength": 1024},
        },
    }
    expected_objects["destination"]["payload"] = {
        "type": "object",
        "properties": expected_objects["payload"],
        "required": list(expected_objects["payload"]),
        "additionalProperties": False,
    }
    for name in ("source", "mandate", "candidate", "destination"):
        nested = schema["properties"][name]
        assert nested["type"] == "object"
        assert nested["additionalProperties"] is False
        assert set(nested["properties"]) == set(expected_objects[name])
        assert set(nested["required"]) == set(expected_objects[name])
        assert nested["properties"] == expected_objects[name]

    payload = schema["properties"]["destination"]["properties"]["payload"]
    assert payload["type"] == "object"
    assert payload["additionalProperties"] is False
    assert set(payload["properties"]) == set(expected_objects["payload"])
    assert set(payload["required"]) == set(expected_objects["payload"])
    assert payload["properties"] == expected_objects["payload"]


@pytest.mark.anyio
async def test_apply_tools_advertise_closed_nested_contracts(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    begin = tools["begin_context_promotion_apply"].inputSchema
    assert begin["additionalProperties"] is False
    assert set(begin["required"]) == {"base_revision", "preview_id", "destination_snapshot"}
    snapshot = begin["properties"]["destination_snapshot"]
    assert snapshot["additionalProperties"] is False
    assert set(snapshot["required"]) == {
        "observed_at", "team", "labels", "assignee", "project_matches", "issue_matches"
    }
    assert snapshot["properties"]["labels"]["items"]["required"] == ["id", "name"]
    assert snapshot["properties"]["assignee"]["anyOf"][1] == {"type": "null"}
    assert "team_id" in snapshot["properties"]["project_matches"]["items"]["required"]

    reconcile = tools["reconcile_context_promotion"].inputSchema
    assert reconcile["additionalProperties"] is False
    assert set(reconcile["required"]) == {"base_revision", "preview_id", "read_back"}
    read_back = reconcile["properties"]["read_back"]
    assert read_back["additionalProperties"] is False
    assert set(read_back["required"]) == {"observed_at", "project", "issue", "error"}
    assert read_back["properties"]["project"]["anyOf"][1] == {"type": "null"}
    assert read_back["properties"]["issue"]["anyOf"][1] == {"type": "null"}
    issue_read_back = read_back["properties"]["issue"]["anyOf"][0]
    assert "description" in issue_read_back["required"]
    assert issue_read_back["properties"]["description"]["maxLength"] == 20_000
    assert issue_read_back["properties"]["labels"]["maxItems"] == 250

    workspace_reconcile = tools["reconcile_workspace_import"].inputSchema
    workspace_read_back = workspace_reconcile["properties"]["read_back"]
    workspace_issue = workspace_read_back["properties"]["issues"]["items"]
    assert workspace_issue["properties"]["description"]["maxLength"] == 20_000


@pytest.mark.anyio
async def test_native_reconciliation_tools_advertise_closed_contracts(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    prepare = tools["prepare_native_reconciliation"].inputSchema
    assert prepare["additionalProperties"] is False
    assert set(prepare["required"]) == {
        "base_revision", "source_versions", "coverage", "proposal", "operations"
    }
    operation = prepare["properties"]["operations"]["items"]
    assert operation["additionalProperties"] is False
    assert set(operation["required"]) == {
        "id", "provider", "action", "target", "before", "after", "depends_on", "risk", "consequence"
    }
    assert operation["properties"]["provider"]["enum"] == ["linear", "github"]
    assert operation["properties"]["before"]["properties"]["description"]["maxLength"] == 20_000
    labels = operation["properties"]["before"]["properties"]["labels"]
    assert labels["minItems"] == 1
    assert labels["maxItems"] == 2
    assert labels["uniqueItems"] is True
    assert operation["properties"]["consequence"]["maxLength"] == 2_000

    begin = tools["begin_native_reconciliation_apply"].inputSchema
    assert begin["additionalProperties"] is False
    assert set(begin["required"]) == {
        "base_revision", "native_reconciliation_id", "approved_native_reconciliation_id",
        "manifest_hash", "source_versions", "target_observations"
    }

    record = tools["record_native_reconciliation_operation"].inputSchema
    assert record["additionalProperties"] is False
    assert set(record["required"]) == {
        "base_revision", "native_reconciliation_id", "operation_id", "read_back"
    }
    assert record["properties"]["read_back"]["additionalProperties"] is False

    settle = tools["settle_operating_record"].inputSchema
    assert settle["additionalProperties"] is False
    assert settle["properties"]["resolution"]["enum"] == [
        "abandoned",
        "superseded",
    ]
    provider_read_back = settle["properties"]["provider_read_back"]["anyOf"][0]
    assert provider_read_back["additionalProperties"] is False
    assert provider_read_back["properties"]["issue"]["anyOf"][0]["properties"][
        "description"
    ]["maxLength"] == 20_000


@pytest.mark.anyio
async def test_native_reconciliation_mcp_flow_exposes_progress_in_attention(tmp_path) -> None:
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]
    fresh_versions = [dict(arguments["source_versions"][0], observed_at="2026-08-07T15:05:00Z")]
    observation = {
        "operation_id": operation["id"],
        "observed_at": "2026-08-07T15:05:00Z",
        "target": operation["target"],
        "values": operation["before"],
    }

    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_native_reconciliation", arguments)
        native = prepared.structuredContent["native_reconciliation"]
        approved = await session.call_tool(
            "begin_native_reconciliation_apply",
            {
                "base_revision": prepared.structuredContent["revision"],
                "native_reconciliation_id": native["id"],
                "approved_native_reconciliation_id": native["id"],
                "manifest_hash": native["manifest_hash"],
                "source_versions": fresh_versions,
                "target_observations": [observation],
            },
        )
        attention = await session.call_tool("read_merlin", {})
        applied = await session.call_tool(
            "record_native_reconciliation_operation",
            {
                "base_revision": approved.structuredContent["revision"],
                "native_reconciliation_id": native["id"],
                "operation_id": operation["id"],
                "read_back": {
                    "observed_at": "2026-08-07T15:10:00Z",
                    "observed_target_id": operation["target"]["id"],
                    "values": operation["after"],
                    "error": None,
                },
            },
        )
        finished = await session.call_tool("read_merlin", {})

    assert prepared.isError is False
    assert approved.structuredContent["native_reconciliation"]["status"] == "approved"
    assert attention.structuredContent["attention_items"][0] == {
        "attention_kind": "native_reconciliation",
        "item_id": f"native-reconciliation:{native['id']}",
        "record_id": native["id"],
        "title": "Reconcile Onboarding Flow",
        "why_now": "Updates one supervised Linear project brief.",
        "next_action": "Run the next approved native operation and record its read-back.",
        "status": "approved",
        "updated_at": approved.structuredContent["native_reconciliation"]["updated_at"],
        "actions": ["review"],
    }
    assert applied.structuredContent["native_reconciliation"]["status"] == "applied"
    assert finished.structuredContent["attention_items"] == []


@pytest.mark.anyio
async def test_attention_shows_only_the_latest_prepared_native_manifest(tmp_path) -> None:
    arguments = native_reconciliation_arguments()

    async with merlin_session(tmp_path) as session:
        original = await session.call_tool("prepare_native_reconciliation", arguments)
        refreshed_arguments = deepcopy(arguments)
        refreshed_arguments["base_revision"] = original.structuredContent["revision"]
        refreshed_arguments["source_versions"][0]["version"] = "project:v2"
        refreshed_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:05:00Z"
        refreshed = await session.call_tool(
            "prepare_native_reconciliation", refreshed_arguments
        )
        projection = await session.call_tool("read_merlin", {})

    native_items = [
        item
        for item in projection.structuredContent["attention_items"]
        if item["attention_kind"] == "native_reconciliation"
    ]
    assert len(native_items) == 1
    assert (
        native_items[0]["record_id"]
        == refreshed.structuredContent["native_reconciliation"]["id"]
    )


@pytest.mark.anyio
async def test_attention_never_hides_an_approved_native_manifest(tmp_path) -> None:
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]

    async with merlin_session(tmp_path) as session:
        original = await session.call_tool("prepare_native_reconciliation", arguments)
        refreshed_arguments = deepcopy(arguments)
        refreshed_arguments["base_revision"] = original.structuredContent["revision"]
        refreshed_arguments["source_versions"][0]["version"] = "project:v2"
        refreshed_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:05:00Z"
        refreshed = await session.call_tool(
            "prepare_native_reconciliation", refreshed_arguments
        )
        approved = await session.call_tool(
            "begin_native_reconciliation_apply",
            {
                "base_revision": refreshed.structuredContent["revision"],
                "native_reconciliation_id": refreshed.structuredContent[
                    "native_reconciliation"
                ]["id"],
                "approved_native_reconciliation_id": refreshed.structuredContent[
                    "native_reconciliation"
                ]["id"],
                "manifest_hash": refreshed.structuredContent["native_reconciliation"][
                    "manifest_hash"
                ],
                "source_versions": [
                    dict(
                        refreshed_arguments["source_versions"][0],
                        observed_at="2026-08-07T15:10:00Z",
                    )
                ],
                "target_observations": [
                    {
                        "operation_id": operation["id"],
                        "observed_at": "2026-08-07T15:11:00Z",
                        "target": operation["target"],
                        "values": operation["before"],
                    }
                ],
            },
        )
        later_arguments = deepcopy(arguments)
        later_arguments["base_revision"] = approved.structuredContent["revision"]
        later_arguments["source_versions"][0]["version"] = "project:v3"
        later_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:12:00Z"
        await session.call_tool("prepare_native_reconciliation", later_arguments)
        projection = await session.call_tool("read_merlin", {})

    native_items = [
        item
        for item in projection.structuredContent["attention_items"]
        if item["attention_kind"] == "native_reconciliation"
    ]
    assert len(native_items) == 1
    assert native_items[0]["status"] == "approved"
    assert (
        native_items[0]["record_id"]
        == refreshed.structuredContent["native_reconciliation"]["id"]
    )


@pytest.mark.anyio
async def test_attention_keeps_degraded_same_manifest_evidence_visible(tmp_path) -> None:
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]

    async with merlin_session(tmp_path) as session:
        original = await session.call_tool("prepare_native_reconciliation", arguments)
        native = original.structuredContent["native_reconciliation"]
        approved = await session.call_tool(
            "begin_native_reconciliation_apply",
            {
                "base_revision": original.structuredContent["revision"],
                "native_reconciliation_id": native["id"],
                "approved_native_reconciliation_id": native["id"],
                "manifest_hash": native["manifest_hash"],
                "source_versions": [
                    dict(
                        arguments["source_versions"][0],
                        observed_at="2026-08-07T15:05:00Z",
                    )
                ],
                "target_observations": [
                    {
                        "operation_id": operation["id"],
                        "observed_at": "2026-08-07T15:05:00Z",
                        "target": operation["target"],
                        "values": operation["before"],
                    }
                ],
            },
        )
        degraded_arguments = deepcopy(arguments)
        degraded_arguments["base_revision"] = approved.structuredContent["revision"]
        degraded_arguments["source_versions"][0]["version"] = "project:v2"
        degraded_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:10:00Z"
        degraded_arguments["coverage"][0].update(
            status="partial",
            read_count=0,
            error="The project could no longer be read completely.",
        )
        degraded = await session.call_tool(
            "prepare_native_reconciliation", degraded_arguments
        )
        projection = await session.call_tool("read_merlin", {})

    native_items = [
        item
        for item in projection.structuredContent["attention_items"]
        if item["attention_kind"] == "native_reconciliation"
    ]
    assert {item.get("status", "prepared") for item in native_items} == {
        "approved",
        "prepared",
    }
    assert degraded.structuredContent["native_reconciliation"]["id"] in {
        item["record_id"] for item in native_items
    }


@pytest.mark.anyio
async def test_applied_refresh_does_not_resurface_an_older_prepared_copy(tmp_path) -> None:
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]

    async with merlin_session(tmp_path) as session:
        original = await session.call_tool("prepare_native_reconciliation", arguments)
        refreshed_arguments = deepcopy(arguments)
        refreshed_arguments["base_revision"] = original.structuredContent["revision"]
        refreshed_arguments["source_versions"][0]["version"] = "project:v2"
        refreshed_arguments["source_versions"][0]["observed_at"] = "2026-08-07T15:05:00Z"
        refreshed = await session.call_tool(
            "prepare_native_reconciliation", refreshed_arguments
        )
        native = refreshed.structuredContent["native_reconciliation"]
        approved = await session.call_tool(
            "begin_native_reconciliation_apply",
            {
                "base_revision": refreshed.structuredContent["revision"],
                "native_reconciliation_id": native["id"],
                "approved_native_reconciliation_id": original.structuredContent[
                    "native_reconciliation"
                ]["id"],
                "manifest_hash": original.structuredContent["native_reconciliation"][
                    "manifest_hash"
                ],
                "source_versions": [
                    dict(
                        refreshed_arguments["source_versions"][0],
                        observed_at="2026-08-07T15:10:00Z",
                    )
                ],
                "target_observations": [
                    {
                        "operation_id": operation["id"],
                        "observed_at": "2026-08-07T15:11:00Z",
                        "target": operation["target"],
                        "values": operation["before"],
                    }
                ],
            },
        )
        await session.call_tool(
            "record_native_reconciliation_operation",
            {
                "base_revision": approved.structuredContent["revision"],
                "native_reconciliation_id": native["id"],
                "operation_id": operation["id"],
                "read_back": {
                    "observed_at": "2026-08-07T15:12:00Z",
                    "observed_target_id": operation["target"]["id"],
                    "values": operation["after"],
                    "error": None,
                },
            },
        )
        projection = await session.call_tool("read_merlin", {})

    native_items = [
        item
        for item in projection.structuredContent["attention_items"]
        if item["attention_kind"] == "native_reconciliation"
    ]
    assert native_items == []


@pytest.mark.anyio
async def test_merlin_tools_do_not_advertise_custom_ui(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}

    assert all(not (tool.meta or {}).get("ui") for tool in tools.values())


@pytest.mark.anyio
async def test_missing_state_returns_an_empty_revision_zero_brief(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        result = await session.call_tool("read_merlin", {})

    assert result.isError is False
    assert result.structuredContent["revision"] == 0
    assert "No Merlin brief" in result.content[0].text


@pytest.mark.anyio
async def test_stdio_rejects_missing_working_record_fields_without_changing_state(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": [candidate()],
            },
        )
        item_id = committed.structuredContent["attention_items"][0]["item_id"]
        arguments = {
            "base_revision": committed.structuredContent["revision"],
            "item_id": item_id,
            "essential_context": "The sign-in still needs verification.",
            "decision": "Verify it before continuing.",
            "next_action": "Open the sign-in email.",
        }

        missing = await session.call_tool("save_working_record", arguments)
        after_missing = await session.call_tool(
            "read_merlin", {"scope": "item", "item_id": item_id}
        )
        null_value = await session.call_tool(
            "save_working_record", {**arguments, "source_refs": None}
        )
        valid = await session.call_tool(
            "save_working_record",
            {
                **arguments,
                "source_refs": [
                    {"source": "gmail", "id": "t1", "label": "Sign-in thread"}
                ],
            },
        )

    assert result_is_error(missing)
    assert result_structured_content(missing)["error"]["code"] == "invalid_tool_input"
    assert "source_refs" in result_structured_content(missing)["error"]["message"]
    assert after_missing.structuredContent["revision"] == committed.structuredContent["revision"]
    assert after_missing.structuredContent["working_record"] is None
    assert result_is_error(null_value)
    assert result_structured_content(null_value)["error"]["code"] == "invalid_working_record"
    assert result_is_error(valid) is False
    assert valid.structuredContent["revision"] == committed.structuredContent["revision"] + 1
    assert valid.structuredContent["working_record"]["source_refs"] == [
        {"source": "gmail", "id": "t1", "label": "Sign-in thread"}
    ]


def test_dispatch_keeps_unexpected_handler_type_errors_internal(monkeypatch) -> None:
    def raise_type_error(**arguments):
        raise TypeError("unexpected handler failure")

    monkeypatch.setitem(
        server_module.HANDLERS,
        "save_working_record",
        server_module._result_or_error(raise_type_error),
    )

    result = server_module._dispatch(
        "tools/call",
        {
            "name": "save_working_record",
            "arguments": {
                "base_revision": 0,
                "item_id": "item-1",
                "essential_context": "Context",
                "decision": "Decision",
                "next_action": "Next",
                "source_refs": [],
            },
        },
    )

    assert result["structuredContent"]["error"]["code"] == "internal_error"


@pytest.mark.anyio
async def test_default_brief_projection_is_versioned_bounded_and_does_not_repeat_item_bodies(
    tmp_path,
) -> None:
    candidates = []
    for index in range(6):
        entry = candidate()
        entry.update(
            {
                "subject_key": f"gmail:thread:t{index}",
                "title": f"Decision {index} " + ("T" * 120),
                "why_now": "W" * 400,
                "next_action": "N" * 240,
                "material_facts": {"private_context": "M" * 3_000},
                "source_refs": [{"source": "gmail", "id": f"t{index}"}],
            }
        )
        candidates.append(entry)

    async with merlin_session(tmp_path) as session:
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": candidates,
            },
        )
        result = await session.call_tool("read_merlin", {})

    assert committed.isError is False
    projection = result.structuredContent
    assert set(projection) == {
        "projection_version",
        "revision",
        "brief",
        "latest_attempt",
        "user_config",
        "backup_status",
        "attention_items",
        "attention_count",
        "attention_offset",
        "attention_overflow_count",
        "attention_backlog_count",
        "key_documents_count",
        "key_documents_setup_offer_due",
        "all_clear",
    }
    assert projection["projection_version"] == 2
    assert set(projection["brief"]) == {"generated_at", "age_minutes", "freshness", "coverage"}
    assert len(projection["attention_items"]) == 6
    assert projection["attention_count"] == 6
    assert projection["attention_offset"] == 0
    assert projection["attention_overflow_count"] == 0
    assert "items" not in projection["brief"]
    assert "visible_items" not in projection
    assert "private_context" not in json.dumps(projection)
    assert len(json.dumps(projection)) < 10_000
    assert set(projection["attention_items"][0]) == {
        "attention_kind",
        "item_id",
        "record_id",
        "title",
        "why_now",
        "next_action",
        "status",
        "updated_at",
        "actions",
    }
    assert projection["attention_items"][0]["status"] == "open"
    assert projection["attention_items"][0]["actions"] == [
        "think",
        "done",
        "later",
        "dismiss",
    ]


@pytest.mark.anyio
async def test_default_brief_projection_stays_below_budget_with_six_maximum_operating_summaries(
    tmp_path,
) -> None:
    revision = 0
    async with merlin_session(tmp_path) as session:
        for index in range(6):
            transcript = tmp_path / f"transcript-{index}.txt"
            transcript.write_text(f"private transcript body {index}", encoding="utf-8")
            arguments = promotion_arguments(transcript)
            arguments["base_revision"] = revision
            arguments["mandate"]["key"] = f"maximum-summary-{index}"
            arguments["candidate"]["title"] = ("T" * 499) + str(index)
            arguments["destination"]["consequence"] = ("C" * 1_999) + str(index)
            prepared = await session.call_tool("prepare_context_promotion", arguments)
            assert prepared.isError is False
            revision = prepared.structuredContent["revision"]

        result = await session.call_tool("read_merlin", {})

    projection = result.structuredContent
    assert len(projection["attention_items"]) == 6
    assert len(json.dumps(projection)) < 10_000
    assert all(len(item["title"]) <= 200 for item in projection["attention_items"])
    assert all(len(item["why_now"]) <= 500 for item in projection["attention_items"])


@pytest.mark.anyio
async def test_default_brief_projection_bounds_coverage_and_failed_attempt_details(
    tmp_path,
) -> None:
    items = []
    for index in range(6):
        entry = candidate()
        entry.update(
            {
                "subject_key": ("S" * 299) + str(index),
                "title": ("T" * 199) + str(index),
                "why_now": ("W" * 499) + str(index),
                "next_action": ("N" * 299) + str(index),
                "material_facts": {"private_context": "M" * 3_900},
                "source_refs": [{"source": "gmail", "id": f"t{index}"}],
            }
        )
        items.append(entry)
    oversized_coverage = {
        source: {
            "status": "success",
            "scanned_at": NOW,
            "query_scope": "Q" * 1_500,
            "diagnostic_detail": "D" * 1_500,
        }
        for source in ("calendar", "gmail", "slack")
    }
    failed_coverage = {
        source: {
            "status": "failure",
            "scanned_at": NOW,
            "query_scope": "F" * 1_500,
            "diagnostic_detail": "D" * 1_500,
        }
        for source in ("calendar", "gmail", "slack")
    }

    async with merlin_session(tmp_path) as session:
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": items,
            },
        )
        failed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": committed.structuredContent["revision"],
                "outcome": "failure",
                "attempted_at": "2026-07-27T17:00:00+00:00",
                "coverage": {},
                "errors": [
                    {"source": source, "message": "E" * 500}
                    for source in ("calendar", "gmail", "slack")
                ],
            },
        )
        # Earlier versions could store coverage that commit_refresh now rejects.
        with sqlite3.connect(tmp_path / "merlin.sqlite3") as connection:
            payload = json.loads(connection.execute("SELECT payload FROM merlin_state").fetchone()[0])
            payload["brief"]["coverage"] = oversized_coverage
            payload["latest_attempt"]["coverage"] = failed_coverage
            connection.execute("UPDATE merlin_state SET payload = ?", (json.dumps(payload),))
        projection = (await session.call_tool("read_merlin", {})).structuredContent
        refresh = (
            await session.call_tool("read_merlin", {"scope": "refresh"})
        ).structuredContent

    assert failed.isError is False
    assert len(json.dumps(projection)) < 10_000
    assert projection["brief"]["coverage"] == {
        source: {"status": "success"}
        for source in ("calendar", "gmail", "slack")
    }
    assert projection["latest_attempt"]["coverage"] == {
        source: {"status": "failure"}
        for source in ("calendar", "gmail", "slack")
    }
    assert projection["latest_attempt"]["error_count"] == 3
    assert all(
        len(error["message"]) <= 160
        for error in projection["latest_attempt"]["errors"]
    )
    assert set(refresh["brief"]["coverage"]["calendar"]) == {
        "status",
        "scanned_at",
        "query_scope",
    }
    assert len(refresh["brief"]["coverage"]["calendar"]["query_scope"]) <= 200
    assert "diagnostic_detail" not in json.dumps(refresh)


@pytest.mark.anyio
async def test_linear_primary_coverage_is_visible_in_every_brief_projection(
    tmp_path,
) -> None:
    async with merlin_session(tmp_path) as session:
        configured = await session.call_tool(
            "set_user_config",
            {"base_revision": 0, "primary_work_system": "linear"},
        )
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": configured.structuredContent["revision"],
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": linear_coverage(),
                "items": [],
            },
        )
        default = (await session.call_tool("read_merlin", {})).structuredContent
        refresh = (
            await session.call_tool("read_merlin", {"scope": "refresh"})
        ).structuredContent
        full = (
            await session.call_tool("read_merlin", {"scope": "full"})
        ).structuredContent

    assert committed.isError is False
    expected_sources = ["linear", "calendar", "gmail", "slack"]
    assert list(default["brief"]["coverage"]) == expected_sources
    assert list(default["latest_attempt"]["coverage"]) == expected_sources
    assert list(refresh["brief"]["coverage"]) == expected_sources
    assert list(refresh["latest_attempt"]["coverage"]) == expected_sources
    assert list(full["brief"]["coverage"]) == expected_sources
    assert list(full["latest_attempt"]["coverage"]) == expected_sources
    assert set(refresh["brief"]["coverage"]["linear"]) == {
        "status",
        "scanned_at",
        "query_scope",
    }


@pytest.mark.anyio
async def test_brief_mutations_return_the_same_bounded_orientation_contract(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": [candidate()],
            },
        )
        item_id = committed.structuredContent["attention_items"][0]["item_id"]
        acted = await session.call_tool(
            "set_item_state",
            {
                "base_revision": committed.structuredContent["revision"],
                "item_id": item_id,
                "state": "done",
            },
        )

    for result in (committed, acted):
        assert result.structuredContent["projection_version"] == 2
        assert "visible_items" not in result.structuredContent
        assert "attention_backlog" not in result.structuredContent
        assert "items" not in (result.structuredContent["brief"] or {})
    assert acted.structuredContent["attention_items"] == []


@pytest.mark.anyio
async def test_read_merlin_accepts_the_refresh_scope(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        result = await session.call_tool("read_merlin", {"scope": "refresh"})

    assert result.isError is False
    assert result.structuredContent["revision"] == 0
    assert result.structuredContent["latest_attempt"] is None
    assert result.structuredContent["maintenance_actions"] == []


@pytest.mark.anyio
async def test_read_merlin_schema_and_exact_item_keep_large_facts_behind_the_selector(
    tmp_path,
) -> None:
    exact_candidate = candidate()
    exact_candidate["material_facts"] = {"private_context": "M" * 3_000}

    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": [exact_candidate],
            },
        )
        item_id = committed.structuredContent["attention_items"][0]["item_id"]
        exact = await session.call_tool(
            "read_merlin", {"scope": "item", "item_id": item_id}
        )

    schema = tools["read_merlin"].inputSchema
    assert schema["properties"]["scope"] == {
        "type": "string",
        "enum": ["brief", "full", "refresh", "item", "backlog", "preparation"],
        "default": "brief",
    }
    assert schema["properties"]["offset"] == {
        "type": "integer",
        "minimum": 0,
        "default": 0,
    }
    assert set(exact.structuredContent) == {
        "projection_version",
        "revision",
        "user_config",
        "backup_status",
        "item",
        "working_record",
    }
    assert exact.structuredContent["projection_version"] == 2
    assert exact.structuredContent["item"]["item_id"] == item_id
    assert exact.structuredContent["item"]["material_facts"] == {
        "private_context": "M" * 3_000
    }
    assert exact.structuredContent["working_record"] is None
    assert "attention_items" not in exact.structuredContent


@pytest.mark.anyio
async def test_read_merlin_full_scope_composes_source_backed_context_in_one_read(
    tmp_path,
) -> None:
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    brief_candidate = candidate()
    brief_candidate["subject_key"] = "onboarding-flow:sign-in"
    brief_candidate["material_facts"] = {"private_sentinel": "do-not-project"}
    brief_candidate["source_refs"] = [
        {"source": "gmail", "id": "private-thread", "label": "Private source"}
    ]
    promotion = promotion_arguments(transcript)
    promotion["destination"]["payload"]["artifact"] = (
        "https://private.example/secret-artifact"
    )
    promotion["destination"]["payload"]["description"] += (
        "\n\nArtifact: https://private.example/secret-artifact"
    )

    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": [brief_candidate],
            },
        )
        prepared = await session.call_tool("prepare_context_promotion", promotion)
        assert result_is_error(prepared) is False
        native_arguments = native_reconciliation_arguments()
        native_arguments["base_revision"] = result_structured_content(prepared)[
            "revision"
        ]
        native = await session.call_tool(
            "prepare_native_reconciliation", native_arguments
        )
        workspace_arguments = workspace_import_arguments()
        workspace_arguments["base_revision"] = result_structured_content(native)[
            "revision"
        ]
        workspace = await session.call_tool(
            "prepare_workspace_import", workspace_arguments
        )
        assert result_is_error(workspace) is False, workspace.content[0].text
        full = await session.call_tool("read_merlin", {"scope": "full"})

    assert tool_input_schema(tools["read_merlin"])["properties"]["scope"]["enum"] == [
        "brief",
        "full",
        "refresh",
        "item",
        "backlog",
        "preparation",
    ]
    assert result_is_error(full) is False
    projection = result_structured_content(full)
    assert projection["full_brief_complete"] is True
    assert projection["attention_count"] == 4
    assert projection["attention_overflow_count"] == 0
    assert projection["backlog_count"] == 0
    assert projection["backlog_overflow_count"] == 0
    assert projection["operating_revision"] == result_structured_content(workspace)[
        "revision"
    ]
    assert len(json.dumps(projection)) < 25_000
    assert "do-not-project" not in json.dumps(projection)
    assert "private-thread" not in json.dumps(projection)
    assert "private.example" not in json.dumps(projection)
    assert "example.atlassian.net/browse/EP-1" not in json.dumps(projection)

    items = {
        item["attention_kind"]: item for item in projection["attention_items"]
    }
    brief_context = items["brief_item"]["full_brief_context"]
    assert brief_context["subject_key"] == "onboarding-flow:sign-in"
    assert brief_context["state"]["needs_user"] is False
    assert "material_facts" not in brief_context
    assert "source_refs" not in brief_context

    prepared_context = items["prepared_change"]["full_brief_context"]
    assert prepared_context["state"]["needs_user"] is True
    assert prepared_context["project_keys"][0] == {
        "kind": "project",
        "key": "Onboarding Flow",
        "name": "Onboarding Flow",
        "source": "destination.project_name",
    }
    assert prepared_context["project_scope"] == "example-app"
    assert prepared_context["summary"] == promotion["candidate"]["summary"]
    assert prepared_context["objects"] == [
        {"id": "Prepare August 10 Onboarding Flow product-team demo"}
    ]

    native_context = items["native_reconciliation"]["full_brief_context"]
    assert native_context["project_keys"] == []
    assert native_context["objects"] == [
        {
            "id": "linear-project-1",
            "url": "https://linear.app/example-team/project/onboarding-flow",
        }
    ]
    assert native_context["state"] == {
        "status": "prepared",
        "needs_user": True,
        "operation_count": 1,
        "applied_count": 0,
        "unknown_count": 0,
    }
    workspace_context = items["workspace_import_preview"]["full_brief_context"]
    assert workspace_context["project_keys"] == [
        {
            "kind": "project",
            "key": "AI Learning Experiences",
            "name": "AI Learning Experiences",
            "source": "workspace.project",
        }
    ]
    assert workspace_context["objects"] == [
        {"id": "AI Learning Experiences"},
        {"id": "EP-1", "label": "AI learning experiment"},
    ]
    assert all(
        entry.get("url")
        for item in projection["attention_items"]
        for field in ("project_keys", "objects")
        for entry in item["full_brief_context"].get(field, [])
        if "url" in entry
    )


@pytest.mark.anyio
async def test_read_merlin_full_scope_includes_every_current_and_backlog_record_once(
    tmp_path,
) -> None:
    brief_candidates = []
    for index in range(6):
        entry = candidate()
        entry.update(
            {
                "subject_key": f"brief-subject-{index}",
                "title": f"Brief item {index}",
                "material_facts": {"private_sentinel": f"private-{index}"},
                "source_refs": [{"source": "gmail", "id": f"private-{index}"}],
            }
        )
        brief_candidates.append(entry)

    preview_ids = []
    revision = 0
    async with merlin_session(tmp_path) as session:
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": brief_candidates,
            },
        )
        assert result_is_error(committed) is False
        brief_record_ids = {
            item["record_id"]
            for item in result_structured_content(committed)["attention_items"]
        }
        for index in range(6):
            transcript = tmp_path / f"private-transcript-{index}.txt"
            transcript.write_text(
                f"private transcript body {index}", encoding="utf-8"
            )
            arguments = promotion_arguments(transcript)
            arguments["base_revision"] = revision
            arguments["mandate"]["key"] = f"full-brief-preview-{index}"
            arguments["candidate"]["title"] = f"Prepared item {index}"
            arguments["destination"]["payload"]["issue_title"] = (
                f"Prepared issue {index}"
            )
            prepared = await session.call_tool("prepare_context_promotion", arguments)
            assert result_is_error(prepared) is False
            prepared_content = result_structured_content(prepared)
            revision = prepared_content["revision"]
            preview_ids.append(prepared_content["preview"]["id"])

        old = "2026-07-25T12:00:00+00:00"
        with sqlite3.connect(tmp_path / "merlin.sqlite3") as connection:
            connection.executemany(
                "UPDATE operating_previews SET created_at = ?, updated_at = ? WHERE id = ?",
                [(old, old, preview_id) for preview_id in preview_ids[:2]],
            )

        full = await session.call_tool("read_merlin", {"scope": "full"})

    assert result_is_error(full) is False
    projection = result_structured_content(full)
    current = projection["attention_items"]
    backlog = projection["backlog_items"]
    all_items = [*current, *backlog]
    record_ids = [item["record_id"] for item in all_items]
    assert projection["full_brief_complete"] is True
    assert projection["full_brief_shortened_count"] == 0
    assert projection["attention_count"] == 10
    assert projection["backlog_count"] == 2
    assert projection["attention_overflow_count"] == 0
    assert projection["backlog_overflow_count"] == 0
    assert len(all_items) == 12
    assert len(record_ids) == len(set(record_ids))
    assert set(record_ids) == brief_record_ids | set(preview_ids)
    assert sorted(item["title"] for item in all_items) == sorted(
        [*(f"Brief item {index}" for index in range(6)),
         *(f"Prepared item {index}" for index in range(6))]
    )
    assert sum(item["attention_kind"] == "brief_item" for item in all_items) == 6
    assert all(
        item["full_brief_context"]["state"]["needs_user"] is False
        for item in projection["backlog_items"]
    )
    serialized = json.dumps(projection)
    assert len(serialized) < 25_000
    assert "private_sentinel" not in serialized
    assert "private transcript body" not in serialized


def one_line_entries(projection: dict) -> list[dict]:
    return [
        item
        for item in [*projection["attention_items"], *projection["backlog_items"]]
        if "full_brief_context" not in item
    ]


def maximum_title(label: str) -> str:
    return label.ljust(200, "t")


@pytest.mark.anyio
async def test_read_merlin_full_scope_lists_every_current_item_among_a_hundred_records(
    tmp_path,
) -> None:
    transcript = tmp_path / "private-transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    brief_candidates = []
    for index in range(6):
        entry = candidate()
        entry.update(
            {
                "subject_key": f"brief-subject-{index}",
                "title": maximum_title(f"Brief item {index} "),
            }
        )
        brief_candidates.append(entry)
    revision = 0
    preview_ids = []

    async with merlin_session(tmp_path) as session:
        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": brief_candidates,
            },
        )
        assert result_is_error(committed) is False
        for index in range(94):
            arguments = promotion_arguments(transcript)
            arguments["base_revision"] = revision
            arguments["mandate"]["key"] = f"full-limit-preview-{index}"
            arguments["candidate"]["title"] = maximum_title(f"Prepared item {index:03d} ")
            arguments["destination"]["payload"]["issue_title"] = f"Prepared issue {index}"
            prepared = await session.call_tool("prepare_context_promotion", arguments)
            assert result_is_error(prepared) is False
            revision = result_structured_content(prepared)["revision"]
            preview_ids.append(result_structured_content(prepared)["preview"]["id"])

        old = "2026-07-25T12:00:00+00:00"
        with sqlite3.connect(tmp_path / "merlin.sqlite3") as connection:
            connection.executemany(
                "UPDATE operating_previews SET created_at = ?, updated_at = ? WHERE id = ?",
                [(old, old, preview_id) for preview_id in preview_ids[:60]],
            )
        full = await session.call_tool("read_merlin", {"scope": "full"})

    assert result_is_error(full) is False
    projection = result_structured_content(full)
    current = projection["attention_items"]
    backlog = projection["backlog_items"]
    entries = [*current, *backlog]
    one_line = one_line_entries(projection)
    assert len(json.dumps(projection, sort_keys=True, separators=(",", ":"))) <= 25_000
    assert projection["attention_count"] == 40
    assert projection["backlog_count"] == 60
    assert len(current) == 40
    assert projection["attention_overflow_count"] == 0
    assert projection["backlog_overflow_count"] > 0
    assert "full_brief_context" in current[0]
    assert full.content[0].text.startswith("Read shortened Merlin brief")
    assert len(entries) == 100 - projection["backlog_overflow_count"]
    assert len({item["record_id"] for item in entries}) == len(entries)
    assert projection["full_brief_complete"] is False
    assert len(entries) - len(one_line) <= 24
    assert projection["full_brief_shortened_count"] == len(one_line) + projection["backlog_overflow_count"]
    assert "full_brief_shortened" not in projection
    full_context = [item for item in entries if "full_brief_context" in item]
    assert full_context == entries[: len(full_context)]
    assert len(full_context) + len(one_line) == len(entries)
    assert all(
        set(item) == {"attention_kind", "record_id", "title", "status"} for item in one_line
    )


@pytest.mark.anyio
async def test_read_merlin_full_scope_keeps_approved_and_unknown_context_over_newer_prepared(
    tmp_path,
) -> None:
    transcript = tmp_path / "private-transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    native_arguments = native_reconciliation_arguments()
    operation = native_arguments["operations"][0]

    async with merlin_session(tmp_path) as session:
        first = await session.call_tool("prepare_context_promotion", promotion_arguments(transcript))
        preview_id = result_structured_content(first)["preview"]["id"]
        approved_preview = await session.call_tool(
            "begin_context_promotion_apply",
            {
                "base_revision": result_structured_content(first)["revision"],
                "preview_id": preview_id,
                "destination_snapshot": empty_linear_snapshot(),
            },
        )
        unknown = await session.call_tool(
            "reconcile_context_promotion",
            {
                "base_revision": result_structured_content(approved_preview)["revision"],
                "preview_id": preview_id,
                "read_back": {
                    "observed_at": "2026-08-06T21:00:00Z",
                    "project": None,
                    "issue": None,
                    "error": "Linear result was inconclusive.",
                },
            },
        )
        native_arguments["base_revision"] = result_structured_content(unknown)["revision"]
        native = await session.call_tool("prepare_native_reconciliation", native_arguments)
        native_record = result_structured_content(native)["native_reconciliation"]
        approved_native = await session.call_tool(
            "begin_native_reconciliation_apply",
            {
                "base_revision": result_structured_content(native)["revision"],
                "native_reconciliation_id": native_record["id"],
                "approved_native_reconciliation_id": native_record["id"],
                "manifest_hash": native_record["manifest_hash"],
                "source_versions": [
                    dict(native_arguments["source_versions"][0], observed_at="2026-08-07T15:05:00Z")
                ],
                "target_observations": [
                    {
                        "operation_id": operation["id"],
                        "observed_at": "2026-08-07T15:06:00Z",
                        "target": operation["target"],
                        "values": operation["before"],
                    }
                ],
            },
        )
        revision = result_structured_content(approved_native)["revision"]
        for index in range(30):
            arguments = promotion_arguments(transcript)
            arguments["base_revision"] = revision
            arguments["mandate"]["key"] = f"newer-prepared-{index}"
            arguments["candidate"]["title"] = f"Newer prepared {index}"
            arguments["destination"]["payload"]["issue_title"] = f"Newer issue {index}"
            prepared = await session.call_tool("prepare_context_promotion", arguments)
            assert result_is_error(prepared) is False
            revision = result_structured_content(prepared)["revision"]
        full = await session.call_tool("read_merlin", {"scope": "full"})

    projection = result_structured_content(full)
    leading = projection["attention_items"][:2]
    assert [item["status"] for item in leading] == ["unknown", "approved"]
    assert all("full_brief_context" in item for item in leading)
    shortened = one_line_entries(projection)
    assert len(shortened) == 8
    assert {item["status"] for item in shortened} == {"prepared"}
    assert projection["full_brief_complete"] is False
    assert projection["full_brief_shortened_count"] == 8


def test_read_merlin_full_scope_lists_as_many_one_line_entries_as_fit(monkeypatch) -> None:
    items = [
        {
            "item_id": f"item-{index}",
            "subject_key": f"subject-{index}",
            "title": f"Brief item {index} " + "t" * 150,
            "why_now": "Now",
            "next_action": "Act",
        }
        for index in range(60)
    ]
    projection = {
        "revision": 1,
        "brief": None,
        "latest_attempt": None,
        "user_config": {
            "canonical_meeting_content_source": None,
            "primary_work_system": None,
            "backup": None,
        },
        "backup_status": {"due": False},
        "visible_items": items,
        "key_documents": [],
        "key_documents_prompted_at": None,
        "all_clear": False,
    }

    class BriefStore:
        def read(self, *, scope, item_id=None):
            return projection

    class OperatingStore:
        def read_compact(self):
            return {"revision": 1, "previews": [], "workspace_imports": [], "native_reconciliations": []}

    monkeypatch.setattr(server_module, "_store", lambda: BriefStore())
    monkeypatch.setattr(server_module, "_operating_store", lambda: OperatingStore())
    monkeypatch.setattr(server_module, "FULL_BRIEF_RESPONSE_LIMIT", 6_000)

    result = server_module.read_merlin(scope="full")

    content = result["structuredContent"]
    assert len(json.dumps(content, sort_keys=True, separators=(",", ":"))) <= 6_000
    assert 0 < len(content["attention_items"]) < 60
    assert all("full_brief_context" not in item for item in content["attention_items"])
    assert content["attention_overflow_count"] == 60 - len(content["attention_items"])
    assert content["full_brief_shortened_count"] == 60
    assert content["full_brief_complete"] is False
    assert "full_brief_shortened" not in content


@pytest.mark.parametrize("changed_store", ["operating", "brief"])
def test_read_merlin_full_scope_fails_on_revision_changes(
    monkeypatch, changed_store: str
) -> None:
    projection = {
        "revision": 1,
        "brief": None,
        "latest_attempt": None,
        "user_config": {
            "canonical_meeting_content_source": None,
            "primary_work_system": None,
            "backup": None,
        },
        "visible_items": [],
        "key_documents": [],
        "key_documents_prompted_at": None,
        "all_clear": True,
    }

    class BriefStore:
        calls = 0

        def read(self, *, scope, item_id=None):
            assert scope == "brief"
            self.calls += 1
            revision = 2 if changed_store == "brief" and self.calls > 1 else 1
            return {**projection, "revision": revision}

    class OperatingStore:
        calls = 0

        def read_compact(self):
            self.calls += 1
            revision = 2 if changed_store == "operating" and self.calls > 1 else 1
            return {
                "revision": revision,
                "previews": [],
                "workspace_imports": [],
                "native_reconciliations": [],
            }

    brief_store = BriefStore()
    operating_store = OperatingStore()
    monkeypatch.setattr(server_module, "_store", lambda: brief_store)
    monkeypatch.setattr(server_module, "_operating_store", lambda: operating_store)

    result = server_module.read_merlin(scope="full")

    assert result["isError"] is True
    assert result["structuredContent"]["error"]["code"] == "revision_conflict"
    assert result["structuredContent"]["revision"] == 2


@pytest.mark.anyio
async def test_initial_operating_state_read_does_not_create_local_state(tmp_path) -> None:
    state_dir = tmp_path / "merlin-state"

    async with merlin_session(state_dir) as session:
        result = await session.call_tool("read_merlin_operating_state", {})

    assert result.isError is False
    assert result.structuredContent == empty_compact_operating_state()
    assert not state_dir.exists()


@pytest.mark.anyio
async def test_legacy_only_database_reads_empty_operating_state_without_mutation(tmp_path) -> None:
    database = tmp_path / "merlin.sqlite3"
    MerlinStore(database).read()
    before = database.read_bytes()

    async with merlin_session(tmp_path) as session:
        result = await session.call_tool("read_merlin_operating_state", {})

    assert result.isError is False
    assert result.structuredContent == empty_compact_operating_state()
    assert database.read_bytes() == before


@pytest.mark.anyio
async def test_partially_initialized_operating_schema_is_a_model_readable_error(tmp_path) -> None:
    database = tmp_path / "merlin.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE operating_meta (singleton INTEGER PRIMARY KEY, revision INTEGER NOT NULL)")
    before = database.read_bytes()

    async with merlin_session(tmp_path) as session:
        result = await session.call_tool("read_merlin_operating_state", {})

    assert result.isError is True
    assert result.structuredContent["error"]["code"] == "state_unreadable"
    assert "state_unreadable" in result.content[0].text
    assert database.read_bytes() == before


@pytest.mark.anyio
async def test_attention_read_failure_prevents_a_brief_item_write(tmp_path) -> None:
    database = tmp_path / "merlin.sqlite3"
    store = MerlinStore(database)
    seeded = store.commit_refresh(
        base_revision=0,
        outcome="success",
        attempted_at=datetime.fromisoformat(NOW),
        coverage=complete_coverage(),
        items=[candidate()],
    )
    item_id = seeded["visible_items"][0]["item_id"]
    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE operating_sources")

    async with merlin_session(tmp_path) as session:
        result = await session.call_tool(
            "set_item_state",
            {"base_revision": seeded["revision"], "item_id": item_id, "state": "done"},
        )

    assert result.isError is True
    assert result.structuredContent["error"]["code"] == "state_unreadable"
    assert [item["item_id"] for item in store.read()["visible_items"]] == [item_id]


@pytest.mark.anyio
async def test_prepare_context_promotion_returns_prepared_preview_and_identical_replay_is_a_no_op(tmp_path) -> None:
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    arguments = promotion_arguments(transcript)

    async with merlin_session(tmp_path) as session:
        initial = await session.call_tool("read_merlin_operating_state", {})
        first = await session.call_tool("prepare_context_promotion", arguments)
        second = await session.call_tool(
            "prepare_context_promotion",
            {**arguments, "base_revision": first.structuredContent["revision"]},
        )

    assert initial.isError is False
    assert initial.structuredContent == empty_compact_operating_state()
    assert first.isError is False
    assert first.structuredContent["preview"]["status"] == "prepared"
    assert first.structuredContent["preview"]["destination"]["consequence"] == (
        "Creates the first shared Onboarding Flow product project and time-bound issue in Linear."
    )
    assert second.isError is False
    assert second.structuredContent["duplicate"] is True
    assert second.structuredContent["revision"] == first.structuredContent["revision"]
    assert second.structuredContent["preview"]["id"] == first.structuredContent["preview"]["id"]


@pytest.mark.anyio
async def test_compact_operating_read_keeps_actionable_previews_and_counts_resolved_history(
    tmp_path,
) -> None:
    completed_source = tmp_path / "completed-transcript.txt"
    completed_source.write_text("completed private transcript", encoding="utf-8")
    pending_source = tmp_path / "pending-transcript.txt"
    pending_source.write_text("pending private transcript", encoding="utf-8")

    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool(
            "prepare_context_promotion", promotion_arguments(completed_source)
        )
        approved = await session.call_tool(
            "begin_context_promotion_apply",
            {
                "base_revision": prepared.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "destination_snapshot": empty_linear_snapshot(),
            },
        )
        applied = await session.call_tool(
            "reconcile_context_promotion",
            {
                "base_revision": approved.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "read_back": verified_linear_read_back(),
            },
        )
        pending_arguments = promotion_arguments(pending_source)
        pending_arguments["base_revision"] = applied.structuredContent["revision"]
        pending_arguments["mandate"]["key"] = "onboarding-flow-follow-up"
        pending_arguments["candidate"]["title"] = "Review the Onboarding Flow follow-up"
        pending_arguments["destination"]["payload"]["issue_title"] = (
            "Review the Onboarding Flow follow-up"
        )
        pending_arguments["destination"]["consequence"] = (
            "Creates one supervised Linear follow-up if separately approved."
        )
        pending = await session.call_tool(
            "prepare_context_promotion", pending_arguments
        )
        compact = await session.call_tool(
            "read_merlin_operating_state", {"view": "compact"}
        )

    assert compact.isError is False
    assert compact.structuredContent == {
        "view": "compact",
        "revision": pending.structuredContent["revision"],
        "counts": {
            "sources": 2,
            "mandates": 2,
            "previews": 2,
            "workspace_imports": 0,
            "native_reconciliations": 0,
        },
        "previews": [
            {
                "id": pending.structuredContent["preview"]["id"],
                "title": "Review the Onboarding Flow follow-up",
                "consequence": "Creates one supervised Linear follow-up if separately approved.",
                "system": "linear",
                "status": "prepared",
                "created_at": pending.structuredContent["preview"]["created_at"],
                "updated_at": pending.structuredContent["preview"]["updated_at"],
            }
        ],
        "workspace_imports": [],
        "native_reconciliations": [],
    }


@pytest.mark.anyio
async def test_compact_operating_read_can_drill_into_one_exact_full_preview(
    tmp_path,
) -> None:
    source = tmp_path / "transcript.txt"
    source.write_text("private transcript body", encoding="utf-8")

    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool(
            "prepare_context_promotion", promotion_arguments(source)
        )
        preview_id = prepared.structuredContent["preview"]["id"]
        compact = await session.call_tool(
            "read_merlin_operating_state", {"view": "compact"}
        )
        exact = await session.call_tool(
            "read_merlin_operating_state", {"preview_id": preview_id}
        )
        ambiguous = await session.call_tool(
            "read_merlin_operating_state",
            {"view": "compact", "preview_id": preview_id},
        )

    assert compact.structuredContent["previews"][0]["id"] == preview_id
    assert exact.isError is False
    assert exact.structuredContent["previews"] == [prepared.structuredContent["preview"]]
    assert exact.structuredContent["previews"][0]["candidate"]["due_date"] == (
        "2026-08-10"
    )
    assert exact.structuredContent["previews"][0]["destination"]["payload"][
        "artifact"
    ] == "runs/qa/product-team-onboarding-flow-demo-2026-08-10.md"
    assert ambiguous.isError is False
    assert ambiguous.structuredContent == exact.structuredContent


@pytest.mark.anyio
async def test_exact_operating_read_fetches_only_the_selected_record_and_its_dependencies(
    tmp_path,
) -> None:
    first_source = tmp_path / "first.txt"
    first_source.write_text("first private transcript", encoding="utf-8")
    second_source = tmp_path / "second.txt"
    second_source.write_text("second private transcript", encoding="utf-8")

    async with merlin_session(tmp_path) as session:
        first = await session.call_tool(
            "prepare_context_promotion", promotion_arguments(first_source)
        )
        second_arguments = promotion_arguments(second_source)
        second_arguments["base_revision"] = first.structuredContent["revision"]
        second_arguments["mandate"]["key"] = "second-change"
        second_arguments["candidate"]["title"] = "Second private change"
        second_arguments["destination"]["payload"]["issue_title"] = (
            "Second private change"
        )
        second = await session.call_tool(
            "prepare_context_promotion", second_arguments
        )

        with sqlite3.connect(tmp_path / "merlin.sqlite3") as connection:
            connection.execute(
                "UPDATE operating_previews SET candidate = 'not-json' WHERE id = ?",
                (second.structuredContent["preview"]["id"],),
            )

        exact = await session.call_tool(
            "read_merlin_operating_state",
            {"preview_id": first.structuredContent["preview"]["id"]},
        )

    assert exact.isError is False
    assert [entry["id"] for entry in exact.structuredContent["sources"]] == [
        first.structuredContent["source"]["id"]
    ]
    assert [entry["id"] for entry in exact.structuredContent["mandates"]] == [
        first.structuredContent["mandate"]["id"]
    ]
    assert [entry["id"] for entry in exact.structuredContent["previews"]] == [
        first.structuredContent["preview"]["id"]
    ]
    assert exact.structuredContent["workspace_imports"] == []
    assert exact.structuredContent["native_reconciliations"] == []


@pytest.mark.anyio
async def test_default_compact_operating_read_skips_resolved_payload_bodies(tmp_path) -> None:
    resolved_source = tmp_path / "resolved.txt"
    resolved_source.write_text("resolved private transcript", encoding="utf-8")
    pending_source = tmp_path / "pending.txt"
    pending_source.write_text("pending private transcript", encoding="utf-8")

    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        prepared = await session.call_tool(
            "prepare_context_promotion", promotion_arguments(resolved_source)
        )
        approved = await session.call_tool(
            "begin_context_promotion_apply",
            {
                "base_revision": prepared.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "destination_snapshot": empty_linear_snapshot(),
            },
        )
        applied = await session.call_tool(
            "reconcile_context_promotion",
            {
                "base_revision": approved.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "read_back": verified_linear_read_back(),
            },
        )
        pending_arguments = promotion_arguments(pending_source)
        pending_arguments["base_revision"] = applied.structuredContent["revision"]
        pending_arguments["mandate"]["key"] = "pending-change"
        pending_arguments["candidate"]["title"] = "Pending private change"
        pending_arguments["destination"]["payload"]["issue_title"] = (
            "Pending private change"
        )
        pending = await session.call_tool(
            "prepare_context_promotion", pending_arguments
        )

        with sqlite3.connect(tmp_path / "merlin.sqlite3") as connection:
            connection.execute(
                "UPDATE operating_previews SET candidate = 'not-json' WHERE id = ?",
                (prepared.structuredContent["preview"]["id"],),
            )

        compact = await session.call_tool("read_merlin_operating_state", {})

    assert tools["read_merlin_operating_state"].inputSchema["properties"]["view"][
        "default"
    ] == "compact"
    assert compact.isError is False
    assert compact.structuredContent["view"] == "compact"
    assert compact.structuredContent["counts"]["previews"] == 2
    assert [entry["id"] for entry in compact.structuredContent["previews"]] == [
        pending.structuredContent["preview"]["id"]
    ]


@pytest.mark.anyio
async def test_prepare_workspace_import_exposes_compact_attention_and_exact_on_demand(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_workspace_import", workspace_import_arguments())
        workspace_import_id = prepared.structuredContent["workspace_import"]["id"]
        compact = await session.call_tool("read_merlin_operating_state", {})
        exact = await session.call_tool(
            "read_merlin_operating_state", {"workspace_import_id": workspace_import_id}
        )
        brief = await session.call_tool("read_merlin", {})

    assert prepared.isError is False
    assert prepared.structuredContent["workspace_import"]["proposal"]["projects"][0]["issues"][0][
        "source_key"
    ] == "EP-1"
    summary = compact.structuredContent["workspace_imports"][0]
    assert summary["project_count"] == 1
    assert summary["issue_count"] == 1
    assert "proposal" not in summary
    assert exact.structuredContent["workspace_imports"][0]["proposal"]["title"] == (
        "Import one product-work slice"
    )
    assert brief.structuredContent["attention_items"][0] == {
        "attention_kind": "workspace_import_preview",
        "item_id": f"workspace-import:{workspace_import_id}",
        "record_id": workspace_import_id,
        "title": "Import one product-work slice",
        "why_now": "Creates one Linear project and one issue if separately approved later.",
        "next_action": "Review the prepared Linear workspace import.",
        "status": "prepared",
        "updated_at": prepared.structuredContent["workspace_import"]["updated_at"],
        "actions": ["review"],
    }
    assert brief.structuredContent["all_clear"] is False


@pytest.mark.anyio
async def test_workspace_import_remains_visible_until_the_full_batch_is_verified(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_workspace_import", workspace_import_arguments())
        workspace_import_id = prepared.structuredContent["workspace_import"]["id"]
        approved = await session.call_tool(
            "begin_workspace_import_apply",
            {
                "base_revision": prepared.structuredContent["revision"],
                "workspace_import_id": workspace_import_id,
                "destination_snapshot": workspace_import_arguments()["destination_snapshot"],
            },
        )
        approved_attention = await session.call_tool("read_merlin", {})
        unknown_read_back = workspace_import_read_back()
        unknown_read_back["issues"][0]["status"] = "Todo"
        unknown = await session.call_tool(
            "reconcile_workspace_import",
            {
                "base_revision": approved.structuredContent["revision"],
                "workspace_import_id": workspace_import_id,
                "read_back": unknown_read_back,
            },
        )
        unknown_attention = await session.call_tool("read_merlin", {})
        verified_read_back = workspace_import_read_back()
        verified_read_back["observed_at"] = "2026-08-07T01:51:00Z"
        applied = await session.call_tool(
            "reconcile_workspace_import",
            {
                "base_revision": unknown.structuredContent["revision"],
                "workspace_import_id": workspace_import_id,
                "read_back": verified_read_back,
            },
        )
        applied_attention = await session.call_tool("read_merlin", {})

    assert approved.isError is False
    assert approved.structuredContent["workspace_import"]["status"] == "approved"
    assert approved_attention.structuredContent["attention_items"][0]["status"] == "approved"
    assert "Apply the approved Linear workspace import" in approved_attention.structuredContent[
        "attention_items"
    ][0]["next_action"]
    assert unknown.structuredContent["workspace_import"]["status"] == "unknown"
    assert unknown_attention.structuredContent["attention_items"][0]["status"] == "unknown"
    assert applied.structuredContent["workspace_import"]["status"] == "applied"
    assert applied_attention.structuredContent["attention_items"] == []


@pytest.mark.anyio
async def test_read_merlin_keeps_current_work_page_ahead_of_admin_records(tmp_path) -> None:
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")
    work_items = []
    for index in range(6):
        item = deepcopy(candidate())
        item["subject_key"] = f"gmail:thread:t{index}"
        item["material_facts"]["request"] = f"Product work {index}"
        item["title"] = f"Product work {index}"
        item["source_refs"][0]["id"] = f"t{index}"
        work_items.append(item)

    async with merlin_session(tmp_path) as session:
        await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": work_items,
            },
        )
        prepared = await session.call_tool("prepare_context_promotion", promotion_arguments(transcript))
        result = await session.call_tool("read_merlin", {})
        admin_page = await session.call_tool("read_merlin", {"offset": 6})
        acted = await session.call_tool(
            "set_item_state",
            {
                "base_revision": result.structuredContent["revision"],
                "item_id": next(
                    item["item_id"]
                    for item in result.structuredContent["attention_items"]
                    if item["attention_kind"] == "brief_item"
                ),
                "state": "done",
            },
        )

    preview = prepared.structuredContent["preview"]
    assert result.isError is False
    assert [item["attention_kind"] for item in result.structuredContent["attention_items"]] == [
        "brief_item",
    ] * 6
    assert [item["title"] for item in result.structuredContent["attention_items"]] == [
        f"Product work {index}" for index in range(6)
    ]
    assert result.structuredContent["attention_overflow_count"] == 1
    assert admin_page.structuredContent["attention_items"] == [{
        "attention_kind": "prepared_change",
        "item_id": f"preview:{preview['id']}",
        "record_id": preview["id"],
        "title": "Prepare August 10 Onboarding Flow product-team demo",
        "why_now": "Creates the first shared Onboarding Flow product project and time-bound issue in Linear.",
        "next_action": "Review the prepared Linear change.",
        "status": "prepared",
        "updated_at": preview["updated_at"],
        "actions": ["review"],
    }]
    assert [item["attention_kind"] for item in acted.structuredContent["attention_items"]] == [
        "brief_item",
    ] * 5 + ["prepared_change"]
    assert acted.structuredContent["all_clear"] is False


@pytest.mark.anyio
async def test_prepare_context_promotion_maps_operating_errors_to_model_readable_errors(tmp_path) -> None:
    missing = tmp_path / "missing-transcript.txt"

    async with merlin_session(tmp_path) as session:
        result = await session.call_tool("prepare_context_promotion", promotion_arguments(missing))

    assert result.isError is True
    assert "source_unavailable" in result.content[0].text
    assert result.structuredContent["error"]["code"] == "source_unavailable"


@pytest.mark.anyio
async def test_approved_and_unknown_promotions_remain_visible_until_verified(tmp_path) -> None:
    transcript = tmp_path / "transcript.txt"
    transcript.write_text("private transcript body", encoding="utf-8")

    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_context_promotion", promotion_arguments(transcript))
        approved = await session.call_tool(
            "begin_context_promotion_apply",
            {
                "base_revision": prepared.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "destination_snapshot": empty_linear_snapshot(),
            },
        )
        approved_attention = await session.call_tool("read_merlin", {})
        unknown = await session.call_tool(
            "reconcile_context_promotion",
            {
                "base_revision": approved.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "read_back": {
                    "observed_at": "2026-08-06T21:00:00Z",
                    "project": None,
                    "issue": None,
                    "error": "Linear result was inconclusive.",
                },
            },
        )
        unknown_attention = await session.call_tool("read_merlin", {})
        applied = await session.call_tool(
            "reconcile_context_promotion",
            {
                "base_revision": unknown.structuredContent["revision"],
                "preview_id": prepared.structuredContent["preview"]["id"],
                "read_back": verified_linear_read_back(),
            },
        )
        applied_attention = await session.call_tool("read_merlin", {})

    assert approved.isError is False
    assert approved.structuredContent["preview"]["status"] == "approved"
    assert approved_attention.structuredContent["attention_items"][0]["status"] == "approved"
    assert unknown.structuredContent["preview"]["status"] == "unknown"
    assert unknown_attention.structuredContent["attention_items"][0]["status"] == "unknown"
    assert applied.structuredContent["preview"]["status"] == "applied"
    assert applied_attention.structuredContent["attention_items"] == []


@pytest.mark.anyio
async def test_failed_refresh_records_the_attempt_and_preserves_the_last_good_brief(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        success = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": [candidate()],
            },
        )
        failure = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": success.structuredContent["revision"],
                "outcome": "failure",
                "attempted_at": "2026-07-27T16:05:00+00:00",
                "coverage": {"calendar": {"status": "success"}},
                "errors": [{"source": "slack", "message": "Unavailable"}],
            },
        )

    assert failure.isError is False
    assert failure.structuredContent["revision"] == 2
    assert failure.structuredContent["latest_attempt"]["outcome"] == "failure"
    assert failure.structuredContent["attention_items"][0]["title"] == "Verify the sign-in"


@pytest.mark.anyio
async def test_invalid_input_returns_a_model_readable_error_and_keeps_the_server_running(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        invalid = await session.call_tool(
            "set_item_state",
            {"base_revision": 0, "item_id": "missing", "state": "invalid"},
        )
        follow_up = await session.call_tool("read_merlin", {})

    assert invalid.isError is True
    assert "invalid_item_state" in invalid.content[0].text
    assert follow_up.isError is False
    assert follow_up.structuredContent["revision"] == 0


def exchange_stdio_lines(tmp_path, lines: list[bytes], **environment: str) -> list[dict]:
    completed = subprocess.run(
        [sys.executable, "-m", "merlin_server.server"],
        input=b"".join(line + b"\n" for line in lines),
        capture_output=True,
        check=True,
        timeout=30,
        env={
            **os.environ,
            "MERLIN_STATE_DIR": str(tmp_path / "state"),
            "MERLIN_BACKUP_DIR": str(tmp_path / "backups"),
            **environment,
        },
    )
    return [json.loads(line.decode("utf-8")) for line in completed.stdout.splitlines()]


def ping(request_id: int) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "method": "ping"}).encode()


MALFORMED_LINES = pytest.mark.parametrize(
    "malformed",
    [b"{not valid json", b'{"id": 7, "method": "\xff"}', b"[" * 100_000],
    ids=["invalid-json", "invalid-utf8", "too-deeply-nested"],
)


@MALFORMED_LINES
def test_malformed_first_line_is_a_parse_error_and_keeps_the_server_running(
    tmp_path, malformed
) -> None:
    parse_error, follow_up = exchange_stdio_lines(tmp_path, [malformed, ping(1)])

    assert parse_error["id"] is None
    assert parse_error["error"]["code"] == -32700
    assert follow_up == {"jsonrpc": "2.0", "id": 1, "result": {}}


@MALFORMED_LINES
def test_malformed_later_line_does_not_reuse_the_previous_request_id(
    tmp_path, malformed
) -> None:
    first, parse_error, follow_up = exchange_stdio_lines(
        tmp_path, [ping(41), malformed, ping(42)]
    )

    assert first["id"] == 41
    assert parse_error["id"] is None
    assert parse_error["error"]["code"] == -32700
    assert follow_up == {"jsonrpc": "2.0", "id": 42, "result": {}}


@pytest.mark.parametrize("escaped_input", [True, False], ids=["escaped-input", "raw-input"])
@pytest.mark.parametrize(
    "environment",
    [
        {"PYTHONIOENCODING": "cp1252"},
        {"LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0", "PYTHONIOENCODING": ""},
    ],
    ids=["cp1252", "c-locale"],
)
def test_stdio_is_utf8_regardless_of_locale(tmp_path, environment, escaped_input) -> None:
    title = "Review the Zürich plan 計画 🔥"
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "commit_refresh",
            "arguments": {
                "base_revision": 0,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": complete_coverage(),
                "items": [{**candidate(), "title": title}],
            },
        },
    }

    [response] = exchange_stdio_lines(
        tmp_path,
        [json.dumps(request, ensure_ascii=escaped_input).encode("utf-8")],
        **environment,
    )

    stored = MerlinStore(tmp_path / "state" / "merlin.sqlite3").read()
    assert stored["visible_items"][0]["title"] == title
    assert response["result"]["structuredContent"]["attention_items"][0]["title"] == title


@pytest.mark.parametrize(
    "request_fields",
    [
        {"id": "\ud83d", "method": "ping"},
        {
            "id": 1,
            "method": "tools/call",
            "params": {"name": "read_merlin", "arguments": {"\ud83d": 1}},
        },
    ],
    ids=["request-id", "unknown-field"],
)
def test_unpaired_surrogate_in_a_response_is_replaced_and_the_server_keeps_running(
    tmp_path, request_fields
) -> None:
    request = json.dumps({"jsonrpc": "2.0", **request_fields}).encode()

    response, follow_up = exchange_stdio_lines(tmp_path, [request, ping(2)])

    # A strict JSON client rejects a lone surrogate, escaped or not.
    json.dumps(response, ensure_ascii=False).encode("utf-8")
    assert response["id"] == ("?" if request_fields["id"] == "\ud83d" else request_fields["id"])
    assert follow_up == {"jsonrpc": "2.0", "id": 2, "result": {}}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments", "unknown", "allowed"),
    [
        (
            "read_merlin",
            {"scope": "brief", "limit": 5},
            "limit",
            ["scope", "item_id", "subject_key", "offset", "in_flight_kind"],
        ),
        (
            "set_item_state",
            {"base_revision": 0, "itemId": "item-1", "state": "done"},
            "itemId",
            ["base_revision", "item_id", "state", "later_until"],
        ),
    ],
    ids=["optional-inputs", "misspelled-required-input"],
)
async def test_unknown_tool_input_names_the_allowed_fields(
    tmp_path, tool, arguments, unknown, allowed
) -> None:
    async with merlin_session(tmp_path) as session:
        result = await session.call_tool(tool, arguments)

    assert result_is_error(result)
    error = result_structured_content(result)["error"]
    assert error["code"] == "invalid_tool_input"
    assert unknown in error["message"]
    assert error["message"].endswith(f"allowed fields: {', '.join(allowed)}")


@pytest.mark.anyio
@pytest.mark.parametrize("base_revision", ["1", True, 1.0], ids=["string", "boolean", "float"])
async def test_non_integer_base_revision_is_invalid_input_without_changing_state(
    tmp_path, base_revision
) -> None:
    async with merlin_session(tmp_path) as session:
        await session.call_tool("mark_key_documents_prompted", {"base_revision": 0})
        brief_write = await session.call_tool(
            "set_user_config", {"base_revision": base_revision, "primary_work_system": "none"}
        )
        operating_write = await session.call_tool(
            "settle_operating_record",
            {
                "base_revision": base_revision,
                "record_kind": "prepared_change",
                "record_id": "preview-1",
                "resolution": "abandoned",
                "reason": "No longer needed.",
            },
        )
        after = await session.call_tool("read_merlin", {})

    for result in (brief_write, operating_write):
        assert result_is_error(result)
        error = result_structured_content(result)["error"]
        assert error["code"] == "invalid_tool_input"
        assert "base_revision" in error["message"]
    assert result_structured_content(after)["revision"] == 1


@pytest.fixture
def short_lock_timeout(monkeypatch) -> None:
    connect = sqlite3.connect
    monkeypatch.setattr(
        sqlite3,
        "connect",
        lambda *args, **kwargs: connect(*args, **{**kwargs, "timeout": 0.05}),
    )


def test_read_tools_do_not_wait_for_a_concurrent_writer(
    tmp_path, monkeypatch, short_lock_timeout
) -> None:
    monkeypatch.setenv("MERLIN_STATE_DIR", str(tmp_path))
    database = tmp_path / "merlin.sqlite3"
    MerlinStore(database)
    before = database.read_bytes()
    writer = sqlite3.connect(database)
    try:
        writer.execute("BEGIN IMMEDIATE")
        results = [
            server_module.read_merlin(scope=scope)
            for scope in ("brief", "refresh", "backlog", "preparation")
        ]
        results.append(server_module.read_merlin_operating_state())
    finally:
        writer.rollback()
        writer.close()

    assert [result["structuredContent"].get("error") for result in results] == [None] * 5
    assert database.read_bytes() == before


def test_write_lock_timeout_is_a_retryable_database_busy_error(
    tmp_path, monkeypatch, short_lock_timeout
) -> None:
    monkeypatch.setenv("MERLIN_STATE_DIR", str(tmp_path))
    database = tmp_path / "merlin.sqlite3"
    MerlinStore(database)
    arguments = {"base_revision": 0, "primary_work_system": "none"}
    writer = sqlite3.connect(database)
    try:
        writer.execute("BEGIN IMMEDIATE")
        busy = server_module.set_user_config(**arguments)
    finally:
        writer.rollback()
        writer.close()
    retried = server_module.set_user_config(**arguments)

    assert busy["isError"] is True
    assert busy["_meta"]["merlin"]["error_code"] == "database_busy"
    assert busy["structuredContent"]["error"]["code"] == "database_busy"
    assert busy["structuredContent"]["error"]["retryable"] is True
    assert "retry" in busy["content"][0]["text"].lower()
    assert retried["structuredContent"]["revision"] == 1


def test_lock_timeout_while_opening_the_database_is_database_busy(
    tmp_path, monkeypatch, short_lock_timeout
) -> None:
    MerlinStore(tmp_path / "seed" / "merlin.sqlite3")
    shutil.copytree(tmp_path / "seed", tmp_path / "state")
    monkeypatch.setenv("MERLIN_STATE_DIR", str(tmp_path / "state"))
    writer = sqlite3.connect(tmp_path / "state" / "merlin.sqlite3")
    try:
        writer.execute("BEGIN IMMEDIATE")
        busy = server_module.read_merlin()
    finally:
        writer.rollback()
        writer.close()

    assert busy["structuredContent"]["error"]["code"] == "database_busy"


def test_other_database_errors_are_not_reported_as_busy(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MERLIN_STATE_DIR", str(tmp_path))
    (tmp_path / "merlin.sqlite3").write_bytes(b"not a database" * 100)

    def query_missing_table():
        sqlite3.connect(":memory:").execute("SELECT * FROM missing_table")

    unreadable = server_module.read_merlin()
    unexpected = server_module._result_or_error(query_missing_table)()

    assert unreadable["structuredContent"]["error"]["code"] == "database_unreadable"
    assert unexpected["structuredContent"]["error"]["code"] == "internal_error"


def test_all_clear_requires_the_read_merlin_projection() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()

    assert "Use the exact phrase `All clear` only when `read_merlin` returns `all_clear: true`." in skill
    assert "Otherwise describe cached, stale, or failed state without that phrase." in skill


def test_skill_uses_one_server_owned_read_for_a_full_brief() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()

    assert 'Call `read_merlin(scope="full")` once.' in skill
    assert "Do not page the default queue or exact-read every record" in skill
    assert "three-round retrieval sequence" not in skill
    assert "request every remaining attention page" not in skill


def test_skill_recovers_refresh_conflicts_and_uses_the_attention_projection() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()

    assert "Always derive user-facing Now and Needs you from that field." in skill
    assert "Treat `brief_item` as productive work." in skill
    assert "Treat `prepared_change`, `workspace_import_preview`, `native_reconciliation`, and `key_document_unreadable` as Admin." in skill
    assert "An unknown Admin record blocks only its dependent operation chain, not unrelated brief work." in skill
    assert "page once at offset six only when the first page contains fewer than three Admin items" in skill
    assert "When `attention_overflow_count` is above zero" in skill
    assert "Prepared changes are review-only and must never be sent to `set_item_state`." in skill
    assert "make one exact read using its `record_id`" in skill
    assert "pass it as `preview_id` for `prepared_change`" in skill
    assert "The selector returns only that record and its direct dependencies." in skill

    refresh = merlin_reference("refresh")

    assert "request at most 10 results per source; widen only when evidence is insufficient" in refresh
    assert "source references containing only `source`, `id`, and optional `label`" in refresh
    assert 'On `revision_conflict`, call `read_merlin(scope="refresh")`.' in refresh
    assert "Recommit the collected result only when it still applies; otherwise recollect every configured required source." in refresh
    assert "If a refresh commit still cannot complete, record a failed attempt with `commit_refresh` and report the failure." in refresh


def test_skill_uses_instance_config_for_meeting_content_without_changing_calendar_identity() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin-meetings" / "SKILL.md").read_text()

    assert "This setting changes only this Merlin instance." in skill
    assert "It never changes Merlin's packaged default, another person's Merlin" in skill
    assert "consult its `user_config.canonical_meeting_content_source`" in skill
    assert "use the native Granola connector as the authoritative content path" in skill
    assert "Call its account-info tool before meeting discovery" in skill
    assert "Calendar event ID when Granola exposes it" in skill
    assert "If the configured source cannot resolve the occurrence, do not silently promote another provider" in skill
    assert "read the full metadata for each requested event before looking for notes" in skill
    assert "Use the occurrence's actual start and end, not a recurring series default or original start." in skill
    assert "Treat an ordinary Calendar-linked Google Doc as supporting evidence and continue meeting-record discovery." in skill
    assert "use the signed-in browser available in the current runtime to inspect Zoom Hub → My Notes" in skill
    assert "Match by timestamp and participant overlap; title is corroboration only and may differ completely." in skill
    assert "Resolve exactly one meeting occurrence, then collect every permitted, supported capture tied to it." in skill
    assert "If evidence supports more than one plausible occurrence" in skill
    assert "With no configured source, retain the default behavior and treat the matched Zoom note as authoritative." in skill
    assert "Keep raw note and transcript bodies in the provider or ephemeral run context." in skill
    assert "Do not add a Granola or Zoom connector client, custom OAuth flow, local cache reader, or custom background daemon" in skill


def test_skill_onboards_and_applies_a_linear_primary_work_system() -> None:
    skill = merlin_reference("refresh")

    assert "## Set up the primary work system" in skill
    assert "`user_config.primary_work_system` is a private, per-instance preference" in skill
    assert "Should Merlin use Linear as your primary work system?" in skill
    assert "A background Refresh must not choose for the user" in skill
    assert "query Linear first with its native connector" in skill
    assert "Which of Calendar, Gmail, and Slack do you use? If you don't say, Merlin uses all three." in skill
    assert "An unanswered source question never blocks Refresh." in skill
    assert "Never change `refresh_sources` because a connector is missing or a read failed." in skill
    assert "plus Linear when `primary_work_system` is `linear`. Read only those sources." in skill
    assert "A newer message does not outrank ready Linear work merely because it is recent." in skill
    assert "Work waiting on another owner stays visible, but it does not become Now" in skill


def test_zoom_meeting_path_requires_exact_raw_transcript_evidence() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin-meetings" / "SKILL.md").read_text()
    section = skill.split("## Reconcile meeting outcomes", 1)[1].split("\n## ", 1)[0]

    assert "top-level summary or transcript availability flags do not prove that My Notes is absent" in section
    assert "Process raw transcript items as the primary meeting evidence." in section
    assert "Generated summaries, recaps, and manual notes are supporting evidence only." in section
    assert "Prefer the native Zoom connector's exact-asset response" in section
    assert "`my_notes.transcript.transcript_items`" in section
    assert "Browser inspection is an interactive recovery path" in section
    assert "emit an explicit transcript coverage alert in **Needs you**" in section
    assert "unavailable, empty, unreadable, or blocked by authentication" in section
    assert "must not suppress this alert" in section
    assert "never substitute for the requested occurrence" in section
    assert "When Zoom is the configured source or the default path" in section


def test_skill_uses_only_an_exact_occurrence_dated_notes_section_as_a_partial_fallback() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin-meetings" / "SKILL.md").read_text()
    section = skill.split("## Reconcile meeting outcomes", 1)[1].split("\n## ", 1)[0]

    assert "only after permitted meeting-record discovery cannot resolve an authoritative capture" in section
    assert "exactly one Calendar-attached Google Doc contains exactly one bounded section" in section
    assert "explicitly names the occurrence's actual Calendar date" in section
    assert "Read the candidate through the native Google Drive connector." in section
    assert "Read only that bounded section, not the rest of the document." in section
    assert "document title, position, modified time, or nearby undated text" in section
    assert "the dated section is absent or more than one attached document or section plausibly matches" in section
    assert "stop with an explicit evidence-coverage gap" in section
    assert "Always label this fallback `partial coverage`" in section
    assert "never treat it as authoritative or use missing text as evidence that no outcome exists" in section
    assert "document locator, version, and exact section marker" in section


def test_meeting_reconciliation_contract_is_many_to_many_and_trigger_neutral() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin-meetings" / "SKILL.md").read_text()
    section = skill.split("## Reconcile meeting outcomes", 1)[1].split("\n## ", 1)[0]

    assert "A meeting occurrence scopes evidence; it does not identify work." in section
    assert "One occurrence may concern many Linear projects and issues" in section
    assert "one project or issue may recur across many occurrences or exist without a meeting" in section
    assert "Do not add or require meeting-derived Linear labels, tags, or custom fields." in section
    assert "Treat multiple captures that resolve to the same occurrence as one evidence set." in section
    assert "regardless of when, why, or for whom they were created" in section
    assert "Do not infer ownership from whose Merlin or transcript surfaced the outcome." in section
    assert "Do not infer a decision or owner unless the evidence makes the actor and commitment explicit." in section
    assert "later evidence supersedes an earlier outcome only when it explicitly changes it" in section
    assert "unowned or neutral work" in section
    assert "overlapping or competing Linear representations" in section
    assert "Repeated discussion is a no-op unless it changes" in section
    assert "Exactly one designated canonical scheduled Merlin run" in section
    assert "runs the normal `Refresh Merlin` first" in section
    assert "This is not a second meeting-only job" in section
    assert "ordinary interactive Refreshes do not automatically trigger it" in section
    assert "every other personal scheduled Merlin run must not repeat either scheduled reconciliation phase" in section
    assert "The local Merlin plugin does not schedule or poll." in section
    assert "older than the 20-minute settling window" in section
    assert "bounded lookback that overlaps the previous successful coverage" in section
    assert "If no occurrence is due, skip the meeting phase." in section
    assert "occurrence identity plus the sorted capture locators and versions as the evidence key" in section
    assert "include the IDs and current versions of relevant Linear objects in the result fingerprint" in section
    assert "an unchanged neutral outcome is quiet even when a later meeting repeats it" in section
    assert "Do not add Merlin persistence solely for scheduling or deduplication." in section
    assert "its meeting phase writes nothing to Merlin state" in section
    assert "Never create or update Linear or post to Slack from this read-only meeting phase." in section


@pytest.mark.anyio
async def test_key_documents_round_trip_through_the_server(tmp_path) -> None:
    document = {
        "source": "gdrive",
        "locator": "https://docs.google.com/document/d/abc123/edit",
        "title": "Merlin product spec",
        "purpose": "Authoritative product boundaries and onboarding intent.",
        "project": "Merlin",
    }
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        schema = tools["set_key_document"].inputSchema
        assert schema["required"] == ["base_revision", "action"]
        assert schema["properties"]["action"]["enum"] == ["add", "update", "remove"]
        assert schema["properties"]["document"]["anyOf"][0]["additionalProperties"] is False
        assert set(schema["properties"]["document"]["anyOf"][0]["properties"]) == {"source", "locator", "title", "purpose", "project"}
        assert tools["mark_key_documents_prompted"].inputSchema["required"] == ["base_revision"]

        empty = await session.call_tool("read_merlin", {"scope": "refresh"})
        assert empty.structuredContent["key_documents"] == []
        assert empty.structuredContent["key_documents_prompted_at"] is None

        prompted = await session.call_tool("mark_key_documents_prompted", {"base_revision": 0})
        assert prompted.isError is False
        assert isinstance(prompted.structuredContent["key_documents_prompted_at"], str)

        added = await session.call_tool("set_key_document", {"base_revision": 1, "action": "add", "document": document})
        assert added.isError is False
        assert added.structuredContent["revision"] == 2
        saved = added.structuredContent["key_documents"][0]
        assert saved["title"] == "Merlin product spec"
        assert "Saved key document" in added.content[0].text

        removed = await session.call_tool("set_key_document", {"base_revision": 2, "action": "remove", "document_id": saved["document_id"]})
        assert removed.structuredContent["key_documents"] == []
        assert "Removed key document" in removed.content[0].text

        stale = await session.call_tool("set_key_document", {"base_revision": 0, "action": "add", "document": document})
        assert stale.isError is True
        assert stale.structuredContent["error"]["code"] == "revision_conflict"
        assert stale.structuredContent["revision"] == 3


@pytest.mark.anyio
async def test_user_config_round_trips_through_the_server_and_every_read_scope(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        schema = tools["set_user_config"].inputSchema
        assert schema["required"] == ["base_revision"]
        assert schema["additionalProperties"] is False
        assert schema["properties"]["canonical_meeting_content_source"] == {
            "anyOf": [
                {"type": "string", "enum": ["granola", "zoom"]},
                {"type": "null"},
            ]
        }
        assert schema["properties"]["primary_work_system"] == {
            "anyOf": [
                {"type": "string", "enum": ["linear", "none"]},
                {"type": "null"},
            ]
        }
        assert schema["properties"]["backup"]["anyOf"][0]["required"] == [
            "provider",
            "account_email",
            "folder_id",
            "folder_url",
            "cadence_days",
        ]

        backup = {
            "provider": "google_drive",
            "account_email": "owner@example.com",
            "folder_id": "drive-folder-1",
            "folder_url": "https://drive.google.com/drive/folders/drive-folder-1",
            "cadence_days": 7,
        }

        configured = await session.call_tool(
            "set_user_config",
            {
                "base_revision": 0,
                "canonical_meeting_content_source": "granola",
                "primary_work_system": "linear",
                "backup": backup,
            },
        )
        assert configured.isError is False
        assert configured.structuredContent["user_config"] == {
            "canonical_meeting_content_source": "granola",
            "primary_work_system": "linear",
            "backup": backup,
            "refresh_sources": None,
        }
        assert configured.structuredContent["backup_status"]["due"] is True
        assert configured.structuredContent["maintenance_actions"] == ["backup"]

        recorded = await session.call_tool(
            "record_backup_receipt",
            {
                "base_revision": configured.structuredContent["revision"],
                "provider": "google_drive",
                "account_email": "owner@example.com",
                "folder_id": "drive-folder-1",
                "database_file_id": "database-file-1",
                "metadata_file_id": "metadata-file-1",
                "snapshot_filename": "merlin-20260727.sqlite3",
                "snapshot_created_at": NOW,
                "size_bytes": 2269184,
                "sha256": "a" * 64,
            },
        )
        assert recorded.isError is False
        assert recorded.structuredContent["backup_status"]["due"] is False
        assert recorded.structuredContent["maintenance_actions"] == []

        for arguments in ({}, {"scope": "refresh"}, {"scope": "backlog"}):
            read = await session.call_tool("read_merlin", arguments)
            assert read.structuredContent["user_config"] == {
                "canonical_meeting_content_source": "granola",
                "primary_work_system": "linear",
                "backup": backup,
                "refresh_sources": None,
            }
            assert read.structuredContent["backup_status"]["reason"] == "current"

        stale = await session.call_tool(
            "set_user_config",
            {"base_revision": 0, "canonical_meeting_content_source": "zoom"},
        )
        assert stale.isError is True
        assert stale.structuredContent["error"]["code"] == "revision_conflict"


@pytest.mark.anyio
async def test_refresh_sources_round_trip_through_the_server_and_every_read_scope(tmp_path) -> None:
    async with merlin_session(tmp_path) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        assert tools["set_user_config"].inputSchema["properties"]["refresh_sources"] == {
            "anyOf": [
                {
                    "type": "array",
                    "items": {"type": "string", "enum": ["calendar", "gmail", "slack"]},
                    "uniqueItems": True,
                },
                {"type": "null"},
            ]
        }

        configured = await session.call_tool(
            "set_user_config", {"base_revision": 0, "refresh_sources": ["calendar"]}
        )
        assert configured.isError is False
        assert configured.structuredContent["user_config"]["refresh_sources"] == ["calendar"]

        empty = await session.call_tool(
            "set_user_config", {"base_revision": 1, "refresh_sources": []}
        )
        assert empty.isError is True
        assert empty.structuredContent["error"]["code"] == "no_refresh_sources"

        committed = await session.call_tool(
            "commit_refresh",
            {
                "base_revision": 1,
                "outcome": "success",
                "attempted_at": NOW,
                "coverage": {"calendar": complete_coverage()["calendar"]},
                "items": [],
            },
        )
        assert committed.isError is False
        assert list(committed.structuredContent["brief"]["coverage"]) == ["calendar"]

        for scope in ("brief", "refresh", "backlog", "full"):
            read = await session.call_tool("read_merlin", {"scope": scope})
            assert read.structuredContent["user_config"]["refresh_sources"] == ["calendar"]

        cleared = await session.call_tool(
            "set_user_config", {"base_revision": 2, "refresh_sources": None}
        )
        assert cleared.structuredContent["user_config"]["refresh_sources"] is None


def test_skill_sets_up_key_documents_once_and_consults_them_by_purpose() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()
    key_documents = merlin_reference("key-documents")
    refresh = merlin_reference("refresh")
    capture = merlin_reference("capture")

    assert "## Set up key documents" in key_documents
    assert "If `key_documents` is empty and `key_documents_prompted_at` is null, offer setup once in one sentence" in key_documents
    assert "call `mark_key_documents_prompted` whether or not the user accepts" in key_documents
    assert "Read each candidate with the native connector to confirm its title and that the user has access" in key_documents
    assert "at most 10 key documents" in key_documents
    assert "call `set_key_document` per entry with the current revision" in key_documents
    assert "Never store or echo document bodies" in key_documents
    assert "consider `key_documents` titles and purposes when ranking and writing why-now; do not read document bodies during Refresh" in refresh
    assert "read the body of a key document whose purpose matches the item before fetching broader Drive, vault, or Zoom context" in skill
    assert "use a matching key document for project context before widening the search" in capture
    assert "treat matching key documents as authoritative source candidates" in merlin_reference("execution-handoff").lower()
    assert "treat matching key documents as authoritative source candidates" in merlin_reference("workspace-reconcile").lower()


def test_skill_checks_due_backups_without_creating_a_second_scheduler() -> None:
    skill = merlin_reference("refresh")

    assert "## Configure and maintain backups" in skill
    assert "private per-instance settings in `user_config.backup`" in skill
    assert "when `backup_status.due` is true" in skill
    assert '`maintenance_actions: ["backup"]`' in skill
    assert "a week without a loop produces no background run" in skill
    assert "Never upload the live database file" in skill
    assert "read both files back by provider ID" in skill
    assert "do not call `record_backup_receipt`" in skill
    assert "It does not authorize sharing, moving, overwriting, or deleting" in skill


@pytest.mark.anyio
async def test_unreadable_key_documents_surface_as_attention_items(tmp_path) -> None:
    document = {
        "source": "gdrive",
        "locator": "https://docs.google.com/document/d/abc123/edit",
        "title": "Merlin product spec",
        "purpose": "Authoritative product boundaries and onboarding intent.",
        "project": "Merlin",
    }
    async with merlin_session(tmp_path) as session:
        schema = {tool.name: tool for tool in (await session.list_tools()).tools}["verify_key_documents"].inputSchema
        assert schema["required"] == ["base_revision", "results"]
        assert schema["properties"]["results"]["items"]["additionalProperties"] is False

        added = await session.call_tool("set_key_document", {"base_revision": 0, "action": "add", "document": document})
        document_id = added.structuredContent["key_documents"][0]["document_id"]

        broken = await session.call_tool(
            "verify_key_documents",
            {"base_revision": 1, "results": [{"document_id": document_id, "status": "unreadable", "error": "Drive returned 404"}]},
        )
        assert broken.isError is False
        assert "1 unreadable" in broken.content[0].text
        item = broken.structuredContent["attention_items"][-1]
        assert item["attention_kind"] == "key_document_unreadable"
        assert item["item_id"] == f"key-document:{document_id}"
        assert item["record_id"] == document_id
        assert item["title"] == "Key document unreadable: Merlin product spec"
        assert "Drive returned 404" in item["why_now"]
        assert broken.structuredContent["all_clear"] is False

        read = await session.call_tool("read_merlin", {})
        assert [entry["attention_kind"] for entry in read.structuredContent["attention_items"]] == ["key_document_unreadable"]

        full = await session.call_tool("read_merlin", {"scope": "full"})
        full_item = full.structuredContent["attention_items"][0]
        assert full_item["full_brief_context"]["project_keys"] == [
            {
                "kind": "project",
                "key": "Merlin",
                "name": "Merlin",
                "source": "key_document.project",
            }
        ]
        assert full_item["full_brief_context"]["state"]["needs_user"] is True

        fixed = await session.call_tool(
            "verify_key_documents",
            {"base_revision": 2, "results": [{"document_id": document_id, "status": "readable"}]},
        )
        assert fixed.structuredContent["attention_items"] == []
        assert "0 unreadable" in fixed.content[0].text


def test_skill_verifies_and_cites_key_documents() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()
    refresh = merlin_reference("refresh")
    key_documents = merlin_reference("key-documents")
    reconcile = merlin_reference("workspace-reconcile")

    assert "call `verify_key_documents` once with every result" in refresh
    assert "Use the returned revision as `base_revision` for `commit_refresh`" in refresh
    assert "A key document read failure never changes the configured required-source contract." in refresh
    assert '{"source": "key_document", "id": "<document_id>", "label": "<title>"}' in refresh
    assert "consulting nothing records nothing" in skill
    assert "For a `key_document_unreadable` attention item" in key_documents
    assert "Do not guess a new locator." in key_documents
    assert '`source: "key_document"` and its title and locator in `query_boundary`' in reconcile


def _age_operating_records(state_dir, days: int) -> None:
    from datetime import timedelta
    old = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with sqlite3.connect(Path(state_dir) / "merlin.sqlite3") as connection:
        connection.execute("UPDATE operating_native_reconciliations SET created_at = ?, updated_at = ?", (old, old))
        connection.execute("UPDATE operating_native_reconciliation_applications SET started_at = ?, updated_at = ?", (old, old))
        connection.execute("UPDATE operating_workspace_imports SET created_at = ?, updated_at = ?", (old, old))
        connection.execute("UPDATE operating_previews SET created_at = ?, updated_at = ?", (old, old))


@pytest.mark.anyio
async def test_old_prepared_records_move_to_the_backlog_and_settlement_clears_them(tmp_path) -> None:
    arguments = native_reconciliation_arguments()
    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_native_reconciliation", arguments)
        native_id = prepared.structuredContent["native_reconciliation"]["id"]
        workspace = await session.call_tool("prepare_workspace_import", {**workspace_import_arguments(), "base_revision": prepared.structuredContent["revision"]})
        workspace_id = workspace.structuredContent["workspace_import"]["id"]

        fresh = await session.call_tool("read_merlin", {})
        assert [item["attention_kind"] for item in fresh.structuredContent["attention_items"]] == ["workspace_import_preview", "native_reconciliation"]
        assert fresh.structuredContent["attention_backlog_count"] == 0

        _age_operating_records(tmp_path, days=3)
        aged = await session.call_tool("read_merlin", {})
        assert aged.structuredContent["attention_items"] == []
        backlog = await session.call_tool("read_merlin", {"scope": "backlog"})
        assert [item["item_id"] for item in backlog.structuredContent["backlog_items"]] == [
            f"native-reconciliation:{native_id}", f"workspace-import:{workspace_id}",
        ]
        assert aged.structuredContent["attention_backlog_count"] == 2
        assert aged.structuredContent["all_clear"] is False  # no successful refresh yet

        refreshed = await session.call_tool("commit_refresh", {
            "base_revision": 0, "outcome": "success", "attempted_at": datetime.now(timezone.utc).isoformat(),
            "coverage": complete_coverage(), "items": [],
        })
        assert refreshed.structuredContent["attention_items"] == []
        assert refreshed.structuredContent["attention_backlog_count"] == 2
        assert refreshed.structuredContent["all_clear"] is True

        settled = await session.call_tool("settle_operating_record", {
            "base_revision": workspace.structuredContent["revision"], "record_kind": "native_reconciliation",
            "record_id": native_id, "resolution": "abandoned", "reason": "Superseded by the August 17 check-in.",
        })
        assert settled.isError is False, settled.content[0].text
        assert settled.structuredContent["native_reconciliation"]["status"] == "abandoned"
        assert "Abandoned" in settled.content[0].text
        assert "this call issued no provider mutation" in settled.content[0].text
        after = await session.call_tool("read_merlin", {})
        assert after.structuredContent["attention_backlog_count"] == 1
        after_backlog = await session.call_tool("read_merlin", {"scope": "backlog"})
        assert [item["item_id"] for item in after_backlog.structuredContent["backlog_items"]] == [f"workspace-import:{workspace_id}"]

        exact = await session.call_tool("read_merlin_operating_state", {"native_reconciliation_id": native_id})
        assert exact.structuredContent["native_reconciliations"][0]["settlement"]["reason"] == "Superseded by the August 17 check-in."


@pytest.mark.anyio
async def test_backlog_is_an_explicit_bounded_page_not_part_of_default_orientation(
    tmp_path,
) -> None:
    arguments = native_reconciliation_arguments()
    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_native_reconciliation", arguments)
        await session.call_tool(
            "prepare_workspace_import",
            {
                **workspace_import_arguments(),
                "base_revision": prepared.structuredContent["revision"],
            },
        )
        _age_operating_records(tmp_path, days=3)
        orientation = await session.call_tool("read_merlin", {})
        backlog = await session.call_tool(
            "read_merlin", {"scope": "backlog", "offset": 1}
        )
        native_backlog = await session.call_tool(
            "read_merlin",
            {
                "scope": "backlog",
                "in_flight_kind": "native_reconciliation",
            },
        )

    assert "attention_backlog" not in orientation.structuredContent
    assert orientation.structuredContent["attention_backlog_count"] == 2
    assert set(backlog.structuredContent) == {
        "projection_version",
            "revision",
            "user_config",
            "backup_status",
            "backlog_items",
        "backlog_count",
        "backlog_offset",
        "backlog_overflow_count",
        "in_flight_items",
        "in_flight_count",
        "in_flight_overflow_count",
    }
    assert backlog.structuredContent["backlog_count"] == 2
    assert backlog.structuredContent["backlog_offset"] == 1
    assert len(backlog.structuredContent["backlog_items"]) == 1
    assert backlog.structuredContent["backlog_overflow_count"] == 0
    assert backlog.structuredContent["in_flight_items"] == []
    assert native_backlog.isError is False
    assert native_backlog.structuredContent["in_flight_items"] == []


def test_backlog_kind_filter_selects_native_records_before_bounding() -> None:
    from merlin_server.server import _bounded_backlog_projection

    def in_flight_item(attention_kind: str, index: int) -> dict:
        return {
            "attention_kind": attention_kind,
            "item_id": f"{attention_kind}:{index}",
            "record_id": str(index),
            "title": f"Record {index}",
            "why_now": "An approved write is still in flight.",
            "next_action": "Read the provider target.",
            "status": "approved",
            "updated_at": f"2026-08-{index + 1:02d}T12:00:00+00:00",
            "actions": ["review"],
        }

    projection = {
        "projection_version": 2,
        "revision": 7,
        "user_config": {},
        "backup_status": {},
        "attention_backlog": [],
        "attention_items": [
            *[
                in_flight_item("workspace_import_preview", index)
                for index in range(6)
            ],
            in_flight_item("native_reconciliation", 7),
            in_flight_item("native_reconciliation", 6),
        ],
    }

    unfiltered = _bounded_backlog_projection(projection)
    native = _bounded_backlog_projection(
        projection, in_flight_kind="native_reconciliation"
    )

    assert unfiltered["in_flight_count"] == 8
    assert unfiltered["in_flight_overflow_count"] == 2
    assert all(
        item["attention_kind"] != "native_reconciliation"
        for item in unfiltered["in_flight_items"]
    )
    assert [item["record_id"] for item in native["in_flight_items"]] == ["6", "7"]
    assert native["in_flight_count"] == 2
    assert native["in_flight_overflow_count"] == 0


@pytest.mark.anyio
async def test_refresh_scope_adds_key_document_configuration_to_bounded_orientation(
    tmp_path,
) -> None:
    document = {
        "source": "google_drive",
        "locator": "drive://merlin-product-spec",
        "title": "Merlin product spec",
        "purpose": "Product decisions",
    }
    async with merlin_session(tmp_path) as session:
        added = await session.call_tool(
            "set_key_document",
            {"base_revision": 0, "action": "add", "document": document},
        )
        refresh = await session.call_tool("read_merlin", {"scope": "refresh"})

    assert added.isError is False
    assert refresh.structuredContent["projection_version"] == 2
    assert refresh.structuredContent["key_documents"][0]["title"] == (
        "Merlin product spec"
    )
    assert "items" not in (refresh.structuredContent["brief"] or {})
    assert "visible_items" not in refresh.structuredContent


@pytest.mark.anyio
async def test_approved_and_unknown_records_stay_primary_regardless_of_age(tmp_path) -> None:
    arguments = native_reconciliation_arguments()
    operation = arguments["operations"][0]
    async with merlin_session(tmp_path) as session:
        prepared = await session.call_tool("prepare_native_reconciliation", arguments)
        native = prepared.structuredContent["native_reconciliation"]
        approved = await session.call_tool("begin_native_reconciliation_apply", {
            "base_revision": prepared.structuredContent["revision"],
            "native_reconciliation_id": native["id"],
            "approved_native_reconciliation_id": native["id"],
            "manifest_hash": native["manifest_hash"],
            "source_versions": [dict(arguments["source_versions"][0], observed_at="2026-08-07T15:10:00Z")],
            "target_observations": [{"operation_id": operation["id"], "observed_at": "2026-08-07T15:11:00Z", "target": operation["target"], "values": operation["before"]}],
        })
        assert approved.isError is False, approved.content[0].text
        _age_operating_records(tmp_path, days=10)
        projection = await session.call_tool("read_merlin", {})
        items = projection.structuredContent["attention_items"]
        assert [(item["attention_kind"], item["status"]) for item in items] == [("native_reconciliation", "approved")]
        assert projection.structuredContent["attention_backlog_count"] == 0

        blocked = await session.call_tool("settle_operating_record", {
            "base_revision": approved.structuredContent["revision"], "record_kind": "native_reconciliation",
            "record_id": native["id"], "resolution": "abandoned", "reason": "Not needed.",
        })
        assert blocked.isError is True
        assert blocked.structuredContent["error"]["code"] == "observation_required"
        retained = await session.call_tool("read_merlin", {})
        assert [item["status"] for item in retained.structuredContent["attention_items"]] == ["approved"]


def test_skill_tidies_the_backlog_and_names_the_observed_target() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()
    backlog = merlin_reference("attention-backlog")
    reconcile = merlin_reference("workspace-reconcile")

    assert "`attention_backlog_count` counts prepared records older than a day and older than the current brief; they are not Now or Needs you." in skill
    assert "## Tidy the attention backlog" in backlog
    assert 'Call `read_merlin` with `scope: "backlog"`' in backlog
    assert "list `backlog_items` newest first" in backlog
    assert "It is local only; it never writes to Linear or GitHub." in backlog
    assert "Never abandon a record the user has not named." in backlog
    assert "may be abandoned only while every operation is still `pending`" in backlog
    assert 'call `settle_operating_record` with `resolution: "abandoned"` and the read-backs in `observations`' in backlog
    assert 'call `settle_operating_record` with `resolution: "superseded"` and every unresolved read-back in `observations`' in backlog
    assert "This local settlement preserves prior applied receipts and never mutates the provider." in backlog
    assert "An `unknown` prepared change follows the same fail-closed rule." in backlog
    assert "Age alone never resolves a record." in backlog
    assert "In `read_back.observed_target_id`, supply the canonical id of the provider object you read back" in reconcile
    assert "never the acting user or `null`" in reconcile
    for text in (skill, backlog, reconcile):
        assert "provider_identity" not in text


def test_skill_uses_distinct_refresh_and_apply_reads_for_reconciliation() -> None:
    skill = merlin_reference("workspace-reconcile")
    section = skill.split("## Reconcile existing workspace truth", 1)[1]

    ordered_policies = (
        "Reread every approval-bound source and target in one parallel batch.",
        "Use that batch to recompute and prepare the refreshed reconciliation.",
        "Stop for a new decision when the manifest hash changes or required coverage or authority degrades.",
        "reread the same approval-bound sources and targets once more in a second parallel batch.",
        "observation timestamps must be strictly later than the refreshed preview's source timestamps.",
        "Never reuse the batch that created the refreshed preview",
        "When the second batch still matches the refreshed source versions and every target before-value",
        "call `begin_native_reconciliation_apply` on the refreshed ID",
        "`approved_native_reconciliation_id` set to the exact reconciliation ID bound to the informed approval",
        "Use the revision, ID, hash, and operations already returned by preparation",
        "mutation, exact provider reread, and `record_native_reconciliation_operation` as one sequential call chain",
    )

    for policy in ordered_policies:
        assert policy in section
    assert [section.index(policy) for policy in ordered_policies] == sorted(
        section.index(policy) for policy in ordered_policies
    )


def test_skill_reuses_only_a_fully_informed_approval_for_closure_reconciliation() -> None:
    skill = merlin_reference("workspace-reconcile")
    section = skill.split("## Reconcile existing workspace truth", 1)[1]

    assert "already contains informed approval for the exact shared change" in section
    assert "every provider, target, action, proposed before/after outcome, and practical consequence" in section
    assert "a bare `do it` or `finish up` without that disclosure does not count" in section
    assert "continue without another approval question" in section
    assert "audit information, not a separate human decision" in section


def test_canonical_scheduled_cycle_reconciles_only_one_stale_native_write() -> None:
    skill = merlin_reference("refresh")
    section = skill.split(
        "## Reconcile one stale in-flight native write", 1
    )[1].split("\n## ", 1)[0]

    assert "only in the designated canonical scheduled Merlin cycle" in section
    assert "Ordinary interactive Refreshes and noncanonical personal runs do not invoke it." in section
    assert "never replay a provider mutation" in section
    assert '`scope: "backlog"` and `in_flight_kind: "native_reconciliation"`' in section
    assert "Inspect at most one record per scheduled run" in section
    assert "at least 24 hours old" in section
    assert 'read_merlin_operating_state(native_reconciliation_id="<record_id>")' in section
    assert "Classify every fresh value against the operation's approved before-state and after-state" in section
    assert "record_native_reconciliation_operation" in section
    assert "one fresh before-state observation in `observations` for every operation that is not `applied`" in section
    assert "Age selects the candidate; provider evidence decides the outcome." in section


def test_daily_reconciliation_adds_today_only_when_priority_is_requested() -> None:
    skill = (
        Path(__file__).parents[1]
        / "skills"
        / "daily-work-reconciliation"
        / "SKILL.md"
    ).read_text()

    assert "include this only when the user asks for planning, priorities, or what to do next" in skill
    assert "one primary execution lane, one bounded coordination action, and the current blocker or `None`" in skill


def test_readme_describes_cope_as_optional() -> None:
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text().split())

    assert "## Optional companion: Cope" in readme
    assert "Without Cope nothing breaks" in readme
