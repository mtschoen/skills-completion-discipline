"""Cleanup guards: the precondition dispatch and the PR 140/142/143 re-checks.

Every guard fails closed: a check that cannot run, times out, or reports
anything unexpected refuses the item and never lets the runner proceed
(design spec sections 1 and 6). The reasons stay word-compatible with
``cleanup.sh`` so the switched-over behavior tests pin the same strings and
operators see the same log messages.

Guards inspect and decide; they never delete anything. :mod:`mm.cleanup.handlers`
calls them and performs the one approved action per kind.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from .. import locations
from ..osprobes.posix import pgrep_full_match
from ..osprobes.win import WindowsProbes, reparse_point_ancestor
from ..proc import ProcResult, run_bounded

Runner = Callable[..., ProcResult]

# Git and cache-query probes keep cleanup.sh's 30 second bound.
GIT_TIMEOUT_SECONDS = 30.0
CACHE_QUERY_TIMEOUT_SECONDS = 30.0

# Full argv matching catches runtime-hosted forms that a name-only pgrep
# misses: python -m pip, node npm-cli.js, uv and uvx shims. The anchors keep
# an unrelated process that merely mentions a tool name in an argument from
# blocking the item (PR 143).
PROCESS_OPERATIONS = {
    "pip": r"pip([0-9]+(\.[0-9]+)*)?",
    "pytest": r"pytest(-[0-9]+(\.[0-9]+)*)?",
    "npm": r"(npm|npx)",
    "pnpm": r"(pnpm|pnpx)",
    "uv": r"(uv|uvx)",
}


def anchored_pattern(name: str) -> str:
    """The ``pgrep -f`` pattern cleanup.sh builds for one guarded tool name."""
    operation = PROCESS_OPERATIONS.get(name, re.escape(name))
    return (
        r"(^|[/[:space:]])" + operation + r"(-cli\.[cm]?js|\.[cm]?js)?([[:space:]]|$)"
    )


def _git(
    environment: locations.Environment,
    runner: Runner,
    target_path: str,
    *arguments: str,
) -> ProcResult:
    return runner(
        ("git", "-C", target_path, *arguments),
        timeout=GIT_TIMEOUT_SECONDS,
        env=dict(environment.variables),
    )


def processes_stopped(
    names: list[str],
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> tuple[bool, str]:
    """PR 143: every guarded tool must be absent from the full command lines.

    ``pgrep -f`` exit 0 means a protected process matched, 1 means none did,
    and any other exit, spawn failure or timeout is a failed inspection that
    refuses the item instead of treating it as evidence of inactivity.
    """
    for name in names:
        result = pgrep_full_match(
            anchored_pattern(name),
            runner=runner,
            env=dict(environment.variables),
        )
        if result.error:
            return False, f"Process inspection for '{name}' failed: {result.error}"
        if result.exit_code == 0:
            return False, f"Protected operation '{name}' is running"
        if result.exit_code != 1:
            return (
                False,
                f"Process inspection failed ({result.exit_code}): "
                f"{result.stderr.strip()}",
            )
    return True, ""


def windows_processes_stopped(names: list[str], snapshot=None) -> tuple[bool, str]:
    """Match protected operations against one bounded CIM process snapshot."""
    try:
        processes = (
            snapshot() if snapshot is not None else WindowsProbes().query("processes")
        )
        if not isinstance(processes, list) or not processes:
            raise ValueError("process snapshot is empty or not a list")
    except Exception as exc:
        return False, f"Process inspection failed: {exc}"
    patterns = [(name, PROCESS_OPERATIONS.get(name, re.escape(name))) for name in names]
    for process in processes:
        if not isinstance(process, Mapping):
            return False, "Process inspection failed: malformed process entry"
        raw_name = process.get("Name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            return False, "Process inspection failed: process has no usable Name"
        name = os.path.splitext(os.path.basename(raw_name))[0]
        for _protected, pattern in patterns:
            if re.fullmatch(pattern, name, re.IGNORECASE):
                return False, f"Process '{name}' is running"
        if not re.fullmatch(
            r"node|pythonw?[0-9.]*|py|pwsh|powershell", name, re.IGNORECASE
        ):
            continue
        command_line = process.get("CommandLine")
        if not isinstance(command_line, str) or not command_line.strip():
            return (
                False,
                f"Cannot inspect command line for runtime '{name}' "
                f"(PID {process.get('ProcessId')}); refusing",
            )
        for _protected, pattern in patterns:
            match = re.search(
                rf"(?:^|[\\/\s\"'])(?:{pattern})(?:-cli)?(?:[.\s\"'\\/]|$)",
                command_line,
                re.IGNORECASE,
            )
            if match:
                return (
                    False,
                    f"Runtime '{name}' is running a protected operation "
                    f"(PID {process.get('ProcessId')})",
                )
    return True, ""


def worktree_locked(
    target_path: str,
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> bool:
    """True when the administrative directory carries Git's ``locked`` file.

    An inspection that fails, times out or names no directory counts as
    locked, so the removal precheck refuses rather than proceeding on an unreadable state.
    """
    result = _git(environment, runner, target_path, "rev-parse", "--absolute-git-dir")
    if result.error or result.exit_code != 0:
        return True
    git_dir = result.stdout.strip()
    return not git_dir or os.path.isfile(os.path.join(git_dir, "locked"))


def worktree_verified(
    target_path: str,
    item: Mapping[str, object],
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> tuple[bool, str]:
    """The PR 140 evidence re-check, run immediately before any removal.

    Dirty tree, administrative ``locked`` file, any ``*.lock``, the audited
    HEAD, branch, merge ref and merge head, and the merge ancestry must all
    still match the manifest, or the worktree is refused with a reason telling
    the operator to re-run the audit.
    """
    try:
        status = _git(
            environment,
            runner,
            target_path,
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignore-submodules=none",
        )
        if status.error:
            return (
                False,
                f"Worktree verification failed: {status.error}; re-run the audit",
            )
        if status.exit_code != 0 or status.stdout:
            return False, "Worktree is dirty or unreadable; re-run the audit"
        directory = _git(
            environment, runner, target_path, "rev-parse", "--absolute-git-dir"
        )
        if directory.error:
            return (
                False,
                f"Worktree verification failed: {directory.error}; re-run the audit",
            )
        if directory.exit_code != 0 or not directory.stdout.strip():
            return (
                False,
                "Cannot resolve worktree administrative directory; re-run the audit",
            )
        admin_dir = Path(directory.stdout.strip())
        if (admin_dir / "locked").exists() or any(admin_dir.glob("*.lock")):
            return False, "Worktree is locked; re-run the audit"
        for field, arguments in (
            ("audited_head", ("rev-parse", "HEAD")),
            ("audited_branch", ("symbolic-ref", "-q", "HEAD")),
            ("merge_head", ("rev-parse", "--verify", str(item.get("merge_ref", "")))),
        ):
            result = _git(environment, runner, target_path, *arguments)
            if result.error:
                return (
                    False,
                    f"Worktree verification failed: {result.error}; re-run the audit",
                )
            # symbolic-ref exits 1 with empty output on a detached HEAD, which
            # matches an audited_branch of "" instead of failing the check.
            detached = field == "audited_branch" and result.exit_code == 1
            if (
                field not in item
                or (result.exit_code != 0 and not detached)
                or result.stdout.strip() != str(item[field])
            ):
                return (
                    False,
                    f"Worktree evidence missing or changed: {field}; re-run the audit",
                )
        if not item.get("merge_ref") or not item.get("audited_head"):
            return False, "Worktree merge evidence is missing; re-run the audit"
        if item.get("merge_proof", "ancestor") != "squash_merged":
            ancestry = _git(
                environment,
                runner,
                target_path,
                "merge-base",
                "--is-ancestor",
                str(item["audited_head"]),
                str(item["merge_head"]),
            )
            if ancestry.error:
                return (
                    False,
                    f"Worktree verification failed: {ancestry.error}; re-run the audit",
                )
            if ancestry.exit_code != 0:
                return False, "Audited commit is no longer merged; re-run the audit"
    except (OSError, ValueError) as exc:
        return False, f"Worktree verification failed: {exc}; re-run the audit"
    return True, ""


def check_precondition(
    precondition: str,
    target_path: str,
    item: Mapping[str, object],
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> tuple[bool, str]:
    """Dispatch one manifest precondition. Unknown preconditions refuse."""
    if not precondition or precondition == "none":
        return True, ""
    if precondition.startswith("process_stopped:"):
        names = [
            name.strip()
            for name in precondition.split(":", 1)[1].split(",")
            if name.strip()
        ]
        if not names:
            return False, "Empty process guard"
        if environment.os_name == "windows":
            return windows_processes_stopped(names)
        return processes_stopped(names, environment, runner)
    if precondition == "no_uv_lock":
        if environment.os_name == "windows":
            return windows_processes_stopped(["uv"])
        return processes_stopped(["uv"], environment, runner)
    if precondition == "worktree_clean":
        if not target_path or not os.path.isdir(target_path):
            return False, f"Worktree path missing: {target_path}"
        return worktree_verified(target_path, item, environment, runner)
    if precondition == "dir_empty":
        if not target_path or not os.path.isdir(target_path):
            return False, f"Directory missing: {target_path}"
        try:
            if any(Path(target_path).iterdir()):
                return False, "Directory is not empty"
        except OSError as exc:
            # An unreadable directory is not evidence of emptiness.
            return False, f"Directory is not readable: {exc}"
        return True, ""
    return False, f"Unknown precondition: {precondition}"


def cache_target_verified(
    kind: str,
    target_path: str,
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> tuple[bool, str]:
    """The PR 142 binding for one tool-purge kind.

    The tool's own location query decides what its clean command clears, so a
    cache that moved since the audit is refused rather than cleaned. Cleanup
    is deliberately narrower than the audit resolver here: the query must
    succeed and report exactly the approved absolute real directory, with no
    fall-through to environment overrides or the per-OS table (design spec
    section 4). The query argv comes from the shared resolver table so audit
    and cleanup can never drift apart.
    """
    query = locations.CACHE_LOCATIONS[kind].query
    tool = query[0]
    try:
        target = Path(target_path)
        if not target.is_absolute():
            return False, f"Approved cache path is not absolute: {target_path}"
        if target.is_symlink():
            return False, f"Approved cache path is a symlink: {target_path}"
        if not target.is_dir():
            return False, f"Approved cache path is not a directory: {target_path}"
        if environment.os_name == "windows":
            try:
                reparse = reparse_point_ancestor(target_path)
            except OSError as exc:
                return (
                    False,
                    f"Approved cache path could not be inspected for reparse points: {exc}",
                )
            if reparse:
                return (
                    False,
                    f"Approved cache path or an ancestor is a reparse point: {reparse}",
                )
        result = runner(
            query,
            timeout=CACHE_QUERY_TIMEOUT_SECONDS,
            env=dict(environment.variables),
        )
        if result.error:
            return False, f"{tool} cache target could not be verified: {result.error}"
        if result.exit_code != 0:
            return (
                False,
                f"{tool} cache location query exited {result.exit_code}: "
                f"{result.stderr.strip()}",
            )
        # pip ends its line with CRLF on Windows.
        reported = result.stdout.removesuffix("\n").removesuffix("\r")
        if not reported or "\n" in reported:
            return (
                False,
                f"{tool} cache location query did not report one path: "
                f"{result.stdout.strip()}",
            )
        reported_path = Path(reported)
        if not reported_path.is_absolute():
            return False, f"{tool} reported a relative cache path: {reported}"
        if reported_path.resolve() != target.resolve():
            return (
                False,
                f"{tool} cache resolves to '{reported}', "
                f"not the approved '{target_path}'",
            )
    except (OSError, RuntimeError, ValueError) as exc:
        return False, f"{tool} cache target could not be verified: {exc}"
    return True, ""
