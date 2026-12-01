"""Dependency-free MCP stdio server for local Merlin state."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import wraps
import json
import sqlite3
import sys
from typing import Any, Callable
from urllib.parse import urlparse

from .database import StorageError
from .operating_store import (
    OperatingError,
    OperatingStore,
    begin_apply_input_schema,
    begin_native_reconciliation_apply_input_schema,
    begin_workspace_import_apply_input_schema,
    default_operating_database_path,
    native_reconciliation_input_schema,
    promotion_input_schema,
    reconciliation_input_schema,
    record_native_reconciliation_operation_input_schema,
    settle_operating_record_input_schema,
    workspace_import_input_schema,
    workspace_import_reconciliation_input_schema,
)
from .schema import (
    COVERAGE_FIELDS,
    KNOWN_REFRESH_SOURCES,
    MAX_BACKUP_CADENCE_DAYS,
    MIN_BACKUP_CADENCE_DAYS,
    SELECTABLE_REFRESH_SOURCES,
    STALE_AFTER_SECONDS,
    MerlinError,
)
from .store import MerlinStore, default_database_path


PROTOCOL_VERSION = "2025-06-18"
PROJECTION_VERSION = 2
ATTENTION_PAGE_SIZE = 6
IN_FLIGHT_KINDS = (
    "native_reconciliation",
    "workspace_import_preview",
    "prepared_change",
)
ATTENTION_TEXT_LIMITS = {"title": 200, "why_now": 500, "next_action": 300}
COVERAGE_DETAIL_LIMITS = {"status": 32, "scanned_at": 64, "query_scope": 200}
ATTEMPT_ERROR_LIMITS = {"source": 50, "message": 160}
FULL_BRIEF_OBJECT_LIMIT = 12
FULL_BRIEF_PROJECT_LIMIT = 10
FULL_BRIEF_RECORD_LIMIT = 24
FULL_BRIEF_RESPONSE_LIMIT = 25_000
_UNSET = object()
BACKUP_CONFIG_SCHEMA = {
    "anyOf": [
        {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["google_drive"]},
                "account_email": {"type": "string"},
                "folder_id": {"type": "string"},
                "folder_url": {"type": "string"},
                "cadence_days": {
                    "type": "integer",
                    "minimum": MIN_BACKUP_CADENCE_DAYS,
                    "maximum": MAX_BACKUP_CADENCE_DAYS,
                },
            },
            "required": [
                "provider",
                "account_email",
                "folder_id",
                "folder_url",
                "cadence_days",
            ],
            "additionalProperties": False,
        },
        {"type": "null"},
    ]
}
INSTRUCTIONS = (
    "Read local Merlin state with read_merlin. "
    "Use commit_refresh only after the Merlin Refresh workflow has evaluated required sources."
)


def _object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


TOOLS = [
    {
        "name": "read_merlin",
        "title": "Read Merlin brief",
        "description": "Read the cached brief, an exact item, or experimental prepared issue context. Preparation does not establish live source freshness.",
        "inputSchema": _object_schema(
            {
                "scope": {
                    "type": "string",
                    "enum": ["brief", "full", "refresh", "item", "backlog", "preparation"],
                    "default": "brief",
                },
                "item_id": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
                "subject_key": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "in_flight_kind": {
                    "anyOf": [
                        {"type": "string", "enum": list(IN_FLIGHT_KINDS)},
                        {"type": "null"},
                    ],
                    "default": None,
                },
            }
        ),
        "annotations": {"readOnlyHint": True, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "commit_refresh",
        "title": "Commit Merlin refresh",
        "description": (
            "Record a complete refresh result or a failed refresh attempt. Coverage maps each source name "
            "to an object that may contain only the text fields "
            + ", ".join(f"`{field}`" for field in COVERAGE_FIELDS)
            + "."
        ),
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "outcome": {"type": "string"},
                "attempted_at": {"type": "string"},
                "coverage": {"type": "object"},
                "items": {"anyOf": [{"type": "array", "items": {"type": "object"}}, {"type": "null"}]},
                "errors": {"anyOf": [{"type": "array", "items": {"type": "object"}}, {"type": "null"}]},
            },
            ["base_revision", "outcome", "attempted_at", "coverage"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "set_item_state",
        "title": "Set Merlin item state",
        "description": "Mark a current Merlin item Done, Later, or Dismissed.",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "item_id": {"type": "string"},
                "state": {"type": "string"},
                "later_until": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            },
            ["base_revision", "item_id", "state"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "save_working_record",
        "title": "Save Merlin working record",
        "description": "Save concise context, a decision, and the next action for one Merlin item.",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "item_id": {"type": "string"},
                "essential_context": {"type": "string"},
                "decision": {"type": "string"},
                "next_action": {"type": "string"},
                "source_refs": {"type": "array", "items": {"type": "object"}},
            },
            ["base_revision", "item_id", "essential_context", "decision", "next_action", "source_refs"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "save_prepared_context",
        "title": "Save experimental issue preparation",
        "description": "Save bounded evidence-backed preparation for one subject, including issues outside the brief. Does not change ranking, human notes, or dispositions. Experimental; model judgment is not verified by the schema.",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "subject_key": {"type": "string", "maxLength": 300},
                "context": {
                    "type": "object",
                    "description": "issue-preparation/v1: assessment_version, eligibility_basis (assigned_to_user or unassigned_active_project), assessment_status (ready, blocked, insufficient_evidence, no_remaining_work), essential_context, decision_qualifiers, next_action, stable material_facts, assessed_at, source_refs, source_versions. Source versions are {source,id,version}; keep evidence metadata out of material_facts. See Merlin's experimental preparation procedure.",
                },
            },
            ["base_revision", "subject_key", "context"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "set_key_document",
        "title": "Set Merlin key document",
        "description": "Add, update, or remove one of the user's key documents (title, locator, purpose; no document body).",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "action": {"type": "string", "enum": ["add", "update", "remove"]},
                "document": {
                    "anyOf": [
                        {
                            "type": "object",
                            "properties": {
                                "source": {"type": "string"},
                                "locator": {"type": "string"},
                                "title": {"type": "string"},
                                "purpose": {"type": "string"},
                                "project": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            },
                            "required": ["source", "locator", "title", "purpose"],
                            "additionalProperties": False,
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                },
                "document_id": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            },
            ["base_revision", "action"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "set_user_config",
        "title": "Set Merlin user config",
        "description": "Set private, local Merlin behavior for this user instance.",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "canonical_meeting_content_source": {
                    "anyOf": [
                        {"type": "string", "enum": ["granola", "zoom"]},
                        {"type": "null"},
                    ]
                },
                "primary_work_system": {
                    "anyOf": [
                        {"type": "string", "enum": ["linear", "none"]},
                        {"type": "null"},
                    ]
                },
                "backup": BACKUP_CONFIG_SCHEMA,
                "refresh_sources": {
                    "anyOf": [
                        {
                            "type": "array",
                            "items": {"type": "string", "enum": list(SELECTABLE_REFRESH_SOURCES)},
                            "uniqueItems": True,
                        },
                        {"type": "null"},
                    ]
                },
            },
            ["base_revision"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "record_backup_receipt",
        "title": "Record Merlin backup receipt",
        "description": "Record trusted client observations for a private cloud backup only after native provider read-back verifies both uploaded files.",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "provider": {"type": "string", "enum": ["google_drive"]},
                "account_email": {"type": "string"},
                "folder_id": {"type": "string"},
                "database_file_id": {"type": "string"},
                "metadata_file_id": {"type": "string"},
                "snapshot_filename": {"type": "string"},
                "snapshot_created_at": {"type": "string"},
                "size_bytes": {"type": "integer", "minimum": 1},
                "sha256": {"type": "string"},
            },
            [
                "base_revision",
                "provider",
                "account_email",
                "folder_id",
                "database_file_id",
                "metadata_file_id",
                "snapshot_filename",
                "snapshot_created_at",
                "size_bytes",
                "sha256",
            ],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "mark_key_documents_prompted",
        "title": "Mark Merlin key documents prompted",
        "description": "Record that Merlin has offered key-document setup once so it is not offered again.",
        "inputSchema": _object_schema({"base_revision": {"type": "integer"}}, ["base_revision"]),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "verify_key_documents",
        "title": "Verify Merlin key documents",
        "description": "Record whether each listed key document was readable through its native connector during this session.",
        "inputSchema": _object_schema(
            {
                "base_revision": {"type": "integer"},
                "results": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "properties": {
                            "document_id": {"type": "string"},
                            "status": {"type": "string", "enum": ["readable", "unreadable"]},
                            "title": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                            "error": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                        },
                        "required": ["document_id", "status"],
                        "additionalProperties": False,
                    },
                },
            },
            ["base_revision", "results"],
        ),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "read_merlin_operating_state",
        "title": "Read Merlin operating state",
        "description": "Read current shared-change state in full or compact form, or select one exact record.",
        "inputSchema": _object_schema(
            {
                "view": {
                    "type": "string",
                    "enum": ["full", "compact"],
                    "default": "compact",
                },
                "preview_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                },
                "workspace_import_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                },
                "native_reconciliation_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                },
            }
        ),
        "annotations": {"readOnlyHint": True, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "prepare_context_promotion",
        "title": "Prepare a context-backed shared change",
        "description": "Hash one approved local source and prepare, but do not apply, a destination-specific shared change with one descriptive Linear label.",
        "inputSchema": promotion_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "prepare_workspace_import",
        "title": "Prepare a Linear workspace import",
        "description": "Store one exact, supervised Jira/document-to-Linear batch preview with one descriptive label per issue, without applying it.",
        "inputSchema": workspace_import_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "begin_workspace_import_apply",
        "title": "Begin an approved Linear workspace import",
        "description": "Bind explicit approval to one exact workspace preview and fresh Linear project, issue, and label inventory.",
        "inputSchema": begin_workspace_import_apply_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "reconcile_workspace_import",
        "title": "Reconcile a Linear workspace import",
        "description": "Record complete Linear project, issue, and label read-back and verify the approved batch.",
        "inputSchema": workspace_import_reconciliation_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "begin_context_promotion_apply",
        "title": "Begin an approved context promotion",
        "description": "Bind explicit approval to one exact preview and fresh Linear destination and label snapshot.",
        "inputSchema": begin_apply_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "reconcile_context_promotion",
        "title": "Reconcile a context promotion",
        "description": "Record Linear field and label read-back and derive whether the approved preview was applied.",
        "inputSchema": reconciliation_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "prepare_native_reconciliation",
        "title": "Prepare a native workspace reconciliation",
        "description": "Store actual source coverage and one exact ordered Linear/GitHub operation manifest, including supervised Checked out label transitions, without applying it.",
        "inputSchema": native_reconciliation_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "begin_native_reconciliation_apply",
        "title": "Begin an approved native reconciliation",
        "description": "Bind approval to the exact manifest after fresh source-version and target rereads.",
        "inputSchema": begin_native_reconciliation_apply_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "record_native_reconciliation_operation",
        "title": "Record one native reconciliation operation",
        "description": "Persist and verify one provider-native operation read-back before any dependent operation runs.",
        "inputSchema": record_native_reconciliation_operation_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
    {
        "name": "settle_operating_record",
        "title": "Settle a Merlin operating record",
        "description": (
            "Abandon a prepared record, or an approved or unknown native reconciliation, unknown prepared change, "
            "or unknown workspace import whose fresh read-backs prove the write never landed; or supersede an "
            "unknown prepared change, or an approved or unknown native reconciliation, after fresh "
            "identity-matched read-backs prove a newer third state. Local only; never writes to a provider."
        ),
        "inputSchema": settle_operating_record_input_schema(),
        "annotations": {"readOnlyHint": False, "openWorldHint": False, "destructiveHint": False},
    },
]


def _store() -> MerlinStore:
    return MerlinStore(default_database_path())


def _operating_store() -> OperatingStore:
    return OperatingStore(default_operating_database_path())


def _success(text: str, projection: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "structuredContent": projection}


def _error(error: MerlinError | OperatingError | StorageError) -> dict[str, Any]:
    merlin_meta: dict[str, Any] = {"error_code": error.code}
    structured: dict[str, Any] = {"error": {"code": error.code, "message": str(error)}}
    if error.current_revision is not None:
        merlin_meta["current_revision"] = error.current_revision
        structured["revision"] = error.current_revision
    return {
        "content": [{"type": "text", "text": f"{error.code}: {error}"}],
        "structuredContent": structured,
        "isError": True,
        "_meta": {"merlin": merlin_meta},
    }


def _internal_error(error: Exception) -> dict[str, Any]:
    print(f"Merlin tool error: {error!r}", file=sys.stderr)
    return {
        "content": [{"type": "text", "text": "internal_error: Merlin could not complete that request."}],
        "structuredContent": {"error": {"code": "internal_error"}},
        "isError": True,
        "_meta": {"merlin": {"error_code": "internal_error"}},
    }


def _is_lock_timeout(error: BaseException | None) -> bool:
    return (
        isinstance(error, sqlite3.OperationalError)
        and getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY
    )


def _database_busy() -> dict[str, Any]:
    result = _error(
        MerlinError(
            "database_busy",
            "another process is using the local Merlin database; retry this call",
        )
    )
    result["structuredContent"]["error"]["retryable"] = True
    return result


def _is_backlog_item(item: dict[str, Any], brief_projection: dict[str, Any]) -> bool:
    """A prepared operating record older than a day and older than the current brief is backlog, not primary."""
    if item.get("status") in {"approved", "unknown"}:
        return False
    updated_at = datetime.fromisoformat(item["updated_at"])
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - updated_at < timedelta(seconds=STALE_AFTER_SECONDS):
        return False
    brief = brief_projection.get("brief")
    if brief:
        generated_at = datetime.fromisoformat(brief["generated_at"])
        if generated_at.tzinfo is None:
            generated_at = generated_at.replace(tzinfo=timezone.utc)
        if updated_at > generated_at:
            return False
    return True


def _bounded_attention_item(item: dict[str, Any]) -> dict[str, Any]:
    """Keep orientation concise; exact reads retain the complete durable text."""
    bounded = {**item}
    for field, limit in ATTENTION_TEXT_LIMITS.items():
        value = bounded[field]
        if len(value) > limit:
            bounded[field] = f"{value[: limit - 3].rstrip()}..."
    return bounded


def _bounded_text(value: str, limit: int) -> str:
    return value if len(value) <= limit else f"{value[: limit - 3].rstrip()}..."


def _bounded_coverage(coverage: object, *, detailed: bool = False) -> dict[str, dict[str, str]]:
    if not isinstance(coverage, dict):
        return {}
    allowed_fields = COVERAGE_DETAIL_LIMITS if detailed else {"status": 32}
    summary = {}
    for source in KNOWN_REFRESH_SOURCES:
        if source not in coverage:
            continue
        receipt = coverage[source]
        if not isinstance(receipt, dict):
            summary[source] = {}
            continue
        summary[source] = {
            field: _bounded_text(receipt[field], limit)
            for field, limit in allowed_fields.items()
            if field in receipt and isinstance(receipt[field], str)
        }
    return summary


def _bounded_latest_attempt(
    attempt: object, *, detailed: bool = False
) -> dict[str, Any] | None:
    if not isinstance(attempt, dict):
        return None
    errors = attempt.get("errors")
    errors = errors if isinstance(errors, list) else []
    message_limit = 500 if detailed else ATTEMPT_ERROR_LIMITS["message"]
    bounded_errors = []
    for error in errors[: len(KNOWN_REFRESH_SOURCES)]:
        if not isinstance(error, dict):
            continue
        source = error.get("source")
        message = error.get("message")
        if isinstance(source, str) and isinstance(message, str):
            bounded_errors.append(
                {
                    "source": _bounded_text(source, ATTEMPT_ERROR_LIMITS["source"]),
                    "message": _bounded_text(message, message_limit),
                }
            )
    outcome = attempt.get("outcome")
    attempted_at = attempt.get("attempted_at")
    return {
        "outcome": _bounded_text(outcome, 32) if isinstance(outcome, str) else None,
        "attempted_at": (
            _bounded_text(attempted_at, 64) if isinstance(attempted_at, str) else None
        ),
        "coverage": _bounded_coverage(attempt.get("coverage"), detailed=detailed),
        "errors": bounded_errors,
        "error_count": len(errors),
    }


def _with_attention_items(brief_projection: dict[str, Any], operating_projection: dict[str, Any]) -> dict[str, Any]:
    unresolved = sorted(
        (
            preview
            for preview in operating_projection["previews"]
            if preview["status"] in {"prepared", "approved", "unknown"}
        ),
        key=lambda preview: (preview["updated_at"], preview["id"]),
        reverse=True,
    )
    prepared_items = []
    for preview in unresolved:
        title = preview.get("title") or preview["candidate"]["title"]
        consequence = preview.get("consequence") or preview["destination"]["consequence"]
        system = preview.get("system") or preview["destination"]["system"]
        item = {
            "attention_kind": "prepared_change",
            "item_id": f"preview:{preview['id']}",
            "record_id": preview["id"],
            "title": title,
            "why_now": consequence,
            "next_action": {
                "prepared": f"Review the prepared {system.capitalize()} change.",
                "approved": f"Apply the approved {system.capitalize()} change and read it back.",
                "unknown": f"Re-read {system.capitalize()} and reconcile the unresolved change.",
            }[preview["status"]],
            "status": preview["status"],
            "updated_at": preview["updated_at"],
            "actions": ["review"],
        }
        prepared_items.append(item)
    workspace_import_items = []
    for workspace_import in sorted(
            operating_projection.get("workspace_imports", []),
            key=lambda entry: (entry["updated_at"], entry["id"]),
            reverse=True,
        ):
        if workspace_import["status"] not in {"prepared", "approved", "unknown"}:
            continue
        item = {
            "attention_kind": "workspace_import_preview",
            "item_id": f"workspace-import:{workspace_import['id']}",
            "record_id": workspace_import["id"],
            "title": workspace_import["title"],
            "why_now": workspace_import["consequence"],
            "next_action": {
                "prepared": "Review the prepared Linear workspace import.",
                "approved": "Apply the approved Linear workspace import and read every project and issue back.",
                "unknown": "Re-read Linear and reconcile the unresolved workspace import.",
            }[workspace_import["status"]],
            "status": workspace_import["status"],
            "updated_at": workspace_import["updated_at"],
            "actions": ["review"],
        }
        workspace_import_items.append(item)
    native_reconciliation_items = []
    for native in operating_projection.get("native_reconciliations", []):
        item = {
            "attention_kind": "native_reconciliation",
            "item_id": f"native-reconciliation:{native['id']}",
            "record_id": native["id"],
            "title": native["title"],
            "why_now": native["consequence"],
            "next_action": {
                "prepared": "Review the exact native operation manifest and coverage receipt.",
                "approved": "Run the next approved native operation and record its read-back.",
                "unknown": "Resolve the unknown operation before running any dependent operation.",
            }[native["status"]],
            "status": native["status"],
            "updated_at": native["updated_at"],
            "actions": ["review"],
        }
        native_reconciliation_items.append(item)
    brief_generated_at = (brief_projection.get("brief") or {}).get("generated_at")
    brief_items = [
        {
            "attention_kind": "brief_item",
            "item_id": item["item_id"],
            "record_id": item["item_id"],
            "title": item["title"],
            "why_now": item["why_now"],
            "next_action": item["next_action"],
            "status": "open",
            "updated_at": brief_generated_at,
            "actions": ["think", "done", "later", "dismiss"],
        }
        for item in brief_projection["visible_items"]
    ]
    key_document_items = [
        {
            "attention_kind": "key_document_unreadable",
            "item_id": f"key-document:{entry['document_id']}",
            "record_id": entry["document_id"],
            "title": f"Key document unreadable: {entry['title']}",
            "why_now": f"Merlin could not read it since {entry['unreadable_since'][:10]}: {entry['last_error']}",
            "next_action": "Fix access, update its locator, or remove it from key documents.",
            "status": "unreadable",
            "updated_at": entry["unreadable_since"],
            "actions": ["fix"],
        }
        for entry in brief_projection.get("key_documents", [])
        if entry.get("unreadable_since")
    ]
    unsorted_operating_items = [
        *native_reconciliation_items,
        *workspace_import_items,
        *prepared_items,
    ]
    status_order = {"unknown": 0, "approved": 1, "prepared": 2}
    operating_items = sorted(
        unsorted_operating_items,
        key=lambda item: (status_order[item["status"]], -datetime.fromisoformat(item["updated_at"]).timestamp()),
    )
    primary_operating_items = []
    backlog_items = []
    for item in operating_items:
        (backlog_items if _is_backlog_item(item, brief_projection) else primary_operating_items).append(item)
    attention_items = [
        _bounded_attention_item(item)
        for item in [
            *brief_items,
            *primary_operating_items,
            *key_document_items,
        ]
    ]
    return {
        **brief_projection,
        "attention_items": attention_items,
        "attention_backlog": [_bounded_attention_item(item) for item in backlog_items],
        "attention_backlog_count": len(backlog_items),
        "all_clear": brief_projection["all_clear"] and not attention_items,
    }


def _bounded_brief_projection(projection: dict[str, Any], *, offset: int = 0) -> dict[str, Any]:
    attention_items = projection["attention_items"]
    page = attention_items[offset : offset + ATTENTION_PAGE_SIZE]
    brief = projection.get("brief")
    key_documents = projection.get("key_documents", [])
    return {
        "projection_version": PROJECTION_VERSION,
        "revision": projection["revision"],
        "brief": (
            {
                "generated_at": brief["generated_at"],
                "coverage": _bounded_coverage(brief["coverage"]),
            }
            if brief is not None
            else None
        ),
        "latest_attempt": _bounded_latest_attempt(projection.get("latest_attempt")),
        "user_config": projection["user_config"],
        "backup_status": projection["backup_status"],
        "attention_items": page,
        "attention_count": len(attention_items),
        "attention_offset": offset,
        "attention_overflow_count": max(0, len(attention_items) - offset - len(page)),
        "attention_backlog_count": projection.get("attention_backlog_count", 0),
        "key_documents_count": len(key_documents),
        "key_documents_setup_offer_due": not key_documents
        and projection.get("key_documents_prompted_at") is None,
        "all_clear": projection["all_clear"],
    }


def _exact_brief_item_projection(projection: dict[str, Any], item_id: str) -> dict[str, Any]:
    brief = projection.get("brief")
    item = next(
        (entry for entry in (brief or {}).get("items", []) if entry["item_id"] == item_id),
        None,
    )
    if item is None:
        raise MerlinError("unknown_item", "no current brief item has this item_id")
    result = {
        "projection_version": PROJECTION_VERSION,
        "revision": projection["revision"],
        "user_config": projection["user_config"],
        "backup_status": projection["backup_status"],
        "item": item,
        "working_record": projection.get("working_record"),
    }
    if "prepared_context" in projection:
        result["prepared_context"] = projection["prepared_context"]
        result["preparation_time_expired"] = projection["preparation_time_expired"]
    return result


def _bounded_refresh_projection(
    projection: dict[str, Any], *, offset: int = 0
) -> dict[str, Any]:
    bounded = _bounded_brief_projection(projection, offset=offset)
    brief = projection.get("brief")
    if brief is not None:
        bounded["brief"] = {
            "generated_at": brief["generated_at"],
            "coverage": _bounded_coverage(brief["coverage"], detailed=True),
        }
    bounded["latest_attempt"] = _bounded_latest_attempt(
        projection.get("latest_attempt"), detailed=True
    )
    bounded["maintenance_actions"] = (
        ["backup"] if projection["backup_status"]["due"] else []
    )
    return {
        **bounded,
        "key_documents": projection.get("key_documents", []),
        "key_documents_prompted_at": projection.get("key_documents_prompted_at"),
    }


def _bounded_backlog_projection(
    projection: dict[str, Any],
    *,
    offset: int = 0,
    in_flight_kind: str | None = None,
) -> dict[str, Any]:
    backlog_items = projection.get("attention_backlog", [])
    backlog_page = backlog_items[offset : offset + ATTENTION_PAGE_SIZE]
    in_flight = sorted(
        (
            item
            for item in projection["attention_items"]
            if item["status"] in {"approved", "unknown"}
            and (
                in_flight_kind is None
                or item["attention_kind"] == in_flight_kind
            )
        ),
        key=lambda item: (
            datetime.fromisoformat(item["updated_at"]).timestamp(),
            item["item_id"],
        ),
    )
    in_flight_page = in_flight[:ATTENTION_PAGE_SIZE]
    return {
        "projection_version": PROJECTION_VERSION,
        "revision": projection["revision"],
        "user_config": projection["user_config"],
        "backup_status": projection["backup_status"],
        "backlog_items": backlog_page,
        "backlog_count": len(backlog_items),
        "backlog_offset": offset,
        "backlog_overflow_count": max(
            0, len(backlog_items) - offset - len(backlog_page)
        ),
        "in_flight_items": in_flight_page,
        "in_flight_count": len(in_flight),
        "in_flight_overflow_count": max(0, len(in_flight) - len(in_flight_page)),
    }


def _is_web_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _add_project_key(
    entries: list[dict[str, str]],
    *,
    key: object,
    source: str,
    name: object = None,
    url: object = None,
) -> None:
    if not isinstance(key, str) or not key:
        return
    entry = {"kind": "project", "key": key, "source": source}
    if isinstance(name, str) and name:
        entry["name"] = name
    if _is_web_url(url):
        entry["url"] = url
    identity = (entry["key"], entry.get("url"))
    if any((current["key"], current.get("url")) == identity for current in entries):
        return
    entries.append(entry)


def _add_object(
    entries: list[dict[str, str]],
    *,
    identifier: object,
    label: object = None,
    url: object = None,
) -> None:
    if not isinstance(identifier, str) or not identifier:
        return
    entry = {"id": identifier}
    if isinstance(label, str) and label and label != identifier:
        entry["label"] = label
    if _is_web_url(url):
        entry["url"] = url
    identity = (entry["id"], entry.get("url"))
    if any((current["id"], current.get("url")) == identity for current in entries):
        return
    entries.append(entry)


def _bounded_objects(entries: list[dict[str, str]]) -> tuple[list[dict[str, str]], int]:
    return entries[:FULL_BRIEF_OBJECT_LIMIT], max(
        0, len(entries) - FULL_BRIEF_OBJECT_LIMIT
    )


def _bounded_project_keys(
    entries: list[dict[str, str]],
) -> tuple[list[dict[str, str]], int]:
    return entries[:FULL_BRIEF_PROJECT_LIMIT], max(
        0, len(entries) - FULL_BRIEF_PROJECT_LIMIT
    )


def _brief_item_full_context(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "subject_key": item["subject_key"],
        "project_keys": [],
        "project_overflow_count": 0,
        "project_scope": None,
        "summary": None,
        "objects": [],
        "object_overflow_count": 0,
        "state": {"status": "open", "needs_user": False},
    }


def _preview_full_context(preview: dict[str, Any]) -> dict[str, Any]:
    candidate = preview["candidate"]
    destination = preview["destination"]
    payload = destination["payload"]
    project_name = payload["project_name"]
    project_matches: list[dict[str, Any]] = []
    issue_matches: list[dict[str, Any]] = []
    application = preview.get("application")
    if isinstance(application, dict):
        snapshot = application.get("destination_snapshot")
        if isinstance(snapshot, dict):
            project_matches.extend(snapshot.get("project_matches", []))
            issue_matches.extend(snapshot.get("issue_matches", []))
    reconciliation = preview.get("reconciliation")
    if isinstance(reconciliation, dict):
        if isinstance(reconciliation.get("project"), dict):
            project_matches.append(reconciliation["project"])
        if isinstance(reconciliation.get("issue"), dict):
            issue_matches.append(reconciliation["issue"])

    matching_project = next(
        (entry for entry in project_matches if entry.get("name") == project_name),
        None,
    )
    project_keys: list[dict[str, str]] = []
    _add_project_key(
        project_keys,
        key=project_name,
        name=project_name,
        url=(matching_project or {}).get("url"),
        source="destination.project_name",
    )
    bounded_project_keys, project_overflow = _bounded_project_keys(project_keys)
    objects: list[dict[str, str]] = []
    for entry in project_matches:
        _add_object(
            objects,
            identifier=entry.get("name") or entry.get("id"),
            label=entry.get("name"),
            url=entry.get("url"),
        )
    for entry in issue_matches:
        _add_object(
            objects,
            identifier=entry.get("identifier") or entry.get("id"),
            label=entry.get("title"),
            url=entry.get("url"),
        )
    if not any(entry.get("title") == payload["issue_title"] for entry in issue_matches):
        _add_object(objects, identifier=payload["issue_title"])
    bounded_objects, overflow = _bounded_objects(objects)
    read_backs = application.get("read_backs", []) if isinstance(application, dict) else []
    state: dict[str, Any] = {
        "status": preview["status"],
        "needs_user": preview["status"] == "prepared",
        "read_back_count": len(read_backs),
    }
    if isinstance(reconciliation, dict) and isinstance(reconciliation.get("error"), str):
        state["read_back_error"] = _bounded_text(reconciliation["error"], 500)
    return {
        "subject_key": None,
        "project_keys": bounded_project_keys,
        "project_overflow_count": project_overflow,
        "project_scope": candidate["project_scope"],
        "summary": _bounded_text(candidate["summary"], 1_000),
        "objects": bounded_objects,
        "object_overflow_count": overflow,
        "state": state,
    }


def _workspace_import_full_context(workspace_import: dict[str, Any]) -> dict[str, Any]:
    proposal = workspace_import["proposal"]
    snapshots = [workspace_import.get("destination_snapshot")]
    application = workspace_import.get("application")
    if isinstance(application, dict):
        snapshots.append(application.get("destination_snapshot"))
    reconciliation = workspace_import.get("reconciliation")
    observed_projects = []
    observed_issues = []
    for snapshot in snapshots:
        if isinstance(snapshot, dict):
            observed_projects.extend(snapshot.get("projects", []))
            observed_issues.extend(snapshot.get("issues", []))
    if isinstance(reconciliation, dict):
        observed_projects.extend(reconciliation.get("projects", []))
        observed_issues.extend(reconciliation.get("issues", []))

    project_keys: list[dict[str, str]] = []
    objects: list[dict[str, str]] = []
    for project in proposal["projects"]:
        observed = next(
            (
                entry
                for entry in observed_projects
                if entry.get("name") == project["name"]
                or (
                    project.get("existing_project_id") is not None
                    and entry.get("id") == project["existing_project_id"]
                )
            ),
            None,
        )
        _add_project_key(
            project_keys,
            key=project["name"],
            name=project["name"],
            url=(observed or {}).get("url"),
            source="workspace.project",
        )
        _add_object(
            objects,
            identifier=project["name"],
            url=(observed or {}).get("url"),
        )
        for issue in project["issues"]:
            observed_issue = next(
                (
                    entry
                    for entry in observed_issues
                    if entry.get("source_key") == issue["source_key"]
                    or (
                        entry.get("title") == issue["title"]
                        and (
                            observed is None
                            or entry.get("project_id") == observed.get("id")
                        )
                    )
                ),
                None,
            )
            _add_object(
                objects,
                identifier=(observed_issue or {}).get("identifier")
                or issue["source_key"],
                label=issue["title"],
                url=(observed_issue or {}).get("url"),
            )
    bounded_project_keys, project_overflow = _bounded_project_keys(project_keys)
    bounded_objects, overflow = _bounded_objects(objects)
    read_backs = application.get("read_backs", []) if isinstance(application, dict) else []
    return {
        "subject_key": None,
        "project_keys": bounded_project_keys,
        "project_overflow_count": project_overflow,
        "project_scope": None,
        "summary": _bounded_text(proposal["summary"], 1_000),
        "objects": bounded_objects,
        "object_overflow_count": overflow,
        "state": {
            "status": workspace_import["status"],
            "needs_user": workspace_import["status"] == "prepared",
            "project_count": workspace_import["project_count"],
            "issue_count": workspace_import["issue_count"],
            "read_back_count": len(read_backs),
        },
    }


def _native_reconciliation_full_context(native: dict[str, Any]) -> dict[str, Any]:
    objects: list[dict[str, str]] = []
    for operation in native["operations"]:
        target = operation["target"]
        _add_object(
            objects,
            identifier=target.get("id"),
            url=target.get("url"),
        )
    bounded_objects, overflow = _bounded_objects(objects)
    return {
        "subject_key": None,
        "project_keys": [],
        "project_overflow_count": 0,
        "project_scope": None,
        "summary": _bounded_text(native["proposal"]["summary"], 1_000),
        "objects": bounded_objects,
        "object_overflow_count": overflow,
        "state": {
            "status": native["status"],
            "needs_user": native["status"] == "prepared",
            "operation_count": native["operation_count"],
            "applied_count": native["applied_count"],
            "unknown_count": native["unknown_count"],
        },
    }


def _key_document_full_context(document: dict[str, Any]) -> dict[str, Any]:
    project_keys: list[dict[str, str]] = []
    project = document.get("project")
    _add_project_key(
        project_keys,
        key=project,
        name=project,
        source="key_document.project",
    )
    bounded_project_keys, project_overflow = _bounded_project_keys(project_keys)
    return {
        "subject_key": None,
        "project_keys": bounded_project_keys,
        "project_overflow_count": project_overflow,
        "project_scope": None,
        "summary": None,
        "objects": [],
        "object_overflow_count": 0,
        "state": {"status": "unreadable", "needs_user": True},
    }


FULL_BRIEF_ONE_LINE_FIELDS = ("attention_kind", "record_id", "title", "status")


def _largest_fitting(count: int, fits: Callable[[int], bool]) -> int:
    low, high = 0, count
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


def _full_brief_projection(
    projection: dict[str, Any],
    brief_projection: dict[str, Any],
    operating_store: OperatingStore,
    operating_revision: int,
) -> dict[str, Any]:
    current = projection["attention_items"]
    backlog = projection.get("attention_backlog", [])
    # Presented order keeps current attention first, with approved and unknown
    # operating records ahead of prepared ones, and backlog last. Full context
    # goes to the earliest records; the rest become one-line entries.
    ordered = [*current, *backlog]
    brief_items = {
        item["item_id"]: item for item in brief_projection["visible_items"]
    }
    key_documents = {
        document["document_id"]: document
        for document in brief_projection.get("key_documents", [])
    }
    contexts: dict[tuple[str, str], dict[str, Any]] = {}

    def context_for(item: dict[str, Any]) -> dict[str, Any]:
        kind = item["attention_kind"]
        record_id = item["record_id"]
        cache_key = (kind, record_id)
        if cache_key in contexts:
            return contexts[cache_key]
        if kind == "brief_item":
            context = _brief_item_full_context(brief_items[item["item_id"]])
        elif kind == "prepared_change":
            exact = operating_store.read(preview_id=record_id)
            if exact["revision"] != operating_revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed while composing the full brief",
                    current_revision=exact["revision"],
                )
            context = _preview_full_context(exact["previews"][0])
        elif kind == "workspace_import_preview":
            exact = operating_store.read(workspace_import_id=record_id)
            if exact["revision"] != operating_revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed while composing the full brief",
                    current_revision=exact["revision"],
                )
            context = _workspace_import_full_context(exact["workspace_imports"][0])
        elif kind == "native_reconciliation":
            exact = operating_store.read(native_reconciliation_id=record_id)
            if exact["revision"] != operating_revision:
                raise OperatingError(
                    "revision_conflict",
                    "operating state changed while composing the full brief",
                    current_revision=exact["revision"],
                )
            context = _native_reconciliation_full_context(
                exact["native_reconciliations"][0]
            )
        elif kind == "key_document_unreadable":
            context = _key_document_full_context(key_documents[record_id])
        else:
            context = {
                "subject_key": None,
                "project_keys": [],
                "project_overflow_count": 0,
                "project_scope": None,
                "summary": None,
                "objects": [],
                "object_overflow_count": 0,
                "state": {"status": item["status"], "needs_user": False},
            }
        contexts[cache_key] = context
        return context

    for item in ordered[:FULL_BRIEF_RECORD_LIMIT]:
        context_for(item)
    final_operating_revision = operating_store.read_compact()["revision"]
    if final_operating_revision != operating_revision:
        raise OperatingError(
            "revision_conflict",
            "operating state changed while composing the full brief",
            current_revision=final_operating_revision,
        )
    final_brief_revision = _store().read(scope="brief")["revision"]
    if final_brief_revision != brief_projection["revision"]:
        raise MerlinError(
            "revision_conflict",
            "brief state changed while composing the full brief",
            current_revision=final_brief_revision,
        )
    brief = projection.get("brief")
    key_documents = projection.get("key_documents", [])

    def record_entry(index: int, full_count: int) -> dict[str, Any]:
        item = ordered[index]
        if index >= full_count:
            return {field: item[field] for field in FULL_BRIEF_ONE_LINE_FIELDS}
        context = context_for(item)
        if index >= len(current):
            context = {**context, "state": {**context["state"], "needs_user": False}}
        return {**item, "full_brief_context": context}

    def compose(full_count: int, listed_count: int) -> dict[str, Any]:
        entries = [record_entry(index, full_count) for index in range(listed_count)]
        listed_current = min(len(current), listed_count)
        attention_items = entries[:listed_current]
        backlog_items = entries[listed_current:]
        full_projection = {
            "projection_version": PROJECTION_VERSION,
            "revision": projection["revision"],
            "operating_revision": operating_revision,
            "brief": (
                {
                    "generated_at": brief["generated_at"],
                    "coverage": _bounded_coverage(brief["coverage"]),
                }
                if brief is not None
                else None
            ),
            "latest_attempt": _bounded_latest_attempt(projection.get("latest_attempt")),
            "user_config": projection["user_config"],
            "backup_status": projection["backup_status"],
            "attention_items": attention_items,
            "attention_count": len(current),
            "attention_offset": 0,
            "attention_overflow_count": len(current) - len(attention_items),
            "attention_backlog_count": len(backlog),
            "backlog_items": backlog_items,
            "backlog_count": len(backlog),
            "backlog_offset": 0,
            "backlog_overflow_count": len(backlog) - len(backlog_items),
            "key_documents_count": len(key_documents),
            "key_documents_setup_offer_due": not key_documents
            and projection.get("key_documents_prompted_at") is None,
            "all_clear": projection["all_clear"],
            "full_brief_complete": full_count == len(ordered),
            "full_brief_shortened_count": len(ordered) - full_count,
        }
        return full_projection

    def fits(full_projection: dict[str, Any]) -> bool:
        size = len(json.dumps(full_projection, sort_keys=True, separators=(",", ":")))
        return size <= FULL_BRIEF_RESPONSE_LIMIT

    # Every current item is listed before anything else is spent. Full context then goes to records in
    # presented order, and what remains lists the rest by one line, so backlog is the first to be left out.
    total = len(ordered)
    listed_floor = _largest_fitting(len(current), lambda count: fits(compose(0, count)))
    full_count = _largest_fitting(
        min(total, FULL_BRIEF_RECORD_LIMIT),
        lambda count: fits(compose(count, max(count, listed_floor))),
    )
    listed_floor = max(listed_floor, full_count)
    listed_count = _largest_fitting(
        total, lambda count: count <= listed_floor or fits(compose(full_count, count))
    )
    return compose(full_count, listed_count)


def _with_current_attention(brief_projection: dict[str, Any]) -> dict[str, Any]:
    return _with_attention_items(brief_projection, _operating_store().read_compact())


def _timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise MerlinError("invalid_time", "timestamps must use ISO 8601 with a timezone") from error
    if parsed.tzinfo is None:
        raise MerlinError("invalid_time", "timestamps must include a timezone")
    return parsed


def _result_or_error(function: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return function(*args, **kwargs)
        except MerlinError as error:
            return _error(error)
        except OperatingError as error:
            return _error(error)
        except StorageError as error:
            # Opening the database wraps SQLite errors, so the lock timeout is the cause.
            return _database_busy() if _is_lock_timeout(error.__cause__) else _error(error)
        except Exception as error:
            return _database_busy() if _is_lock_timeout(error) else _internal_error(error)

    return wrapped


@_result_or_error
def read_merlin(
    scope: str = "brief",
    item_id: str | None = None,
    offset: int = 0,
    in_flight_kind: str | None = None,
    subject_key: str | None = None,
) -> dict[str, Any]:
    if scope not in {"brief", "full", "refresh", "item", "backlog", "preparation"}:
        raise MerlinError(
            "invalid_scope", "scope must be brief, full, refresh, item, backlog, or preparation"
        )
    if scope == "item" and not item_id:
        raise MerlinError("invalid_scope", "item_id is required when scope is item")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise MerlinError("invalid_scope", "offset must be a non-negative integer")
    if scope == "full" and offset != 0:
        raise MerlinError("invalid_scope", "offset is not available when scope is full")
    if subject_key is not None and scope != "preparation":
        raise MerlinError("invalid_scope", "subject_key is available only for preparation")
    if in_flight_kind is not None:
        if scope != "backlog":
            raise MerlinError(
                "invalid_scope",
                "in_flight_kind is available only when scope is backlog",
            )
        if in_flight_kind not in IN_FLIGHT_KINDS:
            raise MerlinError(
                "invalid_scope",
                "in_flight_kind must identify a supported attention kind",
            )
    if scope == "preparation":
        if item_id is not None or (subject_key is not None and offset != 0):
            raise MerlinError("invalid_scope", "preparation uses subject_key; exact reads cannot use an offset")
        return _success(
            "Read experimental preparation; check source versions before treating it as current.",
            _store().read_preparation(subject_key=subject_key, offset=offset),
        )
    brief_projection = _store().read(
        scope="brief" if scope == "full" else scope,
        item_id=item_id,
    )
    if scope == "item":
        projection = _exact_brief_item_projection(brief_projection, item_id)
    elif scope == "full":
        operating_store = _operating_store()
        operating_projection = operating_store.read_compact()
        projection = _full_brief_projection(
            _with_attention_items(brief_projection, operating_projection),
            brief_projection,
            operating_store,
            operating_projection["revision"],
        )
    else:
        projection = _with_current_attention(brief_projection)
    if scope == "brief":
        projection = _bounded_brief_projection(projection, offset=offset)
    elif scope == "refresh":
        projection = _bounded_refresh_projection(projection, offset=offset)
    elif scope == "backlog":
        projection = _bounded_backlog_projection(
            projection,
            offset=offset,
            in_flight_kind=in_flight_kind,
        )
    text = (
        f"Read Merlin item at revision {projection['revision']}."
        if scope == "item"
        else f"Read complete Merlin brief at revision {projection['revision']}."
        if scope == "full" and projection["full_brief_complete"]
        else f"Read shortened Merlin brief at revision {projection['revision']}: "
        f"{projection['full_brief_shortened_count']} records lack full context."
        if scope == "full"
        else f"Read Merlin attention backlog at revision {projection['revision']}."
        if scope == "backlog"
        else "No Merlin brief is saved yet."
        if projection["brief"] is None
        else f"Merlin brief revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def commit_refresh(
    base_revision: int,
    outcome: str,
    attempted_at: str,
    coverage: dict[str, Any],
    items: list[dict[str, Any]] | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    projection = _bounded_brief_projection(_with_attention_items(
        _store().commit_refresh(
            base_revision=base_revision,
            outcome=outcome,
            attempted_at=_timestamp(attempted_at),
            coverage=coverage,
            items=items,
            errors=errors,
        ),
        operating_projection,
    ))
    text = (
        f"Recorded failed refresh at revision {projection['revision']}; retained the last good brief."
        if outcome == "failure"
        else f"Saved Merlin refresh at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def set_item_state(
    base_revision: int,
    item_id: str,
    state: str,
    later_until: str | None = None,
) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    projection = _bounded_brief_projection(_with_attention_items(
        _store().set_item_state(
            base_revision=base_revision,
            item_id=item_id,
            state=state,
            later_until=_timestamp(later_until) if later_until is not None else None,
        ),
        operating_projection,
    ))
    return _success(f"Updated Merlin item at revision {projection['revision']}.", projection)


@_result_or_error
def save_working_record(
    base_revision: int,
    item_id: str,
    essential_context: str,
    decision: str,
    next_action: str,
    source_refs: list[dict[str, Any]],
) -> dict[str, Any]:
    _operating_store().read_compact()
    stored_projection = _store().save_working_record(
        base_revision=base_revision,
        item_id=item_id,
        essential_context=essential_context,
        decision=decision,
        next_action=next_action,
        source_refs=source_refs,
    )
    projection = _exact_brief_item_projection(stored_projection, item_id)
    return _success(f"Saved Merlin working record at revision {projection['revision']}.", projection)


@_result_or_error
def save_prepared_context(
    base_revision: int,
    subject_key: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    projection = _store().save_prepared_context(base_revision, subject_key, context)
    return _success("Saved experimental issue preparation; priority and human decisions are unchanged.", projection)


@_result_or_error
def set_key_document(
    base_revision: int,
    action: str,
    document: dict[str, Any] | None = None,
    document_id: str | None = None,
) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    projection = _bounded_refresh_projection(_with_attention_items(
        _store().set_key_document(
            base_revision=base_revision,
            action=action,
            document=document,
            document_id=document_id,
        ),
        operating_projection,
    ))
    verb = {"add": "Saved", "update": "Updated", "remove": "Removed"}[action]
    return _success(f"{verb} key document at revision {projection['revision']}.", projection)


@_result_or_error
def set_user_config(
    base_revision: int,
    canonical_meeting_content_source: str | None | object = _UNSET,
    primary_work_system: str | None | object = _UNSET,
    backup: dict[str, Any] | None | object = _UNSET,
    refresh_sources: list[str] | None | object = _UNSET,
) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    updates: dict[str, Any] = {}
    if canonical_meeting_content_source is not _UNSET:
        updates["canonical_meeting_content_source"] = canonical_meeting_content_source
    if primary_work_system is not _UNSET:
        updates["primary_work_system"] = primary_work_system
    if backup is not _UNSET:
        updates["backup"] = backup
    if refresh_sources is not _UNSET:
        updates["refresh_sources"] = refresh_sources
    projection = _bounded_refresh_projection(_with_attention_items(
        _store().set_user_config(
            base_revision=base_revision,
            **updates,
        ),
        operating_projection,
    ))
    return _success(
        f"Updated private Merlin user config at revision {projection['revision']}.",
        projection,
    )


@_result_or_error
def record_backup_receipt(
    base_revision: int,
    provider: str,
    account_email: str,
    folder_id: str,
    database_file_id: str,
    metadata_file_id: str,
    snapshot_filename: str,
    snapshot_created_at: str,
    size_bytes: int,
    sha256: str,
) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    projection = _bounded_refresh_projection(
        _with_attention_items(
            _store().record_backup_receipt(
                base_revision=base_revision,
                provider=provider,
                account_email=account_email,
                folder_id=folder_id,
                database_file_id=database_file_id,
                metadata_file_id=metadata_file_id,
                snapshot_filename=snapshot_filename,
                snapshot_created_at=_timestamp(snapshot_created_at),
                size_bytes=size_bytes,
                sha256=sha256,
            ),
            operating_projection,
        )
    )
    return _success(
        f"Recorded verified backup at revision {projection['revision']}.",
        projection,
    )


@_result_or_error
def mark_key_documents_prompted(base_revision: int) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    projection = _bounded_refresh_projection(
        _with_attention_items(
            _store().mark_key_documents_prompted(base_revision=base_revision),
            operating_projection,
        )
    )
    return _success(f"Recorded key documents prompt at revision {projection['revision']}.", projection)


@_result_or_error
def verify_key_documents(base_revision: int, results: list[dict[str, Any]]) -> dict[str, Any]:
    operating_projection = _operating_store().read_compact()
    projection = _with_attention_items(
        _store().verify_key_documents(base_revision=base_revision, results=results),
        operating_projection,
    )
    unreadable = sum(1 for entry in projection["key_documents"] if entry["unreadable_since"])
    projection = _bounded_refresh_projection(projection)
    text = f"Verified key documents at revision {projection['revision']}; {unreadable} unreadable."
    return _success(text, projection)


@_result_or_error
def read_merlin_operating_state(
    view: str = "compact",
    preview_id: str | None = None,
    workspace_import_id: str | None = None,
    native_reconciliation_id: str | None = None,
) -> dict[str, Any]:
    if view not in {"full", "compact"}:
        raise OperatingError("invalid_operating_read", "operating view is invalid")
    has_selector = any(
        selector is not None
        for selector in (preview_id, workspace_import_id, native_reconciliation_id)
    )
    projection = (
        _operating_store().read(
            preview_id=preview_id,
            workspace_import_id=workspace_import_id,
            native_reconciliation_id=native_reconciliation_id,
        )
        if has_selector or view == "full"
        else _operating_store().read_compact()
    )
    return _success(f"Read Merlin operating state at revision {projection['revision']}.", projection)


@_result_or_error
def prepare_context_promotion(
    base_revision: int,
    source: dict[str, Any],
    mandate: dict[str, Any],
    candidate: dict[str, Any],
    destination: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().prepare_context_promotion(
        base_revision=base_revision,
        source=source,
        mandate=mandate,
        candidate=candidate,
        destination=destination,
    )
    text = (
        f"Prepared local context promotion at revision {projection['revision']}."
        if not projection["duplicate"]
        else f"Local context promotion is already prepared at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def prepare_workspace_import(
    base_revision: int,
    sources: list[dict[str, Any]],
    destination_snapshot: dict[str, Any],
    proposal: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().prepare_workspace_import(
        base_revision=base_revision,
        sources=sources,
        destination_snapshot=destination_snapshot,
        proposal=proposal,
    )
    text = (
        f"Prepared local workspace import at revision {projection['revision']}."
        if not projection["duplicate"]
        else f"Local workspace import is already prepared at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def begin_workspace_import_apply(
    base_revision: int,
    workspace_import_id: str,
    destination_snapshot: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().begin_workspace_import_apply(
        base_revision=base_revision,
        workspace_import_id=workspace_import_id,
        destination_snapshot=destination_snapshot,
    )
    text = (
        f"Bound approval to the exact workspace import at revision {projection['revision']}."
        if not projection["duplicate"]
        else f"Approval is already bound to that workspace import at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def reconcile_workspace_import(
    base_revision: int,
    workspace_import_id: str,
    read_back: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().reconcile_workspace_import(
        base_revision=base_revision,
        workspace_import_id=workspace_import_id,
        read_back=read_back,
    )
    outcome = projection["workspace_import"]["status"]
    text = (
        f"Verified the approved Linear workspace import at revision {projection['revision']}."
        if outcome == "applied"
        else f"Recorded an unresolved Linear workspace import at revision {projection['revision']}; read-back is still required."
    )
    return _success(text, projection)


@_result_or_error
def begin_context_promotion_apply(
    base_revision: int,
    preview_id: str,
    destination_snapshot: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().begin_context_promotion_apply(
        base_revision=base_revision,
        preview_id=preview_id,
        destination_snapshot=destination_snapshot,
    )
    text = (
        f"Bound approval to the exact preview at revision {projection['revision']}."
        if not projection["duplicate"]
        else f"Approval is already bound to that exact preview at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def reconcile_context_promotion(
    base_revision: int,
    preview_id: str,
    read_back: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().reconcile_context_promotion(
        base_revision=base_revision,
        preview_id=preview_id,
        read_back=read_back,
    )
    outcome = projection["preview"]["status"]
    text = (
        f"Verified the approved Linear change at revision {projection['revision']}."
        if outcome == "applied"
        else f"Recorded an unresolved Linear outcome at revision {projection['revision']}; read-back is still required."
    )
    return _success(text, projection)


@_result_or_error
def prepare_native_reconciliation(
    base_revision: int,
    source_versions: list[dict[str, Any]],
    coverage: list[dict[str, Any]],
    proposal: dict[str, Any],
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    projection = _operating_store().prepare_native_reconciliation(
        base_revision=base_revision,
        source_versions=source_versions,
        coverage=coverage,
        proposal=proposal,
        operations=operations,
    )
    text = (
        f"Prepared native reconciliation at revision {projection['revision']}."
        if not projection["duplicate"]
        else f"Native reconciliation is already prepared at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def begin_native_reconciliation_apply(
    base_revision: int,
    native_reconciliation_id: str,
    approved_native_reconciliation_id: str,
    manifest_hash: str,
    source_versions: list[dict[str, Any]],
    target_observations: list[dict[str, Any]],
) -> dict[str, Any]:
    projection = _operating_store().begin_native_reconciliation_apply(
        base_revision=base_revision,
        native_reconciliation_id=native_reconciliation_id,
        approved_native_reconciliation_id=approved_native_reconciliation_id,
        manifest_hash=manifest_hash,
        source_versions=source_versions,
        target_observations=target_observations,
    )
    text = (
        f"Bound approval to the exact native manifest at revision {projection['revision']}."
        if not projection["duplicate"]
        else f"Approval is already bound to that native manifest at revision {projection['revision']}."
    )
    return _success(text, projection)


@_result_or_error
def record_native_reconciliation_operation(
    base_revision: int,
    native_reconciliation_id: str,
    operation_id: str,
    read_back: dict[str, Any],
) -> dict[str, Any]:
    projection = _operating_store().record_native_reconciliation_operation(
        base_revision=base_revision,
        native_reconciliation_id=native_reconciliation_id,
        operation_id=operation_id,
        read_back=read_back,
    )
    outcome = next(
        operation["outcome"]
        for operation in projection["native_reconciliation"]["application"]["operations"]
        if operation["operation_id"] == operation_id
    )
    text = (
        f"Verified native operation {operation_id} at revision {projection['revision']}."
        if outcome == "applied"
        else f"Recorded native operation {operation_id} as unresolved at revision {projection['revision']}; dependents remain stopped."
    )
    return _success(text, projection)


@_result_or_error
def settle_operating_record(
    base_revision: int,
    record_kind: str,
    record_id: str,
    resolution: str,
    reason: str,
    superseded_by: str | None = None,
    observations: list[dict[str, Any]] | None = None,
    provider_read_back: dict[str, Any] | None = None,
) -> dict[str, Any]:
    projection = _operating_store().settle_operating_record(
        base_revision=base_revision,
        record_kind=record_kind,
        record_id=record_id,
        resolution=resolution,
        reason=reason,
        superseded_by=superseded_by,
        observations=observations,
        provider_read_back=provider_read_back,
    )
    label = record_kind.replace("_", " ")
    action = "Superseded" if resolution == "superseded" else "Abandoned"
    return _success(
        f"{action} {label} {record_id} locally at revision {projection['revision']}; "
        "this call issued no provider mutation.",
        projection,
    )


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "read_merlin": read_merlin,
    "commit_refresh": commit_refresh,
    "set_item_state": set_item_state,
    "save_working_record": save_working_record,
    "save_prepared_context": save_prepared_context,
    "set_key_document": set_key_document,
    "set_user_config": set_user_config,
    "record_backup_receipt": record_backup_receipt,
    "mark_key_documents_prompted": mark_key_documents_prompted,
    "verify_key_documents": verify_key_documents,
    "read_merlin_operating_state": read_merlin_operating_state,
    "prepare_context_promotion": prepare_context_promotion,
    "prepare_workspace_import": prepare_workspace_import,
    "begin_workspace_import_apply": begin_workspace_import_apply,
    "reconcile_workspace_import": reconcile_workspace_import,
    "begin_context_promotion_apply": begin_context_promotion_apply,
    "reconcile_context_promotion": reconcile_context_promotion,
    "prepare_native_reconciliation": prepare_native_reconciliation,
    "begin_native_reconciliation_apply": begin_native_reconciliation_apply,
    "record_native_reconciliation_operation": record_native_reconciliation_operation,
    "settle_operating_record": settle_operating_record,
}


def _dispatch(method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "merlin", "version": "0.22.0"},
            "instructions": INSTRUCTIONS,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name")
        handler = HANDLERS.get(name)
        if handler is None:
            raise ValueError(f"Unknown tool: {name}")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object")
        tool = next(tool for tool in TOOLS if tool["name"] == name)
        allowed = tool["inputSchema"]["properties"]
        unknown = [field for field in arguments if field not in allowed]
        if unknown:
            return _error(
                MerlinError(
                    "invalid_tool_input",
                    f"unknown tool input fields: {', '.join(unknown)}; "
                    f"allowed fields: {', '.join(allowed)}",
                )
            )
        missing = [
            field
            for field in tool["inputSchema"].get("required", [])
            if field not in arguments
        ]
        if missing:
            return _error(
                MerlinError(
                    "invalid_tool_input",
                    f"missing required tool input fields: {', '.join(missing)}",
                )
            )
        if "base_revision" in arguments and type(arguments["base_revision"]) is not int:
            return _error(
                MerlinError("invalid_tool_input", "base_revision must be an integer")
            )
        return handler(**arguments)
    if method == "prompts/list":
        return {"prompts": []}
    raise ValueError(f"Unknown method: {method}")


def _write_message(message: dict[str, Any]) -> None:
    encoded = json.dumps(message, separators=(",", ":"), ensure_ascii=False)
    sys.stdout.write(encoded + "\n")
    sys.stdout.flush()


def run_stdio() -> None:
    # UTF-8 cannot encode an unpaired surrogate, and strict JSON clients reject its escape, so replace it.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            request = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            _write_message(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {error}"},
                }
            )
            continue
        try:
            request_id = request.get("id")
            method = request.get("method")
            if request_id is None:
                continue
            if not isinstance(method, str):
                raise ValueError("Request method must be a string")
            params = request.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("Request params must be an object")
            response = {"jsonrpc": "2.0", "id": request_id, "result": _dispatch(method, params)}
        except Exception as error:
            response = {
                "jsonrpc": "2.0",
                "id": request.get("id") if isinstance(request, dict) else None,
                "error": {"code": -32602, "message": str(error)},
            }
        _write_message(response)


if __name__ == "__main__":
    run_stdio()
