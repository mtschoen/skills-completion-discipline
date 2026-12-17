import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
MM_PY = SCRIPTS_DIR / "mm.py"
PROCESS_TIMEOUT = 120


def _tool(name: str) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        pytest.skip(f"{name} not found on PATH")
    return resolved


def _git(home: Path, *arguments: str) -> str:
    result = subprocess.run(
        [_tool("git"), *arguments],
        capture_output=True,
        text=True,
        check=True,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    return result.stdout.strip()


@pytest.fixture
def audited_worktree(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    repository = tmp_path / "project"
    worktree = tmp_path / "project-worktrees" / "merged"
    _git(tmp_path, "init", "-b", "main", str(repository))
    _git(
        tmp_path,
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
    _git(
        tmp_path,
        "-C",
        str(repository),
        "update-ref",
        "refs/remotes/origin/main",
        "HEAD",
    )
    _git(tmp_path, "-C", str(repository), "worktree", "add", "--detach", str(worktree))
    head = _git(tmp_path, "-C", str(worktree), "rev-parse", "HEAD")
    item = {
        "kind": "worktree_merged_clean",
        "what": "Merged clean worktree",
        "path": str(worktree),
        "action": f"git worktree remove --force {worktree}",
        "classification": "safe-mechanical",
        "precondition": "worktree_clean",
        "tip_sha": head,
        "audited_head": head,
        "audited_branch": "",
        "merge_ref": "refs/remotes/origin/main",
        "merge_head": head,
    }
    return repository, worktree, item


@pytest.mark.parametrize(
    "runner",
    [
        pytest.param(
            "python",
            marks=pytest.mark.skipif(
                sys.platform == "win32",
                reason="Unix cleanup runs on Linux/macOS",
            ),
        ),
        "pwsh",
    ],
)
@pytest.mark.parametrize(
    "change",
    [
        "unchanged",
        "new-commit",
        "uncommitted-edit",
        "untracked-file",
        "locked-file",
        "git-lock-file",
        "branch-switched",
        "merge-ref-moved",
        "missing-identity",
    ],
    ids=lambda value: f"{value}-issue-104",
)
def test_cleanup_rechecks_audited_worktree_identity(
    audited_worktree: tuple[Path, Path, dict[str, str]],
    tmp_path: Path,
    runner: str,
    change: str,
) -> None:
    repository, worktree, item = audited_worktree
    if change == "new-commit":
        _git(
            tmp_path,
            "-C",
            str(worktree),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "post-audit",
        )
    elif change == "uncommitted-edit":
        (worktree / "tracked").write_text("initial", encoding="utf-8")
        _git(tmp_path, "-C", str(worktree), "add", "tracked")
        _git(
            tmp_path,
            "-C",
            str(worktree),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-m",
            "tracked-file",
        )
        item["audited_head"] = item["tip_sha"] = _git(
            tmp_path, "-C", str(worktree), "rev-parse", "HEAD"
        )
        _git(
            tmp_path,
            "-C",
            str(repository),
            "update-ref",
            "refs/remotes/origin/main",
            "HEAD",
        )
        item["merge_head"] = _git(
            tmp_path, "-C", str(worktree), "rev-parse", "refs/remotes/origin/main"
        )
        (worktree / "tracked").write_text("edited", encoding="utf-8")
    elif change == "untracked-file":
        (worktree / "untracked").write_text("keep me", encoding="utf-8")
    elif change in {"locked-file", "git-lock-file"}:
        git_dir = Path(
            _git(tmp_path, "-C", str(worktree), "rev-parse", "--absolute-git-dir")
        )
        (git_dir / ("locked" if change == "locked-file" else "index.lock")).write_text(
            "locked", encoding="utf-8"
        )
    elif change == "branch-switched":
        _git(tmp_path, "-C", str(worktree), "switch", "-c", "post-audit-branch")
    elif change == "merge-ref-moved":
        _git(
            tmp_path,
            "-C",
            str(repository),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "merge-target-moved",
        )
        _git(
            tmp_path,
            "-C",
            str(repository),
            "update-ref",
            "refs/remotes/origin/main",
            "HEAD",
        )
    elif change == "missing-identity":
        del item["audited_head"]

    manifest = tmp_path / f"manifest-{runner}.json"
    output = tmp_path / f"output-{runner}"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    command = (
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(output),
            "--execute",
        ]
        if runner == "python"
        else [
            _tool("pwsh"),
            "-NoProfile",
            "-File",
            str(SCRIPTS_DIR / "cleanup.ps1"),
            "-Manifest",
            str(manifest),
            "-OutputDir",
            str(output),
            "-Execute",
        ]
    )
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    worktree_record = next(
        record for record in records if record["kind"] == "worktree_merged_clean"
    )
    if change == "unchanged":
        assert result.returncode == 0, result.stderr
        assert worktree_record["outcome"] in {"executed", "removed"}
        registered = _git(
            tmp_path, "-C", str(repository), "worktree", "list", "--porcelain"
        )
        assert f"worktree {worktree.as_posix()}" not in registered.splitlines()
    else:
        assert worktree.exists()
        assert worktree_record["outcome"] == "skipped_precondition"
        assert worktree_record["stderr"]


def _run_python_cleanup(
    item: dict, tmp_path: Path, name: str
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / f"manifest-{name}.json"
    output = tmp_path / f"output-{name}"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(output),
            "--execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    return result, records


@pytest.mark.skipif(sys.platform == "win32", reason="Unix cleanup runs on Linux/macOS")
def test_unix_second_pass_evidence_failure_is_refusal_issue_140(
    audited_worktree: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    """The handler re-checks the audit evidence even with preconditions off."""
    _, worktree, item = audited_worktree
    item["precondition"] = "none"
    item["audited_head"] = "0" * 40
    result, records = _run_python_cleanup(item, tmp_path, "late-refusal")
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert (
        "Worktree evidence missing or changed: audited_head" in records[0]["stderr"]
    ), records[0]
    assert worktree.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix cleanup runs on Linux/macOS")
def test_unix_tip_changed_since_audit_is_refusal(
    audited_worktree: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    """The tip_sha re-check pins the exact commit the audit saw."""
    _, worktree, item = audited_worktree
    item["precondition"] = "none"
    item["tip_sha"] = "0" * 40
    result, records = _run_python_cleanup(item, tmp_path, "stale-tip")
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert "Worktree tip changed since audit" in records[0]["stderr"], records[0]
    assert worktree.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix audit")
def test_unix_audit_records_worktree_identity(
    audited_worktree: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    _, worktree, expected = audited_worktree
    output = tmp_path / "audit"
    result = subprocess.run(
        [
            _tool("bash"),
            str(SCRIPTS_DIR / "audit.sh"),
            "--sections",
            "repos",
            "--repo-roots",
            str(tmp_path),
            "--output-dir",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    assert result.returncode == 0, result.stderr
    finding = next(
        item
        for item in json.loads((output / "findings.json").read_text(encoding="utf-8"))
        if item["kind"] == "worktree_merged_clean"
    )
    assert finding["path"] == str(worktree)
    for field in ("audited_head", "audited_branch", "merge_ref", "merge_head"):
        assert finding[field] == expected[field]


def test_windows_cleanup_accepts_forge_verified_squash_merge_issue_140(
    audited_worktree: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    repository, worktree, item = audited_worktree
    _git(
        tmp_path,
        "-C",
        str(worktree),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "worktree branch commit",
    )
    item["audited_head"] = item["tip_sha"] = _git(
        tmp_path, "-C", str(worktree), "rev-parse", "HEAD"
    )
    _git(
        tmp_path,
        "-C",
        str(repository),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "squash merge",
    )
    item["merge_head"] = _git(tmp_path, "-C", str(repository), "rev-parse", "HEAD")
    _git(
        tmp_path,
        "-C",
        str(repository),
        "update-ref",
        "refs/remotes/origin/main",
        item["merge_head"],
    )
    item["merge_proof"] = "squash_merged"
    manifest = tmp_path / "manifest-squash.json"
    output = tmp_path / "output-squash"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    result = subprocess.run(
        [
            _tool("pwsh"),
            "-NoProfile",
            "-File",
            str(SCRIPTS_DIR / "cleanup.ps1"),
            "-Manifest",
            str(manifest),
            "-OutputDir",
            str(output),
            "-Execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] in {"executed", "removed"}
    registered = _git(
        tmp_path, "-C", str(repository), "worktree", "list", "--porcelain"
    )
    assert f"worktree {worktree.as_posix()}" not in registered.splitlines()


def test_windows_cleanup_second_pass_evidence_failure_is_refusal_issue_140(
    audited_worktree: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    _, worktree, item = audited_worktree
    item["precondition"] = "none"
    item["audited_head"] = "0" * 40
    manifest = tmp_path / "manifest-late-refusal.json"
    output = tmp_path / "output-late-refusal"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    result = subprocess.run(
        [
            _tool("pwsh"),
            "-NoProfile",
            "-File",
            str(SCRIPTS_DIR / "cleanup.ps1"),
            "-Manifest",
            str(manifest),
            "-OutputDir",
            str(output),
            "-Execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert "Worktree HEAD changed" in records[0]["stderr"]
    assert worktree.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows audit")
def test_windows_audit_records_worktree_identity(
    audited_worktree: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    _, worktree, expected = audited_worktree
    output = tmp_path / "windows-audit"
    result = subprocess.run(
        [
            _tool("pwsh"),
            "-NoProfile",
            "-File",
            str(SCRIPTS_DIR / "audit.ps1"),
            "-Sections",
            "repos",
            "-RepoRoots",
            str(tmp_path),
            "-OutputDir",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    assert result.returncode == 0, result.stderr
    finding = next(
        item
        for item in json.loads(
            (output / "findings.json").read_text(encoding="utf-8-sig")
        )
        if item["kind"] == "worktree_merged_clean"
    )
    assert finding["path"] == str(worktree)
    for field in ("audited_head", "audited_branch", "merge_ref", "merge_head"):
        assert finding[field] == expected[field]
    assert finding["merge_proof"] == "ancestor"
