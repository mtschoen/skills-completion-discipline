"""The finding record, the published JSON artifacts, and the unified report.

The record keeps every key the two current implementations publish, plus
``merge_proof`` on all platforms (design spec section 2, exception 1). Files
are written UTF-8 without a byte-order mark (exception 2). The report keeps
the four pinned headings and the ``#### F<n>`` finding blocks, with the
Summary unified to the richer Windows shape and the Unix ``**OS:**`` bullet
kept, so the Unix Summary stays a strict content superset (exception 3).

Summary bullets are derived from the sections' ``raw`` payloads. A section
that published no payload reads "not run"; a section that published a payload
without the platform-specific keys reads "not reported". Neither is a claim
that the check passed.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from pathlib import Path

CLASSIFICATION_SAFE_MECHANICAL = "safe-mechanical"
CLASSIFICATION_NEEDS_JUDGMENT = "needs-judgment"
CLASSIFICATION_NEEDS_ELEVATION = "needs-elevation"
CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"
CONFIDENCE_LOW = "low"
RECOMMENDATION_DELETE = "delete"
RECOMMENDATION_NEEDS_HUMAN_JUDGMENT = "needs_human_judgment"
PRECONDITION_NONE = "none"
OS_WINDOWS = "windows"

CLASSIFICATIONS = (
    CLASSIFICATION_SAFE_MECHANICAL,
    CLASSIFICATION_NEEDS_JUDGMENT,
    CLASSIFICATION_NEEDS_ELEVATION,
)
CONFIDENCES = (CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW)
OPERATING_SYSTEMS = ("linux", "macos", OS_WINDOWS)
SECTIONS = ("disk", "repos", "processes", "env", "harness", "os")
MERGE_PROOFS = ("ancestor", "squash_merged")
REQUIRED_KEYS = frozenset(
    {
        "kind",
        "what",
        "evidence",
        "recommendation",
        "rationale",
        "action_on_approval",
        "section",
        "os",
    }
)
FINDING_KEYS = (
    "kind",
    "what",
    "path",
    "evidence",
    "recommendation",
    "confidence",
    "rationale",
    "action_on_approval",
    "section",
    "os",
    "classification",
    "reclaim_bytes",
    "precondition",
    "action",
    "tip_sha",
    "audited_head",
    "audited_branch",
    "merge_ref",
    "merge_head",
    "merge_proof",
)


def _one_of(name: str, value: object, allowed: Sequence[str]) -> None:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {list(allowed)}, got {value!r}")


@dataclass(frozen=True)
class Finding:
    """One audit finding, in the shape findings.json and cleanup manifests use."""

    kind: str
    what: str
    evidence: str
    recommendation: str
    rationale: str
    action_on_approval: str
    section: str
    os: str
    path: str = ""
    confidence: str = CONFIDENCE_HIGH
    classification: str = CLASSIFICATION_NEEDS_JUDGMENT
    reclaim_bytes: int = 0
    precondition: str = PRECONDITION_NONE
    action: str = ""
    tip_sha: str = ""
    audited_head: str = ""
    audited_branch: str = ""
    merge_ref: str = ""
    merge_head: str = ""
    merge_proof: str = "ancestor"

    def __post_init__(self) -> None:
        _one_of("section", self.section, SECTIONS)
        _one_of("os", self.os, OPERATING_SYSTEMS)
        _one_of("classification", self.classification, CLASSIFICATIONS)
        _one_of("confidence", self.confidence, CONFIDENCES)
        _one_of("merge_proof", self.merge_proof, MERGE_PROOFS)
        if isinstance(self.reclaim_bytes, bool) or not isinstance(
            self.reclaim_bytes, int
        ):
            raise ValueError(
                f"reclaim_bytes must be an integer byte count, got {self.reclaim_bytes!r}"
            )
        if self.reclaim_bytes < 0:
            raise ValueError(
                f"reclaim_bytes cannot be negative, got {self.reclaim_bytes}"
            )
        for name in sorted(REQUIRED_KEYS):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"{name} must be a string")

    def to_record(self) -> dict[str, object]:
        """The published record, with keys in the documented order."""
        values = {field.name: getattr(self, field.name) for field in fields(self)}
        if set(values) != set(FINDING_KEYS):
            raise ValueError(
                "Finding fields drifted from the published key set; "
                f"fields={sorted(values)} published={sorted(FINDING_KEYS)}"
            )
        values["action"] = self.action or self.action_on_approval
        values["reclaim_bytes"] = int(self.reclaim_bytes)
        return {key: values[key] for key in FINDING_KEYS}

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> Finding:
        """Rebuild a finding from a published record or a manifest item."""
        unknown = sorted(set(data) - set(FINDING_KEYS))
        if unknown:
            raise ValueError(f"unknown finding keys: {unknown}")
        missing = sorted(REQUIRED_KEYS - set(data))
        if missing:
            raise ValueError(f"finding is missing required keys: {missing}")
        return cls(**dict(data))  # type: ignore[arg-type]


def section_line(section: str, text: str) -> str:
    """Prefix a clean or blocked line with its section, as both scripts do."""
    return f"[{section}] {text}"


def format_bytes(value: int) -> str:
    """Format byte counts with thresholds shared by every platform."""
    size = int(value or 0)
    if size >= 1024**3:
        return f"{size / 1024**3:.2f} GB"
    if size >= 1024**2:
        return f"{size / 1024**2:.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def write_findings(output_dir: Path, findings: Sequence[Finding]) -> Path:
    """Write findings.json as an indented array, one record per line."""
    records = [finding.to_record() for finding in findings]
    body = ""
    for index, record in enumerate(records):
        separator = "," if index + 1 < len(records) else ""
        body += f"  {json.dumps(record, ensure_ascii=False)}{separator}\n"
    return _write_text(Path(output_dir) / "findings.json", f"[\n{body}]\n")


def write_raw(output_dir: Path, section: str, payload: object) -> Path:
    """Write one section's raw payload, keeping null distinct from []."""
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return _write_text(Path(output_dir) / "raw" / f"{section}.json", text)


def _payload(raw: Mapping[str, object], section: str) -> Mapping[str, object] | None:
    value = raw.get(section)
    return value if isinstance(value, Mapping) else None


def _top_caches(raw: Mapping[str, object]) -> str:
    disk = _payload(raw, "disk")
    if disk is None:
        return "not run"
    if "caches" not in disk:
        # A section that published no cache census measured no cache; saying
        # "none over threshold" would claim a negative nobody checked.
        return "not reported"
    caches = disk.get("caches")
    if (
        not isinstance(caches, Sequence)
        or isinstance(caches, (str, bytes))
        or not caches
    ):
        return "none over threshold"
    ranked = sorted(
        (entry for entry in caches if isinstance(entry, Mapping)),
        key=lambda entry: int(entry.get("bytes") or 0),
        reverse=True,
    )[:4]
    if not ranked:
        return "none over threshold"
    return ", ".join(
        f"{entry.get('name', 'unknown')} ({entry.get('size_human', '?')})"
        for entry in ranked
    )


def _path_summary(raw: Mapping[str, object]) -> str:
    env = _payload(raw, "env")
    if env is None:
        return "not run"
    if "user_path_kind" in env:
        return (
            f"User Path kind={env.get('user_path_kind')} "
            f"({env.get('user_path_entries')} entries, {env.get('user_path_length')} chars), "
            f"Machine Path kind={env.get('machine_path_kind')} "
            f"({env.get('machine_path_entries')} entries, {env.get('machine_path_length')} chars), "
            f"DOTNET_ADD_GLOBAL_TOOLS_TO_PATH User={env.get('user_dotnet_guard')} "
            f"Machine={env.get('machine_dotnet_guard')}"
        )
    if "dead_path_entries" in env:
        count = env.get("safe_directory_count")
        safe = "unavailable" if count is None else f"count={count}"
        return (
            f"PATH entries: {env.get('empty_path_entries')} empty, "
            f"{env.get('relative_path_entries')} relative, "
            f"{env.get('dead_path_entries')} dead, "
            f"{env.get('dupe_path_entries')} duplicate; git safe.directory {safe}"
        )
    return "not reported"


def _repos_summary(raw: Mapping[str, object]) -> str:
    repos = _payload(raw, "repos")
    if repos is None:
        return "not run"
    if "stale_worktree_count" not in repos:
        return "not reported"
    text = (
        f"Stale worktrees: {repos.get('stale_worktree_count')} across "
        f"{repos.get('repo_count')} repositories"
    )
    if "gone_branch_total" in repos:
        text += (
            f" ({repos.get('gone_branch_total')} [gone] branches, "
            f"{repos.get('master_repo_count')} repos on master)"
        )
    return text


def _clock_summary(raw: Mapping[str, object]) -> str:
    os_payload = _payload(raw, "os")
    if os_payload is None:
        return "not run"
    if "w32tm_synced" not in os_payload:
        return "not reported"
    synced = os_payload.get("w32tm_synced")
    label = "unknown" if synced is None else ("synced" if synced else "unsynced")
    return f"w32tm sync state: {label} (Source: {os_payload.get('w32tm_source')})"


def _finding_blocks(findings: Sequence[Finding]) -> list[str]:
    lines: list[str] = []
    index = 1
    for section in SECTIONS:
        group = [finding for finding in findings if finding.section == section]
        if not group:
            continue
        lines += [f"### Section: {section}", ""]
        for finding in group:
            impact = (
                f"{format_bytes(finding.reclaim_bytes)} reclaimable"
                if finding.reclaim_bytes > 0
                else finding.classification
            )
            lines += [f"#### F{index}: {finding.what}", ""]
            lines.append(f"- **What:** {finding.what}")
            lines.append(f"- **Classification:** {finding.classification}")
            if finding.path:
                lines.append(f"- **Path:** {finding.path}")
            lines.append(f"- **Evidence:** {finding.evidence}")
            lines.append(f"- **Impact:** {impact}")
            lines.append(f"- **Recommendation:** {finding.recommendation}")
            lines.append(f"- **Confidence:** {finding.confidence}")
            lines.append(f"- **Precondition:** {finding.precondition}")
            lines.append(f"- **Action on approval:** `{finding.action_on_approval}`")
            lines.append("")
            index += 1
    return lines


def _bullets(lines: Sequence[str]) -> list[str]:
    return [f"- {line}" for line in lines] if lines else []


def render_report(
    *,
    os_name: str,
    findings: Sequence[Finding],
    clean: Sequence[str],
    blocked: Sequence[str],
    raw: Mapping[str, object],
) -> str:
    """Render report.md for every platform from one shape."""
    safe_bytes = sum(
        finding.reclaim_bytes
        for finding in findings
        if finding.classification == CLASSIFICATION_SAFE_MECHANICAL
        and finding.reclaim_bytes > 0
    )
    lines = [
        "# Machine Maintenance Audit Report",
        "",
        "## Summary",
        "",
        f"- **OS:** {os_name}",
        f"- **Findings and reclaimable space:** {len(findings)} total findings; "
        f"{format_bytes(safe_bytes)} safe-mechanical reclaimable. "
        f"Largest cache candidates: {_top_caches(raw)}.",
        f"- **PATH value kind and environment:** {_path_summary(raw)}.",
        f"- **Repositories and worktrees:** {_repos_summary(raw)}.",
        f"- **OS and clock health:** {_clock_summary(raw)}.",
        "",
        "## Findings",
        "",
    ]
    if findings:
        if os_name == OS_WINDOWS:
            lines += ["Suggested commands below are PowerShell commands.", ""]
        lines += _finding_blocks(findings)
    else:
        lines += ["No findings surfaced across the selected sections.", ""]
    lines += ["## Checked and clean", ""]
    lines += _bullets(clean) or ["- None recorded."]
    lines += ["", "## Blocked or skipped", ""]
    lines += _bullets(blocked) or ["- None."]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class PublishedPaths:
    """Where one audit run's artifacts were written."""

    findings: Path
    report: Path
    raw: Path


def publish(
    output_dir: str | os.PathLike[str],
    *,
    os_name: str,
    findings: Sequence[Finding] = (),
    clean: Sequence[str] = (),
    blocked: Sequence[str] = (),
    raw: Mapping[str, object] | None = None,
) -> PublishedPaths:
    """Write findings.json, raw/<section>.json and report.md into one directory."""
    root = Path(output_dir)
    payloads = dict(raw or {})
    (root / "raw").mkdir(parents=True, exist_ok=True)
    findings_path = write_findings(root, findings)
    for section, payload in payloads.items():
        write_raw(root, section, payload)
    report_path = _write_text(
        root / "report.md",
        render_report(
            os_name=os_name,
            findings=findings,
            clean=clean,
            blocked=blocked,
            raw=payloads,
        ),
    )
    return PublishedPaths(findings=findings_path, report=report_path, raw=root / "raw")
