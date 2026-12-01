#!/usr/bin/env python3
"""Inspect and update Merlin through the selected host's plugin manager."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from typing import Protocol


PLUGIN_NAME = "merlin"
GIT_MARKETPLACE = "merlin"
GIT_PLUGIN_ID = f"{PLUGIN_NAME}@{GIT_MARKETPLACE}"
VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
NOTICE_SCHEMA = """
CREATE TABLE IF NOT EXISTS merlin_update_notices (
  host TEXT PRIMARY KEY,
  next_check_after TEXT,
  last_notified_version TEXT,
  next_notice_after TEXT
)
"""


class UpdaterError(RuntimeError):
    """A host command, source, or readback could not be verified."""


@dataclass(frozen=True)
class UpdateStatus:
    activation: str
    available_version: str
    host: str
    installed_version: str
    marketplace: str
    plugin_id: str
    source_type: str
    update_strategy: str
    source_revision: str | None = None
    scope: str | None = None

    @property
    def state(self) -> str:
        return (
            "update_available"
            if self.installed_version != self.available_version
            else "current"
        )

    def as_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "activation": self.activation,
            "available_version": self.available_version,
            "host": self.host,
            "installed_version": self.installed_version,
            "marketplace": self.marketplace,
            "plugin_id": self.plugin_id,
            "source_type": self.source_type,
            "status": self.state,
            "update_strategy": self.update_strategy,
            "update_supported": True,
        }
        if self.source_revision is not None:
            result["source_revision"] = self.source_revision
        return result


@dataclass(frozen=True)
class ApplyAttempt:
    activation: str
    changed: bool
    expected_version: str | None


class HostAdapter(Protocol):
    name: str
    display_name: str

    def read_status(self) -> UpdateStatus: ...

    def apply(
        self, before: UpdateStatus, expected_version: str | None = None
    ) -> ApplyAttempt: ...


def _require_approved_version(
    host_name: str, offered_version: str, expected_version: str | None
) -> None:
    if expected_version is not None and offered_version != expected_version:
        raise UpdaterError(
            f"{host_name} offers Merlin {offered_version} "
            f"instead of approved version {expected_version}"
        )


def _run_command(executable: str, *arguments: str) -> str:
    try:
        result = subprocess.run(
            [executable, *arguments],
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdaterError(f"could not run {executable}: {error}") from error
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"unknown {executable} error"
        raise UpdaterError(detail)
    return result.stdout


def _run_json(executable: str, *arguments: str) -> object:
    output = _run_command(executable, *arguments)
    try:
        return json.loads(output)
    except json.JSONDecodeError as error:
        raise UpdaterError(f"{executable} returned invalid JSON") from error


def _manifest_version(root: Path, manifest_directory: str, host: str) -> str:
    manifest_path = root / manifest_directory / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text())
    except OSError as error:
        raise UpdaterError(f"could not read Merlin's {host} manifest: {error}") from error
    except json.JSONDecodeError as error:
        raise UpdaterError(f"Merlin's {host} manifest is invalid JSON") from error
    if not isinstance(manifest, dict) or manifest.get("name") != PLUGIN_NAME:
        raise UpdaterError(f"the configured source is not a Merlin {host} plugin")
    version = manifest.get("version")
    if not isinstance(version, str) or not version:
        raise UpdaterError(f"Merlin's {host} manifest version is missing")
    return version


def _parse_version(version: str, label: str) -> tuple[int, int, int]:
    match = VERSION_PATTERN.fullmatch(version)
    if match is None:
        raise UpdaterError(f"{label} must use major.minor.patch numbering")
    return tuple(int(part) for part in match.groups())


def _parse_time(value: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise UpdaterError(f"{label} must use ISO 8601") from error
    if parsed.tzinfo is None:
        raise UpdaterError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _notice_database() -> Path:
    state_directory = Path(os.environ.get("MERLIN_STATE_DIR", "~/.merlin")).expanduser()
    state_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_directory.chmod(0o700)
    database = state_directory / "merlin.sqlite3"
    database.touch(mode=0o600)
    # SQLite gives journal files the database's mode, so this also covers them.
    database.chmod(0o600)
    return database


def _notice_state(host: str) -> dict[str, str | None]:
    try:
        with sqlite3.connect(_notice_database()) as connection:
            connection.execute(NOTICE_SCHEMA)
            row = connection.execute(
                "SELECT next_check_after, last_notified_version, next_notice_after "
                "FROM merlin_update_notices WHERE host = ?",
                (host,),
            ).fetchone()
    except sqlite3.Error as error:
        raise UpdaterError(f"could not read Merlin update notice state: {error}") from error
    if row is None:
        return {
            "next_check_after": None,
            "last_notified_version": None,
            "next_notice_after": None,
        }
    return {
        "next_check_after": row[0],
        "last_notified_version": row[1],
        "next_notice_after": row[2],
    }


def _record_successful_check(
    host: str,
    checked_at: datetime,
    notice_state: str,
    published_version: str,
) -> tuple[str, str | None]:
    next_check_after = (checked_at + timedelta(hours=24)).isoformat()
    try:
        with sqlite3.connect(_notice_database()) as connection:
            connection.execute(NOTICE_SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT last_notified_version, next_notice_after "
                "FROM merlin_update_notices WHERE host = ?",
                (host,),
            ).fetchone()
            last_notified_version = row[0] if row is not None else None
            next_notice_after = row[1] if row is not None else None
            if notice_state == "recommended_update":
                if (
                    next_notice_after is not None
                    and checked_at < _parse_time(next_notice_after, "next notice time")
                ):
                    notice_state = "notice_throttled"
                else:
                    last_notified_version = published_version
                    next_notice_after = (checked_at + timedelta(days=7)).isoformat()
            connection.execute(
                "INSERT INTO merlin_update_notices"
                "(host, next_check_after, last_notified_version, next_notice_after) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(host) DO UPDATE SET "
                "next_check_after = excluded.next_check_after, "
                "last_notified_version = excluded.last_notified_version, "
                "next_notice_after = excluded.next_notice_after",
                (host, next_check_after, last_notified_version, next_notice_after),
            )
    except sqlite3.Error as error:
        raise UpdaterError(f"could not save Merlin update notice state: {error}") from error
    return notice_state, next_notice_after


def read_check_due(host: str, now: str | None = None) -> dict[str, object]:
    observed_at = _parse_time(now, "now") if now is not None else datetime.now(timezone.utc)
    next_check_after = _notice_state(host)["next_check_after"]
    if next_check_after is None or observed_at >= _parse_time(next_check_after, "next check time"):
        return {"host": host, "status": "check_due"}
    return {
        "host": host,
        "next_check_after": next_check_after,
        "status": "check_throttled",
    }


def record_failed_check(host: str, checked_at: str | None = None) -> dict[str, object]:
    observed_at = (
        _parse_time(checked_at, "check time")
        if checked_at is not None
        else datetime.now(timezone.utc)
    )
    next_check_after = (observed_at + timedelta(hours=6)).isoformat()
    try:
        with sqlite3.connect(_notice_database()) as connection:
            connection.execute(NOTICE_SCHEMA)
            connection.execute(
                "INSERT INTO merlin_update_notices(host, next_check_after) VALUES (?, ?) "
                "ON CONFLICT(host) DO UPDATE SET next_check_after = excluded.next_check_after",
                (host, next_check_after),
            )
    except sqlite3.Error as error:
        raise UpdaterError(f"could not save Merlin update notice state: {error}") from error
    return {
        "host": host,
        "next_check_after": next_check_after,
        "status": "check_unavailable",
    }


def _runtime_version(host: str) -> str:
    plugin_root = Path(__file__).resolve().parents[3]
    candidates = (
        [plugin_root / ".codex-plugin" / "plugin.json"]
        if host == "codex"
        else [
            plugin_root / ".claude-plugin" / "plugin.json",
            plugin_root / "plugins" / "claude" / ".claude-plugin" / "plugin.json",
        ]
    )
    for manifest_path in candidates:
        if not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            raise UpdaterError(f"could not read Merlin's runtime manifest: {error}") from error
        version = manifest.get("version") if isinstance(manifest, dict) else None
        if manifest.get("name") != PLUGIN_NAME or not isinstance(version, str):
            raise UpdaterError("Merlin's runtime manifest is invalid")
        _parse_version(version, "runtime version")
        return version
    raise UpdaterError(f"could not find Merlin's {host} runtime manifest")


def _git_revision(root: Path, *, required: bool = False) -> str | None:
    try:
        revision = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        if required:
            raise UpdaterError(f"could not verify Git revision: {error}") from error
        return None
    if revision.returncode != 0 or not revision.stdout.strip():
        if required:
            detail = revision.stderr.strip() or "the configured checkout is unavailable"
            raise UpdaterError(f"could not verify Git revision: {detail}")
        return None
    try:
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdaterError(f"could not verify Git cleanliness: {error}") from error
    if status.returncode != 0:
        detail = status.stderr.strip() or "git status failed"
        raise UpdaterError(f"could not verify Git cleanliness: {detail}")
    suffix = "+dirty" if status.stdout.strip() else ""
    return revision.stdout.strip() + suffix


class CodexAdapter:
    name = "codex"
    display_name = "Codex"

    def _installed_merlin(self) -> dict[str, object]:
        result = _run_json("codex", "plugin", "list", "--json")
        if not isinstance(result, dict) or not isinstance(result.get("installed"), list):
            raise UpdaterError("Codex returned an invalid installed plugin list")
        matches = [
            item
            for item in result["installed"]
            if isinstance(item, dict)
            and item.get("name") == PLUGIN_NAME
            and item.get("installed") is True
        ]
        if not matches:
            raise UpdaterError("Merlin is not installed")
        if len(matches) > 1:
            plugin_ids = ", ".join(
                sorted(str(item.get("pluginId", "unknown")) for item in matches)
            )
            raise UpdaterError(f"multiple Merlin installations are present: {plugin_ids}")
        return matches[0]

    def _configured_marketplace(self, name: str) -> dict[str, object]:
        result = _run_json("codex", "plugin", "marketplace", "list", "--json")
        if not isinstance(result, dict) or not isinstance(result.get("marketplaces"), list):
            raise UpdaterError("Codex returned an invalid marketplace list")
        marketplace = next(
            (
                item
                for item in result["marketplaces"]
                if isinstance(item, dict) and item.get("name") == name
            ),
            None,
        )
        if marketplace is None:
            raise UpdaterError(f"marketplace {name} is not configured")
        return marketplace

    def _local_source_root(
        self, installed_plugin: dict[str, object], marketplace: dict[str, object]
    ) -> Path:
        source = installed_plugin.get("source")
        if not isinstance(source, dict) or source.get("source") != "local":
            raise UpdaterError("Merlin's local source metadata is missing")
        source_path_value = source.get("path")
        if not isinstance(source_path_value, str):
            raise UpdaterError("Merlin's local source path is missing")
        source_path = Path(source_path_value)
        if not source_path.is_absolute():
            marketplace_root = marketplace.get("root")
            if not isinstance(marketplace_root, str):
                raise UpdaterError("Merlin's local marketplace root is missing")
            source_path = Path(marketplace_root) / source_path
        return source_path

    def _git_marketplace_status(
        self,
        installed_plugin: dict[str, object],
        marketplace: dict[str, object],
    ) -> UpdateStatus:
        plugin_id = installed_plugin.get("pluginId")
        installed_version = installed_plugin.get("version")
        if plugin_id != GIT_PLUGIN_ID or not isinstance(installed_version, str):
            raise UpdaterError(
                f"only {GIT_PLUGIN_ID} is supported for Git-marketplace updates"
            )
        marketplace_root = marketplace.get("root")
        if not isinstance(marketplace_root, str):
            raise UpdaterError("Merlin's Git marketplace root is missing")
        source_root = Path(marketplace_root)
        source_revision = _git_revision(source_root, required=True)
        available_version = _manifest_version(
            source_root, ".codex-plugin", "Codex"
        )
        return UpdateStatus(
            activation="new_session_required_after_update",
            available_version=available_version,
            host=self.name,
            installed_version=installed_version,
            marketplace=GIT_MARKETPLACE,
            plugin_id=GIT_PLUGIN_ID,
            source_type="git",
            update_strategy="marketplace_upgrade",
            source_revision=source_revision,
        )

    def read_status(self) -> UpdateStatus:
        installed_plugin = self._installed_merlin()
        plugin_id = installed_plugin.get("pluginId")
        marketplace_name = installed_plugin.get("marketplaceName")
        installed_version = installed_plugin.get("version")
        if not all(
            isinstance(value, str)
            for value in (plugin_id, marketplace_name, installed_version)
        ):
            raise UpdaterError("Merlin installation metadata is missing")

        marketplace = self._configured_marketplace(marketplace_name)
        marketplace_source = marketplace.get("marketplaceSource")
        marketplace_source_type = (
            marketplace_source.get("sourceType")
            if isinstance(marketplace_source, dict)
            else None
        )
        if marketplace_source_type == "git":
            return self._git_marketplace_status(installed_plugin, marketplace)

        plugin_source = installed_plugin.get("source")
        plugin_source_type = (
            plugin_source.get("source") if isinstance(plugin_source, dict) else None
        )
        if plugin_source_type == "local":
            source_root = self._local_source_root(installed_plugin, marketplace)
            return UpdateStatus(
                activation="new_session_required_after_update",
                available_version=_manifest_version(source_root, ".codex-plugin", "Codex"),
                host=self.name,
                installed_version=installed_version,
                marketplace=marketplace_name,
                plugin_id=plugin_id,
                source_type="local",
                update_strategy="local_reinstall",
                source_revision=_git_revision(source_root),
            )
        raise UpdaterError(
            f"Merlin source type {marketplace_source_type or plugin_source_type or 'unknown'} "
            "is not supported"
        )

    def apply(
        self, before: UpdateStatus, expected_version: str | None = None
    ) -> ApplyAttempt:
        if before.update_strategy == "local_reinstall":
            if before.state == "current":
                return ApplyAttempt("not_required", False, before.installed_version)
            _require_approved_version(
                self.display_name, before.available_version, expected_version
            )
            _run_json("codex", "plugin", "add", before.plugin_id, "--json")
            return ApplyAttempt("new_session_required", True, before.available_version)
        if before.update_strategy == "marketplace_upgrade":
            result = _run_json(
                "codex",
                "plugin",
                "marketplace",
                "upgrade",
                before.marketplace,
                "--json",
            )
            if isinstance(result, dict):
                errors = result.get("errors")
                if isinstance(errors, list) and errors:
                    messages = [
                        str(error.get("message"))
                        if isinstance(error, dict) and error.get("message")
                        else str(error)
                        for error in errors
                    ]
                    raise UpdaterError(
                        f"Codex marketplace upgrade failed: {'; '.join(messages)}"
                    )
            return ApplyAttempt("new_session_required", True, None)
        raise UpdaterError(f"unsupported Merlin update strategy: {before.update_strategy}")


class ClaudeAdapter:
    name = "claude"
    display_name = "Claude"

    def _installed_merlin(self) -> dict[str, object]:
        result = _run_json("claude", "plugin", "list", "--json")
        if not isinstance(result, list):
            raise UpdaterError("Claude returned an invalid installed plugin list")
        matches = [
            item
            for item in result
            if isinstance(item, dict) and item.get("id") == GIT_PLUGIN_ID
        ]
        if not matches:
            raise UpdaterError(f"{GIT_PLUGIN_ID} is not installed in Claude")
        if len(matches) > 1:
            scopes = ", ".join(sorted(str(item.get("scope", "unknown")) for item in matches))
            raise UpdaterError(f"multiple Claude Merlin installations are present: {scopes}")
        return matches[0]

    def _configured_marketplace(self) -> dict[str, object]:
        result = _run_json("claude", "plugin", "marketplace", "list", "--json")
        if not isinstance(result, list):
            raise UpdaterError("Claude returned an invalid marketplace list")
        marketplace = next(
            (
                item
                for item in result
                if isinstance(item, dict) and item.get("name") == GIT_MARKETPLACE
            ),
            None,
        )
        if marketplace is None:
            raise UpdaterError(f"marketplace {GIT_MARKETPLACE} is not configured")
        return marketplace

    def _source_root(self, marketplace_root: Path) -> Path:
        catalog_path = marketplace_root / ".claude-plugin" / "marketplace.json"
        try:
            catalog = json.loads(catalog_path.read_text())
        except OSError as error:
            raise UpdaterError(f"could not read Claude's Merlin marketplace: {error}") from error
        except json.JSONDecodeError as error:
            raise UpdaterError("Claude's Merlin marketplace is invalid JSON") from error
        plugins = catalog.get("plugins") if isinstance(catalog, dict) else None
        if not isinstance(plugins, list):
            raise UpdaterError("Claude's Merlin marketplace plugin list is missing")
        matches = [
            item
            for item in plugins
            if isinstance(item, dict) and item.get("name") == PLUGIN_NAME
        ]
        if len(matches) != 1:
            raise UpdaterError("Claude's Merlin marketplace must contain exactly one Merlin plugin")
        source = matches[0].get("source")
        if not isinstance(source, str):
            raise UpdaterError("Claude's Merlin marketplace source must be a relative path")
        resolved_marketplace = marketplace_root.resolve()
        source_root = (resolved_marketplace / source).resolve()
        if not source_root.is_relative_to(resolved_marketplace):
            raise UpdaterError("Claude's Merlin marketplace source escapes its checkout")
        return source_root

    def read_status(self) -> UpdateStatus:
        installed = self._installed_merlin()
        installed_version = installed.get("version")
        scope = installed.get("scope")
        if not isinstance(installed_version, str) or not isinstance(scope, str):
            raise UpdaterError("Claude Merlin installation metadata is missing")
        marketplace = self._configured_marketplace()
        source = marketplace.get("source")
        install_location = marketplace.get("installLocation")
        if not isinstance(source, str) or not isinstance(install_location, str):
            raise UpdaterError("Claude Merlin marketplace metadata is missing")
        if source in {"git", "github"}:
            source_type = "git"
        elif source == "directory":
            source_type = "local"
        else:
            source_type = None
        if source_type is None:
            raise UpdaterError(f"Merlin source type {source} is not supported in Claude")
        source_root = self._source_root(Path(install_location))
        available_version = _manifest_version(source_root, ".claude-plugin", "Claude")
        return UpdateStatus(
            activation="reload_plugins_or_new_session_after_update",
            available_version=available_version,
            host=self.name,
            installed_version=installed_version,
            marketplace=GIT_MARKETPLACE,
            plugin_id=GIT_PLUGIN_ID,
            source_type=source_type,
            update_strategy="marketplace_update_then_plugin_update",
            source_revision=_git_revision(source_root, required=source_type == "git"),
            scope=scope,
        )

    def apply(
        self, before: UpdateStatus, expected_version: str | None = None
    ) -> ApplyAttempt:
        _run_command("claude", "plugin", "marketplace", "update", before.marketplace)
        refreshed = self.read_status()
        if (
            refreshed.plugin_id != before.plugin_id
            or refreshed.installed_version != before.installed_version
        ):
            raise UpdaterError(
                "Claude changed Merlin's installed identity while refreshing its marketplace"
            )
        if refreshed.state == "current":
            return ApplyAttempt("not_required", False, refreshed.installed_version)
        if refreshed.scope is None:
            raise UpdaterError("Claude Merlin installation scope is missing")
        _require_approved_version(
            self.display_name, refreshed.available_version, expected_version
        )
        _run_command(
            "claude",
            "plugin",
            "update",
            refreshed.plugin_id,
            "--scope",
            refreshed.scope,
        )
        return ApplyAttempt(
            "reload_plugins_or_new_session", True, refreshed.available_version
        )


def read_status(adapter: HostAdapter) -> dict[str, object]:
    return adapter.read_status().as_dict()


def read_notice(
    adapter: HostAdapter,
    published_version: str,
    checked_at: str | None = None,
) -> dict[str, object]:
    installed = adapter.read_status()
    runtime_version = _runtime_version(adapter.name)
    runtime = _parse_version(runtime_version, "runtime version")
    installed_number = _parse_version(installed.installed_version, "installed version")
    published = _parse_version(published_version, "published version")

    if runtime != installed_number:
        state = "restart_required"
    elif installed.source_type == "local":
        state = "development_install"
    elif installed_number == published:
        state = "current"
    elif installed_number > published:
        state = "installed_ahead"
    elif installed_number[:2] == published[:2]:
        state = "silent_patch_available"
    else:
        state = "recommended_update"

    observed_at = (
        _parse_time(checked_at, "check time")
        if checked_at is not None
        else datetime.now(timezone.utc)
    )
    state, next_notice_after = _record_successful_check(
        adapter.name,
        observed_at,
        state,
        published_version,
    )

    result: dict[str, object] = {
        "activation": installed.activation,
        "host": adapter.name,
        "installed_version": installed.installed_version,
        "published_version": published_version,
        "runtime_version": runtime_version,
        "source_type": installed.source_type,
        "status": state,
        "update_supported": True,
    }
    if state == "notice_throttled" and next_notice_after is not None:
        result["next_notice_after"] = next_notice_after
    return result


def apply_update(
    adapter: HostAdapter,
    expected_version: str | None = None,
) -> dict[str, object]:
    if expected_version is not None:
        _parse_version(expected_version, "approved version")
    before = adapter.read_status()
    attempt = adapter.apply(before, expected_version)
    if not attempt.changed:
        if expected_version is not None and before.installed_version != expected_version:
            raise UpdaterError(
                f"{adapter.display_name} has Merlin {before.installed_version} "
                f"instead of approved version {expected_version}"
            )
        result: dict[str, object] = {
            "activation": attempt.activation,
            "from_version": before.installed_version,
            "host": adapter.name,
            "marketplace": before.marketplace,
            "plugin_id": before.plugin_id,
            "status": "already_current",
            "to_version": before.installed_version,
            "update_strategy": before.update_strategy,
        }
        if before.source_revision is not None:
            result["source_revision"] = before.source_revision
        return result

    after = adapter.read_status()
    if expected_version is not None and after.installed_version != expected_version:
        raise UpdaterError(
            f"{adapter.display_name} has Merlin {after.installed_version} "
            f"instead of approved version {expected_version}"
        )
    expected_matches = (
        attempt.expected_version is None
        or after.installed_version == attempt.expected_version
    )
    if (
        after.plugin_id != before.plugin_id
        or after.update_strategy != before.update_strategy
        or after.state != "current"
        or not expected_matches
    ):
        raise UpdaterError(
            f"{adapter.display_name} completed the update command, but the installed "
            "Merlin version does not match its source"
        )
    result = {
        "activation": attempt.activation,
        "from_version": before.installed_version,
        "host": adapter.name,
        "marketplace": after.marketplace,
        "plugin_id": after.plugin_id,
        "status": (
            "updated"
            if before.installed_version != after.installed_version
            else "already_current"
        ),
        "to_version": after.installed_version,
        "update_strategy": after.update_strategy,
    }
    if after.source_revision is not None:
        result["source_revision"] = after.source_revision
    return result


def _adapter(host: str) -> HostAdapter:
    if host == "codex":
        return CodexAdapter()
    if host == "claude":
        return ClaudeAdapter()
    raise UpdaterError(f"unsupported Merlin host: {host}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=("codex", "claude"), required=True)
    parser.add_argument(
        "action",
        choices=("status", "check-due", "check-failed", "notice", "update"),
    )
    parser.add_argument("--now")
    parser.add_argument("--checked-at")
    parser.add_argument("--expected-version")
    parser.add_argument("--published-version")
    arguments = parser.parse_args()
    adapter = _adapter(arguments.host)
    try:
        if arguments.action == "status":
            result = read_status(adapter)
        elif arguments.action == "check-due":
            result = read_check_due(adapter.name, arguments.now)
        elif arguments.action == "check-failed":
            result = record_failed_check(adapter.name, arguments.checked_at)
        elif arguments.action == "notice":
            if arguments.published_version is None:
                raise UpdaterError("notice requires --published-version")
            result = read_notice(
                adapter,
                arguments.published_version,
                arguments.checked_at,
            )
        else:
            result = apply_update(adapter, arguments.expected_version)
        print(json.dumps(result, sort_keys=True))
    except UpdaterError as error:
        print(json.dumps({"error": str(error), "status": "error"}, sort_keys=True))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
