"""Unix and shared cache probes for the disk section."""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable
from pathlib import PurePosixPath, PureWindowsPath

from .. import findings as vocab
from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure
from ..proc import ProcResult
from . import SectionResult, merge_results
from .cache_specs import (
    BROWSER_CACHE_THRESHOLD,
    BROWSER_PROCEDURE,
    CACHE_SPECS,
    SINGLE_CACHE_ORDER,
    UNITY_EDITOR_BYTES_THRESHOLD,
    UNITY_EDITOR_COUNT_THRESHOLD,
    CacheSpec,
)
from .powershell import powershell_literal

SECTION = "disk"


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


def measure_blocked(path: str, measured: TreeMeasure) -> str:
    return f"could not measure {path}: {measured.error}"


def truncated_blocked(path: str, measured: TreeMeasure) -> str:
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
) -> SectionResult:
    spec = CACHE_SPECS[kind]
    resolution = locations.resolve(
        kind, environment, runner=runner, directory_exists=exists
    )
    if not resolution.applicable:
        return SectionResult()
    if resolution.status == "blocked":
        return SectionResult(blocked=(resolution.failure_text(),))
    if resolution.status == "absent" or resolution.path is None:
        return SectionResult()
    path = resolution.path
    measured = measure(path)
    if not measured.usable:
        return SectionResult(blocked=(measure_blocked(path, measured),))
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    if measured.truncated:
        blocked.append(truncated_blocked(path, measured))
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
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked))


def probe_single_caches(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult],
    measure: Callable[..., TreeMeasure],
    directory_exists: Callable[[str], bool],
) -> SectionResult:
    """Measure every applicable single-directory cache for ``environment``."""
    fragments = [
        _probe_single_cache(kind, environment, runner, measure, directory_exists)
        for kind in SINGLE_CACHE_ORDER
        if locations.CACHE_LOCATIONS[kind].candidates(environment.os_name) is not None
    ]
    return merge_results(fragments)


def probe_unity_editors(
    environment: locations.Environment,
    *,
    measure: Callable[..., TreeMeasure],
    directory_exists: Callable[[str], bool],
) -> SectionResult:
    """Report when Unity Editor installs exceed both count and size thresholds."""
    resolution = locations.resolve(
        "unity_multiple_editors", environment, directory_exists=directory_exists
    )
    if resolution.status == "blocked":
        return SectionResult(blocked=(resolution.failure_text(),))
    if not resolution.applicable or resolution.path is None:
        return SectionResult()
    root = resolution.path
    editors: list[tuple[str, int]] = []
    blocked: list[str] = []
    total = 0
    try:
        names = sorted(_list_dirs(root))
    except OSError as exc:
        return SectionResult(
            blocked=(f"could not enumerate Unity Editors under {root}: {exc}",)
        )
    flavour = (
        PureWindowsPath if environment.os_name == vocab.OS_WINDOWS else PurePosixPath
    )
    for name in names:
        editor_path = str(flavour(root, name))
        measured = measure(editor_path)
        if not measured.usable:
            blocked.append(measure_blocked(editor_path, measured))
            continue
        editors.append((name, measured.size_bytes))
        total += measured.size_bytes
    findings: list[Finding] = []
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
                evidence=f"{len(editors)} versions under {root} totalling {human}",
                recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
                confidence=vocab.CONFIDENCE_MEDIUM,
                rationale=(
                    "Superseded Unity Editor versions can be uninstalled via "
                    "Unity Hub after checking ProjectVersion.txt across repos"
                ),
                action_on_approval="Uninstall unused Unity Editor versions in Unity Hub",
                section=SECTION,
                os=environment.os_name,
                classification=vocab.CLASSIFICATION_NEEDS_JUDGMENT,
                reclaim_bytes=0,
                precondition="process_stopped:Unity",
            )
        )
    return SectionResult(tuple(findings), (), tuple(blocked))


def _collect_browser_leaves(
    browser: str,
    display: str,
    environment: locations.Environment,
    measure: Callable[..., TreeMeasure],
    exists: Callable[[str], bool],
) -> tuple[list[tuple[str, str, int]], int, list[str]]:
    roots = locations.browser_profile_roots(
        browser, environment, directory_exists=exists
    )
    flavour = (
        PureWindowsPath if environment.os_name == vocab.OS_WINDOWS else PurePosixPath
    )
    leaves: list[tuple[str, str, int]] = []
    blocked: list[str] = []
    total = 0
    for root in roots:
        for profile in _profile_names(root):
            profile_path = str(flavour(root, profile))
            for leaf in locations.BROWSER_CACHE_LEAVES:
                leaf_path = str(flavour(profile_path, leaf))
                if not exists(leaf_path):
                    continue
                measured = measure(leaf_path)
                if not measured.usable:
                    blocked.append(measure_blocked(leaf_path, measured))
                    continue
                if measured.size_bytes > 0:
                    leaves.append(
                        (f"{display} {profile}/{leaf}", leaf_path, measured.size_bytes)
                    )
                    total += measured.size_bytes
    return leaves, total, blocked


def probe_browser_caches(
    environment: locations.Environment,
    *,
    measure: Callable[..., TreeMeasure],
    directory_exists: Callable[[str], bool],
) -> SectionResult:
    """Measure Chrome and Edge cache subdirectories across profiles."""
    findings: list[Finding] = []
    blocked: list[str] = []
    for browser, procedure in BROWSER_PROCEDURE.items():
        display = "Chrome" if browser == "chrome" else "Edge"
        leaves, total, leaf_blocked = _collect_browser_leaves(
            browser, display, environment, measure, directory_exists
        )
        blocked.extend(leaf_blocked)
        if total < BROWSER_CACHE_THRESHOLD:
            continue
        for label, leaf_path, size in leaves:
            action = (
                f"Remove-Item -LiteralPath {powershell_literal(leaf_path)} "
                "-Recurse -Force"
                if environment.os_name == vocab.OS_WINDOWS
                else f"rm -rf {shlex.quote(leaf_path)}"
            )
            findings.append(
                Finding(
                    kind="browser_cache_subdir",
                    what=f"{label} ({format_bytes(size)})",
                    path=leaf_path,
                    evidence=f"{leaf_path}: {format_bytes(size)}",
                    recommendation=vocab.RECOMMENDATION_DELETE,
                    confidence=vocab.CONFIDENCE_HIGH,
                    rationale=(
                        "Browser HTTP/script/GPU caches are regenerable when "
                        "browser is closed"
                    ),
                    action_on_approval=action,
                    section=SECTION,
                    os=environment.os_name,
                    classification=vocab.CLASSIFICATION_SAFE_MECHANICAL,
                    reclaim_bytes=size,
                    precondition=f"process_stopped:{procedure}",
                )
            )
    return SectionResult(tuple(findings), (), tuple(blocked))
