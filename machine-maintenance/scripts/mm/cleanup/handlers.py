"""Per-kind cleanup execution for the Unix kinds.

A handler performs the one approved action for its kind and reports an
outcome and a reason; it never picks targets of its own and never re-derives
findings (design spec section 2). Outcomes keep the values the log contract
pins: ``executed``, ``removed``, ``dry_run``, ``skipped_precondition``,
``skipped_missing``, ``refused`` and ``failed``.

Slice 3 covers the Unix kinds cleanup.sh handles. The Windows-only kinds, the
browser-cache leaf allowlist, the ruling-2 exact-delete kinds and the
reparse-ancestor binding arrive in slice 5; until then an item of a kind this
module does not handle is refused with its path left untouched.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path

from .. import locations
from ..proc import ProcResult, run_bounded
from . import guards

Runner = Callable[..., ProcResult]

# Bounds kept from cleanup.sh: git calls 30 s, tool purge commands 120 s.
GIT_TIMEOUT_SECONDS = 30.0
CLEAN_TIMEOUT_SECONDS = 120.0

# kind: the tool's own purge command, run only after the PR 142 binding in
# guards.cache_target_verified proves the tool targets the approved directory.
CACHE_CLEAN_COMMANDS: dict[str, tuple[str, ...]] = {
    "cache_pip": ("pip", "cache", "purge"),
    "cache_npm": ("npm", "cache", "clean", "--force"),
    "cache_uv": ("uv", "cache", "prune"),
}

# Approved directories removed recursively, exactly the set cleanup.sh lists.
EXACT_DELETE_DIR_KINDS = frozenset({"cache_xcode_deriveddata"})

HANDLED_KINDS = (
    frozenset(CACHE_CLEAN_COMMANDS)
    | EXACT_DELETE_DIR_KINDS
    | {
        "macos_brew_cleanup",
        "worktree_prunable",
        "worktree_merged_clean",
        "temp_file",
    }
)

# Git's own refusal when a lock was taken after the removal precheck (PR 126).
LOCKED_TREE_FATAL = "fatal: cannot remove a locked working tree"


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
        if any(
            line.startswith(LOCKED_TREE_FATAL) for line in result.stderr.splitlines()
        ):
            return "refused", stderr_text
        return "failed", stderr_text
    return "executed", ""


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
            shutil.rmtree(path)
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
    if kind in CACHE_CLEAN_COMMANDS:
        return _purge_bound_cache(kind, target_path, environment, runner)
    return (
        "refused",
        f"No explicit cleanup handler for kind '{kind}'; not touching '{target_path}'",
    )
