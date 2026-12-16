# Native Windows integration matrix shares process fixtures in one module.
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
AUDIT_PS1 = SCRIPTS_DIR / "audit.ps1"
PROCESS_TIMEOUT = int(os.environ.get("MACHINE_MAINTENANCE_TEST_TIMEOUT", "180"))

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="Windows audit execution requires Windows"
)


def _pwsh() -> str:
    resolved = shutil.which("pwsh")
    assert resolved is not None, "Windows regression tests require PowerShell 7 (pwsh)"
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
) -> tuple[Path, Path]:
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
    worktree_parent = root / f"{name}-worktrees"
    worktree_parent.mkdir()
    worktree = worktree_parent / worktree_leaf
    _run_git(home, "-C", str(repository), "worktree", "add", "--detach", str(worktree))
    return worktree, worktree_parent


# `pwsh -File` passes every trailing token to the script as a literal string, so
# it cannot bind several tokens to audit.ps1's [string[]] parameters. This
# wrapper decodes them from JSON and invokes the real script with typed arrays.
AUDIT_WRAPPER = r"""
Set-StrictMode -Version Latest
$parameters = @{ OutputDir = $env:MM_OUTPUT_DIR }
if ($env:MM_SECTIONS_JSON) {
    $parameters.Sections = [string[]]@($env:MM_SECTIONS_JSON | ConvertFrom-Json)
}
if ($env:MM_REPO_ROOTS_JSON) {
    $parameters.RepoRoots = [string[]]@($env:MM_REPO_ROOTS_JSON | ConvertFrom-Json)
}
& $env:MM_AUDIT_PS1 @parameters
if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }
exit 0
"""


def _run_audit(
    output_dir: Path,
    home: Path,
    local_app_data: Path,
    *,
    sections: Sequence[str] = (),
    repo_roots: Sequence[str] = (),
) -> subprocess.CompletedProcess[str]:
    wrapper = output_dir.parent / "audit-wrapper.ps1"
    wrapper.write_text(AUDIT_WRAPPER, encoding="utf-8")
    return subprocess.run(
        [_pwsh(), "-NoProfile", "-File", str(wrapper)],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **_git_environment(home),
            "LOCALAPPDATA": str(local_app_data),
            "MM_AUDIT_PS1": str(AUDIT_PS1),
            "MM_OUTPUT_DIR": str(output_dir),
            "MM_SECTIONS_JSON": json.dumps(list(sections)) if sections else "",
            "MM_REPO_ROOTS_JSON": json.dumps(list(repo_roots)) if repo_roots else "",
        },
    )


def _merged_worktree_findings(output_dir: Path) -> list[dict]:
    findings = json.loads(
        (output_dir / "findings.json").read_text(encoding="utf-8-sig")
    )
    return [item for item in findings if item["kind"] == "worktree_merged_clean"]


def test_repo_roots_drive_worktree_discovery_and_parent_paths(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    first_root = tmp_path / "roots" / "first"
    second_root = tmp_path / "roots" / "second"
    first_root.mkdir(parents=True)
    second_root.mkdir(parents=True)
    first_worktree, _ = _create_merged_worktree(home, first_root, "first-repo")
    second_worktree, _ = _create_merged_worktree(home, second_root, "second-repo")

    result = _run_audit(
        tmp_path / "out",
        home,
        tmp_path / "local",
        sections=("repos",),
        repo_roots=(str(first_root), str(second_root), str(first_root)),
    )

    assert result.returncode == 0, result.stderr
    findings = _merged_worktree_findings(tmp_path / "out")
    assert [item["path"] for item in findings].count(str(first_worktree)) == 1
    assert [item["path"] for item in findings].count(str(second_worktree)) == 1
    assert len(findings) == 2
    raw = json.loads(
        (tmp_path / "out" / "raw" / "repos.json").read_text(encoding="utf-8-sig")
    )
    summaries = {item["path"]: item for item in raw["worktrees"]}
    assert summaries[str(first_worktree)]["parent_repo"] == str(
        first_root / "first-repo"
    )
    assert summaries[str(second_worktree)]["parent_repo"] == str(
        second_root / "second-repo"
    )


def test_repo_roots_default_to_home_only_when_not_supplied(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    worktree, _ = _create_merged_worktree(home, home, "home-repo")

    result = _run_audit(
        tmp_path / "out",
        home,
        tmp_path / "local",
        sections=("repos",),
    )

    assert result.returncode == 0, result.stderr
    findings = _merged_worktree_findings(tmp_path / "out")
    assert [item["path"] for item in findings] == [str(worktree)]


def test_locked_temp_directory_does_not_abort_repos_section(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    local_app_data = tmp_path / "local"
    temp_root = local_app_data / "Temp"
    locked = temp_root / "locked"
    stray = temp_root / "stray"
    (locked / ".git").mkdir(parents=True)
    (stray / ".git").mkdir(parents=True)
    identity = os.environ["USERNAME"]
    subprocess.run(
        ["icacls", str(locked), "/deny", f"{identity}:(OI)(CI)(RD,X,RA)"],
        check=True,
        capture_output=True,
        timeout=PROCESS_TIMEOUT,
    )
    try:
        result = _run_audit(tmp_path / "out", home, local_app_data, sections=("repos",))
    finally:
        subprocess.run(
            ["icacls", str(locked), "/remove:d", identity],
            check=True,
            capture_output=True,
            timeout=PROCESS_TIMEOUT,
        )

    assert result.returncode == 0, result.stderr
    raw = json.loads(
        (tmp_path / "out" / "raw" / "repos.json").read_text(encoding="utf-8-sig")
    )
    assert raw["temp_git_dir_count"] == 1
    report = (tmp_path / "out" / "report.md").read_text(encoding="utf-8-sig")
    assert f"Could not inspect {locked}" in report


def test_locked_temp_directory_does_not_report_clean_scan(tmp_path: Path) -> None:
    result = _run_section(tmp_path, "windows-repos.ps1", "repos")

    locked = tmp_path / "local" / "Temp" / "locked"
    assert result["raw"]["temp_git_dir_count"] == 0
    assert any(f"Could not inspect {locked}" in entry for entry in result["blocked"])
    assert not any("No stale worktrees found" in entry for entry in result["clean"])


def test_unreadable_repository_root_child_does_not_abort_repos_section(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    readable = home / "readable-repo"
    _run_git(home, "init", "-b", "main", str(readable))
    _run_git(
        home,
        "-C",
        str(readable),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    denied = home / "denied-child"
    (denied / ".git").mkdir(parents=True)
    (home / "plain-child").mkdir()

    result = _run_section(
        tmp_path, "windows-repos.ps1", "repos", denied_probe=denied / ".git"
    )

    assert result["raw"]["repo_count"] == 1
    assert [item["path"] for item in result["raw"]["repos"]] == [str(readable)]
    assert any(f"Could not inspect {denied}" in entry for entry in result["blocked"])
    assert not any("plain-child" in entry for entry in result["blocked"])
    assert not any("No stale worktrees found" in entry for entry in result["clean"])


HELPER_PROBE = r"""
Set-StrictMode -Version Latest
. $env:MM_HELPERS
$arguments = @($env:MM_ARGUMENTS_JSON | ConvertFrom-Json)
$result = Invoke-CommandWithTimeout -FilePath $env:MM_TARGET -ArgumentList $arguments -WorkingDirectory $env:MM_WORKING_DIRECTORY -TimeoutSeconds ([int]$env:MM_TIMEOUT_SECONDS)
$result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $env:MM_RESULT -Encoding utf8
"""


def _invoke_helper(
    tmp_path: Path,
    target: str,
    arguments: list[str],
    *,
    working_directory: Path | None = None,
    timeout_seconds: int = 15,
) -> dict:
    probe = tmp_path / "helper-probe.ps1"
    probe.write_text(HELPER_PROBE, encoding="utf-8")
    result_path = tmp_path / "helper-result.json"
    completed = subprocess.run(
        [_pwsh(), "-NoProfile", "-File", str(probe)],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **os.environ,
            "MM_HELPERS": str(SCRIPTS_DIR / "common" / "windows-helpers.ps1"),
            "MM_TARGET": target,
            "MM_ARGUMENTS_JSON": json.dumps(arguments),
            "MM_WORKING_DIRECTORY": str(working_directory or ""),
            "MM_TIMEOUT_SECONDS": str(timeout_seconds),
            "MM_RESULT": str(result_path),
        },
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(result_path.read_text(encoding="utf-8-sig"))


def test_powershell_shim_preserves_arguments_working_directory_and_exit_code(
    tmp_path: Path,
) -> None:
    shim = tmp_path / "shim space.ps1"
    shim.write_text(
        "param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Values)\n"
        "[Console]::Write((@{values=$values;cwd=(Get-Location).Path} | ConvertTo-Json -Compress))\n"
        "exit 7\n",
        encoding="utf-8",
    )
    arguments = [
        "plain",
        "space value",
        "-literal",
        "; & echo injected > injected.txt &",
    ]

    result = _invoke_helper(tmp_path, str(shim), arguments, working_directory=tmp_path)

    assert result["exit_code"] == 7
    assert result["error"] is None
    payload = json.loads(result["stdout"])
    assert payload["values"] == arguments
    assert payload["cwd"] == str(tmp_path)
    assert not (tmp_path / "injected.txt").exists()


def test_command_shim_preserves_arguments_without_command_injection(
    tmp_path: Path,
) -> None:
    shim = tmp_path / "shim space.cmd"
    shim.write_text(
        "@echo off\n"
        "setlocal DisableDelayedExpansion\n"
        "echo ARG1=%1\n"
        "echo ARG2=%2\n"
        "echo ARG3=%3\n"
        "echo ARG4=%4\n"
        "echo ARG5=%5\n"
        "echo ARG6=%6\n"
        "echo ARG7=%7\n"
        "echo ARG8=%8\n"
        "echo ARG9=%9\n"
        "echo CWD=%CD%\n"
        "exit /b 7\n",
        encoding="utf-8",
    )
    arguments = [
        "space value",
        "& echo injected > injected.txt &",
        "%PATH%",
        "^|<>!",
        "(paren) | pipe | < redir > out.txt",
        'say "hi" & echo injected2 > injected2.txt',
        'a" & echo injected3 > injected3.txt',
        "!!bang!!",
        "a^^b",
    ]

    result = _invoke_helper(tmp_path, str(shim), arguments, working_directory=tmp_path)

    assert result["exit_code"] == 7
    assert result["error"] is None
    output_lines = result["stdout"].splitlines()
    assert 'ARG1="space value"' in output_lines
    assert 'ARG2="& echo injected > injected.txt &"' in output_lines
    assert 'ARG3="%PATH%"' in output_lines
    assert 'ARG4="^|<>!"' in output_lines
    assert 'ARG5="(paren) | pipe | < redir > out.txt"' in output_lines
    # A literal quote reaches the batch doubled: cmd.exe splits batch parameters
    # on quote state, so "" keeps the value inside one quoted token, and a shim
    # forwarding %* to a program hands that program a single quote back.
    assert 'ARG6="say ""hi"" & echo injected2 > injected2.txt"' in output_lines
    assert 'ARG7="a"" & echo injected3 > injected3.txt"' in output_lines
    assert 'ARG8="!!bang!!"' in output_lines
    assert 'ARG9="a^^b"' in output_lines
    assert f"CWD={tmp_path}" in output_lines
    assert not (tmp_path / "injected.txt").exists()
    assert not (tmp_path / "injected2.txt").exists()
    assert not (tmp_path / "injected3.txt").exists()
    assert not (tmp_path / "out.txt").exists()


def test_direct_executable_invocation_is_unchanged(tmp_path: Path) -> None:
    result = _invoke_helper(
        tmp_path,
        _pwsh(),
        ["-NoProfile", "-Command", "[Console]::Write('direct-ok')"],
    )

    assert result["exit_code"] == 0
    assert result["stdout"] == "direct-ok"
    assert result["error"] is None


def test_unavailable_command_returns_error_evidence(tmp_path: Path) -> None:
    result = _invoke_helper(tmp_path, str(tmp_path / "missing-npm"), [])

    assert result["exit_code"] == -1
    assert result["error"]


def test_helper_returns_timeout_result_for_long_running_shim(tmp_path: Path) -> None:
    shim = tmp_path / "slow.ps1"
    shim.write_text("Start-Sleep -Seconds 60\n", encoding="utf-8")

    result = _invoke_helper(tmp_path, str(shim), [], timeout_seconds=1)

    assert result["timed_out"] is True
    assert result["exit_code"] == -1
    assert "Timed out" in result["error"]


SECTION_PROBE = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $env:MM_COMMON 'windows-helpers.ps1')
. (Join-Path $env:MM_COMMON $env:MM_MODULE)
function Invoke-CommandWithTimeout {
    param([string]$FilePath, [string[]]$ArgumentList = @(), [int]$TimeoutSeconds = 15, [string]$WorkingDirectory = '')
    $fixtureName = [System.IO.Path]::GetFileName($FilePath) + '.json'
    $fixturePath = Join-Path $env:MM_FIXTURES $fixtureName
    if (-not (Test-Path -LiteralPath $fixturePath)) { throw "No command fixture for $FilePath" }
    return Get-Content -LiteralPath $fixturePath -Raw -Encoding utf8 | ConvertFrom-Json
}
function Get-PnpDevice {
    [CmdletBinding()]param()
    if ($env:MM_PNP_ERROR -eq '1') { throw 'simulated PnP query failure' }
    $fixturePath = Join-Path $env:MM_FIXTURES 'pnp.json'
    if (Test-Path -LiteralPath $fixturePath) {
        foreach ($device in @(Get-Content -LiteralPath $fixturePath -Raw -Encoding utf8 | ConvertFrom-Json)) {
            Write-Output $device
        }
    }
}
function Get-Service {
    [CmdletBinding()]param([string]$Name)
    if ($env:MM_SERVICE_STATUS) {
        return [PSCustomObject]@{ Status = $env:MM_SERVICE_STATUS; StartType = 'Manual' }
    }
    return $null
}
$result = switch ($env:MM_SECTION) {
    'repos' {
        $deniedProbe = if ($env:MM_DENIED_PROBE) { $env:MM_DENIED_PROBE } else { Join-Path $env:MM_LOCAL 'Temp/locked/.git' }
        $null = New-Item -ItemType Directory -Path $deniedProbe -Force
        function Test-Path {
            [CmdletBinding()]param([string]$LiteralPath)
            if ($LiteralPath -eq $deniedProbe) {
                Write-Error 'Access denied' -Category PermissionDenied
                return $false
            }
            Microsoft.PowerShell.Management\Test-Path -LiteralPath $LiteralPath
        }
        Invoke-ReposAudit -HomeDir $env:MM_HOME -LocalAppData $env:MM_LOCAL
    }
    'harness' {
        $ErrorActionPreference = 'Stop'
        Invoke-HarnessAudit -HomeDir $env:MM_HOME
    }
    'disk' { Invoke-DiskAudit -HomeDir $env:MM_HOME -LocalAppData $env:MM_LOCAL -MaxDepth 1 -IsElevated $true -SkipElevated $false }
    'os' { Invoke-OsAudit -IsElevated $true -SkipElevated $false }
    'processes' {
        $probeRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $env:MM_HOME)).TrimEnd('\') + '\'
        $userRunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
        $startupFixturePath = Join-Path $env:MM_FIXTURES 'startup-run.json'
        $hasStartupFixture = Microsoft.PowerShell.Management\Test-Path -LiteralPath $startupFixturePath -PathType Leaf
        $startupProperties = if ($hasStartupFixture) {
            Microsoft.PowerShell.Management\Get-Content -LiteralPath $startupFixturePath -Raw -Encoding utf8 | ConvertFrom-Json
        } else {
            $null
        }
        function Get-Process { [CmdletBinding()]param([int[]]$Id) return @() }
        function Get-CimInstance {
            [CmdletBinding()]param([string]$ClassName)
            if ($ClassName -eq 'Win32_Process' -and $env:MM_CIM_PROCESS_ERROR -eq '1') {
                throw 'simulated Win32_Process query failure'
            }
            return @()
        }
        function Get-ScheduledTask {
            [CmdletBinding()]param()
            $errorPath = Join-Path $env:MM_FIXTURES 'scheduled-tasks-error.txt'
            if (Microsoft.PowerShell.Management\Test-Path -LiteralPath $errorPath -PathType Leaf) {
                throw (Microsoft.PowerShell.Management\Get-Content -LiteralPath $errorPath -Raw -Encoding utf8)
            }
            $fixturePath = Join-Path $env:MM_FIXTURES 'scheduled-tasks.json'
            if (Microsoft.PowerShell.Management\Test-Path -LiteralPath $fixturePath -PathType Leaf) {
                foreach ($scheduledTask in @(Microsoft.PowerShell.Management\Get-Content -LiteralPath $fixturePath -Raw -Encoding utf8 | ConvertFrom-Json)) {
                    Write-Output $scheduledTask
                }
            }
        }
        function Get-NetTCPConnection { [CmdletBinding()]param([string]$State) return @() }
        function Get-WinEvent { [CmdletBinding()]param([hashtable]$FilterHashtable, [int]$MaxEvents) return @() }
        function Get-ItemProperty {
            [CmdletBinding()]param([Parameter(Mandatory)][string]$LiteralPath)
            if ($hasStartupFixture -and $LiteralPath -eq $userRunKey) {
                return $startupProperties
            }
            return $null
        }
        function Test-Path {
            [CmdletBinding()]
            param(
                [Parameter(Mandatory)][string]$LiteralPath,
                [Microsoft.PowerShell.Commands.TestPathType]$PathType = [Microsoft.PowerShell.Commands.TestPathType]::Any
            )
            if ($LiteralPath -like 'HKCU:\*' -or $LiteralPath -like 'HKLM:\*') {
                return ($hasStartupFixture -and $LiteralPath -eq $userRunKey)
            }
            $candidateFullPath = try { [System.IO.Path]::GetFullPath($LiteralPath) } catch { return $false }
            if (-not $candidateFullPath.StartsWith($probeRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                return $false
            }
            Microsoft.PowerShell.Management\Test-Path @PSBoundParameters
        }
        Invoke-ProcessesAudit -HomeDir $env:MM_HOME
    }
    default { throw "Unknown section fixture: $env:MM_SECTION" }
}
[PSCustomObject]@{
    findings = @($result.findings)
    clean = @($result.clean | ForEach-Object { [string]$_ })
    blocked = @($result.blocked | ForEach-Object { [string]$_ })
    raw = $result.raw
} | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $env:MM_RESULT -Encoding utf8
"""


def _command_result(
    *,
    exit_code: int = 0,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
    error: str | None = None,
) -> dict:
    return {
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": timed_out,
        "error": error,
    }


def _run_section(
    tmp_path: Path,
    module_name: str,
    section: str,
    *,
    command_results: dict[str, dict] | None = None,
    pnp_devices: list[dict] | None = None,
    pnp_error: bool = False,
    cim_process_error: bool = False,
    service_status: str = "",
    scheduled_tasks: list[dict] | None = None,
    startup_run_entries: dict[str, str] | None = None,
    scheduled_task_error: str | None = None,
    denied_probe: Path | None = None,
) -> dict:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir(exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    local = tmp_path / "local"
    local.mkdir(exist_ok=True)
    for command, result in (command_results or {}).items():
        (fixtures / f"{command}.json").write_text(json.dumps(result), encoding="utf-8")
    if pnp_devices is not None:
        (fixtures / "pnp.json").write_text(json.dumps(pnp_devices), encoding="utf-8")
    if scheduled_tasks is not None:
        (fixtures / "scheduled-tasks.json").write_text(
            json.dumps(scheduled_tasks), encoding="utf-8"
        )
    if scheduled_task_error is not None:
        (fixtures / "scheduled-tasks-error.txt").write_text(
            scheduled_task_error, encoding="utf-8"
        )
    if startup_run_entries is not None:
        (fixtures / "startup-run.json").write_text(
            json.dumps(startup_run_entries), encoding="utf-8"
        )
    probe = tmp_path / "section-probe.ps1"
    probe.write_text(SECTION_PROBE, encoding="utf-8")
    result_path = tmp_path / "section-result.json"
    completed = subprocess.run(
        [_pwsh(), "-NoProfile", "-File", str(probe)],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **os.environ,
            "MM_COMMON": str(SCRIPTS_DIR / "common"),
            "MM_MODULE": module_name,
            "MM_SECTION": section,
            "MM_FIXTURES": str(fixtures),
            "MM_HOME": str(home),
            "MM_LOCAL": str(local),
            "MM_RESULT": str(result_path),
            "MM_PNP_ERROR": "1" if pnp_error else "0",
            "MM_CIM_PROCESS_ERROR": "1" if cim_process_error else "0",
            "MM_SERVICE_STATUS": service_status,
            "MM_DENIED_PROBE": str(denied_probe) if denied_probe else "",
        },
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(result_path.read_text(encoding="utf-8-sig"))


def _assert_section_category(
    result: dict,
    category: str,
    needle: str,
    clean_scope: str,
    finding_kind: str,
) -> None:
    clean = "\n".join(result["clean"])
    blocked = "\n".join(result["blocked"])
    findings = [item for item in result["findings"] if item["kind"] == finding_kind]
    if category == "clean":
        assert needle in clean
        assert clean_scope not in blocked
        assert not findings
    elif category == "blocked":
        assert needle in blocked
        assert clean_scope not in clean
        assert not findings
    else:
        assert category == "finding"
        assert any(item["kind"] == needle for item in findings)
        assert clean_scope not in clean
        assert clean_scope not in blocked


@pytest.mark.parametrize(
    ("command_result", "category", "needle"),
    [
        pytest.param(
            _command_result(stdout="{}"),
            "clean",
            "npm reported no outdated global packages",
            id="empty-map",
        ),
        pytest.param(
            _command_result(
                exit_code=1,
                stdout='{"left-pad":{"current":"1.0.0","wanted":"1.1.0","latest":"2.0.0"}}',
            ),
            "finding",
            "npm_global_outdated",
            id="outdated-map",
        ),
        pytest.param(
            _command_result(exit_code=2, stdout="{}", stderr="registry failed"),
            "blocked",
            "npm outdated -g",
            id="command-error-issue-27",
        ),
        pytest.param(
            _command_result(
                exit_code=-1, stdout="{}", timed_out=True, error="Timed out"
            ),
            "blocked",
            "npm outdated -g",
            id="timeout-issue-27",
        ),
        pytest.param(
            _command_result(stdout="not-json"),
            "blocked",
            "npm outdated -g",
            id="malformed-json-issue-27",
        ),
        pytest.param(
            _command_result(stdout='{"error":{"code":"EREGISTRY"}}'),
            "blocked",
            "npm outdated -g",
            id="json-error-object-issue-27",
        ),
        pytest.param(
            _command_result(
                stdout='{"left-pad":{"current":"1.0.0","wanted":"1.1.0","latest":"2.0.0"}}'
            ),
            "blocked",
            "npm outdated -g",
            id="inconsistent-success-map-issue-27",
        ),
    ],
)
def test_npm_outdated_requires_recognized_command_and_json_results(
    tmp_path: Path, command_result: dict, category: str, needle: str
) -> None:
    result = _run_section(
        tmp_path,
        "windows-harness.ps1",
        "harness",
        command_results={"npm": command_result},
    )

    _assert_section_category(result, category, needle, "npm", "npm_global_outdated")
    if category == "blocked":
        assert result["raw"]["npm_global_outdated"] is None
    elif category == "clean":
        assert result["raw"]["npm_global_outdated"] == {}
    else:
        assert result["raw"]["npm_global_outdated"]["left-pad"]["latest"] == "2.0.0"


@pytest.mark.parametrize(
    ("command_result", "category", "needle", "expected_recommendation"),
    [
        pytest.param(
            _command_result(stdout="Component Store Cleanup Recommended : No"),
            "clean",
            "WinSxS component store analyze clean",
            False,
            id="recognized-no",
        ),
        pytest.param(
            _command_result(stdout="Component Store Cleanup Recommended : Yes"),
            "finding",
            "dism_component_store",
            True,
            id="recognized-yes",
        ),
        pytest.param(
            _command_result(
                exit_code=1,
                stdout="Component Store Cleanup Recommended : No",
                stderr="DISM failed",
            ),
            "blocked",
            "DISM AnalyzeComponentStore",
            None,
            id="failure-issue-27",
        ),
        pytest.param(
            _command_result(
                exit_code=-1,
                stdout="Component Store Cleanup Recommended : No",
                timed_out=True,
                error="Timed out",
            ),
            "blocked",
            "DISM AnalyzeComponentStore",
            None,
            id="timeout-issue-27",
        ),
        pytest.param(
            _command_result(stdout=""),
            "blocked",
            "DISM AnalyzeComponentStore",
            None,
            id="empty-issue-27",
        ),
        pytest.param(
            _command_result(stdout="Bereinigung empfohlen: Nein"),
            "blocked",
            "DISM AnalyzeComponentStore",
            None,
            id="unrecognized-localized-issue-27",
        ),
    ],
)
def test_dism_requires_successful_recognized_analysis(
    tmp_path: Path,
    command_result: dict,
    category: str,
    needle: str,
    expected_recommendation: bool | None,
) -> None:
    result = _run_section(
        tmp_path,
        "windows-disk.ps1",
        "disk",
        command_results={"dism.exe": command_result},
    )

    _assert_section_category(
        result, category, needle, "WinSxS component store", "dism_component_store"
    )
    assert result["raw"]["dism_cleanup_recommended"] == expected_recommendation


@pytest.mark.parametrize(
    (
        "command_result",
        "service_status",
        "category",
        "needle",
        "expected_synced",
        "expected_source",
    ),
    [
        pytest.param(
            _command_result(stdout="Source: time.windows.com\r\n"),
            "",
            "clean",
            "Windows Time synced",
            True,
            "time.windows.com",
            id="usable-source",
        ),
        pytest.param(
            _command_result(stdout="Source: Local CMOS Clock\r\n"),
            "",
            "finding",
            "w32tm_unsynced",
            False,
            "Local CMOS Clock",
            id="local-clock",
        ),
        pytest.param(
            _command_result(stdout="Source: Free-running System Clock\r\n"),
            "",
            "finding",
            "w32tm_unsynced",
            False,
            "Free-running System Clock",
            id="free-running-clock",
        ),
        pytest.param(
            _command_result(exit_code=1, stderr="service stopped"),
            "Stopped",
            "blocked",
            "w32tm /query /status",
            None,
            "Service Stopped (Manual)",
            id="failed-query-stopped-service-issue-27",
        ),
        pytest.param(
            _command_result(stdout="Leap Indicator: 3"),
            "",
            "blocked",
            "w32tm /query /status",
            None,
            "Unavailable",
            id="unparseable-issue-27",
        ),
        pytest.param(
            _command_result(stdout=""),
            "",
            "blocked",
            "w32tm /query /status",
            None,
            "Unavailable",
            id="empty-issue-27",
        ),
        pytest.param(
            _command_result(exit_code=-1, timed_out=True, error="Timed out"),
            "",
            "blocked",
            "w32tm /query /status",
            None,
            "Unavailable",
            id="timeout-unavailable-service-issue-27",
        ),
        pytest.param(
            _command_result(stdout="Source: Unknown\r\n"),
            "",
            "blocked",
            "w32tm /query /status",
            None,
            "Unavailable",
            id="unknown-source-issue-27",
        ),
    ],
)
def test_clock_sync_requires_a_usable_source(
    tmp_path: Path,
    command_result: dict,
    service_status: str,
    category: str,
    needle: str,
    expected_synced: bool | None,
    expected_source: str,
) -> None:
    result = _run_section(
        tmp_path,
        "windows-os.ps1",
        "os",
        command_results={"w32tm.exe": command_result},
        service_status=service_status,
    )

    _assert_section_category(result, category, needle, "Windows Time", "w32tm_unsynced")
    assert result["raw"]["w32tm_synced"] == expected_synced
    assert result["raw"]["w32tm_source"] == expected_source


@pytest.mark.parametrize(
    (
        "devices",
        "pnp_error",
        "category",
        "needle",
        "expected_count",
        "expected_known",
        "expected_problems",
    ),
    [
        pytest.param(
            None,
            True,
            "blocked",
            "Get-PnpDevice",
            None,
            0,
            0,
            id="query-failure-issue-27",
        ),
        pytest.param(
            [
                {
                    "Status": "OK",
                    "Class": "Net",
                    "FriendlyName": "Adapter",
                    "InstanceId": "PCI\\1",
                }
            ],
            False,
            "clean",
            "PnP devices report Status OK",
            1,
            1,
            0,
            id="observed-ok-device",
        ),
        pytest.param(
            [],
            False,
            "blocked",
            "Get-PnpDevice",
            0,
            0,
            0,
            id="empty-device-set-issue-27",
        ),
        pytest.param(
            [
                {
                    "Status": "Unknown",
                    "Class": "Net",
                    "FriendlyName": "Ghost",
                    "InstanceId": "PCI\\2",
                }
            ],
            False,
            "blocked",
            "Get-PnpDevice",
            1,
            0,
            0,
            id="unknown-only-issue-27",
        ),
        pytest.param(
            [
                {
                    "Status": "OK",
                    "Class": "Net",
                    "FriendlyName": "Adapter",
                    "InstanceId": "PCI\\1",
                },
                {
                    "Status": "Unknown",
                    "Class": "Net",
                    "FriendlyName": "Ghost",
                    "InstanceId": "PCI\\2",
                },
                {
                    "Status": "Error",
                    "Class": "USB",
                    "FriendlyName": "Device",
                    "InstanceId": "USB\\3",
                },
            ],
            False,
            "finding",
            "pnp_problem_devices",
            3,
            2,
            1,
            id="observed-problem-device",
        ),
    ],
)
def test_pnp_clean_claim_requires_observed_known_devices(
    tmp_path: Path,
    devices: list[dict] | None,
    pnp_error: bool,
    category: str,
    needle: str,
    expected_count: int | None,
    expected_known: int,
    expected_problems: int,
) -> None:
    result = _run_section(
        tmp_path,
        "windows-os.ps1",
        "os",
        command_results={
            "w32tm.exe": _command_result(stdout="Source: time.windows.com")
        },
        pnp_devices=devices,
        pnp_error=pnp_error,
    )

    _assert_section_category(
        result, category, needle, "PnP devices", "pnp_problem_devices"
    )
    assert result["raw"]["pnp_device_count"] == expected_count
    assert result["raw"]["pnp_known_device_count"] == expected_known
    assert result["raw"]["pnp_query_failed"] == pnp_error
    assert len(result["raw"]["pnp_problems"]) == expected_problems


def test_wsl_reclaim_advice_uses_experimental_section(tmp_path: Path) -> None:
    result = _run_section(tmp_path, "windows-processes.ps1", "processes")

    finding = next(
        item for item in result["findings"] if item["kind"] == "wslconfig_missing"
    )
    assert "[experimental] autoMemoryReclaim=gradual" in finding["action_on_approval"]
    assert "[wsl2] autoMemoryReclaim" not in finding["action_on_approval"]
    assert not any(
        "Win32_Process CIM query failed" in entry for entry in result["blocked"]
    )
    assert "No orphaned test/analyzer/MCP worker processes detected" in result["clean"]
    assert result["raw"]["orphans"] == []
    assert result["raw"]["mcp_instances"] == {}


def test_win32_process_query_failure_issue_113(tmp_path: Path) -> None:
    result = _run_section(
        tmp_path,
        "windows-processes.ps1",
        "processes",
        cim_process_error=True,
    )

    expected_blocked = (
        "Win32_Process CIM query failed: simulated Win32_Process query failure"
    )
    assert expected_blocked in result["blocked"]
    assert not any(item["kind"] == "orphan_processes" for item in result["findings"])
    assert any(item["kind"] == "wslconfig_missing" for item in result["findings"])
    assert "orphans" in result["raw"]
    assert "mcp_instances" in result["raw"]
    failures = []
    if "No orphaned test/analyzer/MCP worker processes detected" in result["clean"]:
        failures.append("unexpected clean orphan claim")
    if result["raw"]["orphans"] is not None:
        failures.append(f"raw.orphans={result['raw']['orphans']!r}")
    if result["raw"]["mcp_instances"] is not None:
        failures.append(f"raw.mcp_instances={result['raw']['mcp_instances']!r}")
    assert not failures, ", ".join(failures)


def test_non_exec_task_action(tmp_path: Path) -> None:
    missing_executable = tmp_path / "missing-task-binary.exe"
    task_path = r"\Vendor\BackgroundSync"
    result = _run_section(
        tmp_path,
        "windows-processes.ps1",
        "processes",
        scheduled_tasks=[
            {
                "TaskPath": "\\Vendor\\",
                "TaskName": "BackgroundSync",
                "State": "Ready",
                "Actions": [
                    {"ClassId": "{00000000-0000-0000-0000-000000000001}"},
                    {"Execute": str(missing_executable)},
                ],
            }
        ],
    )

    assert result["raw"]["broken_tasks"] == [
        {
            "task_path": task_path,
            "execute": str(missing_executable),
        }
    ]
    task_findings = [
        item
        for item in result["findings"]
        if item["kind"] == "scheduled_task_missing_exe"
    ]
    assert len(task_findings) == 1
    assert task_path in task_findings[0]["evidence"]
    assert result["blocked"] == []


def test_scheduled_task_enumeration_failure_is_blocked_not_clean_issue_40(
    tmp_path: Path,
) -> None:
    result = _run_section(
        tmp_path,
        "windows-processes.ps1",
        "processes",
        scheduled_task_error="synthetic task enumeration failure",
    )

    assert any("ScheduledTask inspection failed" in b for b in result["blocked"])
    assert not any("scheduled task binaries" in c for c in result["clean"])
    assert result["raw"]["broken_tasks"] is None


@pytest.mark.parametrize(
    ("file_name", "clean_fragments", "failed_raw_fields", "successful_raw_fields"),
    [
        pytest.param(
            ".claude/settings.json",
            ("settings.json hooks exist", "settings.json specify a timeout"),
            ("missing_hook_paths", "hooks_without_timeout"),
            ("unresolved_mcp", "stale_project_keys"),
            id="malformed-hook-settings",
        ),
        pytest.param(
            ".claude.json",
            ("MCP server commands", "stale project keys"),
            ("unresolved_mcp", "stale_project_keys"),
            ("missing_hook_paths", "hooks_without_timeout"),
            id="malformed-claude-json",
        ),
    ],
)
def test_malformed_harness_json_is_blocked_not_clean_issue_40(
    tmp_path: Path,
    file_name: str,
    clean_fragments: tuple[str, ...],
    failed_raw_fields: tuple[str, ...],
    successful_raw_fields: tuple[str, ...],
) -> None:
    home = tmp_path / "home"
    target = home / file_name
    target.parent.mkdir(parents=True)
    target.write_text("{not json", encoding="utf-8")

    result = _run_section(
        tmp_path,
        "windows-harness.ps1",
        "harness",
        command_results={"npm": _command_result(stdout="{}")},
    )

    assert any("Failed to parse" in b for b in result["blocked"])
    for fragment in clean_fragments:
        assert not any(fragment in c for c in result["clean"])
    for field in failed_raw_fields:
        assert result["raw"][field] is None
    for field in successful_raw_fields:
        assert result["raw"][field] == []
    assert any("retired model IDs" in c for c in result["clean"])
    assert any("npm reported no outdated" in c for c in result["clean"])


def test_unreadable_model_config_is_blocked_not_clean_issue_40(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    (home / ".config" / "opencode" / "opencode.json").mkdir(parents=True)

    result = _run_section(
        tmp_path,
        "windows-harness.ps1",
        "harness",
        command_results={"npm": _command_result(stdout="{}")},
    )

    assert any("opencode.json" in b for b in result["blocked"])
    assert not any("retired model IDs" in c for c in result["clean"])
    assert result["raw"]["retired_model_hits"] is None
    assert any("npm reported no outdated" in c for c in result["clean"])


def test_failed_project_inspection_preserves_clean_mcp_issue_40(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {"local": {"command": "Get-Item"}},
                "projects": {str(tmp_path / "project") + "\0": {}},
            }
        ),
        encoding="utf-8",
    )

    result = _run_section(
        tmp_path,
        "windows-harness.ps1",
        "harness",
        command_results={"npm": _command_result(stdout="{}")},
    )

    assert result["raw"]["stale_project_keys"] is None
    assert not any("stale project keys" in item for item in result["clean"])
    assert result["raw"]["unresolved_mcp"] == []
    assert any("MCP server commands" in item for item in result["clean"])
    assert any("Project key inspection failed" in item for item in result["blocked"])


def test_failed_mcp_inspection_preserves_stale_project_result_issue_40(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    stale_project = str(tmp_path / "missing-project")
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {"local": {"command": "bad\0command"}},
                "projects": {stale_project: {}},
            }
        ),
        encoding="utf-8",
    )

    result = _run_section(
        tmp_path,
        "windows-harness.ps1",
        "harness",
        command_results={"npm": _command_result(stdout="{}")},
    )

    mcp_blocked = [b for b in result["blocked"] if "MCP command inspection failed" in b]
    assert len(mcp_blocked) == 1
    assert not any("Project key inspection failed" in b for b in result["blocked"])
    assert not any("MCP server commands" in item for item in result["clean"])
    assert result["raw"]["unresolved_mcp"] is None
    assert result["raw"]["stale_project_keys"] == [stale_project]
    assert any(
        item["kind"] == "claude_json_stale_projects"
        and stale_project in item["evidence"]
        for item in result["findings"]
    )


def test_url_only_mcp_server(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    missing_command = tmp_path / "missing-mcp-server.exe"
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "remote-http": {
                        "type": "http",
                        "url": "https://mcp.example.invalid/mcp",
                    },
                    "broken-local": {
                        "command": str(missing_command),
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    result = _run_section(
        tmp_path,
        "windows-harness.ps1",
        "harness",
        command_results={"npm": _command_result(stdout="{}")},
    )

    expected_entry = f"broken-local: {missing_command}"
    assert result["raw"]["unresolved_mcp"] == [expected_entry]
    mcp_findings = [
        item for item in result["findings"] if item["kind"] == "mcp_command_unresolved"
    ]
    assert len(mcp_findings) == 1
    assert mcp_findings[0]["evidence"] == expected_entry
    assert result["blocked"] == []


def test_startup_run_commands_with_spaces(tmp_path: Path) -> None:
    (tmp_path / "Program Files" / "Vendor").mkdir(parents=True)
    present_executable = tmp_path / "Program Files" / "Vendor Suite" / "Vendor App.exe"
    present_executable.parent.mkdir(parents=True)
    present_executable.write_bytes(b"")
    missing_executable = (
        tmp_path / "Program Files" / "Vendor Missing" / "Missing App.exe"
    )
    dotted_directory = tmp_path / "Program Files" / "Vendor.exe Tools"
    dotted_directory.mkdir(parents=True)
    dotted_missing_executable = dotted_directory / "Missing App.exe"
    quoted_executable = tmp_path / "Program Files" / "Quoted Suite" / "Quoted App.exe"
    quoted_executable.parent.mkdir(parents=True)
    quoted_executable.write_bytes(b"")

    present_command = f"{present_executable} --startup"
    missing_command = f"{missing_executable} --startup"
    dotted_missing_command = f"{dotted_missing_executable} --startup"
    quoted_command = f'"{quoted_executable}" --startup'
    run_key = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

    result = _run_section(
        tmp_path,
        "windows-processes.ps1",
        "processes",
        startup_run_entries={
            "PresentApp": present_command,
            "MissingApp": missing_command,
            "DottedDirectoryMissingApp": dotted_missing_command,
            "QuotedControl": quoted_command,
        },
    )

    assert result["blocked"] == []
    startup_items = {item["name"]: item for item in result["raw"]["startup_items"]}
    assert set(startup_items) == {
        "PresentApp",
        "MissingApp",
        "DottedDirectoryMissingApp",
        "QuotedControl",
    }

    assert startup_items["PresentApp"] == {
        "key": run_key,
        "name": "PresentApp",
        "command": present_command,
        "exists": True,
        "enabled": True,
    }
    assert startup_items["QuotedControl"] == {
        "key": run_key,
        "name": "QuotedControl",
        "command": quoted_command,
        "exists": True,
        "enabled": True,
    }
    assert startup_items["MissingApp"] == {
        "key": run_key,
        "name": "MissingApp",
        "command": missing_command,
        "exists": False,
        "enabled": True,
    }
    assert startup_items["DottedDirectoryMissingApp"] == {
        "key": run_key,
        "name": "DottedDirectoryMissingApp",
        "command": dotted_missing_command,
        "exists": False,
        "enabled": True,
    }

    missing_findings = [
        item for item in result["findings"] if item["kind"] == "startup_missing_binary"
    ]
    assert len(missing_findings) == 2
    for entry_name, expected_executable in (
        ("MissingApp", missing_executable),
        ("DottedDirectoryMissingApp", dotted_missing_executable),
    ):
        finding = next(
            item for item in missing_findings if f"'{entry_name}'" in item["what"]
        )
        assert finding["path"] == run_key
        assert (
            finding["evidence"]
            == f"{entry_name} -> {expected_executable} (unquoted Run command could not be resolved to an existing file)"
        )
        assert finding["confidence"] == "low"
        assert finding["classification"] == "needs-judgment"
        assert finding["recommendation"] == "needs_human_judgment"
        expected_advice = (
            f"Inspect the Run entry '{entry_name}' under '{run_key}' manually"
        )
        assert finding["action_on_approval"] == expected_advice
        assert finding["action"] == expected_advice


def test_final_clock_summary_renders_unknown_as_unknown(tmp_path: Path) -> None:
    copied_scripts = tmp_path / "scripts"
    shutil.copytree(SCRIPTS_DIR, copied_scripts)
    (copied_scripts / "common" / "windows-os.ps1").write_text(
        "function Invoke-OsAudit {\n"
        "    param([bool]$IsElevated = $false, [bool]$SkipElevated = $false)\n"
        "    return [PSCustomObject]@{\n"
        "        findings = [System.Collections.Generic.List[object]]::new()\n"
        "        clean = [System.Collections.Generic.List[string]]::new()\n"
        "        blocked = [System.Collections.Generic.List[string]]::new()\n"
        "        raw = [PSCustomObject]@{ w32tm_synced = $null; w32tm_source = 'Unknown' }\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    home = tmp_path / "home"
    home.mkdir()
    output_dir = tmp_path / "out"
    completed = subprocess.run(
        [
            _pwsh(),
            "-NoProfile",
            "-File",
            str(copied_scripts / "audit.ps1"),
            "-Sections",
            "os",
            "-OutputDir",
            str(output_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={
            **_git_environment(home),
            "LOCALAPPDATA": str(tmp_path / "local"),
        },
    )

    assert completed.returncode == 0, completed.stderr
    report = (output_dir / "report.md").read_text(encoding="utf-8-sig")
    assert "w32tm sync state: unknown (Source: Unknown)" in report
    raw = json.loads((output_dir / "raw" / "os.json").read_text(encoding="utf-8-sig"))
    assert raw["w32tm_synced"] is None


def test_windows_audit_output_failure_is_visible(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    output_file = tmp_path / "out"
    output_file.write_text("not a directory", encoding="utf-8")

    result = _run_audit(
        output_file,
        home,
        tmp_path / "local",
        sections=("env",),
    )

    assert result.returncode != 0
    assert "Audit complete" not in result.stdout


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
