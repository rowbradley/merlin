"""Durable, local operating-memory records for supervised Merlin promotions."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from .database import initialize_database, secure_existing_database
from .store import default_database_path

_SETTLEMENT_KINDS = ("native_reconciliation", "workspace_import", "prepared_change")
_SETTLEMENT_RESOLUTIONS = ("abandoned", "superseded")
# Each kind's table, and the column that identifies the external change it would make.
_SETTLEMENT_TABLES = {
    "native_reconciliation": ("operating_native_reconciliations", "manifest_hash"),
    "workspace_import": ("operating_workspace_imports", "proposal"),
    "prepared_change": ("operating_previews", "destination"),
}

_BASE_OPERATING_TABLES = frozenset(
    {"operating_meta", "operating_sources", "operating_mandates", "operating_previews"}
)
_OPERATING_TABLES = _BASE_OPERATING_TABLES | {
    "operating_promotion_applications",
    "operating_workspace_imports",
    "operating_workspace_import_applications",
    "operating_native_reconciliations",
    "operating_native_reconciliation_applications",
    "operating_native_reconciliation_operations",
    "operating_settlements",
}

_MAX_LOCATOR = 2_048
_MAX_KEY = 200
_MAX_SHORT_TEXT = 500
_MAX_LONG_TEXT = 2_000
_MAX_NATIVE_DESCRIPTION = 20_000
_MAX_EVIDENCE_LOCATOR = 1_024
_MAX_ARTIFACT = 1_024
_CHECKED_OUT_LABEL = "Checked out"
_DESTINATION_SNAPSHOT_FIELDS = frozenset(
    {"observed_at", "team", "labels", "assignee", "project_matches", "issue_matches"}
)
_READ_BACK_FIELDS = frozenset({"observed_at", "project", "issue", "error"})
_TEAM_FIELDS = frozenset({"id", "key", "name"})
_LABEL_FIELDS = frozenset({"id", "name"})
_ASSIGNEE_FIELDS = frozenset({"id", "email", "name"})
_PROJECT_MATCH_FIELDS = frozenset({"id", "name", "url", "team_id"})
_PROJECT_READ_BACK_FIELDS = _PROJECT_MATCH_FIELDS | {"team_id"}
_ISSUE_MATCH_FIELDS = frozenset({"id", "identifier", "title", "url", "project_id"})
_ISSUE_READ_BACK_FIELDS = _ISSUE_MATCH_FIELDS | {
    "description", "team_id", "assignee_id", "priority", "due_date", "labels"
}
_MAX_READ_BACKS = 20
_MAX_WORKSPACE_SOURCES = 10
_MAX_WORKSPACE_PROJECTS = 10
_MAX_WORKSPACE_ISSUES = 50
_MAX_DESTINATION_PROJECTS = 50
_MAX_DESTINATION_ISSUES = 250
_MAX_DESTINATION_LABELS = 250
_MAX_WORKSPACE_PAYLOAD = 200_000
_MAX_NATIVE_OPERATIONS = 30
_MAX_NATIVE_SOURCES = 20
_MAX_NATIVE_COVERAGE = 20
_MAX_NATIVE_PAYLOAD = 200_000
_MANAGED_BRIEF_START = "<!-- merlin:brief:start -->"
_MANAGED_BRIEF_END = "<!-- merlin:brief:end -->"


def _string_schema(limit: int, *, enum: tuple[str, ...] = (), format: str | None = None) -> dict:
    schema: dict = {"type": "string", "minLength": 1, "maxLength": limit}
    if enum:
        schema["enum"] = list(enum)
    if format is not None:
        schema["format"] = format
    return schema


def _closed_object_schema(properties: dict[str, dict]) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_PROMOTION_INPUT_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "source": _closed_object_schema(
            {
                "kind": _string_schema(_MAX_SHORT_TEXT, enum=("direct_file", "codex_thread")),
                "locator": _string_schema(_MAX_LOCATOR),
                "occurred_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
                "sharing_scope": _string_schema(_MAX_SHORT_TEXT, enum=("private", "shared")),
            }
        ),
        "mandate": _closed_object_schema(
            {
                "key": _string_schema(_MAX_KEY),
                "outcome": _string_schema(_MAX_LONG_TEXT),
                "scope": _string_schema(_MAX_LONG_TEXT),
                "authority": _string_schema(_MAX_LONG_TEXT),
                "completion": _string_schema(_MAX_LONG_TEXT),
                "stop_conditions": _string_schema(_MAX_LONG_TEXT),
            }
        ),
        "candidate": _closed_object_schema(
            {
                "kind": _string_schema(_MAX_SHORT_TEXT, enum=("commitment",)),
                "title": _string_schema(_MAX_SHORT_TEXT),
                "summary": _string_schema(_MAX_LONG_TEXT),
                "owner": _string_schema(_MAX_SHORT_TEXT),
                "due_date": {
                    "anyOf": [_string_schema(_MAX_SHORT_TEXT, format="date"), {"type": "null"}]
                },
                "project_scope": _string_schema(_MAX_SHORT_TEXT),
                "evidence_locator": _string_schema(_MAX_EVIDENCE_LOCATOR),
            }
        ),
        "destination": _closed_object_schema(
            {
                "system": _string_schema(_MAX_SHORT_TEXT, enum=("linear",)),
                "operation": _string_schema(
                    _MAX_SHORT_TEXT,
                    enum=("create_project_and_issue", "ensure_project_and_create_issue"),
                ),
                "target": _string_schema(_MAX_SHORT_TEXT),
                "payload": _closed_object_schema(
                    {
                        "project_name": _string_schema(_MAX_SHORT_TEXT),
                        "issue_title": _string_schema(_MAX_SHORT_TEXT),
                        "description_label": _string_schema(_MAX_SHORT_TEXT),
                        "description": _string_schema(_MAX_LONG_TEXT),
                        "assignee": {
                            "anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]
                        },
                        "priority": _string_schema(_MAX_SHORT_TEXT),
                        "due_date": {
                            "anyOf": [_string_schema(_MAX_SHORT_TEXT, format="date"), {"type": "null"}]
                        },
                        "artifact": _string_schema(_MAX_ARTIFACT),
                    }
                ),
                "consequence": _string_schema(_MAX_LONG_TEXT),
            }
        ),
    }
)

_SOURCE_FIELDS = frozenset(_PROMOTION_INPUT_SCHEMA["properties"]["source"]["properties"])
_MANDATE_FIELDS = frozenset(_PROMOTION_INPUT_SCHEMA["properties"]["mandate"]["properties"])
_CANDIDATE_FIELDS = frozenset(_PROMOTION_INPUT_SCHEMA["properties"]["candidate"]["properties"])
_DESTINATION_FIELDS = frozenset(_PROMOTION_INPUT_SCHEMA["properties"]["destination"]["properties"])
_DESTINATION_PAYLOAD_FIELDS = frozenset(
    _PROMOTION_INPUT_SCHEMA["properties"]["destination"]["properties"]["payload"]["properties"]
)

_TEAM_SCHEMA = _closed_object_schema({field: _string_schema(_MAX_SHORT_TEXT) for field in ("id", "key", "name")})
_LABEL_SCHEMA = _closed_object_schema(
    {field: _string_schema(_MAX_SHORT_TEXT) for field in ("id", "name")}
)
_ASSIGNEE_SCHEMA = _closed_object_schema(
    {field: _string_schema(_MAX_SHORT_TEXT) for field in ("id", "email", "name")}
)
_PROJECT_MATCH_SCHEMA = _closed_object_schema(
    {field: _string_schema(_MAX_LOCATOR) for field in ("id", "name", "url", "team_id")}
)
_ISSUE_MATCH_SCHEMA = _closed_object_schema(
    {field: _string_schema(_MAX_LOCATOR) for field in ("id", "identifier", "title", "url", "project_id")}
)
_PROJECT_READ_BACK_SCHEMA = _closed_object_schema(
    {**_PROJECT_MATCH_SCHEMA["properties"], "team_id": _string_schema(_MAX_SHORT_TEXT)}
)
_ISSUE_READ_BACK_SCHEMA = _closed_object_schema(
    {
        **_ISSUE_MATCH_SCHEMA["properties"],
        "description": _string_schema(_MAX_NATIVE_DESCRIPTION),
        "team_id": _string_schema(_MAX_SHORT_TEXT),
        "assignee_id": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
        "priority": _string_schema(_MAX_SHORT_TEXT),
        "due_date": {"anyOf": [_string_schema(_MAX_SHORT_TEXT, format="date"), {"type": "null"}]},
        "labels": {
            "type": "array",
            "items": _string_schema(_MAX_SHORT_TEXT),
            "maxItems": _MAX_DESTINATION_LABELS,
        },
    }
)
_BEGIN_APPLY_INPUT_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "preview_id": _string_schema(64),
        "destination_snapshot": _closed_object_schema(
            {
                "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
                "team": _TEAM_SCHEMA,
                "labels": {
                    "type": "array",
                    "items": _LABEL_SCHEMA,
                    "maxItems": _MAX_DESTINATION_LABELS,
                },
                "assignee": {"anyOf": [_ASSIGNEE_SCHEMA, {"type": "null"}]},
                "project_matches": {"type": "array", "items": _PROJECT_MATCH_SCHEMA, "maxItems": 10},
                "issue_matches": {"type": "array", "items": _ISSUE_MATCH_SCHEMA, "maxItems": 10},
            }
        ),
    }
)
_RECONCILIATION_INPUT_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "preview_id": _string_schema(64),
        "read_back": _closed_object_schema(
            {
                "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
                "project": {"anyOf": [_PROJECT_READ_BACK_SCHEMA, {"type": "null"}]},
                "issue": {"anyOf": [_ISSUE_READ_BACK_SCHEMA, {"type": "null"}]},
                "error": {"anyOf": [_string_schema(_MAX_LONG_TEXT), {"type": "null"}]},
            }
        ),
    }
)

_WORKSPACE_SOURCE_SCHEMA = _closed_object_schema(
    {
        "system": _string_schema(_MAX_SHORT_TEXT, enum=("jira", "google_drive")),
        "locator": _string_schema(_MAX_LOCATOR),
        "version": _string_schema(_MAX_SHORT_TEXT),
        "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
    }
)
_WORKSPACE_DESTINATION_PROJECT_SCHEMA = _closed_object_schema(
    {field: _string_schema(_MAX_LOCATOR) for field in ("id", "name", "url", "team_id")}
)
_WORKSPACE_DESTINATION_ISSUE_SCHEMA = _closed_object_schema(
    {
        **{
            field: _string_schema(_MAX_LOCATOR)
            for field in ("id", "identifier", "title", "url", "team_id")
        },
        "project_id": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
        "source_key": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
    }
)
_WORKSPACE_ISSUE_SCHEMA = _closed_object_schema(
    {
        "source_key": _string_schema(_MAX_SHORT_TEXT),
        "source_url": _string_schema(_MAX_LOCATOR),
        "title": _string_schema(_MAX_SHORT_TEXT),
        "description": _string_schema(_MAX_LONG_TEXT),
        "description_label": _string_schema(_MAX_SHORT_TEXT),
        "source_status": _string_schema(_MAX_SHORT_TEXT),
        "target_status": _string_schema(_MAX_SHORT_TEXT),
        "priority": {"type": "integer", "minimum": 0, "maximum": 4},
        "assignee": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
        "due_date": {
            "anyOf": [_string_schema(_MAX_SHORT_TEXT, format="date"), {"type": "null"}]
        },
        "decision_note": {"anyOf": [_string_schema(_MAX_LONG_TEXT), {"type": "null"}]},
        "action": _string_schema(_MAX_SHORT_TEXT, enum=("create",)),
    }
)
_WORKSPACE_PROJECT_SCHEMA = _closed_object_schema(
    {
        "name": _string_schema(_MAX_SHORT_TEXT),
        "summary": _string_schema(_MAX_LONG_TEXT),
        "description": _string_schema(_MAX_LONG_TEXT),
        "action": _string_schema(_MAX_SHORT_TEXT, enum=("create", "reuse")),
        "existing_project_id": {
            "anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]
        },
        "issues": {
            "type": "array",
            "items": _WORKSPACE_ISSUE_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_WORKSPACE_ISSUES,
        },
    }
)
_WORKSPACE_IMPORT_INPUT_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "sources": {
            "type": "array",
            "items": _WORKSPACE_SOURCE_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_WORKSPACE_SOURCES,
        },
        "destination_snapshot": _closed_object_schema(
            {
                "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
                "team": _TEAM_SCHEMA,
                "labels": {
                    "type": "array",
                    "items": _LABEL_SCHEMA,
                    "maxItems": _MAX_DESTINATION_LABELS,
                },
                "projects": {
                    "type": "array",
                    "items": _WORKSPACE_DESTINATION_PROJECT_SCHEMA,
                    "maxItems": _MAX_DESTINATION_PROJECTS,
                },
                "issues": {
                    "type": "array",
                    "items": _WORKSPACE_DESTINATION_ISSUE_SCHEMA,
                    "maxItems": _MAX_DESTINATION_ISSUES,
                },
            }
        ),
        "proposal": _closed_object_schema(
            {
                "title": _string_schema(_MAX_SHORT_TEXT),
                "summary": _string_schema(_MAX_LONG_TEXT),
                "consequence": _string_schema(_MAX_LONG_TEXT),
                "operating_principles": {
                    "type": "array",
                    "items": _string_schema(_MAX_LONG_TEXT),
                    "maxItems": 10,
                },
                "exclusions": {
                    "type": "array",
                    "items": _string_schema(_MAX_LONG_TEXT),
                    "maxItems": 20,
                },
                "projects": {
                    "type": "array",
                    "items": _WORKSPACE_PROJECT_SCHEMA,
                    "minItems": 1,
                    "maxItems": _MAX_WORKSPACE_PROJECTS,
                },
            }
        ),
    }
)

_WORKSPACE_SOURCE_FIELDS = frozenset(_WORKSPACE_SOURCE_SCHEMA["properties"])
_WORKSPACE_SNAPSHOT_FIELDS = frozenset(
    _WORKSPACE_IMPORT_INPUT_SCHEMA["properties"]["destination_snapshot"]["properties"]
)
_WORKSPACE_DESTINATION_PROJECT_FIELDS = frozenset(_WORKSPACE_DESTINATION_PROJECT_SCHEMA["properties"])
_WORKSPACE_DESTINATION_ISSUE_FIELDS = frozenset(_WORKSPACE_DESTINATION_ISSUE_SCHEMA["properties"])
_WORKSPACE_PROPOSAL_FIELDS = frozenset(
    _WORKSPACE_IMPORT_INPUT_SCHEMA["properties"]["proposal"]["properties"]
)
_WORKSPACE_PROJECT_FIELDS = frozenset(_WORKSPACE_PROJECT_SCHEMA["properties"])
_WORKSPACE_ISSUE_FIELDS = frozenset(_WORKSPACE_ISSUE_SCHEMA["properties"])

_WORKSPACE_PROJECT_READ_BACK_SCHEMA = _closed_object_schema(
    {field: _string_schema(_MAX_LOCATOR) for field in ("id", "name", "url", "team_id")}
)
_WORKSPACE_ISSUE_READ_BACK_SCHEMA = _closed_object_schema(
    {
        **{
            field: _string_schema(_MAX_LOCATOR)
            for field in (
                "id",
                "identifier",
                "title",
                "url",
                "project_id",
                "team_id",
                "status",
            )
        },
        "description": _string_schema(_MAX_NATIVE_DESCRIPTION),
        "priority": {"type": "integer", "minimum": 0, "maximum": 4},
        "assignee": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
        "due_date": {
            "anyOf": [_string_schema(_MAX_SHORT_TEXT, format="date"), {"type": "null"}]
        },
        "labels": {
            "type": "array",
            "items": _string_schema(_MAX_SHORT_TEXT),
            "maxItems": _MAX_DESTINATION_LABELS,
        },
    }
)
_BEGIN_WORKSPACE_IMPORT_APPLY_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "workspace_import_id": _string_schema(64),
        "destination_snapshot": deepcopy(
            _WORKSPACE_IMPORT_INPUT_SCHEMA["properties"]["destination_snapshot"]
        ),
    }
)
_WORKSPACE_IMPORT_RECONCILIATION_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "workspace_import_id": _string_schema(64),
        "read_back": _closed_object_schema(
            {
                "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
                "projects": {
                    "type": "array",
                    "items": _WORKSPACE_PROJECT_READ_BACK_SCHEMA,
                    "maxItems": _MAX_WORKSPACE_PROJECTS,
                },
                "issues": {
                    "type": "array",
                    "items": _WORKSPACE_ISSUE_READ_BACK_SCHEMA,
                    "maxItems": _MAX_WORKSPACE_ISSUES,
                },
                "error": {"anyOf": [_string_schema(_MAX_LONG_TEXT), {"type": "null"}]},
            }
        ),
    }
)

_NATIVE_SOURCE_VERSION_SCHEMA = _closed_object_schema(
    {
        "system": _string_schema(
            _MAX_SHORT_TEXT,
            enum=(
                "calendar",
                "gmail",
                "slack",
                "zoom",
                "granola",
                "google_drive",
                "jira",
                "linear",
                "github",
                "codex_thread",
                "direct_file",
                "meeting_transcript",
            ),
        ),
        "locator": _string_schema(_MAX_LOCATOR),
        "version": _string_schema(_MAX_SHORT_TEXT),
        "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
    }
)
_NATIVE_COVERAGE_SCHEMA = _closed_object_schema(
    {
        "source": _string_schema(_MAX_SHORT_TEXT),
        "status": _string_schema(
            _MAX_SHORT_TEXT,
            enum=("complete", "partial", "unavailable", "not_requested"),
        ),
        "connector_state": _string_schema(
            _MAX_SHORT_TEXT, enum=("available", "unavailable", "not_requested")
        ),
        "permission_state": _string_schema(
            _MAX_SHORT_TEXT, enum=("sufficient", "insufficient", "unknown", "not_requested")
        ),
        "authority_state": _string_schema(
            _MAX_SHORT_TEXT, enum=("authorized", "not_authorized", "not_requested")
        ),
        "query_boundary": _string_schema(_MAX_LONG_TEXT),
        "found_count": {"type": "integer", "minimum": 0},
        "read_count": {"type": "integer", "minimum": 0},
        "substitution": {"anyOf": [_string_schema(_MAX_LONG_TEXT), {"type": "null"}]},
        "error": {"anyOf": [_string_schema(_MAX_LONG_TEXT), {"type": "null"}]},
    }
)
_NATIVE_TARGET_SCHEMA = _closed_object_schema(
    {"id": _string_schema(_MAX_SHORT_TEXT), "url": _string_schema(_MAX_LOCATOR)}
)
_NATIVE_VALUE_PROPERTIES = {
    field: _string_schema(
        _MAX_NATIVE_DESCRIPTION if field == "description" else _MAX_SHORT_TEXT
    )
    for field in (
        "summary",
        "description",
        "title",
        "status",
        "project_id",
        "duplicate_of_id",
        "repository",
        "content_id",
        "item_id",
        "status_option_id",
        "status_name",
    )
}
_NATIVE_VALUE_PROPERTIES.update(
    {
        "project_id": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
        "duplicate_of_id": {
            "anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]
        },
        "priority": {"type": "integer", "minimum": 0, "maximum": 4},
        "assignee": {"anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}]},
        "due_date": {
            "anyOf": [_string_schema(_MAX_SHORT_TEXT, format="date"), {"type": "null"}]
        },
        "labels": {
            "type": "array",
            "items": _string_schema(_MAX_SHORT_TEXT),
            "minItems": 1,
            "maxItems": 2,
            "uniqueItems": True,
        },
        "pr_number": {"type": "integer", "minimum": 1},
        "issue_number": {"type": "integer", "minimum": 1},
        "present": {"type": "boolean"},
        "linked": {"type": "boolean"},
    }
)
_NATIVE_VALUES_SCHEMA = {
    "type": "object",
    "properties": deepcopy(_NATIVE_VALUE_PROPERTIES),
    "additionalProperties": False,
}
_NATIVE_OPERATION_SCHEMA = _closed_object_schema(
    {
        "id": _string_schema(_MAX_KEY),
        "provider": _string_schema(_MAX_SHORT_TEXT, enum=("linear", "github")),
        "action": _string_schema(
            _MAX_SHORT_TEXT,
            enum=(
                "update_project_brief",
                "update_issue",
                "mark_issue_duplicate",
                "add_project_item",
                "link_pull_request_issue",
                "set_project_item_status",
            ),
        ),
        "target": _NATIVE_TARGET_SCHEMA,
        "before": deepcopy(_NATIVE_VALUES_SCHEMA),
        "after": deepcopy(_NATIVE_VALUES_SCHEMA),
        "depends_on": {
            "type": "array",
            "items": _string_schema(_MAX_KEY),
            "maxItems": _MAX_NATIVE_OPERATIONS,
        },
        "risk": _string_schema(_MAX_SHORT_TEXT, enum=("routine", "high")),
        "consequence": _string_schema(_MAX_LONG_TEXT),
    }
)
_NATIVE_PROPOSAL_SCHEMA = _closed_object_schema(
    {
        "title": _string_schema(_MAX_SHORT_TEXT),
        "summary": _string_schema(_MAX_LONG_TEXT),
        "consequence": _string_schema(_MAX_LONG_TEXT),
    }
)
_NATIVE_RECONCILIATION_INPUT_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "source_versions": {
            "type": "array",
            "items": _NATIVE_SOURCE_VERSION_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_NATIVE_SOURCES,
        },
        "coverage": {
            "type": "array",
            "items": _NATIVE_COVERAGE_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_NATIVE_COVERAGE,
        },
        "proposal": _NATIVE_PROPOSAL_SCHEMA,
        "operations": {
            "type": "array",
            "items": _NATIVE_OPERATION_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_NATIVE_OPERATIONS,
        },
    }
)
_NATIVE_TARGET_OBSERVATION_SCHEMA = _closed_object_schema(
    {
        "operation_id": _string_schema(_MAX_KEY),
        "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
        "target": _NATIVE_TARGET_SCHEMA,
        "values": deepcopy(_NATIVE_VALUES_SCHEMA),
    }
)
_BEGIN_NATIVE_RECONCILIATION_APPLY_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "native_reconciliation_id": _string_schema(64),
        "approved_native_reconciliation_id": _string_schema(64),
        "manifest_hash": _string_schema(64),
        "source_versions": {
            "type": "array",
            "items": _NATIVE_SOURCE_VERSION_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_NATIVE_SOURCES,
        },
        "target_observations": {
            "type": "array",
            "items": _NATIVE_TARGET_OBSERVATION_SCHEMA,
            "minItems": 1,
            "maxItems": _MAX_NATIVE_OPERATIONS,
        },
    }
)
_NATIVE_READ_BACK_SCHEMA = _closed_object_schema(
    {
        "observed_at": _string_schema(_MAX_SHORT_TEXT, format="date-time"),
        "observed_target_id": {
            "anyOf": [_string_schema(_MAX_SHORT_TEXT), {"type": "null"}],
            "description": (
                "The canonical id of the provider object you read back. For every action except "
                "add_project_item it must equal the approved operation's target.id exactly (for a Linear "
                "issue, its identifier such as ENG-40). For add_project_item, supply the observed project item id."
            ),
        },
        "values": deepcopy(_NATIVE_VALUES_SCHEMA),
        "error": {"anyOf": [_string_schema(_MAX_LONG_TEXT), {"type": "null"}]},
    }
)
_SETTLE_OPERATING_RECORD_SCHEMA = {
    "type": "object",
    "properties": {
        "base_revision": {"type": "integer", "minimum": 0},
        "record_kind": _string_schema(_MAX_KEY, enum=_SETTLEMENT_KINDS),
        "record_id": _string_schema(64),
        "resolution": _string_schema(_MAX_KEY, enum=_SETTLEMENT_RESOLUTIONS),
        "reason": _string_schema(_MAX_LONG_TEXT),
        "superseded_by": {"anyOf": [_string_schema(64), {"type": "null"}], "default": None},
        "observations": {
            "anyOf": [
                {
                    "type": "array",
                    "maxItems": _MAX_NATIVE_OPERATIONS,
                    "items": _closed_object_schema(
                        {"operation_id": _string_schema(_MAX_KEY), "read_back": _NATIVE_READ_BACK_SCHEMA}
                    ),
                    "description": (
                        "Required for an approved or unknown native reconciliation: one fresh read-back per operation "
                        "that is not applied. "
                        "Abandoned requires the approved before-state; superseded requires at least one newer third state."
                    ),
                },
                {"type": "null"},
            ],
            "default": None,
        },
        "provider_read_back": {
            "anyOf": [
                deepcopy(_RECONCILIATION_INPUT_SCHEMA["properties"]["read_back"]),
                deepcopy(_WORKSPACE_IMPORT_RECONCILIATION_SCHEMA["properties"]["read_back"]),
                {"type": "null"},
            ],
            "default": None,
            "description": (
                "Required to abandon or supersede an unknown prepared change, or to abandon an unknown workspace "
                "import: a fresh exact provider read-back in the shape its reconcile tool accepts. "
                "Abandonment requires the approved before-state; supersession requires a newer third state of the "
                "same issue and project already retained by the unresolved application."
            ),
        },
    },
    "required": ["base_revision", "record_kind", "record_id", "resolution", "reason"],
    "additionalProperties": False,
}
_RECORD_NATIVE_RECONCILIATION_OPERATION_SCHEMA = _closed_object_schema(
    {
        "base_revision": {"type": "integer", "minimum": 0},
        "native_reconciliation_id": _string_schema(64),
        "operation_id": _string_schema(_MAX_KEY),
        "read_back": _NATIVE_READ_BACK_SCHEMA,
    }
)


def promotion_input_schema() -> dict:
    return deepcopy(_PROMOTION_INPUT_SCHEMA)


def begin_apply_input_schema() -> dict:
    return deepcopy(_BEGIN_APPLY_INPUT_SCHEMA)


def reconciliation_input_schema() -> dict:
    return deepcopy(_RECONCILIATION_INPUT_SCHEMA)


def workspace_import_input_schema() -> dict:
    return deepcopy(_WORKSPACE_IMPORT_INPUT_SCHEMA)


def begin_workspace_import_apply_input_schema() -> dict:
    return deepcopy(_BEGIN_WORKSPACE_IMPORT_APPLY_SCHEMA)


def workspace_import_reconciliation_input_schema() -> dict:
    return deepcopy(_WORKSPACE_IMPORT_RECONCILIATION_SCHEMA)


def native_reconciliation_input_schema() -> dict:
    return deepcopy(_NATIVE_RECONCILIATION_INPUT_SCHEMA)


def settle_operating_record_input_schema() -> dict:
    return deepcopy(_SETTLE_OPERATING_RECORD_SCHEMA)


def begin_native_reconciliation_apply_input_schema() -> dict:
    return deepcopy(_BEGIN_NATIVE_RECONCILIATION_APPLY_SCHEMA)


def record_native_reconciliation_operation_input_schema() -> dict:
    return deepcopy(_RECORD_NATIVE_RECONCILIATION_OPERATION_SCHEMA)


class OperatingError(ValueError):
    def __init__(self, code: str, message: str, *, current_revision: int | None = None):
        super().__init__(message)
        self.code = code
        self.current_revision = current_revision


def default_operating_database_path() -> Path:
    return default_database_path()


def current_native_reconciliations(entries: list[dict]) -> list[dict]:
    ordered = sorted(
        entries,
        key=lambda entry: (entry["updated_at"], entry["id"]),
        reverse=True,
    )
    settled_by_hash: dict[str, list[dict]] = {}
    for entry in ordered:
        if entry["status"] in {"approved", "unknown", "applied"}:
            settled_by_hash.setdefault(entry["manifest_hash"], []).append(entry)
    selected: list[dict] = []
    prepared_hashes: set[str] = set()
    for entry in ordered:
        if entry["status"] in {"approved", "unknown"}:
            selected.append(entry)
        elif entry["status"] == "prepared":
            manifest_hash = entry["manifest_hash"]
            if manifest_hash in prepared_hashes:
                continue
            prepared_hashes.add(manifest_hash)
            settled = settled_by_hash.get(manifest_hash, [])
            if any(candidate["updated_at"] >= entry["updated_at"] for candidate in settled):
                continue
            if any(
                not native_coverage_materially_degraded(
                    candidate["coverage_state"], entry["coverage_state"]
                )
                for candidate in settled
            ):
                continue
            selected.append(entry)
    return selected


def compact_operating_projection(projection: dict) -> dict:
    unresolved_statuses = {"prepared", "approved", "unknown"}
    return {
        "view": "compact",
        "revision": projection["revision"],
        "counts": {
            "sources": len(projection["sources"]),
            "mandates": len(projection["mandates"]),
            "previews": len(projection["previews"]),
            "workspace_imports": len(projection["workspace_imports"]),
            "native_reconciliations": len(projection["native_reconciliations"]),
        },
        "previews": [
            {
                "id": preview["id"],
                "title": preview["candidate"]["title"],
                "consequence": preview["destination"]["consequence"],
                "system": preview["destination"]["system"],
                "status": preview["status"],
                "created_at": preview["created_at"],
                "updated_at": preview["updated_at"],
            }
            for preview in projection["previews"]
            if preview["status"] in unresolved_statuses
        ],
        "workspace_imports": [
            workspace_import
            for workspace_import in projection["workspace_imports"]
            if workspace_import["status"] in unresolved_statuses
        ],
        "native_reconciliations": [
            _compact_native_public_summary(entry)
            for entry in current_native_reconciliations(
                projection["native_reconciliations"]
            )
        ],
    }


def _compact_native_public_summary(entry: dict) -> dict:
    return {
        field: entry[field]
        for field in (
            "id",
            "title",
            "consequence",
            "status",
            "created_at",
            "updated_at",
        )
    }


class OperatingStore:
    def __init__(self, database_path: str | Path | None = None):
        self.database_path = Path(database_path or default_operating_database_path())
        if self.database_path.exists():
            secure_existing_database(self.database_path)

    def read(
        self,
        workspace_import_id: str | None = None,
        native_reconciliation_id: str | None = None,
        preview_id: str | None = None,
    ) -> dict:
        if preview_id is not None:
            _validate_text(preview_id, 64, "invalid_preview")
        if workspace_import_id is not None:
            _validate_text(workspace_import_id, 64, "invalid_workspace_import")
        if native_reconciliation_id is not None:
            _validate_text(native_reconciliation_id, 64, "invalid_native_reconciliation")
        if sum(
            selector is not None
            for selector in (
                preview_id,
                workspace_import_id,
                native_reconciliation_id,
            )
        ) > 1:
            raise OperatingError(
                "invalid_operating_read",
                "request one exact preview, workspace import, or native reconciliation at a time",
            )
        if not self.database_path.exists():
            if preview_id is not None:
                raise OperatingError("preview_not_found", "prepared preview does not exist")
            if workspace_import_id is not None:
                raise OperatingError("workspace_import_not_found", "workspace import preview does not exist")
            if native_reconciliation_id is not None:
                raise OperatingError(
                    "native_reconciliation_not_found",
                    "native reconciliation preview does not exist",
                )
            return {
                "revision": 0,
                "sources": [],
                "mandates": [],
                "previews": [],
                "workspace_imports": [],
                "native_reconciliations": [],
            }

        connection = self._read_connection()
        try:
            connection.execute("BEGIN")
            operating_tables = self._operating_tables(connection)
            if not operating_tables:
                if preview_id is not None:
                    raise OperatingError(
                        "preview_not_found", "prepared preview does not exist"
                    )
                if workspace_import_id is not None:
                    raise OperatingError(
                        "workspace_import_not_found", "workspace import preview does not exist"
                    )
                if native_reconciliation_id is not None:
                    raise OperatingError(
                        "native_reconciliation_not_found",
                        "native reconciliation preview does not exist",
                    )
                connection.commit()
                return {
                    "revision": 0,
                    "sources": [],
                    "mandates": [],
                    "previews": [],
                    "workspace_imports": [],
                    "native_reconciliations": [],
                }
            if not _BASE_OPERATING_TABLES <= operating_tables:
                raise OperatingError("state_unreadable", "operating state schema is incomplete")
            projection = (
                self._exact_projection(
                    connection,
                    operating_tables,
                    preview_id=preview_id,
                    workspace_import_id=workspace_import_id,
                    native_reconciliation_id=native_reconciliation_id,
                )
                if any(
                    selector is not None
                    for selector in (
                        preview_id,
                        workspace_import_id,
                        native_reconciliation_id,
                    )
                )
                else self._projection(connection)
            )
            connection.commit()
            return projection
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def read_compact(self) -> dict:
        """Read aggregate history and actionable summaries without decoding resolved bodies."""
        if not self.database_path.exists():
            return self._empty_compact_projection()
        connection = self._read_connection()
        try:
            connection.execute("BEGIN")
            operating_tables = self._operating_tables(connection)
            if not operating_tables:
                connection.commit()
                return self._empty_compact_projection()
            if not _BASE_OPERATING_TABLES <= operating_tables:
                raise OperatingError("state_unreadable", "operating state schema is incomplete")
            projection = self._compact_projection_direct(connection, operating_tables)
            connection.commit()
            return projection
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _empty_compact_projection() -> dict:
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

    @classmethod
    def _compact_projection_direct(
        cls, connection: sqlite3.Connection, operating_tables: set[str]
    ) -> dict:
        counts = {
            "sources": cls._table_count(connection, "operating_sources"),
            "mandates": cls._table_count(connection, "operating_mandates"),
            "previews": cls._table_count(connection, "operating_previews"),
            "workspace_imports": cls._table_count(
                connection, "operating_workspace_imports", operating_tables
            ),
            "native_reconciliations": cls._table_count(
                connection, "operating_native_reconciliations", operating_tables
            ),
        }
        settlement_join = (
            "LEFT JOIN operating_settlements s ON s.record_kind = 'prepared_change' "
            "AND s.record_id = p.id"
            if "operating_settlements" in operating_tables
            else ""
        )
        preview_status = (
            "COALESCE(s.resolution, p.status)"
            if settlement_join
            else "p.status"
        )
        previews = []
        for row in connection.execute(
            f"SELECT p.id, p.candidate, p.destination, {preview_status} AS effective_status, "
            "p.created_at, p.updated_at FROM operating_previews p "
            f"{settlement_join} WHERE {preview_status} IN ('prepared', 'approved', 'unknown') "
            "ORDER BY p.updated_at DESC, p.id DESC"
        ):
            candidate = cls._decode_json(row["candidate"])
            destination = cls._decode_json(row["destination"])
            previews.append(
                {
                    "id": row["id"],
                    "title": candidate["title"],
                    "consequence": destination["consequence"],
                    "system": destination["system"],
                    "status": row["effective_status"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
            )

        workspace_imports = []
        if "operating_workspace_imports" in operating_tables:
            application_join = (
                "LEFT JOIN operating_workspace_import_applications a "
                "ON a.workspace_import_id = w.id"
                if "operating_workspace_import_applications" in operating_tables
                else ""
            )
            base_status = "COALESCE(a.status, w.status)" if application_join else "w.status"
            settlement_join = (
                "LEFT JOIN operating_settlements s ON s.record_kind = 'workspace_import' "
                "AND s.record_id = w.id"
                if "operating_settlements" in operating_tables
                else ""
            )
            effective_status = (
                f"COALESCE(s.resolution, {base_status})"
                if settlement_join
                else base_status
            )
            updated_at = "COALESCE(a.updated_at, w.updated_at)" if application_join else "w.updated_at"
            for row in connection.execute(
                f"SELECT w.id, w.proposal, {effective_status} AS effective_status, "
                f"w.created_at, {updated_at} AS effective_updated_at "
                f"FROM operating_workspace_imports w {application_join} {settlement_join} "
                f"WHERE {effective_status} IN ('prepared', 'approved', 'unknown') "
                "ORDER BY effective_updated_at DESC, w.id DESC"
            ):
                proposal = cls._decode_json(row["proposal"])
                workspace_imports.append(
                    {
                        "id": row["id"],
                        "title": proposal["title"],
                        "consequence": proposal["consequence"],
                        "project_count": len(proposal["projects"]),
                        "issue_count": sum(
                            len(project["issues"]) for project in proposal["projects"]
                        ),
                        "status": row["effective_status"],
                        "created_at": row["created_at"],
                        "updated_at": row["effective_updated_at"],
                    }
                )

        native_reconciliations = cls._compact_native_reconciliations(
            connection, operating_tables
        )
        return {
            "view": "compact",
            "revision": cls._revision(connection),
            "counts": counts,
            "previews": previews,
            "workspace_imports": workspace_imports,
            "native_reconciliations": native_reconciliations,
        }

    @staticmethod
    def _table_count(
        connection: sqlite3.Connection,
        table: str,
        operating_tables: set[str] | None = None,
    ) -> int:
        if operating_tables is not None and table not in operating_tables:
            return 0
        return connection.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()["count"]

    @classmethod
    def _compact_native_reconciliations(
        cls, connection: sqlite3.Connection, operating_tables: set[str]
    ) -> list[dict]:
        if "operating_native_reconciliations" not in operating_tables:
            return []
        application_join = (
            "LEFT JOIN operating_native_reconciliation_applications a "
            "ON a.native_reconciliation_id = n.id"
            if "operating_native_reconciliation_applications" in operating_tables
            else ""
        )
        base_status = "COALESCE(a.status, n.status)" if application_join else "n.status"
        settlement_join = (
            "LEFT JOIN operating_settlements s ON s.record_kind = 'native_reconciliation' "
            "AND s.record_id = n.id"
            if "operating_settlements" in operating_tables
            else ""
        )
        effective_status = (
            f"COALESCE(s.resolution, {base_status})" if settlement_join else base_status
        )
        updated_at = "COALESCE(a.updated_at, n.updated_at)" if application_join else "n.updated_at"
        select = (
            f"SELECT n.id, n.coverage, n.proposal, n.manifest_hash, "
            f"{effective_status} AS effective_status, n.created_at, {updated_at} AS effective_updated_at "
            f"FROM operating_native_reconciliations n {application_join} {settlement_join}"
        )
        active_rows = list(
            connection.execute(
                f"{select} WHERE {effective_status} IN ('prepared', 'approved', 'unknown') "
                "ORDER BY effective_updated_at DESC, n.id DESC"
            )
        )
        prepared_hashes = sorted(
            {
                row["manifest_hash"]
                for row in active_rows
                if row["effective_status"] == "prepared"
            }
        )
        comparison_rows = []
        if prepared_hashes:
            placeholders = ", ".join("?" for _ in prepared_hashes)
            comparison_rows = list(
                connection.execute(
                    f"{select} WHERE {effective_status} = 'applied' "
                    f"AND n.manifest_hash IN ({placeholders})",
                    tuple(prepared_hashes),
                )
            )
        summaries = [
            cls._compact_native_row(row) for row in [*active_rows, *comparison_rows]
        ]
        return [
            _compact_native_public_summary(entry)
            for entry in current_native_reconciliations(summaries)
        ]

    @classmethod
    def _compact_native_row(cls, row: sqlite3.Row) -> dict:
        proposal = cls._decode_json(row["proposal"])
        return {
            "id": row["id"],
            "title": proposal["title"],
            "consequence": proposal["consequence"],
            "manifest_hash": row["manifest_hash"],
            "status": row["effective_status"],
            "coverage_state": _native_material_coverage_state(
                cls._decode_json_list(row["coverage"])
            ),
            "created_at": row["created_at"],
            "updated_at": row["effective_updated_at"],
        }

    def begin_context_promotion_apply(
        self, base_revision: int, preview_id: str, destination_snapshot: dict
    ) -> dict:
        self._validate_revision_and_preview(base_revision, preview_id)
        clean_snapshot = self._validate_destination_snapshot(destination_snapshot)
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            self._assert_not_settled(connection, "prepared_change", preview_id, revision)
            preview = connection.execute(
                "SELECT status, destination FROM operating_previews WHERE id = ?", (preview_id,)
            ).fetchone()
            if preview is None:
                raise OperatingError("preview_not_found", "prepared preview does not exist", current_revision=revision)
            destination = self._validate_stored_destination_for_apply(
                self._decode_json(preview["destination"])
            )
            if preview["status"] == "approved":
                retained = connection.execute(
                    "SELECT destination_snapshot FROM operating_promotion_applications WHERE preview_id = ?",
                    (preview_id,),
                ).fetchone()
                retained_snapshot = self._decode_json(retained["destination_snapshot"]) if retained else None
                if retained_snapshot != clean_snapshot:
                    raise OperatingError(
                        "approval_snapshot_conflict",
                        "approved preview is bound to a different destination snapshot",
                        current_revision=revision,
                    )
                projection = self._projection(connection)
                connection.commit()
                return self._write_result(projection, preview_id, duplicate=True)
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict", "operating state changed; reload before writing", current_revision=revision
                )
            if preview["status"] != "prepared":
                raise OperatingError(
                    "invalid_transition",
                    "only a prepared preview can begin an external apply",
                    current_revision=revision,
                )
            self._assert_newer_than_settlement(
                connection, "prepared_change", preview_id, [clean_snapshot], revision
            )
            self._validate_snapshot_matches_destination(
                clean_snapshot, destination
            )
            now = _now()
            connection.execute(
                "INSERT INTO operating_promotion_applications"
                "(preview_id, destination_snapshot, read_backs, started_at, updated_at) "
                "VALUES (?, ?, '[]', ?, ?)",
                (preview_id, _canonical_json(clean_snapshot), now, now),
            )
            connection.execute(
                "UPDATE operating_previews SET status = 'approved', updated_at = ? WHERE id = ?",
                (now, preview_id),
            )
            connection.execute("UPDATE operating_meta SET revision = ? WHERE singleton = 1", (revision + 1,))
            projection = self._projection(connection)
            connection.commit()
            return self._write_result(projection, preview_id, duplicate=False)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def reconcile_context_promotion(self, base_revision: int, preview_id: str, read_back: dict) -> dict:
        self._validate_revision_and_preview(base_revision, preview_id)
        clean_read_back = self._validate_read_back(read_back)
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            self._assert_not_settled(connection, "prepared_change", preview_id, revision)
            preview = connection.execute(
                "SELECT status, destination FROM operating_previews WHERE id = ?", (preview_id,)
            ).fetchone()
            if preview is None:
                raise OperatingError("preview_not_found", "prepared preview does not exist", current_revision=revision)
            destination = self._validate_stored_destination_for_apply(
                self._decode_json(preview["destination"])
            )
            retained = connection.execute(
                "SELECT destination_snapshot, read_backs FROM operating_promotion_applications WHERE preview_id = ?",
                (preview_id,),
            ).fetchone()
            if retained is None:
                raise OperatingError(
                    "state_unreadable", "approved preview is missing its destination snapshot", current_revision=revision
                )
            snapshot = self._validate_destination_snapshot(
                self._decode_json(retained["destination_snapshot"])
            )
            read_backs = self._decode_json_list(retained["read_backs"])
            evaluated = self._evaluate_read_back(
                clean_read_back, destination, snapshot
            )
            if read_backs and read_backs[-1] == evaluated:
                projection = self._projection(connection)
                connection.commit()
                return self._write_result(projection, preview_id, duplicate=True)
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict", "operating state changed; reload before writing", current_revision=revision
                )
            if preview["status"] not in {"approved", "unknown"}:
                raise OperatingError(
                    "invalid_transition",
                    "only an approved or unresolved preview can be reconciled",
                    current_revision=revision,
                )
            now = _now()
            next_read_backs = [*read_backs, evaluated][-_MAX_READ_BACKS:]
            connection.execute(
                "UPDATE operating_promotion_applications SET read_backs = ?, updated_at = ? WHERE preview_id = ?",
                (_canonical_json(next_read_backs), now, preview_id),
            )
            connection.execute(
                "UPDATE operating_previews SET status = ?, updated_at = ? WHERE id = ?",
                (evaluated["outcome"], now, preview_id),
            )
            connection.execute("UPDATE operating_meta SET revision = ? WHERE singleton = 1", (revision + 1,))
            projection = self._projection(connection)
            connection.commit()
            return self._write_result(projection, preview_id, duplicate=False)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def prepare_context_promotion(
        self,
        base_revision: int,
        source: dict,
        mandate: dict,
        candidate: dict,
        destination: dict,
    ) -> dict:
        if not isinstance(base_revision, int) or isinstance(base_revision, bool) or base_revision < 0:
            raise OperatingError("invalid_revision", "base_revision must be a non-negative integer")
        clean_source = self._validate_source(source)
        clean_mandate = self._validate_mandate(mandate)
        clean_candidate = self._validate_candidate(candidate)
        clean_destination = self._validate_destination(destination)
        clean_source["content_hash"] = self._source_fingerprint(clean_source)

        source_id = _identity({field: clean_source[field] for field in ("kind", "locator", "content_hash")})
        mandate_payload = _canonical_json(clean_mandate)
        mandate_hash = _hash_text(mandate_payload)
        mandate_id = _identity({"key": clean_mandate["key"], "version_hash": mandate_hash})
        fingerprint = _identity(
            {
                "source_id": source_id,
                "mandate_id": mandate_id,
                "candidate": clean_candidate,
                "destination": clean_destination,
            }
        )

        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            retained_source = connection.execute(
                "SELECT occurred_at, sharing_scope FROM operating_sources WHERE id = ?", (source_id,)
            ).fetchone()
            if retained_source is not None and (
                retained_source["occurred_at"] != clean_source["occurred_at"]
                or retained_source["sharing_scope"] != clean_source["sharing_scope"]
            ):
                raise OperatingError(
                    "source_metadata_conflict",
                    "source identity already exists with different provenance metadata",
                    current_revision=revision,
                )
            fingerprint, existing_id = self._prepare_fingerprint(
                connection, "prepared_change", fingerprint
            )
            if existing_id is not None:
                projection = self._projection(connection)
                connection.commit()
                return self._write_result(projection, existing_id, duplicate=True)
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict", "operating state changed; reload before writing", current_revision=revision
                )

            now = _now()
            connection.execute(
                "INSERT OR IGNORE INTO operating_sources "
                "(id, kind, locator, content_hash, occurred_at, sharing_scope, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id,
                    clean_source["kind"],
                    clean_source["locator"],
                    clean_source["content_hash"],
                    clean_source["occurred_at"],
                    clean_source["sharing_scope"],
                    now,
                ),
            )
            connection.execute(
                "INSERT OR IGNORE INTO operating_mandates "
                "(id, mandate_key, version_hash, payload, status, created_at) VALUES (?, ?, ?, ?, 'active', ?)",
                (mandate_id, clean_mandate["key"], mandate_hash, mandate_payload, now),
            )
            preview_id = _identity({"fingerprint": fingerprint})
            connection.execute(
                "INSERT INTO operating_previews "
                "(id, source_id, mandate_id, fingerprint, candidate, destination, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'prepared', ?, ?)",
                (
                    preview_id,
                    source_id,
                    mandate_id,
                    fingerprint,
                    _canonical_json(clean_candidate),
                    _canonical_json(clean_destination),
                    now,
                    now,
                ),
            )
            next_revision = revision + 1
            connection.execute("UPDATE operating_meta SET revision = ? WHERE singleton = 1", (next_revision,))
            projection = self._projection(connection)
            connection.commit()
            return self._write_result(projection, preview_id, duplicate=False)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def prepare_workspace_import(
        self,
        base_revision: int,
        sources: list[dict],
        destination_snapshot: dict,
        proposal: dict,
    ) -> dict:
        self._validate_revision(base_revision)
        clean_sources = self._validate_workspace_sources(sources)
        clean_snapshot = self._validate_workspace_destination_snapshot(destination_snapshot)
        clean_proposal = self._validate_workspace_proposal(proposal, clean_sources)
        self._validate_workspace_proposal_against_snapshot(clean_proposal, clean_snapshot)
        serialized_payload = _canonical_json(
            {
                "sources": clean_sources,
                "destination_snapshot": clean_snapshot,
                "proposal": clean_proposal,
            }
        )
        if len(serialized_payload.encode("utf-8")) > _MAX_WORKSPACE_PAYLOAD:
            raise OperatingError(
                "workspace_import_too_large", "workspace import preview exceeds its size limit"
            )
        fingerprint = _identity(
            {
                "sources": [
                    {field: value for field, value in source.items() if field != "observed_at"}
                    for source in clean_sources
                ],
                "destination_snapshot": {
                    field: value
                    for field, value in clean_snapshot.items()
                    if field != "observed_at"
                },
                "proposal": clean_proposal,
            }
        )

        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            fingerprint, existing_id = self._prepare_fingerprint(
                connection, "workspace_import", fingerprint
            )
            if existing_id is not None:
                projection = self._projection(
                    connection, full_workspace_import_id=existing_id
                )
                connection.commit()
                return self._workspace_import_write_result(
                    projection, existing_id, duplicate=True
                )
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed; reload before writing",
                    current_revision=revision,
                )

            workspace_import_id = _identity({"fingerprint": fingerprint})
            now = _now()
            connection.execute(
                "INSERT INTO operating_workspace_imports "
                "(id, fingerprint, sources, destination_snapshot, proposal, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'prepared', ?, ?)",
                (
                    workspace_import_id,
                    fingerprint,
                    _canonical_json(clean_sources),
                    _canonical_json(clean_snapshot),
                    _canonical_json(clean_proposal),
                    now,
                    now,
                ),
            )
            connection.execute(
                "UPDATE operating_meta SET revision = ? WHERE singleton = 1", (revision + 1,)
            )
            projection = self._projection(
                connection, full_workspace_import_id=workspace_import_id
            )
            connection.commit()
            return self._workspace_import_write_result(
                projection, workspace_import_id, duplicate=False
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def begin_workspace_import_apply(
        self,
        base_revision: int,
        workspace_import_id: str,
        destination_snapshot: dict,
    ) -> dict:
        self._validate_revision(base_revision)
        _validate_text(workspace_import_id, 64, "invalid_workspace_import")
        clean_snapshot = self._validate_workspace_destination_snapshot(destination_snapshot)
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            self._assert_not_settled(connection, "workspace_import", workspace_import_id, revision)
            workspace_import = connection.execute(
                "SELECT sources, destination_snapshot, proposal "
                "FROM operating_workspace_imports WHERE id = ?",
                (workspace_import_id,),
            ).fetchone()
            if workspace_import is None:
                raise OperatingError(
                    "workspace_import_not_found",
                    "workspace import preview does not exist",
                    current_revision=revision,
                )
            retained = connection.execute(
                "SELECT destination_snapshot FROM operating_workspace_import_applications "
                "WHERE workspace_import_id = ?",
                (workspace_import_id,),
            ).fetchone()
            if retained is not None:
                if self._decode_json(retained["destination_snapshot"]) != clean_snapshot:
                    raise OperatingError(
                        "approval_snapshot_conflict",
                        "approved workspace import is bound to a different destination snapshot",
                        current_revision=revision,
                    )
                projection = self._projection(
                    connection, full_workspace_import_id=workspace_import_id
                )
                connection.commit()
                return self._workspace_import_write_result(
                    projection, workspace_import_id, duplicate=True
                )
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed; reload before writing",
                    current_revision=revision,
                )
            self._assert_newer_than_settlement(
                connection, "workspace_import", workspace_import_id, [clean_snapshot], revision
            )
            sources = self._validate_workspace_sources(
                self._decode_json_list(workspace_import["sources"])
            )
            original_snapshot = self._decode_json(workspace_import["destination_snapshot"])
            proposal = self._validate_workspace_proposal(
                self._decode_json(workspace_import["proposal"]), sources
            )
            self._validate_workspace_approval_snapshot(
                original_snapshot, clean_snapshot, proposal
            )
            now = _now()
            connection.execute(
                "INSERT INTO operating_workspace_import_applications "
                "(workspace_import_id, destination_snapshot, read_backs, status, started_at, updated_at) "
                "VALUES (?, ?, '[]', 'approved', ?, ?)",
                (workspace_import_id, _canonical_json(clean_snapshot), now, now),
            )
            connection.execute(
                "UPDATE operating_meta SET revision = ? WHERE singleton = 1",
                (revision + 1,),
            )
            projection = self._projection(
                connection, full_workspace_import_id=workspace_import_id
            )
            connection.commit()
            return self._workspace_import_write_result(
                projection, workspace_import_id, duplicate=False
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def reconcile_workspace_import(
        self,
        base_revision: int,
        workspace_import_id: str,
        read_back: dict,
    ) -> dict:
        self._validate_revision(base_revision)
        _validate_text(workspace_import_id, 64, "invalid_workspace_import")
        clean_read_back = self._validate_workspace_import_read_back(read_back)
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            self._assert_not_settled(connection, "workspace_import", workspace_import_id, revision)
            workspace_import = connection.execute(
                "SELECT proposal FROM operating_workspace_imports WHERE id = ?",
                (workspace_import_id,),
            ).fetchone()
            if workspace_import is None:
                raise OperatingError(
                    "workspace_import_not_found",
                    "workspace import preview does not exist",
                    current_revision=revision,
                )
            application = connection.execute(
                "SELECT destination_snapshot, read_backs, status "
                "FROM operating_workspace_import_applications WHERE workspace_import_id = ?",
                (workspace_import_id,),
            ).fetchone()
            if application is None:
                raise OperatingError(
                    "invalid_transition",
                    "workspace import approval must be bound before reconciliation",
                    current_revision=revision,
                )
            read_backs = self._decode_json_list(application["read_backs"])
            evaluated = self._evaluate_workspace_import_read_back(
                clean_read_back,
                self._decode_json(workspace_import["proposal"]),
                self._decode_json(application["destination_snapshot"]),
                read_backs,
            )
            if read_backs and read_backs[-1] == evaluated:
                projection = self._projection(
                    connection, full_workspace_import_id=workspace_import_id
                )
                connection.commit()
                return self._workspace_import_write_result(
                    projection, workspace_import_id, duplicate=True
                )
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed; reload before writing",
                    current_revision=revision,
                )
            if application["status"] not in {"approved", "unknown"}:
                raise OperatingError(
                    "invalid_transition",
                    "only an approved or unresolved workspace import can be reconciled",
                    current_revision=revision,
                )
            now = _now()
            next_read_backs = self._retain_workspace_import_read_backs(
                [*read_backs, evaluated]
            )
            connection.execute(
                "UPDATE operating_workspace_import_applications "
                "SET read_backs = ?, status = ?, updated_at = ? WHERE workspace_import_id = ?",
                (
                    _canonical_json(next_read_backs),
                    evaluated["outcome"],
                    now,
                    workspace_import_id,
                ),
            )
            connection.execute(
                "UPDATE operating_meta SET revision = ? WHERE singleton = 1",
                (revision + 1,),
            )
            projection = self._projection(
                connection, full_workspace_import_id=workspace_import_id
            )
            connection.commit()
            return self._workspace_import_write_result(
                projection, workspace_import_id, duplicate=False
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def prepare_native_reconciliation(
        self,
        base_revision: int,
        source_versions: list[dict],
        coverage: list[dict],
        proposal: dict,
        operations: list[dict],
    ) -> dict:
        self._validate_revision(base_revision)
        clean_sources = self._validate_native_source_versions(source_versions)
        clean_coverage = self._validate_native_coverage(coverage)
        clean_proposal = self._validate_native_proposal(proposal)
        clean_operations = self._validate_native_operations(operations)
        manifest_hash = _hash_text(_canonical_json(clean_operations))
        serialized_payload = _canonical_json(
            {
                "source_versions": clean_sources,
                "coverage": clean_coverage,
                "proposal": clean_proposal,
                "operations": clean_operations,
            }
        )
        if len(serialized_payload.encode("utf-8")) > _MAX_NATIVE_PAYLOAD:
            raise OperatingError(
                "native_reconciliation_too_large",
                "native reconciliation preview exceeds its size limit",
            )
        fingerprint = _identity(
            {
                "source_versions": [
                    {field: value for field, value in source.items() if field != "observed_at"}
                    for source in clean_sources
                ],
                "coverage": clean_coverage,
                "proposal": clean_proposal,
                "manifest_hash": manifest_hash,
            }
        )

        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            fingerprint, existing_id = self._prepare_fingerprint(
                connection, "native_reconciliation", fingerprint
            )
            if existing_id is not None:
                projection = self._projection(
                    connection, full_native_reconciliation_id=existing_id
                )
                connection.commit()
                return self._native_reconciliation_write_result(
                    projection, existing_id, duplicate=True
                )
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed; reload before writing",
                    current_revision=revision,
                )
            native_reconciliation_id = _identity({"fingerprint": fingerprint})
            now = _now()
            connection.execute(
                "INSERT INTO operating_native_reconciliations "
                "(id, fingerprint, source_versions, coverage, proposal, manifest, manifest_hash, "
                "status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'prepared', ?, ?)",
                (
                    native_reconciliation_id,
                    fingerprint,
                    _canonical_json(clean_sources),
                    _canonical_json(clean_coverage),
                    _canonical_json(clean_proposal),
                    _canonical_json(clean_operations),
                    manifest_hash,
                    now,
                    now,
                ),
            )
            connection.execute(
                "UPDATE operating_meta SET revision = ? WHERE singleton = 1",
                (revision + 1,),
            )
            projection = self._projection(
                connection, full_native_reconciliation_id=native_reconciliation_id
            )
            connection.commit()
            return self._native_reconciliation_write_result(
                projection, native_reconciliation_id, duplicate=False
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def begin_native_reconciliation_apply(
        self,
        base_revision: int,
        native_reconciliation_id: str,
        approved_native_reconciliation_id: str,
        manifest_hash: str,
        source_versions: list[dict],
        target_observations: list[dict],
    ) -> dict:
        self._validate_revision(base_revision)
        _validate_text(native_reconciliation_id, 64, "invalid_native_reconciliation")
        _validate_text(
            approved_native_reconciliation_id,
            64,
            "invalid_native_reconciliation",
        )
        _validate_text(manifest_hash, 64, "invalid_native_reconciliation")
        clean_sources = self._validate_native_source_versions(source_versions)
        clean_observations = self._validate_native_target_observations(target_observations)
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            self._assert_not_settled(connection, "native_reconciliation", native_reconciliation_id, revision)
            native = connection.execute(
                "SELECT source_versions, coverage, manifest, manifest_hash "
                "FROM operating_native_reconciliations WHERE id = ?",
                (native_reconciliation_id,),
            ).fetchone()
            if native is None:
                raise OperatingError(
                    "native_reconciliation_not_found",
                    "native reconciliation preview does not exist",
                    current_revision=revision,
                )
            approved_native = connection.execute(
                "SELECT coverage, manifest_hash "
                "FROM operating_native_reconciliations WHERE id = ?",
                (approved_native_reconciliation_id,),
            ).fetchone()
            if approved_native is None:
                raise OperatingError(
                    "approval_reference_not_found",
                    "the reviewed native reconciliation does not exist",
                    current_revision=revision,
                )
            retained = connection.execute(
                "SELECT approved_native_reconciliation_id, source_versions, target_observations "
                "FROM operating_native_reconciliation_applications "
                "WHERE native_reconciliation_id = ?",
                (native_reconciliation_id,),
            ).fetchone()
            if retained is not None:
                if (
                    retained["approved_native_reconciliation_id"]
                    != approved_native_reconciliation_id
                    or
                    self._decode_json_list(retained["source_versions"]) != clean_sources
                    or self._decode_json_list(retained["target_observations"])
                    != clean_observations
                    or native["manifest_hash"] != manifest_hash
                ):
                    raise OperatingError(
                        "approval_snapshot_conflict",
                        "approved native reconciliation is bound to different evidence",
                        current_revision=revision,
                    )
                projection = self._projection(
                    connection,
                    full_native_reconciliation_id=native_reconciliation_id,
                )
                connection.commit()
                return self._native_reconciliation_write_result(
                    projection, native_reconciliation_id, duplicate=True
                )
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed; reload before writing",
                    current_revision=revision,
                )
            self._assert_not_settled(
                connection, "native_reconciliation", approved_native_reconciliation_id, revision
            )
            self._assert_newer_than_settlement(
                connection,
                "native_reconciliation",
                native_reconciliation_id,
                [*clean_sources, *clean_observations],
                revision,
            )
            if (
                approved_native["manifest_hash"] != manifest_hash
                or native["manifest_hash"] != manifest_hash
            ):
                raise OperatingError(
                    "manifest_changed",
                    "approval does not match the exact prepared operation manifest",
                    current_revision=revision,
                )
            if native_coverage_materially_degraded(
                self._decode_json_list(approved_native["coverage"]),
                self._decode_json_list(native["coverage"]),
            ):
                raise OperatingError(
                    "coverage_degraded",
                    "refreshed evidence coverage is weaker than the reviewed reconciliation",
                    current_revision=revision,
                )
            original_sources = self._decode_json_list(native["source_versions"])
            manifest = self._validate_native_operations(
                self._decode_json_list(native["manifest"])
            )
            self._validate_fresh_native_sources(original_sources, clean_sources)
            self._validate_native_observations_against_manifest(
                clean_observations, manifest, clean_sources
            )
            now = _now()
            connection.execute(
                "INSERT INTO operating_native_reconciliation_applications "
                "(native_reconciliation_id, approved_native_reconciliation_id, source_versions, "
                "target_observations, status, started_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'approved', ?, ?)",
                (
                    native_reconciliation_id,
                    approved_native_reconciliation_id,
                    _canonical_json(clean_sources),
                    _canonical_json(clean_observations),
                    now,
                    now,
                ),
            )
            connection.executemany(
                "INSERT INTO operating_native_reconciliation_operations "
                "(native_reconciliation_id, operation_id, outcome, observed_target_id, "
                "read_back, mismatches, updated_at) VALUES (?, ?, 'pending', NULL, NULL, '[]', ?)",
                [
                    (native_reconciliation_id, operation["id"], now)
                    for operation in manifest
                ],
            )
            connection.execute(
                "UPDATE operating_meta SET revision = ? WHERE singleton = 1",
                (revision + 1,),
            )
            projection = self._projection(
                connection, full_native_reconciliation_id=native_reconciliation_id
            )
            connection.commit()
            return self._native_reconciliation_write_result(
                projection, native_reconciliation_id, duplicate=False
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def record_native_reconciliation_operation(
        self,
        base_revision: int,
        native_reconciliation_id: str,
        operation_id: str,
        read_back: dict,
    ) -> dict:
        self._validate_revision(base_revision)
        _validate_text(native_reconciliation_id, 64, "invalid_native_reconciliation")
        _validate_text(operation_id, _MAX_KEY, "invalid_native_operation")
        clean_read_back = self._validate_native_read_back(read_back)
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            self._assert_not_settled(connection, "native_reconciliation", native_reconciliation_id, revision)
            native = connection.execute(
                "SELECT manifest FROM operating_native_reconciliations WHERE id = ?",
                (native_reconciliation_id,),
            ).fetchone()
            if native is None:
                raise OperatingError(
                    "native_reconciliation_not_found",
                    "native reconciliation preview does not exist",
                    current_revision=revision,
                )
            application = connection.execute(
                "SELECT status, target_observations FROM operating_native_reconciliation_applications "
                "WHERE native_reconciliation_id = ?",
                (native_reconciliation_id,),
            ).fetchone()
            if application is None:
                raise OperatingError(
                    "invalid_transition",
                    "native reconciliation approval must be bound before recording operations",
                    current_revision=revision,
                )
            manifest = self._validate_native_operations(
                self._decode_json_list(native["manifest"])
            )
            operation_map = {operation["id"]: operation for operation in manifest}
            operation = operation_map.get(operation_id)
            if operation is None:
                raise OperatingError(
                    "native_operation_not_found",
                    "operation is not part of the approved manifest",
                    current_revision=revision,
                )
            rows = {
                row["operation_id"]: row
                for row in connection.execute(
                    "SELECT operation_id, outcome, observed_target_id, read_back, mismatches, updated_at "
                    "FROM operating_native_reconciliation_operations "
                    "WHERE native_reconciliation_id = ?",
                    (native_reconciliation_id,),
                )
            }
            row = rows[operation_id]
            prior_read_backs = (
                self._decode_json_list(row["read_back"])
                if row["read_back"] is not None
                else []
            )
            if prior_read_backs:
                prior_read_back = prior_read_backs[-1]
                prior_time = datetime.fromisoformat(prior_read_back["observed_at"])
                new_time = datetime.fromisoformat(clean_read_back["observed_at"])
                if new_time < prior_time:
                    raise OperatingError(
                        "stale_read_back",
                        "operation read-back is older than retained evidence",
                        current_revision=revision,
                    )
                if new_time == prior_time:
                    if prior_read_back == clean_read_back:
                        projection = self._projection(
                            connection,
                            full_native_reconciliation_id=native_reconciliation_id,
                        )
                        connection.commit()
                        return self._native_reconciliation_write_result(
                            projection, native_reconciliation_id, duplicate=True
                        )
                    raise OperatingError(
                        "read_back_conflict",
                        "operation read-back conflicts with evidence at the same timestamp",
                        current_revision=revision,
                    )
            if row["outcome"] == "applied":
                raise OperatingError(
                    "invalid_transition",
                    "an applied operation cannot be replaced by different evidence",
                    current_revision=revision,
                )
            dependencies = operation["depends_on"]
            if any(rows[dependency]["outcome"] != "applied" for dependency in dependencies):
                raise OperatingError(
                    "dependency_not_applied",
                    "every operation dependency must be applied first",
                    current_revision=revision,
                )
            approval_observations = {
                observation["operation_id"]: observation
                for observation in self._decode_json_list(application["target_observations"])
            }
            lower_bound = datetime.fromisoformat(
                approval_observations[operation_id]["observed_at"]
            )
            for dependency in dependencies:
                dependency_history = self._decode_json_list(rows[dependency]["read_back"])
                if dependency_history:
                    lower_bound = max(
                        lower_bound,
                        datetime.fromisoformat(dependency_history[-1]["observed_at"]),
                    )
            if datetime.fromisoformat(clean_read_back["observed_at"]) <= lower_bound:
                raise OperatingError(
                    "stale_read_back",
                    "operation read-back must be newer than approval and dependency evidence",
                    current_revision=revision,
                )
            if base_revision != revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed; reload before writing",
                    current_revision=revision,
                )
            outcome, mismatches = self._evaluate_native_read_back(
                operation, clean_read_back
            )
            now = _now()
            connection.execute(
                "UPDATE operating_native_reconciliation_operations "
                "SET outcome = ?, observed_target_id = ?, read_back = ?, mismatches = ?, updated_at = ? "
                "WHERE native_reconciliation_id = ? AND operation_id = ?",
                (
                    outcome,
                    clean_read_back["observed_target_id"],
                    _canonical_json([*prior_read_backs, clean_read_back][-_MAX_READ_BACKS:]),
                    _canonical_json(mismatches),
                    now,
                    native_reconciliation_id,
                    operation_id,
                ),
            )
            if outcome == "unknown":
                blocked_ids = self._native_transitive_dependents(manifest, operation_id)
                if blocked_ids:
                    connection.executemany(
                        "UPDATE operating_native_reconciliation_operations "
                        "SET outcome = 'skipped', observed_target_id = NULL, read_back = NULL, "
                        "mismatches = ?, updated_at = ? "
                        "WHERE native_reconciliation_id = ? AND operation_id = ? "
                        "AND outcome = 'pending'",
                        [
                            (
                                _canonical_json([f"dependency:{operation_id}"]),
                                now,
                                native_reconciliation_id,
                                blocked_id,
                            )
                            for blocked_id in blocked_ids
                        ],
                    )
            else:
                outcomes = {
                    result["operation_id"]: result["outcome"]
                    for result in connection.execute(
                        "SELECT operation_id, outcome "
                        "FROM operating_native_reconciliation_operations "
                        "WHERE native_reconciliation_id = ?",
                        (native_reconciliation_id,),
                    )
                }
                for candidate in manifest:
                    if outcomes[candidate["id"]] != "skipped":
                        continue
                    if all(outcomes[dependency] == "applied" for dependency in candidate["depends_on"]):
                        connection.execute(
                            "UPDATE operating_native_reconciliation_operations "
                            "SET outcome = 'pending', mismatches = '[]', updated_at = ? "
                            "WHERE native_reconciliation_id = ? AND operation_id = ?",
                            (now, native_reconciliation_id, candidate["id"]),
                        )
                        outcomes[candidate["id"]] = "pending"
            result_outcomes = [
                result["outcome"]
                for result in connection.execute(
                    "SELECT outcome FROM operating_native_reconciliation_operations "
                    "WHERE native_reconciliation_id = ? ORDER BY rowid",
                    (native_reconciliation_id,),
                )
            ]
            if all(result == "applied" for result in result_outcomes):
                application_status = "applied"
            elif any(result in {"unknown", "skipped"} for result in result_outcomes):
                application_status = "unknown"
            else:
                application_status = "approved"
            connection.execute(
                "UPDATE operating_native_reconciliation_applications "
                "SET status = ?, updated_at = ? WHERE native_reconciliation_id = ?",
                (application_status, now, native_reconciliation_id),
            )
            connection.execute(
                "UPDATE operating_meta SET revision = ? WHERE singleton = 1",
                (revision + 1,),
            )
            projection = self._projection(
                connection, full_native_reconciliation_id=native_reconciliation_id
            )
            connection.commit()
            return self._native_reconciliation_write_result(
                projection, native_reconciliation_id, duplicate=False
            )
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def settle_operating_record(
        self,
        base_revision: int,
        record_kind: str,
        record_id: str,
        resolution: str,
        reason: str,
        superseded_by: str | None = None,
        observations: list[dict] | None = None,
        provider_read_back: dict | None = None,
    ) -> dict:
        self._validate_revision(base_revision)
        if record_kind not in _SETTLEMENT_KINDS:
            raise OperatingError("invalid_settlement", "record_kind must be native_reconciliation, workspace_import, or prepared_change")
        if resolution not in _SETTLEMENT_RESOLUTIONS:
            raise OperatingError(
                "invalid_settlement", "resolution must be abandoned or superseded"
            )
        if not isinstance(reason, str) or not reason.strip():
            raise OperatingError("invalid_settlement", "reason is required")
        _validate_text(reason, _MAX_LONG_TEXT, "invalid_settlement")
        _validate_text(record_id, 64, "invalid_settlement")
        if superseded_by is not None:
            _validate_text(superseded_by, 64, "invalid_settlement")
        clean_observations = self._validate_settlement_observations(observations)
        clean_provider_read_back = (
            None
            if provider_read_back is None
            else self._validate_workspace_import_read_back(provider_read_back)
            if record_kind == "workspace_import"
            else self._validate_read_back(provider_read_back)
        )
        not_found = {
            "native_reconciliation": ("native_reconciliation_not_found", "native reconciliation preview does not exist"),
            "workspace_import": ("workspace_import_not_found", "workspace import preview does not exist"),
            "prepared_change": ("preview_not_found", "prepared preview does not exist"),
        }[record_kind]
        self._initialize()
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            revision = self._revision(connection)
            projection = self._projection(
                connection,
                full_native_reconciliation_id=record_id if record_kind == "native_reconciliation" else None,
                full_workspace_import_id=record_id if record_kind == "workspace_import" else None,
            )
            collection = {
                "native_reconciliation": projection["native_reconciliations"],
                "workspace_import": projection["workspace_imports"],
                "prepared_change": projection["previews"],
            }[record_kind]
            record = next((entry for entry in collection if entry["id"] == record_id), None)
            if record is None:
                raise OperatingError(not_found[0], not_found[1], current_revision=revision)
            if superseded_by is not None and superseded_by == record_id:
                raise OperatingError("invalid_settlement", "a record cannot supersede itself", current_revision=revision)
            if superseded_by is not None and not any(entry["id"] == superseded_by for entry in collection):
                raise OperatingError(not_found[0], f"superseded_by {not_found[1]}", current_revision=revision)
            prior_status = record["status"]
            evidence: list[dict] = []
            if resolution == "superseded":
                if prior_status != "unknown" or record_kind not in {
                    "native_reconciliation",
                    "prepared_change",
                }:
                    raise OperatingError(
                        "invalid_transition",
                        "only an unknown prepared change or native reconciliation can be superseded",
                        current_revision=revision,
                    )
                if record_kind == "native_reconciliation":
                    if clean_provider_read_back is not None:
                        raise OperatingError(
                            "invalid_settlement",
                            "native reconciliation supersession uses operation observations",
                            current_revision=revision,
                        )
                    evidence = self._prove_native_superseded(
                        record, clean_observations, revision
                    )
                else:
                    if clean_observations:
                        raise OperatingError(
                            "invalid_settlement",
                            "prepared change supersession uses provider_read_back",
                            current_revision=revision,
                        )
                    evidence = self._prove_prepared_change_superseded(
                        record, clean_provider_read_back, revision
                    )
            else:
                if record_kind != "native_reconciliation" and prior_status == "unknown":
                    if clean_observations:
                        raise OperatingError(
                            "invalid_settlement",
                            f"{record_kind.replace('_', ' ')} abandonment uses provider_read_back",
                            current_revision=revision,
                        )
                    prove_not_landed = {
                        "prepared_change": self._prove_prepared_change_not_landed,
                        "workspace_import": self._prove_workspace_import_not_landed,
                    }[record_kind]
                    evidence = prove_not_landed(record, clean_provider_read_back, revision)
                elif clean_provider_read_back is not None:
                    raise OperatingError(
                        "invalid_settlement",
                        "provider_read_back is only valid for an unknown prepared change or workspace import",
                        current_revision=revision,
                    )
                elif prior_status == "prepared":
                    pass
                elif record_kind == "native_reconciliation" and prior_status in {"approved", "unknown"}:
                    if prior_status == "approved" and any(
                        result["outcome"] != "pending" for result in record["application"]["operations"]
                    ):
                        raise OperatingError(
                            "invalid_transition",
                            "an approved native reconciliation with a recorded receipt cannot be abandoned; record or resolve its operations",
                            current_revision=revision,
                        )
                    evidence = self._prove_native_write_did_not_land(
                        record, clean_observations, revision
                    )
                else:
                    raise OperatingError(
                        "invalid_transition",
                        f"a {prior_status} {record_kind.replace('_', ' ')} cannot be abandoned; resolve it with a fresh provider read-back",
                        current_revision=revision,
                    )
            if base_revision != revision:
                raise OperatingError("revision_conflict", "operating state changed; reload before writing", current_revision=revision)
            now = _now()
            connection.execute(
                "INSERT INTO operating_settlements(record_kind, record_id, resolution, prior_status, reason, "
                "superseded_by, evidence, settled_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (record_kind, record_id, resolution, prior_status, reason.strip(), superseded_by, _canonical_json(evidence), now),
            )
            connection.execute("UPDATE operating_meta SET revision = ? WHERE singleton = 1", (revision + 1,))
            projection = self._projection(
                connection,
                full_native_reconciliation_id=record_id if record_kind == "native_reconciliation" else None,
                full_workspace_import_id=record_id if record_kind == "workspace_import" else None,
            )
            connection.commit()
            if record_kind == "native_reconciliation":
                return self._native_reconciliation_write_result(projection, record_id, duplicate=False)
            if record_kind == "workspace_import":
                return self._workspace_import_write_result(projection, record_id, duplicate=False)
            return self._write_result(projection, record_id, duplicate=False)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _assert_not_settled(connection: sqlite3.Connection, record_kind: str, record_id: str, revision: int) -> None:
        row = connection.execute(
            "SELECT resolution FROM operating_settlements WHERE record_kind = ? AND record_id = ?",
            (record_kind, record_id),
        ).fetchone()
        if row is not None:
            raise OperatingError(
                "invalid_transition",
                f"this {record_kind.replace('_', ' ')} was {row['resolution']}; prepare a new record instead of reusing it",
                current_revision=revision,
            )

    @staticmethod
    def _prepare_fingerprint(
        connection: sqlite3.Connection, record_kind: str, fingerprint: str
    ) -> tuple[str, str | None]:
        """Return the fingerprint to prepare under and the record that still holds it, if any."""
        table, _ = _SETTLEMENT_TABLES[record_kind]
        # 0.21.0 could abandon an approved record without evidence. Its write may have landed, so it
        # still holds its fingerprint.
        while True:
            existing = connection.execute(
                "SELECT r.id, s.resolution "
                f"FROM {table} r LEFT JOIN operating_settlements s "
                "ON s.record_kind = ? AND s.record_id = r.id "
                "AND (s.prior_status = 'prepared' OR s.evidence != '[]') WHERE r.fingerprint = ?",
                (record_kind, fingerprint),
            ).fetchone()
            if existing is None:
                return fingerprint, None
            if existing["resolution"] is None:
                return fingerprint, existing["id"]
            # A settled record keeps its unique fingerprint, so its successor derives one from it.
            fingerprint = _identity(
                {"fingerprint": fingerprint, "settled_record_id": existing["id"]}
            )

    @classmethod
    def _assert_newer_than_settlement(
        cls,
        connection: sqlite3.Connection,
        record_kind: str,
        record_id: str,
        approval_evidence: list[dict],
        revision: int,
    ) -> None:
        """Keep evidence from before an earlier attempt was settled from approving the same change again."""
        table, change = _SETTLEMENT_TABLES[record_kind]
        oldest = min(
            datetime.fromisoformat(evidence["observed_at"]) for evidence in approval_evidence
        )
        for row in connection.execute(
            f"SELECT s.evidence FROM {table} r JOIN {table} earlier ON earlier.{change} = r.{change} "
            "JOIN operating_settlements s ON s.record_kind = ? AND s.record_id = earlier.id "
            "WHERE r.id = ?",
            (record_kind, record_id),
        ):
            for proof in cls._decode_json_list(row["evidence"]):
                if oldest <= datetime.fromisoformat(proof["read_back"]["observed_at"]):
                    raise OperatingError(
                        "stale_read_back",
                        "approval evidence must be newer than the read-back that settled an earlier "
                        "record of this change; reread the sources and destination",
                        current_revision=revision,
                    )

    @classmethod
    def _validate_settlement_observations(cls, observations: object) -> list[dict]:
        if observations is None:
            return []
        if not isinstance(observations, list) or len(observations) > _MAX_NATIVE_OPERATIONS:
            raise OperatingError("invalid_settlement", "observations must be a bounded list")
        clean = []
        seen: set[str] = set()
        for observation in observations:
            if not isinstance(observation, dict) or set(observation) != {"operation_id", "read_back"}:
                raise OperatingError("invalid_settlement", "each observation needs operation_id and read_back")
            _validate_text(observation["operation_id"], _MAX_KEY, "invalid_settlement")
            if observation["operation_id"] in seen:
                raise OperatingError("invalid_settlement", "each operation may have one observation")
            seen.add(observation["operation_id"])
            clean.append({
                "operation_id": observation["operation_id"],
                "read_back": cls._validate_native_read_back(observation["read_back"]),
            })
        return clean

    @classmethod
    def _prove_native_write_did_not_land(cls, record: dict, observations: list[dict], revision: int) -> list[dict]:
        operations = {operation["id"]: operation for operation in record["operations"]}
        results = {result["operation_id"]: result for result in record["application"]["operations"]}
        approval = {
            observation["operation_id"]: observation
            for observation in record["application"]["target_observations"]
        }
        supplied = {observation["operation_id"]: observation["read_back"] for observation in observations}
        # A pending operation may have been sent before a crash, so it needs proof too.
        unresolved = [operation_id for operation_id, result in results.items() if result["outcome"] != "applied"]
        if not unresolved:
            raise OperatingError(
                "observation_required",
                "an unknown native reconciliation has no unresolved operation receipts to verify; inspect it by exact id",
                current_revision=revision,
            )
        missing = [operation_id for operation_id in unresolved if operation_id not in supplied]
        if missing:
            raise OperatingError(
                "observation_required",
                f"an {record['status']} native reconciliation needs a fresh read-back for every operation that is not applied: " + ", ".join(missing),
                current_revision=revision,
            )
        evidence = []
        for operation_id in unresolved:
            operation = operations[operation_id]
            read_back = supplied[operation_id]
            retained = results[operation_id]["read_backs"]
            lower_bound = datetime.fromisoformat(
                retained[-1]["observed_at"] if retained else approval[operation_id]["observed_at"]
            )
            if datetime.fromisoformat(read_back["observed_at"]) <= lower_bound:
                raise OperatingError(
                    "stale_read_back",
                    f"the read-back for {operation_id} must be newer than its retained evidence",
                    current_revision=revision,
                )
            if read_back["error"] is not None:
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} reports an error; it does not prove the write was skipped",
                    current_revision=revision,
                )
            if not cls._native_read_back_identity_matches(operation, read_back):
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} does not identify the approved provider target",
                    current_revision=revision,
                )
            if set(read_back["values"]) != set(operation["before"]):
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} does not cover every approved field",
                    current_revision=revision,
                )
            outcome, _ = cls._evaluate_native_read_back(operation, read_back)
            if outcome == "applied":
                raise OperatingError(
                    "record_as_applied",
                    f"the fresh read-back for {operation_id} matches the approved after-state; record it with record_native_reconciliation_operation instead of abandoning",
                    current_revision=revision,
                )
            if not cls._native_values_equivalent(
                operation, operation["before"], read_back["values"]
            ):
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} matches neither the approved before-state nor the after-state",
                    current_revision=revision,
                )
            evidence.append({"operation_id": operation_id, "read_back": read_back})
        return evidence

    @classmethod
    def _prove_native_superseded(
        cls, record: dict, observations: list[dict], revision: int
    ) -> list[dict]:
        operations = {operation["id"]: operation for operation in record["operations"]}
        results = {
            result["operation_id"]: result
            for result in record["application"]["operations"]
        }
        approval = {
            observation["operation_id"]: observation
            for observation in record["application"]["target_observations"]
        }
        supplied = {
            observation["operation_id"]: observation["read_back"]
            for observation in observations
        }
        unresolved = [
            operation["id"]
            for operation in record["operations"]
            if results[operation["id"]]["outcome"] != "applied"
        ]
        if not unresolved:
            raise OperatingError(
                "observation_required",
                "an unknown native reconciliation has no unresolved operations to supersede",
                current_revision=revision,
            )
        missing = [operation_id for operation_id in unresolved if operation_id not in supplied]
        extra = [operation_id for operation_id in supplied if operation_id not in unresolved]
        if missing or extra:
            details = []
            if missing:
                details.append("missing " + ", ".join(missing))
            if extra:
                details.append("unexpected " + ", ".join(extra))
            raise OperatingError(
                "observation_required",
                "a superseded native reconciliation needs one fresh read-back for every unresolved operation: "
                + "; ".join(details),
                current_revision=revision,
            )
        evidence = []
        has_third_state = False
        for operation_id in unresolved:
            operation = operations[operation_id]
            read_back = supplied[operation_id]
            retained = results[operation_id]["read_backs"]
            lower_bound = datetime.fromisoformat(
                retained[-1]["observed_at"]
                if retained
                else approval[operation_id]["observed_at"]
            )
            if datetime.fromisoformat(read_back["observed_at"]) <= lower_bound:
                raise OperatingError(
                    "stale_read_back",
                    f"the read-back for {operation_id} must be newer than its retained evidence",
                    current_revision=revision,
                )
            if read_back["error"] is not None:
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} reports an error",
                    current_revision=revision,
                )
            if not cls._native_read_back_identity_matches(operation, read_back):
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} does not identify the approved provider target",
                    current_revision=revision,
                )
            if set(read_back["values"]) != set(operation["after"]):
                raise OperatingError(
                    "observation_inconclusive",
                    f"the read-back for {operation_id} does not cover every approved field",
                    current_revision=revision,
                )
            if cls._native_values_equivalent(
                operation, operation["after"], read_back["values"]
            ):
                raise OperatingError(
                    "record_as_applied",
                    f"the fresh read-back for {operation_id} matches the approved after-state; record it with record_native_reconciliation_operation",
                    current_revision=revision,
                )
            classification = (
                "before"
                if cls._native_values_equivalent(
                    operation, operation["before"], read_back["values"]
                )
                else "superseded"
            )
            has_third_state = has_third_state or classification == "superseded"
            evidence.append(
                {
                    "operation_id": operation_id,
                    "classification": classification,
                    "read_back": read_back,
                }
            )
        if not has_third_state:
            raise OperatingError(
                "record_as_abandoned",
                "every unresolved operation still matches its approved before-state; abandon the reconciliation instead",
                current_revision=revision,
            )
        return evidence

    @classmethod
    def _prove_prepared_change_superseded(
        cls, record: dict, read_back: dict | None, revision: int
    ) -> list[dict]:
        retained = cls._validate_settlement_read_back(
            "prepared change", record, read_back, revision
        )
        assert read_back is not None
        evaluated = cls._evaluate_read_back(
            read_back,
            record["destination"],
            record["application"]["destination_snapshot"],
        )
        if evaluated["outcome"] == "applied":
            raise OperatingError(
                "record_as_applied",
                "the fresh read-back matches the approved prepared change; reconcile it as applied instead",
                current_revision=revision,
            )
        if cls._prepared_read_back_matches_snapshot(
            read_back, record["application"]["destination_snapshot"]
        ):
            raise OperatingError(
                "record_as_abandoned",
                "the fresh read-back matches the approved before-state; abandon the prepared change instead",
                current_revision=revision,
            )
        if read_back["issue"] is None or read_back["project"] is None:
            raise OperatingError(
                "observation_inconclusive",
                "the prepared change read-back is neither the approved before-state nor a complete third state",
                current_revision=revision,
            )
        prior = next(
            (
                candidate
                for candidate in reversed(retained)
                if candidate.get("issue") is not None
                and candidate.get("project") is not None
            ),
            None,
        )
        if prior is None:
            raise OperatingError(
                "observation_inconclusive",
                "the unresolved prepared change has no retained provider identity to supersede",
                current_revision=revision,
            )
        stable_issue_fields = {"id", "identifier", "project_id", "team_id"}
        stable_project_fields = {"id", "team_id"}
        if any(
            read_back["issue"][field] != prior["issue"][field]
            for field in stable_issue_fields
        ) or any(
            read_back["project"][field] != prior["project"][field]
            for field in stable_project_fields
        ):
            raise OperatingError(
                "observation_inconclusive",
                "the prepared change read-back does not identify the retained Linear issue and project",
                current_revision=revision,
            )
        return [{"classification": "superseded", "read_back": read_back}]

    @classmethod
    def _prove_prepared_change_not_landed(
        cls, record: dict, read_back: dict | None, revision: int
    ) -> list[dict]:
        cls._validate_settlement_read_back("prepared change", record, read_back, revision)
        assert read_back is not None
        evaluated = cls._evaluate_read_back(
            read_back,
            record["destination"],
            record["application"]["destination_snapshot"],
        )
        if evaluated["outcome"] == "applied":
            raise OperatingError(
                "record_as_applied",
                "the fresh read-back matches the approved prepared change; reconcile it as applied instead",
                current_revision=revision,
            )
        if not cls._prepared_read_back_matches_snapshot(
            read_back, record["application"]["destination_snapshot"]
        ):
            raise OperatingError(
                "observation_inconclusive",
                "the prepared change read-back does not match the approved before-state",
                current_revision=revision,
            )
        return [{"classification": "before", "read_back": read_back}]

    @classmethod
    def _prove_workspace_import_not_landed(
        cls, record: dict, read_back: dict | None, revision: int
    ) -> list[dict]:
        retained = cls._validate_settlement_read_back(
            "workspace import", record, read_back, revision
        )
        assert read_back is not None
        proposal = record["proposal"]
        snapshot = record["application"]["destination_snapshot"]
        evaluated = cls._evaluate_workspace_import_read_back(
            read_back, proposal, snapshot, retained
        )
        if evaluated["outcome"] == "applied":
            raise OperatingError(
                "record_as_applied",
                "the fresh read-back matches the approved workspace import; reconcile it as applied instead",
                current_revision=revision,
            )
        reused_ids = {project["existing_project_id"] for project in proposal["projects"]}
        reused_projects = [
            project for project in snapshot["projects"] if project["id"] in reused_ids
        ]
        if read_back["issues"] or read_back["projects"] != reused_projects:
            raise OperatingError(
                "observation_inconclusive",
                "the workspace import read-back does not match the approved before-state",
                current_revision=revision,
            )
        return [{"classification": "before", "read_back": read_back}]

    @staticmethod
    def _validate_settlement_read_back(
        label: str, record: dict, read_back: dict | None, revision: int
    ) -> list[dict]:
        if read_back is None:
            raise OperatingError(
                "observation_required",
                f"an unknown {label} needs a fresh provider_read_back",
                current_revision=revision,
            )
        application = record.get("application") or {}
        retained = application.get("read_backs", [])
        if not retained:
            raise OperatingError(
                "observation_inconclusive",
                f"the unresolved {label} has no retained provider evidence",
                current_revision=revision,
            )
        lower_bound = max(
            datetime.fromisoformat(evidence["observed_at"])
            for evidence in [application["destination_snapshot"], *retained]
        )
        if datetime.fromisoformat(read_back["observed_at"]) <= lower_bound:
            raise OperatingError(
                "stale_read_back",
                f"the {label} read-back must be newer than its approval and retained evidence",
                current_revision=revision,
            )
        if read_back["error"] is not None:
            raise OperatingError(
                "observation_inconclusive",
                f"the {label} read-back reports an error",
                current_revision=revision,
            )
        return retained

    @staticmethod
    def _prepared_read_back_matches_snapshot(read_back: dict, snapshot: dict) -> bool:
        issue_matches = snapshot["issue_matches"]
        if issue_matches or read_back["issue"] is not None:
            return False
        project_matches = snapshot["project_matches"]
        if not project_matches:
            return read_back["project"] is None
        if len(project_matches) != 1 or read_back["project"] is None:
            return False
        expected = project_matches[0]
        return all(
            read_back["project"].get(field) == value
            for field, value in expected.items()
        )

    def _connection(self) -> sqlite3.Connection:
        secure_existing_database(self.database_path)
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        initialize_database(self.database_path)

    def _read_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self.database_path.resolve().as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _operating_tables(connection: sqlite3.Connection) -> set[str]:
        placeholders = ", ".join("?" for _ in _OPERATING_TABLES)
        rows = connection.execute(
            f"SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ({placeholders})",
            tuple(sorted(_OPERATING_TABLES)),
        )
        return {row["name"] for row in rows}

    @staticmethod
    def _revision(connection: sqlite3.Connection) -> int:
        row = connection.execute("SELECT revision FROM operating_meta WHERE singleton = 1").fetchone()
        if row is None:
            raise OperatingError("state_unreadable", "operating state metadata is missing")
        return row["revision"]

    @classmethod
    def _exact_projection(
        cls,
        connection: sqlite3.Connection,
        operating_tables: set[str],
        *,
        preview_id: str | None,
        workspace_import_id: str | None,
        native_reconciliation_id: str | None,
    ) -> dict:
        projection = {
            "revision": cls._revision(connection),
            "sources": [],
            "mandates": [],
            "previews": [],
            "workspace_imports": [],
            "native_reconciliations": [],
        }
        if preview_id is not None:
            row = connection.execute(
                "SELECT id, source_id, mandate_id, candidate, destination, status, "
                "created_at, updated_at FROM operating_previews WHERE id = ?",
                (preview_id,),
            ).fetchone()
            if row is None:
                raise OperatingError("preview_not_found", "prepared preview does not exist")
            application = None
            if "operating_promotion_applications" in operating_tables:
                application_row = connection.execute(
                    "SELECT preview_id, destination_snapshot, read_backs, started_at, updated_at "
                    "FROM operating_promotion_applications WHERE preview_id = ?",
                    (preview_id,),
                ).fetchone()
                if application_row is not None:
                    application = cls._application_projection(application_row)
            preview = cls._preview_projection(row, application)
            source_row = connection.execute(
                "SELECT id, kind, locator, content_hash, occurred_at, sharing_scope, created_at "
                "FROM operating_sources WHERE id = ?",
                (row["source_id"],),
            ).fetchone()
            mandate_row = connection.execute(
                "SELECT id, mandate_key, version_hash, payload, status, created_at "
                "FROM operating_mandates WHERE id = ?",
                (row["mandate_id"],),
            ).fetchone()
            if source_row is None or mandate_row is None:
                raise OperatingError("state_unreadable", "operating record dependencies are missing")
            cls._attach_exact_settlement(
                connection, operating_tables, "prepared_change", preview
            )
            projection.update(
                {
                    "sources": [cls._source_projection(source_row)],
                    "mandates": [cls._mandate_projection(mandate_row)],
                    "previews": [preview],
                }
            )
            return projection

        if workspace_import_id is not None:
            if "operating_workspace_imports" not in operating_tables:
                raise OperatingError(
                    "workspace_import_not_found", "workspace import preview does not exist"
                )
            row = connection.execute(
                "SELECT id, sources, destination_snapshot, proposal, status, created_at, updated_at "
                "FROM operating_workspace_imports WHERE id = ?",
                (workspace_import_id,),
            ).fetchone()
            if row is None:
                raise OperatingError(
                    "workspace_import_not_found", "workspace import preview does not exist"
                )
            application = None
            if "operating_workspace_import_applications" in operating_tables:
                application_row = connection.execute(
                    "SELECT workspace_import_id, destination_snapshot, read_backs, status, "
                    "started_at, updated_at FROM operating_workspace_import_applications "
                    "WHERE workspace_import_id = ?",
                    (workspace_import_id,),
                ).fetchone()
                if application_row is not None:
                    application = cls._workspace_import_application_projection(
                        application_row
                    )
            workspace_import = cls._workspace_import_projection(
                row, application, include_details=True
            )
            cls._attach_exact_settlement(
                connection, operating_tables, "workspace_import", workspace_import
            )
            projection["workspace_imports"] = [workspace_import]
            return projection

        if "operating_native_reconciliations" not in operating_tables:
            raise OperatingError(
                "native_reconciliation_not_found",
                "native reconciliation preview does not exist",
            )
        row = connection.execute(
            "SELECT id, source_versions, coverage, proposal, manifest, manifest_hash, "
            "status, created_at, updated_at FROM operating_native_reconciliations WHERE id = ?",
            (native_reconciliation_id,),
        ).fetchone()
        if row is None:
            raise OperatingError(
                "native_reconciliation_not_found",
                "native reconciliation preview does not exist",
            )
        application = cls._exact_native_application(
            connection, operating_tables, native_reconciliation_id
        )
        native = cls._native_reconciliation_projection(
            row, application, include_details=True
        )
        cls._attach_exact_settlement(
            connection, operating_tables, "native_reconciliation", native
        )
        projection["native_reconciliations"] = [native]
        return projection

    @classmethod
    def _attach_exact_settlement(
        cls,
        connection: sqlite3.Connection,
        operating_tables: set[str],
        record_kind: str,
        record: dict,
    ) -> None:
        if "operating_settlements" not in operating_tables:
            return
        row = connection.execute(
            "SELECT record_kind, record_id, resolution, prior_status, reason, superseded_by, "
            "evidence, settled_at FROM operating_settlements "
            "WHERE record_kind = ? AND record_id = ?",
            (record_kind, record["id"]),
        ).fetchone()
        if row is not None:
            settlement = cls._settlement_projection(row)
            record["status"] = settlement["resolution"]
            record["settlement"] = settlement

    @classmethod
    def _exact_native_application(
        cls,
        connection: sqlite3.Connection,
        operating_tables: set[str],
        native_reconciliation_id: str,
    ) -> dict | None:
        if "operating_native_reconciliation_applications" not in operating_tables:
            return None
        operation_results = []
        if "operating_native_reconciliation_operations" in operating_tables:
            operation_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(operating_native_reconciliation_operations)"
                )
            }
            identity_column = (
                "observed_target_id"
                if "observed_target_id" in operation_columns
                else "provider_identity AS observed_target_id"
            )
            operation_results = [
                cls._native_operation_result_projection(row)
                for row in connection.execute(
                    f"SELECT native_reconciliation_id, operation_id, outcome, {identity_column}, "
                    "read_back, mismatches, updated_at "
                    "FROM operating_native_reconciliation_operations "
                    "WHERE native_reconciliation_id = ? ORDER BY rowid",
                    (native_reconciliation_id,),
                )
            ]
        application_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(operating_native_reconciliation_applications)"
            )
        }
        approval_reference_column = (
            "approved_native_reconciliation_id"
            if "approved_native_reconciliation_id" in application_columns
            else "native_reconciliation_id AS approved_native_reconciliation_id"
        )
        application_row = connection.execute(
            f"SELECT native_reconciliation_id, {approval_reference_column}, source_versions, "
            "target_observations, status, started_at, updated_at "
            "FROM operating_native_reconciliation_applications "
            "WHERE native_reconciliation_id = ?",
            (native_reconciliation_id,),
        ).fetchone()
        return (
            cls._native_application_projection(application_row, operation_results)
            if application_row is not None
            else None
        )

    @classmethod
    def _projection(
        cls,
        connection: sqlite3.Connection,
        full_workspace_import_id: str | None = None,
        full_native_reconciliation_id: str | None = None,
    ) -> dict:
        sources = [cls._source_projection(row) for row in connection.execute(
            "SELECT id, kind, locator, content_hash, occurred_at, sharing_scope, created_at "
            "FROM operating_sources ORDER BY created_at, id"
        )]
        mandates = [cls._mandate_projection(row) for row in connection.execute(
            "SELECT id, mandate_key, version_hash, payload, status, created_at "
            "FROM operating_mandates ORDER BY created_at, id"
        )]
        applications = {}
        if "operating_promotion_applications" in cls._operating_tables(connection):
            applications = {
                row["preview_id"]: cls._application_projection(row)
                for row in connection.execute(
                    "SELECT preview_id, destination_snapshot, read_backs, started_at, updated_at "
                    "FROM operating_promotion_applications"
                )
            }
        previews = [cls._preview_projection(row, applications.get(row["id"])) for row in connection.execute(
            "SELECT id, source_id, mandate_id, candidate, destination, status, created_at, updated_at "
            "FROM operating_previews ORDER BY created_at, id"
        )]
        workspace_imports = []
        if "operating_workspace_imports" in cls._operating_tables(connection):
            workspace_applications = {}
            if "operating_workspace_import_applications" in cls._operating_tables(connection):
                workspace_applications = {
                    row["workspace_import_id"]: cls._workspace_import_application_projection(row)
                    for row in connection.execute(
                        "SELECT workspace_import_id, destination_snapshot, read_backs, status, "
                        "started_at, updated_at FROM operating_workspace_import_applications"
                    )
                }
            workspace_imports = [
                cls._workspace_import_projection(
                    row,
                    workspace_applications.get(row["id"]),
                    include_details=row["id"] == full_workspace_import_id,
                )
                for row in connection.execute(
                    "SELECT id, sources, destination_snapshot, proposal, status, created_at, updated_at "
                    "FROM operating_workspace_imports ORDER BY created_at, id"
                )
            ]
        native_reconciliations = []
        if "operating_native_reconciliations" in cls._operating_tables(connection):
            native_applications = {}
            if "operating_native_reconciliation_applications" in cls._operating_tables(connection):
                operation_results: dict[str, list[dict]] = {}
                if "operating_native_reconciliation_operations" in cls._operating_tables(connection):
                    operation_columns = {
                        row["name"]
                        for row in connection.execute(
                            "PRAGMA table_info(operating_native_reconciliation_operations)"
                        )
                    }
                    identity_column = (
                        "observed_target_id"
                        if "observed_target_id" in operation_columns
                        else "provider_identity AS observed_target_id"
                    )
                    for row in connection.execute(
                        f"SELECT native_reconciliation_id, operation_id, outcome, {identity_column}, "
                        "read_back, mismatches, updated_at "
                        "FROM operating_native_reconciliation_operations "
                        "ORDER BY native_reconciliation_id, rowid"
                    ):
                        operation_results.setdefault(row["native_reconciliation_id"], []).append(
                            cls._native_operation_result_projection(row)
                        )
                application_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(operating_native_reconciliation_applications)"
                    )
                }
                approval_reference_column = (
                    "approved_native_reconciliation_id"
                    if "approved_native_reconciliation_id" in application_columns
                    else "native_reconciliation_id AS approved_native_reconciliation_id"
                )
                native_applications = {
                    row["native_reconciliation_id"]: cls._native_application_projection(
                        row, operation_results.get(row["native_reconciliation_id"], [])
                    )
                    for row in connection.execute(
                        f"SELECT native_reconciliation_id, {approval_reference_column}, "
                        "source_versions, target_observations, "
                        "status, started_at, updated_at "
                        "FROM operating_native_reconciliation_applications"
                    )
                }
            native_reconciliations = [
                cls._native_reconciliation_projection(
                    row,
                    native_applications.get(row["id"]),
                    include_details=row["id"] == full_native_reconciliation_id,
                )
                for row in connection.execute(
                    "SELECT id, source_versions, coverage, proposal, manifest, manifest_hash, "
                    "status, created_at, updated_at "
                    "FROM operating_native_reconciliations ORDER BY created_at, id"
                )
            ]
        if "operating_settlements" in cls._operating_tables(connection):
            settlements = {
                (row["record_kind"], row["record_id"]): cls._settlement_projection(row)
                for row in connection.execute(
                    "SELECT record_kind, record_id, resolution, prior_status, reason, superseded_by, "
                    "evidence, settled_at FROM operating_settlements"
                )
            }
            for kind, records in (
                ("prepared_change", previews),
                ("workspace_import", workspace_imports),
                ("native_reconciliation", native_reconciliations),
            ):
                for record in records:
                    settlement = settlements.get((kind, record["id"]))
                    if settlement is not None:
                        record["status"] = settlement["resolution"]
                        record["settlement"] = settlement
        return {
            "revision": cls._revision(connection),
            "sources": sources,
            "mandates": mandates,
            "previews": previews,
            "workspace_imports": workspace_imports,
            "native_reconciliations": native_reconciliations,
        }

    @classmethod
    def _settlement_projection(cls, row: sqlite3.Row) -> dict:
        return {
            "resolution": row["resolution"],
            "prior_status": row["prior_status"],
            "reason": row["reason"],
            "superseded_by": row["superseded_by"],
            "evidence": cls._decode_json_list(row["evidence"]),
            "settled_at": row["settled_at"],
        }

    @staticmethod
    def _source_projection(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "locator": row["locator"],
            "content_hash": row["content_hash"],
            "occurred_at": row["occurred_at"],
            "sharing_scope": row["sharing_scope"],
            "created_at": row["created_at"],
        }

    @classmethod
    def _mandate_projection(cls, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            **cls._decode_json(row["payload"]),
            "status": row["status"],
            "created_at": row["created_at"],
        }

    @classmethod
    def _preview_projection(cls, row: sqlite3.Row, application: dict | None = None) -> dict:
        return {
            "id": row["id"],
            "source_id": row["source_id"],
            "mandate_id": row["mandate_id"],
            "candidate": cls._decode_json(row["candidate"]),
            "destination": cls._decode_json(row["destination"]),
            "status": row["status"],
            "application": deepcopy(application),
            "reconciliation": deepcopy(application["read_backs"][-1])
            if application and application["read_backs"]
            else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @classmethod
    def _workspace_import_projection(
        cls,
        row: sqlite3.Row,
        application: dict | None,
        *,
        include_details: bool,
    ) -> dict:
        proposal = cls._decode_json(row["proposal"])
        result = {
            "id": row["id"],
            "title": proposal["title"],
            "consequence": proposal["consequence"],
            "project_count": len(proposal["projects"]),
            "issue_count": sum(len(project["issues"]) for project in proposal["projects"]),
            "status": application["status"] if application else row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_details:
            result.update(
                {
                    "sources": cls._decode_json_list(row["sources"]),
                    "destination_snapshot": cls._decode_json(row["destination_snapshot"]),
                    "proposal": proposal,
                    "application": deepcopy(application),
                    "reconciliation": deepcopy(application["read_backs"][-1])
                    if application and application["read_backs"]
                    else None,
                }
            )
        return result

    @classmethod
    def _native_reconciliation_projection(
        cls,
        row: sqlite3.Row,
        application: dict | None,
        *,
        include_details: bool,
    ) -> dict:
        proposal = cls._decode_json(row["proposal"])
        manifest = cls._decode_json_list(row["manifest"])
        operation_results = application["operations"] if application else []
        expected_targets = {
            operation["id"]: operation["target"]["id"]
            for operation in manifest
            if isinstance(operation, dict) and isinstance(operation.get("target"), dict)
        }
        for result in operation_results:
            result["expected_target_id"] = expected_targets.get(result["operation_id"])
        result = {
            "id": row["id"],
            "title": proposal["title"],
            "consequence": proposal["consequence"],
            "manifest_hash": row["manifest_hash"],
            "operation_count": len(manifest),
            "applied_count": sum(
                result["outcome"] == "applied" for result in operation_results
            ),
            "unknown_count": sum(
                result["outcome"] in {"unknown", "skipped"}
                for result in operation_results
            ),
            "status": application["status"] if application else row["status"],
            "coverage_state": _native_material_coverage_state(
                cls._decode_json_list(row["coverage"])
            ),
            "created_at": row["created_at"],
            "updated_at": application["updated_at"] if application else row["updated_at"],
        }
        if include_details:
            result.update(
                {
                    "source_versions": cls._decode_json_list(row["source_versions"]),
                    "coverage": cls._decode_json_list(row["coverage"]),
                    "proposal": proposal,
                    "operations": manifest,
                    "high_consequence_diffs": [
                        {
                            "operation_id": operation["id"],
                            "provider": operation["provider"],
                            "action": operation["action"],
                            "before": deepcopy(operation["before"]),
                            "after": deepcopy(operation["after"]),
                            "consequence": operation["consequence"],
                        }
                        for operation in manifest
                        if operation["risk"] == "high"
                    ],
                    "application": deepcopy(application),
                }
            )
        return result

    @staticmethod
    def _decode_json(payload: str) -> dict:
        try:
            value = json.loads(payload)
        except (TypeError, json.JSONDecodeError) as error:
            raise OperatingError("state_unreadable", "stored operating state cannot be read") from error
        if not isinstance(value, dict):
            raise OperatingError("state_unreadable", "stored operating state cannot be read")
        return value

    @staticmethod
    def _decode_json_list(payload: str) -> list:
        try:
            value = json.loads(payload)
        except (TypeError, json.JSONDecodeError) as error:
            raise OperatingError("state_unreadable", "stored operating state cannot be read") from error
        if not isinstance(value, list):
            raise OperatingError("state_unreadable", "stored operating state cannot be read")
        return value

    @classmethod
    def _application_projection(cls, row: sqlite3.Row) -> dict:
        return {
            "destination_snapshot": cls._decode_json(row["destination_snapshot"]),
            "read_backs": cls._decode_json_list(row["read_backs"]),
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
        }

    @classmethod
    def _workspace_import_application_projection(cls, row: sqlite3.Row) -> dict:
        return {
            "destination_snapshot": cls._decode_json(row["destination_snapshot"]),
            "read_backs": cls._decode_json_list(row["read_backs"]),
            "status": row["status"],
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
        }

    @classmethod
    def _native_application_projection(
        cls, row: sqlite3.Row, operation_results: list[dict]
    ) -> dict:
        return {
            "approved_native_reconciliation_id": row[
                "approved_native_reconciliation_id"
            ],
            "source_versions": cls._decode_json_list(row["source_versions"]),
            "target_observations": cls._decode_json_list(row["target_observations"]),
            "status": row["status"],
            "operations": deepcopy(operation_results),
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
        }

    @classmethod
    def _native_operation_result_projection(cls, row: sqlite3.Row) -> dict:
        read_backs = (
            cls._decode_json_list(row["read_back"])
            if row["read_back"] is not None
            else []
        )
        for read_back in read_backs:
            if "provider_identity" in read_back and "observed_target_id" not in read_back:
                read_back["observed_target_id"] = read_back.pop("provider_identity")
        return {
            "operation_id": row["operation_id"],
            "outcome": row["outcome"],
            "observed_target_id": row["observed_target_id"],
            "read_back": deepcopy(read_backs[-1]) if read_backs else None,
            "read_backs": deepcopy(read_backs),
            "mismatches": cls._decode_json_list(row["mismatches"]),
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _write_result(projection: dict, preview_id: str, *, duplicate: bool) -> dict:
        preview = next(entry for entry in projection["previews"] if entry["id"] == preview_id)
        source = next(entry for entry in projection["sources"] if entry["id"] == preview["source_id"])
        mandate = next(entry for entry in projection["mandates"] if entry["id"] == preview["mandate_id"])
        return {
            "revision": projection["revision"],
            "source": deepcopy(source),
            "mandate": deepcopy(mandate),
            "preview": deepcopy(preview),
            "duplicate": duplicate,
        }

    @staticmethod
    def _workspace_import_write_result(
        projection: dict, workspace_import_id: str, *, duplicate: bool
    ) -> dict:
        workspace_import = next(
            entry
            for entry in projection["workspace_imports"]
            if entry["id"] == workspace_import_id
        )
        return {
            "revision": projection["revision"],
            "workspace_import": deepcopy(workspace_import),
            "duplicate": duplicate,
        }

    @staticmethod
    def _native_reconciliation_write_result(
        projection: dict, native_reconciliation_id: str, *, duplicate: bool
    ) -> dict:
        native_reconciliation = next(
            entry
            for entry in projection["native_reconciliations"]
            if entry["id"] == native_reconciliation_id
        )
        return {
            "revision": projection["revision"],
            "native_reconciliation": deepcopy(native_reconciliation),
            "duplicate": duplicate,
        }

    @staticmethod
    def _validate_source(source: object) -> dict:
        if not isinstance(source, dict) or set(source) != _SOURCE_FIELDS:
            raise OperatingError("invalid_source", "source must contain only approved fields")
        kind = source.get("kind")
        locator = source.get("locator")
        sharing_scope = source.get("sharing_scope")
        source_properties = _PROMOTION_INPUT_SCHEMA["properties"]["source"]["properties"]
        if kind not in source_properties["kind"]["enum"] or sharing_scope not in source_properties["sharing_scope"]["enum"]:
            raise OperatingError("invalid_source", "source kind or sharing scope is unsupported")
        _validate_text(locator, _MAX_LOCATOR, "invalid_source")
        if kind == "direct_file":
            if not Path(locator).is_absolute():
                raise OperatingError("invalid_source", "direct file locators must be absolute")
        elif kind == "codex_thread":
            parsed = urlsplit(locator)
            query = parse_qs(parsed.query, keep_blank_values=True)
            thread_id = parsed.path.removeprefix("/")
            latest_turn = query.get("latest_turn", [])
            if (
                parsed.scheme != "codex"
                or parsed.netloc != "thread"
                or not thread_id
                or parsed.fragment
                or set(query) != {"latest_turn"}
                or len(latest_turn) != 1
                or not latest_turn[0]
            ):
                raise OperatingError(
                    "invalid_source",
                    "Codex task locators must identify the task and latest completed turn",
                )
        return {
            "kind": kind,
            "locator": locator,
            "occurred_at": _validate_timestamp(source.get("occurred_at"), "invalid_source"),
            "sharing_scope": sharing_scope,
        }

    @staticmethod
    def _validate_mandate(mandate: object) -> dict:
        if not isinstance(mandate, dict) or set(mandate) != _MANDATE_FIELDS:
            raise OperatingError("invalid_mandate", "mandate must contain only approved fields")
        for field in _MANDATE_FIELDS:
            _validate_text(mandate[field], _MAX_KEY if field == "key" else _MAX_LONG_TEXT, "invalid_mandate")
        return {field: mandate[field] for field in sorted(_MANDATE_FIELDS)}

    @staticmethod
    def _validate_candidate(candidate: object) -> dict:
        candidate_properties = _PROMOTION_INPUT_SCHEMA["properties"]["candidate"]["properties"]
        if (
            not isinstance(candidate, dict)
            or set(candidate) != _CANDIDATE_FIELDS
            or candidate.get("kind") not in candidate_properties["kind"]["enum"]
        ):
            raise OperatingError("invalid_candidate", "candidate must contain only the approved commitment fields")
        limits = {
            "kind": _MAX_SHORT_TEXT,
            "title": _MAX_SHORT_TEXT,
            "summary": _MAX_LONG_TEXT,
            "owner": _MAX_SHORT_TEXT,
            "due_date": _MAX_SHORT_TEXT,
            "project_scope": _MAX_SHORT_TEXT,
            "evidence_locator": _MAX_EVIDENCE_LOCATOR,
        }
        for field, limit in limits.items():
            if field == "due_date" and candidate[field] is None:
                continue
            _validate_text(candidate[field], limit, "invalid_candidate")
        if candidate["due_date"] is not None:
            _validate_date(candidate["due_date"], "invalid_candidate")
        return {field: candidate[field] for field in sorted(_CANDIDATE_FIELDS)}

    @staticmethod
    def _validate_destination(destination: object) -> dict:
        if not isinstance(destination, dict) or set(destination) != _DESTINATION_FIELDS:
            raise OperatingError("invalid_destination", "destination must contain only approved fields")
        destination_properties = _PROMOTION_INPUT_SCHEMA["properties"]["destination"]["properties"]
        if (
            destination.get("system") not in destination_properties["system"]["enum"]
            or destination.get("operation") not in destination_properties["operation"]["enum"]
        ):
            raise OperatingError("invalid_destination", "destination system or operation is unsupported")
        for field in ("system", "operation", "target"):
            _validate_text(destination[field], _MAX_SHORT_TEXT, "invalid_destination")
        _validate_text(destination["consequence"], _MAX_LONG_TEXT, "invalid_destination")
        payload = destination.get("payload")
        if not isinstance(payload, dict) or set(payload) != _DESTINATION_PAYLOAD_FIELDS:
            raise OperatingError("invalid_destination", "destination payload must contain only approved fields")
        for field in _DESTINATION_PAYLOAD_FIELDS:
            if field in {"assignee", "due_date"} and payload[field] is None:
                continue
            limit = _MAX_ARTIFACT if field == "artifact" else _MAX_LONG_TEXT if field == "description" else _MAX_SHORT_TEXT
            _validate_text(payload[field], limit, "invalid_destination")
        if payload["due_date"] is not None:
            _validate_date(payload["due_date"], "invalid_destination")
        if payload["description_label"].casefold() == _CHECKED_OUT_LABEL.casefold():
            raise OperatingError(
                "invalid_destination",
                "Checked out is a workflow label, not a descriptive issue label",
            )
        if payload["artifact"] not in payload["description"]:
            raise OperatingError("invalid_destination", "Linear description must include the artifact path")
        return {field: deepcopy(destination[field]) for field in sorted(_DESTINATION_FIELDS)}

    @staticmethod
    def _validate_stored_destination_for_apply(destination: object) -> dict:
        if not isinstance(destination, dict):
            raise OperatingError("invalid_destination", "stored destination is unreadable")
        payload = destination.get("payload")
        legacy_without_description = (
            isinstance(payload, dict)
            and set(payload) == _DESTINATION_PAYLOAD_FIELDS - {"description"}
        )
        if not legacy_without_description:
            return OperatingStore._validate_destination(destination)
        validating = deepcopy(destination)
        validating["payload"]["description"] = validating["payload"]["artifact"]
        OperatingStore._validate_destination(validating)
        return deepcopy(destination)

    @staticmethod
    def _validate_revision_and_preview(base_revision: object, preview_id: object) -> None:
        OperatingStore._validate_revision(base_revision)
        _validate_text(preview_id, 64, "invalid_preview")

    @staticmethod
    def _validate_revision(base_revision: object) -> None:
        if not isinstance(base_revision, int) or isinstance(base_revision, bool) or base_revision < 0:
            raise OperatingError("invalid_revision", "base_revision must be a non-negative integer")

    @staticmethod
    def _validate_workspace_sources(sources: object) -> list[dict]:
        if (
            not isinstance(sources, list)
            or not sources
            or len(sources) > _MAX_WORKSPACE_SOURCES
        ):
            raise OperatingError("invalid_workspace_sources", "workspace sources are missing or exceed their limit")
        clean = []
        identities = set()
        for source in sources:
            if not isinstance(source, dict) or set(source) != _WORKSPACE_SOURCE_FIELDS:
                raise OperatingError(
                    "invalid_workspace_sources", "workspace sources must contain only reference fields"
                )
            system = source.get("system")
            if system not in _WORKSPACE_SOURCE_SCHEMA["properties"]["system"]["enum"]:
                raise OperatingError("invalid_workspace_sources", "workspace source system is unsupported")
            locator = source.get("locator")
            version = source.get("version")
            _validate_text(locator, _MAX_LOCATOR, "invalid_workspace_sources")
            _validate_text(version, _MAX_SHORT_TEXT, "invalid_workspace_sources")
            OperatingStore._validate_workspace_source_url(system, locator)
            record = {
                "system": system,
                "locator": locator,
                "version": version,
                "observed_at": _validate_timestamp(
                    source.get("observed_at"), "invalid_workspace_sources"
                ),
            }
            identity = (system, locator, version)
            if identity in identities:
                raise OperatingError("invalid_workspace_sources", "workspace sources must be unique")
            identities.add(identity)
            clean.append(record)
        return sorted(clean, key=lambda record: (record["system"], record["locator"], record["version"]))

    @staticmethod
    def _validate_workspace_source_url(system: str, locator: str) -> None:
        parsed = urlsplit(locator)
        valid = (
            system == "jira"
            and parsed.scheme == "https"
            and parsed.netloc.endswith(".atlassian.net")
        ) or (
            system == "google_drive"
            and parsed.scheme == "https"
            and parsed.netloc == "docs.google.com"
        )
        if not valid:
            raise OperatingError(
                "invalid_workspace_sources", "workspace source URL does not match its source system"
            )

    @staticmethod
    def _validate_workspace_destination_snapshot(snapshot: object) -> dict:
        if not isinstance(snapshot, dict) or set(snapshot) != _WORKSPACE_SNAPSHOT_FIELDS:
            raise OperatingError(
                "invalid_workspace_snapshot", "workspace destination snapshot is incomplete"
            )
        observed_at = _validate_timestamp(snapshot.get("observed_at"), "invalid_workspace_snapshot")
        team = OperatingStore._validate_string_record(
            snapshot.get("team"), _TEAM_FIELDS, "invalid_workspace_snapshot"
        )
        labels = OperatingStore._validate_label_inventory(
            snapshot.get("labels"), "invalid_workspace_snapshot"
        )
        project_records = snapshot.get("projects")
        issue_records = snapshot.get("issues")
        if not isinstance(project_records, list) or len(project_records) > _MAX_DESTINATION_PROJECTS:
            raise OperatingError("invalid_workspace_snapshot", "Linear project inventory is invalid")
        if not isinstance(issue_records, list) or len(issue_records) > _MAX_DESTINATION_ISSUES:
            raise OperatingError("invalid_workspace_snapshot", "Linear issue inventory is invalid")
        projects = []
        for project in project_records:
            clean_project = OperatingStore._validate_string_record(
                project, _WORKSPACE_DESTINATION_PROJECT_FIELDS, "invalid_workspace_snapshot"
            )
            OperatingStore._validate_linear_url(clean_project["url"], "invalid_workspace_snapshot")
            if clean_project["team_id"] != team["id"]:
                raise OperatingError(
                    "invalid_workspace_snapshot", "Linear project inventory crosses team boundaries"
                )
            projects.append(clean_project)
        issues = []
        for issue in issue_records:
            if not isinstance(issue, dict) or set(issue) != _WORKSPACE_DESTINATION_ISSUE_FIELDS:
                raise OperatingError("invalid_workspace_snapshot", "Linear issue inventory is incomplete")
            clean_issue = {}
            for field in sorted(_WORKSPACE_DESTINATION_ISSUE_FIELDS):
                value = issue[field]
                if field in {"project_id", "source_key"} and value is None:
                    clean_issue[field] = None
                else:
                    _validate_text(value, _MAX_LOCATOR, "invalid_workspace_snapshot")
                    clean_issue[field] = value
            OperatingStore._validate_linear_url(clean_issue["url"], "invalid_workspace_snapshot")
            if clean_issue["team_id"] != team["id"]:
                raise OperatingError(
                    "invalid_workspace_snapshot", "Linear issue inventory crosses team boundaries"
                )
            issues.append(clean_issue)
        return {
            "observed_at": observed_at,
            "team": team,
            "labels": labels,
            "projects": sorted(projects, key=lambda record: record["id"]),
            "issues": sorted(issues, key=lambda record: record["id"]),
        }

    @staticmethod
    def _validate_workspace_proposal(proposal: object, sources: list[dict]) -> dict:
        if not isinstance(proposal, dict) or set(proposal) != _WORKSPACE_PROPOSAL_FIELDS:
            raise OperatingError("invalid_workspace_proposal", "workspace proposal is incomplete")
        for field in ("title", "summary", "consequence"):
            _validate_text(
                proposal.get(field),
                _MAX_SHORT_TEXT if field == "title" else _MAX_LONG_TEXT,
                "invalid_workspace_proposal",
            )
        operating_principles = OperatingStore._validate_workspace_text_list(
            proposal.get("operating_principles"), 10
        )
        exclusions = OperatingStore._validate_workspace_text_list(proposal.get("exclusions"), 20)
        projects = proposal.get("projects")
        if (
            not isinstance(projects, list)
            or not projects
            or len(projects) > _MAX_WORKSPACE_PROJECTS
        ):
            raise OperatingError("invalid_workspace_proposal", "workspace project proposal is invalid")
        clean_projects = []
        project_names = set()
        source_keys = set()
        total_issues = 0
        for project in projects:
            if not isinstance(project, dict) or set(project) != _WORKSPACE_PROJECT_FIELDS:
                raise OperatingError("invalid_workspace_proposal", "workspace project proposal is incomplete")
            action = project.get("action")
            if action not in _WORKSPACE_PROJECT_SCHEMA["properties"]["action"]["enum"]:
                raise OperatingError("invalid_workspace_proposal", "workspace project action is unsupported")
            for field in ("name", "summary", "description"):
                _validate_text(
                    project.get(field),
                    _MAX_SHORT_TEXT if field == "name" else _MAX_LONG_TEXT,
                    "invalid_workspace_proposal",
                )
            existing_project_id = project.get("existing_project_id")
            if existing_project_id is not None:
                _validate_text(existing_project_id, _MAX_SHORT_TEXT, "invalid_workspace_proposal")
            issues = project.get("issues")
            if not isinstance(issues, list) or not issues or len(issues) > _MAX_WORKSPACE_ISSUES:
                raise OperatingError("invalid_workspace_proposal", "workspace issue proposal is invalid")
            clean_issues = []
            issue_titles = set()
            for issue in issues:
                clean_issue = OperatingStore._validate_workspace_issue(issue, sources)
                source_key = clean_issue["source_key"]
                if source_key in source_keys:
                    raise OperatingError(
                        "invalid_workspace_proposal", "workspace source issue keys must be unique"
                    )
                source_keys.add(source_key)
                normalized_title = clean_issue["title"].casefold()
                if normalized_title in issue_titles:
                    raise OperatingError(
                        "invalid_workspace_proposal",
                        "workspace issue titles must be unique within a project",
                    )
                issue_titles.add(normalized_title)
                clean_issues.append(clean_issue)
            normalized_name = project["name"].casefold()
            if normalized_name in project_names:
                raise OperatingError("invalid_workspace_proposal", "workspace project names must be unique")
            project_names.add(normalized_name)
            total_issues += len(clean_issues)
            clean_projects.append(
                {
                    "name": project["name"],
                    "summary": project["summary"],
                    "description": project["description"],
                    "action": action,
                    "existing_project_id": existing_project_id,
                    "issues": clean_issues,
                }
            )
        if total_issues > _MAX_WORKSPACE_ISSUES:
            raise OperatingError("invalid_workspace_proposal", "workspace issue proposal exceeds its limit")
        return {
            "title": proposal["title"],
            "summary": proposal["summary"],
            "consequence": proposal["consequence"],
            "operating_principles": operating_principles,
            "exclusions": exclusions,
            "projects": clean_projects,
        }

    @staticmethod
    def _validate_workspace_text_list(value: object, limit: int) -> list[str]:
        if not isinstance(value, list) or len(value) > limit:
            raise OperatingError("invalid_workspace_proposal", "workspace context list is invalid")
        for entry in value:
            _validate_text(entry, _MAX_LONG_TEXT, "invalid_workspace_proposal")
        return list(value)

    @staticmethod
    def _validate_workspace_issue(issue: object, sources: list[dict]) -> dict:
        if not isinstance(issue, dict) or set(issue) != _WORKSPACE_ISSUE_FIELDS:
            raise OperatingError("invalid_workspace_proposal", "workspace issue proposal is incomplete")
        action = issue.get("action")
        if action not in _WORKSPACE_ISSUE_SCHEMA["properties"]["action"]["enum"]:
            raise OperatingError("invalid_workspace_proposal", "workspace issue action is unsupported")
        for field in (
            "source_key",
            "source_url",
            "title",
            "description",
            "description_label",
            "source_status",
            "target_status",
        ):
            _validate_text(
                issue.get(field),
                _MAX_LONG_TEXT if field == "description" else _MAX_LOCATOR if field == "source_url" else _MAX_SHORT_TEXT,
                "invalid_workspace_proposal",
            )
        if not OperatingStore._workspace_issue_source_is_declared(issue, sources):
            raise OperatingError("invalid_workspace_proposal", "workspace issue source URL is invalid")
        if issue["description_label"].casefold() == _CHECKED_OUT_LABEL.casefold():
            raise OperatingError(
                "invalid_workspace_proposal",
                "Checked out is a workflow label, not a descriptive issue label",
            )
        priority = issue.get("priority")
        if not isinstance(priority, int) or isinstance(priority, bool) or priority not in range(5):
            raise OperatingError("invalid_workspace_proposal", "workspace issue priority is invalid")
        for nullable_field, field_limit in (
            ("assignee", _MAX_SHORT_TEXT),
            ("due_date", _MAX_SHORT_TEXT),
            ("decision_note", _MAX_LONG_TEXT),
        ):
            value = issue.get(nullable_field)
            if value is not None:
                _validate_text(value, field_limit, "invalid_workspace_proposal")
        if issue["due_date"] is not None:
            _validate_date(issue["due_date"], "invalid_workspace_proposal")
        return {field: deepcopy(issue[field]) for field in sorted(_WORKSPACE_ISSUE_FIELDS)}

    @staticmethod
    def _workspace_issue_source_is_declared(issue: dict, sources: list[dict]) -> bool:
        parsed_issue = urlsplit(issue["source_url"])
        if parsed_issue.scheme != "https":
            return False
        issue_path = parsed_issue.path.rstrip("/")
        for source in sources:
            parsed_source = urlsplit(source["locator"])
            if source["system"] == "jira":
                if (
                    parsed_issue.hostname == parsed_source.hostname
                    and parsed_issue.path.endswith(f"/browse/{issue['source_key']}")
                ):
                    return True
            elif source["system"] == "google_drive":
                if (
                    parsed_issue.hostname == "docs.google.com"
                    and issue_path == parsed_source.path.rstrip("/")
                ):
                    return True
        return False

    @staticmethod
    def _validate_workspace_proposal_against_snapshot(proposal: dict, snapshot: dict) -> None:
        available_labels = {label["name"].casefold() for label in snapshot["labels"]}
        projects_by_name: dict[str, list[dict]] = {}
        projects_by_id = {project["id"]: project for project in snapshot["projects"]}
        for project in snapshot["projects"]:
            projects_by_name.setdefault(project["name"].casefold(), []).append(project)
        for proposed_project in proposal["projects"]:
            matches = projects_by_name.get(proposed_project["name"].casefold(), [])
            existing_project_id = proposed_project["existing_project_id"]
            if proposed_project["action"] == "create":
                if existing_project_id is not None or matches:
                    raise OperatingError(
                        "destination_changed", "proposed Linear project already exists or is ambiguously bound"
                    )
                target_project_id = None
            else:
                if existing_project_id is None:
                    raise OperatingError(
                        "destination_changed", "reused Linear project must bind an exact project ID"
                    )
                bound = projects_by_id.get(existing_project_id)
                if (
                    bound is None
                    or bound["team_id"] != snapshot["team"]["id"]
                    or bound["name"].casefold() != proposed_project["name"].casefold()
                    or len(matches) != 1
                ):
                    raise OperatingError(
                        "destination_changed", "reused Linear project no longer matches the destination snapshot"
                    )
                target_project_id = bound["id"]
            for issue in proposed_project["issues"]:
                if issue["description_label"].casefold() not in available_labels:
                    raise OperatingError(
                        "destination_changed",
                        "proposed descriptive label is missing from the Linear team",
                    )
                source_matches = [
                    existing
                    for existing in snapshot["issues"]
                    if existing["source_key"] == issue["source_key"]
                ]
                title_matches = [
                    existing
                    for existing in snapshot["issues"]
                    if existing["title"].casefold() == issue["title"].casefold()
                    and (target_project_id is None or existing["project_id"] == target_project_id)
                ]
                matches_issue = [
                    *source_matches,
                    *[entry for entry in title_matches if entry not in source_matches],
                ]
                if issue["action"] == "create" and matches_issue:
                    raise OperatingError(
                        "destination_changed", "proposed Linear issue already exists or matches its source"
                    )

    @staticmethod
    def _validate_workspace_approval_snapshot(
        original_snapshot: dict, fresh_snapshot: dict, proposal: dict
    ) -> None:
        if fresh_snapshot["team"] != original_snapshot["team"]:
            raise OperatingError(
                "destination_changed", "Linear team no longer matches the approved workspace preview"
            )
        if datetime.fromisoformat(fresh_snapshot["observed_at"]) < datetime.fromisoformat(
            original_snapshot["observed_at"]
        ):
            raise OperatingError(
                "destination_changed", "Linear workspace snapshot is older than the approved preview"
            )
        OperatingStore._validate_workspace_proposal_against_snapshot(proposal, fresh_snapshot)

    @staticmethod
    def _validate_workspace_import_read_back(read_back: object) -> dict:
        fields = frozenset({"observed_at", "projects", "issues", "error"})
        if not isinstance(read_back, dict) or set(read_back) != fields:
            raise OperatingError(
                "invalid_workspace_read_back", "workspace read-back is incomplete"
            )
        observed_at = _validate_timestamp(
            read_back.get("observed_at"), "invalid_workspace_read_back"
        )
        projects_value = read_back.get("projects")
        issues_value = read_back.get("issues")
        if not isinstance(projects_value, list) or len(projects_value) > _MAX_WORKSPACE_PROJECTS:
            raise OperatingError(
                "invalid_workspace_read_back", "Linear project read-back exceeds its limit"
            )
        if not isinstance(issues_value, list) or len(issues_value) > _MAX_WORKSPACE_ISSUES:
            raise OperatingError(
                "invalid_workspace_read_back", "Linear issue read-back exceeds its limit"
            )
        projects = []
        for project in projects_value:
            clean_project = OperatingStore._validate_string_record(
                project,
                frozenset(_WORKSPACE_PROJECT_READ_BACK_SCHEMA["properties"]),
                "invalid_workspace_read_back",
            )
            OperatingStore._validate_linear_url(
                clean_project["url"], "invalid_workspace_read_back"
            )
            projects.append(clean_project)
        issues = []
        issue_fields = frozenset(_WORKSPACE_ISSUE_READ_BACK_SCHEMA["properties"])
        for issue in issues_value:
            if not isinstance(issue, dict) or set(issue) != issue_fields:
                raise OperatingError(
                    "invalid_workspace_read_back", "Linear issue read-back is incomplete"
                )
            clean_issue = {}
            for field in sorted(issue_fields):
                value = issue[field]
                if field == "labels":
                    clean_issue[field] = OperatingStore._validate_label_names(
                        value, "invalid_workspace_read_back"
                    )
                elif field in {"assignee", "due_date"} and value is None:
                    clean_issue[field] = None
                elif field == "priority":
                    if not isinstance(value, int) or isinstance(value, bool) or value not in range(5):
                        raise OperatingError(
                            "invalid_workspace_read_back", "Linear issue priority is invalid"
                        )
                    clean_issue[field] = value
                else:
                    _validate_text(
                        value,
                        (
                            _MAX_NATIVE_DESCRIPTION
                            if field == "description"
                            else _MAX_LOCATOR
                        ),
                        "invalid_workspace_read_back",
                    )
                    clean_issue[field] = value
            if clean_issue["due_date"] is not None:
                _validate_date(clean_issue["due_date"], "invalid_workspace_read_back")
            OperatingStore._validate_linear_url(
                clean_issue["url"], "invalid_workspace_read_back"
            )
            issues.append(clean_issue)
        error = read_back.get("error")
        if error is not None:
            _validate_text(error, _MAX_LONG_TEXT, "invalid_workspace_read_back")
        return {
            "observed_at": observed_at,
            "projects": sorted(projects, key=lambda record: record["id"]),
            "issues": sorted(issues, key=lambda record: record["id"]),
            "error": error,
        }

    @staticmethod
    def _evaluate_workspace_import_read_back(
        read_back: dict,
        proposal: dict,
        snapshot: dict,
        previous_read_backs: list[dict] | None = None,
    ) -> dict:
        mismatches = []
        if datetime.fromisoformat(read_back["observed_at"]) < datetime.fromisoformat(
            snapshot["observed_at"]
        ):
            mismatches.append("read_back.stale")
        if previous_read_backs:
            observed_at = datetime.fromisoformat(read_back["observed_at"])
            previous_observed_at = max(
                datetime.fromisoformat(previous_read_back["observed_at"])
                for previous_read_back in previous_read_backs
            )
            if observed_at < previous_observed_at:
                mismatches.append("read_back.out_of_order")
            elif observed_at == previous_observed_at:
                high_water_read_backs = [
                    previous_read_back
                    for previous_read_back in previous_read_backs
                    if datetime.fromisoformat(previous_read_back["observed_at"])
                    == previous_observed_at
                ]
                evidence_at_high_water_mark = [
                    {
                        field: previous_read_back[field]
                        for field in ("observed_at", "projects", "issues", "error")
                    }
                    for previous_read_back in high_water_read_backs
                ]
                high_water_is_conflicted = any(
                    "read_back.conflicting_time"
                    in previous_read_back.get("mismatches", [])
                    for previous_read_back in high_water_read_backs
                )
                if high_water_is_conflicted or any(
                    read_back != previous_evidence
                    for previous_evidence in evidence_at_high_water_mark
                ):
                    mismatches.append("read_back.conflicting_time")
        if read_back["error"] is not None:
            mismatches.append("connector_error")
        else:
            project_ids = [project["id"] for project in read_back["projects"]]
            project_urls = [project["url"] for project in read_back["projects"]]
            issue_ids = [issue["id"] for issue in read_back["issues"]]
            issue_urls = [issue["url"] for issue in read_back["issues"]]
            if len(set(project_ids)) != len(project_ids):
                mismatches.append("projects.duplicate_id")
            if len(set(project_urls)) != len(project_urls):
                mismatches.append("projects.duplicate_url")
            if len(set(issue_ids)) != len(issue_ids):
                mismatches.append("issues.duplicate_id")
            if len(set(issue_urls)) != len(issue_urls):
                mismatches.append("issues.duplicate_url")
            expected_projects = {
                project["name"].casefold(): project for project in proposal["projects"]
            }
            observed_projects: dict[str, list[dict]] = {}
            for project in read_back["projects"]:
                observed_projects.setdefault(project["name"].casefold(), []).append(project)
            resolved_projects = {}
            for normalized_name, expected_project in expected_projects.items():
                matches = observed_projects.get(normalized_name, [])
                label = f"project:{expected_project['name']}"
                if not matches:
                    mismatches.append(f"{label}.missing")
                    continue
                if len(matches) != 1:
                    mismatches.append(f"{label}.ambiguous")
                    continue
                observed_project = matches[0]
                resolved_projects[normalized_name] = observed_project
                if (
                    expected_project["action"] == "reuse"
                    and observed_project["id"] != expected_project["existing_project_id"]
                ):
                    mismatches.append(f"{label}.bound_id")
                if observed_project["team_id"] != snapshot["team"]["id"]:
                    mismatches.append(f"{label}.team")
            if any(name not in expected_projects for name in observed_projects):
                mismatches.append("projects.unexpected")

            expected_issue_count = 0
            matched_issue_ids = set()
            for expected_project in proposal["projects"]:
                observed_project = resolved_projects.get(expected_project["name"].casefold())
                for expected_issue in expected_project["issues"]:
                    expected_issue_count += 1
                    label = f"issue:{expected_issue['title']}"
                    if observed_project is None:
                        mismatches.append(f"{label}.project")
                        continue
                    matches = [
                        issue
                        for issue in read_back["issues"]
                        if issue["title"].casefold() == expected_issue["title"].casefold()
                        and issue["project_id"] == observed_project["id"]
                    ]
                    if not matches:
                        mismatches.append(f"{label}.missing")
                        continue
                    if len(matches) != 1:
                        mismatches.append(f"{label}.ambiguous")
                        continue
                    observed_issue = matches[0]
                    matched_issue_ids.add(observed_issue["id"])
                    if observed_issue["team_id"] != snapshot["team"]["id"]:
                        mismatches.append(f"{label}.team")
                    if not _linear_markdown_equivalent(
                        expected_issue["description"],
                        observed_issue["description"],
                        linear_issue_target=observed_issue,
                    ):
                        mismatches.append(f"{label}.description")
                    if observed_issue["status"].casefold() != expected_issue[
                        "target_status"
                    ].casefold():
                        mismatches.append(f"{label}.status")
                    if observed_issue["priority"] != expected_issue["priority"]:
                        mismatches.append(f"{label}.priority")
                    expected_assignee = expected_issue["assignee"]
                    observed_assignee = observed_issue["assignee"]
                    if (
                        expected_assignee is None
                        and observed_assignee is not None
                    ) or (
                        expected_assignee is not None
                        and (
                            observed_assignee is None
                            or observed_assignee.casefold() != expected_assignee.casefold()
                        )
                    ):
                        mismatches.append(f"{label}.assignee")
                    if observed_issue["due_date"] != expected_issue["due_date"]:
                        mismatches.append(f"{label}.due_date")
                    if [name.casefold() for name in observed_issue["labels"]] != [
                        expected_issue["description_label"].casefold()
                    ]:
                        mismatches.append(f"{label}.labels")
            if len(read_back["issues"]) != expected_issue_count or len(matched_issue_ids) != len(
                read_back["issues"]
            ):
                mismatches.append("issues.unexpected")
        return {
            **deepcopy(read_back),
            "outcome": "applied" if not mismatches else "unknown",
            "mismatches": mismatches,
        }

    @staticmethod
    def _retain_workspace_import_read_backs(read_backs: list[dict]) -> list[dict]:
        if len(read_backs) <= _MAX_READ_BACKS:
            return read_backs
        high_water_observed_at = max(
            datetime.fromisoformat(read_back["observed_at"])
            for read_back in read_backs
        )
        high_water_indexes = [
            index
            for index, read_back in enumerate(read_backs)
            if datetime.fromisoformat(read_back["observed_at"])
            == high_water_observed_at
        ]
        conflicted_indexes = [
            index
            for index in high_water_indexes
            if "read_back.conflicting_time"
            in read_backs[index].get("mismatches", [])
        ]
        retained_high_water_index = (
            conflicted_indexes[-1] if conflicted_indexes else high_water_indexes[-1]
        )
        retained_indexes = list(
            range(len(read_backs) - _MAX_READ_BACKS, len(read_backs))
        )
        if retained_high_water_index not in retained_indexes:
            retained_indexes[0] = retained_high_water_index
            retained_indexes.sort()
        return [read_backs[index] for index in retained_indexes]

    @staticmethod
    def _validate_native_source_versions(source_versions: object) -> list[dict]:
        fields = frozenset(_NATIVE_SOURCE_VERSION_SCHEMA["properties"])
        systems = set(_NATIVE_SOURCE_VERSION_SCHEMA["properties"]["system"]["enum"])
        if (
            not isinstance(source_versions, list)
            or not source_versions
            or len(source_versions) > _MAX_NATIVE_SOURCES
        ):
            raise OperatingError(
                "invalid_native_sources",
                "native reconciliation source versions are missing or exceed their limit",
            )
        clean = []
        identities = set()
        for source in source_versions:
            if not isinstance(source, dict) or set(source) != fields:
                raise OperatingError(
                    "invalid_native_sources",
                    "native reconciliation sources must contain only version references",
                )
            if source.get("system") not in systems:
                raise OperatingError(
                    "invalid_native_sources", "native reconciliation source system is unsupported"
                )
            for field, limit in (
                ("system", _MAX_SHORT_TEXT),
                ("locator", _MAX_LOCATOR),
                ("version", _MAX_SHORT_TEXT),
            ):
                _validate_text(source[field], limit, "invalid_native_sources")
            if source["system"] == "direct_file" and not Path(source["locator"]).is_file():
                raise OperatingError(
                    "invalid_native_sources",
                    "direct-file reconciliation sources must identify exact regular files",
                )
            identity = (source["system"], source["locator"])
            if identity in identities:
                raise OperatingError(
                    "invalid_native_sources", "native reconciliation source identities must be unique"
                )
            identities.add(identity)
            clean.append(
                {
                    "system": source["system"],
                    "locator": source["locator"],
                    "version": source["version"],
                    "observed_at": _validate_timestamp(
                        source["observed_at"], "invalid_native_sources"
                    ),
                }
            )
        return clean

    @staticmethod
    def _validate_native_coverage(coverage: object) -> list[dict]:
        fields = frozenset(_NATIVE_COVERAGE_SCHEMA["properties"])
        status_values = set(_NATIVE_COVERAGE_SCHEMA["properties"]["status"]["enum"])
        connector_values = set(
            _NATIVE_COVERAGE_SCHEMA["properties"]["connector_state"]["enum"]
        )
        permission_values = set(
            _NATIVE_COVERAGE_SCHEMA["properties"]["permission_state"]["enum"]
        )
        authority_values = set(
            _NATIVE_COVERAGE_SCHEMA["properties"]["authority_state"]["enum"]
        )
        if (
            not isinstance(coverage, list)
            or not coverage
            or len(coverage) > _MAX_NATIVE_COVERAGE
        ):
            raise OperatingError(
                "invalid_native_coverage",
                "native reconciliation coverage is missing or exceeds its limit",
            )
        clean = []
        sources = set()
        for receipt in coverage:
            if not isinstance(receipt, dict) or set(receipt) != fields:
                raise OperatingError(
                    "invalid_native_coverage",
                    "coverage receipts must contain only the approved evidence fields",
                )
            source = receipt.get("source")
            status = receipt.get("status")
            connector_state = receipt.get("connector_state")
            permission_state = receipt.get("permission_state")
            authority_state = receipt.get("authority_state")
            if (
                status not in status_values
                or connector_state not in connector_values
                or permission_state not in permission_values
                or authority_state not in authority_values
            ):
                raise OperatingError(
                    "invalid_native_coverage", "coverage state is unsupported"
                )
            _validate_text(source, _MAX_SHORT_TEXT, "invalid_native_coverage")
            _validate_text(
                receipt.get("query_boundary"), _MAX_LONG_TEXT, "invalid_native_coverage"
            )
            if source in sources:
                raise OperatingError(
                    "invalid_native_coverage", "coverage sources must be unique"
                )
            sources.add(source)
            found_count = receipt.get("found_count")
            read_count = receipt.get("read_count")
            if (
                not isinstance(found_count, int)
                or isinstance(found_count, bool)
                or found_count < 0
                or not isinstance(read_count, int)
                or isinstance(read_count, bool)
                or read_count < 0
                or read_count > found_count
            ):
                raise OperatingError(
                    "invalid_native_coverage", "coverage counts are inconsistent"
                )
            for field in ("substitution", "error"):
                if receipt[field] is not None:
                    _validate_text(
                        receipt[field], _MAX_LONG_TEXT, "invalid_native_coverage"
                    )
            if status == "complete" and (
                read_count != found_count
                or connector_state != "available"
                or permission_state != "sufficient"
                or authority_state != "authorized"
                or receipt["error"] is not None
            ):
                raise OperatingError(
                    "invalid_native_coverage",
                    "complete coverage requires complete reads and sufficient access",
                )
            if status == "not_requested" and (
                found_count != 0
                or read_count != 0
                or connector_state != "not_requested"
                or permission_state != "not_requested"
                or authority_state != "not_requested"
            ):
                raise OperatingError(
                    "invalid_native_coverage",
                    "not-requested coverage cannot claim access or read counts",
                )
            if status == "unavailable" and receipt["error"] is None:
                raise OperatingError(
                    "invalid_native_coverage", "unavailable coverage requires a concise error"
                )
            clean.append({field: deepcopy(receipt[field]) for field in fields})
        return clean

    @staticmethod
    def _validate_native_proposal(proposal: object) -> dict:
        fields = frozenset(_NATIVE_PROPOSAL_SCHEMA["properties"])
        if not isinstance(proposal, dict) or set(proposal) != fields:
            raise OperatingError(
                "invalid_native_proposal",
                "native reconciliation proposal must contain only approved fields",
            )
        for field in fields:
            _validate_text(
                proposal[field],
                _MAX_SHORT_TEXT if field == "title" else _MAX_LONG_TEXT,
                "invalid_native_proposal",
            )
        return {field: proposal[field] for field in sorted(fields)}

    @classmethod
    def _validate_native_operations(cls, operations: object) -> list[dict]:
        fields = frozenset(_NATIVE_OPERATION_SCHEMA["properties"])
        providers = set(_NATIVE_OPERATION_SCHEMA["properties"]["provider"]["enum"])
        actions = set(_NATIVE_OPERATION_SCHEMA["properties"]["action"]["enum"])
        allowed_pairs = {
            ("linear", "update_project_brief"),
            ("linear", "update_issue"),
            ("linear", "mark_issue_duplicate"),
            ("github", "add_project_item"),
            ("github", "link_pull_request_issue"),
            ("github", "set_project_item_status"),
        }
        if (
            not isinstance(operations, list)
            or not operations
            or len(operations) > _MAX_NATIVE_OPERATIONS
        ):
            raise OperatingError(
                "invalid_native_operation", "operation manifest is missing or exceeds its limit"
            )
        clean = []
        seen_ids = set()
        operations_by_id = {}
        final_status_seen = False
        for operation in operations:
            if not isinstance(operation, dict) or set(operation) != fields:
                raise OperatingError(
                    "invalid_native_operation",
                    "operations must contain only approved manifest fields",
                )
            operation_id = operation.get("id")
            provider = operation.get("provider")
            action = operation.get("action")
            risk = operation.get("risk")
            _validate_text(operation_id, _MAX_KEY, "invalid_native_operation")
            _validate_text(operation.get("consequence"), _MAX_LONG_TEXT, "invalid_native_operation")
            if operation_id in seen_ids:
                raise OperatingError(
                    "invalid_native_operation", "operation IDs must be unique"
                )
            if (
                provider not in providers
                or action not in actions
                or (provider, action) not in allowed_pairs
                or risk not in {"routine", "high"}
            ):
                raise OperatingError(
                    "invalid_native_operation", "provider/action/risk combination is unsupported"
                )
            target = cls._validate_native_target(operation.get("target"), provider)
            depends_on = operation.get("depends_on")
            if (
                not isinstance(depends_on, list)
                or len(depends_on) > _MAX_NATIVE_OPERATIONS
                or len(depends_on) != len(set(depends_on))
            ):
                raise OperatingError(
                    "invalid_native_operation", "operation dependencies are invalid"
                )
            for dependency in depends_on:
                _validate_text(dependency, _MAX_KEY, "invalid_native_operation")
                if dependency not in seen_ids:
                    raise OperatingError(
                        "invalid_native_operation",
                        "dependencies must identify earlier operations in the manifest",
                    )
            before, after = cls._validate_native_operation_values(
                provider, action, operation.get("before"), operation.get("after")
            )
            relationship_actions = {"add_project_item", "link_pull_request_issue"}
            if action in relationship_actions and final_status_seen:
                raise OperatingError(
                    "invalid_native_operation",
                    "GitHub relationship operations must precede every final status operation",
                )
            if action == "set_project_item_status":
                ancestor_ids = set(depends_on)
                stack = list(depends_on)
                while stack:
                    dependency = stack.pop()
                    for ancestor in operations_by_id[dependency]["depends_on"]:
                        if ancestor not in ancestor_ids:
                            ancestor_ids.add(ancestor)
                            stack.append(ancestor)
                relationship_ids = {
                    prior_id
                    for prior_id, prior in operations_by_id.items()
                    if prior["action"] in relationship_actions
                }
                if relationship_ids and not relationship_ids <= ancestor_ids:
                    raise OperatingError(
                        "invalid_native_operation",
                        "final GitHub Project status must depend on every relationship operation",
                    )
                final_status_seen = True
            clean_operation = {
                "id": operation_id,
                "provider": provider,
                "action": action,
                "target": target,
                "before": before,
                "after": after,
                "depends_on": list(depends_on),
                "risk": risk,
                "consequence": operation["consequence"],
            }
            clean.append(clean_operation)
            seen_ids.add(operation_id)
            operations_by_id[operation_id] = clean_operation
        return clean

    @staticmethod
    def _validate_native_target(target: object, provider: str) -> dict:
        fields = frozenset(_NATIVE_TARGET_SCHEMA["properties"])
        if not isinstance(target, dict) or set(target) != fields:
            raise OperatingError(
                "invalid_native_operation", "operation target must contain an ID and URL"
            )
        _validate_text(target["id"], _MAX_SHORT_TEXT, "invalid_native_operation")
        _validate_text(target["url"], _MAX_LOCATOR, "invalid_native_operation")
        parsed = urlsplit(target["url"])
        expected_host = "linear.app" if provider == "linear" else "github.com"
        if parsed.scheme != "https" or parsed.netloc.casefold() != expected_host:
            raise OperatingError(
                "invalid_native_operation", "operation target URL does not match its provider"
            )
        return {"id": target["id"], "url": target["url"]}

    @classmethod
    def _validate_native_operation_values(
        cls, provider: str, action: str, before: object, after: object
    ) -> tuple[dict, dict]:
        exact_fields = {
            "update_project_brief": {"summary", "description"},
            "mark_issue_duplicate": {"duplicate_of_id", "status"},
            "add_project_item": {"project_id", "content_id", "present"},
            "link_pull_request_issue": {
                "repository", "pr_number", "issue_number", "linked"
            },
            "set_project_item_status": {
                "project_id", "item_id", "status_option_id", "status_name"
            },
        }
        if action == "update_issue":
            allowed = {
                "title", "description", "priority", "status", "project_id", "assignee", "due_date", "labels"
            }
            if not isinstance(before, dict) or not before or set(before) != set(after or {}):
                raise OperatingError(
                    "invalid_native_operation",
                    "Linear issue updates require the same non-empty before/after fields",
                )
            if not set(before) <= allowed:
                raise OperatingError(
                    "invalid_native_operation", "Linear issue update field is unsupported"
                )
            required = set(before)
        else:
            required = exact_fields[action]
            if not isinstance(before, dict) or not isinstance(after, dict):
                raise OperatingError(
                    "invalid_native_operation", "operation values must be objects"
                )
            if set(before) != required or set(after) != required:
                raise OperatingError(
                    "invalid_native_operation", "operation values do not match the action contract"
                )
        clean_before = cls._validate_native_values(before, required, "invalid_native_operation")
        clean_after = cls._validate_native_values(after, required, "invalid_native_operation")
        if clean_before == clean_after:
            raise OperatingError(
                "invalid_native_operation", "operation must describe a real before/after change"
            )
        if action == "update_issue" and "labels" in clean_before:
            cls._validate_checkout_label_transition(
                clean_before["labels"], clean_after["labels"]
            )
        if action == "update_project_brief" and not _managed_description_preserves_human_text(
            clean_before["description"], clean_after["description"]
        ):
            raise OperatingError(
                "invalid_native_operation",
                "Linear project description must preserve human text outside one Merlin-managed block",
            )
        if action == "mark_issue_duplicate" and (
            clean_before["duplicate_of_id"] == clean_after["duplicate_of_id"]
            or not clean_after["duplicate_of_id"]
        ):
            raise OperatingError(
                "invalid_native_operation", "duplicate operation must bind a new exact issue identity"
            )
        if action in {"add_project_item", "link_pull_request_issue"}:
            boolean_field = "present" if action == "add_project_item" else "linked"
            stable_fields = required - {boolean_field}
            if (
                clean_before[boolean_field] is not False
                or clean_after[boolean_field] is not True
                or any(clean_before[field] != clean_after[field] for field in stable_fields)
            ):
                raise OperatingError(
                    "invalid_native_operation",
                    "relationship operations must change only false to true",
                )
        if action == "set_project_item_status" and any(
            clean_before[field] != clean_after[field] for field in {"project_id", "item_id"}
        ):
            raise OperatingError(
                "invalid_native_operation", "status operation cannot change project item identity"
            )
        return clean_before, clean_after

    @staticmethod
    def _validate_native_values(
        values: object, required_fields: set[str], code: str
    ) -> dict:
        if not isinstance(values, dict) or set(values) != required_fields:
            raise OperatingError(code, "native operation values contain unsupported fields")
        clean = {}
        for field in sorted(required_fields):
            value = values[field]
            if field == "labels":
                clean[field] = OperatingStore._validate_label_names(value, code)
                continue
            if field in {"priority", "pr_number", "issue_number"}:
                minimum = 0 if field == "priority" else 1
                maximum = 4 if field == "priority" else None
                if (
                    not isinstance(value, int)
                    or isinstance(value, bool)
                    or value < minimum
                    or (maximum is not None and value > maximum)
                ):
                    raise OperatingError(code, f"native operation {field} is invalid")
            elif field in {"present", "linked"}:
                if not isinstance(value, bool):
                    raise OperatingError(code, f"native operation {field} must be boolean")
            elif field in {"assignee", "due_date", "project_id", "duplicate_of_id"} and value is None:
                pass
            else:
                _validate_text(
                    value,
                    _MAX_NATIVE_DESCRIPTION if field == "description" else _MAX_SHORT_TEXT,
                    code,
                )
            if field == "due_date" and value is not None:
                _validate_date(value, code)
            clean[field] = deepcopy(value)
        return clean

    @staticmethod
    def _validate_checkout_label_transition(before: list[str], after: list[str]) -> None:
        def split(labels: list[str]) -> tuple[str, bool]:
            checked_out = [
                label for label in labels if label.casefold() == _CHECKED_OUT_LABEL.casefold()
            ]
            descriptive = [
                label for label in labels if label.casefold() != _CHECKED_OUT_LABEL.casefold()
            ]
            if len(descriptive) != 1 or len(checked_out) > 1 or len(labels) not in {1, 2}:
                raise OperatingError(
                    "invalid_native_operation",
                    "issue labels must contain one descriptive label and optional Checked out",
                )
            return descriptive[0].casefold(), bool(checked_out)

        before_description, before_checked_out = split(before)
        after_description, after_checked_out = split(after)
        if (
            before_description != after_description
            or before_checked_out == after_checked_out
        ):
            raise OperatingError(
                "invalid_native_operation",
                "label updates must only add or remove Checked out while preserving the descriptive label",
            )

    @classmethod
    def _validate_native_target_observations(cls, observations: object) -> list[dict]:
        fields = frozenset(_NATIVE_TARGET_OBSERVATION_SCHEMA["properties"])
        if (
            not isinstance(observations, list)
            or not observations
            or len(observations) > _MAX_NATIVE_OPERATIONS
        ):
            raise OperatingError(
                "invalid_target_observations", "target observations are missing or exceed their limit"
            )
        clean = []
        operation_ids = set()
        for observation in observations:
            if not isinstance(observation, dict) or set(observation) != fields:
                raise OperatingError(
                    "invalid_target_observations",
                    "target observations must contain only approved fields",
                )
            operation_id = observation.get("operation_id")
            _validate_text(operation_id, _MAX_KEY, "invalid_target_observations")
            if operation_id in operation_ids:
                raise OperatingError(
                    "invalid_target_observations", "target observations must be unique"
                )
            operation_ids.add(operation_id)
            target = observation.get("target")
            if not isinstance(target, dict) or set(target) != {"id", "url"}:
                raise OperatingError(
                    "invalid_target_observations", "target observation identity is invalid"
                )
            _validate_text(target["id"], _MAX_SHORT_TEXT, "invalid_target_observations")
            _validate_text(target["url"], _MAX_LOCATOR, "invalid_target_observations")
            values = observation.get("values")
            if not isinstance(values, dict):
                raise OperatingError(
                    "invalid_target_observations", "target observation values must be an object"
                )
            clean_values = cls._validate_native_values(
                values, set(values), "invalid_target_observations"
            )
            clean.append(
                {
                    "operation_id": operation_id,
                    "observed_at": _validate_timestamp(
                        observation.get("observed_at"), "invalid_target_observations"
                    ),
                    "target": deepcopy(target),
                    "values": clean_values,
                }
            )
        return clean

    @staticmethod
    def _validate_fresh_native_sources(original: list[dict], fresh: list[dict]) -> None:
        original_by_identity = {
            (source["system"], source["locator"]): source for source in original
        }
        fresh_by_identity = {
            (source["system"], source["locator"]): source for source in fresh
        }
        if set(original_by_identity) != set(fresh_by_identity):
            raise OperatingError("source_changed", "approved source set changed after preview")
        for identity, source in original_by_identity.items():
            reread = fresh_by_identity[identity]
            if reread["version"] != source["version"] or datetime.fromisoformat(
                reread["observed_at"]
            ) <= datetime.fromisoformat(source["observed_at"]):
                raise OperatingError(
                    "source_changed", "approved source version changed or was not freshly reread"
                )

    @staticmethod
    def _validate_native_observations_against_manifest(
        observations: list[dict], manifest: list[dict], source_versions: list[dict]
    ) -> None:
        observed_by_operation = {
            observation["operation_id"]: observation for observation in observations
        }
        if set(observed_by_operation) != {operation["id"] for operation in manifest}:
            raise OperatingError(
                "target_changed", "every approved operation requires one fresh target observation"
            )
        minimum_time = max(
            datetime.fromisoformat(source["observed_at"]) for source in source_versions
        )
        for operation in manifest:
            observation = observed_by_operation[operation["id"]]
            if (
                observation["target"] != operation["target"]
                or observation["values"] != operation["before"]
                or datetime.fromisoformat(observation["observed_at"]) < minimum_time
            ):
                raise OperatingError(
                    "target_changed", "approved target changed or was not freshly reread"
                )

    @classmethod
    def _validate_native_read_back(cls, read_back: object) -> dict:
        fields = frozenset(_NATIVE_READ_BACK_SCHEMA["properties"])
        if not isinstance(read_back, dict) or set(read_back) != fields:
            raise OperatingError(
                "invalid_native_read_back", "operation read-back contains unsupported fields"
            )
        observed_target_id = read_back.get("observed_target_id")
        error = read_back.get("error")
        if observed_target_id is not None:
            _validate_text(
                observed_target_id, _MAX_SHORT_TEXT, "invalid_native_read_back"
            )
        if error is not None:
            _validate_text(error, _MAX_LONG_TEXT, "invalid_native_read_back")
        values = read_back.get("values")
        if not isinstance(values, dict) or not set(values) <= set(_NATIVE_VALUE_PROPERTIES):
            raise OperatingError(
                "invalid_native_read_back", "operation read-back values are unsupported"
            )
        clean_values = cls._validate_native_values(
            values, set(values), "invalid_native_read_back"
        )
        if error is None and not clean_values:
            raise OperatingError(
                "invalid_native_read_back", "successful read-back must include observed values"
            )
        return {
            "observed_at": _validate_timestamp(
                read_back.get("observed_at"), "invalid_native_read_back"
            ),
            "observed_target_id": observed_target_id,
            "values": clean_values,
            "error": error,
        }

    @staticmethod
    def _native_read_back_identity_matches(operation: dict, read_back: dict) -> bool:
        observed_target_id = read_back["observed_target_id"]
        if observed_target_id is None:
            return False
        return (
            operation["action"] == "add_project_item"
            or observed_target_id == operation["target"]["id"]
        )

    @staticmethod
    def _native_field_equivalent(
        operation: dict, field: str, expected_value: object, observed_value: object
    ) -> bool:
        if (
            field != "description"
            or not isinstance(expected_value, str)
            or not isinstance(observed_value, str)
        ):
            return expected_value == observed_value
        if operation["provider"] != "linear":
            return expected_value == observed_value
        if operation["action"] == "update_project_brief":
            return _linear_project_brief_equivalent(
                expected_value, observed_value, operation["target"]
            )
        return _linear_markdown_equivalent(
            expected_value,
            observed_value,
            linear_issue_target=operation["target"],
        )

    @classmethod
    def _native_values_equivalent(
        cls, operation: dict, expected: dict, observed: dict
    ) -> bool:
        return set(observed) == set(expected) and all(
            cls._native_field_equivalent(
                operation, field, expected_value, observed[field]
            )
            for field, expected_value in expected.items()
        )

    @classmethod
    def _evaluate_native_read_back(
        cls, operation: dict, read_back: dict
    ) -> tuple[str, list[str]]:
        mismatches = []
        if read_back["error"] is not None:
            mismatches.append("read_back.error")
        expected_target_id = operation["target"]["id"]
        if read_back["observed_target_id"] is None:
            mismatches.append(f"observed_target_id.missing (expected {expected_target_id})")
        elif not cls._native_read_back_identity_matches(operation, read_back):
            mismatches.append(
                f"observed_target_id.changed (expected {expected_target_id}, "
                f"observed {read_back['observed_target_id']})"
            )
        expected = operation["after"]
        observed = read_back["values"]
        if set(observed) != set(expected):
            mismatches.append("values.fields")
        else:
            for field, expected_value in expected.items():
                observed_value = observed[field]
                if not cls._native_field_equivalent(
                    operation, field, expected_value, observed_value
                ):
                    mismatches.append(f"values.{field}")
        return ("applied" if not mismatches else "unknown", mismatches)

    @staticmethod
    def _native_transitive_dependents(manifest: list[dict], operation_id: str) -> list[str]:
        blocked = {operation_id}
        dependents = []
        for operation in manifest:
            if operation["id"] == operation_id:
                continue
            if any(dependency in blocked for dependency in operation["depends_on"]):
                blocked.add(operation["id"])
                dependents.append(operation["id"])
        return dependents

    @staticmethod
    def _validate_destination_snapshot(destination_snapshot: object) -> dict:
        if not isinstance(destination_snapshot, dict) or set(destination_snapshot) != _DESTINATION_SNAPSHOT_FIELDS:
            raise OperatingError("invalid_destination_snapshot", "destination snapshot must contain only approved fields")
        observed_at = _validate_timestamp(
            destination_snapshot.get("observed_at"), "invalid_destination_snapshot"
        )
        team = OperatingStore._validate_string_record(
            destination_snapshot.get("team"), _TEAM_FIELDS, "invalid_destination_snapshot"
        )
        labels = OperatingStore._validate_label_inventory(
            destination_snapshot.get("labels"), "invalid_destination_snapshot"
        )
        assignee_value = destination_snapshot.get("assignee")
        assignee = (
            None
            if assignee_value is None
            else OperatingStore._validate_string_record(
                assignee_value, _ASSIGNEE_FIELDS, "invalid_destination_snapshot"
            )
        )
        project_matches = OperatingStore._validate_record_list(
            destination_snapshot.get("project_matches"),
            _PROJECT_MATCH_FIELDS,
            "invalid_destination_snapshot",
        )
        issue_matches = OperatingStore._validate_record_list(
            destination_snapshot.get("issue_matches"),
            _ISSUE_MATCH_FIELDS,
            "invalid_destination_snapshot",
        )
        for record in [*project_matches, *issue_matches]:
            OperatingStore._validate_linear_url(record["url"], "invalid_destination_snapshot")
        return {
            "observed_at": observed_at,
            "team": team,
            "labels": labels,
            "assignee": assignee,
            "project_matches": project_matches,
            "issue_matches": issue_matches,
        }

    @staticmethod
    def _validate_read_back(read_back: object) -> dict:
        if not isinstance(read_back, dict) or set(read_back) != _READ_BACK_FIELDS:
            raise OperatingError("invalid_read_back", "read-back must contain only approved fields")
        observed_at = _validate_timestamp(read_back.get("observed_at"), "invalid_read_back")
        project = OperatingStore._validate_project_read_back(read_back.get("project"))
        issue = OperatingStore._validate_issue_read_back(read_back.get("issue"))
        error = read_back.get("error")
        if error is not None:
            _validate_text(error, _MAX_LONG_TEXT, "invalid_read_back")
        return {"observed_at": observed_at, "project": project, "issue": issue, "error": error}

    @staticmethod
    def _validate_project_read_back(project: object) -> dict | None:
        if project is None:
            return None
        clean = OperatingStore._validate_string_record(
            project, _PROJECT_READ_BACK_FIELDS, "invalid_read_back"
        )
        OperatingStore._validate_linear_url(clean["url"], "invalid_read_back")
        return clean

    @staticmethod
    def _validate_issue_read_back(issue: object) -> dict | None:
        if issue is None:
            return None
        if not isinstance(issue, dict) or set(issue) != _ISSUE_READ_BACK_FIELDS:
            raise OperatingError("invalid_read_back", "Linear issue read-back is incomplete")
        clean = {}
        for field in sorted(_ISSUE_READ_BACK_FIELDS):
            value = issue[field]
            if field == "labels":
                clean[field] = OperatingStore._validate_label_names(
                    value, "invalid_read_back"
                )
                continue
            if field in {"assignee_id", "due_date"} and value is None:
                clean[field] = None
                continue
            _validate_text(
                value,
                _MAX_NATIVE_DESCRIPTION if field == "description" else _MAX_LOCATOR,
                "invalid_read_back",
            )
            clean[field] = value
        OperatingStore._validate_linear_url(clean["url"], "invalid_read_back")
        return clean

    @staticmethod
    def _validate_string_record(record: object, fields: frozenset[str], code: str) -> dict:
        if not isinstance(record, dict) or set(record) != fields:
            raise OperatingError(code, "Linear record is incomplete")
        for field in fields:
            _validate_text(record.get(field), _MAX_LOCATOR, code)
        return {field: record[field] for field in sorted(fields)}

    @staticmethod
    def _validate_record_list(records: object, fields: frozenset[str], code: str) -> list[dict]:
        if not isinstance(records, list) or len(records) > 10:
            raise OperatingError(code, "Linear match list is invalid")
        return [OperatingStore._validate_string_record(record, fields, code) for record in records]

    @staticmethod
    def _validate_label_inventory(labels: object, code: str) -> list[dict]:
        if not isinstance(labels, list) or len(labels) > _MAX_DESTINATION_LABELS:
            raise OperatingError(code, "Linear label inventory is invalid")
        clean = [
            OperatingStore._validate_string_record(label, _LABEL_FIELDS, code)
            for label in labels
        ]
        ids = [label["id"] for label in clean]
        names = [label["name"].casefold() for label in clean]
        if len(ids) != len(set(ids)) or len(names) != len(set(names)):
            raise OperatingError(code, "Linear label inventory is ambiguous")
        return sorted(clean, key=lambda label: (label["name"].casefold(), label["id"]))

    @staticmethod
    def _validate_label_names(labels: object, code: str) -> list[str]:
        if not isinstance(labels, list) or len(labels) > _MAX_DESTINATION_LABELS:
            raise OperatingError(code, "Linear issue labels are invalid")
        clean = []
        normalized = set()
        for label in labels:
            _validate_text(label, _MAX_SHORT_TEXT, code)
            folded = label.casefold()
            if folded in normalized:
                raise OperatingError(code, "Linear issue labels must be unique")
            normalized.add(folded)
            clean.append(label)
        return sorted(clean, key=str.casefold)

    @staticmethod
    def _validate_linear_url(url: str, code: str) -> None:
        if not url.startswith("https://linear.app/"):
            raise OperatingError(code, "external ref URLs must point to Linear")

    @staticmethod
    def _validate_snapshot_matches_destination(snapshot: dict, destination: dict) -> None:
        if f"{snapshot['team']['name']} ({snapshot['team']['key']})" != destination["target"]:
            raise OperatingError("destination_changed", "Linear team no longer matches the approved preview")
        expected_assignee = destination["payload"]["assignee"]
        observed_assignee = snapshot["assignee"]["email"] if snapshot["assignee"] else None
        if observed_assignee != expected_assignee:
            raise OperatingError("destination_changed", "Linear assignee no longer matches the approved preview")
        expected_label = destination["payload"]["description_label"].casefold()
        label_matches = [
            label for label in snapshot["labels"] if label["name"].casefold() == expected_label
        ]
        if len(label_matches) != 1:
            raise OperatingError(
                "destination_changed",
                "approved descriptive label is missing or ambiguous in the Linear team",
            )
        project_matches = snapshot["project_matches"]
        issue_matches = snapshot["issue_matches"]
        if issue_matches:
            raise OperatingError("destination_changed", "matching Linear issue now exists; reconcile before creating")
        if destination["operation"] == "create_project_and_issue" and project_matches:
            raise OperatingError("destination_changed", "matching Linear project now exists; reconcile before creating")
        if destination["operation"] == "ensure_project_and_create_issue":
            if len(project_matches) > 1 or (
                project_matches
                and (
                    project_matches[0]["name"] != destination["payload"]["project_name"]
                    or project_matches[0]["team_id"] != snapshot["team"]["id"]
                )
            ):
                raise OperatingError("destination_changed", "Linear project matches are ambiguous")

    @staticmethod
    def _evaluate_read_back(read_back: dict, destination: dict, snapshot: dict) -> dict:
        mismatches = []
        if datetime.fromisoformat(read_back["observed_at"]) < datetime.fromisoformat(snapshot["observed_at"]):
            mismatches.append("read_back.stale")
        if read_back["error"] is not None:
            mismatches.append("connector_error")
        else:
            project = read_back["project"]
            issue = read_back["issue"]
            if project is None:
                mismatches.append("project.missing")
            else:
                bound_project = snapshot["project_matches"][0] if snapshot["project_matches"] else None
                if bound_project is not None and project["id"] != bound_project["id"]:
                    mismatches.append("project.bound_id")
                if project["name"] != destination["payload"]["project_name"]:
                    mismatches.append("project.name")
                if project["team_id"] != snapshot["team"]["id"]:
                    mismatches.append("project.team")
            if issue is None:
                mismatches.append("issue.missing")
            else:
                if issue["title"] != destination["payload"]["issue_title"]:
                    mismatches.append("issue.title")
                expected_description = destination["payload"].get("description")
                if expected_description is not None and not _linear_markdown_equivalent(
                    expected_description,
                    issue["description"],
                    linear_issue_target=issue,
                ):
                    mismatches.append("issue.description")
                elif expected_description is None and destination["payload"]["artifact"] not in issue["description"]:
                    mismatches.append("issue.artifact")
                if project is None or issue["project_id"] != project["id"]:
                    mismatches.append("issue.project")
                if issue["team_id"] != snapshot["team"]["id"]:
                    mismatches.append("issue.team")
                expected_assignee_id = snapshot["assignee"]["id"] if snapshot["assignee"] else None
                if issue["assignee_id"] != expected_assignee_id:
                    mismatches.append("issue.assignee")
                if issue["priority"].lower() != destination["payload"]["priority"].lower():
                    mismatches.append("issue.priority")
                if issue["due_date"] != destination["payload"]["due_date"]:
                    mismatches.append("issue.due_date")
                if [label.casefold() for label in issue["labels"]] != [
                    destination["payload"]["description_label"].casefold()
                ]:
                    mismatches.append("issue.labels")
        return {
            **deepcopy(read_back),
            "outcome": "applied" if not mismatches else "unknown",
            "mismatches": mismatches,
        }

    @staticmethod
    def _source_fingerprint(source: dict) -> str:
        locator = source["locator"]
        if source["kind"] == "codex_thread":
            # The versioned locator binds provenance without persisting private thread contents.
            return sha256(locator.encode("utf-8")).hexdigest()

        digest = sha256()
        try:
            with Path(locator).open("rb") as source_file:
                for chunk in iter(lambda: source_file.read(64 * 1024), b""):
                    digest.update(chunk)
        except OSError as error:
            raise OperatingError("source_unavailable", "source file cannot be read") from error
        return digest.hexdigest()


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise OperatingError("invalid_payload", "operating payload must be JSON data") from error


def _linear_markdown_equivalent(
    expected: str,
    actual: str,
    linear_issue_target: dict | None = None,
) -> bool:
    trusted_workspace = None
    trusted_issue_identity = None
    trusted_issue_uuid = None
    if linear_issue_target is not None:
        target_url = urlsplit(linear_issue_target["url"])
        target_path = target_url.path.strip("/").split("/")
        if target_path and target_path[0]:
            trusted_workspace = target_path[0].casefold()
        if len(target_path) >= 3 and target_path[1] == "issue":
            target_id = linear_issue_target["id"].casefold()
            target_key = target_path[2].casefold()
            trusted_issue_identity = (trusted_workspace, target_key)
            if re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                r"[0-9a-f]{4}-[0-9a-f]{12}",
                target_id,
            ):
                trusted_issue_uuid = target_id

    def normalize(value: str) -> str:
        value = value.replace("\r\n", "\n").replace("\r", "\n")

        def unwrap_issue_link(match: re.Match[str]) -> str:
            issue_id = match.group("issue_id")
            workspace = match.group("workspace")
            identifier = match.group("identifier")
            label = match.group("label")
            observed_identity = (
                workspace.casefold(),
                identifier.casefold(),
            )
            is_target_issue = observed_identity == trusted_issue_identity
            return (
                label
                if label == identifier
                and workspace.casefold() == trusted_workspace
                and (
                    not is_target_issue
                    or trusted_issue_uuid is None
                    or issue_id.casefold() == trusted_issue_uuid
                )
                else match.group(0)
            )

        def unwrap_auto_link(match: re.Match[str]) -> str:
            label, target = match.groups()
            return label if label == target else match.group(0)

        value = re.sub(
            r'<issue id="(?P<issue_id>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
            r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12})" '
            r'href="https://linear\.app/(?P<workspace>[^/"<>\s]+)/issue/'
            r'(?P<identifier>[A-Za-z][A-Za-z0-9]*-\d+)'
            r'(?:/[^"<>\s]*)?">(?P<label>[A-Za-z][A-Za-z0-9]*-\d+)</issue>',
            unwrap_issue_link,
            value,
        )
        value = re.sub(r"\[(https?://[^\]]+)\]\(<(https?://[^>]+)>\)", unwrap_auto_link, value)
        value = re.sub(r"\]\(<(https?://[^>]+)>\)", r"](\1)", value)
        # Linear may serialize `**Label:** value` as `**Label: **value`.
        # Move only trailing horizontal whitespace across the closing delimiter.
        value = re.sub(
            r"\*\*(?P<text>[^*\n]*?\S)(?P<space>[ \t]+)\*\*",
            r"**\g<text>**\g<space>",
            value,
        )
        value = re.sub(r"(?m)^[*+] ", "- ", value)
        value = re.sub(r"(?m)^(#{1,6}[^\n]*)\n+(?=\S)", r"\1\n", value)
        return "\n".join(line.rstrip() for line in value.split("\n")).strip()

    return normalize(expected) == normalize(actual)


def _split_managed_description(value: str) -> tuple[str, str | None, str | None]:
    if value.count(_MANAGED_BRIEF_START) != value.count(_MANAGED_BRIEF_END):
        return value, None, None
    if value.count(_MANAGED_BRIEF_START) > 1:
        return value, None, None
    if _MANAGED_BRIEF_START not in value:
        return value, "", ""
    start = value.index(_MANAGED_BRIEF_START)
    end = value.index(_MANAGED_BRIEF_END, start) + len(_MANAGED_BRIEF_END)
    return value[:start], value[start:end], value[end:]


def _linear_project_brief_equivalent(
    expected: str, actual: str, linear_project_target: dict
) -> bool:
    def normalize_start_spacing(managed: str) -> str:
        # Linear inserts a blank line between our opening marker and a heading.
        # Limit this tolerance to the managed block; human text stays exact.
        return re.sub(
            r"\A(" + re.escape(_MANAGED_BRIEF_START) + r")\n\n(?=#{1,6} )",
            r"\1\n",
            managed,
        )

    expected_prefix, expected_managed, expected_suffix = _split_managed_description(
        expected
    )
    actual_prefix, actual_managed, actual_suffix = _split_managed_description(actual)
    return (
        expected_managed is not None
        and actual_managed is not None
        and bool(expected_managed)
        and bool(actual_managed)
        and expected_prefix == actual_prefix
        and expected_suffix == actual_suffix
        and _linear_markdown_equivalent(
            normalize_start_spacing(expected_managed),
            normalize_start_spacing(actual_managed),
            linear_issue_target=linear_project_target,
        )
    )


_NATIVE_COVERAGE_RANKS = {
    "status": {"not_requested": 0, "unavailable": 1, "partial": 2, "complete": 3},
    "connector_state": {"not_requested": 0, "unavailable": 1, "available": 2},
    "permission_state": {
        "not_requested": 0,
        "insufficient": 1,
        "unknown": 2,
        "sufficient": 3,
    },
    "authority_state": {"not_requested": 0, "not_authorized": 1, "authorized": 2},
}


def _native_material_coverage_state(coverage: list[dict]) -> list[dict]:
    return [
        {
            "source": receipt["source"],
            **{
                field: receipt[field]
                for field in _NATIVE_COVERAGE_RANKS
            },
        }
        for receipt in coverage
    ]


def native_coverage_materially_degraded(
    approved_coverage: list[dict], refreshed_coverage: list[dict]
) -> bool:
    approved_by_source = {
        receipt["source"]: receipt
        for receipt in _native_material_coverage_state(approved_coverage)
    }
    refreshed_by_source = {
        receipt["source"]: receipt
        for receipt in _native_material_coverage_state(refreshed_coverage)
    }
    for source, approved in approved_by_source.items():
        if approved["status"] == "not_requested":
            continue
        refreshed = refreshed_by_source.get(source)
        if refreshed is None:
            return True
        if any(
            _NATIVE_COVERAGE_RANKS[field][refreshed[field]]
            < _NATIVE_COVERAGE_RANKS[field][approved[field]]
            for field in _NATIVE_COVERAGE_RANKS
        ):
            return True
    return False


def _managed_description_preserves_human_text(before: str, after: str) -> bool:
    before_prefix, before_managed, before_suffix = _split_managed_description(before)
    after_prefix, after_managed, after_suffix = _split_managed_description(after)
    if before_managed is None or after_managed is None or not after_managed:
        return False
    if not before_managed:
        separator = "" if before.endswith("\n\n") else "\n" if before.endswith("\n") else "\n\n"
        return after_prefix == before + separator and after_suffix == ""
    return after_prefix == before_prefix and after_suffix == before_suffix


def _hash_text(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _identity(value: object) -> str:
    return _hash_text(_canonical_json(value))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_text(value: object, limit: int, code: str) -> None:
    if not isinstance(value, str) or not value or len(value) > limit:
        raise OperatingError(code, "operating text fields are missing or exceed their limits")


def _validate_timestamp(value: object, code: str) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_SHORT_TEXT:
        raise OperatingError(code, "timestamps must use ISO 8601 with a timezone")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise OperatingError(code, "timestamps must use ISO 8601 with a timezone") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise OperatingError(code, "timestamps must include a timezone")
    return parsed.isoformat()


def _validate_date(value: str, code: str) -> None:
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise OperatingError(code, "dates must use ISO 8601 calendar dates") from error
