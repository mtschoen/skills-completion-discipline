"""Late worktree locks through the shared Python cleanup implementation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import test_worktree_recheck as worktree_tests
from test_audit_scripts import _find_pwsh
from test_worktree_recheck import PROCESS_TIMEOUT, _git

audited_worktree_fixture = pytest.fixture(worktree_tests.audited_worktree.__wrapped__)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
MM_PY = SCRIPTS_DIR / "mm.py"


def _write_git_shim(directory: Path, posix_script: str, windows_script: str) -> Path:
    """A ``git`` that cleanup finds first on PATH.

    cleanup resolves ``git`` through ``shutil.which``, which honours PATHEXT on
    Windows: an extensionless ``#!/bin/sh`` file is never run there, a ``.cmd``
    file is.
    """
    if sys.platform == "win32":
        shim = directory / "git.cmd"
        shim.write_text(windows_script, encoding="utf-8")
        return shim
    shim = directory / "git"
    shim.write_text(posix_script, encoding="utf-8")
    shim.chmod(0o755)
    return shim


# Each shim has a POSIX and a Windows (.cmd) form that do the same thing.
# ``$3``/``$4`` and ``%3``/``%4`` are the subcommand words after ``git -C
# <path>``; every call that is not a worktree removal goes straight to the real
# git. The cmd form is written to match cleanup's cmd-shim argument rules
# (``proc.cmd_shim_violation``): no argument cleanup passes has a metacharacter.
LOCK_ON_REMOVE_POSIX = (
    "#!/bin/sh\n"
    'if [ "$3" = worktree ] && [ "$4" = remove ]; then\n'
    '  "$MM_REAL_GIT" -C "$MM_LOCK_ON_REMOVE" worktree lock "$MM_LOCK_ON_REMOVE" || exit 99\n'
    '  touch "$MM_LOCK_RECEIPT"\n'
    "fi\n"
    'exec "$MM_REAL_GIT" "$@"\n'
)
LOCK_ON_REMOVE_WINDOWS = (
    "@echo off\r\n"
    'if "%3"=="worktree" if "%4"=="remove" (\r\n'
    '  "%MM_REAL_GIT%" -C "%MM_LOCK_ON_REMOVE%" worktree lock "%MM_LOCK_ON_REMOVE%"'
    " || exit /b 99\r\n"
    '  type nul > "%MM_LOCK_RECEIPT%"\r\n'
    ")\r\n"
    '"%MM_REAL_GIT%" %*\r\n'
    "exit /b %ERRORLEVEL%\r\n"
)
LEFTOVER_POSIX = (
    "#!/bin/sh\n"
    'if [ "$3" = worktree ] && [ "$4" = remove ]; then\n'
    '  "$MM_REAL_GIT" "$@" || exit 98\n'
    '  mkdir -p "$MM_LOCK_ON_REMOVE"\n'
    '  printf leftover > "$MM_LOCK_ON_REMOVE/leftover.txt"\n'
    '  printf "simulated leftover removal failure\\n" >&2\n'
    "  exit 1\n"
    "fi\n"
    'exec "$MM_REAL_GIT" "$@"\n'
)
# Git on Windows cannot delete the directory it runs in, and cleanup runs
# ``git -C <worktree> worktree remove``. The real command deregisters the
# worktree, empties the folder, prints "Permission denied" and exits 255,
# which is already the failure this test models, so its status is not
# checked. Do not fold the call into a parenthesised ``||`` block: cmd then
# ends the script with exit code 0 and the later lines never run.
LEFTOVER_WINDOWS = (
    "@echo off\r\n"
    'if not "%3"=="worktree" goto passthrough\r\n'
    'if not "%4"=="remove" goto passthrough\r\n'
    '"%MM_REAL_GIT%" %* 2>nul\r\n'
    'mkdir "%MM_LOCK_ON_REMOVE%" 2>nul\r\n'
    '<nul set /p "leftover_text=leftover" > "%MM_LOCK_ON_REMOVE%\\leftover.txt"\r\n'
    "echo simulated leftover removal failure 1>&2\r\n"
    "exit /b 1\r\n"
    ":passthrough\r\n"
    '"%MM_REAL_GIT%" %*\r\n'
    "exit /b %ERRORLEVEL%\r\n"
)


def _cleanup(
    item: dict, tmp_path: Path, shim: Path
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / "manifest-lock.json"
    output = tmp_path / "output-lock"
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
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}",
            "MM_LOCK_ON_REMOVE": item["path"],
            "MM_REAL_GIT": shutil.which("git") or "git",
            "MM_LOCK_RECEIPT": str(tmp_path / "lock-receipt"),
        },
    )
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line
    ]
    return result, records


def test_git_enforces_worktree_lock_taken_after_precheck(
    audited_worktree_fixture: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    repository, worktree, item = audited_worktree_fixture
    shim_directory = tmp_path / "shim"
    shim_directory.mkdir()
    shim = _write_git_shim(shim_directory, LOCK_ON_REMOVE_POSIX, LOCK_ON_REMOVE_WINDOWS)
    result, records = _cleanup(item, tmp_path, shim)
    registered = _git(
        tmp_path, "-C", str(repository), "worktree", "list", "--porcelain"
    )
    assert (tmp_path / "lock-receipt").exists()
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert "locked working tree" in records[0]["stderr"]
    assert worktree.is_dir()
    assert f"worktree {worktree.as_posix()}" in registered.splitlines()
    _git(tmp_path, "-C", str(repository), "worktree", "unlock", str(worktree))


def test_deregistered_worktree_with_leftover_file_is_removed(
    audited_worktree_fixture: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    repository, worktree, item = audited_worktree_fixture
    shim_directory = tmp_path / "shim"
    shim_directory.mkdir()
    shim = _write_git_shim(shim_directory, LEFTOVER_POSIX, LEFTOVER_WINDOWS)
    result, records = _cleanup(item, tmp_path, shim)
    registered = _git(
        tmp_path, "-C", str(repository), "worktree", "list", "--porcelain"
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "removed", records[0]
    assert "leftover folder remains" in records[0]["stderr"]
    assert (worktree / "leftover.txt").read_text(encoding="utf-8") == "leftover"
    assert not (worktree / ".git").exists()
    assert f"worktree {worktree.as_posix()}" not in registered.splitlines()


def test_audit_command_keeps_worktree_lock_taken_after_audit(
    audited_worktree_fixture: tuple[Path, Path, dict[str, str]], tmp_path: Path
) -> None:
    repository, worktree, _ = audited_worktree_fixture
    output = tmp_path / "audit"
    audit = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "audit",
            "--output-dir",
            str(output),
            "--sections",
            "repos",
            "--repo-roots",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    assert audit.returncode == 0, audit.stderr
    finding = next(
        item
        for item in json.loads((output / "findings.json").read_text(encoding="utf-8"))
        if item["kind"] == "worktree_merged_clean" and item["path"] == str(worktree)
    )
    command = finding["action"]
    _git(tmp_path, "-C", str(repository), "worktree", "lock", str(worktree))
    # The audit's suggested command is PowerShell-quoted; cmd.exe, which
    # shell=True selects on Windows, would pass the single quotes to Git.
    invocation = (
        [_find_pwsh(), "-NoProfile", "-Command", command]
        if sys.platform == "win32"
        else command
    )
    locked = subprocess.run(
        invocation,
        shell=sys.platform != "win32",
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path), "LC_ALL": "C", "LANG": "C"},
        cwd=repository,
    )
    assert locked.returncode != 0
    assert "locked working tree" in locked.stderr
    assert worktree.is_dir()
    _git(tmp_path, "-C", str(repository), "worktree", "unlock", str(worktree))
