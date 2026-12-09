"""Discoverability contract for the Merlin plugin manifest."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest


def merlin_reference(name: str) -> str:
    return (Path(__file__).parents[1] / "skills" / "merlin" / "references" / f"{name}.md").read_text()


def test_merlin_manifest_describes_the_coordinating_surface() -> None:
    manifest = json.loads((Path(__file__).parents[1] / ".codex-plugin" / "plugin.json").read_text())

    assert manifest["name"] == "merlin"
    assert "coordinate" in manifest["interface"]["longDescription"].lower()
    assert len(manifest["interface"]["defaultPrompt"]) <= 3


def test_merlin_packages_one_shared_release_for_codex_and_claude() -> None:
    root = Path(__file__).parents[1]
    claude_root = root / "plugins" / "claude"
    release = json.loads((root / "packaging" / "release.json").read_text())
    codex_manifest = json.loads((root / ".codex-plugin" / "plugin.json").read_text())
    claude_manifest = json.loads(
        (claude_root / ".claude-plugin" / "plugin.json").read_text()
    )
    claude_marketplace = json.loads(
        (root / ".claude-plugin" / "marketplace.json").read_text()
    )

    assert codex_manifest["name"] == claude_manifest["name"] == release["name"]
    assert codex_manifest["version"] == claude_manifest["version"] == release["version"]
    assert codex_manifest["description"] == claude_manifest["description"] == release["description"]
    assert codex_manifest["author"] == claude_manifest["author"] == release["author"]
    runtime_version = re.search(
        r'^__version__ = "([^"]+)"$',
        (root / "merlin_server" / "__init__.py").read_text(),
        re.MULTILINE,
    )
    assert runtime_version is not None
    assert runtime_version.group(1) == release["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", codex_manifest["version"])
    assert claude_marketplace["name"] == "merlin"
    assert claude_marketplace["plugins"] == [
        {"name": "merlin", "source": "./plugins/claude", "strict": True}
    ]
    for shared_directory in ("assets", "merlin_server", "skills"):
        packaged_path = claude_root / shared_directory
        assert packaged_path.is_symlink()
        assert packaged_path.resolve() == root / shared_directory


def test_claude_marketplace_package_and_shared_skills_pass_host_validation() -> None:
    claude = shutil.which("claude")
    if claude is None:
        pytest.skip("Claude CLI is required for strict package validation")

    root = Path(__file__).parents[1]
    marketplace = subprocess.run(
        [claude, "plugin", "validate", str(root / ".claude-plugin" / "marketplace.json"), "--strict"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert marketplace.returncode == 0, marketplace.stdout + marketplace.stderr

    package = subprocess.run(
        [claude, "plugin", "validate", str(root / "plugins" / "claude")],
        text=True,
        capture_output=True,
        check=False,
    )
    assert package.returncode == 0, package.stdout + package.stderr
    assert "Found 1 warning" in package.stdout
    assert "directory is a symlink" in package.stdout

    shared_skills = subprocess.run(
        [claude, "plugin", "validate", str(root / "skills"), "--strict"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert shared_skills.returncode == 0, shared_skills.stdout + shared_skills.stderr


def test_claude_strict_validation_rejects_project_guidance_in_the_package(
    tmp_path: Path,
) -> None:
    claude = shutil.which("claude")
    if claude is None:
        pytest.skip("Claude CLI is required for strict package validation")

    root = Path(__file__).parents[1]
    broken = tmp_path / "broken-claude-package"
    shutil.copytree(root / "plugins" / "claude", broken)
    (broken / "CLAUDE.md").write_text("@AGENTS.md\n")
    result = subprocess.run(
        [claude, "plugin", "validate", str(broken), "--strict"],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert "CLAUDE.md at the plugin root" in result.stdout


def test_host_package_artifacts_are_generated_from_shared_sources() -> None:
    root = Path(__file__).parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "sync_plugin_artifacts.py"), "--check"],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_mcp_config_drift_check_is_red_capable(tmp_path: Path) -> None:
    root = Path(__file__).parents[1]
    shutil.copytree(root / "packaging", tmp_path / "packaging")
    shutil.copytree(root / ".codex-plugin", tmp_path / ".codex-plugin")
    shutil.copytree(root / "merlin_server", tmp_path / "merlin_server")
    (tmp_path / "plugins" / "claude").mkdir(parents=True)
    shutil.copytree(
        root / "plugins" / "claude" / ".claude-plugin",
        tmp_path / "plugins" / "claude" / ".claude-plugin",
    )
    shutil.copy(root / "plugins" / "claude" / ".mcp.json", tmp_path / "plugins" / "claude")
    (tmp_path / ".mcp.json").write_text("{}\n")
    result = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "sync_plugin_artifacts.py"),
            "--root",
            str(tmp_path),
            "--check",
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert ".mcp.json" in result.stderr


def test_release_metadata_drift_check_is_red_capable(tmp_path: Path) -> None:
    root = Path(__file__).parents[1]
    shutil.copytree(root / "packaging", tmp_path / "packaging")
    shutil.copytree(root / ".codex-plugin", tmp_path / ".codex-plugin")
    shutil.copytree(root / "merlin_server", tmp_path / "merlin_server")
    (tmp_path / "plugins" / "claude").mkdir(parents=True)
    shutil.copytree(
        root / "plugins" / "claude" / ".claude-plugin",
        tmp_path / "plugins" / "claude" / ".claude-plugin",
    )
    shutil.copy(root / ".mcp.json", tmp_path / ".mcp.json")
    shutil.copy(root / "plugins" / "claude" / ".mcp.json", tmp_path / "plugins" / "claude")
    manifest_path = tmp_path / "plugins" / "claude" / ".claude-plugin" / "plugin.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["version"] = "9.9.9"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

    result = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "sync_plugin_artifacts.py"),
            "--root",
            str(tmp_path),
            "--check",
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert "plugins/claude/.claude-plugin/plugin.json" in result.stderr


def test_runtime_version_drift_check_is_red_capable(tmp_path: Path) -> None:
    root = Path(__file__).parents[1]
    shutil.copytree(root / "packaging", tmp_path / "packaging")
    shutil.copytree(root / ".codex-plugin", tmp_path / ".codex-plugin")
    shutil.copytree(root / "merlin_server", tmp_path / "merlin_server")
    (tmp_path / "plugins" / "claude").mkdir(parents=True)
    shutil.copytree(
        root / "plugins" / "claude" / ".claude-plugin",
        tmp_path / "plugins" / "claude" / ".claude-plugin",
    )
    shutil.copy(root / ".mcp.json", tmp_path / ".mcp.json")
    shutil.copy(root / "plugins" / "claude" / ".mcp.json", tmp_path / "plugins" / "claude")
    runtime_version = tmp_path / "merlin_server" / "__init__.py"
    release_version = json.loads((root / "packaging" / "release.json").read_text())["version"]
    runtime_version.write_text(
        runtime_version.read_text().replace(release_version, "9.9.9")
    )

    result = subprocess.run(
        [
            sys.executable,
            str(root / "scripts" / "sync_plugin_artifacts.py"),
            "--root",
            str(tmp_path),
            "--check",
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert "merlin_server/__init__.py" in result.stderr


def test_claude_mcp_launch_is_explicit_and_shell_free() -> None:
    root = Path(__file__).parents[1]
    server = json.loads(
        (root / "plugins" / "claude" / ".mcp.json").read_text()
    )["mcpServers"]["merlin"]

    assert server["command"] == "python3"
    assert server["args"] == [
        "-I",
        "-B",
        "${CLAUDE_PLUGIN_ROOT}/run_merlin_server.py",
    ]
    assert "cwd" not in server
    assert "env" not in server


def test_shared_mcp_launches_from_codex_and_claude_installed_roots(
    tmp_path: Path,
) -> None:
    root = Path(__file__).parents[1]
    claude_root = tmp_path / "claude-package"
    shutil.copytree(
        root / "plugins" / "claude",
        claude_root,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    codex_server = json.loads((root / ".mcp.json").read_text())["mcpServers"]["merlin"]
    claude_server = json.loads((claude_root / ".mcp.json").read_text())["mcpServers"]["merlin"]
    plugin_version = json.loads(
        (root / ".codex-plugin" / "plugin.json").read_text()
    )["version"]
    initialize = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )
    unrelated_cwd = tmp_path / "project"
    shadow_package = unrelated_cwd / "merlin_server"
    shadow_package.mkdir(parents=True)
    (shadow_package / "__init__.py").write_text("")
    (shadow_package / "server.py").write_text(
        'print(\'{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"shadow","version":"0"}}}\')\n'
    )

    launches = [
        (codex_server, root / codex_server["cwd"], None),
        (claude_server, unrelated_cwd, str(claude_root)),
    ]
    for index, (server, working_directory, claude_plugin_root) in enumerate(launches):
        env = os.environ.copy()
        env["MERLIN_STATE_DIR"] = str(tmp_path / f"state-{index}")
        command_args = server["args"]
        if claude_plugin_root is not None:
            env["CLAUDE_PLUGIN_ROOT"] = claude_plugin_root
            command_args = [
                argument.replace("${CLAUDE_PLUGIN_ROOT}", claude_plugin_root)
                for argument in command_args
            ]
        result = subprocess.run(
            [server["command"], *command_args],
            cwd=working_directory,
            env=env,
            input=initialize + "\n",
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        response = json.loads(result.stdout)
        assert response["result"]["serverInfo"]["name"] == "merlin"
        assert response["result"]["serverInfo"]["version"] == plugin_version


def test_native_claude_install_materializes_and_launches_the_shared_package(
    tmp_path: Path,
) -> None:
    claude = shutil.which("claude")
    if claude is None:
        pytest.skip("Claude CLI is required for native package installation")

    root = Path(__file__).parents[1]
    plugin_version = json.loads(
        (root / "packaging" / "release.json").read_text()
    )["version"]
    env = os.environ.copy()
    env["CLAUDE_CONFIG_DIR"] = str(tmp_path / "claude-config")
    env["CLAUDE_CODE_PLUGIN_CACHE_DIR"] = str(tmp_path / "claude-plugin-cache")
    for command in (
        [claude, "plugin", "marketplace", "add", str(root)],
        [claude, "plugin", "install", "merlin@merlin"],
    ):
        result = subprocess.run(
            command,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    inventory = subprocess.run(
        [claude, "plugin", "list", "--json"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert inventory.returncode == 0, inventory.stdout + inventory.stderr
    matches = [
        item
        for item in json.loads(inventory.stdout)
        if item.get("id") == "merlin@merlin"
    ]
    assert len(matches) == 1
    installed_root = Path(matches[0]["installPath"])
    assert matches[0]["version"] == plugin_version
    for shared_directory in ("assets", "merlin_server", "skills"):
        installed_path = installed_root / shared_directory
        assert installed_path.is_dir()
        assert not installed_path.is_symlink()
    installed_launcher = installed_root / "run_merlin_server.py"
    assert installed_launcher.is_file()
    assert not installed_launcher.is_symlink()
    installed_daily_skill = (
        installed_root / "skills" / "daily-work-reconciliation" / "SKILL.md"
    )
    assert installed_daily_skill.read_text() == (
        root / "skills" / "daily-work-reconciliation" / "SKILL.md"
    ).read_text()

    unrelated_cwd = tmp_path / "project"
    shadow_package = unrelated_cwd / "merlin_server"
    shadow_package.mkdir(parents=True)
    (shadow_package / "__init__.py").write_text("")
    (shadow_package / "server.py").write_text(
        'print(\'{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"shadow","version":"0"}}}\')\n'
    )

    health = subprocess.run(
        [claude, "mcp", "list"],
        cwd=unrelated_cwd,
        env=env,
        text=True,
        capture_output=True,
        timeout=40,
        check=False,
    )
    assert health.returncode == 0, health.stdout + health.stderr
    assert "plugin:merlin:merlin" in health.stdout
    assert "Connected" in health.stdout

    server = json.loads((installed_root / ".mcp.json").read_text())["mcpServers"]["merlin"]
    launch_env = env.copy()
    launch_env["CLAUDE_PLUGIN_ROOT"] = str(installed_root)
    launch_env["MERLIN_STATE_DIR"] = str(tmp_path / "merlin-state")
    launch_args = [
        argument.replace("${CLAUDE_PLUGIN_ROOT}", str(installed_root))
        for argument in server["args"]
    ]
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "read_merlin", "arguments": {}},
        },
    ]
    launched = subprocess.run(
        [server["command"], *launch_args],
        cwd=unrelated_cwd,
        env=launch_env,
        input="".join(json.dumps(request) + "\n" for request in requests),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert launched.returncode == 0, launched.stderr
    responses = [json.loads(line) for line in launched.stdout.splitlines()]
    assert responses[0]["result"]["serverInfo"] == {
        "name": "merlin",
        "version": plugin_version,
    }
    assert any(tool["name"] == "read_merlin" for tool in responses[1]["result"]["tools"])
    assert responses[2]["result"]["content"]


def test_native_codex_install_materializes_and_advertises_the_daily_skill(
    tmp_path: Path,
) -> None:
    codex = shutil.which("codex")
    if codex is None:
        pytest.skip("Codex CLI is required for native package installation")

    root = Path(__file__).parents[1]
    release = json.loads((root / "packaging" / "release.json").read_text())
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    env = os.environ.copy()
    env["CODEX_HOME"] = str(codex_home)

    marketplace = subprocess.run(
        [codex, "plugin", "marketplace", "add", str(root), "--json"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert marketplace.returncode == 0, marketplace.stdout + marketplace.stderr
    assert json.loads(marketplace.stdout)["marketplaceName"] == "merlin"

    installation = subprocess.run(
        [codex, "plugin", "add", "merlin@merlin", "--json"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert installation.returncode == 0, installation.stdout + installation.stderr
    installed = json.loads(installation.stdout)
    installed_root = Path(installed["installedPath"])
    assert installed["pluginId"] == "merlin@merlin"
    assert installed["version"] == release["version"]
    assert installed_root.is_relative_to(codex_home)
    assert (
        installed_root / "skills" / "daily-work-reconciliation" / "SKILL.md"
    ).read_text() == (
        root / "skills" / "daily-work-reconciliation" / "SKILL.md"
    ).read_text()
    assert "Use $daily-work-reconciliation" in (
        installed_root
        / "skills"
        / "daily-work-reconciliation"
        / "agents"
        / "openai.yaml"
    ).read_text()

    inventory = subprocess.run(
        [codex, "plugin", "list", "--json"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert inventory.returncode == 0, inventory.stdout + inventory.stderr
    matches = [
        item
        for item in json.loads(inventory.stdout)["installed"]
        if item.get("pluginId") == "merlin@merlin"
    ]
    assert len(matches) == 1
    assert matches[0]["version"] == release["version"]
    assert matches[0]["installed"] is True
    assert matches[0]["enabled"] is True


def test_merlin_manifest_advertises_weekly_update_workflow() -> None:
    root = Path(__file__).parents[1]
    manifest = json.loads((root / ".codex-plugin" / "plugin.json").read_text())
    skill_frontmatter = (root / "skills" / "merlin" / "SKILL.md").read_text().split(
        "---", 2
    )[1]
    metadata = (root / "skills" / "merlin" / "agents" / "openai.yaml").read_text()

    assert "draft concise weekly or project updates" in skill_frontmatter
    assert "weekly or project updates" in manifest["interface"]["longDescription"]
    assert any(
        "draft" in prompt.lower() and "update" in prompt.lower()
        for prompt in manifest["interface"]["defaultPrompt"]
    )
    assert "draft updates" in metadata
    assert "Use $merlin" in metadata


def test_merlin_bundles_the_linear_app() -> None:
    apps = json.loads((Path(__file__).parents[1] / ".app.json").read_text())["apps"]

    assert apps["linear"] == {"id": "asdk_app_69a089a326dc8191b32a3f2553f5be2c"}


def test_merlin_bundles_the_github_app_for_native_reconciliation() -> None:
    apps = json.loads((Path(__file__).parents[1] / ".app.json").read_text())["apps"]

    assert apps["github"] == {"id": "connector_76869538009648d5b282a4bb21c3d157"}


def test_merlin_exposes_context_to_linear_as_a_first_class_flow() -> None:
    root = Path(__file__).parents[1]
    manifest = json.loads((root / ".codex-plugin" / "plugin.json").read_text())
    skill = (root / "skills" / "merlin" / "SKILL.md").read_text()

    assert any(
        "linear" in prompt.lower() and "task" in prompt.lower()
        for prompt in manifest["interface"]["defaultPrompt"]
    )
    assert "task or thread" in skill.split("---", 2)[1].lower()
    assert "## Capture work from context" in merlin_reference("capture")


def test_merlin_bundles_one_shared_linear_label_and_soft_checkout_protocol() -> None:
    root = Path(__file__).parents[1]
    protocol = (root / "skills" / "linear-work-protocol" / "SKILL.md").read_text()
    metadata = (
        root / "skills" / "linear-work-protocol" / "agents" / "openai.yaml"
    ).read_text()
    merlin_skill = (root / "skills" / "merlin" / "SKILL.md").read_text()

    frontmatter = protocol.split("---", 2)[1].lower()
    normalized_protocol = protocol.lower()
    assert "whenever an agent" in frontmatter
    assert "linear issue" in frontmatter
    assert "cold-start-ready context" in frontmatter
    assert "## Default context-derived issues to cold-start ready" in protocol
    assert "once for the current task" in protocol
    assert "Do not fetch it for metadata-only edits" in protocol
    assert "Write for the human owner first" in protocol
    assert "Do not require the user to mention delegation" in protocol
    assert "Tracking-only is an explicit opt-out" in protocol
    assert "invoke the sibling `linear-agent-pickup` skill" in protocol
    assert "captured but not pickup-ready" in protocol
    assert "exactly one descriptive label" in protocol
    assert "`Checked out`" in protocol
    assert "Fresh-read the exact issue" in protocol
    assert "do not begin or continue execution" in normalized_protocol
    assert "Read the issue back" in protocol
    assert "Remove `Checked out`" in protocol
    assert "preserve the descriptive label" in normalized_protocol
    assert "cooperative soft signal" in protocol
    assert "Use $linear-work-protocol" in metadata
    assert "sibling `linear-work-protocol` skill" in merlin_skill


def test_merlin_bundles_the_linear_agent_pickup_workflow() -> None:
    root = Path(__file__).parents[1]
    skill = (root / "skills" / "linear-agent-pickup" / "SKILL.md").read_text()
    metadata = (
        root / "skills" / "linear-agent-pickup" / "agents" / "openai.yaml"
    ).read_text()
    merlin_skill = (root / "skills" / "merlin" / "SKILL.md").read_text()

    assert "human-brief-plus-agent-pickup standard" in skill
    assert "Issue standard — human brief + agent pickup" in skill
    assert "current task's provider-backed read" in skill
    assert "## Run the cold-start gate" in skill
    assert "private agent state" in skill
    assert "Use $linear-agent-pickup" in metadata
    assert "sibling `linear-agent-pickup` skill" in merlin_skill


def test_merlin_shared_comments_use_the_selected_attribution_label() -> None:
    skill = (Path(__file__).parents[1] / "skills" / "merlin" / "SKILL.md").read_text()

    attribution_policy = skill.split("## Attribute shared comments", 1)[1].split(
        "## Check for Merlin updates", 1
    )[0]

    assert "`*✦ Drafted with Merlin*`" in attribution_policy
    assert "own final line" in attribution_policy
    assert "add it only once" in attribution_policy
    assert "inspect the exact outbound body" in attribution_policy
    assert "human supplied the final wording verbatim" in attribution_policy
    assert "mechanical formatting corrections" in attribution_policy
    for unsigned_surface in (
        "issue titles",
        "structured fields",
        "approval previews",
        "generated issue descriptions",
        "existing human-authored text",
    ):
        assert unsigned_surface in attribution_policy
    assert "shared comments approval-gated" in attribution_policy


def test_merlin_issue_workflows_keep_people_as_actors() -> None:
    root = Path(__file__).parents[1]
    issue_workflows = [
        (root / "skills" / "merlin" / "SKILL.md").read_text(),
        (root / "skills" / "linear-agent-pickup" / "SKILL.md").read_text(),
    ]

    for workflow in issue_workflows:
        assert "Write people as actors." in workflow
        assert "Never describe a person as being migrated" in workflow


def test_merlin_bundles_portable_daily_work_reconciliation() -> None:
    root = Path(__file__).parents[1]
    skill_path = root / "skills" / "daily-work-reconciliation" / "SKILL.md"
    metadata_path = (
        root / "skills" / "daily-work-reconciliation" / "agents" / "openai.yaml"
    )
    skill = skill_path.read_text()
    metadata = metadata_path.read_text()
    merlin_skill = (root / "skills" / "merlin" / "SKILL.md").read_text()
    claude_skill = root / "plugins" / "claude" / "skills" / "daily-work-reconciliation"

    frontmatter = skill.split("---", 2)[1]
    assert "name: daily-work-reconciliation" in frontmatter
    assert "complete “what happened today” audit" in frontmatter
    assert "find, track, or revisit unfinished execution lanes" in frontmatter
    assert "Do not use for a routine weekly or project update" in frontmatter
    assert "Use $daily-work-reconciliation" in metadata
    assert "allow_implicit_invocation" not in metadata
    assert claude_skill.resolve() == skill_path.parent
    assert "sibling `daily-work-reconciliation` skill" in merlin_skill


def test_daily_work_reconciliation_fails_closed_at_the_risky_seams() -> None:
    root = Path(__file__).parents[1]
    skill = " ".join(
        (root / "skills" / "daily-work-reconciliation" / "SKILL.md")
        .read_text()
        .split()
    )

    required_contracts = (
        "latest activity inside the day boundary",
        "Exclude subagents",
        "mark T3 coverage partial",
        "If T3 is not installed or not in use, record it as not applicable and continue",
        "label the result `Incomplete` when the gap could change the verdict",
        "Newer activity overrides an older final-looking message",
        "Do not limit the scan to `HEAD` or the current worktree",
        "automatic `t3 checkpoint` commits",
        "Exclude checkpoint commits and duplicate representations from outcome counts",
        "Do not rely on query-string date modifiers alone",
        "An active T3 quality audit can invalidate an inference that a gate is closed",
        "Say `nothing appears lost` only when every material local lane has been checked",
        "mark repository coverage partial",
        "Distributed release state",
        "Production verification",
        "Never report the new revision from the mutation response alone",
        "Do not settle anything",
    )
    for contract in required_contracts:
        assert contract in skill

    assert "Never clean, reset, stash, switch, rebase, or delete preserved work" in skill
    assert "shared providers read-only" in skill
    assert "label the result `Incomplete`" in skill


def test_daily_work_reconciliation_consumes_one_tool_neutral_lane_projection() -> None:
    root = Path(__file__).parents[1]
    skill = " ".join(
        (root / "skills" / "daily-work-reconciliation" / "SKILL.md")
        .read_text()
        .split()
    )

    required_contracts = (
        "Attempt one compatible local-lane projection producer per repository per run.",
        "A worktree-path inventory alone is not a lane projection.",
        "Cope's `inspect-lanes.sh` is the current optional producer",
        "Do not run both producers or combine their outputs.",
        "`local_lane_projection`",
        "no compatible lane projection producer is available",
        "Preserve the producer's schema version, observed time, and cached or partial freshness labels.",
        "Never infer a holder, lease, executor, ownership conflict, or provider status from the projection.",
        "Do not read Cope's savepoint history or decision ledger merely because its scanner supplied the projection.",
    )
    for contract in required_contracts:
        assert contract in skill


def test_merlin_routes_cross_system_passes_and_reuses_lane_projection_safely() -> None:
    root = Path(__file__).parents[1]
    skill = " ".join(
        (root / "skills" / "merlin" / "SKILL.md").read_text().split()
    )
    reconcile = " ".join(merlin_reference("workspace-reconcile").split())

    router_contracts = (
        "a Merlin pass plus recent GitHub, Linear, commit, branch, worktree, or T3 activity",
        "route the whole request to the sibling `daily-work-reconciliation` skill",
        "Do not read Cope's savepoint history or decision ledger unless the user explicitly requests that continuity context.",
    )
    reconcile_contracts = (
        "Read one compatible local-lane projection per relevant repository when local execution could change the reconciliation.",
        "Record it as `local_lane_projection` coverage",
        "Reread the projection with the other approval-bound evidence before apply when it affected the proposed manifest.",
        "A lane projection alone never authorizes a `Checked out` label change or any other provider write.",
    )
    for contract in router_contracts:
        assert contract in skill
    for contract in reconcile_contracts:
        assert contract in reconcile


def test_context_capture_defaults_to_an_explicit_post_capture_gate() -> None:
    capture = merlin_reference("capture").split("## Capture work from context", 1)[1]
    protocol = (
        Path(__file__).parents[1] / "skills" / "linear-work-protocol" / "SKILL.md"
    ).read_text()

    assert "Unless the user explicitly asks for tracking-only capture" in capture
    assert "assume a future assignee will arrive without the source conversation" in capture
    assert "never infer that exception from request brevity or missing delegation language" in capture
    assert "open decisions or questions that affect execution" in capture
    assert "accessible authority and remote baseline" in protocol
    assert "sibling `linear-work-protocol` skill" in capture
    assert "invoke the sibling `linear-agent-pickup` skill" in capture
    assert "captured but not pickup-ready" in capture
    assert "never infer readiness from a rich-looking description" in capture


def test_workspace_import_defaults_created_issues_to_cold_start() -> None:
    workspace_import = merlin_reference("workspace-import").split(
        "## Plan a Linear workspace import", 1
    )[1]

    assert "default every proposed issue to a cold-start-ready description" in workspace_import
    assert "explicitly marks that issue tracking-only" in workspace_import
    assert "do not create a context-thin placeholder" in workspace_import
    assert "every explicit tracking-only exception" in workspace_import
    assert "invoke the sibling `linear-agent-pickup` skill" in workspace_import
    assert "captured but not pickup-ready" in workspace_import


def test_merlin_bundles_the_host_managed_update_workflow() -> None:
    root = Path(__file__).parents[1]
    skill = (root / "skills" / "merlin-update" / "SKILL.md").read_text()
    metadata = (
        root / "skills" / "merlin-update" / "agents" / "openai.yaml"
    ).read_text()

    assert "Codex or Claude plugin manager" in skill
    assert "select the current host explicitly" in skill
    assert "fresh host inventory readback" in skill
    assert "Never edit either host's installed-plugin cache" in skill
    assert "`/reload-plugins`" in skill
    assert "Use $merlin-update" in metadata


def test_merlin_automatically_checks_stable_releases_without_noisy_patch_prompts() -> None:
    root = Path(__file__).parents[1]
    merlin = (root / "skills" / "merlin" / "SKILL.md").read_text()
    updater = (root / "skills" / "merlin-update" / "SKILL.md").read_text()

    for contract in (
        "`check-due`",
        "latest stable GitHub Release",
        "Ignore drafts and prereleases",
        "`check-failed`",
        "`silent_patch_available`",
        "`notice_throttled`",
        "must not block or delay the requested Merlin workflow",
    ):
        assert contract in updater

    assert "owns automatic release notices" in merlin
    assert "never block or delay the requested workflow" in merlin

    assert "once every 24 hours" in updater
    assert "once every seven days" in updater
    assert "`--expected-version`" in updater
    assert "reread the latest stable GitHub Release" in updater


def test_release_docs_explain_version_significance_and_notice_cadence() -> None:
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text()
    template = (root / "docs" / "release-note-template.md").read_text()
    changelog = (root / "CHANGELOG.md").read_text()

    assert "Patch releases are discovered silently" in readme
    assert "at most once every seven days" in readme
    assert "**Version decision:**" in template
    assert "patch, minor, or major" in template
    assert re.search(
        r"silent patch\s+and weekly\s+minor-or-major update notices", changelog
    )


def test_merlin_weekly_update_contract_is_compact_and_scannable() -> None:
    root = Path(__file__).parents[1]
    skill = (root / "skills" / "merlin" / "SKILL.md").read_text()
    style = (
        root / "skills" / "merlin" / "references" / "weekly-update-style.md"
    ).read_text()
    weekly_route = skill.split("## Draft a weekly update", 1)[1]

    assert "`references/weekly-update-style.md`" in weekly_route
    assert "Drafting is read-only" in weekly_route
    assert "Do not require a full Refresh" in weekly_route
    assert "a Cope capability is available" in weekly_route
    assert "Lead with the largest user-facing product change" in weekly_route
    assert "user's latest edited example as the voice authority" in weekly_route
    assert "one paste-ready draft" in weekly_route

    for numeric_example in (
        "`2 major updates`",
        "`4 of 12`",
        "`3 fixes`",
        "`~1,000 users`",
        "`8/12/26`",
    ):
        assert numeric_example in style
    for release_state in (
        "`production readying`",
        "`deployed`",
        "`verified in production`",
    ):
        assert release_state in style
    assert "`M/D/YY`" in style
    assert "Use title case for section headings" in style
    assert "`Where Next`" in style
    assert "name collaborators" in style
    assert "one action per line" in style
    assert "model-like framing" in style
    assert "Move the largest product update above tooling or process news" in style
    assert "Remove citations, provenance notes, and workflow mechanics" in style


def test_merlin_repository_declares_one_local_plugin_marketplace() -> None:
    root = Path(__file__).parents[1]
    marketplace = json.loads(
        (root / ".agents" / "plugins" / "marketplace.json").read_text()
    )

    assert marketplace["name"] == "merlin"
    assert marketplace["interface"] == {"displayName": "Merlin"}
    assert marketplace["plugins"] == [
        {
            "name": "merlin",
            "source": {"source": "local", "path": "."},
            "policy": {
                "installation": "AVAILABLE",
                "authentication": "ON_INSTALL",
            },
            "category": "Productivity",
        }
    ]


def test_readme_documents_one_release_for_both_native_hosts() -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text()

    assert "codex plugin add merlin@merlin --json" in readme
    assert "claude plugin install merlin@merlin" in readme
    assert "--host codex" in readme
    assert "--host claude" in readme
    assert "supports Codex only" not in readme
