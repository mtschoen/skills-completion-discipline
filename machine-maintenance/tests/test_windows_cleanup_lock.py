import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
PROCESS_TIMEOUT = 180

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="Windows cleanup execution requires Windows"
)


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


LOCK_AFTER_PRECHECK = r"""
Copy-Item -Path Function:\Test-WorktreeLocked -Destination Function:\Test-RealWorktreeLocked
function Test-WorktreeLocked {
    param([Parameter(Mandatory)][string]$WorktreePath)
    $normalizedPath = [System.IO.Path]::GetFullPath($WorktreePath).TrimEnd('\', '/')
    $lockAfterPrecheck = [System.IO.Path]::GetFullPath($env:MM_LOCK_AFTER_PRECHECK).TrimEnd('\', '/')
    if ($normalizedPath -eq $lockAfterPrecheck -and -not (Test-Path -LiteralPath $env:MM_PRECHECK_RECEIPT)) {
        & git -C $WorktreePath worktree lock $WorktreePath
        if ($LASTEXITCODE -ne 0) { throw 'Fixture could not lock worktree after precheck' }
        [void](New-Item -ItemType File -Path $env:MM_PRECHECK_RECEIPT)
        return $false
    }
    return Test-RealWorktreeLocked -WorktreePath $WorktreePath
}
Copy-Item -Path Function:\Invoke-CommandWithTimeout -Destination Function:\Invoke-RealCommandWithTimeout
function Invoke-CommandWithTimeout {
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [int]$TimeoutSeconds = 15,
        [string]$WorkingDirectory = ''
    )
    $result = Invoke-RealCommandWithTimeout -FilePath $FilePath -ArgumentList $ArgumentList -TimeoutSeconds $TimeoutSeconds -WorkingDirectory $WorkingDirectory
    $normalizedPath = [System.IO.Path]::GetFullPath($env:MM_LOCK_AFTER_PRECHECK).TrimEnd('\', '/')
    $isRemoval = $FilePath -eq 'git' -and $ArgumentList.Count -eq 6 -and $ArgumentList[2] -eq 'worktree' -and $ArgumentList[3] -eq 'remove'
    if ($isRemoval -and [System.IO.Path]::GetFullPath($ArgumentList[5]).TrimEnd('\', '/') -eq $normalizedPath) {
        & git -C $env:MM_LOCK_AFTER_PRECHECK worktree unlock $env:MM_LOCK_AFTER_PRECHECK
        if ($LASTEXITCODE -ne 0) { throw 'Fixture could not release lock before classification' }
    }
    return $result
}
"""


def test_git_enforces_worktree_lock_taken_after_precheck(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repository = tmp_path / "repository"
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
    locked_worktree = tmp_path / "locked-worktree"
    unlocked_worktree = tmp_path / "unlocked-worktree"
    _run_git(
        home, "-C", str(repository), "worktree", "add", "--detach", str(locked_worktree)
    )
    _run_git(
        home,
        "-C",
        str(repository),
        "worktree",
        "add",
        "--detach",
        str(unlocked_worktree),
    )
    tip_sha = _run_git(home, "-C", str(repository), "rev-parse", "HEAD").stdout.strip()

    copied_scripts = tmp_path / "scripts"
    shutil.copytree(SCRIPTS_DIR, copied_scripts)
    helper_path = copied_scripts / "common" / "windows-helpers.ps1"
    with helper_path.open("a", encoding="utf-8") as helper:
        helper.write("\n" + LOCK_AFTER_PRECHECK)

    output_dir = tmp_path / "output"
    output_dir.mkdir()
    manifest = output_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "kind": "worktree_merged_clean",
                    "what": f"Merged clean worktree {worktree.name}",
                    "path": str(worktree),
                    "action": f"git -C '{repository}' worktree remove '{worktree}'",
                    "classification": "safe-mechanical",
                    "precondition": "worktree_clean",
                    "tip_sha": tip_sha,
                }
                for worktree in (locked_worktree, unlocked_worktree)
            ]
        ),
        encoding="utf-8",
    )
    receipt = tmp_path / "precheck-receipt"
    completed = subprocess.run(
        [
            shutil.which("pwsh") or "pwsh",
            "-NoProfile",
            "-File",
            str(copied_scripts / "cleanup.ps1"),
            "-Manifest",
            str(manifest),
            "-OutputDir",
            str(output_dir),
            "-Execute",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **_git_environment(home),
            "MM_LOCK_AFTER_PRECHECK": str(locked_worktree),
            "MM_PRECHECK_RECEIPT": str(receipt),
        },
    )
    records = [
        json.loads(line)
        for line in (output_dir / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]

    try:
        porcelain = _run_git(
            home, "-C", str(repository), "worktree", "list", "--porcelain"
        ).stdout.splitlines()
        assert receipt.exists(), "The fixture did not lock after the precheck"
        assert locked_worktree.is_dir()
        assert f"worktree {locked_worktree.as_posix()}" in porcelain
        assert completed.returncode == 2, completed.stderr
        assert records[0]["outcome"] == "refused"
        assert "locked" in str(records[0]["stderr"]).lower()
        assert f"worktree {unlocked_worktree.as_posix()}" not in porcelain
        assert records[1]["outcome"] in {"executed", "removed"}
    finally:
        if (
            locked_worktree.exists()
            and f"worktree {locked_worktree.as_posix()}" in porcelain
            and "locked" in porcelain
        ):
            _run_git(
                home, "-C", str(repository), "worktree", "unlock", str(locked_worktree)
            )
