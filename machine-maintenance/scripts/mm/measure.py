"""Capped tree sizing for files and directories.

Sizes are apparent byte totals (`st_size`), not block-rounded disk usage, so
sizing needs no platform tool and reports the same number on every operating
system. A walk that hits its file or time cap reports ``truncated``: the total
is then a floor, which is still usable for a threshold comparison. A walk that
raises reports ``error`` and is not usable, so the caller publishes a blocked
entry instead of a size claim (design spec sections 1 and 3).

A caller that only needs to know whether anything changed lately passes
``recent_after``; the walk stops at the first such file and reports ``recent``,
so its totals are partial. ``marker_names`` collects the paths of entries with
those exact names, such as ``.git``.

Symlinks are skipped rather than followed, which mirrors the Windows probe's
reparse-point exclusion and keeps a link out of a cache from pulling a whole
home directory into the total.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TIMEOUT_SECONDS = 8.0
DEFAULT_MAX_FILES = 200_000
DEFAULT_CHECK_INTERVAL = 2048


@dataclass(frozen=True)
class TreeMeasure:
    """One capped walk's outcome."""

    path: str
    exists: bool
    size_bytes: int
    file_count: int
    newest_mtime: str | None = None
    truncated: bool = False
    error: str = ""
    recent: bool = False
    markers: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        """False when the walk failed, so no byte total may be published."""
        return not self.error


def _iso_utc(timestamp: float) -> str:
    return (
        datetime.fromtimestamp(timestamp, timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


# stat.IO_REPARSE_TAG_MOUNT_POINT, which only Windows defines. A junction is
# not a symlink to os.scandir, and its contents live outside the tree.
_JUNCTION_TAG = 0xA0000003


def measure_tree(
    target: str | os.PathLike[str],
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_files: int = DEFAULT_MAX_FILES,
    check_interval: int = DEFAULT_CHECK_INTERVAL,
    clock: Callable[[], float] = time.monotonic,
    recent_after: float | None = None,
    marker_names: frozenset[str] = frozenset(),
) -> TreeMeasure:
    """Size one file or directory tree without spawning anything."""
    path_text = os.fspath(target) if target else ""
    root = Path(path_text)
    try:
        if not path_text or not root.exists():
            return TreeMeasure(path=path_text, exists=False, size_bytes=0, file_count=0)
        if root.is_file():
            info = root.stat()
            return TreeMeasure(
                path=path_text,
                exists=True,
                size_bytes=info.st_size,
                file_count=1,
                newest_mtime=_iso_utc(info.st_mtime),
                recent=recent_after is not None and info.st_mtime >= recent_after,
            )
    except OSError as exc:
        return TreeMeasure(
            path=path_text,
            exists=False,
            size_bytes=0,
            file_count=0,
            error=f"could not inspect {path_text}: {exc}",
        )

    total = 0
    count = 0
    newest = 0.0
    truncated = False
    error = ""
    recent = False
    markers: list[str] = []
    started = clock()
    interval = max(1, int(check_interval))
    pending = [path_text]
    while pending and not (truncated or error or recent):
        current = pending.pop()
        try:
            with os.scandir(current) as iterator:
                entries = list(iterator)
        except OSError as exc:
            error = f"could not inspect {current}: {exc}"
            break
        for entry in entries:
            if entry.name in marker_names:
                markers.append(entry.path)
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    info = entry.stat(follow_symlinks=False)
                    if getattr(info, "st_reparse_tag", 0) == _JUNCTION_TAG:
                        continue
                    pending.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                error = f"could not inspect {entry.path}: {exc}"
                break
            total += info.st_size
            count += 1
            if info.st_mtime > newest:
                newest = info.st_mtime
            if recent_after is not None and info.st_mtime >= recent_after:
                recent = True
                break
            if count % interval == 0 and (
                count >= max_files or clock() - started >= timeout_seconds
            ):
                truncated = True
                break
    return TreeMeasure(
        path=path_text,
        exists=True,
        size_bytes=total,
        file_count=count,
        newest_mtime=_iso_utc(newest) if count else None,
        truncated=truncated,
        error=error,
        recent=recent,
        markers=tuple(sorted(markers)),
    )
