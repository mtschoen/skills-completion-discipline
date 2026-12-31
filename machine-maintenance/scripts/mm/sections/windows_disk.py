"""Windows disk census and cache findings."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import PureWindowsPath

from .. import findings as vocab
from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure, measure_tree
from ..osprobes.win import (
    FIXED_DRIVE_TYPES,
    ProbeError,
    RegistryMissing,
    WindowsProbes,
)
from ..proc import ProcResult, run_bounded
from . import (
    SectionResult,
    claude_temp,
    disk_caches,
    merge_results,
    windows_disk_caches,
    windows_temp,
)
from .powershell import powershell_literal

SECTION = "disk"


def _is_dir(path: str) -> bool:
    return os.path.isdir(path)


def _is_file(path: str) -> bool:
    return os.path.isfile(path)


def _list_dir(path: str):
    return list(os.scandir(path))


def _vhdx(environment, exists, list_dir, is_file) -> SectionResult:
    root = str(PureWindowsPath(environment.variables.get("LOCALAPPDATA", "")))
    rows: list[dict[str, object]] = []
    blocked: list[str] = []

    def walk(path: str, depth: int) -> None:
        try:
            children = list(list_dir(path))
        except OSError as exc:
            blocked.append(f"Could not enumerate {path}: {exc}")
            return
        for child in children:
            if child.is_dir() and depth:
                walk(child.path, depth - 1)
            elif child.name.lower().endswith(".vhdx") and is_file(child.path):
                try:
                    size = child.stat().st_size
                except OSError as exc:
                    blocked.append(f"Could not inspect {child.path}: {exc}")
                    continue
                rows.append(
                    {
                        "path": child.path,
                        "bytes": size,
                        "size_human": format_bytes(size),
                    }
                )

    packages = str(PureWindowsPath(root, "Packages"))
    if exists(packages):
        try:
            for package in list_dir(packages):
                local_state = str(PureWindowsPath(package.path, "LocalState"))
                if package.is_dir() and exists(local_state):
                    walk(local_state, 0)
        except OSError as exc:
            blocked.append(f"Could not enumerate {packages}: {exc}")
    for name in ("Docker", "wsl"):
        path = str(PureWindowsPath(root, name))
        if exists(path):
            walk(path, 3)
    return SectionResult(blocked=tuple(blocked), raw={"vhdx_files": rows})


def _storage_sense(probes: WindowsProbes) -> SectionResult:
    path = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy"
    try:
        values = probes.registry_values(
            "HKCU",
            r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy",
        )
    except RegistryMissing:
        absent = {"present": False, "enabled": False, "temp_cleanup": False}
        return SectionResult(raw={"storage_sense": absent})
    except ProbeError as exc:
        unknown = {"present": None, "enabled": None, "temp_cleanup": None}
        return SectionResult(blocked=(str(exc),), raw={"storage_sense": unknown})
    policy = {
        "present": True,
        "enabled": values.get("01") == 1,
        "temp_cleanup": values.get("04") == 1,
    }
    if policy["enabled"] and policy["temp_cleanup"]:
        return SectionResult(
            findings=(
                Finding(
                    kind="storage_sense_temp_enabled",
                    what="Storage Sense automatic %TEMP% deletion is enabled",
                    path=path,
                    evidence="StoragePolicy 01=1 (enabled) and 04=1 (delete temp files)",
                    recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
                    confidence=vocab.CONFIDENCE_HIGH,
                    rationale="Storage Sense Temp cleanup can silently delete scratch git clones or worktrees",
                    action_on_approval=f"Set-ItemProperty -LiteralPath {powershell_literal(path)} -Name '04' -Value 0",
                    section=SECTION,
                    os=vocab.OS_WINDOWS,
                    classification=vocab.CLASSIFICATION_NEEDS_JUDGMENT,
                ),
            ),
            raw={"storage_sense": policy},
        )
    return SectionResult(
        clean=("Storage Sense Temp auto-delete is off or policy absent",),
        raw={"storage_sense": policy},
    )


def _downloads(environment, measure, exists, list_dir) -> SectionResult:
    path = str(PureWindowsPath(environment.home, "Downloads"))
    if not exists(path):
        return SectionResult(raw={"downloads_bytes": 0, "downloads_top": []})
    measured = measure(path, timeout_seconds=4)
    if not measured.usable:
        return SectionResult(
            blocked=(disk_caches.measure_blocked(path, measured),),
            raw={"downloads_bytes": 0, "downloads_top": []},
        )
    try:
        files = [entry for entry in list_dir(path) if entry.is_file()]
        files.sort(key=lambda entry: entry.stat().st_size, reverse=True)
        top = [
            {
                "name": entry.name,
                "bytes": entry.stat().st_size,
                "size_human": format_bytes(entry.stat().st_size),
                "mtime": datetime.fromtimestamp(
                    entry.stat().st_mtime, timezone.utc
                ).isoformat(),
            }
            for entry in files[:15]
        ]
    except OSError as exc:
        return SectionResult(
            blocked=(f"Could not enumerate {path}: {exc}",),
            raw={"downloads_bytes": measured.size_bytes, "downloads_top": []},
        )
    findings: list[Finding] = []
    if measured.size_bytes >= 2 * 1024**3:
        findings.append(
            Finding(
                kind="downloads_large",
                what=f"Downloads folder is {format_bytes(measured.size_bytes)}",
                path=path,
                evidence=f"{measured.file_count} files in {path} ({format_bytes(measured.size_bytes)})",
                recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
                confidence=vocab.CONFIDENCE_MEDIUM,
                rationale="Old installers, archives, and ISOs in Downloads require owner review",
                action_on_approval=f"Review top files in {path}",
                section=SECTION,
                os=vocab.OS_WINDOWS,
                classification=vocab.CLASSIFICATION_NEEDS_JUDGMENT,
            )
        )
    return SectionResult(
        findings=tuple(findings),
        raw={"downloads_bytes": measured.size_bytes, "downloads_top": top},
    )


def _pagefiles(probes: WindowsProbes) -> SectionResult:
    try:
        pagefiles: list[dict[str, object]] | None = [
            {
                "name": row.get("Name"),
                "allocated_mb": row.get("AllocatedBaseSize"),
                "peak_mb": row.get("PeakUsage"),
            }
            for row in probes.query("pagefiles")
        ]
    except ProbeError as exc:
        return SectionResult(blocked=(str(exc),), raw={"pagefiles": None})
    return SectionResult(raw={"pagefiles": pagefiles})


def _dism(probes: WindowsProbes, skip_elevated: bool) -> SectionResult:
    if skip_elevated or not probes.is_elevated():
        return SectionResult(
            blocked=(
                "DISM component store analysis skipped (requires elevation): run `dism /Online /Cleanup-Image /AnalyzeComponentStore`",
            ),
            raw={"dism_cleanup_recommended": None},
        )
    result = probes.command(
        ("dism.exe", "/Online", "/Cleanup-Image", "/AnalyzeComponentStore"), timeout=60
    )
    if not result.ok:
        detail = result.error or result.stderr or result.stdout
        return SectionResult(
            blocked=(
                f"DISM AnalyzeComponentStore failed (exit {result.exit_code}): {detail}",
            ),
            raw={"dism_cleanup_recommended": None},
        )
    if re.search(r"Component Store Cleanup Recommended\s*:\s*Yes", result.stdout):
        return SectionResult(
            findings=(
                Finding(
                    kind="dism_component_store",
                    what="WinSxS component store cleanup recommended by DISM",
                    path=r"C:\Windows\WinSxS",
                    evidence="DISM AnalyzeComponentStore reported Cleanup Recommended: Yes",
                    recommendation=vocab.RECOMMENDATION_DELETE,
                    confidence=vocab.CONFIDENCE_HIGH,
                    rationale="Reclaims superseded WinSxS component packages",
                    action_on_approval="dism /Online /Cleanup-Image /StartComponentCleanup",
                    section=SECTION,
                    os=vocab.OS_WINDOWS,
                    classification=vocab.CLASSIFICATION_NEEDS_ELEVATION,
                ),
            ),
            raw={"dism_cleanup_recommended": True},
        )
    if re.search(r"Component Store Cleanup Recommended\s*:\s*No", result.stdout):
        return SectionResult(
            clean=("WinSxS component store analyze clean",),
            raw={"dism_cleanup_recommended": False},
        )
    return SectionResult(
        blocked=(
            f"DISM AnalyzeComponentStore returned unrecognized output: {result.stdout}",
        ),
        raw={"dism_cleanup_recommended": None},
    )


def _other_drives(probes: WindowsProbes, measure, list_dir) -> SectionResult:
    other_drives: list[dict[str, object]] = []
    blocked: list[str] = []
    try:
        volumes = probes.query("volumes")
    except ProbeError as exc:
        return SectionResult(blocked=(str(exc),), raw={"other_drives": other_drives})
    for volume in volumes:
        letter = volume.get("DriveLetter")
        if (
            not letter
            or letter == "C"
            or volume.get("DriveType") not in FIXED_DRIVE_TYPES
        ):
            continue
        root = f"{letter}:\\"
        try:
            children = list(list_dir(root))[:40]
        except OSError as exc:
            blocked.append(f"Could not enumerate {root}: {exc}")
            continue
        for child in children:
            if not re.search(
                r"temp|cache|backup|archive|old|dump|models", child.name, re.IGNORECASE
            ):
                continue
            measured = measure(child.path, timeout_seconds=3)
            if measured.usable:
                other_drives.append(
                    {
                        "drive": letter,
                        "path": child.path,
                        "bytes": measured.size_bytes,
                        "size_human": format_bytes(measured.size_bytes),
                    }
                )
            else:
                blocked.append(disk_caches.measure_blocked(child.path, measured))
    return SectionResult(blocked=tuple(blocked), raw={"other_drives": other_drives})


def run(
    environment: locations.Environment,
    *,
    probes: WindowsProbes | None = None,
    runner: Callable[..., ProcResult] = run_bounded,
    measure: Callable[..., TreeMeasure] = measure_tree,
    directory_exists: Callable[[str], bool] = _is_dir,
    file_exists: Callable[[str], bool] = _is_file,
    list_dir: Callable[[str], list] = _list_dir,
    max_depth: int = 1,
    skip_elevated: bool = False,
) -> SectionResult:
    """Probe every Windows disk and cache check."""
    del max_depth
    native = probes or WindowsProbes(runner=runner)
    fragments = [
        windows_disk_caches.probe_caches(
            environment,
            runner=runner,
            measure=measure,
            directory_exists=directory_exists,
        ),
        windows_temp.probe(
            environment,
            measure=measure,
            directory_exists=directory_exists,
            list_dir=list_dir,
        ),
        windows_disk_caches.probe_unity_editors(
            environment,
            measure=measure,
            directory_exists=directory_exists,
            list_dir=list_dir,
        ),
        disk_caches.probe_browser_caches(
            environment, measure=measure, directory_exists=directory_exists
        ),
        _vhdx(environment, directory_exists, list_dir, file_exists),
        _storage_sense(native),
        _downloads(environment, measure, directory_exists, list_dir),
        _pagefiles(native),
        _dism(native, skip_elevated),
        _other_drives(native, measure, list_dir),
    ]
    temp = claude_temp.probe(
        environment,
        runner=runner,
        directory_exists=directory_exists,
        processes=lambda: [
            str(row.get("CommandLine") or "") for row in native.query("processes")
        ],
    )
    fragments.append(
        SectionResult(
            temp.findings, temp.clean, temp.blocked, {"claude_temp": temp.raw}
        )
    )
    return merge_results(fragments)
