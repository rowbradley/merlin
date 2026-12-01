"""SQLite-backed, revision-checked Merlin state operations."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from typing import Callable

from .database import initialize_database, secure_existing_database, snapshot_before_payload_upgrade
from .schema import (
    CANONICAL_MEETING_CONTENT_SOURCES, MAX_CONTEXT, MAX_DECISION, MAX_ITEMS, MAX_KEY_DOCUMENT_ERROR, MAX_KEY_DOCUMENTS,
    MAX_NEXT_ACTION, MAX_SUBJECTS, MerlinError, decode_state, derive_item, derive_prepared_context,
    PRIMARY_WORK_SYSTEMS, SCHEMA_VERSION, derive_key_document, empty_state, project_state, timestamp,
    required_refresh_sources, validate_backup_config, validate_backup_receipt, validate_coverage,
    validate_refresh_errors, validate_refresh_sources, validate_source_refs,
)


_UNSET = object()
MAX_ATTEMPT_CLOCK_SKEW = timedelta(minutes=5)


def default_database_path() -> Path:
    directory = Path(os.environ.get("MERLIN_STATE_DIR", "~/.merlin")).expanduser()
    return directory / "merlin.sqlite3"


class MerlinStore:
    def __init__(self, database_path: str | Path | None = None):
        self.database_path = Path(database_path or default_database_path())
        initialize_database(self.database_path)
        with self._connection() as connection:
            row = connection.execute("SELECT 1 FROM merlin_state WHERE singleton = 1").fetchone()
            if row is None:
                connection.execute(
                    "INSERT OR IGNORE INTO merlin_state(singleton, revision, payload) VALUES (1, 0, ?)",
                    (json.dumps(empty_state(), separators=(",", ":")),),
                )

    def read(self, scope: str = "brief", item_id: str | None = None, now: datetime | None = None) -> dict:
        with self._connection() as connection:
            row = connection.execute("SELECT revision, payload FROM merlin_state WHERE singleton = 1").fetchone()
        revision, state = (0, empty_state()) if row is None else (row[0], self._decode(row[1]))
        return project_state(revision, state, now or datetime.now(timezone.utc), scope, item_id)

    def commit_refresh(
        self,
        base_revision: int,
        outcome: str,
        attempted_at: datetime,
        coverage: dict,
        items: list[dict] | None = None,
        errors: list[dict] | None = None,
    ) -> dict:
        if outcome not in {"success", "failure"}:
            raise MerlinError("invalid_outcome", "outcome must be success or failure")
        if outcome == "success" and errors:
            raise MerlinError("invalid_refresh_errors", "successful refreshes cannot include errors")
        attempted = timestamp(attempted_at)
        if attempted_at > datetime.now(timezone.utc) + MAX_ATTEMPT_CLOCK_SKEW:
            raise MerlinError("invalid_time", "attempted_at is more than five minutes in the future")
        if outcome == "success":
            derived_items = [derive_item(item) for item in items or []]
            if len(derived_items) > MAX_ITEMS:
                raise MerlinError("too_many_items", "a brief may contain at most six items")
            if len({item["item_id"] for item in derived_items}) != len(derived_items):
                raise MerlinError("duplicate_item", "each item needs a distinct subject_key or material_facts")
        else:
            validate_refresh_errors(errors or [])
            derived_items = []

        def update(state: dict) -> None:
            validate_coverage(coverage, outcome, state["user_config"])
            state["latest_attempt"] = {
                "outcome": outcome,
                "attempted_at": attempted,
                "coverage": deepcopy(coverage),
                "errors": deepcopy(errors or []),
            }
            if outcome == "success":
                for item in derived_items:
                    self._validate_key_document_refs(state, item["source_refs"])
                state["brief"] = {
                    "generated_at": attempted,
                    "coverage": deepcopy(coverage),
                    "items": derived_items,
                }
                for item in derived_items:
                    memory = state["subjects"].setdefault(item["subject_key"], {"dispositions": {}})
                    memory["updated_at"] = attempted
                self._prune_subjects(state, forget_finished=True)

        return self._write(base_revision, update, attempted_at)

    def set_item_state(
        self,
        base_revision: int,
        item_id: str,
        state: str,
        later_until: datetime | None = None,
    ) -> dict:
        normalized = "dismissed" if state == "dismiss" else state
        if normalized not in {"done", "dismissed", "later"}:
            raise MerlinError("invalid_item_state", "state must be done, later, or dismissed")
        now = datetime.now(timezone.utc)
        until = timestamp(later_until) if later_until else None
        if normalized == "later" and (until is None or later_until <= now):
            raise MerlinError("invalid_item_state", "later_until must be a future timestamp")
        if normalized != "later" and later_until is not None:
            raise MerlinError("invalid_item_state", "later_until applies only to later")

        def update(payload: dict) -> None:
            item = self._current_item(payload, item_id)
            memory = payload["subjects"].setdefault(item["subject_key"], {"dispositions": {}})
            memory["updated_at"] = timestamp(now)
            if normalized == "later":
                memory["later_until"] = until
            else:
                memory.setdefault("dispositions", {})[item["item_version"]] = {
                    "state": normalized,
                    "updated_at": timestamp(now),
                }
            self._prune_subjects(payload)

        return self._write(base_revision, update, now, scope="item", item_id=item_id)

    def save_working_record(
        self,
        base_revision: int,
        item_id: str,
        essential_context: str,
        decision: str,
        next_action: str,
        source_refs: list[dict],
    ) -> dict:
        self._validate_working_record(essential_context, decision, next_action, source_refs)
        now = datetime.now(timezone.utc)

        def update(payload: dict) -> None:
            item = self._current_item(payload, item_id)
            self._validate_key_document_refs(payload, source_refs)
            memory = payload["subjects"].setdefault(item["subject_key"], {"dispositions": {}})
            memory["updated_at"] = timestamp(now)
            memory["working_record"] = {
                "item_version": item["item_version"],
                "essential_context": essential_context,
                "decision": decision,
                "next_action": next_action,
                "source_refs": deepcopy(source_refs),
                "updated_at": timestamp(now),
            }
            self._prune_subjects(payload)

        return self._write(base_revision, update, now, scope="item", item_id=item_id)

    def save_prepared_context(self, base_revision: int, subject_key: str, context: dict) -> dict:
        """Save bounded issue preparation without changing the current brief or human records."""
        if not isinstance(subject_key, str) or not subject_key or len(subject_key) > 300:
            raise MerlinError("invalid_prepared_context", "subject_key is missing or exceeds its limit")
        now = datetime.now(timezone.utc)
        prepared = derive_prepared_context(context)
        if _parse_timestamp(prepared["assessed_at"]) > now:
            raise MerlinError("invalid_prepared_context", "assessed_at cannot be in the future")

        def update(payload: dict) -> None:
            self._validate_key_document_refs(payload, prepared["source_refs"])
            memory = payload["subjects"].setdefault(subject_key, {"dispositions": {}})
            existing = memory.get("prepared_context")
            if existing and _parse_timestamp(existing["assessed_at"]) > _parse_timestamp(prepared["assessed_at"]):
                raise MerlinError("stale_preparation", "prepared context is older than the saved assessment")
            memory["updated_at"] = prepared["assessed_at"]
            memory["prepared_context"] = deepcopy(prepared)
            self._prune_subjects(payload, preserve={subject_key})

        return self._write(
            base_revision,
            update,
            now,
            projection=lambda revision, payload: self._preparation_projection(
                revision, payload, subject_key, now
            ),
        )

    def read_preparation(
        self,
        subject_key: str | None = None,
        offset: int = 0,
        now: datetime | None = None,
    ) -> dict:
        if subject_key is not None and (not isinstance(subject_key, str) or not subject_key or len(subject_key) > 300):
            raise MerlinError("invalid_prepared_context", "subject_key is missing or exceeds its limit")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise MerlinError("invalid_prepared_context", "offset must be a non-negative integer")
        observed_at = now or datetime.now(timezone.utc)
        with self._connection() as connection:
            row = connection.execute("SELECT revision, payload FROM merlin_state WHERE singleton = 1").fetchone()
        revision, payload = (0, empty_state()) if row is None else (row[0], self._decode(row[1]))
        if subject_key is not None:
            return self._preparation_projection(revision, payload, subject_key, observed_at)
        prepared = []
        for key, memory in payload["subjects"].items():
            context = memory.get("prepared_context")
            if context:
                prepared.append((key, context))
        prepared.sort(key=lambda entry: entry[0])
        prepared.sort(key=lambda entry: _parse_timestamp(entry[1]["assessed_at"]), reverse=True)
        page = prepared[offset:offset + 10]
        return {
            "revision": revision,
            "prepared_items": [
                {
                    "subject_key": key,
                    "assessment_status": context["assessment_status"],
                    "eligibility_basis": context["eligibility_basis"],
                    "next_action": context["next_action"],
                    "assessed_at": context["assessed_at"],
                    "time_expired": _preparation_expired(context, observed_at),
                }
                for key, context in page
            ],
            "offset": offset,
            "overflow_count": max(0, len(prepared) - offset - len(page)),
        }

    def set_key_document(
        self,
        base_revision: int,
        action: str,
        document: dict | None = None,
        document_id: str | None = None,
    ) -> dict:
        if action not in {"add", "update", "remove"}:
            raise MerlinError("invalid_key_document_action", "action must be add, update, or remove")
        if action in {"add", "update"} and document is None:
            raise MerlinError("invalid_key_document", "document is required for add and update")
        if action in {"update", "remove"} and not isinstance(document_id, str):
            raise MerlinError("invalid_key_document", "document_id is required for update and remove")
        derived = derive_key_document(document) if document is not None else None
        now = datetime.now(timezone.utc)

        def update(payload: dict) -> None:
            documents = payload["key_documents"]
            existing = next((entry for entry in documents if entry["document_id"] == document_id), None)
            if action == "add":
                if any(entry["document_id"] == derived["document_id"] for entry in documents):
                    raise MerlinError("duplicate_key_document", "a key document with this source and locator already exists")
                if len(documents) >= MAX_KEY_DOCUMENTS:
                    raise MerlinError("key_documents_full", f"at most {MAX_KEY_DOCUMENTS} key documents are allowed")
                documents.append({
                    **derived,
                    "added_at": timestamp(now),
                    "last_verified_at": timestamp(now),
                    "unreadable_since": None,
                    "last_error": None,
                })
                return
            if existing is None:
                raise MerlinError("unknown_key_document", "no key document has this document_id")
            if action == "remove":
                documents.remove(existing)
                return
            if derived["document_id"] != document_id:
                raise MerlinError("invalid_key_document", "source and locator cannot change; remove and add instead")
            existing.update(
                title=derived["title"],
                purpose=derived["purpose"],
                project=derived["project"],
                last_verified_at=timestamp(now),
            )

        return self._write(base_revision, update, now)

    def set_user_config(
        self,
        base_revision: int,
        canonical_meeting_content_source: str | None | object = _UNSET,
        primary_work_system: str | None | object = _UNSET,
        backup: dict | None | object = _UNSET,
        refresh_sources: list[str] | None | object = _UNSET,
    ) -> dict:
        if (
            canonical_meeting_content_source is _UNSET
            and primary_work_system is _UNSET
            and backup is _UNSET
            and refresh_sources is _UNSET
        ):
            raise MerlinError("invalid_user_config", "at least one user config field is required")
        if (
            canonical_meeting_content_source is not _UNSET
            and canonical_meeting_content_source is not None
            and canonical_meeting_content_source not in CANONICAL_MEETING_CONTENT_SOURCES
        ):
            raise MerlinError(
                "invalid_user_config",
                "canonical_meeting_content_source must be granola, zoom, or null",
            )
        if (
            primary_work_system is not _UNSET
            and primary_work_system is not None
            and primary_work_system not in PRIMARY_WORK_SYSTEMS
        ):
            raise MerlinError(
                "invalid_user_config",
                "primary_work_system must be linear, none, or null",
            )
        if backup is not _UNSET:
            try:
                validate_backup_config(backup)
            except ValueError as error:
                raise MerlinError("invalid_user_config", str(error)) from error
        if refresh_sources is not _UNSET:
            try:
                validate_refresh_sources(refresh_sources)
            except ValueError as error:
                raise MerlinError("invalid_user_config", str(error)) from error
        now = datetime.now(timezone.utc)

        def update(payload: dict) -> None:
            if canonical_meeting_content_source is not _UNSET:
                payload["user_config"][
                    "canonical_meeting_content_source"
                ] = canonical_meeting_content_source
            if primary_work_system is not _UNSET:
                payload["user_config"]["primary_work_system"] = primary_work_system
            if backup is not _UNSET:
                payload["user_config"]["backup"] = deepcopy(backup)
            if refresh_sources is not _UNSET:
                payload["user_config"]["refresh_sources"] = deepcopy(refresh_sources)
            if not required_refresh_sources(payload["user_config"]):
                raise MerlinError(
                    "no_refresh_sources",
                    "refresh needs at least one source: include calendar, gmail, or slack in "
                    "refresh_sources, or set primary_work_system to linear",
                )

        return self._write(base_revision, update, now)

    def record_backup_receipt(
        self,
        base_revision: int,
        *,
        provider: str,
        account_email: str,
        folder_id: str,
        database_file_id: str,
        metadata_file_id: str,
        snapshot_filename: str,
        snapshot_created_at: datetime,
        size_bytes: int,
        sha256: str,
        now: datetime | None = None,
    ) -> dict:
        verified_at = now or datetime.now(timezone.utc)
        receipt = {
            "provider": provider,
            "account_email": account_email,
            "folder_id": folder_id,
            "database_file_id": database_file_id,
            "metadata_file_id": metadata_file_id,
            "snapshot_filename": snapshot_filename,
            "snapshot_created_at": timestamp(snapshot_created_at),
            "verified_at": timestamp(verified_at),
            "size_bytes": size_bytes,
            "sha256": sha256,
        }
        try:
            validate_backup_receipt(receipt)
        except ValueError as error:
            raise MerlinError("invalid_backup_receipt", str(error)) from error

        def update(payload: dict) -> None:
            configured = payload["user_config"]["backup"]
            if configured is None:
                raise MerlinError(
                    "backup_not_configured",
                    "configure a backup destination before recording a receipt",
                )
            if any(
                configured[field] != receipt[field]
                for field in ("provider", "account_email", "folder_id")
            ):
                raise MerlinError(
                    "backup_destination_mismatch",
                    "the receipt does not match the configured backup destination",
                )
            payload["backup_receipt"] = receipt

        return self._write(base_revision, update, verified_at)

    def mark_key_documents_prompted(self, base_revision: int) -> dict:
        now = datetime.now(timezone.utc)

        def update(payload: dict) -> None:
            if payload["key_documents_prompted_at"] is None:
                payload["key_documents_prompted_at"] = timestamp(now)

        return self._write(base_revision, update, now)

    def verify_key_documents(self, base_revision: int, results: list[dict]) -> dict:
        checked = self._validate_verification_results(results)
        now = datetime.now(timezone.utc)

        def update(payload: dict) -> None:
            by_id = {entry["document_id"]: entry for entry in payload["key_documents"]}
            for result in checked:
                entry = by_id.get(result["document_id"])
                if entry is None:
                    raise MerlinError("unknown_key_document", "no key document has this document_id")
                if result["status"] == "readable":
                    entry["last_verified_at"] = timestamp(now)
                    entry["unreadable_since"] = None
                    entry["last_error"] = None
                    if result.get("title"):
                        entry["title"] = result["title"]
                else:
                    if entry["unreadable_since"] is None:
                        entry["unreadable_since"] = timestamp(now)
                    entry["last_error"] = result.get("error") or "Merlin could not read this document."

        return self._write(base_revision, update, now)

    @staticmethod
    def _validate_verification_results(results: object) -> list[dict]:
        if not isinstance(results, list) or not results or len(results) > MAX_KEY_DOCUMENTS:
            raise MerlinError("invalid_key_document", "results must list between 1 and 10 key documents")
        seen: set[str] = set()
        for result in results:
            if not isinstance(result, dict) or not {"document_id", "status"} <= set(result) <= {"document_id", "status", "title", "error"}:
                raise MerlinError("invalid_key_document", "each result needs document_id and status, with optional title and error")
            if not isinstance(result["document_id"], str) or result["status"] not in {"readable", "unreadable"}:
                raise MerlinError("invalid_key_document", "status must be readable or unreadable")
            if result["document_id"] in seen:
                raise MerlinError("invalid_key_document", "each document_id may appear once per verification")
            seen.add(result["document_id"])
            title = result.get("title")
            if title is not None and (not isinstance(title, str) or not title or len(title) > 200):
                raise MerlinError("invalid_key_document", "title must be a non-empty string of at most 200 characters")
            error = result.get("error")
            if error is not None and (not isinstance(error, str) or len(error) > MAX_KEY_DOCUMENT_ERROR):
                raise MerlinError("invalid_key_document", f"error must be at most {MAX_KEY_DOCUMENT_ERROR} characters")
        return results

    @staticmethod
    def _validate_key_document_refs(payload: dict, source_refs: list[dict]) -> None:
        known = {entry["document_id"] for entry in payload["key_documents"]}
        for ref in source_refs:
            if ref.get("source") == "key_document" and ref.get("id") not in known:
                raise MerlinError("unknown_key_document", "a key_document source reference must match a saved key document")

    def _write(
        self,
        base_revision: int,
        update: Callable[[dict], None],
        now: datetime,
        *,
        scope: str = "brief",
        item_id: str | None = None,
        projection: Callable[[int, dict], dict] | None = None,
    ) -> dict:
        connection = self._connection()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision, payload FROM merlin_state WHERE singleton = 1").fetchone()
            revision, payload = (0, empty_state()) if row is None else (row[0], self._decode(row[1]))
            if base_revision != revision:
                raise MerlinError("revision_conflict", "state changed; reload before writing", current_revision=revision)
            update(payload)
            if row is not None and json.loads(row[1])["schema_version"] != SCHEMA_VERSION:
                snapshot_before_payload_upgrade(self.database_path)
            next_revision = revision + 1
            encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
            connection.execute(
                "INSERT INTO merlin_state(singleton, revision, payload) VALUES (1, ?, ?) "
                "ON CONFLICT(singleton) DO UPDATE SET revision = excluded.revision, payload = excluded.payload",
                (next_revision, encoded),
            )
            connection.commit()
            if projection:
                return projection(next_revision, payload)
            return project_state(next_revision, payload, now, scope, item_id)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _connection(self) -> sqlite3.Connection:
        secure_existing_database(self.database_path)
        connection = sqlite3.connect(self.database_path)
        return connection

    @staticmethod
    def _decode(payload: str) -> dict:
        return decode_state(payload)

    @staticmethod
    def _current_item(payload: dict, item_id: str) -> dict:
        brief = payload.get("brief")
        if not brief:
            raise MerlinError("unknown_item", "item is not in the current brief")
        for item in brief["items"]:
            if item["item_id"] == item_id:
                return item
        raise MerlinError("unknown_item", "item is not in the current brief")

    @staticmethod
    def _validate_working_record(context: str, decision: str, next_action: str, source_refs: list[dict]) -> None:
        validate_source_refs(source_refs, "invalid_working_record")
        valid = (
            isinstance(context, str)
            and len(context) <= MAX_CONTEXT
            and isinstance(decision, str)
            and len(decision) <= MAX_DECISION
            and isinstance(next_action, str)
            and len(next_action) <= MAX_NEXT_ACTION
        )
        if not valid:
            raise MerlinError("invalid_working_record", "essential_context, decision, next_action, or source_refs exceeds its limit")

    @staticmethod
    def _prune_subjects(
        payload: dict, preserve: set[str] | None = None, *, forget_finished: bool = False
    ) -> None:
        """Only a refresh may forget finished subjects; other writes report full memory instead."""
        subjects = payload["subjects"]
        preserve = preserve or set()
        # A refresh's attempted_at is caller-supplied, so it cannot decide whether a snooze has ended.
        now = datetime.now(timezone.utc)
        while len(subjects) > MAX_SUBJECTS:
            current = {
                item["subject_key"] for item in (payload.get("brief") or {}).get("items", [])
            }
            evictable = [
                key for key, memory in subjects.items()
                if key not in current and key not in preserve
                and not (memory.get("later_until") and _parse_timestamp(memory["later_until"]) > now)
                and (forget_finished or _eviction_rank(memory) == 0)
            ]
            if not evictable:
                raise MerlinError("subject_memory_full", "subject memory is full of protected records")
            first_to_evict = min(
                evictable,
                key=lambda key: (
                    _eviction_rank(subjects[key]),
                    _parse_timestamp(subjects[key]["updated_at"])
                    if subjects[key].get("updated_at") else datetime.min.replace(tzinfo=timezone.utc),
                ),
            )
            del subjects[first_to_evict]

    @staticmethod
    def _preparation_projection(revision: int, payload: dict, subject_key: str, now: datetime) -> dict:
        memory = payload["subjects"].get(subject_key, {})
        context = memory.get("prepared_context")
        current_item = next(
            (item for item in (payload.get("brief") or {}).get("items", []) if item["subject_key"] == subject_key),
            None,
        )
        item_version = _prepared_item_version(context) if context else (
            current_item["item_version"] if current_item else None
        )
        dispositions = memory.get("dispositions", {})
        disposition = dispositions.get(item_version) if item_version else None
        return {
            "revision": revision,
            "subject_key": subject_key,
            "prepared_context": deepcopy(context) if context else None,
            "time_expired": _preparation_expired(context, now) if context else None,
            "current_item": deepcopy(current_item) if current_item else None,
            "working_record": deepcopy(memory.get("working_record")) if memory.get("working_record") else None,
            "disposition": deepcopy(disposition) if disposition else None,
            "has_prior_disposition": any(
                record.get("state") in {"done", "dismissed"}
                for record in dispositions.values() if isinstance(record, dict)
            ),
            "later_until": memory.get("later_until"),
        }


def _eviction_rank(memory: dict) -> int:
    """Lower ranks are forgotten first; a subject ranks by the most valuable record it carries."""
    if memory.get("working_record"):
        return 3
    if memory.get("dispositions"):
        return 2
    if memory.get("later_until"):
        return 1
    return 0


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def _preparation_expired(context: dict, now: datetime) -> bool:
    return now.astimezone(timezone.utc) >= _parse_timestamp(context["assessed_at"]) + timedelta(hours=4)


def _prepared_item_version(context: dict) -> str:
    material_facts = json.dumps(
        context["material_facts"], sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    )
    return sha256(material_facts.encode()).hexdigest()[:12]
