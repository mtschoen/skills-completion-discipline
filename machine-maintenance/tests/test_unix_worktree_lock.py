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

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="The PATH git shim is a bash script, which Windows cannot run as git",
)

# Takes the lock just before Git runs the removal, after the cleanup precheck.
LOCK_ON_REMOVE_SHIM = """#!/usr/bin/env bash
if [[ "$2" == "$MM_LOCK_ON_REMOVE" && "$3" == worktree && "$4" == remove ]]; then
    "$MM_REAL_GIT" -C "$MM_LOCK_ON_REMOVE" worktree lock "$MM_LOCK_ON_REMOVE" || exit 99
    touch "$MM_LOCK_RECEIPT"
fi
exec "$MM_REAL_GIT" "$@"
"""

# Takes the lock when Git checks the merge ancestry, which is the last call of
# the cleanup evidence re-check: the lock lands after that re-check but before
# the handler's own lock precheck, proving the precheck refuses on its own
# instead of relying on Git's locked-tree fatal.
LOCK_AFTER_VERIFY_SHIM = """#!/usr/bin/env bash
if [[ "$3" == merge-base && "$4" == --is-ancestor && ! -e "$MM_LOCK_RECEIPT" ]]; then
    "$MM_REAL_GIT" -C "$MM_LOCK_AFTER_VERIFY" worktree lock "$MM_LOCK_AFTER_VERIFY" || exit 99
    touch "$MM_LOCK_RECEIPT"
fi
exec "$MM_REAL_GIT" "$@"
"""


def _tool(name: str) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        pytest.skip(f"{name} not found on PATH")
    return resolved


@pytest.fixture
def merged_worktrees(tmp_path: Path) -> tuple[dict[str, str], Path, dict[str, Path]]:
    git = _tool("git")
    environment = {
        **os.environ,
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "MM_REAL_GIT": git,
    }

    def run_git(*arguments: str) -> None:
        subprocess.run(
            [git, *arguments],
            check=True,
            capture_output=True,
            env=environment,
            timeout=PROCESS_TIMEOUT,
        )

    repository = tmp_path / "project"
    run_git("init", "-b", "main", str(repository))
    run_git(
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
    run_git("-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD")
    parent = tmp_path / "project-worktrees"
    parent.mkdir()
    worktrees = {
        name: parent / name
        for name in (
            "cleanup-late-lock",
            "cleanup-control",
            "command-late-lock",
            "issue-159 $dollar `touch injected` \"double' single",
        )
    }
    for worktree in worktrees.values():
        run_git("-C", str(repository), "worktree", "add", "--detach", str(worktree))
    return environment, repository, worktrees


def _registered(environment: dict[str, str], repository: Path) -> str:
    return subprocess.run(
        [environment["MM_REAL_GIT"], "-C", str(repository), "worktree", "list"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
        timeout=PROCESS_TIMEOUT,
    ).stdout


def test_unix_removal_keeps_lock_taken_after_audit(
    tmp_path: Path,
    merged_worktrees: tuple[dict[str, str], Path, dict[str, Path]],
) -> None:
    environment, repository, worktrees = merged_worktrees
    bash = _tool("bash")
    audit_output = tmp_path / "audit"
    audit = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "mm.py"),
            "audit",
            "--sections",
            "repos",
            "--repo-roots",
            str(tmp_path),
            "--output-dir",
            str(audit_output),
        ],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
        timeout=PROCESS_TIMEOUT,
    )
    assert audit.returncode == 0, audit.stderr
    findings = {
        item["path"]: item
        for item in json.loads(
            (audit_output / "findings.json").read_text(encoding="utf-8")
        )
        if item["kind"] == "worktree_merged_clean"
    }
    assert sorted(findings) == sorted(str(path) for path in worktrees.values())

    # The audit-generated command, followed after a lock taken post-audit.
    command_worktree = worktrees["command-late-lock"]
    subprocess.run(
        [environment["MM_REAL_GIT"], "worktree", "lock", str(command_worktree)],
        cwd=repository,
        check=True,
        env=environment,
        timeout=PROCESS_TIMEOUT,
    )
    finding = findings[str(command_worktree)]
    command = finding["action"]
    assert finding["action_on_approval"] == command
    generated = subprocess.run(
        [bash, "-c", command],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
        env={**environment, "LC_ALL": "C"},
        timeout=PROCESS_TIMEOUT,
    )
    command_kept_lock = command_worktree.is_dir() and str(command_worktree) in (
        _registered(environment, repository)
    )

    # Automatic cleanup, with the lock taken after its precheck.
    shim_directory = tmp_path / "shim"
    shim_directory.mkdir()
    shim = shim_directory / "git"
    shim.write_text(LOCK_ON_REMOVE_SHIM, encoding="utf-8")
    shim.chmod(0o755)
    receipt = tmp_path / "lock-receipt"
    late_lock = worktrees["cleanup-late-lock"]
    control = worktrees["cleanup-control"]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps([findings[str(late_lock)], findings[str(control)]]),
        encoding="utf-8",
    )
    cleanup_output = tmp_path / "cleanup"
    cleanup = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(cleanup_output),
            "--execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **environment,
            "PATH": f"{shim_directory}{os.pathsep}{environment['PATH']}",
            "MM_LOCK_ON_REMOVE": str(late_lock),
            "MM_LOCK_RECEIPT": str(receipt),
            "GIT_TRACE": "1",
        },
        timeout=PROCESS_TIMEOUT,
    )
    records = {
        record["path"]: record
        for record in (
            json.loads(line)
            for line in (cleanup_output / "cleanup-log.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line
        )
        if record["kind"] == "worktree_merged_clean"
    }
    registered = _registered(environment, repository)

    # Collect every outcome before asserting so one failure cannot hide another.
    outcomes = {
        "command_refused": generated.returncode != 0
        and "locked working tree" in generated.stderr,
        "command_kept_lock": command_kept_lock,
        "fixture_locked_after_precheck": receipt.exists(),
        "cleanup_exit_code": cleanup.returncode == 2,
        "cleanup_refused": records[str(late_lock)]["outcome"] == "refused"
        and "locked working tree" in records[str(late_lock)]["stderr"],
        "cleanup_kept_lock": late_lock.is_dir() and str(late_lock) in registered,
        "control_removed": records[str(control)]["outcome"] == "executed"
        and not control.exists()
        and str(control) not in registered,
    }
    assert [name for name, passed in outcomes.items() if not passed] == [], (
        command,
        generated.stderr,
        cleanup.stderr,
        records,
    )


def test_suggested_removal_acts_on_special_path_issue_159(
    tmp_path: Path,
    merged_worktrees: tuple[dict[str, str], Path, dict[str, Path]],
) -> None:
    environment, repository, worktrees = merged_worktrees
    worktree = next(path for path in worktrees.values() if "issue-159" in path.name)
    output = tmp_path / "audit-special-path"
    audit = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "audit",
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
        env=environment,
        timeout=PROCESS_TIMEOUT,
    )
    assert audit.returncode == 0, audit.stderr
    finding = next(
        item
        for item in json.loads((output / "findings.json").read_text(encoding="utf-8"))
        if item["path"] == str(worktree)
    )

    generated = subprocess.run(
        [_tool("sh"), "-c", finding["action"]],
        cwd=repository,
        capture_output=True,
        text=True,
        check=False,
        env=environment,
        timeout=PROCESS_TIMEOUT,
    )

    assert generated.returncode == 0, generated.stderr
    assert not worktree.exists()
    assert str(worktree) not in _registered(environment, repository)
    assert not (repository / "injected").exists()


def test_unix_handler_rechecks_the_lock_before_removal(
    tmp_path: Path,
    merged_worktrees: tuple[dict[str, str], Path, dict[str, Path]],
) -> None:
    """The removal precheck refuses a lock taken after the evidence re-check.

    The shim locks the worktree on the ancestry check, the last git call of
    the evidence re-check, so the refusal must come from the handler's own
    ``worktree_locked`` precheck, not from Git's locked-tree fatal.
    """
    environment, repository, worktrees = merged_worktrees
    worktree = worktrees["cleanup-late-lock"]
    head = subprocess.run(
        [environment["MM_REAL_GIT"], "-C", str(worktree), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
        timeout=PROCESS_TIMEOUT,
    ).stdout.strip()
    item = {
        "kind": "worktree_merged_clean",
        "what": "Handler lock re-check",
        "path": str(worktree),
        "action": f"git worktree remove --force {worktree}",
        "classification": "safe-mechanical",
        "precondition": "none",
        "tip_sha": head,
        "audited_head": head,
        "audited_branch": "",
        "merge_ref": "refs/remotes/origin/main",
        "merge_head": head,
    }
    shim_directory = tmp_path / "shim"
    shim_directory.mkdir()
    shim = shim_directory / "git"
    shim.write_text(LOCK_AFTER_VERIFY_SHIM, encoding="utf-8")
    shim.chmod(0o755)
    receipt = tmp_path / "lock-receipt"
    manifest = tmp_path / "manifest-handler-lock.json"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    cleanup_output = tmp_path / "cleanup-handler-lock"
    cleanup = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(cleanup_output),
            "--execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            **environment,
            "PATH": f"{shim_directory}{os.pathsep}{environment['PATH']}",
            "MM_LOCK_AFTER_VERIFY": str(worktree),
            "MM_LOCK_RECEIPT": str(receipt),
        },
        timeout=PROCESS_TIMEOUT,
    )
    records = {
        record["path"]: record
        for record in (
            json.loads(line)
            for line in (cleanup_output / "cleanup-log.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line
        )
        if record["kind"] == "worktree_merged_clean"
    }
    registered = _registered(environment, repository)
    assert receipt.exists(), "The shim never took the lock"
    assert cleanup.returncode == 2, (cleanup.stdout, cleanup.stderr, records)
    assert records[str(worktree)]["outcome"] == "refused", records
    assert records[str(worktree)]["stderr"] == "Worktree is locked; refusing removal"
    assert worktree.is_dir() and str(worktree) in registered
