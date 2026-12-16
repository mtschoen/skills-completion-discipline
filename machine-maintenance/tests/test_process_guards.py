"""Process preconditions must match runtime-hosted tools and fail closed.

Unix fakes inspection with a stub ``pgrep`` first on a temporary PATH that
matches its ``-f`` pattern against a fixture of process command lines. The
PowerShell side fakes the CIM listing by appending an override of
``Get-CleanupProcessSnapshot`` to a copied ``windows-helpers.ps1``, so the
cases run under pwsh on any host and need no real long-lived processes.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_cache_target_binding import (
    PROCESS_TIMEOUT,
    SCRIPTS_DIR,
    SENTINEL,
    _environment,
    _tool,
    _write_inert_stub,
)

RUNNERS = [
    pytest.param(
        "bash",
        marks=pytest.mark.skipif(
            sys.platform == "win32",
            reason="Unix cleanup runs on Linux/macOS",
        ),
    ),
    "pwsh",
]

TOOLS = ("pip", "npm", "uv", "pnpm")

CACHE_ACTIONS = {
    "pip": "pip cache purge",
    "npm": "npm cache clean --force",
    "uv": "uv cache prune",
    "pnpm": "pnpm store prune",
}

PGREP_STUB = """#!/bin/sh
# Test seam: emulate pgrep -f PATTERN over the command lines in
# $MM_PROCESS_FIXTURE (one full command line per line).
if [ "$1" != "-f" ] || [ $# -ne 2 ]; then
    echo "stub pgrep: unsupported invocation: $*" >&2
    exit 2
fi
if [ -n "${MM_PGREP_EXIT:-}" ]; then
    echo "stub pgrep: forced failure" >&2
    exit "$MM_PGREP_EXIT"
fi
if grep -qE -e "$2" "$MM_PROCESS_FIXTURE"; then
    echo 4242
    exit 0
fi
exit 1
"""

PROCESS_SNAPSHOT_OVERRIDE = r"""
function Get-CleanupProcessSnapshot {
    if ($env:MM_PROCESS_SNAPSHOT_ERROR) { throw $env:MM_PROCESS_SNAPSHOT_ERROR }
    $entries = @()
    if ($env:MM_PROCESS_FIXTURE) {
        $raw = Get-Content -LiteralPath $env:MM_PROCESS_FIXTURE -Raw -Encoding utf8
        if (-not [string]::IsNullOrWhiteSpace($raw)) { $entries = @($raw | ConvertFrom-Json) }
    }
    return @($entries | ForEach-Object {
        [PSCustomObject]@{
            Name        = [string]$_.Name
            ProcessId   = [int]$_.ProcessId
            CommandLine = if ($_.PSObject.Properties['CommandLine']) { $_.CommandLine } else { $null }
        }
    })
}
"""

# id: (fixture command lines, precondition, guarded tool, reason substring)
UNIX_BLOCKING = {
    "pip-under-python": (
        ["python3 -m pip install requests"],
        "process_stopped:pip",
        "pip",
        "Protected operation 'pip' is running",
    ),
    "npm-under-node": (
        ["node /usr/lib/node_modules/npm/bin/npm-cli.js install"],
        "process_stopped:npm",
        "npm",
        "Protected operation 'npm' is running",
    ),
    "uv-shim": (
        ["/home/dev/.local/bin/uv sync"],
        "no_uv_lock",
        "uv",
        "Protected operation 'uv' is running",
    ),
    "uvx-shim": (
        ["uvx ruff check ."],
        "process_stopped:uv",
        "uv",
        "Protected operation 'uv' is running",
    ),
    "npx-shim": (
        ["npx --yes some-tool"],
        "process_stopped:npm",
        "npm",
        "Protected operation 'npm' is running",
    ),
}

# id: (fixture command lines, precondition)
UNIX_ALLOWED = {
    "nothing-running": ([], "process_stopped:pip"),
    "editor-with-pip-filename": (["vim /src/pip-notes.txt"], "process_stopped:pip"),
    "python-pipeline-script": (["python3 build/pipeline.py"], "process_stopped:pip"),
    "plain-node-server": (["/usr/bin/node server.js"], "process_stopped:npm"),
    "uvicorn-not-uv": (["python3 -m uvicorn app:main"], "no_uv_lock"),
}

# id: (fixture entries, precondition, guarded tool, reason substring)
WINDOWS_BLOCKING = {
    "pip-under-python": (
        [
            {
                "Name": "python.exe",
                "ProcessId": 101,
                "CommandLine": "python -m pip install requests",
            }
        ],
        "process_stopped:pip",
        "pip",
        "running a protected operation",
    ),
    "npm-under-node": (
        [
            {
                "Name": "node.exe",
                "ProcessId": 102,
                "CommandLine": "node C:\\Program Files\\nodejs\\node_modules\\npm\\bin\\npm-cli.js install",
            }
        ],
        "process_stopped:npm",
        "npm",
        "running a protected operation",
    ),
    "uv-named-directly": (
        [{"Name": "uv.exe", "ProcessId": 103, "CommandLine": "uv sync"}],
        "no_uv_lock",
        "uv",
        "Process 'uv' is running",
    ),
    "uv-under-pwsh": (
        [
            {
                "Name": "pwsh.exe",
                "ProcessId": 104,
                "CommandLine": "pwsh -NoProfile -c uv sync",
            }
        ],
        "no_uv_lock",
        "uv",
        "running a protected operation",
    ),
    "pytest-under-python": (
        [
            {
                "Name": "python.exe",
                "ProcessId": 105,
                "CommandLine": "C:\\Python312\\python.exe -m pytest tests",
            }
        ],
        "process_stopped:pytest",
        None,
        "running a protected operation",
    ),
}

# id: (fixture entries, precondition)
WINDOWS_ALLOWED = {
    "nothing-running": ([], "process_stopped:pip"),
    "editor-with-pip-filename": (
        [
            {
                "Name": "notepad.exe",
                "ProcessId": 201,
                "CommandLine": "notepad.exe C:\\notes\\pip-notes.txt",
            }
        ],
        "process_stopped:pip",
    ),
    "python-pipeline-script": (
        [
            {
                "Name": "python.exe",
                "ProcessId": 202,
                "CommandLine": "python build/pipeline.py",
            }
        ],
        "process_stopped:pip",
    ),
    "uvicorn-not-uv": (
        [
            {
                "Name": "python.exe",
                "ProcessId": 203,
                "CommandLine": "python -m uvicorn app:main",
            }
        ],
        "no_uv_lock",
    ),
}

# id: (fixture entries, extra env, precondition, reason substring)
WINDOWS_FAIL_CLOSED = {
    "unreadable-runtime-command-line": (
        [{"Name": "python.exe", "ProcessId": 301, "CommandLine": None}],
        {},
        "process_stopped:pip",
        "Cannot inspect command line",
    ),
    "snapshot-query-fails": (
        [],
        {"MM_PROCESS_SNAPSHOT_ERROR": "CIM query denied"},
        "process_stopped:pip",
        "Process inspection failed",
    ),
}


def _write_fixture(tmp_path: Path, name: str, content: str) -> Path:
    fixture = tmp_path / f"processes-{name}.json"
    fixture.write_text(content, encoding="utf-8")
    return fixture


def _prepare_bin_dir(tmp_path: Path) -> Path:
    """Stub directory with inert package managers; nothing real can run."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for tool in TOOLS:
        _write_inert_stub(bin_dir, tool)
    if sys.platform != "win32":
        stub = bin_dir / "pgrep"
        stub.write_text(PGREP_STUB, encoding="utf-8")
        stub.chmod(0o755)
    return bin_dir


def _guarded_cache_item(
    tmp_path: Path, tool: str, precondition: str
) -> tuple[dict, Path]:
    approved = tmp_path / "cache" / tool
    approved.mkdir(parents=True, exist_ok=True)
    (approved / SENTINEL).write_bytes(b"x" * 4096)
    item = {
        "kind": f"cache_{tool}",
        "what": f"{tool} cache",
        "path": str(approved),
        "action": CACHE_ACTIONS[tool],
        "classification": "safe-mechanical",
        "precondition": precondition,
    }
    return item, approved


def _guarded_temp_item(
    tmp_path: Path, name: str, precondition: str
) -> tuple[dict, Path]:
    target = tmp_path / f"guarded-{name}.tmp"
    target.write_text("scratch", encoding="utf-8")
    item = {
        "kind": "temp_file",
        "what": f"Guarded scratch file {name}",
        "path": str(target),
        "action": str(target),
        "classification": "safe-mechanical",
        "precondition": precondition,
    }
    return item, target


def _read_records(output: Path) -> list[dict]:
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    return [record for record in records if "outcome" in record]


def _run_bash(
    items: list[dict],
    tmp_path: Path,
    bin_dir: Path,
    name: str,
    fixture: Path,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / f"manifest-{name}.json"
    output = tmp_path / f"output-{name}"
    manifest.write_text(json.dumps(items), encoding="utf-8")
    env = _environment(tmp_path, bin_dir)
    env["MM_PROCESS_FIXTURE"] = str(fixture)
    env.update(extra_env or {})
    result = subprocess.run(
        [
            _tool("bash"),
            str(SCRIPTS_DIR / "cleanup.sh"),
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
        env=env,
        cwd=tmp_path,
    )
    return result, _read_records(output)


def _copied_scripts(tmp_path: Path) -> Path:
    """Scripts copy whose process snapshot reads the fixture instead of CIM."""
    copied = tmp_path / "scripts"
    shutil.copytree(SCRIPTS_DIR, copied)
    helper = copied / "common" / "windows-helpers.ps1"
    with helper.open("a", encoding="utf-8") as handle:
        handle.write(PROCESS_SNAPSHOT_OVERRIDE)
    return copied


def _run_pwsh(
    items: list[dict],
    tmp_path: Path,
    bin_dir: Path,
    name: str,
    fixture: Path,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / f"manifest-{name}.json"
    output = tmp_path / f"output-{name}"
    manifest.write_text(json.dumps(items), encoding="utf-8")
    copied = _copied_scripts(tmp_path)
    env = _environment(tmp_path, bin_dir)
    env["MM_PROCESS_FIXTURE"] = str(fixture)
    env.update(extra_env or {})
    result = subprocess.run(
        [
            _tool("pwsh"),
            "-NoProfile",
            "-File",
            str(copied / "cleanup.ps1"),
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
        env=env,
        cwd=tmp_path,
    )
    return result, _read_records(output)


@pytest.mark.skipif(sys.platform == "win32", reason="Unix cleanup runs on Linux/macOS")
@pytest.mark.parametrize("case", sorted(UNIX_BLOCKING), ids=sorted(UNIX_BLOCKING))
def test_unix_runtime_hosted_process_blocks_cache_cleanup(
    tmp_path: Path, case: str
) -> None:
    lines, precondition, tool, reason = UNIX_BLOCKING[case]
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, case, "".join(f"{line}\n" for line in lines))
    item, approved = _guarded_cache_item(tmp_path, tool, precondition)
    result, records = _run_bash([item], tmp_path, bin_dir, case, fixture)
    assert records[0]["outcome"] == "skipped_precondition", (records, result.stderr)
    assert reason in records[0]["stderr"], records[0]
    assert result.returncode == 0, result.stderr
    assert (approved / SENTINEL).exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix cleanup runs on Linux/macOS")
@pytest.mark.parametrize("case", sorted(UNIX_ALLOWED), ids=sorted(UNIX_ALLOWED))
def test_unix_unrelated_process_allows_cleanup(tmp_path: Path, case: str) -> None:
    lines, precondition = UNIX_ALLOWED[case]
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, case, "".join(f"{line}\n" for line in lines))
    item, target = _guarded_temp_item(tmp_path, case, precondition)
    result, records = _run_bash([item], tmp_path, bin_dir, case, fixture)
    assert records[0]["outcome"] == "executed", (records, result.stderr)
    assert result.returncode == 0, result.stderr
    assert not target.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix cleanup runs on Linux/macOS")
@pytest.mark.parametrize("exit_code", [2, 3, 127])
def test_unix_pgrep_error_exit_refuses_item(tmp_path: Path, exit_code: int) -> None:
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, f"error-{exit_code}", "")
    item, target = _guarded_temp_item(tmp_path, "error", "process_stopped:pip")
    result, records = _run_bash(
        [item],
        tmp_path,
        bin_dir,
        f"error-{exit_code}",
        fixture,
        extra_env={"MM_PGREP_EXIT": str(exit_code)},
    )
    assert records[0]["outcome"] == "skipped_precondition", (records, result.stderr)
    assert f"Process inspection failed ({exit_code})" in records[0]["stderr"], records[
        0
    ]
    assert target.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix cleanup runs on Linux/macOS")
def test_unix_missing_pgrep_refuses_item(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # A PATH without pgrep anywhere: only what cleanup.sh itself needs.
    for needed in ("python3", "dirname", "mkdir"):
        source = shutil.which(needed)
        assert source is not None, f"{needed} not found to build the restricted PATH"
        os.symlink(source, bin_dir / needed)
    fixture = _write_fixture(tmp_path, "missing-pgrep", "")
    item, target = _guarded_temp_item(tmp_path, "missing", "process_stopped:pip")
    manifest = tmp_path / "manifest-missing-pgrep.json"
    output = tmp_path / "output-missing-pgrep"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    env = {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "MM_PROCESS_FIXTURE": str(fixture),
    }
    result = subprocess.run(
        [
            _tool("bash"),
            str(SCRIPTS_DIR / "cleanup.sh"),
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
        env=env,
        cwd=tmp_path,
    )
    records = _read_records(output)
    assert records[0]["outcome"] == "skipped_precondition", (records, result.stderr)
    assert "Process inspection for 'pip' failed" in records[0]["stderr"], records[0]
    assert target.exists()


@pytest.mark.parametrize("case", sorted(WINDOWS_BLOCKING), ids=sorted(WINDOWS_BLOCKING))
def test_windows_runtime_hosted_process_blocks_cache_cleanup(
    tmp_path: Path, case: str
) -> None:
    entries, precondition, tool, reason = WINDOWS_BLOCKING[case]
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, case, json.dumps(entries))
    if tool is None:
        item, target = _guarded_temp_item(tmp_path, case, precondition)
    else:
        item, target = _guarded_cache_item(tmp_path, tool, precondition)
    result, records = _run_pwsh([item], tmp_path, bin_dir, case, fixture)
    assert records[0]["outcome"] == "skipped_precondition", (records, result.stderr)
    assert reason in records[0]["stderr"], records[0]
    assert result.returncode == 0, result.stderr
    assert target.exists()


@pytest.mark.parametrize("case", sorted(WINDOWS_ALLOWED), ids=sorted(WINDOWS_ALLOWED))
def test_windows_unrelated_process_allows_cleanup(tmp_path: Path, case: str) -> None:
    entries, precondition = WINDOWS_ALLOWED[case]
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, case, json.dumps(entries))
    item, target = _guarded_temp_item(tmp_path, case, precondition)
    result, records = _run_pwsh([item], tmp_path, bin_dir, case, fixture)
    assert records[0]["outcome"] == "executed", (records, result.stderr)
    assert result.returncode == 0, result.stderr
    assert not target.exists()


@pytest.mark.parametrize(
    "case", sorted(WINDOWS_FAIL_CLOSED), ids=sorted(WINDOWS_FAIL_CLOSED)
)
def test_windows_unreadable_process_state_fails_closed(
    tmp_path: Path, case: str
) -> None:
    entries, extra_env, precondition, reason = WINDOWS_FAIL_CLOSED[case]
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, case, json.dumps(entries))
    item, target = _guarded_temp_item(tmp_path, case, precondition)
    result, records = _run_pwsh(
        [item], tmp_path, bin_dir, case, fixture, extra_env=extra_env
    )
    assert records[0]["outcome"] == "skipped_precondition", (records, result.stderr)
    assert reason in records[0]["stderr"], records[0]
    assert target.exists()


@pytest.mark.parametrize("runner", RUNNERS)
def test_empty_process_guard_refuses(tmp_path: Path, runner: str) -> None:
    bin_dir = _prepare_bin_dir(tmp_path)
    fixture = _write_fixture(tmp_path, f"empty-{runner}", "")
    item, target = _guarded_temp_item(tmp_path, "empty", "process_stopped:")
    run = _run_bash if runner == "bash" else _run_pwsh
    result, records = run([item], tmp_path, bin_dir, f"empty-{runner}", fixture)
    assert records[0]["outcome"] == "skipped_precondition", (records, result.stderr)
    assert "Empty process guard" in records[0]["stderr"], records[0]
    assert target.exists()


@pytest.mark.parametrize("runner", RUNNERS)
def test_blocked_item_does_not_stop_the_rest_of_the_manifest(
    tmp_path: Path, runner: str
) -> None:
    bin_dir = _prepare_bin_dir(tmp_path)
    if runner == "bash":
        content = "python3 -m pip install requests\n"
        reason = "Protected operation 'pip' is running"
    else:
        content = json.dumps(
            [
                {
                    "Name": "python.exe",
                    "ProcessId": 401,
                    "CommandLine": "python -m pip install requests",
                }
            ]
        )
        reason = "running a protected operation"
    fixture = _write_fixture(tmp_path, f"continues-{runner}", content)
    blocked, blocked_target = _guarded_temp_item(
        tmp_path, "blocked", "process_stopped:pip"
    )
    unguarded, unguarded_target = _guarded_temp_item(tmp_path, "unguarded", "none")
    run = _run_bash if runner == "bash" else _run_pwsh
    result, records = run(
        [blocked, unguarded], tmp_path, bin_dir, f"continues-{runner}", fixture
    )
    by_item = {record["item"]: record for record in records}
    assert by_item[blocked["what"]]["outcome"] == "skipped_precondition", records
    assert reason in by_item[blocked["what"]]["stderr"], by_item
    assert blocked_target.exists()
    assert by_item[unguarded["what"]]["outcome"] == "executed", records
    assert not unguarded_target.exists()
    assert result.returncode == 0, result.stderr
