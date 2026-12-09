"""Pure validation, identity, and projection helpers for Merlin state."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlparse


SCHEMA_VERSION = 5
SELECTABLE_REFRESH_SOURCES = ("calendar", "gmail", "slack")
PRIMARY_WORK_SYSTEMS = ("linear", "none")
KNOWN_REFRESH_SOURCES = ("linear", *SELECTABLE_REFRESH_SOURCES)
MAX_REFRESH_SOURCES = len(KNOWN_REFRESH_SOURCES)
CANONICAL_MEETING_CONTENT_SOURCES = ("granola", "zoom")
BACKUP_PROVIDERS = ("google_drive",)
MIN_BACKUP_CADENCE_DAYS = 1
MAX_BACKUP_CADENCE_DAYS = 365
MAX_ITEMS = 6
MAX_KEY_DOCUMENTS = 10
MAX_KEY_DOCUMENT_ERROR = 200
MAX_SUBJECTS = 100
MAX_CONTEXT = 1_000
MAX_DECISION = 500
MAX_NEXT_ACTION = 300
MAX_SOURCE_REFS = 10
STALE_AFTER_SECONDS = 24 * 60 * 60
FRESH_BRIEF_SECONDS = 2 * 60 * 60
MAX_MATERIAL_FACTS = 4_000
MAX_SERIALIZED_REFS = 8_000
MAX_SERIALIZED_ERRORS = 2_000
MAX_SERIALIZED_COVERAGE = 4_000
COVERAGE_FIELDS = ("status", "scanned_at", "query_scope")
_ITEM_TEXT_LIMITS = {"subject_key": 300, "title": 200, "why_now": 500, "next_action": 300}
_REF_LIMITS = {"source": 50, "id": 500, "label": 200}
_ERROR_LIMITS = {"source": 50, "message": 500}
_KEY_DOCUMENT_LIMITS = {"source": 50, "locator": 500, "title": 200, "purpose": 300}
KEY_DOCUMENT_FIELDS = frozenset(_KEY_DOCUMENT_LIMITS) | {"project"}
KEY_DOCUMENT_STATE_FIELDS = frozenset({"document_id", "added_at", "last_verified_at", "unreadable_since", "last_error"})
BACKUP_CONFIG_FIELDS = frozenset(
    {"provider", "account_email", "folder_id", "folder_url", "cadence_days"}
)
BACKUP_RECEIPT_FIELDS = frozenset(
    {
        "provider",
        "account_email",
        "folder_id",
        "database_file_id",
        "metadata_file_id",
        "snapshot_filename",
        "snapshot_created_at",
        "verified_at",
        "size_bytes",
        "sha256",
    }
)


class MerlinError(ValueError):
    def __init__(self, code: str, message: str, *, current_revision: int | None = None):
        super().__init__(message)
        self.code = code
        self.current_revision = current_revision


_ITEM_FIELDS = set(_ITEM_TEXT_LIMITS) | {"material_facts", "source_refs"}
PREPARED_CONTEXT_FIELDS = frozenset({
    "assessment_version", "eligibility_basis", "assessment_status", "essential_context",
    "decision_qualifiers", "next_action", "material_facts", "assessed_at", "source_refs",
    "source_versions",
})
PREPARATION_METADATA_FACT_KEYS = frozenset({
    "assessed_at", "observed_at", "source_refs", "source_versions", "evidence",
    "evidence_ids", "assessment_version", "assessment_status",
})


def empty_state() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "brief": None,
        "latest_attempt": None,
        "subjects": {},
        "key_documents": [],
        "key_documents_prompted_at": None,
        "user_config": {
            "canonical_meeting_content_source": None,
            "primary_work_system": None,
            "backup": None,
            "refresh_sources": None,
        },
        "backup_receipt": None,
    }


def decode_state(payload: str) -> dict:
    """Decode and validate one persisted brief payload, including legacy upgrades."""
    try:
        state = json.loads(payload)
        if not isinstance(state, dict) or state.get("schema_version") not in {
            1,
            2,
            3,
            4,
            SCHEMA_VERSION,
        }:
            raise ValueError("unsupported state schema")
        for field in ("brief", "latest_attempt", "subjects"):
            if field not in state:
                raise ValueError(f"missing {field}")
        if state["schema_version"] == 1:
            state = {
                **state,
                "schema_version": 2,
                "key_documents": [],
                "key_documents_prompted_at": None,
                "user_config": {"canonical_meeting_content_source": None},
            }
        if state["schema_version"] == 2:
            state = {
                **state,
                "schema_version": 3,
                "user_config": {
                    **state.get(
                        "user_config",
                        {"canonical_meeting_content_source": None},
                    ),
                    "backup": None,
                },
                "backup_receipt": None,
            }
        if state["schema_version"] == 3:
            state = {
                **state,
                "schema_version": 4,
                "user_config": {
                    **state["user_config"],
                    "primary_work_system": None,
                },
            }
        if state["schema_version"] == 4:
            state = {
                **state,
                "schema_version": SCHEMA_VERSION,
                "user_config": {
                    **state["user_config"],
                    "refresh_sources": None,
                },
            }
        for field in ("key_documents", "key_documents_prompted_at"):
            if field not in state:
                raise ValueError(f"missing {field}")
        if isinstance(state["key_documents"], list):
            for entry in state["key_documents"]:
                if isinstance(entry, dict):
                    entry.setdefault("unreadable_since", None)
                    entry.setdefault("last_error", None)
        validate_state_shape(state)
        return state
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise MerlinError("state_unreadable", "stored Merlin state cannot be read") from error


def validate_state_shape(state: dict) -> None:
    if not isinstance(state["subjects"], dict):
        raise ValueError("subjects must be an object")
    for subject, memory in state["subjects"].items():
        if not isinstance(subject, str) or not isinstance(memory, dict):
            raise ValueError("subject memory has an invalid shape")
        if not isinstance(memory.get("updated_at"), str) or not isinstance(memory.get("dispositions"), dict):
            raise ValueError("subject memory is incomplete")
        if "later_until" in memory:
            later_until = memory["later_until"]
            if not isinstance(later_until, str) or datetime.fromisoformat(later_until).tzinfo is None:
                raise ValueError("later_until must be a timezone-aware timestamp")
        if "working_record" in memory and (
            not isinstance(memory["working_record"], dict)
            or not isinstance(memory["working_record"].get("item_version"), str)
        ):
            raise ValueError("working_record has an invalid shape")
        if "prepared_context" in memory:
            derive_prepared_context(memory["prepared_context"])
        for disposition in memory["dispositions"].values():
            if not isinstance(disposition, dict) or not isinstance(disposition.get("state"), str):
                raise ValueError("disposition has an invalid shape")
    brief = state["brief"]
    if brief is not None:
        if not isinstance(brief, dict) or not isinstance(brief.get("generated_at"), str):
            raise ValueError("brief has an invalid shape")
        if not isinstance(brief.get("coverage"), dict) or not isinstance(brief.get("items"), list):
            raise ValueError("brief has an invalid shape")
        for item in brief["items"]:
            if not isinstance(item, dict) or not all(
                isinstance(item.get(field), str) for field in ("subject_key", "item_version", "item_id")
            ):
                raise ValueError("brief item has an invalid shape")
    attempt = state["latest_attempt"]
    if attempt is not None and (
        not isinstance(attempt, dict)
        or not isinstance(attempt.get("outcome"), str)
        or not isinstance(attempt.get("attempted_at"), str)
        or not isinstance(attempt.get("coverage"), dict)
    ):
        raise ValueError("latest_attempt has an invalid shape")
    documents = state["key_documents"]
    if not isinstance(documents, list) or len(documents) > MAX_KEY_DOCUMENTS:
        raise ValueError("key_documents has an invalid shape")
    seen_ids: set[str] = set()
    for entry in documents:
        if not isinstance(entry, dict) or set(entry) != KEY_DOCUMENT_FIELDS | KEY_DOCUMENT_STATE_FIELDS:
            raise ValueError("key document has an invalid shape")
        if not all(isinstance(entry[field], str) for field in ("document_id", "added_at", "last_verified_at")):
            raise ValueError("key document timestamps or id have an invalid shape")
        if any(
            entry[field] is not None and not isinstance(entry[field], str)
            for field in ("unreadable_since", "last_error")
        ):
            raise ValueError("key document staleness fields have an invalid shape")
        if entry["document_id"] in seen_ids:
            raise ValueError("duplicate key document id")
        seen_ids.add(entry["document_id"])
        derive_key_document({field: entry[field] for field in KEY_DOCUMENT_FIELDS})
    prompted = state["key_documents_prompted_at"]
    if prompted is not None and not isinstance(prompted, str):
        raise ValueError("key_documents_prompted_at has an invalid shape")
    validate_user_config(state.get("user_config"))
    validate_backup_receipt(state.get("backup_receipt"))


def validate_user_config(user_config: object) -> None:
    if not isinstance(user_config, dict) or set(user_config) != {
        "canonical_meeting_content_source",
        "primary_work_system",
        "backup",
        "refresh_sources",
    }:
        raise ValueError("user_config has an invalid shape")
    source = user_config["canonical_meeting_content_source"]
    if source is not None and source not in CANONICAL_MEETING_CONTENT_SOURCES:
        raise ValueError("canonical_meeting_content_source is unsupported")
    primary_work_system = user_config["primary_work_system"]
    if primary_work_system is not None and primary_work_system not in PRIMARY_WORK_SYSTEMS:
        raise ValueError("primary_work_system is unsupported")
    validate_refresh_sources(user_config["refresh_sources"])
    if not required_refresh_sources(user_config):
        raise ValueError("at least one refresh source is required")
    validate_backup_config(user_config["backup"])


def validate_refresh_sources(refresh_sources: object) -> None:
    if refresh_sources is None:
        return
    selectable = ", ".join(SELECTABLE_REFRESH_SOURCES)
    if not isinstance(refresh_sources, list):
        raise ValueError("refresh_sources must be a list or null")
    if any(source not in SELECTABLE_REFRESH_SOURCES for source in refresh_sources):
        raise ValueError(f"refresh_sources may contain only {selectable}")
    if len(set(refresh_sources)) != len(refresh_sources):
        raise ValueError("refresh_sources must not repeat a source")


def validate_backup_config(backup: object) -> None:
    if backup is None:
        return
    if not isinstance(backup, dict) or set(backup) != BACKUP_CONFIG_FIELDS:
        raise ValueError("backup config has an invalid shape")
    if backup["provider"] not in BACKUP_PROVIDERS:
        raise ValueError("backup provider is unsupported")
    for field in ("account_email", "folder_id", "folder_url"):
        if not isinstance(backup[field], str) or not backup[field] or len(backup[field]) > 500:
            raise ValueError(f"backup {field} is missing or too long")
    if "@" not in backup["account_email"]:
        raise ValueError("backup account_email is invalid")
    parsed = urlparse(backup["folder_url"])
    if (
        parsed.scheme != "https"
        or parsed.netloc != "drive.google.com"
        or f"/folders/{backup['folder_id']}" not in parsed.path
    ):
        raise ValueError("backup folder_url must be a Google Drive URL")
    cadence = backup["cadence_days"]
    if (
        not isinstance(cadence, int)
        or isinstance(cadence, bool)
        or not MIN_BACKUP_CADENCE_DAYS <= cadence <= MAX_BACKUP_CADENCE_DAYS
    ):
        raise ValueError("backup cadence_days is outside the supported range")


def validate_backup_receipt(receipt: object) -> None:
    if receipt is None:
        return
    if not isinstance(receipt, dict) or set(receipt) != BACKUP_RECEIPT_FIELDS:
        raise ValueError("backup receipt has an invalid shape")
    if receipt["provider"] not in BACKUP_PROVIDERS:
        raise ValueError("backup receipt provider is unsupported")
    for field in (
        "account_email",
        "folder_id",
        "database_file_id",
        "metadata_file_id",
        "snapshot_filename",
    ):
        if not isinstance(receipt[field], str) or not receipt[field] or len(receipt[field]) > 500:
            raise ValueError(f"backup receipt {field} is missing or too long")
    if "@" not in receipt["account_email"]:
        raise ValueError("backup receipt account_email is invalid")
    if receipt["database_file_id"] == receipt["metadata_file_id"]:
        raise ValueError("backup receipt file IDs must be distinct")
    filename = receipt["snapshot_filename"]
    if "/" in filename or "\\" in filename or not filename.endswith(".sqlite3"):
        raise ValueError("backup receipt snapshot_filename is invalid")
    size = receipt["size_bytes"]
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise ValueError("backup receipt size_bytes is invalid")
    digest = receipt["sha256"]
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("backup receipt sha256 is invalid")
    created_at = _parse_time(receipt["snapshot_created_at"])
    verified_at = _parse_time(receipt["verified_at"])
    if created_at > verified_at:
        raise ValueError("backup receipt predates its snapshot")


def derive_item(raw: dict) -> dict:
    if not isinstance(raw, dict) or set(raw) != _ITEM_FIELDS:
        raise MerlinError("invalid_item", "items must contain only approved item fields")
    if any(not isinstance(raw[field], str) or not raw[field] or len(raw[field]) > limit
           for field, limit in _ITEM_TEXT_LIMITS.items()):
        raise MerlinError("invalid_item", "item text fields are missing or exceed their limits")
    if not isinstance(raw["material_facts"], dict) or not isinstance(raw["source_refs"], list):
        raise MerlinError("invalid_item", "material_facts and source_refs have invalid types")
    try:
        material_facts = _json(raw["material_facts"])
    except (TypeError, ValueError) as error:
        raise MerlinError("invalid_item", "material_facts must be JSON data") from error
    if len(material_facts) > MAX_MATERIAL_FACTS:
        raise MerlinError("invalid_item", "material_facts exceeds its serialized limit")
    validate_source_refs(raw["source_refs"])
    item_version = sha256(material_facts.encode()).hexdigest()[:12]
    item_id = sha256(f"{raw['subject_key']}:{item_version}".encode()).hexdigest()[:16]
    return {**deepcopy(raw), "item_version": item_version, "item_id": item_id}


def derive_prepared_context(raw: object) -> dict:
    """Validate the bounded, evidence-only preparation record kept per subject."""
    if not isinstance(raw, dict) or set(raw) != PREPARED_CONTEXT_FIELDS:
        raise MerlinError("invalid_prepared_context", "prepared context must contain only its required fields")
    if raw["assessment_version"] != "issue-preparation/v1":
        raise MerlinError("invalid_prepared_context", "assessment_version is unsupported")
    if not isinstance(raw["eligibility_basis"], str) or raw["eligibility_basis"] not in {"assigned_to_user", "unassigned_active_project"}:
        raise MerlinError("invalid_prepared_context", "eligibility_basis is unsupported")
    status = raw["assessment_status"]
    if not isinstance(status, str) or status not in {"ready", "blocked", "insufficient_evidence", "no_remaining_work"}:
        raise MerlinError("invalid_prepared_context", "assessment_status is unsupported")
    if not isinstance(raw["essential_context"], str) or len(raw["essential_context"]) > MAX_CONTEXT:
        raise MerlinError("invalid_prepared_context", "essential_context exceeds its limit")
    qualifiers = raw["decision_qualifiers"]
    if not isinstance(qualifiers, list) or len(qualifiers) > 5 or any(
        not isinstance(value, str) or len(value) > 200 for value in qualifiers
    ):
        raise MerlinError("invalid_prepared_context", "decision_qualifiers exceed their limit")
    next_action = raw["next_action"]
    if next_action is not None and (not isinstance(next_action, str) or len(next_action) > MAX_NEXT_ACTION):
        raise MerlinError("invalid_prepared_context", "next_action exceeds its limit")
    if status == "ready" and not next_action:
        raise MerlinError("invalid_prepared_context", "ready preparation requires a next_action")
    if status == "no_remaining_work" and next_action is not None:
        raise MerlinError("invalid_prepared_context", "completed preparation cannot offer a current action")
    facts = raw["material_facts"]
    if not isinstance(facts, dict) or PREPARATION_METADATA_FACT_KEYS & set(facts):
        raise MerlinError("invalid_prepared_context", "material_facts contains unsupported metadata")
    try:
        if len(_json(facts)) > MAX_MATERIAL_FACTS:
            raise ValueError("material_facts exceeds its serialized limit")
    except (TypeError, ValueError) as error:
        raise MerlinError("invalid_prepared_context", "material_facts must be bounded JSON data") from error
    try:
        _parse_time(raw["assessed_at"])
    except (TypeError, ValueError) as error:
        raise MerlinError("invalid_prepared_context", "assessed_at must be timezone-aware ISO time") from error
    try:
        validate_source_refs(raw["source_refs"], "invalid_prepared_context")
    except MerlinError:
        raise
    versions = raw["source_versions"]
    valid_versions = isinstance(versions, list) and len(versions) <= MAX_SOURCE_REFS
    valid_versions = valid_versions and all(
        isinstance(version, dict)
        and set(version) == {"source", "id", "version"}
        and isinstance(version["source"], str) and 0 < len(version["source"]) <= _REF_LIMITS["source"]
        and isinstance(version["id"], str) and 0 < len(version["id"]) <= _REF_LIMITS["id"]
        and isinstance(version["version"], str) and 0 < len(version["version"]) <= 200
        for version in versions
    )
    ref_identities = [(ref["source"], ref["id"]) for ref in raw["source_refs"]]
    version_identities = [(version["source"], version["id"]) for version in versions] if valid_versions else []
    if not valid_versions or len(set(ref_identities)) != len(ref_identities) or len(set(version_identities)) != len(version_identities) or set(ref_identities) != set(version_identities):
        raise MerlinError("invalid_prepared_context", "source_versions must uniquely match source_refs")
    if status in {"ready", "no_remaining_work"} and not raw["source_refs"]:
        raise MerlinError("invalid_prepared_context", "this assessment requires source references and versions")
    return deepcopy(raw)


def derive_key_document(raw: dict) -> dict:
    if not isinstance(raw, dict) or not set(_KEY_DOCUMENT_LIMITS) <= set(raw) <= KEY_DOCUMENT_FIELDS:
        raise MerlinError("invalid_key_document", "key document must contain source, locator, title, purpose, and optional project")
    for field, limit in _KEY_DOCUMENT_LIMITS.items():
        value = raw[field]
        if not isinstance(value, str) or not value or len(value) > limit:
            raise MerlinError("invalid_key_document", f"{field} is missing or exceeds {limit} characters")
    project = raw.get("project")
    if project is not None and (not isinstance(project, str) or not project or len(project) > 200):
        raise MerlinError("invalid_key_document", "project must be null or a non-empty string of at most 200 characters")
    document_id = sha256(f"{raw['source']}:{raw['locator']}".encode()).hexdigest()[:16]
    return {
        "source": raw["source"],
        "locator": raw["locator"],
        "title": raw["title"],
        "purpose": raw["purpose"],
        "project": project,
        "document_id": document_id,
    }


def validate_source_refs(source_refs: object, code: str = "invalid_source_ref") -> None:
    _validate_concise_records(
        source_refs, _REF_LIMITS, MAX_SOURCE_REFS, MAX_SERIALIZED_REFS, code, optional={"label"}
    )


def validate_refresh_errors(errors: object) -> None:
    _validate_concise_records(errors, _ERROR_LIMITS, MAX_REFRESH_SOURCES, MAX_SERIALIZED_ERRORS, "invalid_refresh_errors")


def _validate_concise_records(records, limits, max_count, max_serialized, code, optional=frozenset()) -> None:
    required = set(limits) - set(optional)
    valid = isinstance(records, list) and len(records) <= max_count
    valid = valid and all(
        isinstance(record, dict)
        and required <= set(record) <= set(limits)
        and all(isinstance(value, str) and value and len(value) <= limits[field] for field, value in record.items())
        for record in records
    )
    valid = valid and len(_json(records)) <= max_serialized
    if not valid:
        raise MerlinError(code, "records contain unapproved fields or exceed their limits")


def required_refresh_sources(user_config: dict) -> tuple[str, ...]:
    """Return the sources a refresh must cover; null refresh_sources means all three."""
    configured = user_config["refresh_sources"]
    if configured is None:
        configured = SELECTABLE_REFRESH_SOURCES
    if user_config["primary_work_system"] == "linear":
        return ("linear", *configured)
    return tuple(configured)


def validate_coverage(coverage: object, outcome: str, user_config: dict) -> None:
    """Bound coverage before it is stored; only a successful refresh must be complete."""
    if not isinstance(coverage, dict) or not set(coverage) <= set(KNOWN_REFRESH_SOURCES):
        raise MerlinError(
            "invalid_coverage",
            f"coverage must be an object keyed only by {', '.join(KNOWN_REFRESH_SOURCES)}",
        )
    if any(
        not isinstance(receipt, dict)
        or not set(receipt) <= set(COVERAGE_FIELDS)
        or not all(isinstance(value, str) for value in receipt.values())
        for receipt in coverage.values()
    ):
        raise MerlinError(
            "invalid_coverage",
            f"each coverage source may contain only text values for {', '.join(COVERAGE_FIELDS)}",
        )
    if len(_json(coverage)) > MAX_SERIALIZED_COVERAGE:
        raise MerlinError(
            "invalid_coverage",
            f"coverage exceeds {MAX_SERIALIZED_COVERAGE} serialized characters",
        )
    if outcome == "success":
        _require_complete_coverage(coverage, user_config)


def _require_complete_coverage(coverage: dict, user_config: dict) -> None:
    required_sources = required_refresh_sources(user_config)
    if not isinstance(coverage, dict) or set(coverage) != set(required_sources):
        required = ", ".join(source.title() for source in required_sources)
        raise MerlinError("incomplete_coverage", f"coverage must include exactly {required}")
    if any(
        not isinstance(coverage[source], dict) or coverage[source].get("status") != "success"
        for source in required_sources
    ):
        raise MerlinError("incomplete_coverage", "all required sources must succeed")


def project_state(revision: int, state: dict, now: datetime, scope: str, item_id: str | None) -> dict:
    now = _utc(now)
    brief = deepcopy(state["brief"])
    latest_attempt = deepcopy(state["latest_attempt"])
    visible_items = []
    if brief:
        brief.update(brief_freshness(brief["generated_at"], now))
        for item in brief["items"]:
            memory = state["subjects"].get(item["subject_key"], {})
            later_until = memory.get("later_until")
            if later_until and now < _parse_time(later_until):
                continue
            disposition = memory.get("dispositions", {}).get(item["item_version"])
            if disposition and disposition["state"] in {"done", "dismissed"}:
                continue
            visible_items.append(deepcopy(item))
    projection = {
        "revision": revision,
        "brief": brief,
        "latest_attempt": latest_attempt,
        "visible_items": visible_items,
        "user_config": deepcopy(state["user_config"]),
        "backup_status": project_backup_status(
            state["user_config"]["backup"],
            state.get("backup_receipt"),
            now,
        ),
        "all_clear": not visible_items and _is_all_clear(
            latest_attempt,
            now,
            state["user_config"],
        ),
    }
    if scope != "item":
        projection["key_documents"] = deepcopy(state.get("key_documents", []))
        projection["key_documents_prompted_at"] = state.get("key_documents_prompted_at")
    if scope == "item" and item_id:
        item = next((entry for entry in brief["items"] if entry["item_id"] == item_id), None) if brief else None
        if item:
            record = state["subjects"].get(item["subject_key"], {}).get("working_record")
            if record:
                projection["working_record"] = {
                    **deepcopy(record),
                    "label": "current_context" if record["item_version"] == item["item_version"] else "previous_context",
                }
            prepared = state["subjects"].get(item["subject_key"], {}).get("prepared_context")
            if prepared:
                projection["prepared_context"] = deepcopy(prepared)
                projection["preparation_time_expired"] = now >= _parse_time(prepared["assessed_at"]) + timedelta(hours=4)
    return projection


def brief_freshness(generated_at: str, now: datetime) -> dict:
    """Age the brief from when it was generated; a newer failed attempt does not refresh it."""
    age = _utc(now) - _parse_time(generated_at)
    if age <= timedelta(seconds=FRESH_BRIEF_SECONDS):
        freshness = "fresh"
    elif age <= timedelta(seconds=STALE_AFTER_SECONDS):
        freshness = "aging"
    else:
        freshness = "stale"
    return {"age_minutes": max(0, int(age.total_seconds() // 60)), "freshness": freshness}


def project_backup_status(
    backup_config: dict | None,
    receipt: dict | None,
    now: datetime,
) -> dict:
    now = _utc(now)
    if backup_config is None:
        return {
            "configured": False,
            "due": False,
            "reason": "not_configured",
            "last_successful_at": None,
            "next_due_at": None,
            "receipt": None,
        }
    if receipt is None:
        return {
            "configured": True,
            "due": True,
            "reason": "never_backed_up",
            "last_successful_at": None,
            "next_due_at": None,
            "receipt": None,
        }
    destination_matches = all(
        receipt[field] == backup_config[field]
        for field in ("provider", "account_email", "folder_id")
    )
    if not destination_matches:
        return {
            "configured": True,
            "due": True,
            "reason": "destination_changed",
            "last_successful_at": receipt["verified_at"],
            "next_due_at": None,
            "receipt": deepcopy(receipt),
        }
    next_due = _parse_time(receipt["verified_at"]) + timedelta(
        days=backup_config["cadence_days"]
    )
    due = now >= next_due
    return {
        "configured": True,
        "due": due,
        "reason": "overdue" if due else "current",
        "last_successful_at": receipt["verified_at"],
        "next_due_at": timestamp(next_due),
        "receipt": deepcopy(receipt),
    }


def _is_all_clear(
    latest_attempt: dict | None,
    now: datetime,
    user_config: dict,
) -> bool:
    if not latest_attempt or latest_attempt.get("outcome") != "success":
        return False
    try:
        # Coverage stored before the write limits existed still counts toward all clear.
        _require_complete_coverage(latest_attempt["coverage"], user_config)
        age = now - _parse_time(latest_attempt["attempted_at"])
        return timedelta(0) <= age <= timedelta(seconds=STALE_AFTER_SECONDS)
    except (KeyError, MerlinError, ValueError):
        return False


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise MerlinError("invalid_time", "timestamps must be datetime values")
    if value.tzinfo is None:
        raise MerlinError("invalid_time", "timestamps must include a timezone")
    return value.astimezone(timezone.utc)


def timestamp(value: datetime) -> str:
    return _utc(value).isoformat()


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return _utc(parsed)


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
