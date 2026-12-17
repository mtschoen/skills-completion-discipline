# Native Windows cleanup integration retained for migration slice 5.
from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest
from test_windows_audit_failures import (
    AUDIT_PS1,
    PROCESS_TIMEOUT,
    SCRIPTS_DIR,
    _create_merged_worktree,
    _git_environment,
    _pwsh,
    _run_git,
)

pytestmark = pytest.mark.skipif(
    __import__("sys").platform != "win32", reason="Windows cleanup requires Windows"
)


def _merged_worktree_findings(output_dir: Path) -> list[dict]:
    records = json.loads((output_dir / "findings.json").read_text(encoding="utf-8-sig"))
    return [item for item in records if item["kind"] == "worktree_merged_clean"]


def _run_cleanup_with_command_mode(
    tmp_path: Path, mode: str
) -> tuple[subprocess.CompletedProcess[str], list[dict], Path]:
    copied_scripts = tmp_path / "scripts"
    shutil.copytree(SCRIPTS_DIR, copied_scripts)
    helper_path = copied_scripts / "common" / "windows-helpers.ps1"
    with helper_path.open("a", encoding="utf-8") as helper:
        helper.write(
            "\nfunction Invoke-CommandWithTimeout {\n"
            "    param([string]$FilePath, [string[]]$ArgumentList = @(), [int]$TimeoutSeconds = 15, [string]$WorkingDirectory = '')\n"
            "    if ($env:MM_COMMAND_MODE -eq 'throw') { throw 'simulated launch failure' }\n"
            "    if ($env:MM_COMMAND_MODE -eq 'timeout') {\n"
            "        return [PSCustomObject]@{ exit_code = -1; stdout = ''; stderr = ''; timed_out = $true; error = 'Timed out after 30s' }\n"
            "    }\n"
            "    return [PSCustomObject]@{ exit_code = 1; stdout = ''; stderr = 'simulated prune failure'; timed_out = $false; error = $null }\n"
            "}\n"
        )
    repository = tmp_path / "repo"
    repository.mkdir()
    scratch_file = tmp_path / "scratch.tmp"
    scratch_file.write_text("scratch", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "kind": "worktree_prunable",
                    "what": "Prunable worktree",
                    "path": str(repository),
                    "action": "git worktree prune",
                    "classification": "safe-mechanical",
                    "precondition": "none",
                },
                {
                    "kind": "temp_file",
                    "what": "Scratch file",
                    "path": str(scratch_file),
                    "action": str(scratch_file),
                    "classification": "safe-mechanical",
                    "precondition": "none",
                },
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [
            _pwsh(),
            "-NoProfile",
            "-File",
            str(copied_scripts / "cleanup.ps1"),
            "-Manifest",
            str(manifest),
            "-Execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "MM_COMMAND_MODE": mode},
    )
    records = [
        json.loads(line)
        for line in (tmp_path / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    return completed, records, scratch_file


@pytest.mark.parametrize(
    ("mode", "expected_evidence"),
    [
        ("failure", "simulated prune failure"),
        ("throw", "simulated launch failure"),
        ("timeout", "Timed out after 30s"),
    ],
)
def test_windows_cleanup_failure_is_logged_and_fails_overall_status(
    tmp_path: Path, mode: str, expected_evidence: str
) -> None:
    result, records, scratch_file = _run_cleanup_with_command_mode(tmp_path, mode)

    assert result.returncode != 0
    assert not scratch_file.exists()
    assert records[0]["outcome"] == "failed"
    assert expected_evidence in records[0]["stderr"]
    assert records[1]["outcome"] == "executed"
    assert records[-1]["kind"] == "volume_free_space"


WORKTREE_CLEANUP_HELPER_OVERRIDE = r"""
Copy-Item -Path Function:\Invoke-CommandWithTimeout -Destination Function:\Invoke-RealCommandWithTimeout

function Invoke-CommandWithTimeout {
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [int]$TimeoutSeconds = 15,
        [string]$WorkingDirectory = ''
    )
    $planMap = @{}
    if ($env:MM_WORKTREE_PLAN_JSON) {
        $parsedPlan = $env:MM_WORKTREE_PLAN_JSON | ConvertFrom-Json
        foreach ($property in $parsedPlan.PSObject.Properties) {
            $planMap[$property.Name] = $property.Value
        }
    }
    if ($FilePath -eq 'git' -and $ArgumentList -contains 'remove') {
        $targetArgument = [string]$ArgumentList[-1]
        $normalizedKey = [System.IO.Path]::GetFullPath($targetArgument).TrimEnd('\', '/').ToLowerInvariant()
        if ($planMap.ContainsKey($normalizedKey)) {
            $specification = $planMap[$normalizedKey]
            if ($specification.mode -eq 'deregister_leave_empty') {
                $realRemoval = Invoke-RealCommandWithTimeout -FilePath 'git' -ArgumentList @("--git-dir=$($specification.git_dir)", 'worktree', 'remove', '--force', '--force', $specification.real_worktree) -TimeoutSeconds $TimeoutSeconds
                if ($realRemoval.exit_code -ne 0) {
                    throw "Fixture git worktree remove failed: $($realRemoval.stderr)"
                }
                [void](New-Item -ItemType Directory -Path $specification.real_worktree -Force)
                if ($specification.corrupt_git_dir_head) {
                    Remove-Item -LiteralPath (Join-Path $specification.git_dir 'HEAD') -Force
                }
                $simulatedResult = [PSCustomObject]@{
                    exit_code = 1
                    stdout    = ''
                    stderr    = [string]$specification.stderr
                    timed_out = $false
                    error     = $null
                }
                if ($env:MM_REMOVAL_RECEIPT) {
                    $simulatedResult | ConvertTo-Json -Compress | Add-Content -LiteralPath $env:MM_REMOVAL_RECEIPT -Encoding utf8
                }
                return $simulatedResult
            }
            if ($specification.mode -eq 'still_registered') {
                return [PSCustomObject]@{
                    exit_code = 1
                    stdout    = ''
                    stderr    = [string]$specification.stderr
                    timed_out = $false
                    error     = $null
                }
            }
            if ($specification.mode -eq 'zero_exit') {
                return Invoke-RealCommandWithTimeout -FilePath 'git' -ArgumentList @("--git-dir=$($specification.git_dir)", 'worktree', 'remove', '--force', '--force', $specification.real_worktree) -TimeoutSeconds $TimeoutSeconds
            }
        }
    }
    if ($FilePath -eq 'git' -and $ArgumentList -contains 'list' -and $env:MM_MALFORMED_GIT_DIR) {
        $expectedGitDirArgument = "--git-dir=$($env:MM_MALFORMED_GIT_DIR)"
        foreach ($argument in $ArgumentList) {
            if ([System.StringComparer]::OrdinalIgnoreCase.Equals([string]$argument, $expectedGitDirArgument)) {
                return [PSCustomObject]@{
                    exit_code = 0
                    stdout    = 'unparseable worktree output'
                    stderr    = ''
                    timed_out = $false
                    error     = $null
                }
            }
        }
    }
    return Invoke-RealCommandWithTimeout -FilePath $FilePath -ArgumentList $ArgumentList -TimeoutSeconds $TimeoutSeconds -WorkingDirectory $WorkingDirectory
}
"""


def _prepare_worktree_manifest_item(
    home: Path,
    worktree: Path,
    repository: Path,
    *,
    manifest_path: str | None = None,
) -> tuple[dict[str, object], str, str]:
    tip_sha = _run_git(home, "-C", str(worktree), "rev-parse", "HEAD").stdout.strip()
    common_git_dir = _run_git(
        home,
        "-C",
        str(worktree),
        "rev-parse",
        "--path-format=absolute",
        "--git-common-dir",
    ).stdout.strip()
    recorded_path = manifest_path if manifest_path is not None else str(worktree)
    normalized_key = str(Path(recorded_path)).rstrip("\\/").lower()
    item: dict[str, object] = {
        "kind": "worktree_merged_clean",
        "what": f"Merged clean worktree {worktree.name}",
        "path": recorded_path,
        "action": f"git -C '{repository}' worktree remove --force --force '{recorded_path}'",
        "classification": "safe-mechanical",
        "precondition": "worktree_clean",
        "tip_sha": tip_sha,
        "audited_head": tip_sha,
        "audited_branch": "",
        "merge_ref": "refs/remotes/origin/main",
        "merge_head": tip_sha,
    }
    return item, normalized_key, common_git_dir


CLEANUP_CODE_PAGE_WRAPPER = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::GetEncoding([int]$env:MM_CONSOLE_CODE_PAGE)
$global:LASTEXITCODE = 0
& $env:MM_CLEANUP_PS1 -Manifest $env:MM_MANIFEST -OutputDir $env:MM_OUTPUT_DIR -Execute
$cleanupExitCode = $LASTEXITCODE
[Console]::OutputEncoding.CodePage | Set-Content -LiteralPath $env:MM_POST_CODE_PAGE_FILE -Encoding utf8
exit $cleanupExitCode
"""


def _run_worktree_cleanup_fixture(
    tmp_path: Path,
    home: Path,
    items: Sequence[dict[str, object]],
    plan_by_key: dict[str, dict[str, object]],
    *,
    malformed_git_dir: str = "",
    receipt_path: Path | None = None,
    console_code_page: int | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, object]], int | None]:
    copied_scripts = tmp_path / "scripts"
    shutil.copytree(SCRIPTS_DIR, copied_scripts)
    helper_path = copied_scripts / "common" / "windows-helpers.ps1"
    with helper_path.open("a", encoding="utf-8") as helper:
        helper.write("\n" + WORKTREE_CLEANUP_HELPER_OVERRIDE)

    output_dir = tmp_path / "cleanup-out"
    output_dir.mkdir()
    manifest_file = output_dir / "manifest.json"
    manifest_file.write_text(json.dumps(list(items)), encoding="utf-8")

    local_app_data = tmp_path / "local"
    temp_dir = local_app_data / "Temp"
    temp_dir.mkdir(parents=True, exist_ok=True)

    post_code_page_file = output_dir / "post-code-page.txt"
    environment = {
        **_git_environment(home),
        "LOCALAPPDATA": str(local_app_data),
        "TEMP": str(temp_dir),
        "TMP": str(temp_dir),
        "TMPDIR": str(temp_dir),
        "MM_WORKTREE_PLAN_JSON": json.dumps(plan_by_key),
        "MM_MALFORMED_GIT_DIR": malformed_git_dir,
        "MM_REMOVAL_RECEIPT": str(receipt_path) if receipt_path else "",
    }
    if console_code_page is not None:
        wrapper_path = output_dir / "cleanup-code-page-wrapper.ps1"
        wrapper_path.write_text(CLEANUP_CODE_PAGE_WRAPPER, encoding="utf-8")
        environment.update(
            {
                "MM_CONSOLE_CODE_PAGE": str(console_code_page),
                "MM_CLEANUP_PS1": str(copied_scripts / "cleanup.ps1"),
                "MM_MANIFEST": str(manifest_file),
                "MM_OUTPUT_DIR": str(output_dir),
                "MM_POST_CODE_PAGE_FILE": str(post_code_page_file),
            }
        )
        command = [_pwsh(), "-NoProfile", "-File", str(wrapper_path)]
    else:
        command = [
            _pwsh(),
            "-NoProfile",
            "-File",
            str(copied_scripts / "cleanup.ps1"),
            "-Manifest",
            str(manifest_file),
            "-OutputDir",
            str(output_dir),
            "-Execute",
        ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=PROCESS_TIMEOUT,
        env=environment,
    )
    records = [
        json.loads(line)
        for line in (output_dir / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    observed_code_page = (
        int(post_code_page_file.read_text(encoding="utf-8-sig").strip())
        if console_code_page is not None
        else None
    )
    return completed, records, observed_code_page


def test_windows_cleanup_deregistered_worktree_with_leftover_folder_issue_94(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    worktree, worktree_parent = _create_merged_worktree(home, workspace, "space repo")
    repository = workspace / "space repo"
    sibling_worktree = worktree_parent / "merged sibling"
    _run_git(
        home,
        "-C",
        str(repository),
        "worktree",
        "add",
        "--detach",
        str(sibling_worktree),
    )

    unicode_worktree, unicode_parent = _create_merged_worktree(
        home, workspace, "café repo", worktree_leaf="merged café"
    )
    unicode_repository = workspace / "café repo"
    unicode_sibling = unicode_parent / "merged café sibling"
    _run_git(
        home,
        "-C",
        str(unicode_repository),
        "worktree",
        "add",
        "--detach",
        str(unicode_sibling),
    )

    manifest_item, plan_key, common_git_dir = _prepare_worktree_manifest_item(
        home, worktree, repository
    )
    unicode_item, unicode_key, unicode_git_dir = _prepare_worktree_manifest_item(
        home, unicode_worktree, unicode_repository
    )
    removal_stderr = (
        f"error: failed to delete '{worktree.as_posix()}': Permission denied"
    )
    unicode_stderr = (
        f"error: failed to delete '{unicode_worktree.as_posix()}': Permission denied"
    )
    receipt_path = tmp_path / "removal-receipt.jsonl"

    completed, records, observed_code_page = _run_worktree_cleanup_fixture(
        tmp_path,
        home,
        [manifest_item, unicode_item],
        {
            plan_key: {
                "mode": "deregister_leave_empty",
                "git_dir": common_git_dir,
                "real_worktree": str(worktree),
                "corrupt_git_dir_head": False,
                "stderr": removal_stderr,
            },
            unicode_key: {
                "mode": "deregister_leave_empty",
                "git_dir": unicode_git_dir,
                "real_worktree": str(unicode_worktree),
                "corrupt_git_dir_head": False,
                "stderr": unicode_stderr,
            },
        },
        receipt_path=receipt_path,
        console_code_page=437,
    )

    removal_receipts = [
        json.loads(line)
        for line in receipt_path.read_text(encoding="utf-8-sig").splitlines()
        if line
    ]
    assert [entry["exit_code"] for entry in removal_receipts] == [1, 1]
    porcelain = _run_git(
        home, "-C", str(repository), "worktree", "list", "--porcelain"
    ).stdout
    assert f"worktree {worktree.as_posix()}" not in porcelain.splitlines()
    assert f"worktree {sibling_worktree.as_posix()}" in porcelain.splitlines()
    assert worktree.is_dir()
    assert list(worktree.iterdir()) == []

    unicode_porcelain = _run_git(
        home,
        "-c",
        "core.quotepath=false",
        "-C",
        str(unicode_repository),
        "worktree",
        "list",
        "--porcelain",
    ).stdout
    assert (
        f"worktree {unicode_worktree.as_posix()}" not in unicode_porcelain.splitlines()
    )
    assert f"worktree {unicode_sibling.as_posix()}" in unicode_porcelain.splitlines()
    assert unicode_worktree.is_dir()
    assert list(unicode_worktree.iterdir()) == []

    assert completed.returncode == 0, completed.stderr
    assert observed_code_page == 437
    assert records[0]["outcome"] == "removed"
    assert records[0]["bytes_after"] == 0
    assert removal_stderr in str(records[0]["stderr"])
    assert str(worktree) in str(records[0]["stderr"])
    assert records[1]["outcome"] == "removed"
    assert records[1]["bytes_after"] == 0
    assert unicode_stderr in str(records[1]["stderr"])
    assert str(unicode_worktree) in str(records[1]["stderr"])
    assert records[-1]["kind"] == "volume_free_space"


def test_windows_cleanup_worktree_removal_negative_and_zero_exit_controls_issue_94(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    registered_worktree, _ = _create_merged_worktree(
        home, workspace, "still registered"
    )
    registered_repository = workspace / "still registered"
    altered_case_path = str(registered_worktree).replace(
        "still registered-worktrees", "STILL REGISTERED-WORKTREES"
    )
    registered_item, registered_key, registered_git_dir = (
        _prepare_worktree_manifest_item(
            home,
            registered_worktree,
            registered_repository,
            manifest_path=altered_case_path,
        )
    )
    registered_stderr = "fatal: simulated lock kept worktree registered"

    unicode_registered_worktree, _ = _create_merged_worktree(
        home, workspace, "café still", worktree_leaf="merged café"
    )
    unicode_registered_repository = workspace / "café still"
    # Git lists the physical checkout even when the manifest came through a junction.
    from _winapi import CreateJunction

    junction = tmp_path / "workspace junction"
    CreateJunction(str(workspace), str(junction))
    altered_unicode_path = str(junction / "CAFÉ STILL-WORKTREES" / "merged café")
    unicode_registered_item, unicode_registered_key, unicode_registered_git_dir = (
        _prepare_worktree_manifest_item(
            home,
            unicode_registered_worktree,
            unicode_registered_repository,
            manifest_path=altered_unicode_path,
        )
    )
    unicode_registered_stderr = "fatal: simulated lock kept unicode worktree registered"

    broken_list_worktree, _ = _create_merged_worktree(home, workspace, "list fails")
    broken_list_repository = workspace / "list fails"
    broken_list_item, broken_list_key, broken_list_git_dir = (
        _prepare_worktree_manifest_item(
            home, broken_list_worktree, broken_list_repository
        )
    )
    broken_list_stderr = "error: simulated rmdir failure before broken list"

    malformed_worktree, _ = _create_merged_worktree(home, workspace, "malformed list")
    malformed_repository = workspace / "malformed list"
    malformed_item, malformed_key, malformed_git_dir = _prepare_worktree_manifest_item(
        home, malformed_worktree, malformed_repository
    )
    malformed_stderr = "error: simulated rmdir failure before malformed list"

    clean_worktree, _ = _create_merged_worktree(home, workspace, "zero exit")
    clean_repository = workspace / "zero exit"
    clean_item, clean_key, clean_git_dir = _prepare_worktree_manifest_item(
        home, clean_worktree, clean_repository
    )

    completed, records, observed_code_page = _run_worktree_cleanup_fixture(
        tmp_path,
        home,
        [
            registered_item,
            unicode_registered_item,
            broken_list_item,
            malformed_item,
            clean_item,
        ],
        {
            registered_key: {
                "mode": "still_registered",
                "git_dir": registered_git_dir,
                "real_worktree": str(registered_worktree),
                "corrupt_git_dir_head": False,
                "stderr": registered_stderr,
            },
            unicode_registered_key: {
                "mode": "still_registered",
                "git_dir": unicode_registered_git_dir,
                "real_worktree": str(unicode_registered_worktree),
                "corrupt_git_dir_head": False,
                "stderr": unicode_registered_stderr,
            },
            broken_list_key: {
                "mode": "deregister_leave_empty",
                "git_dir": broken_list_git_dir,
                "real_worktree": str(broken_list_worktree),
                "corrupt_git_dir_head": True,
                "stderr": broken_list_stderr,
            },
            malformed_key: {
                "mode": "deregister_leave_empty",
                "git_dir": malformed_git_dir,
                "real_worktree": str(malformed_worktree),
                "corrupt_git_dir_head": False,
                "stderr": malformed_stderr,
            },
            clean_key: {
                "mode": "zero_exit",
                "git_dir": clean_git_dir,
                "real_worktree": str(clean_worktree),
                "corrupt_git_dir_head": False,
                "stderr": "",
            },
        },
        malformed_git_dir=malformed_git_dir,
        console_code_page=437,
    )

    assert completed.returncode == 1
    assert observed_code_page == 437
    assert registered_worktree.is_dir()
    assert records[0]["outcome"] == "failed"
    assert registered_stderr in str(records[0]["stderr"])
    assert "worktree remains registered at" in str(records[0]["stderr"])

    assert unicode_registered_worktree.is_dir()
    assert records[1]["outcome"] == "failed"
    assert unicode_registered_stderr in str(records[1]["stderr"])
    assert f"worktree remains registered at {altered_unicode_path}" in str(
        records[1]["stderr"]
    )

    assert broken_list_worktree.is_dir()
    assert records[2]["outcome"] == "failed"
    assert broken_list_stderr in str(records[2]["stderr"])

    assert malformed_worktree.is_dir()
    assert records[3]["outcome"] == "failed"
    assert malformed_stderr in str(records[3]["stderr"])

    assert not clean_worktree.exists()
    assert records[4]["outcome"] == "executed"
    assert records[4]["stderr"] == ""
    assert records[-1]["kind"] == "volume_free_space"


CP437_LOCK_DRIVER = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::GetEncoding(437)
$global:LASTEXITCODE = 0
& $env:MM_AUDIT_PS1 -OutputDir $env:MM_AUDIT_OUTPUT_DIR -Sections repos -RepoRoots $env:MM_REPO_ROOT | Out-Null
$auditCodePage = [Console]::OutputEncoding.CodePage
$global:LASTEXITCODE = 0
& $env:MM_CLEANUP_PS1 -Manifest $env:MM_MANIFEST -OutputDir $env:MM_CLEANUP_OUTPUT_DIR -Execute | Out-Null
$cleanupExitCode = $LASTEXITCODE
$cleanupCodePage = [Console]::OutputEncoding.CodePage
@{
    audit_code_page   = $auditCodePage
    cleanup_code_page = $cleanupCodePage
    cleanup_exit_code = $cleanupExitCode
} | ConvertTo-Json | Set-Content -LiteralPath $env:MM_RESULT_FILE -Encoding utf8
exit 0
"""


def test_cp437_locked_worktree_with_non_ascii_repository_is_not_removed(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    worktree, _ = _create_merged_worktree(
        home, workspace, "café repo", worktree_leaf="merged café"
    )
    repository = workspace / "café repo"
    # Approved while still unlocked; the lock is taken afterwards.
    approved_item, _, _ = _prepare_worktree_manifest_item(home, worktree, repository)
    _run_git(home, "-C", str(repository), "worktree", "lock", str(worktree))

    audit_output = tmp_path / "audit-out"
    cleanup_output = tmp_path / "cleanup-out"
    cleanup_output.mkdir()
    manifest_file = cleanup_output / "manifest.json"
    manifest_file.write_text(json.dumps([approved_item]), encoding="utf-8")
    local_app_data = tmp_path / "local"
    temp_dir = local_app_data / "Temp"
    temp_dir.mkdir(parents=True)
    driver = tmp_path / "cp437-driver.ps1"
    driver.write_text(CP437_LOCK_DRIVER, encoding="utf-8")
    result_file = tmp_path / "result.json"

    completed = subprocess.run(
        [_pwsh(), "-NoProfile", "-File", str(driver)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **_git_environment(home),
            "LOCALAPPDATA": str(local_app_data),
            "TEMP": str(temp_dir),
            "TMP": str(temp_dir),
            "MM_AUDIT_PS1": str(AUDIT_PS1),
            "MM_CLEANUP_PS1": str(SCRIPTS_DIR / "cleanup.ps1"),
            "MM_AUDIT_OUTPUT_DIR": str(audit_output),
            "MM_CLEANUP_OUTPUT_DIR": str(cleanup_output),
            "MM_MANIFEST": str(manifest_file),
            "MM_REPO_ROOT": str(workspace),
            "MM_RESULT_FILE": str(result_file),
        },
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(result_file.read_text(encoding="utf-8-sig"))
    findings = json.loads(
        (audit_output / "findings.json").read_text(encoding="utf-8-sig")
    )
    worktree_kinds = [
        item["kind"]
        for item in findings
        if str(item.get("path", "")).lower() == str(worktree).lower()
    ]
    records = [
        json.loads(line)
        for line in (cleanup_output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    porcelain = _run_git(
        home,
        "-c",
        "core.quotepath=false",
        "-C",
        str(repository),
        "worktree",
        "list",
        "--porcelain",
    ).stdout

    # Collect every outcome before asserting so one failure cannot hide another.
    outcomes = {
        "audit_code_page": result["audit_code_page"] == 437,
        "cleanup_code_page": result["cleanup_code_page"] == 437,
        "audit_flags_lock": worktree_kinds == ["worktree_needs_review"],
        "cleanup_exit_code": result["cleanup_exit_code"] == 2,
        "cleanup_refusal": records[0]["outcome"] == "skipped_precondition"
        and "Worktree is locked; re-run the audit" in str(records[0]["stderr"]),
        "worktree_still_present": worktree.is_dir()
        and f"worktree {worktree.as_posix()}" in porcelain.splitlines()
        and "locked" in porcelain,
    }
    assert [name for name, passed in outcomes.items() if not passed] == [], (
        worktree_kinds,
        result,
        records[:1],
    )


SQUASH_STDIN_DRIVER = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$realGit = $env:MM_REAL_GIT
function Invoke-RestMethod {
    [CmdletBinding()]
    param([string]$Uri, [hashtable]$Headers, [string]$Method, [int]$TimeoutSec, [int]$MaximumRedirection)
    $endpoint = "$($env:MM_TRUSTED_FORGE)/api/v1/repos/schoen/sample/pulls?state=closed&limit=50"
    switch ($Uri) {
        "$endpoint&page=1" {
            return ,@(@{ merged = $true; head = @{ sha = $env:MM_MERGED_SHA }; merge_commit_sha = $env:MM_SQUASH_SHA })
        }
        "$endpoint&page=2" { return ,@() }
        default { throw "Unexpected forge request: $Uri" }
    }
}
function git {
    $stdin = @($input)
    if (($args -contains 'rev-list') -and ($args -contains '--stdin')) {
        if ($stdin | Where-Object { "$_".StartsWith('-') }) {
            Write-Error 'fatal: options not supported in --stdin mode' -ErrorAction Continue
            $global:LASTEXITCODE = 128
            return
        }
        $stdin | & $realGit @args
        return
    }
    & $realGit @args
}
& $env:MM_AUDIT_PS1 -OutputDir $env:MM_OUTPUT_DIR -Sections repos -RepoRoots $env:MM_REPO_ROOT -ForgeToken 'dummy-token' -TrustedForgeBaseUrl $env:MM_TRUSTED_FORGE | Out-Null
exit 0
"""


def test_https_squash_match_with_revision_only_stdin(tmp_path: Path) -> None:
    home, root = tmp_path / "home", tmp_path / "repos"
    home.mkdir()
    repo = root / "sample"
    _run_git(home, "init", "-b", "main", str(repo))

    def git(*args: str) -> str:
        return _run_git(home, "-C", str(repo), *args).stdout.strip()

    commit = ("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit")
    git("remote", "add", "origin", "https://origin.invalid/schoen/sample.git")
    git(*commit, "--allow-empty", "-m", "base")
    git("checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feature\n", encoding="utf-8")
    git("add", "feat.txt")
    git(*commit, "-m", "feature")
    merged_tip = git("rev-parse", "HEAD")
    (repo / "extra.txt").write_text("wip\n", encoding="utf-8")
    git("add", "extra.txt")
    git(*commit, "-m", "extra wip")
    extra_tip = git("rev-parse", "HEAD")
    git("checkout", "main")
    (repo / "feat.txt").write_text("feature\n", encoding="utf-8")
    git("add", "feat.txt")
    git(*commit, "-m", "squash merge feature")
    squash_sha = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", "HEAD")

    git_bin = shutil.which("git") or "git"
    ancestor = subprocess.run(
        [
            git_bin,
            "-C",
            str(repo),
            "merge-base",
            "--is-ancestor",
            merged_tip,
            "origin/main",
        ],
        capture_output=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env=_git_environment(home),
    )
    assert ancestor.returncode == 1

    wt_parent = root / "sample-worktrees"
    wt_parent.mkdir()
    merged_wt, extra_wt = wt_parent / "merged", wt_parent / "extra"
    git("worktree", "add", "--detach", str(merged_wt), merged_tip)
    git("worktree", "add", "--detach", str(extra_wt), extra_tip)

    out_dir = tmp_path / "out"
    driver = tmp_path / "squash-stdin-driver.ps1"
    driver.write_text(SQUASH_STDIN_DRIVER, encoding="utf-8")
    completed = subprocess.run(
        [_pwsh(), "-NoProfile", "-File", str(driver)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **_git_environment(home),
            "LOCALAPPDATA": str(tmp_path / "local"),
            "MM_AUDIT_PS1": str(AUDIT_PS1),
            "MM_OUTPUT_DIR": str(out_dir),
            "MM_REPO_ROOT": str(root),
            "MM_TRUSTED_FORGE": "https://forge.invalid",
            "MM_MERGED_SHA": merged_tip,
            "MM_SQUASH_SHA": squash_sha,
            "MM_REAL_GIT": git_bin,
        },
    )
    assert completed.returncode == 0, completed.stderr
    raw = json.loads((out_dir / "raw" / "repos.json").read_text(encoding="utf-8-sig"))
    summaries = {item["path"]: item for item in raw["worktrees"]}
    assert summaries[str(merged_wt)]["classification"] == "merged-safe-to-remove"
    assert summaries[str(extra_wt)]["classification"] == "unmerged-WIP"
    findings = _merged_worktree_findings(out_dir)
    assert [(f["path"], f["tip_sha"]) for f in findings] == [
        (str(merged_wt), merged_tip)
    ]
