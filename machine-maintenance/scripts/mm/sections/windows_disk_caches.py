"""Windows cache and Unity Editor probes for the disk section."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from .. import findings as vocab
from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure
from ..proc import ProcResult
from . import SectionResult
from .cache_specs import (
    CACHE_SPECS,
    SINGLE_CACHE_ORDER,
    UNITY_EDITOR_BYTES_THRESHOLD,
    UNITY_EDITOR_COUNT_THRESHOLD,
)
from .disk_caches import measure_blocked, truncated_blocked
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


def _remove_command(path: str) -> str:
    return f"Remove-Item -LiteralPath {powershell_literal(path)} -Recurse -Force"


def probe_caches(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult],
    measure: Callable[..., TreeMeasure],
    directory_exists: Callable[[str], bool],
) -> SectionResult:
    """Measure every applicable Windows cache and emit the ``caches`` census."""
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    rows: list[dict[str, object]] = []
    for kind in WINDOWS_CACHE_ORDER:
        spec = EXTRA_SPECS.get(kind, CACHE_SPECS.get(kind))
        if spec is None:
            continue
        resolution = locations.resolve(
            kind, environment, runner=runner, directory_exists=directory_exists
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
            blocked.append(measure_blocked(resolution.path, measured))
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
            blocked.append(truncated_blocked(resolution.path, measured))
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
                    os=vocab.OS_WINDOWS,
                    classification=spec.classification,
                    reclaim_bytes=measured.size_bytes,
                    precondition=spec.precondition,
                )
            )
        elif not measured.truncated:
            clean.append(
                f"{spec.name} under threshold ({format_bytes(measured.size_bytes)})"
            )
    return SectionResult(
        tuple(findings), tuple(clean), tuple(blocked), {"caches": rows}
    )


def probe_unity_editors(
    environment: locations.Environment,
    *,
    measure: Callable[..., TreeMeasure],
    directory_exists: Callable[[str], bool],
    list_dir: Callable[[str], list],
) -> SectionResult:
    """Measure Windows Unity Editor installs and emit the ``unity_editors`` census."""
    resolution = locations.resolve(
        "unity_multiple_editors", environment, directory_exists=directory_exists
    )
    if resolution.status == "blocked":
        return SectionResult(
            blocked=(resolution.failure_text(),), raw={"unity_editors": []}
        )
    if resolution.path is None:
        return SectionResult(raw={"unity_editors": []})
    rows: list[dict[str, object]] = []
    blocked: list[str] = []
    total = 0
    try:
        children = [entry for entry in list_dir(resolution.path) if entry.is_dir()]
    except OSError as exc:
        return SectionResult(
            blocked=(
                f"could not enumerate Unity Editors under {resolution.path}: {exc}",
            ),
            raw={"unity_editors": []},
        )
    for entry in sorted(children, key=lambda item: item.name):
        measured = measure(entry.path, timeout_seconds=3)
        if not measured.usable:
            blocked.append(measure_blocked(entry.path, measured))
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
    findings: list[Finding] = []
    if (
        len(rows) > UNITY_EDITOR_COUNT_THRESHOLD
        and total >= UNITY_EDITOR_BYTES_THRESHOLD
    ):
        findings.append(
            Finding(
                kind="unity_multiple_editors",
                what=f"{len(rows)} Unity Editor installs ({format_bytes(total)})",
                path=resolution.path,
                evidence=(
                    f"{len(rows)} versions under {resolution.path} totalling "
                    f"{format_bytes(total)}"
                ),
                recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
                confidence=vocab.CONFIDENCE_MEDIUM,
                rationale=(
                    "Superseded Unity Editor versions can be uninstalled after "
                    "checking projects"
                ),
                action_on_approval="Uninstall unused Unity Editor versions in Unity Hub",
                section=SECTION,
                os=vocab.OS_WINDOWS,
                classification=vocab.CLASSIFICATION_NEEDS_JUDGMENT,
                precondition="process_stopped:Unity",
            )
        )
    return SectionResult(tuple(findings), (), tuple(blocked), {"unity_editors": rows})
