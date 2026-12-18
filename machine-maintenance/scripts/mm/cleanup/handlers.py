"""Per-kind cleanup execution shared by Unix and Windows.

A handler performs the one approved action for its kind and reports an
outcome and a reason; it never picks targets of its own and never re-derives
findings (design spec section 2). Outcomes keep the values the log contract
pins: ``executed``, ``removed``, ``dry_run``, ``skipped_precondition``,
``skipped_missing``, ``refused`` and ``failed``. Cache and recursive-delete
handlers validate their approved targets in ``guards`` and ``deletion``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from .. import locations
from ..proc import ProcResult, run_bounded
from . import deletion, guards

Runner = Callable[..., ProcResult]

# Bounds kept from the cleanup CLI: git calls 30 s, tool purge commands 120 s.
GIT_TIMEOUT_SECONDS = 30.0
CLEAN_TIMEOUT_SECONDS = 120.0

# kind: the tool's own purge command, run only after the PR 142 binding in
# guards.cache_target_verified proves the tool targets the approved directory.
CACHE_CLEAN_COMMANDS: dict[str, tuple[str, ...]] = {
    "cache_pip": ("pip", "cache", "purge"),
    "cache_npm": ("npm", "cache", "clean", "--force"),
    "cache_uv": ("uv", "cache", "prune"),
}

# Approved directories removed recursively, exactly the set the cleanup CLI lists.
EXACT_DELETE_DIR_KINDS = frozenset({"cache_xcode_deriveddata"})

HANDLED_KINDS = (
    frozenset(CACHE_CLEAN_COMMANDS)
    | EXACT_DELETE_DIR_KINDS
    | deletion.EXACT_DELETE_KINDS
    | {
        "browser_cache_subdir",
        "macos_brew_cleanup",
        "worktree_prunable",
        "worktree_merged_clean",
        "temp_file",
    }
)

# Git's own refusal when a lock was taken after the removal precheck (PR 126),
# in both spellings Git versions use, as the cleanup runner matches them.
LOCKED_TREE_FATAL = re.compile(
    r"^fatal: (?:cannot remove a locked working tree|.+ is a locked working tree)"
)


def _tool_outcome(result: ProcResult) -> tuple[str, str]:
    """One external command's outcome; a spawn failure or timeout is failed."""
    if result.error:
        return "failed", result.error
    if result.exit_code != 0:
        return "failed", result.stderr.strip()
    return "executed", ""


def _remove_merged_worktree(
    item: Mapping[str, object],
    target_path: str,
    environment: locations.Environment,
    runner: Runner,
) -> tuple[str, str]:
    """The PR 140/126 removal path: re-check, tip check, lock check, one force.

    The single ``--force`` keeps Git's own lock check for a lock taken after
    the precheck, and Git's locked-tree fatal is classified as a refusal, not
    a failure.
    """
    verified, reason = guards.worktree_verified(target_path, item, environment, runner)
    if not verified:
        return "refused", reason
    audited_tip = str(item.get("tip_sha", "")).strip()
    tip = runner(
        ("git", "-C", target_path, "rev-parse", "HEAD"),
        timeout=GIT_TIMEOUT_SECONDS,
        env=dict(environment.variables),
    )
    current_tip = tip.stdout.strip() if not tip.error and tip.exit_code == 0 else ""
    if not audited_tip or current_tip != audited_tip:
        return (
            "refused",
            "Worktree tip changed since audit; re-run the audit before removal",
        )
    if guards.worktree_locked(target_path, environment, runner):
        return "refused", "Worktree is locked; refusing removal"
    paths = runner(
        (
            "git",
            "-C",
            target_path,
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
            "--show-toplevel",
        ),
        timeout=15,
        env=dict(environment.variables),
    )
    path_lines = paths.stdout.splitlines()
    common_directory, listed_root = (
        path_lines if paths.ok and len(path_lines) == 2 else ("", "")
    )
    removal_env = {**environment.variables, "LC_ALL": "C", "LANG": "C"}
    result = runner(
        ("git", "-C", target_path, "worktree", "remove", "--force", target_path),
        timeout=GIT_TIMEOUT_SECONDS,
        env=removal_env,
    )
    if result.error:
        return "failed", result.error
    if result.exit_code != 0:
        stderr_text = result.stderr.strip()
        if any(LOCKED_TREE_FATAL.match(line) for line in result.stderr.splitlines()):
            return "refused", stderr_text
        return registration_recheck_after_failure(
            target_path,
            common_directory,
            listed_root,
            stderr_text or result.error,
            environment,
            runner,
        )
    return "executed", ""


def _normalized(path: str) -> str | None:
    if not path:
        return None
    candidate = path
    if candidate.lower().startswith("\\\\?\\unc\\"):
        candidate = "\\\\" + candidate[8:]
    elif candidate.startswith("\\\\?\\"):
        candidate = candidate[4:]
    try:
        if not os.path.isabs(candidate):
            return None
        return os.path.normcase(os.path.abspath(candidate)).rstrip("\\/")
    except (OSError, ValueError):
        return None


def _registered_target(porcelain: str, target_path: str, worktree_root: str) -> str:
    """empty, present or uninterpretable for a porcelain -z worktree list."""
    if not porcelain or not porcelain.endswith("\0\0"):
        return "uninterpretable"
    target = _normalized(target_path)
    root = _normalized(worktree_root)
    if target is None or root is None:
        return "uninterpretable"
    records = porcelain.split("\0\0")[:-1]
    if not records:
        return "uninterpretable"
    for record in records:
        tokens = record.split("\0")
        if not tokens[0].startswith("worktree "):
            return "uninterpretable"
        registered = _normalized(tokens[0][9:])
        if registered is None:
            return "uninterpretable"
        if registered in {target, root}:
            return "present"
    return ""


def registration_recheck_after_failure(
    target_path: str,
    common_directory: str,
    worktree_root: str,
    removal_diagnostic: str,
    environment: locations.Environment,
    runner: Runner,
) -> tuple[str, str]:
    """Recheck registration using Git paths captured before removal."""
    if not common_directory or not worktree_root:
        return (
            "failed",
            f"{removal_diagnostic}; worktree registration check unavailable",
        )
    listing = runner(
        (
            "git",
            f"--git-dir={common_directory}",
            "worktree",
            "list",
            "--porcelain",
            "-z",
        ),
        timeout=15,
        env=dict(environment.variables),
    )
    if not listing.ok:
        detail = listing.error or listing.stderr.strip() or f"exit {listing.exit_code}"
        return (
            "failed",
            f"{removal_diagnostic}; worktree registration check failed: {detail}",
        )
    state = _registered_target(listing.stdout, target_path, worktree_root)
    if state == "uninterpretable":
        return (
            "failed",
            f"{removal_diagnostic}; worktree registration check returned uninterpretable porcelain output",
        )
    if state == "present":
        return (
            "failed",
            f"{removal_diagnostic}; worktree remains registered at {target_path}",
        )
    if os.path.exists(target_path):
        return (
            "removed",
            f"{removal_diagnostic}; worktree deregistered, leftover folder remains at {target_path}",
        )
    return "removed", f"{removal_diagnostic}; worktree deregistered"


def _remove_temp_file(target_path: str) -> tuple[str, str]:
    """Unlink one file or symlink; a directory is refused, never recursed."""
    path = Path(target_path)
    if path.is_symlink() or path.is_file():
        path.unlink()
        return "executed", ""
    if not path.exists():
        return "skipped_missing", ""
    return "refused", "temp_file target is a directory; refusing recursive delete"


def _remove_exact_delete_dir(target_path: str) -> tuple[str, str]:
    """Recursive delete of an approved real directory, or unlink of a file."""
    if target_path and os.path.exists(target_path):
        path = Path(target_path)
        if path.is_dir() and not path.is_symlink():
            deletion.rmtree(path)
        else:
            path.unlink()
        return "executed", ""
    return "skipped_missing", ""


def _purge_bound_cache(
    kind: str,
    target_path: str,
    environment: locations.Environment,
    runner: Runner,
) -> tuple[str, str]:
    verified, reason = guards.cache_target_verified(
        kind, target_path, environment, runner
    )
    if not verified:
        return "refused", reason
    result = runner(
        CACHE_CLEAN_COMMANDS[kind],
        timeout=CLEAN_TIMEOUT_SECONDS,
        env=dict(environment.variables),
    )
    return _tool_outcome(result)


def handle_item(
    kind: str,
    item: Mapping[str, object],
    target_path: str,
    environment: locations.Environment,
    runner: Runner = run_bounded,
) -> tuple[str, str]:
    """One approved action for one manifest item. Returns (outcome, reason)."""
    if kind == "macos_brew_cleanup":
        result = runner(
            ("brew", "cleanup"),
            timeout=CLEAN_TIMEOUT_SECONDS,
            env=dict(environment.variables),
        )
        return _tool_outcome(result)
    if kind == "worktree_prunable":
        result = runner(
            ("git", "-C", target_path, "worktree", "prune"),
            timeout=GIT_TIMEOUT_SECONDS,
            env=dict(environment.variables),
        )
        return _tool_outcome(result)
    if kind == "worktree_merged_clean":
        return _remove_merged_worktree(item, target_path, environment, runner)
    if kind == "temp_file":
        return _remove_temp_file(target_path)
    if kind in EXACT_DELETE_DIR_KINDS:
        return _remove_exact_delete_dir(target_path)
    if kind == "worktree_empty_parent":
        return deletion.remove_empty_worktree_parent(target_path, environment)
    if kind in deletion.EXACT_DELETE_KINDS:
        return deletion.remove_exact(kind, target_path, environment, runner)
    if kind == "browser_cache_subdir":
        return deletion.remove_browser_cache(target_path, environment)
    if kind in CACHE_CLEAN_COMMANDS:
        return _purge_bound_cache(kind, target_path, environment, runner)
    return (
        "refused",
        f"No explicit cleanup handler for kind '{kind}'; not touching '{target_path}'",
    )
