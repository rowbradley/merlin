#!/usr/bin/env python3
"""Check or write host artifacts derived from Merlin's shared package metadata."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys


DEFAULT_ROOT = Path(__file__).resolve().parents[1]
SHARED_MANIFEST_FIELDS = ("name", "version", "description", "author")


def _document(server: dict[str, object]) -> str:
    return json.dumps({"mcpServers": {"merlin": server}}, indent=2) + "\n"


def _load_object(path: Path) -> dict[str, object]:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"could not read {path}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _manifest_artifact(path: Path, release: dict[str, object]) -> str:
    manifest = _load_object(path)
    for field in SHARED_MANIFEST_FIELDS:
        manifest[field] = release[field]
    return json.dumps(manifest, indent=2) + "\n"


def _server_artifact(path: Path, version: object) -> str:
    if not isinstance(version, str) or not version:
        raise ValueError("packaging/release.json must contain a version")
    source = path.read_text()
    expected, replacements = re.subn(
        r'("serverInfo": \{"name": "merlin", "version": ")[^"]+("\})',
        rf"\g<1>{version}\g<2>",
        source,
    )
    if replacements != 1:
        raise ValueError("could not identify exactly one Merlin server version")
    return expected


def _runtime_artifact(path: Path, version: object) -> str:
    if not isinstance(version, str) or not version:
        raise ValueError("packaging/release.json must contain a version")
    source = path.read_text()
    expected, replacements = re.subn(
        r'(__version__ = ")[^"]+("\n)',
        rf"\g<1>{version}\g<2>",
        source,
    )
    if replacements != 1:
        raise ValueError("could not identify exactly one Merlin runtime version")
    return expected


def _expected_artifacts(root: Path) -> dict[Path, str]:
    release = _load_object(root / "packaging" / "release.json")
    missing_fields = [field for field in SHARED_MANIFEST_FIELDS if field not in release]
    if missing_fields:
        raise ValueError(
            "packaging/release.json is missing: " + ", ".join(missing_fields)
        )
    shared_mcp = _load_object(root / "packaging" / "mcp.json")
    if shared_mcp.get("name") != release["name"]:
        raise ValueError("shared MCP and release names differ")
    common = {
        "title": shared_mcp["title"],
        "description": shared_mcp["description"],
    }
    codex_manifest = root / ".codex-plugin" / "plugin.json"
    claude_manifest = root / "plugins" / "claude" / ".claude-plugin" / "plugin.json"
    server_source = root / "merlin_server" / "server.py"
    runtime_source = root / "merlin_server" / "__init__.py"
    return {
        codex_manifest: _manifest_artifact(codex_manifest, release),
        claude_manifest: _manifest_artifact(claude_manifest, release),
        root / ".mcp.json": _document(
            {
                **common,
                "cwd": ".",
                "command": "python3",
                "args": ["-B", "-m", "merlin_server.server"],
            }
        ),
        root / "plugins" / "claude" / ".mcp.json": _document(
            {
                **common,
                "command": "python3",
                "args": [
                    "-I",
                    "-B",
                    "${CLAUDE_PLUGIN_ROOT}/run_merlin_server.py",
                ],
            }
        ),
        server_source: _server_artifact(server_source, release["version"]),
        runtime_source: _runtime_artifact(runtime_source, release["version"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--check",
        action="store_true",
        help="fail if a host artifact differs from its shared source",
    )
    action.add_argument(
        "--write",
        action="store_true",
        help="rewrite host artifacts from their shared sources",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help=argparse.SUPPRESS,
    )
    arguments = parser.parse_args()
    root = arguments.root.resolve()

    try:
        expected_artifacts = _expected_artifacts(root)
    except (KeyError, OSError, ValueError) as error:
        print(f"could not derive plugin artifacts: {error}", file=sys.stderr)
        return 1

    drifted: list[Path] = []
    for path, expected in expected_artifacts.items():
        actual = path.read_text() if path.exists() else None
        if arguments.check:
            if actual != expected:
                drifted.append(path.relative_to(root))
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(expected)

    if drifted:
        print(
            "generated plugin artifact drift: "
            + ", ".join(str(path) for path in drifted),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
