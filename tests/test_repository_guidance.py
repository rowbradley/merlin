"""Delivery contract for project-level agent instructions."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_codex_project_guidance_is_shipped_at_the_repository_root() -> None:
    guidance = (ROOT / "AGENTS.md").read_text()

    assert not (ROOT / "AGENTS.override.md").exists()
    assert "## Product invariants" in guidance
    assert "## Architecture" in guidance
    assert "## Verification" in guidance


def test_claude_project_guidance_imports_the_canonical_instructions() -> None:
    claude_guidance = (ROOT / "CLAUDE.md").read_text()

    assert "@AGENTS.md" in claude_guidance.splitlines()
    assert "versioning and update-notification policy" in claude_guidance


def test_repository_guidance_defines_pre_one_point_zero_release_significance() -> None:
    guidance = (ROOT / "AGENTS.md").read_text()

    versioning = guidance.split("## Versioning and update notifications", 1)[1].split(
        "## Architecture", 1
    )[0]

    assert "Patch (`0.x.y`)" in versioning
    assert "must not proactively notify" in versioning
    assert "Minor (`0.x.0`)" in versioning
    assert "eligible for a proactive update notice" in versioning
    assert "highest bump required" in versioning
    assert "Never hide breaking behavior or required user action in a patch" in versioning
    assert "at most once every seven days" in versioning


def test_repository_guidance_reuses_only_informed_external_write_approval() -> None:
    guidance = (ROOT / "AGENTS.md").read_text()

    assert "Consequential external writes require informed human approval" in guidance
    assert "A later exact manifest within those facts is" in guidance
    assert "verification, not a second decision" in guidance
    assert "Every shared update remains approval-gated" not in guidance


def test_documented_backup_command_runs_from_any_working_directory(tmp_path: Path) -> None:
    skill = (ROOT / "skills" / "merlin" / "references" / "refresh.md").read_text()
    documented = re.search(r"`([^`]*merlin_server\.state_cli backup --reason manual)`", skill)
    assert documented is not None
    environment = {
        **os.environ,
        "MERLIN_STATE_DIR": str(tmp_path / "state"),
        "MERLIN_BACKUP_DIR": str(tmp_path / "backups"),
    }
    elsewhere = tmp_path / "elsewhere"
    shadow = elsewhere / "merlin_server"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("")
    (shadow / "state_cli.py").write_text("raise SystemExit('ran the working directory copy')\n")

    for skill_directory in (ROOT / "skills" / "merlin", ROOT / "plugins" / "claude" / "skills" / "merlin"):
        command = documented.group(1).replace("<skill-directory>", str(skill_directory))
        command = command.replace("python3", sys.executable)
        subprocess.run(
            command.replace("backup --reason manual", "migrate"),
            shell=True,
            cwd=elsewhere,
            env=environment,
            check=True,
            capture_output=True,
        )
        result = subprocess.run(
            command, shell=True, cwd=elsewhere, env=environment, text=True, capture_output=True, check=False
        )

        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["integrity_check"] == "ok"
