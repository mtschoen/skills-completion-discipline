"""Validated recursive deletion for cache targets and browser cache leaves."""

from __future__ import annotations

import errno
import os
import shutil
import stat
from pathlib import Path

from .. import locations
from ..osprobes.win import reparse_point_ancestor

SHARED_EXACT_DELETE_KINDS = frozenset(
    {
        "cache_sublime_index",
        "cache_nvidia_glcache",
        "cache_puppeteer",
        "cache_go_build",
    }
)
WINDOWS_EXACT_DELETE_KINDS = frozenset(
    {"cache_nvidia_dxcache", "cache_d3dscache", "worktree_empty_parent"}
)
EXACT_DELETE_KINDS = SHARED_EXACT_DELETE_KINDS | WINDOWS_EXACT_DELETE_KINDS


def _is_reparse(path: Path) -> bool:
    metadata = os.lstat(path)
    attributes = getattr(metadata, "st_file_attributes", 0)
    return bool(
        stat.S_ISLNK(metadata.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _cache_parents(environment: locations.Environment) -> set[Path]:
    home = Path(environment.home)
    parents = {home / ".cache", home / "Library" / "Caches"}
    for name in ("XDG_CACHE_HOME", "LOCALAPPDATA"):
        value = environment.variables.get(name, "")
        if value:
            parents.add(Path(value))
    return parents


def _same_path(left: Path, right: Path) -> bool:
    left_text = os.path.normcase(os.path.abspath(str(left)))
    right_text = os.path.normcase(os.path.abspath(str(right)))
    return left_text == right_text


def _validate_target(
    target: Path, approved: Path, environment: locations.Environment
) -> str:
    if not target.is_absolute():
        return f"Exact-delete target is not absolute: {target}"
    if not _same_path(target, approved):
        return (
            f"Exact-delete target '{target}' is not the resolved location '{approved}'"
        )
    if _is_reparse(target):
        return f"Exact-delete target is a symlink or reparse point: {target}"
    if not target.is_dir():
        return f"Exact-delete target is not a real directory: {target}"
    forbidden = {Path(target.anchor), Path(environment.home)} | _cache_parents(
        environment
    )
    if any(_same_path(target, path) for path in forbidden):
        return f"Exact-delete target is a root, home or cache parent: {target}"
    if environment.os_name == "windows" and reparse_point_ancestor(str(target)):
        return f"Exact-delete target or an ancestor is a reparse point: {target}"
    return ""


def rmtree(target: Path) -> None:
    """Remove a tree, clearing read-only entries inside it once on EACCES."""
    root = os.path.abspath(str(target))

    def remove_read_only(function, path, exc_info) -> None:
        error = exc_info[1]
        candidate = Path(path).absolute()
        inside = os.path.commonpath((root, str(candidate))) == root
        if (
            not isinstance(error, OSError)
            or error.errno not in (errno.EACCES, errno.EPERM)
            or function not in (os.unlink, os.rmdir)
            or not inside
            or _is_reparse(candidate)
        ):
            raise error
        os.chmod(candidate, os.stat(candidate).st_mode | stat.S_IWRITE)
        function(candidate)

    shutil.rmtree(target, onerror=remove_read_only)


def remove_tree(
    target_path: str, environment: locations.Environment
) -> tuple[str, str]:
    """Delete a real directory without following links inside the tree."""
    target = Path(target_path)
    if not target.exists() and not target.is_symlink():
        return "skipped_missing", ""
    if not target.is_absolute():
        return "refused", f"Recursive-delete target is not absolute: {target_path}"
    if _is_reparse(target) or not target.is_dir():
        return (
            "refused",
            f"Recursive-delete target is not a real directory: {target_path}",
        )
    try:
        rmtree(target)
    except OSError as exc:
        return "failed", str(exc)
    return "executed", ""


def remove_empty_worktree_parent(
    target_path: str, environment: locations.Environment
) -> tuple[str, str]:
    target = Path(target_path)
    if environment.os_name != "windows":
        return "refused", "Exact-delete kind 'worktree_empty_parent' is Windows-only"
    if not target_path or not target.is_absolute():
        return "refused", f"Exact-delete target is not absolute: {target_path}"
    if not target.exists():
        return "skipped_missing", ""
    forbidden = {Path(target.anchor), Path(environment.home)} | _cache_parents(
        environment
    )
    if any(_same_path(target, path) for path in forbidden):
        return (
            "refused",
            f"Exact-delete target is a root, home or cache parent: {target}",
        )
    try:
        if _is_reparse(target) or not target.is_dir():
            return "refused", f"Exact-delete target is not a real directory: {target}"
        if reparse_point_ancestor(str(target)):
            return (
                "refused",
                f"Exact-delete target or an ancestor is a reparse point: {target}",
            )
        os.rmdir(target)
    except OSError as exc:
        return "refused", str(exc)
    return "executed", ""


def remove_exact(
    kind: str,
    target_path: str,
    environment: locations.Environment,
    runner,
) -> tuple[str, str]:
    """Resolve, compare and validate an exact-delete target before removal."""
    if kind in WINDOWS_EXACT_DELETE_KINDS and environment.os_name != "windows":
        return "refused", f"Exact-delete kind '{kind}' is Windows-only"
    if not target_path or not Path(target_path).exists():
        return "skipped_missing", ""
    try:
        resolution = locations.resolve(kind, environment, runner=runner)
        if (
            not resolution.applicable
            or resolution.status != "resolved"
            or not resolution.path
        ):
            return (
                "refused",
                f"Exact-delete location is unresolved: {resolution.failure_text()}",
            )
        reason = _validate_target(Path(target_path), Path(resolution.path), environment)
        if reason:
            return "refused", reason
    except (OSError, RuntimeError, ValueError) as exc:
        return "refused", f"Exact-delete target could not be verified: {exc}"
    return remove_tree(target_path, environment)


def remove_browser_cache(
    target_path: str, environment: locations.Environment
) -> tuple[str, str]:
    if Path(target_path).name not in locations.BROWSER_CACHE_LEAVES:
        return (
            "refused",
            f"Refusing to delete '{target_path}': not a recognized browser cache subdirectory",
        )
    return remove_tree(target_path, environment)
