"""Behavioral coverage for Merlin's host-managed updater."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).parents[1]
UPDATER = ROOT / "skills" / "merlin-update" / "scripts" / "merlin_update.py"
RUNTIME_VERSION = json.loads(
    (ROOT / ".codex-plugin" / "plugin.json").read_text()
)["version"]
RUNTIME_MAJOR, RUNTIME_MINOR, RUNTIME_PATCH = (
    int(part) for part in RUNTIME_VERSION.split(".")
)
PATCH_RELEASE = f"{RUNTIME_MAJOR}.{RUNTIME_MINOR}.{RUNTIME_PATCH + 1}"
NEXT_MINOR_RELEASE = f"{RUNTIME_MAJOR}.{RUNTIME_MINOR + 1}.0"
LATER_MINOR_RELEASE = f"{RUNTIME_MAJOR}.{RUNTIME_MINOR + 2}.0"
LATEST_MINOR_RELEASE = f"{RUNTIME_MAJOR}.{RUNTIME_MINOR + 3}.1"


def _marketplace_list(git_root: str = "/cache/marketplaces/merlin") -> dict[str, object]:
    return {
        "marketplaces": [
            {"name": "personal", "root": "/Users/example"},
            {
                "name": "merlin",
                "root": git_root,
                "marketplaceSource": {
                    "sourceType": "git",
                    "source": "https://github.com/rowbradley/merlin.git",
                },
            },
        ]
    }


def _git_install(version: str) -> dict[str, object]:
    return {
        "pluginId": "merlin@merlin",
        "name": "merlin",
        "marketplaceName": "merlin",
        "version": version,
        "installed": True,
        "enabled": True,
    }


def _local_source(tmp_path: Path, version: str) -> Path:
    source = tmp_path / "merlin-source"
    manifest_dir = source / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "plugin.json").write_text(
        json.dumps({"name": "merlin", "version": version})
    )
    return source


def _personal_install(source: Path, version: str) -> dict[str, object]:
    return {
        "pluginId": "merlin@personal",
        "name": "merlin",
        "marketplaceName": "personal",
        "version": version,
        "installed": True,
        "enabled": True,
        "source": {"source": "local", "path": str(source)},
    }


def _installed(*plugins: dict[str, object]) -> dict[str, object]:
    return {"installed": list(plugins), "available": []}


def _install_fake_codex(tmp_path: Path, responses: dict[str, object]) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    response_path = tmp_path / "responses.json"
    response_path.write_text(json.dumps(responses))
    executable = bin_dir / "codex"
    executable.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys

responses = json.loads(open(os.environ["FAKE_CODEX_RESPONSES"]).read())
key = " ".join(sys.argv[1:])
response = responses.get(key)
if response is None:
    print(f"unexpected command: {key}", file=sys.stderr)
    raise SystemExit(97)
with open(os.environ["FAKE_CODEX_LOG"], "a") as log:
    log.write(key + "\\n")
if isinstance(response, dict) and "sequence" in response:
    sequence = response["sequence"]
    if not sequence:
        print(f"exhausted responses for: {key}", file=sys.stderr)
        raise SystemExit(96)
    response = sequence.pop(0)
    with open(os.environ["FAKE_CODEX_RESPONSES"], "w") as output:
        json.dump(responses, output)
if isinstance(response, dict) and "exit_code" in response:
    print(response.get("stderr", ""), file=sys.stderr)
    raise SystemExit(response["exit_code"])
if isinstance(response, dict) and "write_manifest" in response:
    manifest = response["write_manifest"]
    with open(manifest["path"], "w") as output:
        json.dump({"name": "merlin", "version": manifest["version"]}, output)
    response = response.get("result", {})
print(json.dumps(response))
"""
    )
    executable.chmod(0o755)
    return response_path


def _run_updater(
    tmp_path: Path, responses: dict[str, object], *args: str
) -> subprocess.CompletedProcess[str]:
    response_path = _install_fake_codex(tmp_path, responses)
    env = os.environ.copy()
    env["PATH"] = f"{tmp_path / 'bin'}{os.pathsep}{env['PATH']}"
    env["FAKE_CODEX_RESPONSES"] = str(response_path)
    env["FAKE_CODEX_LOG"] = str(tmp_path / "codex.log")
    env["MERLIN_STATE_DIR"] = str(tmp_path / "state")
    return subprocess.run(
        [sys.executable, str(UPDATER), "--host", "codex", *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _claude_marketplace(tmp_path: Path, version: str) -> dict[str, object]:
    marketplace_root = tmp_path / "claude-marketplace"
    catalog_dir = marketplace_root / ".claude-plugin"
    catalog_dir.mkdir(parents=True)
    (catalog_dir / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "merlin",
                "plugins": [
                    {
                        "name": "merlin",
                        "source": "./",
                        "strict": True,
                    }
                ],
            }
        )
    )
    manifest_dir = marketplace_root / ".claude-plugin"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "plugin.json").write_text(
        json.dumps({"name": "merlin", "version": version})
    )
    return {
        "name": "merlin",
        "source": "github",
        "repo": "rowbradley/merlin",
        "installLocation": str(marketplace_root),
    }


def _claude_manifest_path(marketplace: dict[str, object]) -> Path:
    return (
        Path(str(marketplace["installLocation"]))
        / ".claude-plugin"
        / "plugin.json"
    )


def _commit_source(root: Path) -> str:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Merlin Tests",
            "-c",
            "user.email=merlin-tests@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()


def _commit_marketplace_source(marketplace: dict[str, object]) -> str:
    return _commit_source(Path(str(marketplace["installLocation"])))


def _codex_git_marketplace(
    tmp_path: Path, version: str = "0.3.0"
) -> tuple[Path, str]:
    marketplace_root = tmp_path / "codex-marketplace"
    manifest_dir = marketplace_root / ".codex-plugin"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "plugin.json").write_text(
        json.dumps({"name": "merlin", "version": version})
    )
    return marketplace_root, _commit_source(marketplace_root)


def _claude_install(version: str) -> dict[str, object]:
    return {
        "id": "merlin@merlin",
        "version": version,
        "scope": "user",
        "enabled": True,
        "installPath": f"/cache/merlin/merlin/{version}",
    }


def _install_fake_claude(tmp_path: Path, responses: dict[str, object]) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    response_path = tmp_path / "claude-responses.json"
    response_path.write_text(json.dumps(responses))
    executable = bin_dir / "claude"
    executable.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys

responses = json.loads(open(os.environ["FAKE_CLAUDE_RESPONSES"]).read())
key = " ".join(sys.argv[1:])
response = responses.get(key)
if response is None:
    print(f"unexpected command: {key}", file=sys.stderr)
    raise SystemExit(97)
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(key + "\\n")
if isinstance(response, dict) and "sequence" in response:
    sequence = response["sequence"]
    if not sequence:
        print(f"exhausted responses for: {key}", file=sys.stderr)
        raise SystemExit(96)
    response = sequence.pop(0)
    with open(os.environ["FAKE_CLAUDE_RESPONSES"], "w") as output:
        json.dump(responses, output)
if isinstance(response, dict) and "exit_code" in response:
    print(response.get("stderr", ""), file=sys.stderr)
    raise SystemExit(response["exit_code"])
if isinstance(response, dict) and "write_manifest" in response:
    manifest = response["write_manifest"]
    with open(manifest["path"], "w") as output:
        json.dump({"name": "merlin", "version": manifest["version"]}, output)
    response = response.get("stdout", "")
print(response if isinstance(response, str) else json.dumps(response))
"""
    )
    executable.chmod(0o755)
    return response_path


def _run_claude_updater(
    tmp_path: Path, responses: dict[str, object], *args: str
) -> subprocess.CompletedProcess[str]:
    response_path = _install_fake_claude(tmp_path, responses)
    env = os.environ.copy()
    env["PATH"] = f"{tmp_path / 'bin'}{os.pathsep}{env['PATH']}"
    env["FAKE_CLAUDE_RESPONSES"] = str(response_path)
    env["FAKE_CLAUDE_LOG"] = str(tmp_path / "claude.log")
    env["MERLIN_STATE_DIR"] = str(tmp_path / "state")
    return subprocess.run(
        [sys.executable, str(UPDATER), "--host", "claude", *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_requires_explicit_host_selection() -> None:
    env = os.environ.copy()
    env["PATH"] = ""
    result = subprocess.run(
        [sys.executable, str(UPDATER), "status"],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 2
    assert "the following arguments are required: --host" in result.stderr


def test_status_uses_the_marketplace_manifest_for_a_git_marketplace_install(
    tmp_path: Path,
) -> None:
    marketplace_root, source_revision = _codex_git_marketplace(tmp_path)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install("0.2.0")),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "new_session_required_after_update",
        "available_version": "0.3.0",
        "host": "codex",
        "installed_version": "0.2.0",
        "marketplace": "merlin",
        "plugin_id": "merlin@merlin",
        "source_type": "git",
        "source_revision": source_revision,
        "status": "update_available",
        "update_strategy": "marketplace_upgrade",
        "update_supported": True,
    }


def test_codex_git_status_reports_the_exact_marketplace_revision(tmp_path: Path) -> None:
    marketplace_root, source_revision = _codex_git_marketplace(tmp_path)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install("0.3.0")),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["source_revision"] == source_revision


def test_claude_status_reports_a_cached_marketplace_update(tmp_path: Path) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.3.0")
    source_revision = _commit_marketplace_source(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [_claude_install("0.2.0")],
            "plugin marketplace list --json": [marketplace],
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "reload_plugins_or_new_session_after_update",
        "available_version": "0.3.0",
        "host": "claude",
        "installed_version": "0.2.0",
        "marketplace": "merlin",
        "plugin_id": "merlin@merlin",
        "source_type": "git",
        "source_revision": source_revision,
        "status": "update_available",
        "update_strategy": "marketplace_update_then_plugin_update",
        "update_supported": True,
    }


def test_claude_status_reports_the_exact_marketplace_source_revision(
    tmp_path: Path,
) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.3.0")
    source_revision = _commit_marketplace_source(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [_claude_install("0.3.0")],
            "plugin marketplace list --json": [marketplace],
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["source_revision"] == source_revision


def test_source_revision_discloses_an_uncommitted_marketplace(tmp_path: Path) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.3.0")
    source_revision = _commit_marketplace_source(marketplace)
    _claude_manifest_path(marketplace).write_text(
        json.dumps({"name": "merlin", "version": "0.3.0"}, indent=2) + "\n"
    )
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [_claude_install("0.3.0")],
            "plugin marketplace list --json": [marketplace],
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["source_revision"] == f"{source_revision}+dirty"


def test_claude_update_refreshes_the_marketplace_then_verifies_the_install(
    tmp_path: Path,
) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.2.0")
    source_revision = _commit_marketplace_source(marketplace)
    manifest_path = _claude_manifest_path(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": {
                "sequence": [
                    [_claude_install("0.2.0")],
                    [_claude_install("0.2.0")],
                    [_claude_install("0.3.0")],
                ]
            },
            "plugin marketplace list --json": [marketplace],
            "plugin marketplace update merlin": {
                "write_manifest": {"path": str(manifest_path), "version": "0.3.0"},
                "stdout": "marketplace updated",
            },
            "plugin update merlin@merlin --scope user": "plugin updated",
        },
        "update",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "reload_plugins_or_new_session",
        "from_version": "0.2.0",
        "host": "claude",
        "marketplace": "merlin",
        "plugin_id": "merlin@merlin",
        "status": "updated",
        "to_version": "0.3.0",
        "update_strategy": "marketplace_update_then_plugin_update",
        "source_revision": f"{source_revision}+dirty",
    }
    assert (tmp_path / "claude.log").read_text().splitlines() == [
        "plugin list --json",
        "plugin marketplace list --json",
        "plugin marketplace update merlin",
        "plugin list --json",
        "plugin marketplace list --json",
        "plugin update merlin@merlin --scope user",
        "plugin list --json",
        "plugin marketplace list --json",
    ]


def test_claude_update_fails_closed_on_stale_post_update_readback(
    tmp_path: Path,
) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.3.0")
    _commit_marketplace_source(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": {
                "sequence": [
                    [_claude_install("0.2.0")],
                    [_claude_install("0.2.0")],
                    [_claude_install("0.2.0")],
                ]
            },
            "plugin marketplace list --json": [marketplace],
            "plugin marketplace update merlin": "marketplace updated",
            "plugin update merlin@merlin --scope user": "plugin updated",
        },
        "update",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": (
            "Claude completed the update command, but the installed Merlin version "
            "does not match its source"
        ),
        "status": "error",
    }
    assert (tmp_path / "claude.log").read_text().splitlines().count(
        "plugin update merlin@merlin --scope user"
    ) == 1


def test_status_compares_a_personal_install_with_its_local_source(tmp_path: Path) -> None:
    source = _local_source(tmp_path, "0.3.0")
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_personal_install(source, "0.2.0")),
            "plugin marketplace list --json": _marketplace_list(),
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "new_session_required_after_update",
        "available_version": "0.3.0",
        "host": "codex",
        "installed_version": "0.2.0",
        "marketplace": "personal",
        "plugin_id": "merlin@personal",
        "source_type": "local",
        "status": "update_available",
        "update_strategy": "local_reinstall",
        "update_supported": True,
    }


def test_codex_status_reports_the_exact_local_source_revision(tmp_path: Path) -> None:
    source = _local_source(tmp_path, "0.3.0")
    source_revision = _commit_source(source)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_personal_install(source, "0.3.0")),
            "plugin marketplace list --json": _marketplace_list(),
        },
        "status",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["source_revision"] == source_revision


def test_update_refreshes_a_git_marketplace_and_verifies_the_installed_version(
    tmp_path: Path,
) -> None:
    marketplace_root, source_revision = _codex_git_marketplace(tmp_path)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": {
                "sequence": [
                    _installed(_git_install("0.2.0")),
                    _installed(_git_install("0.3.0")),
                ]
            },
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
            "plugin marketplace upgrade merlin --json": {
                "selectedMarketplaces": ["merlin"],
                "upgradedRoots": ["/cache/marketplaces/merlin"],
                "errors": [],
            },
        },
        "update",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "new_session_required",
        "from_version": "0.2.0",
        "host": "codex",
        "marketplace": "merlin",
        "plugin_id": "merlin@merlin",
        "status": "updated",
        "to_version": "0.3.0",
        "update_strategy": "marketplace_upgrade",
        "source_revision": source_revision,
    }
    assert (tmp_path / "codex.log").read_text().splitlines() == [
        "plugin list --json",
        "plugin marketplace list --json",
        "plugin marketplace upgrade merlin --json",
        "plugin list --json",
        "plugin marketplace list --json",
    ]


def test_update_fails_closed_when_readback_differs_from_the_approved_version(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, "0.6.0")
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": {
                "sequence": [
                    _installed(_git_install("0.4.1")),
                    _installed(_git_install("0.6.0")),
                ]
            },
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
            "plugin marketplace upgrade merlin --json": {
                "selectedMarketplaces": ["merlin"],
                "upgradedRoots": ["/cache/marketplaces/merlin"],
                "errors": [],
            },
        },
        "update",
        "--expected-version",
        "0.5.0",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "Codex has Merlin 0.6.0 instead of approved version 0.5.0",
        "status": "error",
    }


def test_update_does_not_claim_current_when_the_approved_version_is_unavailable(
    tmp_path: Path,
) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.4.1")
    _commit_marketplace_source(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [_claude_install("0.4.1")],
            "plugin marketplace list --json": [marketplace],
            "plugin marketplace update merlin": "marketplace updated",
        },
        "update",
        "--expected-version",
        "0.5.0",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "Claude has Merlin 0.4.1 instead of approved version 0.5.0",
        "status": "error",
    }


def test_claude_update_refuses_an_unapproved_version_before_installing(
    tmp_path: Path,
) -> None:
    marketplace = _claude_marketplace(tmp_path, "0.4.0")
    _commit_marketplace_source(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [_claude_install("0.2.0")],
            "plugin marketplace list --json": [marketplace],
            "plugin marketplace update merlin": "marketplace updated",
            "plugin update merlin@merlin --scope user": "plugin updated",
        },
        "update",
        "--expected-version",
        "0.3.0",
    )

    assert not [
        line
        for line in (tmp_path / "claude.log").read_text().splitlines()
        if line.startswith(("plugin update", "plugin install"))
    ]
    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "Claude offers Merlin 0.4.0 instead of approved version 0.3.0",
        "status": "error",
    }


def test_codex_reinstall_refuses_an_unapproved_version_before_adding(
    tmp_path: Path,
) -> None:
    source = _local_source(tmp_path, "0.4.0")
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_personal_install(source, "0.2.0")),
            "plugin marketplace list --json": _marketplace_list(),
            "plugin add merlin@personal --json": {
                "pluginId": "merlin@personal",
                "version": "0.4.0",
            },
        },
        "update",
        "--expected-version",
        "0.3.0",
    )

    assert "plugin add merlin@personal --json" not in (
        (tmp_path / "codex.log").read_text().splitlines()
    )
    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "Codex offers Merlin 0.4.0 instead of approved version 0.3.0",
        "status": "error",
    }


def test_update_reinstalls_a_changed_personal_source_and_verifies_it(tmp_path: Path) -> None:
    source = _local_source(tmp_path, "0.3.0")
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": {
                "sequence": [
                    _installed(_personal_install(source, "0.2.0")),
                    _installed(_personal_install(source, "0.3.0")),
                ]
            },
            "plugin marketplace list --json": _marketplace_list(),
            "plugin add merlin@personal --json": {
                "pluginId": "merlin@personal",
                "version": "0.3.0",
            },
        },
        "update",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "new_session_required",
        "from_version": "0.2.0",
        "host": "codex",
        "marketplace": "personal",
        "plugin_id": "merlin@personal",
        "status": "updated",
        "to_version": "0.3.0",
        "update_strategy": "local_reinstall",
    }
    assert (tmp_path / "codex.log").read_text().splitlines() == [
        "plugin list --json",
        "plugin marketplace list --json",
        "plugin add merlin@personal --json",
        "plugin list --json",
        "plugin marketplace list --json",
    ]


def test_update_skips_an_unchanged_personal_source(tmp_path: Path) -> None:
    source = _local_source(tmp_path, "0.2.0")
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_personal_install(source, "0.2.0")),
            "plugin marketplace list --json": _marketplace_list(),
        },
        "update",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["status"] == "already_current"
    assert json.loads(result.stdout)["activation"] == "not_required"
    assert (tmp_path / "codex.log").read_text().splitlines() == [
        "plugin list --json",
        "plugin marketplace list --json",
    ]


def test_update_fails_when_installed_version_stays_behind_marketplace_source(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path)
    stale_install = _installed(_git_install("0.2.0"))
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": {"sequence": [stale_install, stale_install]},
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
            "plugin marketplace upgrade merlin --json": {
                "selectedMarketplaces": ["merlin"],
                "upgradedRoots": ["/cache/marketplaces/merlin"],
                "errors": [],
            },
        },
        "update",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": (
            "Codex completed the update command, but the installed Merlin version "
            "does not match its source"
        ),
        "status": "error",
    }


def test_update_accepts_a_newer_version_discovered_during_marketplace_upgrade(
    tmp_path: Path,
) -> None:
    marketplace_root, source_revision = _codex_git_marketplace(tmp_path)
    manifest_path = marketplace_root / ".codex-plugin" / "plugin.json"
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": {
                "sequence": [
                    _installed(_git_install("0.2.0")),
                    _installed(_git_install("0.4.0")),
                ]
            },
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
            "plugin marketplace upgrade merlin --json": {
                "write_manifest": {
                    "path": str(manifest_path),
                    "version": "0.4.0",
                },
                "result": {
                    "selectedMarketplaces": ["merlin"],
                    "upgradedRoots": ["/cache/marketplaces/merlin"],
                    "errors": [],
                },
            },
        },
        "update",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "new_session_required",
        "from_version": "0.2.0",
        "host": "codex",
        "marketplace": "merlin",
        "plugin_id": "merlin@merlin",
        "status": "updated",
        "to_version": "0.4.0",
        "update_strategy": "marketplace_upgrade",
        "source_revision": f"{source_revision}+dirty",
    }


def test_update_accepts_an_already_current_git_marketplace(tmp_path: Path) -> None:
    marketplace_root, source_revision = _codex_git_marketplace(tmp_path)
    current_install = _installed(_git_install("0.3.0"))
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": {"sequence": [current_install, current_install]},
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
            "plugin marketplace upgrade merlin --json": {
                "selectedMarketplaces": ["merlin"],
                "upgradedRoots": [],
                "errors": [],
            },
        },
        "update",
    )

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout) == {
        "activation": "new_session_required",
        "from_version": "0.3.0",
        "host": "codex",
        "marketplace": "merlin",
        "plugin_id": "merlin@merlin",
        "status": "already_current",
        "to_version": "0.3.0",
        "update_strategy": "marketplace_upgrade",
        "source_revision": source_revision,
    }


def test_update_surfaces_a_marketplace_partial_failure(tmp_path: Path) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install("0.2.0")),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
            "plugin marketplace upgrade merlin --json": {
                "selectedMarketplaces": ["merlin"],
                "upgradedRoots": [],
                "errors": [
                    {
                        "marketplaceName": "merlin",
                        "message": "network unavailable",
                    }
                ],
            },
        },
        "update",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "Codex marketplace upgrade failed: network unavailable",
        "status": "error",
    }


def test_git_marketplace_status_fails_when_the_revision_cannot_be_verified(
    tmp_path: Path,
) -> None:
    missing_marketplace = tmp_path / "missing-marketplace"
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install("0.3.0")),
            "plugin marketplace list --json": _marketplace_list(
                str(missing_marketplace)
            ),
        },
        "status",
    )

    assert result.returncode == 1
    assert "could not verify Git revision" in json.loads(result.stdout)["error"]


def test_git_marketplace_status_fails_when_cleanliness_cannot_be_verified(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path)
    git_index = marketplace_root / ".git" / "index"
    git_index.unlink()
    git_index.mkdir()
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install("0.3.0")),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "status",
    )

    assert result.returncode == 1
    assert "could not verify Git cleanliness" in json.loads(result.stdout)["error"]


def test_claude_status_rejects_ambiguous_installations(tmp_path: Path) -> None:
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [
                _claude_install("0.3.0"),
                {**_claude_install("0.3.0"), "scope": "project"},
            ],
        },
        "status",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "multiple Claude Merlin installations are present: project, user",
        "status": "error",
    }


def test_both_hosts_report_the_same_revision_from_one_checkout(tmp_path: Path) -> None:
    source_root = tmp_path / "shared-source"
    (source_root / ".codex-plugin").mkdir(parents=True)
    (source_root / ".codex-plugin" / "plugin.json").write_text(
        json.dumps({"name": "merlin", "version": "0.3.0"})
    )
    (source_root / ".claude-plugin").mkdir()
    (source_root / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "merlin",
                "plugins": [
                    {
                        "name": "merlin",
                        "source": "./plugins/claude",
                        "strict": True,
                    }
                ],
            }
        )
    )
    claude_manifest = source_root / "plugins" / "claude" / ".claude-plugin"
    claude_manifest.mkdir(parents=True)
    (claude_manifest / "plugin.json").write_text(
        json.dumps({"name": "merlin", "version": "0.3.0"})
    )
    source_revision = _commit_source(source_root)
    codex_fixture = tmp_path / "codex-fixture"
    claude_fixture = tmp_path / "claude-fixture"
    codex_fixture.mkdir()
    claude_fixture.mkdir()

    codex = _run_updater(
        codex_fixture,
        {
            "plugin list --json": _installed(_git_install("0.3.0")),
            "plugin marketplace list --json": _marketplace_list(str(source_root)),
        },
        "status",
    )
    claude = _run_claude_updater(
        claude_fixture,
        {
            "plugin list --json": [_claude_install("0.3.0")],
            "plugin marketplace list --json": [
                {
                    "name": "merlin",
                    "source": "github",
                    "repo": "rowbradley/merlin",
                    "installLocation": str(source_root),
                }
            ],
        },
        "status",
    )

    assert codex.returncode == claude.returncode == 0
    assert json.loads(codex.stdout)["source_revision"] == source_revision
    assert json.loads(claude.stdout)["source_revision"] == source_revision


def test_notice_keeps_a_patch_only_release_silent_when_the_host_cache_is_current(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "notice",
        "--published-version",
        PATCH_RELEASE,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {
        "activation": "new_session_required_after_update",
        "host": "codex",
        "installed_version": RUNTIME_VERSION,
        "published_version": PATCH_RELEASE,
        "runtime_version": RUNTIME_VERSION,
        "source_type": "git",
        "status": "silent_patch_available",
        "update_supported": True,
    }


def test_notice_recommends_a_release_that_crosses_a_minor_version(tmp_path: Path) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "notice",
        "--published-version",
        NEXT_MINOR_RELEASE,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["status"] == "recommended_update"


def test_claude_notice_uses_the_same_minor_release_policy(tmp_path: Path) -> None:
    marketplace = _claude_marketplace(tmp_path, RUNTIME_VERSION)
    _commit_marketplace_source(marketplace)
    result = _run_claude_updater(
        tmp_path,
        {
            "plugin list --json": [_claude_install(RUNTIME_VERSION)],
            "plugin marketplace list --json": [marketplace],
        },
        "notice",
        "--published-version",
        NEXT_MINOR_RELEASE,
        "--checked-at",
        "2026-08-13T16:00:00+00:00",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["status"] == "recommended_update"


def test_notice_does_not_compare_a_local_development_install_with_a_release(
    tmp_path: Path,
) -> None:
    source = _local_source(tmp_path, RUNTIME_VERSION)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(
                _personal_install(source, RUNTIME_VERSION)
            ),
            "plugin marketplace list --json": _marketplace_list(),
        },
        "notice",
        "--published-version",
        NEXT_MINOR_RELEASE,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["status"] == "development_install"


def test_notice_never_offers_to_downgrade_an_install_ahead_of_the_release(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "notice",
        "--published-version",
        "0.3.9",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["status"] == "installed_ahead"


def test_notice_rejects_non_release_version_syntax(tmp_path: Path) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    result = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "notice",
        "--published-version",
        "v0.5.0",
    )

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "error": "published version must use major.minor.patch numbering",
        "status": "error",
    }


def test_automatic_release_check_is_due_when_no_prior_attempt_is_recorded(
    tmp_path: Path,
) -> None:
    result = _run_updater(
        tmp_path,
        {},
        "check-due",
        "--now",
        "2026-08-13T16:00:00+00:00",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {
        "host": "codex",
        "status": "check_due",
    }


def test_successful_release_check_suppresses_another_remote_check_for_24_hours(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    checked = _run_updater(
        tmp_path,
        {
            "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
            "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
        },
        "notice",
        "--published-version",
        NEXT_MINOR_RELEASE,
        "--checked-at",
        "2026-08-13T16:00:00+00:00",
    )
    due = _run_updater(
        tmp_path,
        {},
        "check-due",
        "--now",
        "2026-08-14T03:00:00+00:00",
    )

    assert checked.returncode == due.returncode == 0
    assert json.loads(due.stdout) == {
        "host": "codex",
        "next_check_after": "2026-08-14T16:00:00+00:00",
        "status": "check_throttled",
    }

    for now in ("2026-08-14T16:00:00+00:00", "2026-08-20T16:00:00+00:00"):
        overdue = _run_updater(tmp_path, {}, "check-due", "--now", now)
        assert overdue.returncode == 0, overdue.stdout + overdue.stderr
        assert json.loads(overdue.stdout) == {
            "host": "codex",
            "status": "check_due",
        }


def test_new_minor_release_during_notice_cooldown_is_aggregated_without_a_prompt(
    tmp_path: Path,
) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    responses: dict[str, object] = {
        "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
        "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
    }
    first = _run_updater(
        tmp_path,
        responses,
        "notice",
        "--published-version",
        NEXT_MINOR_RELEASE,
        "--checked-at",
        "2026-08-13T16:00:00+00:00",
    )
    second = _run_updater(
        tmp_path,
        responses,
        "notice",
        "--published-version",
        LATER_MINOR_RELEASE,
        "--checked-at",
        "2026-08-14T16:00:00+00:00",
    )

    assert first.returncode == second.returncode == 0
    assert json.loads(first.stdout)["status"] == "recommended_update"
    second_notice = json.loads(second.stdout)
    assert second_notice["status"] == "notice_throttled"
    assert second_notice["next_notice_after"] == "2026-08-20T16:00:00+00:00"


def test_failed_automatic_check_uses_a_six_hour_retry_backoff(tmp_path: Path) -> None:
    failed = _run_updater(
        tmp_path,
        {},
        "check-failed",
        "--checked-at",
        "2026-08-13T16:00:00+00:00",
    )
    due = _run_updater(
        tmp_path,
        {},
        "check-due",
        "--now",
        "2026-08-13T20:00:00+00:00",
    )

    assert failed.returncode == due.returncode == 0
    assert json.loads(failed.stdout) == {
        "host": "codex",
        "next_check_after": "2026-08-13T22:00:00+00:00",
        "status": "check_unavailable",
    }
    assert json.loads(due.stdout) == {
        "host": "codex",
        "next_check_after": "2026-08-13T22:00:00+00:00",
        "status": "check_throttled",
    }


def test_latest_minor_release_can_prompt_again_after_seven_days(tmp_path: Path) -> None:
    marketplace_root, _ = _codex_git_marketplace(tmp_path, RUNTIME_VERSION)
    responses: dict[str, object] = {
        "plugin list --json": _installed(_git_install(RUNTIME_VERSION)),
        "plugin marketplace list --json": _marketplace_list(str(marketplace_root)),
    }
    first = _run_updater(
        tmp_path,
        responses,
        "notice",
        "--published-version",
        NEXT_MINOR_RELEASE,
        "--checked-at",
        "2026-08-13T16:00:00+00:00",
    )
    later = _run_updater(
        tmp_path,
        responses,
        "notice",
        "--published-version",
        LATEST_MINOR_RELEASE,
        "--checked-at",
        "2026-08-20T16:00:00+00:00",
    )

    assert first.returncode == later.returncode == 0
    assert json.loads(first.stdout)["status"] == "recommended_update"
    assert json.loads(later.stdout)["status"] == "recommended_update"


def test_automatic_check_cadence_is_independent_for_each_host(tmp_path: Path) -> None:
    failed_codex = _run_updater(
        tmp_path,
        {},
        "check-failed",
        "--checked-at",
        "2026-08-13T16:00:00+00:00",
    )
    claude_due = _run_claude_updater(
        tmp_path,
        {},
        "check-due",
        "--now",
        "2026-08-13T17:00:00+00:00",
    )

    assert failed_codex.returncode == claude_due.returncode == 0
    assert json.loads(claude_due.stdout) == {
        "host": "claude",
        "status": "check_due",
    }


def test_update_notice_state_tightens_modes_left_by_an_earlier_version(tmp_path: Path) -> None:
    state_directory = tmp_path / "state"
    state_directory.mkdir(mode=0o755)
    database = state_directory / "merlin.sqlite3"
    database.touch(mode=0o644)

    result = _run_updater(tmp_path, {}, "check-due")

    assert result.returncode == 0, result.stdout + result.stderr
    assert state_directory.stat().st_mode & 0o777 == 0o700
    assert database.stat().st_mode & 0o777 == 0o600


def test_update_notice_state_is_created_private(tmp_path: Path) -> None:
    result = _run_updater(tmp_path, {}, "check-due")

    assert result.returncode == 0, result.stdout + result.stderr
    state_directory = tmp_path / "state"
    assert state_directory.stat().st_mode & 0o777 == 0o700
    assert (state_directory / "merlin.sqlite3").stat().st_mode & 0o777 == 0o600
