"""Delivery contract for project-level agent instructions."""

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
