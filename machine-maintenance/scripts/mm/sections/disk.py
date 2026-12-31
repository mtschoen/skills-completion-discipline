"""The disk section: cache sizing, the systemd journal, and OS package caches.

Cache paths come from :mod:`mm.locations` and sizes from :mod:`mm.measure`, so
the audit reports the path cleanup will accept and never spawns ``du`` (owner
ruling 1, design spec sections 1 and 4). A resolution whose status is
``absent`` is skipped with no entry; ``blocked`` is reported blocked and never
clean; ``resolved`` is measured and compared against its threshold.

The uv, pip, npm and pnpm caches use raw-byte evidence, a strict ``>``
threshold and their cache-specific finding text. The additional cache kinds
use formatted-byte evidence, a ``>=`` threshold and an "under threshold"
clean line.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from .. import findings as vocab
from .. import locations
from ..findings import Finding
from ..measure import TreeMeasure, measure_tree
from ..osprobes import posix
from ..proc import ProcResult, run_bounded
from . import SectionResult, claude_temp, disk_caches, merge_results
from .cache_specs import MEGABYTE

SECTION = "disk"

# Linux OS package manager archive caches, measured only when present.
LINUX_PACKAGE_CACHES = (
    "/var/cache/apt/archives",
    "/var/cache/dnf",
    "/var/cache/pacman/pkg",
)
LINUX_PACKAGE_CACHE_THRESHOLD = 500 * MEGABYTE
XCODE_DERIVEDDATA_THRESHOLD = 500 * MEGABYTE
TIME_MACHINE_SNAPSHOT_THRESHOLD = 5


def _is_dir(path: str) -> bool:
    return Path(path).is_dir()


def _linux_journal(
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
) -> SectionResult:
    output, journal_blocked = posix.journalctl_disk_usage(runner)
    if journal_blocked:
        return SectionResult(blocked=(journal_blocked,))
    unit = posix.parse_journal_units(output)
    if unit is None:
        detail = output.replace("\n", "; ") or "empty output"
        return SectionResult(
            blocked=(f"journalctl --disk-usage returned unrecognized output: {detail}",)
        )
    if unit in ("G", "T", "P"):
        return SectionResult(
            findings=(
                Finding(
                    kind="linux_journal_vacuum",
                    what=f"systemd journal ({output})",
                    path="/var/log/journal",
                    evidence=output,
                    recommendation=vocab.RECOMMENDATION_DELETE,
                    confidence=vocab.CONFIDENCE_HIGH,
                    rationale=(
                        "Rotate active journal files first so vacuum can reclaim space"
                    ),
                    action_on_approval=(
                        "sudo journalctl --rotate && sudo journalctl --vacuum-size=500M"
                    ),
                    section=SECTION,
                    os=environment.os_name,
                    classification=vocab.CLASSIFICATION_NEEDS_ELEVATION,
                    reclaim_bytes=0,
                    precondition=vocab.PRECONDITION_NONE,
                ),
            )
        )
    return SectionResult(clean=(f"systemd journal usage acceptable ({output})",))


def _linux_package_caches(
    environment: locations.Environment,
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> SectionResult:
    findings: list[Finding] = []
    blocked: list[str] = []
    for package_cache in LINUX_PACKAGE_CACHES:
        if not exists(package_cache):
            continue
        measured = measure(package_cache)
        if not measured.usable:
            blocked.append(disk_caches.measure_blocked(package_cache, measured))
            continue
        if measured.size_bytes > LINUX_PACKAGE_CACHE_THRESHOLD:
            findings.append(
                Finding(
                    kind="linux_pkg_cache",
                    what=(
                        f"Package cache {package_cache} ({measured.size_bytes} bytes)"
                    ),
                    path=package_cache,
                    evidence=f"{package_cache}: {measured.size_bytes} bytes",
                    recommendation=vocab.RECOMMENDATION_DELETE,
                    confidence=vocab.CONFIDENCE_HIGH,
                    rationale="OS package manager archive cache",
                    action_on_approval="sudo paccache -rk1 || sudo apt-get autoclean",
                    section=SECTION,
                    os=environment.os_name,
                    classification=vocab.CLASSIFICATION_NEEDS_ELEVATION,
                    reclaim_bytes=measured.size_bytes,
                    precondition=vocab.PRECONDITION_NONE,
                )
            )
    return SectionResult(tuple(findings), (), tuple(blocked))


def _macos_disks(
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> SectionResult:
    findings: list[Finding] = []
    blocked: list[str] = []
    preview, brew_ran = posix.brew_cleanup_preview(runner)
    if brew_ran and preview:
        findings.append(
            Finding(
                kind="macos_brew_cleanup",
                what="Homebrew cache cleanup available",
                path=str(PurePosixPath(environment.home, "Library/Caches/Homebrew")),
                evidence=preview,
                recommendation=vocab.RECOMMENDATION_DELETE,
                confidence=vocab.CONFIDENCE_HIGH,
                rationale="Stale Homebrew downloads and formula versions",
                action_on_approval="brew cleanup",
                section=SECTION,
                os=environment.os_name,
                classification=vocab.CLASSIFICATION_SAFE_MECHANICAL,
                reclaim_bytes=0,
                precondition=vocab.PRECONDITION_NONE,
            )
        )
    derived = str(
        PurePosixPath(environment.home, "Library/Developer/Xcode/DerivedData")
    )
    if exists(derived):
        measured = measure(derived)
        if not measured.usable:
            blocked.append(disk_caches.measure_blocked(derived, measured))
        elif measured.size_bytes > XCODE_DERIVEDDATA_THRESHOLD:
            findings.append(
                Finding(
                    kind="cache_xcode_deriveddata",
                    what=f"Xcode DerivedData ({measured.size_bytes} bytes)",
                    path=derived,
                    evidence=f"{derived} is {measured.size_bytes} bytes",
                    recommendation=vocab.RECOMMENDATION_DELETE,
                    confidence=vocab.CONFIDENCE_HIGH,
                    rationale="Regenerable Xcode build artifacts",
                    action_on_approval=f"rm -rf {shlex.quote(derived)}/*",
                    section=SECTION,
                    os=environment.os_name,
                    classification=vocab.CLASSIFICATION_SAFE_MECHANICAL,
                    reclaim_bytes=measured.size_bytes,
                    precondition="process_stopped:Xcode",
                )
            )
    snapshots, tmutil_ran = posix.tmutil_snapshot_count(runner)
    if tmutil_ran and snapshots > TIME_MACHINE_SNAPSHOT_THRESHOLD:
        findings.append(
            Finding(
                kind="macos_tm_snapshots",
                what=f"{snapshots} Time Machine local snapshots on /",
                path="/",
                evidence=f"tmutil listlocalsnapshots / returned {snapshots} snapshots",
                recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
                confidence=vocab.CONFIDENCE_MEDIUM,
                rationale="Local snapshots can be thinned if free space is tight",
                action_on_approval="sudo tmutil thinlocalsnapshots / 10000000000 4",
                section=SECTION,
                os=environment.os_name,
                classification=vocab.CLASSIFICATION_NEEDS_ELEVATION,
                reclaim_bytes=0,
                precondition=vocab.PRECONDITION_NONE,
            )
        )
    return SectionResult(tuple(findings), (), tuple(blocked))


def run(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult] = run_bounded,
    measure: Callable[..., TreeMeasure] = measure_tree,
    directory_exists: Callable[[str], bool] | None = None,
    max_depth: int = 1,
    skip_elevated: bool = False,
) -> SectionResult:
    """Probe every disk and cache check for the injected operating system."""
    if environment.os_name == vocab.OS_WINDOWS:
        from . import windows_disk

        return windows_disk.run(
            environment,
            runner=runner,
            measure=measure,
            directory_exists=directory_exists or _is_dir,
            max_depth=max_depth,
            skip_elevated=skip_elevated,
        )
    exists = directory_exists or _is_dir
    fragments = [
        disk_caches.probe_single_caches(
            environment, runner=runner, measure=measure, directory_exists=exists
        ),
        disk_caches.probe_unity_editors(
            environment, measure=measure, directory_exists=exists
        ),
        disk_caches.probe_browser_caches(
            environment, measure=measure, directory_exists=exists
        ),
    ]
    if environment.os_name == "linux":
        fragments.extend(
            (
                _linux_journal(environment, runner),
                _linux_package_caches(environment, measure, exists),
            )
        )
    elif environment.os_name == "macos":
        fragments.append(_macos_disks(environment, runner, measure, exists))
    temp = claude_temp.probe(environment, runner=runner, directory_exists=exists)
    fragments.append(
        SectionResult(
            temp.findings, temp.clean, temp.blocked, {"claude_temp": temp.raw}
        )
    )
    return merge_results(
        fragments, raw={"os": environment.os_name, "max_depth": int(max_depth)}
    )
