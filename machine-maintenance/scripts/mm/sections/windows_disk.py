"""Windows disk census and cache findings."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import PureWindowsPath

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
from . import SectionResult, claude_temp
from .cache_specs import (
    CACHE_SPECS,
    MEGABYTE,
    SINGLE_CACHE_ORDER,
    UNITY_EDITOR_BYTES_THRESHOLD,
    UNITY_EDITOR_COUNT_THRESHOLD,
)
from .disk import _probe_browser_caches
from .powershell import powershell_literal

SECTION = "disk"
WINDOWS_CACHE_ORDER = (*SINGLE_CACHE_ORDER, "cache_nvidia_dxcache", "cache_d3dscache")
EXTRA_SPECS = {
    "cache_nvidia_dxcache": replace(
        CACHE_SPECS["cache_nvidia_glcache"],
        name="NVIDIA DXCache",
        rationale="DirectX compiled shader cache; shaders recompile on launch",
    ),
    "cache_d3dscache": replace(
        CACHE_SPECS["cache_nvidia_glcache"],
        name="D3DSCache",
        rationale="Direct3D shader cache",
    ),
}


def _is_dir(path: str) -> bool:
    return os.path.isdir(path)


def _is_file(path: str) -> bool:
    return os.path.isfile(path)


def _list_dir(path: str):
    return list(os.scandir(path))


def _remove_command(path: str) -> str:
    return f"Remove-Item -LiteralPath {powershell_literal(path)} -Recurse -Force"


def _cache_census(environment, runner, measure, exists):
    findings, clean, blocked, rows = [], [], [], []
    for kind in WINDOWS_CACHE_ORDER:
        spec = EXTRA_SPECS.get(kind, CACHE_SPECS.get(kind))
        if spec is None:
            continue
        resolution = locations.resolve(
            kind, environment, runner=runner, directory_exists=exists
        )
        if not resolution.applicable:
            continue
        if resolution.status == "blocked":
            blocked.append(resolution.failure_text())
            continue
        if resolution.path is None:
            continue
        measured = measure(resolution.path, timeout_seconds=6)
        if not measured.usable:
            blocked.append(f"could not measure {resolution.path}: {measured.error}")
            continue
        rows.append(
            {
                "name": spec.name,
                "path": resolution.path,
                "bytes": measured.size_bytes,
                "size_human": format_bytes(measured.size_bytes),
                "file_count": measured.file_count,
                "newest_mtime": measured.newest_mtime,
                "truncated": measured.truncated,
            }
        )
        if measured.truncated:
            blocked.append(
                f"Disk measurement capped at timeout/file limit for {resolution.path} "
                f"(partial: {format_bytes(measured.size_bytes)})"
            )
        if measured.size_bytes >= spec.threshold:
            action = spec.action.format(path=resolution.path)
            if action.startswith("rm -rf"):
                action = _remove_command(resolution.path)
            findings.append(
                Finding(
                    kind=kind,
                    what=f"{spec.name} ({format_bytes(measured.size_bytes)})",
                    path=resolution.path,
                    evidence=(
                        f"{resolution.path}: {format_bytes(measured.size_bytes)} across "
                        f"{measured.file_count} files (newest: {measured.newest_mtime}); "
                        f"{resolution.evidence_tag}"
                    ),
                    recommendation=spec.recommendation,
                    confidence=spec.confidence,
                    rationale=spec.rationale,
                    action_on_approval=action,
                    section=SECTION,
                    os="windows",
                    classification=spec.classification,
                    reclaim_bytes=measured.size_bytes,
                    precondition=spec.precondition,
                )
            )
        elif not measured.truncated:
            clean.append(
                f"{spec.name} under threshold ({format_bytes(measured.size_bytes)})"
            )
    return findings, clean, blocked, rows


def _temp(environment, measure, exists, list_dir):
    findings, blocked, rows = [], [], []
    root = str(PureWindowsPath(environment.variables.get("LOCALAPPDATA", ""), "Temp"))
    if not exists(root):
        return findings, blocked, rows
    pytest_bytes = pytest_count = 0
    try:
        children = list(list_dir(root))[:80]
    except OSError as exc:
        return [], [f"Could not enumerate {root}: {exc}"], rows
    for child in children:
        name = child.name
        if name.startswith("pytest-of-"):
            measured = measure(child.path, timeout_seconds=2)
            if not measured.usable:
                blocked.append(f"could not measure {child.path}: {measured.error}")
                continue
            pytest_bytes += measured.size_bytes
            pytest_count += 1
        elif child.is_dir() and name in (
            "opencode",
            "uv",
            "pip",
            "npm",
            "MSBuildTemp",
        ):
            measured = measure(child.path, timeout_seconds=3)
            if not measured.usable:
                blocked.append(f"could not measure {child.path}: {measured.error}")
                continue
            rows.append(
                {
                    "name": name,
                    "path": child.path,
                    "bytes": measured.size_bytes,
                    "file_count": measured.file_count,
                }
            )
            if name == "opencode" and measured.size_bytes >= 100 * MEGABYTE:
                findings.append(
                    Finding(
                        kind="temp_opencode_diag",
                        what=f"Temp opencode diagnostic artifacts ({format_bytes(measured.size_bytes)})",
                        path=child.path,
                        evidence=f"{child.path}: {format_bytes(measured.size_bytes)}",
                        recommendation="needs_human_judgment",
                        confidence="high",
                        rationale="Diagnostic DB/scratch copies in Temp require owner review",
                        action_on_approval=f"Inspect {child.path} and remove spent diagnostic copies",
                        section=SECTION,
                        os="windows",
                        classification="needs-judgment",
                        reclaim_bytes=measured.size_bytes,
                    )
                )
    if pytest_bytes >= 50 * MEGABYTE:
        findings.append(
            Finding(
                kind="temp_pytest_dirs",
                what=f"Temp pytest-of-* directories ({format_bytes(pytest_bytes)})",
                path=root,
                evidence=f"{pytest_count} pytest-of-* directories in {root} totalling {format_bytes(pytest_bytes)}",
                recommendation="needs_human_judgment",
                confidence="high",
                rationale="Leftover pytest temporary directories",
                action_on_approval=f"Get-ChildItem -LiteralPath {powershell_literal(root)} -Filter 'pytest-of-*' -Directory | Remove-Item -Recurse -Force",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
                reclaim_bytes=pytest_bytes,
                precondition="process_stopped:pytest",
            )
        )
    return findings, blocked, rows


def _vhdx(environment, exists, list_dir, is_file):
    root = str(PureWindowsPath(environment.variables.get("LOCALAPPDATA", "")))
    rows, blocked = [], []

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
    return rows, blocked


def _storage_sense(probes):
    path = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy"
    try:
        values = probes.registry_values(
            "HKCU",
            r"Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy",
        )
    except RegistryMissing:
        return [], [], [], {"present": False, "enabled": False, "temp_cleanup": False}
    except ProbeError as exc:
        return (
            [],
            [],
            [str(exc)],
            {"present": None, "enabled": None, "temp_cleanup": None},
        )
    raw = {
        "present": True,
        "enabled": values.get("01") == 1,
        "temp_cleanup": values.get("04") == 1,
    }
    if raw["enabled"] and raw["temp_cleanup"]:
        return (
            [
                Finding(
                    kind="storage_sense_temp_enabled",
                    what="Storage Sense automatic %TEMP% deletion is enabled",
                    path=path,
                    evidence="StoragePolicy 01=1 (enabled) and 04=1 (delete temp files)",
                    recommendation="needs_human_judgment",
                    confidence="high",
                    rationale="Storage Sense Temp cleanup can silently delete scratch git clones or worktrees",
                    action_on_approval=f"Set-ItemProperty -LiteralPath {powershell_literal(path)} -Name '04' -Value 0",
                    section=SECTION,
                    os="windows",
                    classification="needs-judgment",
                )
            ],
            [],
            [],
            raw,
        )
    return [], ["Storage Sense Temp auto-delete is off or policy absent"], [], raw


def _downloads(environment, measure, exists, list_dir):
    path = str(PureWindowsPath(environment.home, "Downloads"))
    if not exists(path):
        return [], [], 0, []
    measured = measure(path, timeout_seconds=4)
    if not measured.usable:
        return [], [f"could not measure {path}: {measured.error}"], 0, []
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
        return [], [f"Could not enumerate {path}: {exc}"], measured.size_bytes, []
    findings = []
    if measured.size_bytes >= 2 * 1024**3:
        findings.append(
            Finding(
                kind="downloads_large",
                what=f"Downloads folder is {format_bytes(measured.size_bytes)}",
                path=path,
                evidence=f"{measured.file_count} files in {path} ({format_bytes(measured.size_bytes)})",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Old installers, archives, and ISOs in Downloads require owner review",
                action_on_approval=f"Review top files in {path}",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    return findings, [], measured.size_bytes, top


def _unity_census(environment, measure, exists, list_dir):
    resolution = locations.resolve(
        "unity_multiple_editors", environment, directory_exists=exists
    )
    if resolution.status == "blocked":
        return [], [resolution.failure_text()], []
    if resolution.path is None:
        return [], [], []
    rows, blocked = [], []
    total = 0
    try:
        children = [entry for entry in list_dir(resolution.path) if entry.is_dir()]
    except OSError as exc:
        return (
            [],
            [f"could not enumerate Unity Editors under {resolution.path}: {exc}"],
            [],
        )
    for entry in sorted(children, key=lambda item: item.name):
        measured = measure(entry.path, timeout_seconds=3)
        if not measured.usable:
            blocked.append(f"could not measure {entry.path}: {measured.error}")
            continue
        total += measured.size_bytes
        rows.append(
            {
                "version": entry.name,
                "path": entry.path,
                "bytes": measured.size_bytes,
                "size_human": format_bytes(measured.size_bytes),
            }
        )
    findings = []
    if (
        len(rows) > UNITY_EDITOR_COUNT_THRESHOLD
        and total >= UNITY_EDITOR_BYTES_THRESHOLD
    ):
        findings.append(
            Finding(
                kind="unity_multiple_editors",
                what=f"{len(rows)} Unity Editor installs ({format_bytes(total)})",
                path=resolution.path,
                evidence=f"{len(rows)} versions under {resolution.path} totalling {format_bytes(total)}",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Superseded Unity Editor versions can be uninstalled after checking projects",
                action_on_approval="Uninstall unused Unity Editor versions in Unity Hub",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
                precondition="process_stopped:Unity",
            )
        )
    return findings, blocked, rows


def _dism(probes, skip_elevated):
    if skip_elevated or not probes.is_elevated():
        return (
            [],
            [],
            [
                "DISM component store analysis skipped (requires elevation): run `dism /Online /Cleanup-Image /AnalyzeComponentStore`"
            ],
            None,
        )
    result = probes.command(
        ("dism.exe", "/Online", "/Cleanup-Image", "/AnalyzeComponentStore"), timeout=60
    )
    if not result.ok:
        detail = result.error or result.stderr or result.stdout
        return (
            [],
            [],
            [f"DISM AnalyzeComponentStore failed (exit {result.exit_code}): {detail}"],
            None,
        )
    if re.search(r"Component Store Cleanup Recommended\s*:\s*Yes", result.stdout):
        return (
            [
                Finding(
                    kind="dism_component_store",
                    what="WinSxS component store cleanup recommended by DISM",
                    path=r"C:\Windows\WinSxS",
                    evidence="DISM AnalyzeComponentStore reported Cleanup Recommended: Yes",
                    recommendation="delete",
                    confidence="high",
                    rationale="Reclaims superseded WinSxS component packages",
                    action_on_approval="dism /Online /Cleanup-Image /StartComponentCleanup",
                    section=SECTION,
                    os="windows",
                    classification="needs-elevation",
                )
            ],
            [],
            [],
            True,
        )
    if re.search(r"Component Store Cleanup Recommended\s*:\s*No", result.stdout):
        return [], ["WinSxS component store analyze clean"], [], False
    return (
        [],
        [],
        [f"DISM AnalyzeComponentStore returned unrecognized output: {result.stdout}"],
        None,
    )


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
    native = probes or WindowsProbes(runner=runner)
    findings, clean, blocked, caches = _cache_census(
        environment, runner, measure, directory_exists
    )
    found, failed, temp_children = _temp(
        environment, measure, directory_exists, list_dir
    )
    findings += found
    blocked += failed
    found, failed, unity_editors = _unity_census(
        environment, measure, directory_exists, list_dir
    )
    findings += found
    blocked += failed
    found, _, failed = _probe_browser_caches(environment, measure, directory_exists)
    findings += found
    blocked += failed
    vhdx_files, failed = _vhdx(environment, directory_exists, list_dir, file_exists)
    blocked += failed
    found, clean_lines, failed, storage = _storage_sense(native)
    findings += found
    clean += clean_lines
    blocked += failed
    found, failed, downloads_bytes, downloads_top = _downloads(
        environment, measure, directory_exists, list_dir
    )
    findings += found
    blocked += failed
    try:
        pagefiles = [
            {
                "name": row.get("Name"),
                "allocated_mb": row.get("AllocatedBaseSize"),
                "peak_mb": row.get("PeakUsage"),
            }
            for row in native.query("pagefiles")
        ]
    except ProbeError as exc:
        pagefiles = None
        blocked.append(str(exc))
    found, clean_lines, failed, dism = _dism(native, skip_elevated)
    findings += found
    clean += clean_lines
    blocked += failed
    other_drives = []
    try:
        volumes = native.query("volumes")
    except ProbeError as exc:
        volumes = []
        blocked.append(str(exc))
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
            if re.search(
                r"temp|cache|backup|archive|old|dump|models", child.name, re.IGNORECASE
            ):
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
                    blocked.append(f"could not measure {child.path}: {measured.error}")
    temp = claude_temp.probe(
        environment,
        runner=runner,
        directory_exists=directory_exists,
        processes=lambda: [
            str(row.get("CommandLine") or "") for row in native.query("processes")
        ],
    )
    findings += temp.findings
    clean += temp.clean
    blocked += temp.blocked
    raw = {
        "claude_temp": temp.raw,
        "caches": caches,
        "temp_children": temp_children,
        "vhdx_files": vhdx_files,
        "unity_editors": unity_editors,
        "storage_sense": storage,
        "downloads_bytes": downloads_bytes,
        "downloads_top": downloads_top,
        "pagefiles": pagefiles,
        "other_drives": other_drives,
        "dism_cleanup_recommended": dism,
    }
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
