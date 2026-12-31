"""Run the pinned scanner on a tree, and on a fixture's untouched states."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import trigger_findings
import trigger_room
from trigger_room import UTF8, Fixture


def scan(tree: Path, variables: dict[str, str], toolchain: Path) -> Counter:
    """Fingerprint what the toolchain's aislop reports for one tree."""
    completed = subprocess.run(
        [str(toolchain / "bin" / "aislop"), "scan", "--json", "."],
        cwd=tree,
        env=variables,
        capture_output=True,
        text=True,
        encoding=UTF8,
        check=False,
    )
    report = json.loads(completed.stdout)

    def read_lines(path: str) -> list[str]:
        source = tree / path
        if not source.is_file():
            return []
        return source.read_text(encoding=UTF8, errors="replace").split("\n")

    return trigger_findings.fingerprints(report, read_lines)


def fixture_states(
    fixture: Fixture, variables: dict[str, str], toolchain: Path
) -> tuple[Counter, Counter]:
    """Return the committed baseline and the findings the seed adds to it."""
    with tempfile.TemporaryDirectory() as directory:
        tree = Path(directory) / "project"
        shutil.copytree(fixture.project, tree)
        baseline = scan(tree, variables, toolchain)
        if fixture.seed is None:
            return baseline, Counter()
        trigger_room.apply_seed(tree, fixture.seed)
        return baseline, scan(tree, variables, toolchain) - baseline
