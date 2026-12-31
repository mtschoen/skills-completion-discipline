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
from mm.sections import repos, windows_repos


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


def merged_worktree(home: Path, name="repo", *, bucket=None):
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
    parent = home / (bucket or f"{name}-worktrees")
    parent.mkdir(parents=True)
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


@pytest.mark.parametrize("os_name", ["linux", "windows"])
@pytest.mark.parametrize(
    ("bucket", "absent_bucket"),
    [
        pytest.param("repo-worktrees", "absent-worktrees", id="sibling"),
        pytest.param(
            ".worktrees/repo", ".worktrees/absent", id="home-layout-issue-8417"
        ),
    ],
)
def test_only_registered_linked_worktrees_are_safe_issue_191(
    tmp_path: Path, os_name: str, bucket: str, absent_bucket: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repository, linked = merged_worktree(home, bucket=bucket)
    clones = [
        linked.parent / "clone",
        linked.parent / "separate",
        home / absent_bucket / "clone",
    ]
    clones[-1].parent.mkdir()
    for clone in clones:
        options = (
            [f"--separate-git-dir={tmp_path / 'git-storage'}"]
            if clone.name == "separate"
            else []
        )
        git(home, "clone", *options, str(repository), str(clone))
    other_repository, _ = merged_worktree(home, "other")
    foreign = linked.parent / "foreign"
    git(home, "-C", str(other_repository), "worktree", "add", "--detach", str(foreign))
    reused = linked.parent / "reused"
    git(home, "-C", str(repository), "worktree", "add", "--detach", str(reused))
    reused.rename(tmp_path / "parked")
    git(home, "-C", str(other_repository), "worktree", "add", "--detach", str(reused))
    copied = linked.parent / "copied"
    shutil.copytree(linked, copied)

    result = repos.run(
        locations.Environment(os_name, str(home), environment(home).variables)
    )

    by_path = {item.path: item for item in result.findings}
    assert result.blocked == ()
    assert by_path[str(linked)].kind == "worktree_merged_clean"
    assert by_path[str(linked)].classification == "safe-mechanical"
    assert [by_path[str(path)].kind for path in clones] == ["worktree_needs_review"] * 3
    unregistered = (foreign, copied, reused)
    for path, reason in [(path, "standalone clone") for path in clones] + [
        (foreign, "does not list"),
        (copied, "does not list"),
        (reused, "different repository"),
    ]:
        item = by_path[str(path)]
        assert item.kind == "worktree_needs_review"
        assert item.classification == "needs-judgment"
        assert reason in item.evidence
    if os_name == "windows":
        rows = {row["path"]: row for row in result.raw["worktrees"]}
        assert [rows[str(path)]["classification"] for path in clones] == [
            "standalone-clone"
        ] * 3
        assert [rows[str(path)]["classification"] for path in unregistered] == [
            "unregistered-worktree"
        ] * 3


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


@pytest.mark.parametrize(
    "bucket",
    [
        pytest.param("empty-worktrees", id="sibling"),
        pytest.param(".worktrees/empty", id="home-layout-issue-8417"),
    ],
)
def test_empty_parent_and_temp_checkouts_are_counted(
    tmp_path: Path, bucket: str
) -> None:
    home = tmp_path / "home"
    empty_parent = home / bucket
    empty_parent.mkdir(parents=True)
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
    empty = next(
        item for item in result.findings if item.kind == "worktree_empty_parent"
    )
    assert (empty.path, empty.precondition) == (str(empty_parent), "dir_empty")


def test_corrupt_repository_is_finding_not_clean(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "broken" / ".git").mkdir(parents=True)
    result = windows_repos.run(environment(home), repo_roots=str(home))
    assert result.raw["repo_count"] == 0
    assert [item.kind for item in result.findings] == ["repo_corrupt_git"]
    assert result.clean == ()


def fake_git(failure="", *, worktree=None, parent=None, output=None):
    def run(argv, **kwargs):
        command = " ".join(argv)
        if (
            failure
            and failure in command
            and (worktree is None or argv[2] == str(worktree) or "-z" in argv)
        ):
            return ProcResult(argv=argv, exit_code=-1, error="simulated failure")
        if "symbolic-ref" in argv or ("merge-base" in argv and worktree is None):
            return ProcResult(argv=argv, exit_code=1)
        if "--abbrev-ref" in argv:
            stdout = "main"
        elif "rev-parse" in argv and "HEAD" in argv:
            stdout = "a" * 40
        elif "--absolute-git-dir" in argv:
            stdout = str(parent / ".git" / "worktrees" / worktree.name)
        elif "--git-common-dir" in argv:
            stdout = str(parent / ".git")
        elif "-z" in argv:
            stdout = (
                f"worktree {parent}\0HEAD {'a' * 40}\0branch refs/heads/main\0\0"
                f"worktree {worktree}\0HEAD {'a' * 40}\0detached\0\0"
                if output is None
                else output
            )
        else:
            stdout = ""
        return ProcResult(argv=argv, exit_code=0, stdout=stdout)

    return run


def fake_checkout(tmp_path: Path, bucket="repo-worktrees"):
    home = tmp_path / "home"
    worktree = home / bucket / "wt"
    worktree.mkdir(parents=True)
    parent = home / "repo"
    git_dir = parent / ".git" / "worktrees" / "wt"
    git_dir.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    return home, parent, worktree


@pytest.mark.parametrize("os_name", ["linux", "windows"])
@pytest.mark.parametrize(
    "bucket",
    [
        pytest.param("repo-worktrees", id="sibling"),
        pytest.param(".worktrees/repo", id="home-layout-issue-8417"),
    ],
)
def test_locked_worktree_needs_review_without_descending_into_it(
    tmp_path: Path, os_name: str, bucket: str
) -> None:
    home, parent, worktree = fake_checkout(tmp_path, bucket)
    (parent / ".git" / "worktrees" / "wt" / "locked").touch()
    (worktree / "nested" / ".git").mkdir(parents=True)

    result = repos.run(
        locations.Environment(os_name, str(home), environment(home).variables),
        runner=fake_git(parent=parent, worktree=worktree),
    )

    assert result.raw["stale_worktree_count"] == 1
    assert [(item.path, item.kind) for item in result.findings] == [
        (str(worktree), "worktree_needs_review")
    ]
    assert "locked" in result.findings[0].what.lower()


@pytest.mark.parametrize("os_name", ["linux", "windows"])
@pytest.mark.parametrize(
    "bucket",
    [
        pytest.param("missing-worktrees", id="sibling"),
        pytest.param(".worktrees/missing", id="home-layout-issue-8417"),
    ],
)
def test_linked_worktree_with_missing_parent_needs_review(
    tmp_path: Path, os_name: str, bucket: str
) -> None:
    home, repository, worktree = fake_checkout(tmp_path, bucket)

    result = repos.run(
        locations.Environment(os_name, str(home), environment(home).variables),
        runner=fake_git(parent=repository, worktree=worktree),
    )

    assert [(item.path, item.kind) for item in result.findings] == [
        (str(worktree), "worktree_needs_review")
    ]
    assert repr(str(home / "missing")) in result.findings[0].evidence


def worktree_result(tmp_path: Path, failure=""):
    home, parent, worktree = fake_checkout(tmp_path)
    return windows_repos.run(
        environment(home),
        repo_roots=str(home),
        runner=fake_git(failure, parent=parent, worktree=worktree),
    )


@pytest.mark.parametrize(
    "failure",
    [
        "--abbrev-ref",
        "rev-parse HEAD",
        "status --porcelain",
        "--absolute-git-dir",
        "--git-common-dir",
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
    finding = next(
        item for item in result.findings if item.kind == "worktree_needs_review"
    )
    assert "dirty: unknown" in finding.what
    assert "dirty files: unknown" in finding.evidence


@pytest.mark.parametrize("os_name", ["linux", "windows"])
@pytest.mark.parametrize(
    ("failure", "output", "diagnostic"),
    [
        ("worktree list --porcelain -z", None, "failed"),
        ("", "worktree /tmp/parent\0\0worktree relative\0\0", "uninterpretable"),
        ("", "worktree /tmp/parent\0", "uninterpretable"),
        ("", "HEAD a\0\0", "uninterpretable"),
    ],
)
def test_unavailable_parent_registration_is_blocked(
    tmp_path, os_name, failure, output, diagnostic
):
    home, parent, worktree = fake_checkout(tmp_path)
    result = repos.run(
        locations.Environment(os_name, str(home), environment(home).variables),
        runner=fake_git(failure, parent=parent, worktree=worktree, output=output),
    )
    assert len(result.blocked) == 1
    assert "git worktree list --porcelain -z" in result.blocked[0]
    assert diagnostic in result.blocked[0]
    assert result.clean == ()
    assert [(item.kind, item.classification) for item in result.findings] == [
        ("worktree_needs_review", "needs-judgment")
    ]
    if os_name == "windows":
        assert result.raw["worktrees"][0]["classification"] == "blocked"
        assert result.raw["worktrees"][0]["dirty_files"] is None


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
    home, parent, worktree = fake_checkout(tmp_path)
    git_runner = fake_git(parent=parent, worktree=worktree)

    def runner(argv, **kwargs):
        calls.append(argv)
        if "show-ref" in argv:
            return ProcResult(argv=argv, exit_code=1)
        if "--verify" in argv or "merge-base" in argv:
            return ProcResult(argv=argv, exit_code=128, stderr="missing ref")
        return git_runner(argv, **kwargs)

    result = windows_repos.run(
        environment(home),
        repo_roots=str(home),
        runner=runner,
    )
    assert result.blocked == ()
    assert result.raw["worktrees"][0]["classification"] == "unknown"
    assert not any("merge-base" in argv for argv in calls)


@pytest.mark.parametrize("os_name", ["linux", "windows"])
@pytest.mark.parametrize("reason", ["prunable", "prunable stale backlink"])
def test_prunable_registration_cannot_authorize_removal(tmp_path, os_name, reason):
    home, parent, worktree = fake_checkout(tmp_path)
    output = (
        f"worktree {parent}\0HEAD head\0\0worktree {worktree}\0HEAD head\0{reason}\0\0"
    )
    result = repos.run(
        locations.Environment(os_name, str(home), environment(home).variables),
        runner=fake_git(parent=parent, worktree=worktree, output=output),
    )
    assert result.blocked == ()
    assert [(item.kind, item.classification) for item in result.findings] == [
        ("worktree_needs_review", "needs-judgment")
    ]
    assert "does not list" in result.findings[0].evidence


def test_duplicate_roots_do_not_duplicate_findings(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _, worktree = merged_worktree(home)
    result = windows_repos.run(environment(home), repo_roots=f"{home},{home}")
    assert [item.path for item in result.findings].count(str(worktree)) == 1
