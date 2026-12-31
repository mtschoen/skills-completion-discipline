"""The disk section's audit of Claude Code's temp directory.

Claude Code keeps session scratchpads and background-task output under
``<temp>/claude`` on Windows and ``<temp>/claude-<uid>`` elsewhere. An entry is
a directory two levels down (``<project>/<session>`` or ``s/<id>``). It is
stale when no file inside it changed in :data:`STALE_DAYS` days; folder
timestamps are never consulted. The finding is audit-only: cleanup has no
handler for it and refuses ``needs-judgment`` items.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure, measure_tree
from ..proc import ProcResult, run_bounded
from . import SectionResult, claude_temp_safety

SECTION = "disk"
STALE_KIND = "temp_claude_stale"
REVIEW_KIND = "temp_claude_review"
STALE_DAYS = 7
STALE_BYTES_THRESHOLD = 100 * 1024 * 1024
EVIDENCE_ROWS = 5


@dataclass(frozen=True)
class Budget:
    """Caps for the whole scan and for each entry's walk."""

    total_seconds: float = 120.0
    entry_seconds: float = 30.0
    entry_files: int = 500_000
    check_interval: int = 2048


def temp_roots(
    environment: locations.Environment,
    *,
    user_id: Callable[[], int] | None = None,
) -> list[str]:
    """The override's Claude temp directory, then the default one.

    Raises OSError when the POSIX directory name needs a user id that the
    host cannot give.
    """
    variables = environment.variables
    os_name = environment.os_name
    if os_name == "windows":
        flavour = PureWindowsPath
        leaf = "claude"
        default = variables.get("TEMP") or variables.get("TMP")
        if not default and variables.get("LOCALAPPDATA"):
            default = str(flavour(variables["LOCALAPPDATA"], "Temp"))
    else:
        flavour = PurePosixPath
        identify = user_id or getattr(os, "getuid", None)
        if identify is None:
            raise OSError("this host cannot report a user id")
        leaf = f"claude-{identify()}"
        if os_name == "macos":
            default = "/private/tmp"
        else:
            default = variables.get("TMPDIR") or "/tmp"
    roots: list[str] = []
    for base in (variables.get("CLAUDE_CODE_TMPDIR"), default):
        if base and locations.is_absolute(base, os_name):
            root = str(flavour(base, leaf))
            if root not in roots:
                roots.append(root)
    return roots


def _subdirectories(path: str) -> list[str]:
    """Immediate real subdirectories; links and junctions are never followed."""
    with os.scandir(path) as iterator:
        entries = list(iterator)
    return sorted(
        entry.path
        for entry in entries
        if entry.is_dir(follow_symlinks=False)
        and not getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
    )


def _entries(roots: Sequence[str], blocked: list[str]) -> list[str]:
    entries: list[str] = []
    for root in roots:
        try:
            projects = _subdirectories(root)
        except OSError as exc:
            blocked.append(f"could not enumerate {root}: {exc}")
            continue
        for project in projects:
            try:
                entries += _subdirectories(project)
            except OSError as exc:
                blocked.append(f"could not enumerate {project}: {exc}")
    return entries


@dataclass
class _Scan:
    total: int = 0
    stale: list[tuple[str, TreeMeasure]] | None = None
    review: list[tuple[str, int, str]] | None = None
    live: int = 0
    empty: int = 0
    unexamined: int = 0
    errors: int = 0
    first_error: str = ""

    def __post_init__(self) -> None:
        self.stale, self.review = [], []


def _walk(
    entries: Sequence[str],
    cutoff: float,
    budget: Budget,
    measure: Callable[..., TreeMeasure],
    clock: Callable[[], float],
    deadline: float,
) -> _Scan:
    """Sort every entry into stale, live, unexamined or failed."""
    scan = _Scan(total=len(entries))
    for entry in entries:
        remaining = deadline - clock()
        if remaining <= 0:
            scan.unexamined += 1
            continue
        measured = measure(
            entry,
            timeout_seconds=min(budget.entry_seconds, remaining),
            max_files=budget.entry_files,
            check_interval=budget.check_interval,
            recent_after=cutoff,
            marker_names=claude_temp_safety.MARKER_NAMES,
        )
        if measured.recent:
            scan.live += 1
        elif not measured.usable:
            scan.errors += 1
            scan.first_error = scan.first_error or measured.error
        elif measured.truncated:
            # An unseen file may be recent, so the entry is not judged.
            scan.unexamined += 1
        elif measured.file_count:
            scan.stale.append((entry, measured))
        else:
            scan.empty += 1
    return scan


def _evidence(rows: Sequence[tuple[str, int, str]]) -> str:
    largest = sorted(rows, key=lambda row: row[1], reverse=True)[:EVIDENCE_ROWS]
    return "; ".join(
        f"{path} ({format_bytes(size)}{', ' + note if note else ''})"
        for path, size, note in largest
    )


def _findings(scan: _Scan, root: str, os_name: str, lower_bound: bool) -> list[Finding]:
    findings: list[Finding] = []
    prefix = "At least " if lower_bound else ""
    stale_bytes = sum(measured.size_bytes for _, measured in scan.stale)
    if stale_bytes >= STALE_BYTES_THRESHOLD:
        files = sum(measured.file_count for _, measured in scan.stale)
        rows = [(path, measured.size_bytes, "") for path, measured in scan.stale]
        findings.append(
            Finding(
                kind=STALE_KIND,
                what=(
                    f"{prefix}{format_bytes(stale_bytes)} of stale Claude Code temp "
                    f"entries"
                ),
                path=root,
                evidence=(
                    f"{len(scan.stale)} of {scan.total} session directories have no "
                    f"file changed in {STALE_DAYS} days ({files} files); "
                    f"{scan.live} live or recent, {scan.empty} empty, "
                    f"{scan.unexamined} not fully examined; largest: {_evidence(rows)}"
                ),
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale=(
                    "Scratchpads and task output of finished sessions; a resumed "
                    "session loses its scratchpad"
                ),
                action_on_approval=(
                    "Delete only the directories listed in claude_temp.stale_entries "
                    "of raw/disk.json, one at a time, after confirming no session "
                    "uses them; never delete the whole Claude temp directory"
                ),
                section=SECTION,
                os=os_name,
                classification="needs-judgment",
                reclaim_bytes=stale_bytes,
            )
        )
    if scan.review:
        review_bytes = sum(size for _, size, _ in scan.review)
        findings.append(
            Finding(
                kind=REVIEW_KIND,
                what=(
                    f"{len(scan.review)} stale Claude Code temp entries "
                    f"({format_bytes(review_bytes)}) hold git work to review"
                ),
                path=root,
                evidence=_evidence(scan.review),
                recommendation="needs_human_judgment",
                confidence="high",
                rationale=(
                    "Deleting these can lose commits or changes, or break a "
                    "registered worktree"
                ),
                action_on_approval=(
                    "Inspect each directory in claude_temp.review_entries of "
                    "raw/disk.json; push or discard its work, and remove worktrees "
                    "with git worktree remove"
                ),
                section=SECTION,
                os=os_name,
                classification="needs-judgment",
            )
        )
    return findings


def _drop_live(
    scan: _Scan,
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    processes: Callable[[], Sequence[str]] | None,
    blocked: list[str],
) -> bool:
    """Remove live sessions from the stale list. False withholds every offer."""
    if not scan.stale:
        return True
    try:
        identifiers = claude_temp_safety.live_session_ids(environment)
        command_lines = (
            processes()
            if processes
            else claude_temp_safety.posix_command_lines(environment, runner)
        )
    except Exception as exc:  # Any probe failure withholds every offer.
        total = sum(measured.size_bytes for _, measured in scan.stale)
        blocked.append(
            f"Claude temp liveness check failed ({exc}); "
            f"{len(scan.stale)} old entries ({format_bytes(total)}) are not offered"
        )
        scan.stale = []
        return False
    idle = []
    for entry, measured in scan.stale:
        if claude_temp_safety.is_live(entry, identifiers, command_lines):
            scan.live += 1
        else:
            idle.append((entry, measured))
    scan.stale = idle
    return True


def _route_review(
    scan: _Scan,
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    out_of_time: Callable[[], bool],
) -> None:
    """Move stale entries holding git work to the review list."""
    safe = []
    for entry, measured in scan.stale:
        reason = claude_temp_safety.review_reason(
            entry, measured.markers, environment, runner, out_of_time
        )
        if reason:
            scan.review.append((entry, measured.size_bytes, reason))
        else:
            safe.append((entry, measured))
    scan.stale = safe


def _raw(
    scan: _Scan, roots: Sequence[str], lower_bound: bool, verified: bool
) -> dict[str, object]:
    """The ``claude_temp`` payload; ``stale_bytes`` is null when unverified."""
    stale_bytes = sum(measured.size_bytes for _, measured in scan.stale)
    return {
        "roots": list(roots),
        "entry_count": scan.total,
        "live_count": scan.live,
        "empty_count": scan.empty,
        "unexamined_count": scan.unexamined,
        "error_count": scan.errors,
        "lower_bound": lower_bound,
        "stale_bytes": stale_bytes if verified else None,
        "stale_entries": [
            {
                "path": path,
                "bytes": measured.size_bytes,
                "file_count": measured.file_count,
                "newest_mtime": measured.newest_mtime,
            }
            for path, measured in scan.stale
        ],
        "review_entries": [
            {"path": path, "bytes": size, "reason": reason}
            for path, size, reason in scan.review
        ],
    }


def probe(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult] = run_bounded,
    directory_exists: Callable[[str], bool] = os.path.isdir,
    processes: Callable[[], Sequence[str]] | None = None,
    user_id: Callable[[], int] | None = None,
    measure: Callable[..., TreeMeasure] = measure_tree,
    now: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
    budget: Budget | None = None,
) -> SectionResult:
    """Audit the Claude temp directory. Reads only."""
    budget = budget or Budget()
    try:
        roots = [
            root
            for root in temp_roots(environment, user_id=user_id)
            if directory_exists(root)
        ]
    except OSError as exc:
        return SectionResult(blocked=(f"Claude temp directory not located: {exc}",))
    if not roots:
        return SectionResult()
    blocked: list[str] = []
    deadline = clock() + budget.total_seconds
    entries = _entries(roots, blocked)
    enumeration_failed = bool(blocked)
    cutoff = now() - STALE_DAYS * 86400
    scan = _walk(entries, cutoff, budget, measure, clock, deadline)

    verified = _drop_live(scan, environment, runner, processes, blocked)
    # The git checks get their own allowance: a slow walk must not turn every
    # checkout into an unchecked one.
    git_deadline = clock() + budget.total_seconds
    _route_review(scan, environment, runner, lambda: clock() >= git_deadline)

    lower_bound = bool(scan.unexamined or scan.errors or enumeration_failed)
    if scan.errors:
        blocked.append(
            f"{scan.errors} Claude temp entries could not be measured; totals are a "
            f"lower bound (first: {scan.first_error})"
        )
    if scan.unexamined:
        blocked.append(
            f"Claude temp scan budget reached; {scan.unexamined} of {scan.total} "
            "entries not fully examined, so totals are a lower bound"
        )
    findings = _findings(scan, roots[0], environment.os_name, lower_bound)
    stale_bytes = sum(measured.size_bytes for _, measured in scan.stale)
    clean: list[str] = []
    if not (findings or blocked):
        clean.append(
            f"Stale Claude Code temp entries under threshold "
            f"({format_bytes(stale_bytes)} of {scan.total} session directories)"
        )
    raw = _raw(scan, roots, lower_bound, verified)
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
