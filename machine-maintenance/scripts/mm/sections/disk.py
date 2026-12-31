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

import os
import shlex
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath

from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure, measure_tree
from ..osprobes import posix
from ..proc import ProcResult, run_bounded
from . import SectionResult, claude_temp
from .cache_specs import (
    BROWSER_CACHE_THRESHOLD,
    BROWSER_PROCEDURE,
    CACHE_SPECS,
    MEGABYTE,
    SINGLE_CACHE_ORDER,
    UNITY_EDITOR_BYTES_THRESHOLD,
    UNITY_EDITOR_COUNT_THRESHOLD,
    CacheSpec,
)
from .powershell import powershell_literal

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


def _list_dirs(root: str) -> list[str]:
    """Sorted immediate subdirectory names of ``root``."""
    return sorted(
        name for name in os.listdir(root) if os.path.isdir(os.path.join(root, name))
    )


def _profile_names(root: str) -> list[str]:
    """Chromium profile directory names: ``Default`` and ``Profile *``."""
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return sorted(
        name
        for name in names
        if (name == "Default" or name.startswith("Profile "))
        and os.path.isdir(os.path.join(root, name))
    )


def _over(spec: CacheSpec, size: int) -> bool:
    return size > spec.threshold if spec.strict else size >= spec.threshold


def _evidence(spec: CacheSpec, path: str, measured: TreeMeasure) -> str:
    if spec.human:
        return (
            f"{path}: {format_bytes(measured.size_bytes)} across "
            f"{measured.file_count} files (newest: {measured.newest_mtime})"
        )
    return f"{path} is {measured.size_bytes} bytes"


def _what(spec: CacheSpec, measured: TreeMeasure) -> str:
    if spec.human:
        return f"{spec.name} ({format_bytes(measured.size_bytes)})"
    return f"{spec.name} ({measured.size_bytes} bytes)"


def _clean_line(spec: CacheSpec, measured: TreeMeasure) -> str:
    if spec.human:
        return f"{spec.name} under threshold ({format_bytes(measured.size_bytes)})"
    return f"{spec.name} under threshold ({measured.size_bytes} bytes)"


def _measure_blocked(path: str, measured: TreeMeasure) -> str:
    return f"could not measure {path}: {measured.error}"


def _truncated_blocked(path: str, measured: TreeMeasure) -> str:
    return (
        f"Disk measurement capped at timeout/file limit for {path} "
        f"(partial: {format_bytes(measured.size_bytes)})"
    )


def _probe_single_cache(
    kind: str,
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> tuple[list[Finding], list[str], list[str]]:
    spec = CACHE_SPECS[kind]
    resolution = locations.resolve(
        kind, environment, runner=runner, directory_exists=exists
    )
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    if not resolution.applicable:
        return findings, clean, blocked
    if resolution.status == "blocked":
        blocked.append(resolution.failure_text())
        return findings, clean, blocked
    if resolution.status == "absent" or resolution.path is None:
        return findings, clean, blocked
    path = resolution.path
    measured = measure(path)
    if not measured.usable:
        blocked.append(_measure_blocked(path, measured))
        return findings, clean, blocked
    if measured.truncated:
        blocked.append(_truncated_blocked(path, measured))
    evidence = f"{_evidence(spec, path, measured)}; {resolution.evidence_tag}"
    if _over(spec, measured.size_bytes):
        findings.append(
            Finding(
                kind=kind,
                what=_what(spec, measured),
                path=path,
                evidence=evidence,
                recommendation=spec.recommendation,
                confidence=spec.confidence,
                rationale=spec.rationale,
                action_on_approval=spec.action.format(path=shlex.quote(path)),
                section=SECTION,
                os=environment.os_name,
                classification=spec.classification,
                reclaim_bytes=measured.size_bytes,
                precondition=spec.precondition,
            )
        )
    elif spec.clean and not measured.truncated:
        clean.append(_clean_line(spec, measured))
    return findings, clean, blocked


def _probe_unity_editors(
    environment: locations.Environment,
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> tuple[list[Finding], list[str], list[str]]:
    findings: list[Finding] = []
    blocked: list[str] = []
    resolution = locations.resolve(
        "unity_multiple_editors", environment, directory_exists=exists
    )
    if resolution.status == "blocked":
        blocked.append(resolution.failure_text())
        return findings, [], blocked
    if not resolution.applicable or resolution.path is None:
        return findings, [], blocked
    root = resolution.path
    editors: list[tuple[str, int]] = []
    total = 0
    try:
        names = sorted(_list_dirs(root))
    except OSError as exc:
        blocked.append(f"could not enumerate Unity Editors under {root}: {exc}")
        return findings, [], blocked
    for name in names:
        flavour = PureWindowsPath if environment.os_name == "windows" else PurePosixPath
        editor_path = str(flavour(root, name))
        measured = measure(editor_path)
        if not measured.usable:
            blocked.append(_measure_blocked(editor_path, measured))
            continue
        editors.append((name, measured.size_bytes))
        total += measured.size_bytes
    if (
        len(editors) > UNITY_EDITOR_COUNT_THRESHOLD
        and total >= UNITY_EDITOR_BYTES_THRESHOLD
    ):
        human = format_bytes(total)
        findings.append(
            Finding(
                kind="unity_multiple_editors",
                what=f"{len(editors)} Unity Editor installs ({human})",
                path=root,
                evidence=(f"{len(editors)} versions under {root} totalling {human}"),
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale=(
                    "Superseded Unity Editor versions can be uninstalled via "
                    "Unity Hub after checking ProjectVersion.txt across repos"
                ),
                action_on_approval="Uninstall unused Unity Editor versions in Unity Hub",
                section=SECTION,
                os=environment.os_name,
                classification="needs-judgment",
                reclaim_bytes=0,
                precondition="process_stopped:Unity",
            )
        )
    return findings, [], blocked


def _probe_browser_caches(
    environment: locations.Environment,
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> tuple[list[Finding], list[str], list[str]]:
    findings: list[Finding] = []
    blocked: list[str] = []
    for browser, procedure in BROWSER_PROCEDURE.items():
        display = "Chrome" if browser == "chrome" else "Edge"
        roots = locations.browser_profile_roots(
            browser, environment, directory_exists=exists
        )
        leaves: list[tuple[str, str, int]] = []
        total = 0
        for root in roots:
            for profile in _profile_names(root):
                flavour = (
                    PureWindowsPath
                    if environment.os_name == "windows"
                    else PurePosixPath
                )
                profile_path = str(flavour(root, profile))
                for leaf in locations.BROWSER_CACHE_LEAVES:
                    leaf_path = str(flavour(profile_path, leaf))
                    if not exists(leaf_path):
                        continue
                    measured = measure(leaf_path)
                    if not measured.usable:
                        blocked.append(_measure_blocked(leaf_path, measured))
                        continue
                    if measured.size_bytes > 0:
                        leaves.append(
                            (
                                f"{display} {profile}/{leaf}",
                                leaf_path,
                                measured.size_bytes,
                            )
                        )
                        total += measured.size_bytes
        if total >= BROWSER_CACHE_THRESHOLD:
            for label, leaf_path, size in leaves:
                findings.append(
                    Finding(
                        kind="browser_cache_subdir",
                        what=f"{label} ({format_bytes(size)})",
                        path=leaf_path,
                        evidence=f"{leaf_path}: {format_bytes(size)}",
                        recommendation="delete",
                        confidence="high",
                        rationale=(
                            "Browser HTTP/script/GPU caches are regenerable when "
                            "browser is closed"
                        ),
                        action_on_approval=(
                            f"Remove-Item -LiteralPath {powershell_literal(leaf_path)} "
                            "-Recurse -Force"
                            if environment.os_name == "windows"
                            else f"rm -rf {shlex.quote(leaf_path)}"
                        ),
                        section=SECTION,
                        os=environment.os_name,
                        classification="safe-mechanical",
                        reclaim_bytes=size,
                        precondition=f"process_stopped:{procedure}",
                    )
                )
    return findings, [], blocked


def _linux_journal_and_packages(
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> tuple[list[Finding], list[str], list[str]]:
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    output, journal_blocked = posix.journalctl_disk_usage(runner)
    if journal_blocked:
        blocked.append(journal_blocked)
    else:
        unit = posix.parse_journal_units(output)
        if unit is None:
            detail = output.replace("\n", "; ") or "empty output"
            blocked.append(
                f"journalctl --disk-usage returned unrecognized output: {detail}"
            )
        elif unit in ("G", "T", "P"):
            findings.append(
                Finding(
                    kind="linux_journal_vacuum",
                    what=f"systemd journal ({output})",
                    path="/var/log/journal",
                    evidence=output,
                    recommendation="delete",
                    confidence="high",
                    rationale=(
                        "Rotate active journal files first so vacuum can reclaim space"
                    ),
                    action_on_approval=(
                        "sudo journalctl --rotate && sudo journalctl --vacuum-size=500M"
                    ),
                    section=SECTION,
                    os=environment.os_name,
                    classification="needs-elevation",
                    reclaim_bytes=0,
                    precondition="none",
                )
            )
        else:
            clean.append(f"systemd journal usage acceptable ({output})")
    for package_cache in LINUX_PACKAGE_CACHES:
        if not exists(package_cache):
            continue
        measured = measure(package_cache)
        if not measured.usable:
            blocked.append(_measure_blocked(package_cache, measured))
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
                    recommendation="delete",
                    confidence="high",
                    rationale="OS package manager archive cache",
                    action_on_approval="sudo paccache -rk1 || sudo apt-get autoclean",
                    section=SECTION,
                    os=environment.os_name,
                    classification="needs-elevation",
                    reclaim_bytes=measured.size_bytes,
                    precondition="none",
                )
            )
    return findings, clean, blocked


def _macos_disks(
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> tuple[list[Finding], list[str], list[str]]:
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
                recommendation="delete",
                confidence="high",
                rationale="Stale Homebrew downloads and formula versions",
                action_on_approval="brew cleanup",
                section=SECTION,
                os=environment.os_name,
                classification="safe-mechanical",
                reclaim_bytes=0,
                precondition="none",
            )
        )
    derived = str(
        PurePosixPath(environment.home, "Library/Developer/Xcode/DerivedData")
    )
    if exists(derived):
        measured = measure(derived)
        if not measured.usable:
            blocked.append(_measure_blocked(derived, measured))
        elif measured.size_bytes > XCODE_DERIVEDDATA_THRESHOLD:
            findings.append(
                Finding(
                    kind="cache_xcode_deriveddata",
                    what=f"Xcode DerivedData ({measured.size_bytes} bytes)",
                    path=derived,
                    evidence=f"{derived} is {measured.size_bytes} bytes",
                    recommendation="delete",
                    confidence="high",
                    rationale="Regenerable Xcode build artifacts",
                    action_on_approval=f"rm -rf {shlex.quote(derived)}/*",
                    section=SECTION,
                    os=environment.os_name,
                    classification="safe-mechanical",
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
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Local snapshots can be thinned if free space is tight",
                action_on_approval="sudo tmutil thinlocalsnapshots / 10000000000 4",
                section=SECTION,
                os=environment.os_name,
                classification="needs-elevation",
                reclaim_bytes=0,
                precondition="none",
            )
        )
    return findings, [], blocked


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
    if environment.os_name == "windows":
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
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    for kind in SINGLE_CACHE_ORDER:
        if locations.CACHE_LOCATIONS[kind].candidates(environment.os_name) is None:
            continue
        found, clean_lines, blocked_lines = _probe_single_cache(
            kind, environment, runner, measure, exists
        )
        findings += found
        clean += clean_lines
        blocked += blocked_lines
    unity_findings, _, unity_blocked = _probe_unity_editors(
        environment, measure, exists
    )
    findings += unity_findings
    blocked += unity_blocked
    browser_findings, _, browser_blocked = _probe_browser_caches(
        environment, measure, exists
    )
    findings += browser_findings
    blocked += browser_blocked
    if environment.os_name == "linux":
        journal_findings, journal_clean, journal_blocked = _linux_journal_and_packages(
            environment, runner, measure, exists
        )
        findings += journal_findings
        clean += journal_clean
        blocked += journal_blocked
    elif environment.os_name == "macos":
        macos_findings, _, macos_blocked = _macos_disks(
            environment, runner, measure, exists
        )
        findings += macos_findings
        blocked += macos_blocked
    temp = claude_temp.probe(environment, runner=runner, directory_exists=exists)
    findings += temp.findings
    clean += temp.clean
    blocked += temp.blocked
    raw = {
        "os": environment.os_name,
        "max_depth": int(max_depth),
        "claude_temp": temp.raw,
    }
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=tuple(blocked), raw=raw
    )
