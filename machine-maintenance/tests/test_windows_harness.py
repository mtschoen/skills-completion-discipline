from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import locations
from mm.measure import TreeMeasure
from mm.proc import ProcResult
from mm.sections import windows_harness


def environment(home: Path):
    return locations.Environment(
        "windows", str(home), {**os.environ, "USERPROFILE": str(home)}
    )


def npm_result(stdout="{}", exit_code=0, **kwargs):
    return ProcResult(argv=("npm",), exit_code=exit_code, stdout=stdout, **kwargs)


def run(home: Path, result=None):
    home.mkdir(exist_ok=True)
    return windows_harness.run(
        environment(home),
        runner=lambda *args, **kwargs: result or npm_result(),
        measure=lambda path, **kwargs: TreeMeasure(path, True, 10, 1),
    )


@pytest.mark.parametrize(
    ("result", "category"),
    [
        (npm_result(), "clean"),
        (
            npm_result('{"left-pad":{"current":"1","wanted":"1.1","latest":"2"}}', 1),
            "finding",
        ),
        (npm_result("{}", 2), "blocked"),
        (npm_result("not-json"), "blocked"),
        (npm_result('{"error":{}}'), "blocked"),
        (
            npm_result('{"left-pad":{"current":"1","wanted":"1.1","latest":"2"}}'),
            "blocked",
        ),
        (npm_result("{}", 1), "blocked"),
        (npm_result("", -1, timed_out=True, error="timeout"), "blocked"),
    ],
)
def test_npm_contract(tmp_path: Path, result, category) -> None:
    result_data = run(tmp_path / "home", result)
    if category == "clean":
        assert result_data.raw["npm_global_outdated"] == {}
        assert "npm reported no outdated global packages" in result_data.clean
    elif category == "finding":
        assert result_data.raw["npm_global_outdated"]["left-pad"]["latest"] == "2"
        assert any(item.kind == "npm_global_outdated" for item in result_data.findings)
    else:
        assert result_data.raw["npm_global_outdated"] is None
        assert any("npm outdated -g" in line for line in result_data.blocked)


@pytest.mark.parametrize("file_name", [".claude/settings.json", ".claude.json"])
def test_malformed_json_is_blocked_not_clean(tmp_path: Path, file_name: str) -> None:
    home = tmp_path / "home"
    target = home / file_name
    target.parent.mkdir(parents=True)
    target.write_text("{not json", encoding="utf-8")
    result = run(home)
    assert any("Failed to parse" in line for line in result.blocked)
    fields = (
        ("missing_hook_paths", "hooks_without_timeout")
        if "settings" in file_name
        else ("unresolved_mcp", "stale_project_keys")
    )
    for field in fields:
        assert result.raw[field] is None


def test_url_only_mcp_and_missing_local_command(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    missing = tmp_path / "missing.exe"
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "remote": {"type": "http", "url": "https://example.invalid"},
                    "broken": {"command": str(missing)},
                }
            }
        ),
        encoding="utf-8",
    )
    result = run(home)
    assert result.raw["unresolved_mcp"] == [f"broken: {missing}"]
    assert any(item.kind == "mcp_command_unresolved" for item in result.findings)


def test_unreadable_model_config_blocks_clean_claim(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".config" / "opencode" / "opencode.json").mkdir(parents=True)
    result = run(home)
    assert result.raw["retired_model_hits"] is None
    assert not any("retired model IDs" in line for line in result.clean)


def test_failed_project_inspection_preserves_clean_mcp(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {"local": {"command": "python"}},
                "projects": {str(tmp_path / "project") + "\0": {}},
            }
        ),
        encoding="utf-8",
    )
    result = run(home)
    assert result.raw["stale_project_keys"] is None
    assert result.raw["unresolved_mcp"] == []
    assert any("Project key inspection failed" in line for line in result.blocked)
    assert any("MCP server commands" in line for line in result.clean)


def test_failed_mcp_inspection_preserves_stale_project_result(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    stale = str(tmp_path / "missing")
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {"local": {"command": "bad\0command"}},
                "projects": {stale: {}},
            }
        ),
        encoding="utf-8",
    )
    result = run(home)
    assert result.raw["unresolved_mcp"] is None
    assert result.raw["stale_project_keys"] == [stale]
    assert any("MCP command inspection failed" in line for line in result.blocked)
    assert not any("Project key inspection failed" in line for line in result.blocked)


def test_windows_home_hook_path_does_not_crash(monkeypatch) -> None:
    monkeypatch.setattr(windows_harness.os.path, "isfile", lambda path: True)
    monkeypatch.setattr(windows_harness.os.path, "exists", lambda path: False)
    monkeypatch.setattr(
        windows_harness,
        "_load_json",
        lambda path: {
            "hooks": {
                "PreToolUse": [
                    {
                        "hooks": [
                            {
                                "command": "$HOME\\.claude\\hooks\\missing.py",
                                "timeout": 10,
                            }
                        ]
                    }
                ]
            }
        },
    )
    findings, missing, _, blocked = windows_harness._hooks(r"C:\Users\person")
    assert missing == [r"PreToolUse: C:\Users\person\.claude\hooks\missing.py"]
    assert findings and findings[0].kind == "claude_hook_missing_script"
    assert blocked == []


def test_plugin_cache_requires_valid_registry(tmp_path: Path) -> None:
    home = tmp_path / "home"
    clone = home / ".claude" / "plugins" / "cache" / "temp_git_old"
    clone.mkdir(parents=True)
    result = run(home)
    assert result.raw["stale_plugin_cache"] is None
    assert any(
        "Plugin registry could not be verified" in line for line in result.blocked
    )
    registry = home / ".claude" / "plugins" / "installed_plugins.json"
    registry.write_text('{"plugins":{}}', encoding="utf-8")
    verified = run(home)
    assert verified.raw["stale_plugin_cache"] == [str(clone)]
    assert any(item.kind == "plugin_cache_stale" for item in verified.findings)
