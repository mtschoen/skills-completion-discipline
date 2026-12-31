"""Windows audit failure contracts with injected probes and real Git fixtures."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import cli, findings, locations
from mm.sections import SectionResult, windows_repos

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
PROCESS_TIMEOUT = int(os.environ.get("MACHINE_MAINTENANCE_TEST_TIMEOUT", "180"))


def _pwsh() -> str:
    resolved = shutil.which("pwsh")
    assert resolved is not None, "Native Windows regression tests require pwsh"
    return resolved


def _git_environment(home: Path) -> dict[str, str]:
    return {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def _run_git(home: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [shutil.which("git") or "git", *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=PROCESS_TIMEOUT,
        env=_git_environment(home),
    )


def _create_merged_worktree(
    home: Path,
    root: Path,
    name: str,
    *,
    worktree_leaf: str = "merged",
    worktree_parent: Path | None = None,
):
    repository = root / name
    _run_git(home, "init", "-b", "main", str(repository))
    _run_git(
        home,
        "-C",
        str(repository),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    _run_git(
        home, "-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD"
    )
    parent = worktree_parent or root / f"{name}-worktrees"
    parent.mkdir(parents=True)
    worktree = parent / worktree_leaf
    _run_git(home, "-C", str(repository), "worktree", "add", "--detach", str(worktree))
    return worktree, parent


def _merged_worktree_findings(output_dir: Path) -> list[dict]:
    records = json.loads((output_dir / "findings.json").read_text(encoding="utf-8-sig"))
    return [item for item in records if item["kind"] == "worktree_merged_clean"]


def _environment(home: Path, local: Path):
    return locations.Environment(
        "windows",
        str(home),
        {
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
            "LOCALAPPDATA": str(local),
        },
    )


def test_locked_temp_directory_is_blocked_not_clean(
    tmp_path: Path, monkeypatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    local = tmp_path / "local"
    locked = local / "Temp" / "locked"
    stray = local / "Temp" / "stray"
    (locked / ".git").mkdir(parents=True)
    (stray / ".git").mkdir(parents=True)
    real_stat = os.stat

    def guarded_stat(path, *args, **kwargs):
        if os.fspath(path) == str(locked / ".git"):
            raise PermissionError("Access denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(windows_repos.os, "stat", guarded_stat)
    result = windows_repos.run(_environment(home, local), repo_roots=str(home))
    assert result.raw["temp_git_dir_count"] == 1
    assert any(f"Could not inspect {locked}" in line for line in result.blocked)
    assert not any("No stale worktrees found" in line for line in result.clean)


def test_unreadable_repository_child_preserves_readable_result(
    tmp_path: Path, monkeypatch
) -> None:
    home = tmp_path / "home"
    readable = home / "readable"
    denied = home / "denied"
    (readable / ".git").mkdir(parents=True)
    (denied / ".git").mkdir(parents=True)
    (home / "plain").mkdir()
    real_stat = os.stat

    def guarded_stat(path, *args, **kwargs):
        if os.fspath(path) == str(denied / ".git"):
            raise PermissionError("Access denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(windows_repos.os, "stat", guarded_stat)
    result = windows_repos.run(
        _environment(home, tmp_path / "local"), repo_roots=str(home)
    )
    assert any(f"Could not inspect {denied}" in line for line in result.blocked)
    assert not any("plain" in line for line in result.blocked)
    assert not any("No stale worktrees found" in line for line in result.clean)


def test_final_clock_summary_renders_unknown_as_unknown(tmp_path: Path) -> None:
    paths = findings.publish(
        tmp_path / "out",
        os_name="windows",
        raw={"os": {"w32tm_synced": None, "w32tm_source": "Unknown"}},
    )
    report = paths.report.read_text(encoding="utf-8")
    assert "w32tm sync state: unknown (Source: Unknown)" in report
    raw = json.loads((paths.raw / "os.json").read_text(encoding="utf-8"))
    assert raw["w32tm_synced"] is None


def test_windows_audit_output_failure_is_visible(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    environment = locations.Environment("windows", "C:\\Users\\test", {})
    monkeypatch.setattr(cli.locations, "host_environment", lambda: environment)
    monkeypatch.setattr(cli.env, "run", lambda *args, **kwargs: SectionResult())
    output_file = tmp_path / "out"
    output_file.write_text("not a directory", encoding="utf-8")
    status = cli.main(["audit", "--sections", "env", "--output-dir", str(output_file)])
    assert status != 0
    assert "Audit complete" not in capsys.readouterr().out
