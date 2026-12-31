"""Windows ``%LOCALAPPDATA%\\Temp`` probe for the disk section."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PureWindowsPath

from .. import findings as vocab
from .. import locations
from ..findings import Finding, format_bytes
from ..measure import TreeMeasure
from . import SectionResult
from .cache_specs import MEGABYTE
from .disk_caches import measure_blocked
from .powershell import powershell_literal

SECTION = "disk"
NAMED_TEMP_DIRS = ("opencode", "uv", "pip", "npm", "MSBuildTemp")
OPENCODE_TEMP_THRESHOLD = 100 * MEGABYTE
PYTEST_TEMP_THRESHOLD = 50 * MEGABYTE


def _opencode_finding(path: str, size_bytes: int) -> Finding:
    return Finding(
        kind="temp_opencode_diag",
        what=f"Temp opencode diagnostic artifacts ({format_bytes(size_bytes)})",
        path=path,
        evidence=f"{path}: {format_bytes(size_bytes)}",
        recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
        confidence=vocab.CONFIDENCE_HIGH,
        rationale="Diagnostic DB/scratch copies in Temp require owner review",
        action_on_approval=f"Inspect {path} and remove spent diagnostic copies",
        section=SECTION,
        os=vocab.OS_WINDOWS,
        classification=vocab.CLASSIFICATION_NEEDS_JUDGMENT,
        reclaim_bytes=size_bytes,
    )


def _pytest_finding(root: str, count: int, size_bytes: int) -> Finding:
    return Finding(
        kind="temp_pytest_dirs",
        what=f"Temp pytest-of-* directories ({format_bytes(size_bytes)})",
        path=root,
        evidence=(
            f"{count} pytest-of-* directories in {root} totalling "
            f"{format_bytes(size_bytes)}"
        ),
        recommendation=vocab.RECOMMENDATION_NEEDS_HUMAN_JUDGMENT,
        confidence=vocab.CONFIDENCE_HIGH,
        rationale="Leftover pytest temporary directories",
        action_on_approval=(
            f"Get-ChildItem -LiteralPath {powershell_literal(root)} "
            "-Filter 'pytest-of-*' -Directory | Remove-Item -Recurse -Force"
        ),
        section=SECTION,
        os=vocab.OS_WINDOWS,
        classification=vocab.CLASSIFICATION_NEEDS_JUDGMENT,
        reclaim_bytes=size_bytes,
        precondition="process_stopped:pytest",
    )


def probe(
    environment: locations.Environment,
    *,
    measure: Callable[..., TreeMeasure],
    directory_exists: Callable[[str], bool],
    list_dir: Callable[[str], list],
) -> SectionResult:
    """Audit selected children of ``%LOCALAPPDATA%\\Temp``."""
    root = str(PureWindowsPath(environment.variables.get("LOCALAPPDATA", ""), "Temp"))
    if not directory_exists(root):
        return SectionResult(raw={"temp_children": []})
    try:
        children = list(list_dir(root))[:80]
    except OSError as exc:
        return SectionResult(
            blocked=(f"Could not enumerate {root}: {exc}",),
            raw={"temp_children": []},
        )
    findings: list[Finding] = []
    blocked: list[str] = []
    rows: list[dict[str, object]] = []
    pytest_bytes = 0
    pytest_count = 0
    for child in children:
        name = child.name
        if name.startswith("pytest-of-"):
            measured = measure(child.path, timeout_seconds=2)
            if not measured.usable:
                blocked.append(measure_blocked(child.path, measured))
                continue
            pytest_bytes += measured.size_bytes
            pytest_count += 1
        elif child.is_dir() and name in NAMED_TEMP_DIRS:
            measured = measure(child.path, timeout_seconds=3)
            if not measured.usable:
                blocked.append(measure_blocked(child.path, measured))
                continue
            rows.append(
                {
                    "name": name,
                    "path": child.path,
                    "bytes": measured.size_bytes,
                    "file_count": measured.file_count,
                }
            )
            if name == "opencode" and measured.size_bytes >= OPENCODE_TEMP_THRESHOLD:
                findings.append(_opencode_finding(child.path, measured.size_bytes))
    if pytest_bytes >= PYTEST_TEMP_THRESHOLD:
        findings.append(_pytest_finding(root, pytest_count, pytest_bytes))
    return SectionResult(tuple(findings), (), tuple(blocked), {"temp_children": rows})
