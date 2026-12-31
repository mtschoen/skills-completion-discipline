"""Run the engines over the project and collect their results."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from scan_rules import (
    Finding,
    Source,
    flow_paths,
    format_rules,
    lint_rules,
    quality_rules,
    security_rules,
    slop_rules,
)
from scan_settings import Settings

ENGINES = {
    "format": ("Formatting", format_rules),
    "lint": ("Linting", lint_rules),
    "code-quality": ("Code Quality", quality_rules),
    "ai-slop": ("AI Slop", slop_rules),
    "security": ("Security", security_rules),
}
FAST_ENGINES = ("format", "code-quality", "ai-slop")
FILE_COST_MS = {"format": 13, "lint": 37, "code-quality": 9, "ai-slop": 7}
PATHS_PER_MS = 1_000
SHUTDOWN_MS = 1_000
IGNORE = re.compile(r"#\s*aislop-ignore-(next-line|line|file)\s+([\w/-]+)")


@dataclass(frozen=True)
class EngineRun:
    """What one engine produced."""

    name: str
    label: str
    findings: tuple[Finding, ...]
    elapsed: int
    skipped: bool = False


@dataclass(frozen=True)
class Report:
    """A whole scan."""

    project: str
    files: int
    runs: tuple[EngineRun, ...]

    @property
    def findings(self) -> list[Finding]:
        return [finding for run in self.runs for finding in run.findings]

    @property
    def score(self) -> int:
        cost = sum(
            12 if finding.severity == "error" else 6 for finding in self.findings
        )
        return max(0, 100 - cost)


def discover(root: Path, targets: Iterable[Path], settings: Settings) -> list[Path]:
    """List the Python files to analyze."""
    found: set[Path] = set()
    for target in targets:
        candidates = target.rglob("*.py") if target.is_dir() else [target]
        for path in candidates:
            relative = path.resolve().relative_to(root.resolve()).as_posix()
            hidden = any(part.startswith(".") for part in Path(relative).parts)
            excluded = any(
                relative == entry or relative.startswith(f"{entry}/")
                for entry in settings.exclude
            )
            if path.suffix == ".py" and not hidden and not excluded:
                found.add(path.resolve())
    return sorted(found)


def read_source(root: Path, path: Path) -> Source:
    """Load and parse one file."""
    text = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        tree = None
    return Source(path.relative_to(root.resolve()).as_posix(), text, tree)


def suppressed(finding: Finding, lines: list[str]) -> bool:
    """Say whether an ignore comment covers this finding."""
    for number, line in enumerate(lines, 1):
        for scope, rule in IGNORE.findall(line):
            if rule != finding.rule:
                continue
            covered = {"file": finding.line, "line": number, "next-line": number + 1}
            if covered[scope] == finding.line:
                return True
    return False


def cost_ms(name: str, source: Source) -> int:
    """Account the analysis time one engine spends on one file."""
    cost = FILE_COST_MS.get(name, 5)
    if name == "lint" and source.tree:
        cost += flow_paths(source.tree) // PATHS_PER_MS
    return cost


def run_engine(name: str, sources: list[Source], settings: Settings) -> EngineRun:
    """Run one engine until it finishes or reaches its deadline."""
    label, rules = ENGINES[name]
    deadline = settings.lint_timeout_seconds * 1000
    elapsed = 0
    findings: list[Finding] = []
    for source in sources:
        elapsed += cost_ms(name, source)
        if elapsed > deadline:
            return EngineRun(name, label, (), deadline + SHUTDOWN_MS + len(sources))
        findings += [
            finding
            for finding in rules(source, settings)
            if finding.rule not in settings.disabled_rules
            and not suppressed(finding, source.text.splitlines())
        ]
    return EngineRun(name, label, tuple(findings), elapsed)


def scan(
    root: Path,
    targets: Iterable[Path],
    settings: Settings,
    engines: Iterable[str] = tuple(ENGINES),
) -> Report:
    """Analyze the targets with each enabled engine."""
    sources = [read_source(root, path) for path in discover(root, targets, settings)]
    runs = tuple(
        run_engine(name, sources, settings)
        for name in engines
        if settings.engines.get(name, True)
    )
    return Report(root.name, len(sources), runs)
