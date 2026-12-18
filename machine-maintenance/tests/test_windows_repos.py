from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import locations
from mm.proc import ProcResult
from mm.sections import windows_repos


def git(home: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"},
    ).stdout.strip()


def environment(home: Path):
    """A host view whose %TEMP% lies under ``home``, never the machine's own.

    The audit counts stray git checkouts in the ``Temp`` folder under
    %LOCALAPPDATA%, so a view that inherited the real variable would scan the
    host's temporary directory and fail wherever that holds a checkout.
    """
    return locations.Environment(
        "windows",
        str(home),
        {
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
        },
    )


def merged_worktree(home: Path, name="repo"):
    repository = home / name
    git(home, "init", "-b", "main", str(repository))
    git(
        home,
        "-C",
        str(repository),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    git(home, "-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD")
    parent = home / f"{name}-worktrees"
    parent.mkdir()
    worktree = parent / "merged"
    git(home, "-C", str(repository), "worktree", "add", "--detach", str(worktree))
    return repository, worktree


def test_repo_census_and_merged_worktree_evidence(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repository, worktree = merged_worktree(home)
    result = windows_repos.run(environment(home), repo_roots=str(home))
    assert result.raw["repo_count"] == 1
    assert result.raw["worktrees"][0]["parent_repo"] == str(repository)
    merged = next(
        item for item in result.findings if item.kind == "worktree_merged_clean"
    )
    assert merged.path == str(worktree)
    assert merged.audited_head == merged.tip_sha
    assert merged.merge_proof == "ancestor"
    assert f"git -C '{repository}'" in merged.action_on_approval
    assert 'git -C "' not in merged.action_on_approval


def test_suggested_command_preserves_powershell_metacharacters(tmp_path: Path) -> None:
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None:
        pytest.skip("PowerShell is required to execute the suggested command")
    home = tmp_path / "home"
    home.mkdir()
    repository, worktree = merged_worktree(home, "repo$`'")
    result = windows_repos.run(environment(home), repo_roots=str(home))
    merged = next(
        item for item in result.findings if item.kind == "worktree_merged_clean"
    )
    assert f"git -C '{str(repository).replace(chr(39), chr(39) * 2)}'" in (
        merged.action_on_approval
    )

    completed = subprocess.run(
        [shell, "-NoProfile", "-Command", merged.action_on_approval],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert not worktree.exists()
    assert repository.exists()


def test_empty_parent_and_temp_checkouts_are_counted(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "empty-worktrees").mkdir(parents=True)
    temp = tmp_path / "local" / "Temp"
    (temp / "stray" / ".git").mkdir(parents=True)
    env = locations.Environment(
        "windows",
        str(home),
        {"USERPROFILE": str(home), "LOCALAPPDATA": str(tmp_path / "local")},
    )
    result = windows_repos.run(env, repo_roots=str(home))
    assert result.raw["stale_worktree_count"] == 2
    assert result.raw["temp_git_dir_count"] == 1
    assert {item.kind for item in result.findings} == {
        "worktree_empty_parent",
        "temp_stray_git_dirs",
    }


def test_corrupt_repository_is_finding_not_clean(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "broken" / ".git").mkdir(parents=True)
    result = windows_repos.run(environment(home), repo_roots=str(home))
    assert result.raw["repo_count"] == 0
    assert [item.kind for item in result.findings] == ["repo_corrupt_git"]
    assert result.clean == ()


def fake_git(failure=""):
    def run(argv, **kwargs):
        command = " ".join(argv)
        if failure and failure in command:
            return ProcResult(argv=argv, exit_code=-1, error="simulated failure")
        if "symbolic-ref" in argv or "merge-base" in argv:
            return ProcResult(argv=argv, exit_code=1)
        if "--abbrev-ref" in argv:
            stdout = "main"
        elif "rev-parse" in argv and "HEAD" in argv:
            stdout = "a" * 40
        elif "--absolute-git-dir" in argv:
            stdout = "/nonexistent/git/dir"
        else:
            stdout = ""
        return ProcResult(argv=argv, exit_code=0, stdout=stdout)

    return run


def worktree_result(tmp_path: Path, failure=""):
    home = tmp_path / "home"
    worktree = home / "repo-worktrees" / "wt"
    (worktree / ".git").mkdir(parents=True)
    (home / "repo").mkdir()
    return windows_repos.run(
        environment(home), repo_roots=str(home), runner=fake_git(failure)
    )


@pytest.mark.parametrize(
    "failure",
    [
        "--abbrev-ref",
        "rev-parse HEAD",
        "status --porcelain",
        "--absolute-git-dir",
        "--verify",
        "merge-base",
    ],
)
def test_failed_worktree_probe_is_blocked_never_delete(
    tmp_path: Path, failure: str
) -> None:
    result = worktree_result(tmp_path, failure)
    assert result.raw["worktrees"][0]["classification"] == "blocked"
    assert result.raw["worktrees"][0]["dirty_files"] is None
    assert result.blocked
    assert not any(item.classification == "safe-mechanical" for item in result.findings)
    assert "dirty: unknown" in result.findings[0].what
    assert "dirty files: unknown" in result.findings[0].evidence


@pytest.mark.parametrize(
    "failure", ["status --porcelain", "branch --format", "worktree list"]
)
def test_failed_repository_probe_blocks_raw_values(
    tmp_path: Path, failure: str
) -> None:
    home = tmp_path / "home"
    (home / "repo" / ".git").mkdir(parents=True)
    result = windows_repos.run(
        environment(home), repo_roots=str(home), runner=fake_git(failure)
    )
    assert result.blocked
    assert result.raw["repos"][0]["dirty_files"] is None
    assert result.clean == ()


def test_revparse_spawn_failure_is_blocked_not_corrupt(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "repo" / ".git").mkdir(parents=True)
    result = windows_repos.run(
        environment(home), repo_roots=str(home), runner=fake_git("--abbrev-ref")
    )
    assert result.blocked
    assert result.raw["repos"] == []
    assert not any(item.kind == "repo_corrupt_git" for item in result.findings)


def test_plain_folder_under_worktree_parent_is_ignored(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "repo-worktrees" / "scratch").mkdir(parents=True)
    result = windows_repos.run(
        environment(home), repo_roots=str(home), runner=fake_git()
    )
    assert result.raw["worktrees"] == []
    assert result.raw["stale_worktree_count"] == 0
    assert result.blocked == ()
    assert result.findings == ()


def test_unreadable_worktree_git_entry_is_blocked(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    child = home / "repo-worktrees" / "scratch"
    child.mkdir(parents=True)
    real_stat = os.stat

    def denied(path, *args, **kwargs):
        if os.fspath(path) == str(child / ".git"):
            raise PermissionError("denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(windows_repos.os, "stat", denied)
    result = windows_repos.run(
        environment(home), repo_roots=str(home), runner=fake_git()
    )
    assert result.blocked
    assert result.raw["worktrees"] == []


def test_missing_origin_main_is_not_a_probe_failure(tmp_path: Path) -> None:
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if "show-ref" in argv:
            return ProcResult(argv=argv, exit_code=1)
        if "--verify" in argv or "merge-base" in argv:
            return ProcResult(argv=argv, exit_code=128, stderr="missing ref")
        return fake_git()(argv, **kwargs)

    worktree_result(tmp_path)
    result = windows_repos.run(
        environment(tmp_path / "home"),
        repo_roots=str(tmp_path / "home"),
        runner=runner,
    )
    assert result.blocked == ()
    assert result.raw["worktrees"][0]["classification"] == "unknown"
    assert not any("merge-base" in argv for argv in calls)


def test_duplicate_roots_do_not_duplicate_findings(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _, worktree = merged_worktree(home)
    result = windows_repos.run(environment(home), repo_roots=f"{home},{home}")
    assert [item.path for item in result.findings].count(str(worktree)) == 1
