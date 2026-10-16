# Keep the cross-platform regression matrix together in the existing script test module.
import json
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
AUDIT_PS1 = SCRIPTS_DIR / "audit.ps1"
CLEANUP_PS1 = SCRIPTS_DIR / "cleanup.ps1"
AUDIT_SH = SCRIPTS_DIR / "audit.sh"
CLEANUP_SH = SCRIPTS_DIR / "cleanup.sh"

REQUIRED_FINDING_KEYS = {
    "kind",
    "what",
    "path",
    "evidence",
    "recommendation",
    "confidence",
    "rationale",
    "action_on_approval",
    "section",
    "os",
    "classification",
    "reclaim_bytes",
    "precondition",
    "action",
}

REQUIRED_REPORT_HEADINGS = (
    "## Summary",
    "## Findings",
    "## Checked and clean",
    "## Blocked or skipped",
)

PROCESS_TIMEOUT = int(os.environ.get("MAINTENANCE_TEST_TIMEOUT", "120"))


def _unix_fixture(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    binary = tmp_path / "bin"
    binary.mkdir()
    return {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{binary}:/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
    }


def _unix_command(tmp_path: Path, name: str, body: str) -> None:
    command = tmp_path / "bin" / name
    command.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    command.chmod(0o755)


def _unix_cleanup_case(tmp_path: Path, case: str) -> None:
    environment = _unix_fixture(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep").write_text("valuable")
    item = {
        "kind": "temp_scratch",
        "what": "fixture",
        "path": str(target),
        "classification": "safe-mechanical",
        "precondition": "none",
    }
    expected = "skipped_precondition"
    runtime = None
    if case.startswith("guard-"):
        guard = case.removeprefix("guard-")
        item["precondition"] = (
            "no_uv_lock" if guard == "uv-error" else "process_stopped:npm"
        )
        if guard in {"python-runtime", "python-versioned-runtime"}:
            item["precondition"] = "process_stopped:pip"
            launcher = tmp_path / (
                "pip3.13" if guard == "python-versioned-runtime" else "pip.py"
            )
            launcher.write_text(
                "import sys\nprint('ready', flush=True)\nsys.stdin.read()\n"
            )
            arguments = (
                [sys.executable, str(launcher)]
                if guard == "python-versioned-runtime"
                else [sys.executable, "-m", "pip"]
            )
            runtime = subprocess.Popen(
                arguments,
                cwd=tmp_path,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            assert runtime.stdout.readline().strip() == "ready"
        elif guard in {"node-runtime", "node-alias-runtime"}:
            node = shutil.which("node")
            if not node:
                pytest.skip("node is unavailable")
            title = "npx install" if guard == "node-alias-runtime" else "npm install"
            runtime = subprocess.Popen(
                [
                    node,
                    "-e",
                    f"process.title='{title}'; console.log('ready'); process.stdin.resume()",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            assert runtime.stdout.readline().strip() == "ready"
        else:
            status = 2 if guard.endswith("error") else 0
            _unix_command(
                tmp_path,
                "pgrep",
                f"import sys\nprint('inspection fixture')\nsys.exit({status})\n",
            )
        if runtime:
            # Query real argv, but restrict matches to this fixture's process so
            # unrelated host npm/pytest sessions cannot make this guard pass.
            pgrep = shutil.which("pgrep")
            _unix_command(
                tmp_path,
                "pgrep",
                "import subprocess, sys\n"
                f"result = subprocess.run([{pgrep!r}, *sys.argv[1:]], capture_output=True, text=True)\n"
                "if result.returncode not in (0, 1): sys.exit(result.returncode)\n"
                f"matched = {str(runtime.pid)!r} in result.stdout.splitlines()\n"
                f"print({str(runtime.pid)!r} if matched else '')\n"
                "sys.exit(0 if matched else 1)\n",
            )
    elif case.startswith("worktree-"):
        repository = tmp_path / "repository"

        def git(*arguments: str) -> str:
            return subprocess.run(
                ["git", *arguments],
                env=environment,
                check=True,
                capture_output=True,
                text=True,
                timeout=PROCESS_TIMEOUT,
            ).stdout.strip()

        git("init", "-b", "main", str(repository))
        git(
            "-C",
            str(repository),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "initial",
        )
        git("-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD")
        shutil.rmtree(target)
        git("-C", str(repository), "worktree", "add", "-b", "topic", str(target))
        item.update(
            kind="worktree_merged_clean",
            precondition="worktree_clean",
            audited_head=git("-C", str(target), "rev-parse", "HEAD"),
            audited_branch="refs/heads/topic",
            merge_ref="refs/remotes/origin/main",
            merge_head=git("-C", str(target), "rev-parse", "origin/main"),
        )
        edge = case.removeprefix("worktree-")
        if edge == "hidden-untracked":
            git("-C", str(target), "config", "status.showUntrackedFiles", "no")
            (target / "keep").write_text("untracked work")
        elif edge == "locked":
            git("-C", str(repository), "worktree", "lock", str(target))
        elif edge == "new-commit":
            git(
                "-C",
                str(target),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "--allow-empty",
                "-m",
                "unmerged",
            )
        elif edge == "branch-switch":
            git("-C", str(target), "switch", "-c", "different")
        elif edge == "valid":
            expected = "executed"
    elif case.startswith("cache-"):
        tool = case.removeprefix("cache-")
        item.update(kind=f"cache_{tool}", precondition="none")
        _unix_command(tmp_path, "pgrep", "import sys\nsys.exit(1)\n")
        other = tmp_path / "other-cache"
        other.mkdir()
        (other / "keep").write_text("unapproved")
        environment.update(
            PIP_CACHE_DIR=str(other),
            UV_CACHE_DIR=str(other),
            npm_config_cache=str(other),
            npm_config_store_dir=str(other),
        )
        _unix_command(
            tmp_path,
            tool,
            "import os, pathlib, sys\n"
            "arguments = sys.argv[1:]\n"
            "option = {'pip':'--cache-dir','uv':'--cache-dir','npm':'--cache','pnpm':'--store-dir'}[pathlib.Path(sys.argv[0]).name]\n"
            "location = arguments[arguments.index(option)+1] if option in arguments else os.environ['PIP_CACHE_DIR']\n"
            "if 'dir' in arguments or 'path' in arguments or 'get' in arguments: print(location)\n"
            "else: (pathlib.Path(location) / 'keep').unlink()\n",
        )
        expected = "executed"
    elif case == "failed-action":
        item.update(kind="cache_pip")
        _unix_command(tmp_path, "pgrep", "import sys\nsys.exit(1)\n")
        _unix_command(
            tmp_path,
            "pip",
            "import sys\n"
            "if 'dir' in sys.argv: print(sys.argv[sys.argv.index('--cache-dir')+1])\n"
            "else: print('purge failed', file=sys.stderr); sys.exit(9)\n",
        )
        expected = "failed"
    manifest = tmp_path / "manifest.json"
    continuation = tmp_path / "continuation.tmp"
    continuation.write_text("scratch")
    items = [item]
    if case == "failed-action":
        items.append(
            {
                "kind": "temp_scratch",
                "path": str(continuation),
                "classification": "safe-mechanical",
            }
        )
    manifest.write_text(json.dumps(items))
    try:
        result = subprocess.run(
            [_find_bash(), str(CLEANUP_SH), "--manifest", str(manifest), "--execute"],
            env=environment,
            capture_output=True,
            text=True,
            timeout=PROCESS_TIMEOUT,
        )
    finally:
        if runtime:
            runtime.communicate(input="", timeout=PROCESS_TIMEOUT)
    records = [
        json.loads(line)
        for line in (tmp_path / "cleanup-log.jsonl").read_text().splitlines()
    ]
    assert records[0]["outcome"] == expected, (result.stderr, records)
    if expected == "executed":
        assert not (target / "keep").exists()
    else:
        assert target.exists()
        assert result.returncode != 0
    if case.startswith("cache-"):
        assert (other / "keep").read_text() == "unapproved"
    if case == "failed-action":
        assert not continuation.exists()
        assert "purge failed" in records[0]["stderr"]


def _unix_audit_case(tmp_path: Path, case: str) -> None:
    environment = _unix_fixture(tmp_path)
    output = tmp_path / "output"
    section = "env"
    needle = ""
    blocked = False
    if case.startswith("smart-"):
        _unix_command(tmp_path, "uname", "print('Linux')\n")
        _unix_command(
            tmp_path,
            "df",
            "print('Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/mock 100 10 90 10% /')\n",
        )
        _unix_command(tmp_path, "timedatectl", "print('yes')\n")
        scan_status = 2 if case == "smart-scan-error" else 0
        health_status = 8 if case == "smart-failed" else 0
        health = "FAILED!" if case == "smart-failed" else "PASSED"
        health_output = (
            "unrecognized response"
            if case == "smart-unknown"
            else f"SMART overall-health self-assessment test result: {health}"
        )
        _unix_command(
            tmp_path,
            "smartctl",
            "import sys\n"
            f"if '--scan' in sys.argv: print('/dev/fixture -d sat'); sys.exit({scan_status})\n"
            f"print({health_output!r}); sys.exit({health_status})\n",
        )
        spec = importlib.util.spec_from_file_location(
            "unix_audit", SCRIPTS_DIR / "common" / "unix-audit.py"
        )
        module = importlib.util.module_from_spec(spec)
        with pytest.MonkeyPatch.context() as patch:
            patch.syspath_prepend(str(SCRIPTS_DIR / "common"))
            spec.loader.exec_module(module)
            for key, value in environment.items():
                patch.setenv(key, value)
            for key, value in {
                "MM_OUTPUT_DIR": str(output),
                "MM_SECTIONS": "os",
                "MM_SKIP_ELEVATED": "0",
            }.items():
                patch.setenv(key, value)
            patch.setattr(module.os, "geteuid", lambda: 0)
            module.main()
        report = (output / "report.md").read_text()
        if case == "smart-failed":
            assert "smart_health_failed" in (output / "findings.json").read_text()
        elif case == "smart-healthy":
            assert "SMART health passed" in report
        else:
            assert "smart" in report.split("## Blocked or skipped")[1].lower()
            assert "SMART health passed" not in report
        raw = (output / "raw" / "os.json").read_text()
        assert '"--scan"' in raw
        if case != "smart-scan-error":
            assert '"-H"' in raw
        return
    if case.startswith("missing-"):
        script, option = case.removeprefix("missing-").split(":")
        result = subprocess.run(
            [_find_bash(), str(AUDIT_SH if script == "audit" else CLEANUP_SH), option],
            env=environment,
            capture_output=True,
            text=True,
            timeout=PROCESS_TIMEOUT,
        )
        assert result.returncode != 0
        assert "operand" in result.stderr.lower() or "argument" in result.stderr.lower()
        return
    if case == "output-file":
        output.write_text("not a directory")
    elif case.startswith("journal-"):
        section = "disk"
        blocked = case == "journal-error"
        needle = "journal"
        _unix_command(
            tmp_path,
            "journalctl",
            "import sys\n"
            + (
                "print('inspection denied', file=sys.stderr); sys.exit(1)\n"
                if blocked
                else "print('Archived and active journals take up 10.0M in the file system.')\n"
            ),
        )
        for tool in ("pip", "uv", "npm", "pnpm", "du"):
            _unix_command(tmp_path, tool, "import sys\nsys.exit(1)\n")
    elif case == "systemctl-error":
        section, needle, blocked = "processes", "systemctl", True
        _unix_command(
            tmp_path,
            "systemctl",
            "import sys\nprint('Failed to connect to bus', file=sys.stderr)\nsys.exit(1)\n",
        )
        _unix_command(tmp_path, "ps", "print('')\n")
        _unix_command(
            tmp_path, "ss", "print('State Recv-Q Send-Q Local Address:Port')\n"
        )
    elif case == "gitconfig-error":
        needle, blocked = "git", True
        Path(environment["GIT_CONFIG_GLOBAL"]).write_text("[broken\n")
    elif case == "path-unsafe":
        environment["PATH"] += "::.:"
        needle = "PATH"
    elif case in {"harness-broken", "harness-invalid", "harness-invalid-nested"}:
        section = "harness"
        claude = Path(environment["HOME"]) / ".claude"
        claude.mkdir()
        (claude / "settings.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "python3 "
                                        + str(tmp_path / "missing-hook.py"),
                                    }
                                ]
                            }
                        ]
                    }
                }
            )
        )
        (Path(environment["HOME"]) / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {"broken": {"command": "nonexistent-mcp-command"}},
                    "projects": {str(tmp_path / "deleted-project"): {}},
                }
            )
        )
        if case == "harness-invalid":
            (claude / "settings.json").write_text("[]")
            needle, blocked = "JSON", True
        elif case == "harness-invalid-nested":
            (claude / "settings.json").write_text(
                '{"hooks":{"PreToolUse":[{"hooks":"invalid"}]}}'
            )
            (Path(environment["HOME"]) / ".claude.json").write_text('{"projects":[]}')
            needle, blocked = "JSON", True
    elif case.startswith("mac-"):
        _unix_command(tmp_path, "uname", "print('Darwin')\n")
        section = "processes" if case in {"mac-service", "mac-listener"} else "os"
        _unix_command(
            tmp_path,
            "launchctl",
            "print('PID\\tStatus\\tLabel\\n-\\t78\\tfixture.failed')\n",
        )
        listener = "*:8888" if case == "mac-listener" else "localhost:8888"
        _unix_command(
            tmp_path, "lsof", f"print('fixture-listener TCP {listener} (LISTEN)')\n"
        )
        _unix_command(tmp_path, "diskutil", "print('SMART Status: Failing')\n")
        _unix_command(
            tmp_path,
            "sntp",
            "import sys\nprint('clock query failed', file=sys.stderr)\nsys.exit(1)\n",
        )
        _unix_command(
            tmp_path,
            "df",
            "print('Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/mock 100 99 1 99% /')\n",
        )
        needle = {"mac-service": "fixture.failed", "mac-listener": "*:8888"}.get(
            case, "Failing"
        )
    elif case.startswith("linux-"):
        section = "os"
        _unix_command(tmp_path, "uname", "print('Linux')\n")
        _unix_command(
            tmp_path,
            "df",
            "print('Filesystem 1024-blocks Used Available Capacity Mounted on\\n/dev/mock 100 99 1 99% /')\n",
        )
        _unix_command(
            tmp_path,
            "timedatectl",
            "import sys\n"
            + (
                "print('clock query failed', file=sys.stderr); sys.exit(1)\n"
                if case == "linux-probe-error"
                else "print('no')\n"
            ),
        )
        needle, blocked = "clock", case == "linux-probe-error"
    result = subprocess.run(
        [
            _find_bash(),
            str(AUDIT_SH),
            "--sections",
            section,
            "--output-dir",
            str(output),
            "--skip-elevated",
        ],
        env=environment,
        capture_output=True,
        text=True,
        timeout=PROCESS_TIMEOUT,
    )
    if case == "output-file":
        assert result.returncode != 0
        assert "Audit complete" not in result.stdout
        return
    assert result.returncode == 0, result.stderr
    report = (output / "report.md").read_text()
    findings = json.loads((output / "findings.json").read_text())
    raw = json.loads((output / "raw" / f"{section}.json").read_text())
    if blocked:
        assert needle.lower() in report.split("## Blocked or skipped")[1].lower(), (
            report
        )
    elif case == "journal-ok":
        assert (
            "journal"
            in report.split("## Checked and clean")[1].split("## Blocked")[0].lower()
        )
    elif case == "harness-broken":
        evidence = json.dumps(findings).lower()
        for required in ("hook", "mcp", "project"):
            assert required in evidence, evidence
    else:
        assert needle.lower() in json.dumps(findings).lower(), findings
    if case.startswith("mac-"):
        assert needle in json.dumps(raw), raw
        if case == "mac-health":
            assert "sntp" in report.split("## Blocked or skipped")[1].lower()


def _unix_worktree_audit_case(tmp_path: Path, case: str) -> None:
    environment = _unix_fixture(tmp_path)
    root = tmp_path / "repositories"
    root.mkdir()
    repository = root / "demo"
    parent = root / "demo-worktrees"
    parent.mkdir()
    target = parent / (
        "line\nbreak" if case == "newline" else "line\nwith\ttab\rand\x01control"
    )
    collateral = parent / (
        "line break" if case == "newline" else "line with taband\x01control"
    )

    def git(*arguments: str) -> None:
        subprocess.run(
            ["git", *arguments],
            env=environment,
            check=True,
            capture_output=True,
            text=True,
            timeout=PROCESS_TIMEOUT,
        )

    git("init", "-b", "main", str(repository))
    git(
        "-C",
        str(repository),
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    git("-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD")
    git("-C", str(repository), "worktree", "add", "-b", "topic", str(target))
    git("-C", str(repository), "worktree", "add", "-b", "collateral", str(collateral))
    git(
        "-C",
        str(collateral),
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "unmerged work",
    )
    if case == "hidden":
        git("-C", str(repository), "config", "status.showUntrackedFiles", "no")
        (target / "keep").write_text("untracked")
    elif case == "locked":
        git("-C", str(repository), "worktree", "lock", str(target))
    output = tmp_path / "audit"
    result = subprocess.run(
        [
            _find_bash(),
            str(AUDIT_SH),
            "--sections",
            "repos",
            "--repo-roots",
            str(root),
            "--output-dir",
            str(output),
        ],
        env=environment,
        capture_output=True,
        text=True,
        timeout=PROCESS_TIMEOUT,
    )
    assert result.returncode == 0, result.stderr
    findings = json.loads((output / "findings.json").read_text())
    matches = [item for item in findings if item["path"] == str(target)]
    assert len(matches) == 1, findings
    report = (output / "report.md").read_text()
    assert "\x01" not in report
    assert json.dumps(str(target))[1:-1] in report
    item = matches[0]
    if case in {"hidden", "locked"}:
        assert item["classification"] == "needs-judgment"
    else:
        assert item["classification"] == "safe-mechanical"
        manifest = tmp_path / "approved.json"
        manifest.write_text(json.dumps([item]))
        result = subprocess.run(
            [_find_bash(), str(CLEANUP_SH), "--manifest", str(manifest), "--execute"],
            env=environment,
            capture_output=True,
            text=True,
            timeout=PROCESS_TIMEOUT,
        )
        assert result.returncode == 0, result.stderr
        assert not target.exists()
    assert collateral.exists()


def _find_pwsh() -> str:
    resolved = shutil.which("pwsh")
    if not resolved:
        pytest.skip(
            "PowerShell 7+ (pwsh) required; Windows PowerShell 5.1 is unsupported"
        )
    result = subprocess.run(
        [
            resolved,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$PSVersionTable.PSVersion.Major",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
    )
    if (
        result.returncode
        or not result.stdout.strip().isdigit()
        or int(result.stdout.strip()) < 7
    ):
        pytest.skip("PowerShell 7+ required for ProcessStartInfo.ArgumentList")
    return resolved


def _find_bash() -> str:
    if sys.platform == "win32":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    resolved = shutil.which("bash")
    if resolved:
        return resolved
    pytest.skip("bash not found on PATH")


def _windows_audit_fixture() -> str:
    # Mock OS and command boundaries, not the audit or its findings.
    return r"""
$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path.Replace('\', '/')
$homeDir = "$root/fixture-home"
$localData = "$root/fixture-local"
$env:ProgramFiles = "$root/fixture-programs"
$files = @{}
$directories = @{}
$sizes = @{}
$cachePaths = @{ pip = "$localData/pip/Cache"; uv = "$localData/uv/cache"; npm = "$localData/npm-cache"; pnpm = "$localData/pnpm/store/v10"; dotnet = "$homeDir/.nuget/packages" }
$cacheQueryResults = @{}
$commandResult = [pscustomobject]@{ exit_code = 0; stdout = '{}'; stderr = ''; error = $null; timed_out = $false }
function Normalize-Path($value) { $value.Replace('\', '/') }
function Test-Path { param($LiteralPath) $key = Normalize-Path $LiteralPath; $files.ContainsKey($key) -or $directories.ContainsKey($key) }
function Get-Content { param($LiteralPath, [switch]$Raw, $Encoding, $ErrorAction) $files[(Normalize-Path $LiteralPath)] }
function Get-ChildItem { param($LiteralPath, [switch]$Force, [switch]$Directory, [switch]$File, [switch]$Recurse, $Depth, $Filter, $ErrorAction) $directories[(Normalize-Path $LiteralPath)] }
function Measure-TreeFast {
    param($LiteralPath, $TimeoutSeconds)
    $key = Normalize-Path $LiteralPath
    [pscustomobject]@{ exists = $sizes.ContainsKey($key); bytes = [int64]$sizes[$key]; file_count = 1; newest_mtime = $null; truncated = $false; error = $null }
}
function Invoke-CommandWithTimeout {
    param($FilePath, $ArgumentList, $TimeoutSeconds)
    if ($cachePaths.ContainsKey($FilePath) -and ($ArgumentList -join ' ') -in @('cache dir', 'config get cache', 'store path', 'nuget locals global-packages --list')) {
        if ($cacheQueryResults.ContainsKey($FilePath)) { return $cacheQueryResults[$FilePath] }
        $output = if ($FilePath -eq 'dotnet') { "global-packages: $($cachePaths[$FilePath])" } else { $cachePaths[$FilePath] }
        return [pscustomobject]@{ exit_code = 0; stdout = $output; stderr = ''; error = $null; timed_out = $false }
    }
    $commandResult
}
function Get-Process { param($ErrorAction) @() }
function Get-CimInstance { param($ClassName, $ErrorAction) @() }
function Get-ScheduledTask { param($ErrorAction) @() }
function Get-NetTCPConnection { param($State, $ErrorAction) @() }
function Get-WinEvent { param($FilterHashtable, $MaxEvents, $ErrorAction) @() }
function Get-Date { [datetime]'2026-01-01T00:00:00Z' }
function Get-PhysicalDisk { param($ErrorAction) @() }
function Get-Volume { param($ErrorAction) @() }
function Get-PnpDevice { param($ErrorAction) @() }
function Get-MpComputerStatus { param($ErrorAction) [pscustomobject]@{ AMServiceEnabled = $true; RealTimeProtectionEnabled = $true } }
function Get-ItemProperty { param($LiteralPath, $Name, $ErrorAction) [pscustomobject]@{ LongPathsEnabled = 1; PendingFileRenameOperations = $null } }
function Get-Service { param($Name, $ErrorAction) $null }
function Get-Command { param($Name, $ErrorAction) $null }
function git { param([Parameter(ValueFromRemainingArguments)]$arguments) '' }
"""


@pytest.mark.parametrize(
    ("section", "setup", "assertion"),
    [
        pytest.param(
            "disk",
            '$sizes["$localData/Yarn/Cache"] = 300MB',
            "$result.findings.path -contains (Join-Path $localData 'Yarn/Cache')",
            id="F1-3-yarn-cache-not-root",
        ),
        *[
            pytest.param(
                "disk",
                f"""$cachePaths['{tool}'] = "$root/override/{relative}"; $sizes["$root/override/{relative}"] = 3GB""",
                f"""@($result.findings | Where-Object kind -eq '{kind}')[0].path -eq [IO.Path]::GetFullPath("$root/override/{relative}")""",
                id=f"F1-8-{tool}-configured-effective-cache",
            )
            for tool, relative, kind in (
                ("pip", "pip-cache", "cache_pip"),
                ("uv", "uv/cache", "cache_uv"),
                ("npm", "npm-cache", "cache_npm"),
                ("pnpm", "pnpm/store/v10", "cache_pnpm"),
                ("dotnet", "nuget/packages", "cache_nuget"),
            )
        ],
        *[
            pytest.param(
                "disk",
                f"""$sizes[$cachePaths['uv']] = 3GB; $cacheQueryResults['uv'] = [pscustomobject]@{{ exit_code = {status}; stdout = '{output}'; stderr = ''; error = {error}; timed_out = {timed_out} }}""",
                "@($result.findings | Where-Object kind -eq 'cache_uv').Count -eq 0 -and @($result.blocked | Where-Object { $_ -like '*cache_uv*' }).Count -gt 0",
                id=f"F1-8-{name}",
            )
            for name, status, output, error, timed_out in (
                ("cache-query-failed", 1, "", "$null", "$false"),
                ("cache-query-timeout", 0, "/absolute/cache", "$null", "$true"),
                (
                    "cache-query-error",
                    0,
                    "/absolute/cache",
                    "'fixture error'",
                    "$false",
                ),
                ("cache-query-relative", 0, "relative/cache", "$null", "$false"),
                ("cache-query-empty", 0, "", "$null", "$false"),
                (
                    "cache-query-multiline",
                    0,
                    "warning\n/absolute/cache",
                    "$null",
                    "$false",
                ),
            )
        ],
        pytest.param(
            "disk",
            "$sizes[$cachePaths['dotnet']] = 3GB",
            "@($result.findings | Where-Object kind -eq 'cache_nuget')[0].action_on_approval -like '*global-packages --clear*' -and @($result.findings | Where-Object kind -eq 'cache_nuget')[0].action_on_approval -notlike '*locals all*'",
            id="F1-8-nuget-global-packages-action-only",
        ),
        pytest.param(
            "disk",
            """$sizes[$cachePaths['dotnet']] = 3GB; $cacheQueryResults['dotnet'] = [pscustomobject]@{ exit_code = 0; stdout = "$root/unrecognized-nuget-path"; error = $null; timed_out = $false; stderr = '' }""",
            "@($result.findings | Where-Object kind -eq 'cache_nuget').Count -eq 0 -and @($result.blocked | Where-Object { $_ -like '*cache_nuget*' }).Count -gt 0",
            id="F1-8-nuget-unrecognized-location-blocked",
        ),
        pytest.param(
            "disk",
            "$sizes[$cachePaths['pnpm']] = 3GB",
            """@($result.findings | Where-Object kind -eq 'cache_pnpm')[0].action_on_approval.Contains([IO.Path]::GetFullPath("$localData/pnpm/store")) -and -not @($result.findings | Where-Object kind -eq 'cache_pnpm')[0].action_on_approval.Contains('v10')""",
            id="F1-8-pnpm-versioned-store-action-bound-to-parent",
        ),
        pytest.param(
            "disk",
            '$sizes["$localData/Yarn/Cache"] = 3GB',
            "@($result.findings | Where-Object kind -eq 'cache_yarn')[0].action_on_approval -like 'Remove-Item -LiteralPath*' -and @($result.findings | Where-Object kind -eq 'cache_yarn')[0].action_on_approval -notlike '*yarn cache clean*'",
            id="F1-3-yarn-action-bound-to-directory",
        ),
        pytest.param(
            "disk",
            """$directories["$localData/Google/Chrome/User Data"] = @([pscustomobject]@{ Name = 'Profile WIP'; FullName = "$localData/Google/Chrome/User Data/Profile WIP" }); $directories["$localData/Google/Chrome/User Data/Profile WIP/Cache"] = @(); $sizes["$localData/Google/Chrome/User Data/Profile WIP/Cache"] = 3GB""",
            "@($result.findings | Where-Object kind -eq 'cache_browser_chrome').Count -eq 0",
            id="F1-1-browser-nonnumeric-profile-excluded",
        ),
        pytest.param(
            "disk",
            r"""function Measure-TreeFast { param($LiteralPath, $TimeoutSeconds) [pscustomobject]@{ exists = $true; bytes = [int64]3GB; file_count = 1; newest_mtime = $null; truncated = $false; error = $null } }""",
            "@($result.findings | Where-Object classification -eq 'safe-mechanical').Count -gt 0 -and @($result.findings | Where-Object { $_.classification -eq 'safe-mechanical' -and $_.kind -notin @('cache_npm', 'cache_pnpm', 'cache_uv', 'cache_pip', 'cache_nuget', 'cache_yarn', 'temp_pytest_dirs', 'cache_browser_chrome', 'cache_browser_edge') }).Count -eq 0",
            id="F1-1-all-safe-disk-kinds-supported-by-cleanup",
        ),
        *[
            pytest.param(
                "disk",
                f'''$sizes["{path}"] = 3GB''',
                f"@($result.findings | Where-Object kind -eq '{kind}')[0].classification -eq 'needs-judgment' -and @($result.findings | Where-Object kind -eq '{kind}')[0].recommendation -eq 'needs_human_judgment'",
                id=f"F1-4-{kind}-requires-judgment",
            )
            for path, kind in (
                ("$localData/Sublime Text/Index", "cache_sublime_index"),
                ("$localData/pnpm-cache", "cache_pnpm_http"),
                ("$localData/NuGet", "cache_nuget_http"),
                ("$localData/go-build", "cache_go_build"),
                ("$localData/NVIDIA/DXCache", "cache_nvidia_dxcache"),
                ("$localData/NVIDIA/GLCache", "cache_nvidia_glcache"),
                ("$localData/D3DSCache", "cache_d3dscache"),
                ("$homeDir/.cache/puppeteer", "cache_puppeteer"),
            )
        ],
        pytest.param(
            "disk",
            r"""$directories["$localData/Temp"] = @([pscustomobject]@{ Name = 'pytest-of-owner'; FullName = "$localData/Temp/pytest-of-owner"; PSIsContainer = $true }); $sizes["$localData/Temp/pytest-of-owner"] = 60MB""",
            "@($result.findings | Where-Object kind -eq 'temp_pytest_dirs')[0].path -eq \"$localData/Temp/pytest-of-owner\"",
            id="F1-2-pytest-child-not-temp",
        ),
        pytest.param(
            "disk",
            r"""$directories["$localData/Temp"] = @([pscustomobject]@{ Name = 'opencode'; FullName = "$localData/Temp/opencode"; PSIsContainer = $true }); $sizes["$localData/Temp/opencode"] = 200MB""",
            "@($result.findings | Where-Object kind -eq 'temp_opencode_diag')[0].classification -eq 'needs-judgment'",
            id="F1-4-scratch-is-not-disposable",
        ),
        *[
            pytest.param(
                "disk",
                f"""$directories["$localData/{vendor}/User Data"] = @([pscustomobject]@{{ Name = '{profile}'; FullName = "$localData/{vendor}/User Data/{profile}" }}); $directories["$localData/{vendor}/User Data/{profile}/Cache"] = @(); $sizes["$localData/{vendor}/User Data/{profile}/Cache"] = 300MB""",
                f"""@($result.findings | Where-Object kind -eq '{kind}')[0].path -eq (Join-Path "$localData/{vendor}/User Data/{profile}" 'Cache')""",
                id=f"F1-1-{kind}-{profile}-exact-directory",
            )
            for vendor, kind in (
                ("Google/Chrome", "cache_browser_chrome"),
                ("Microsoft/Edge", "cache_browser_edge"),
            )
            for profile in ("Default", "Profile 2")
        ],
        *[
            pytest.param(
                "disk",
                setup,
                "($result.clean -notcontains 'WinSxS component store analyze clean') -and @($result.blocked | Where-Object { $_ -like '*DISM*' }).Count -gt 0",
                id=f"F1-35-{name}",
            )
            for name, setup in (
                ("dism-failed", "$commandResult.exit_code = 5"),
                ("dism-unrecognized", "$commandResult.stdout = 'unrecognized output'"),
                ("dism-timeout", "$commandResult.timed_out = $true"),
                (
                    "dism-failed-with-clean-text",
                    "$commandResult.exit_code = 5; $commandResult.stdout = 'Component Store Cleanup Recommended : No'",
                ),
            )
        ],
        pytest.param(
            "disk",
            "$commandResult.stdout = 'Component Store Cleanup Recommended : No'",
            "$result.clean -contains 'WinSxS component store analyze clean'",
            id="F1-35-dism-recognized-clean",
        ),
        pytest.param(
            "disk",
            "$commandResult.stdout = 'Component Store Cleanup Recommended : Yes'",
            "@($result.findings | Where-Object kind -eq 'dism_component_store').Count -eq 1",
            id="F1-35-dism-recognized-cleanup",
        ),
        *[
            pytest.param(
                "harness",
                setup,
                f"@($result.clean | Where-Object {{ $_ -like '{clean_pattern}' }}).Count -eq 0 -and $result.blocked.Count -gt 0",
                id=f"F1-34-{name}",
            )
            for name, setup, clean_pattern in (
                (
                    "hooks-invalid",
                    "$files[\"$homeDir/.claude/settings.json\"] = '{invalid'",
                    "*hooks*",
                ),
                (
                    "mcp-invalid",
                    "$files[\"$homeDir/.claude.json\"] = '{invalid'",
                    "*MCP*",
                ),
                ("npm-error-exit", "$commandResult.exit_code = 2", "Global npm*"),
                (
                    "npm-error-json",
                    '$commandResult.stdout = \'{"error":{"code":"EACCES"}}\'',
                    "Global npm*",
                ),
                (
                    "npm-invalid-json",
                    "$commandResult.stdout = '{invalid'",
                    "Global npm*",
                ),
                ("npm-empty-output", "$commandResult.stdout = ''", "Global npm*"),
            )
        ],
        pytest.param(
            "harness",
            '$commandResult.exit_code = 1; $commandResult.stdout = \'{"tool":{"current":"1","wanted":"2","latest":"2"}}\'',
            "@($result.findings | Where-Object kind -eq 'npm_global_outdated').Count -eq 1",
            id="F1-34-npm-outdated-exit-one",
        ),
        pytest.param(
            "harness",
            "",
            "$result.clean -contains 'Global npm packages are up to date'",
            id="F1-34-npm-verified-clean",
        ),
        *[
            pytest.param(
                "harness",
                f"""$directories["$homeDir/.claude/plugins/cache"] = @([pscustomobject]@{{ Name = 'temp_git_one'; FullName = "$homeDir/.claude/plugins/cache/temp_git_one" }}, [pscustomobject]@{{ Name = 'temp_git_two'; FullName = "$homeDir/.claude/plugins/cache/temp_git_two" }}); $sizes["$homeDir/.claude/plugins/cache/temp_git_one"] = 10; $sizes["$homeDir/.claude/plugins/cache/temp_git_two"] = 20; $files["$homeDir/.claude/plugins/installed_plugins.json"] = {registry}""",
                assertion,
                id=f"F1-32-{name}",
            )
            for name, registry, assertion in (
                (
                    "plugin-referenced-excluded",
                    """(@{ version = 2; plugins = @{ 'example@market' = @(@{ installPath = "$homeDir/.claude/plugins/cache/temp_git_one/version" }) } } | ConvertTo-Json -Depth 10 -Compress)""",
                    "@($result.findings | Where-Object kind -eq 'plugin_cache_stale').Count -eq 1 -and @($result.findings | Where-Object kind -eq 'plugin_cache_stale')[0].path -like '*temp_git_two'",
                ),
                (
                    "plugin-unverified-judgment",
                    "'{invalid'",
                    "@($result.findings | Where-Object kind -eq 'plugin_cache_stale').Count -eq 2 -and @($result.findings | Where-Object { $_.kind -eq 'plugin_cache_stale' -and $_.classification -ne 'needs-judgment' }).Count -eq 0 -and $result.blocked.Count -gt 0",
                ),
                (
                    "plugin-bytes-per-path",
                    '\'{"version":2,"plugins":{}}\'',
                    "@($result.findings | Where-Object kind -eq 'plugin_cache_stale').Count -eq 2 -and @($result.findings | Where-Object { $_.kind -eq 'plugin_cache_stale' -and $_.path -like '*temp_git_one' })[0].reclaim_bytes -eq 10 -and @($result.findings | Where-Object { $_.kind -eq 'plugin_cache_stale' -and $_.path -like '*temp_git_two' })[0].reclaim_bytes -eq 20 -and @($result.findings | Where-Object { $_.kind -eq 'plugin_cache_stale' -and $_.classification -ne 'needs-judgment' }).Count -eq 0",
                ),
            )
        ],
        *[
            pytest.param(
                "os",
                f'''$commandResult.stdout = "{output}"''',
                "$result.raw.w32tm_synced -eq $false",
                id=f"F1-33-{name}",
            )
            for name, output in (
                ("clock-no-source", "Leap Indicator: 0(no warning)`nStratum: 3"),
                (
                    "clock-unknown",
                    "Source: Unknown`nLeap Indicator: 0(no warning)`nStratum: 3",
                ),
                (
                    "clock-local",
                    "Source: Local CMOS Clock`nLeap Indicator: 0(no warning)`nStratum: 3",
                ),
            )
        ],
        pytest.param(
            "os",
            "function Get-PnpDevice { param($ErrorAction) throw 'fixture denied' }",
            "$result.clean -notcontains 'All active PnP devices report Status OK' -and @($result.blocked | Where-Object { $_ -like '*PnP*' }).Count -gt 0",
            id="F1-36-pnp-query-failed",
        ),
        *[
            pytest.param(
                "os",
                f'''$commandResult.stdout = "{output}"''',
                "$result.raw.w32tm_synced -eq $false -and @($result.clean | Where-Object { $_ -like 'Windows Time synced*' }).Count -eq 0",
                id=f"F1-33-{name}",
            )
            for name, output in (
                (
                    "clock-named-source-leap-three",
                    "Source: time.example.invalid`nLeap Indicator: 3(not synchronized)`nStratum: 3 (secondary reference)",
                ),
                (
                    "clock-stratum-zero",
                    "Source: time.example.invalid`nLeap Indicator: 0(no warning)`nStratum: 0 (unspecified)",
                ),
                (
                    "clock-stratum-sixteen",
                    "Source: time.example.invalid`nLeap Indicator: 0(no warning)`nStratum: 16 (unsynchronized)",
                ),
            )
        ],
        *[
            pytest.param(
                "os",
                f'''$commandResult.stdout = "{output}"''',
                "$result.raw.w32tm_synced -eq $false -and @($result.blocked | Where-Object { $_ -like '*Windows Time*' }).Count -gt 0",
                id=f"F1-33-{name}",
            )
            for name, output in (
                (
                    "clock-missing-leap-blocked",
                    "Source: time.example.invalid`nStratum: 3 (secondary reference)",
                ),
                (
                    "clock-missing-stratum-blocked",
                    "Source: time.example.invalid`nLeap Indicator: 0(no warning)",
                ),
            )
        ],
        pytest.param(
            "os",
            '$commandResult.stdout = "Source: time.example.invalid`nLeap Indicator: 0(no warning)`nStratum: 3 (secondary reference)"',
            "$result.raw.w32tm_synced -eq $true -and $result.clean -contains 'All active PnP devices report Status OK'",
            id="F1-33-clock-recognized-source",
        ),
        *[
            pytest.param(
                "processes",
                setup,
                f"$result.clean -notcontains '{clean}' -and $result.blocked.Count -gt 0",
                id=f"review-false-clean-followup-{name}",
            )
            for name, setup, clean in (
                (
                    "process-query-failed",
                    "function Get-CimInstance { param($ClassName, $ErrorAction) throw 'fixture denied' }",
                    "No orphaned test/analyzer/MCP worker processes detected",
                ),
                (
                    "task-query-failed",
                    "function Get-ScheduledTask { param($ErrorAction) throw 'fixture denied' }",
                    "All enabled non-Microsoft scheduled task binaries exist on disk",
                ),
            )
        ],
        pytest.param(
            "processes",
            "",
            "@($result.findings | Where-Object kind -eq 'wslconfig_missing')[0].action_on_approval -match '(?s)\\[wsl2\\].*memory.*\\[experimental\\].*autoMemoryReclaim=gradual'",
            id="F1-37-wsl-reclaim-experimental",
        ),
    ],
)
def test_windows_audit_env_and_harness(
    tmp_path: Path, section: str, setup: str, assertion: str
) -> None:
    pwsh = _find_pwsh()
    common = SCRIPTS_DIR / "common"
    script = tmp_path / "audit-fixture.ps1"
    environment = {
        **os.environ,
        "HOME": str(tmp_path / "fixture-home"),
        "USERPROFILE": str(tmp_path / "fixture-home"),
        "LOCALAPPDATA": str(tmp_path / "fixture-local"),
        "APPDATA": str(tmp_path / "fixture-roaming"),
        "XDG_CONFIG_HOME": str(tmp_path / "fixture-config"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "fixture-home" / ".claude"),
        "CODEX_HOME": str(tmp_path / "fixture-home" / ".codex"),
    }
    script.write_text(
        f". '{common / 'windows-helpers.ps1'}'\n. '{common / f'windows-{section}.ps1'}'\n"
        + _windows_audit_fixture()
        + setup
        + "\n$result = "
        + {
            "disk": "Invoke-DiskAudit -HomeDir $homeDir -LocalAppData $localData -IsElevated $true",
            "harness": "Invoke-HarnessAudit -HomeDir $homeDir",
            "os": "Invoke-OsAudit",
            "processes": "Invoke-ProcessesAudit -HomeDir $homeDir",
        }[section]
        + f"\nif (-not ({assertion})) {{ throw ('Regression: ' + ($result | ConvertTo-Json -Depth 20 -Compress)) }}\n$result | ConvertTo-Json -Depth 20 -Compress\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [pwsh, "-NoProfile", "-File", str(script)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
    )
    assert completed.returncode == 0, f"{completed.stderr}\n{completed.stdout}"
    result = json.loads(completed.stdout)
    for finding in result["findings"]:
        missing = REQUIRED_FINDING_KEYS - set(finding.keys())
        assert not missing, f"Finding missing required keys {missing}: {finding}"
        assert finding["section"] == section
        assert finding["os"] == "windows"
        assert finding["classification"] in {
            "safe-mechanical",
            "needs-judgment",
            "needs-elevation",
        }


def _windows_cleanup_fixture(tmp_path: Path) -> Path:
    scripts = tmp_path / "scripts"
    common = scripts / "common"
    common.mkdir(parents=True)
    shutil.copy2(CLEANUP_PS1, scripts / "cleanup.ps1")
    for name in ("windows-helpers.ps1", "windows-repos.ps1"):
        shutil.copy2(SCRIPTS_DIR / "common" / name, common / name)
    with (common / "windows-helpers.ps1").open("a", encoding="utf-8") as stream:
        stream.write(
            "\nfunction Get-CimInstance { param($ClassName, $ErrorAction) return @() }\n"
        )
    return scripts / "cleanup.ps1"


def _windows_cleanup_repo_fixture(
    tmp_path: Path, pwsh: str, state: str
) -> tuple[Path, dict]:
    roots = tmp_path / "configured-roots"
    repository = roots / "fixture"
    repository.mkdir(parents=True)
    target = roots / "fixture-worktrees" / "reviewed"
    commands = [
        ["init", "-b", "main", str(repository)],
        [
            "-C",
            str(repository),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "Fixture",
        ],
        ["-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD"],
        ["-C", str(repository), "worktree", "add", "-b", "reviewed", str(target)],
    ]
    if state == "worktree-initialized-submodule":
        source = tmp_path / "module-source"
        commands[1:1] = [
            ["init", "-b", "main", str(source)],
            [
                "-C",
                str(source),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "--allow-empty",
                "-m",
                "Module",
            ],
        ]
        commands[-1:-1] = [
            [
                "-C",
                str(repository),
                "-c",
                "protocol.file.allow=always",
                "submodule",
                "add",
                str(source),
                "module",
            ],
            [
                "-C",
                str(repository),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-am",
                "Add module",
            ],
            ["-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD"],
        ]
        commands.append(
            [
                "-C",
                str(target),
                "-c",
                "protocol.file.allow=always",
                "submodule",
                "update",
                "--init",
            ]
        )
    for arguments in commands:
        completed = subprocess.run(
            ["git", *arguments], capture_output=True, text=True, check=False
        )
        assert completed.returncode == 0, completed.stderr
    driver = tmp_path / "repo-audit.ps1"
    driver.write_text(
        "param($Scripts, $Roots, $HomeRoot, $Out)\n"
        ". (Join-Path $Scripts 'common/windows-helpers.ps1')\n"
        ". (Join-Path $Scripts 'common/windows-repos.ps1')\n"
        "$script:requests = 0\n"
        "$script:unsafeRedirect = $false\n"
        "function Invoke-RestMethod { param($Uri, $Headers, $Method, $MaximumRedirection, $TimeoutSec, $ErrorAction)\n"
        "  $script:requests++; $script:unsafeRedirect = $MaximumRedirection -ne 0; return @()\n"
        "}\n"
        "$repo = Join-Path $Roots 'fixture'\n"
        "& git -C $repo remote add origin 'https://untrusted.invalid/owner/repository.git'\n"
        "$null = Test-SquashMergedTip -RepoPath $repo -TipSha HEAD -ForgeToken 'fixture-secret' -TrustedForgeOrigin 'https://trusted.invalid'\n"
        "if ($script:requests -ne 0) { throw 'Token sent to untrusted origin' }\n"
        "& git -C $repo remote set-url origin 'http://trusted.invalid/owner/repository.git'\n"
        "$null = Test-SquashMergedTip -RepoPath $repo -TipSha HEAD -ForgeToken 'fixture-secret' -TrustedForgeOrigin 'http://trusted.invalid'\n"
        "if ($script:requests -ne 0) { throw 'Token sent over HTTP' }\n"
        "& git -C $repo remote set-url origin 'https://trusted.invalid/owner/repository.git'\n"
        "$null = Test-SquashMergedTip -RepoPath $repo -TipSha HEAD -ForgeToken 'fixture-secret'\n"
        "if ($script:requests -ne 0) { throw 'Token sent without explicit trust' }\n"
        "$null = Test-SquashMergedTip -RepoPath $repo -TipSha HEAD -ForgeToken 'fixture-secret' -TrustedForgeOrigin 'https://trusted.invalid'\n"
        "if ($script:requests -ne 1 -or $script:unsafeRedirect) { throw 'Trusted request policy was not enforced' }\n"
        "$result = Invoke-ReposAudit -HomeDir $HomeRoot -LocalAppData $HomeRoot -RepoRoots @($Roots)\n"
        "ConvertTo-Json -InputObject @($result.findings) -Depth 10 | Set-Content -LiteralPath $Out\n",
        encoding="utf-8",
    )
    findings_path = tmp_path / "repo-findings.json"
    result = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(driver),
            str(tmp_path / "scripts"),
            str(roots),
            str(tmp_path),
            str(findings_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    findings = json.loads(findings_path.read_text(encoding="utf-8-sig"))
    finding = next(item for item in findings if item["kind"] == "worktree_merged_clean")
    assert Path(finding["path"]) == target
    assert (
        finding["audited_head"] and finding["audited_branch"] == "refs/heads/reviewed"
    )
    assert finding["merge_head"] and finding["merge_ref"] == "refs/remotes/origin/main"
    if state == "worktree-dirty":
        subprocess.run(
            ["git", "-C", str(target), "config", "status.showUntrackedFiles", "no"],
            check=True,
        )
        (target / "untracked.txt").write_text("WIP", encoding="utf-8")
    elif state == "worktree-locked":
        subprocess.run(
            ["git", "-C", str(repository), "worktree", "lock", str(target)], check=True
        )
    elif state == "worktree-stale-head":
        finding["audited_head"] = "0" * 40
    elif state == "worktree-stale-branch":
        finding["audited_branch"] = "different-branch"
    elif state == "worktree-squash":
        finding["merge_head"] = ""
    elif state == "worktree-merge-ref-changed":
        subprocess.run(
            [
                "git",
                "-C",
                str(repository),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "--allow-empty",
                "-m",
                "Later merge",
            ],
            check=True,
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(repository),
                "update-ref",
                "refs/remotes/origin/main",
                "HEAD",
            ],
            check=True,
        )
    elif state == "worktree-no-longer-merged":
        subprocess.run(
            [
                "git",
                "-C",
                str(repository),
                "update-ref",
                "-d",
                "refs/remotes/origin/main",
            ],
            check=True,
        )
    return target, finding


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell cleanup test")
@pytest.mark.parametrize(
    ("kind", "relative_target", "removable"),
    [
        pytest.param("cache_yarn", "Yarn/Cache", True, id="F1-3-cache-only"),
        pytest.param(
            "cache_browser_chrome",
            "Google/Chrome/User Data/Default/Cache",
            True,
            id="F1-1-chrome-cache",
        ),
        pytest.param(
            "cache_browser_edge",
            "Microsoft/Edge/User Data/Profile 1/Code Cache",
            True,
            id="F1-1-edge-cache",
        ),
        pytest.param(
            "temp_pytest_dirs", "Temp/pytest-of-fixture", True, id="F1-2-pytest-child"
        ),
        pytest.param("temp_pytest_dirs", "Temp", False, id="F1-2-temp-parent-refused"),
        pytest.param("cache_yarn", "Yarn", False, id="F1-3-yarn-parent-refused"),
        pytest.param(
            "cache_browser_chrome",
            "Google/Chrome/User Data",
            False,
            id="F1-1-profile-root-refused",
        ),
        pytest.param("temp_scratch_file", "scratch", False, id="F1-4-scratch-refused"),
        pytest.param("plugin_cache", "plugins", False, id="F1-32-plugin-refused"),
        pytest.param("cache_pip", "pip", True, id="F1-8-pip-bound"),
        pytest.param("cache_uv", "uv", True, id="F1-8-uv-bound"),
        pytest.param("cache_npm", "npm", True, id="F1-8-npm-bound"),
        pytest.param("cache_pnpm", "pnpm", False, id="F1-8-pnpm-parent-refused"),
        pytest.param(
            "cache_pnpm", "pnpm-versioned/v10", True, id="F1-8-pnpm-versioned"
        ),
        pytest.param(
            "cache_pnpm",
            "pnpm-unversioned-mismatch",
            False,
            id="F1-8-pnpm-unversioned-mismatch",
        ),
        pytest.param(
            "cache_pip", "pip-query-mismatch", False, id="F1-8-pip-query-mismatch"
        ),
        pytest.param(
            "cache_pip",
            "pip-drive-relative",
            False,
            id="review-path-validation-drive-relative",
        ),
        pytest.param(
            "cache_pip",
            "pip-root-relative",
            False,
            id="review-path-validation-root-relative",
        ),
        pytest.param(
            "cache_uv", "uv-query-mismatch", False, id="F1-8-uv-query-mismatch"
        ),
        pytest.param(
            "cache_npm", "npm-query-mismatch", False, id="F1-8-npm-query-mismatch"
        ),
        pytest.param(
            "cache_pnpm",
            "pnpm-query-mismatch/v10",
            False,
            id="F1-8-pnpm-query-mismatch",
        ),
        pytest.param(
            "cache_nuget", "nuget-query-mismatch", False, id="F1-8-nuget-query-mismatch"
        ),
        pytest.param("cache_nuget", "nuget", True, id="F1-8-nuget-bound"),
        pytest.param("cache_pip", "pip-failed", False, id="F1-20-command-failed"),
        pytest.param("cache_pip", "pip-helper-error", False, id="F1-20-helper-error"),
        pytest.param("cache_npm", "npm-cmd", True, id="F1-18-cmd-shim"),
        pytest.param(
            "cache_pip", "pip-inspection-error", False, id="F1-16-inspection-error"
        ),
        pytest.param("cache_pip", "pip-python-running", False, id="F1-16-pip-python"),
        pytest.param(
            "cache_pip", "pip-unreadable-running", False, id="F1-16-unreadable-process"
        ),
        pytest.param("cache_pip", "pip3-native-running", False, id="F1-16-pip3-native"),
        pytest.param(
            "cache_pip",
            "pip3.13-native-running",
            False,
            id="F1-16-pip-versioned-native",
        ),
        pytest.param(
            "cache_pip", "pip3-python-path-running", False, id="F1-16-pip3-python-path"
        ),
        pytest.param(
            "cache_pip",
            "pip3.13-python-path-running",
            False,
            id="F1-16-pip-versioned-python-path",
        ),
        pytest.param("cache_npm", "npx-native-running", False, id="F1-16-npx-native"),
        pytest.param("cache_npm", "npx-node-running", False, id="F1-16-npx-node"),
        pytest.param(
            "cache_pnpm", "pnpx-native-running", False, id="F1-16-pnpx-native"
        ),
        pytest.param("cache_pnpm", "pnpx-node-running", False, id="F1-16-pnpx-node"),
        pytest.param("cache_uv", "uvx-native-running", False, id="F1-16-uvx-native"),
        pytest.param(
            "cache_uv", "uvx-python-path-running", False, id="F1-16-uvx-python-path"
        ),
        pytest.param("cache_npm", "npm-node-running", False, id="F1-16-npm-node"),
        pytest.param("cache_pnpm", "pnpm-node-running", False, id="F1-16-pnpm-node"),
        pytest.param(
            "temp_pytest_dirs",
            "Temp/pytest-of-running",
            False,
            id="F1-16-pytest-python",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-clean",
            True,
            id="F1-12-worktree-evidence",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-initialized-submodule",
            True,
            id="F1-10-worktree-submodule",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-dirty",
            False,
            id="F1-10-hidden-untracked",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-locked",
            False,
            id="F1-14-locked-worktree",
        ),
        pytest.param(
            "worktree_merged_clean", "worktree-stale-head", False, id="F1-12-stale-head"
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-stale-branch",
            False,
            id="F1-12-stale-branch",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-squash",
            False,
            id="F1-12-squash-evidence",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-no-longer-merged",
            False,
            id="F1-12-no-longer-merged",
        ),
        pytest.param(
            "worktree_merged_clean",
            "worktree-merge-ref-changed",
            False,
            id="F1-12-merge-ref-changed",
        ),
    ],
)
def test_windows_cleanup_dry_run_execute_and_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    relative_target: str,
    removable: bool,
) -> None:
    pwsh = _find_pwsh()
    cleanup_script = _windows_cleanup_fixture(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "isolated-gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "0")
    worktree_finding = {}
    if kind == "worktree_merged_clean":
        target_file, worktree_finding = _windows_cleanup_repo_fixture(
            tmp_path, pwsh, relative_target
        )
    else:
        target_file = tmp_path / relative_target
        target_file.mkdir(parents=True)
        (target_file / "sentinel").write_text("scratch data", encoding="utf-8")
        if kind == "cache_pnpm" and target_file.name != "v10":
            versioned_store = target_file / "v10"
            versioned_store.mkdir()
            (versioned_store / "sentinel").write_text(
                "versioned store", encoding="utf-8"
            )
    pnpm_configured = target_file.parent if target_file.name == "v10" else target_file
    package_arguments = {
        "cache_pip": ["--cache-dir", str(target_file), "cache", "purge"],
        "cache_uv": ["--cache-dir", str(target_file), "cache", "prune"],
        "cache_npm": ["--cache", str(target_file), "cache", "clean", "--force"],
        "cache_pnpm": ["--store-dir", str(pnpm_configured), "store", "prune"],
        "cache_nuget": ["nuget", "locals", "global-packages", "--clear"],
    }
    query_arguments = {
        "cache_pip": ["--cache-dir", str(target_file), "cache", "dir"],
        "cache_uv": ["--cache-dir", str(target_file), "cache", "dir"],
        "cache_npm": ["--cache", str(target_file), "config", "get", "cache"],
        "cache_pnpm": ["--store-dir", str(pnpm_configured), "store", "path"],
        "cache_nuget": ["nuget", "locals", "global-packages", "--list"],
    }
    helper = cleanup_script.parent / "common" / "windows-helpers.ps1"
    if "inspection-error" in relative_target:
        with helper.open("a", encoding="utf-8") as stream:
            stream.write(
                "\nfunction Get-CimInstance { throw 'inspection denied fixture' }\n"
            )
    if relative_target.endswith("running"):
        tool = "pytest" if kind == "temp_pytest_dirs" else kind.removeprefix("cache_")
        if relative_target.startswith(("pip3", "npx", "pnpx", "uvx")):
            tool = relative_target.split("-", 1)[0]
        runtime = "python" if tool in {"pip", "pytest"} else "node"
        command_line = (
            f"python -m {tool}" if runtime == "python" else f"node {tool}-cli.js"
        )
        if "native-running" in relative_target:
            runtime = tool
            command_line = tool + ".exe install"
        elif "python-path-running" in relative_target:
            runtime = "python"
            command_line = f'python "C:\\fixture\\Scripts\\{tool}.exe" install'
        if "unreadable" in relative_target:
            command_line = ""
        with helper.open("a", encoding="utf-8") as stream:
            stream.write(
                "\nfunction Get-CimInstance { [pscustomobject]@{ "
                f"Name = '{runtime}.exe'; CommandLine = '{command_line}'"
                " } }\n"
            )
    command_log = tmp_path / "command.json"
    other_cache = tmp_path / "unapproved-cache"
    other_cache.mkdir()
    (other_cache / "sentinel").write_text("unapproved", encoding="utf-8")
    if kind in package_arguments:
        shim = tmp_path / "package shim.ps1"
        shim.write_text(
            "$isQuery = @($args) -contains 'dir' -or @($args) -contains 'get' -or @($args) -contains 'path' -or @($args) -contains '--list'\n"
            "if ($isQuery) {\n"
            "  @{ arguments = @($args); packages = $env:NUGET_PACKAGES } | ConvertTo-Json -Compress | Set-Content -LiteralPath $env:WINDOWS_CLEANUP_QUERY_LOG\n"
            "  $resolved = if ($args -contains '--store-dir') { Join-Path $args[1] 'v10' } elseif ($args -contains '--list') { $env:NUGET_PACKAGES } else { $args[1] }\n"
            "  if ($env:WINDOWS_CLEANUP_MISMATCH -eq '1') { $resolved = $env:WINDOWS_CLEANUP_OTHER_CACHE }\n"
            "  if ($args -contains '--list') { Write-Output ('global-packages: ' + $resolved) } else { Write-Output $resolved }\n"
            "  exit 0\n"
            "}\n"
            "@{ arguments = @($args); packages = $env:NUGET_PACKAGES } | "
            "ConvertTo-Json -Compress | Set-Content -LiteralPath $env:WINDOWS_CLEANUP_LOG\n"
            + (
                "[Console]::Error.WriteLine('fixture package failure'); exit 9\n"
                if relative_target.endswith("failed")
                else "Remove-Item -LiteralPath $env:WINDOWS_CLEANUP_TARGET -Recurse -Force\n"
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("WINDOWS_CLEANUP_LOG", str(command_log))
        monkeypatch.setenv("WINDOWS_CLEANUP_QUERY_LOG", str(tmp_path / "query.json"))
        monkeypatch.setenv("WINDOWS_CLEANUP_TARGET", str(target_file))
        monkeypatch.setenv("WINDOWS_CLEANUP_OTHER_CACHE", str(other_cache))
        monkeypatch.setenv(
            "WINDOWS_CLEANUP_MISMATCH",
            "1" if "query-mismatch" in relative_target else "0",
        )
        command_source = shim
        if relative_target.endswith("helper-error"):
            command_source = tmp_path / "missing-executable.exe"
        elif relative_target.endswith("cmd"):
            command_source = tmp_path / "package shim.cmd"
            command_source.write_text(
                f'@"{pwsh}" -NoProfile -File "{shim}" %*\n@exit /b %errorlevel%\n',
                encoding="utf-8",
            )
        with helper.open("a", encoding="utf-8") as stream:
            stream.write(
                "\nfunction Get-Command { param($Name, $ErrorAction) "
                f"[pscustomobject]@{{ Source = '{str(command_source).replace(chr(39), chr(39) * 2)}' }} }}\n"
            )

    safe_manifest = tmp_path / "safe-manifest.json"
    safe_item = [
        {
            "kind": kind,
            "what": "Temporary test file",
            "path": str(target_file),
            "evidence": "test file",
            "recommendation": "delete",
            "confidence": "high",
            "rationale": "unit test",
            "action_on_approval": f"Remove-Item -LiteralPath '{target_file}' -Force",
            "section": "disk",
            "os": "windows",
            "classification": "safe-mechanical",
            "reclaim_bytes": 12,
            "precondition": "none",
            "action": str(target_file),
            **{
                key: value
                for key, value in worktree_finding.items()
                if key in {"audited_head", "audited_branch", "merge_ref", "merge_head"}
            },
        }
    ]
    continuation = tmp_path / "Microsoft/Edge/User Data/Profile 99/GPUCache"
    continuation.mkdir(parents=True)
    (continuation / "sentinel").write_text("cache", encoding="utf-8")
    if relative_target.endswith("helper-error") or relative_target.endswith("failed"):
        safe_item.append(
            {**safe_item[0], "kind": "temp_scratch_file", "path": str(other_cache)}
        )
    safe_item.append(
        {**safe_item[0], "kind": "cache_browser_edge", "path": str(continuation)}
    )
    if relative_target.endswith("drive-relative"):
        safe_item[0]["path"] = target_file.drive + target_file.name
    elif relative_target.endswith("root-relative"):
        safe_item[0]["path"] = str(target_file)[len(target_file.drive) :]
    safe_manifest.write_text(json.dumps(safe_item), encoding="utf-8")

    # 1. Dry-run must leave the file intact
    dry = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(cleanup_script),
            "-Manifest",
            str(safe_manifest),
            "-DryRun",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert dry.returncode == 0, f"cleanup.ps1 -DryRun failed: {dry.stderr}"
    assert target_file.exists(), "Dry-run must not delete the target file"

    # 2. Execute must remove the file and log the execution line
    exe = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(cleanup_script),
            "-Manifest",
            str(safe_manifest),
            "-Execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert (exe.returncode == 0) == removable, exe.stderr + exe.stdout
    assert target_file.exists() != removable
    if relative_target.endswith("-relative"):
        assert not command_log.exists()
        assert not (tmp_path / "query.json").exists()
    if relative_target == "worktree-initialized-submodule":
        assert (tmp_path / "module-source" / ".git").is_dir()
    assert (other_cache / "sentinel").read_text(encoding="utf-8") == "unapproved"
    if "mismatch" in relative_target:
        assert not command_log.exists(), (
            "Query mismatch must prevent the destructive command"
        )
    if "running" not in relative_target and "inspection-error" not in relative_target:
        assert not continuation.exists(), (
            "Failures must not prevent subsequent cleanup actions"
        )
    if kind in package_arguments and removable:
        command = json.loads(command_log.read_text(encoding="utf-8-sig"))
        assert command["arguments"] == package_arguments[kind]
        if kind == "cache_nuget":
            assert command["packages"] == str(target_file)
    query_log = tmp_path / "query.json"
    if kind in package_arguments and not any(
        marker in relative_target
        for marker in ("running", "inspection-error", "helper-error", "-relative")
    ):
        assert query_log.is_file(), (
            "Cleanup must query the complete pinned cache location"
        )
    if query_log.exists():
        query_record = json.loads(query_log.read_text(encoding="utf-8-sig"))
        assert query_record["arguments"] == query_arguments[kind]
        if kind == "cache_nuget":
            assert query_record["packages"] == str(target_file)
    if kind == "cache_pnpm" and target_file.name != "v10":
        assert (target_file / "v10" / "sentinel").read_text(
            encoding="utf-8"
        ) == "versioned store"
    if "running" in relative_target or "inspection-error" in relative_target:
        assert not command_log.exists(), "A blocked action must not launch its command"

    log_path = tmp_path / "cleanup-log.jsonl"
    assert log_path.is_file(), "cleanup-log.jsonl was not written"
    log_records = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    assert any(
        r.get("kind") == kind
        and r.get("outcome") == ("executed" if removable else "failed")
        for r in log_records
    )
    if relative_target.endswith("-relative"):
        assert any(
            record.get("stderr") == "Cleanup requires an absolute approved target"
            for record in log_records
        )
    if relative_target.endswith("helper-error") or relative_target.endswith("failed"):
        failure = next(
            r
            for r in log_records
            if r.get("kind") == kind and r.get("outcome") == "failed"
        )
        assert failure["stderr"], "Preserve command and helper launch errors in the log"
        later_failure = next(
            r
            for r in log_records
            if r.get("kind") == "temp_scratch_file" and r.get("outcome") == "failed"
        )
        assert "Unsupported cleanup kind or target" in later_failure["stderr"]
        assert "fixture package failure" not in later_failure["stderr"]

    # 3. needs-judgment item must be refused and not deleted
    protected_file = tmp_path / "keep-me.tmp"
    protected_file.write_text("important WIP", encoding="utf-8")
    judgment_manifest = tmp_path / "judgment-manifest.json"
    judgment_item = [
        {
            **safe_item[0],
            "kind": "unmerged_wip",
            "what": "Protected item needing judgment",
            "path": str(protected_file),
            "classification": "needs-judgment",
            "action": str(protected_file),
        }
    ]
    judgment_manifest.write_text(json.dumps(judgment_item), encoding="utf-8")

    refused = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(cleanup_script),
            "-Manifest",
            str(judgment_manifest),
            "-Execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert refused.returncode != 0, (
        "cleanup.ps1 should return non-zero when refusing needs-judgment"
    )
    assert protected_file.exists(), "needs-judgment item must never be deleted"
    updated_records = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    assert any(
        r.get("kind") == "unmerged_wip" and r.get("outcome") == "refused"
        for r in updated_records
    )


def test_shell_scripts_syntax_and_shellcheck() -> None:
    bash = _find_bash()
    for script in (AUDIT_SH, CLEANUP_SH):
        # Ensure LF line endings so bash -n and shellcheck succeed across platforms
        raw = script.read_bytes()
        assert b"\r\n" not in raw, f"{script.name} contains CRLF line endings"
        res = subprocess.run(
            [bash, "-n", script.name],
            cwd=str(SCRIPTS_DIR),
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert res.returncode == 0, f"bash -n {script.name} failed: {res.stderr}"

    shellcheck = shutil.which("shellcheck")
    if shellcheck:
        sc = subprocess.run(
            [shellcheck, str(AUDIT_SH), str(CLEANUP_SH)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert sc.returncode == 0, f"shellcheck failed:\n{sc.stdout}\n{sc.stderr}"


@pytest.mark.skipif(
    sys.platform == "win32", reason="Unix audit/cleanup execution runs on Linux/macOS"
)
@pytest.mark.parametrize(
    "case",
    [
        "smoke",
        "guard-npm-running-F1-15",
        "guard-npm-error-F1-17",
        "guard-uv-error-F1-17",
        "worktree-hidden-untracked-F1-9",
        "worktree-locked-F1-13",
        "worktree-new-commit-F1-11",
        "worktree-branch-switch-F1-11",
        "worktree-valid",
        "cache-pip-F1-7",
        "cache-uv-F1-7",
        "cache-npm-F1-7",
        "cache-pnpm-F1-7",
        "failed-action-F1-19",
        "guard-python-runtime-F1-15",
        "guard-node-runtime-F1-15",
        "guard-python-versioned-runtime-F1-15",
        "guard-node-alias-runtime-F1-15",
        "roundtrip:controls-F1-5",
        "roundtrip:newline-F1-5",
        "roundtrip:hidden-F1-9",
        "roundtrip:locked-F1-13",
        "audit:output-file-F1-23",
        "audit:journal-error-F1-25",
        "audit:journal-ok-F1-25",
        "audit:systemctl-error-F1-24",
        "audit:gitconfig-error-F1-26",
        "audit:path-unsafe-F1-30",
        "audit:harness-broken-F1-27",
        "audit:mac-service-F1-28",
        "audit:mac-listener-F1-28",
        "audit:mac-health-F1-29",
        "audit:harness-invalid-F1-27",
        "audit:harness-invalid-nested-F1-27",
        "audit:linux-health-F1-29",
        "audit:linux-probe-error-F1-29",
        "audit:smart-failed-F1-29",
        "audit:smart-healthy-F1-29",
        "audit:smart-scan-error-F1-29",
        "audit:smart-unknown-F1-29",
        *[
            f"audit:missing-audit:{option}-F1-21"
            for option in (
                "--output-dir",
                "--sections",
                "--repo-roots",
                "--max-depth",
                "--forge-token",
            )
        ],
        *[
            f"audit:missing-cleanup:{option}-F1-22"
            for option in ("--manifest", "--output-dir")
        ],
    ],
)
def test_unix_audit_and_cleanup(tmp_path: Path, case: str) -> None:
    if case.startswith("roundtrip:"):
        _unix_worktree_audit_case(
            tmp_path, case.removeprefix("roundtrip:").split("-F1-")[0]
        )
        return
    if case.startswith("audit:"):
        _unix_audit_case(tmp_path, case.removeprefix("audit:").split("-F1-")[0])
        return
    if case != "smoke":
        _unix_cleanup_case(tmp_path, case.split("-F1-")[0])
        return
    bash = _find_bash()
    environment = _unix_fixture(tmp_path)
    out_dir = tmp_path / "unix-audit"
    res = subprocess.run(
        [
            bash,
            str(AUDIT_SH),
            "--sections",
            "env,harness",
            "--output-dir",
            str(out_dir),
            "--skip-elevated",
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert res.returncode == 0, f"audit.sh failed: {res.stderr}"
    findings = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    assert isinstance(findings, list)
    for finding in findings:
        assert not (REQUIRED_FINDING_KEYS - set(finding.keys()))

    report_text = (out_dir / "report.md").read_text(encoding="utf-8")
    for heading in REQUIRED_REPORT_HEADINGS:
        assert heading in report_text

    target_file = tmp_path / "unix-reclaim.tmp"
    target_file.write_text("scratch", encoding="utf-8")
    manifest = tmp_path / "unix-manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "kind": "temp_scratch",
                    "what": "Unix scratch file",
                    "path": str(target_file),
                    "evidence": "test",
                    "recommendation": "delete",
                    "confidence": "high",
                    "rationale": "test",
                    "action_on_approval": f"rm -f {target_file}",
                    "section": "disk",
                    "os": "linux",
                    "classification": "safe-mechanical",
                    "reclaim_bytes": 7,
                    "precondition": "none",
                    "action": str(target_file),
                }
            ]
        ),
        encoding="utf-8",
    )

    dry = subprocess.run(
        [bash, str(CLEANUP_SH), "--manifest", str(manifest), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert dry.returncode == 0
    assert target_file.exists()

    exe = subprocess.run(
        [bash, str(CLEANUP_SH), "--manifest", str(manifest), "--execute"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert exe.returncode == 0
    assert not target_file.exists()
