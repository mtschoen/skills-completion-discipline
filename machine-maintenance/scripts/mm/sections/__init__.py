"""Audit sections: probe the host and emit findings, never delete anything.

Each section module exposes a ``run`` callable that takes the injected host
:class:`mm.locations.Environment` plus injectable probe seams (the bounded
runner, the tree measurer and the directory-existence check) and returns one
:class:`SectionResult`. Keeping the seams injectable is what lets the macOS and
Windows branches be exercised on a Linux runner (design spec sections 2 and 6).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from ..findings import Finding


@dataclass(frozen=True)
class SectionResult:
    """One section's contribution to the published audit."""

    findings: tuple[Finding, ...] = ()
    clean: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()
    raw: Mapping[str, object] = field(default_factory=dict)


def merge_results(
    parts: Sequence[SectionResult],
    *,
    raw: Mapping[str, object] | None = None,
) -> SectionResult:
    """Combine ordered SectionResult fragments without mutating any input."""
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    merged_raw: dict[str, object] = {}
    for part in parts:
        findings.extend(part.findings)
        clean.extend(part.clean)
        blocked.extend(part.blocked)
        merged_raw.update(part.raw)
    if raw:
        merged_raw.update(raw)
    return SectionResult(
        findings=tuple(findings),
        clean=tuple(clean),
        blocked=tuple(blocked),
        raw=merged_raw,
    )
