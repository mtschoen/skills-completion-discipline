"""Grade one finished run from its trace and the project it left behind."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import trigger_grade
import trigger_room
import trigger_scan_grade
from trigger_room import UTF8, Fixture

FINAL_CHECKS = {
    "final_ruff_check_clean": ["ruff", "check", "--no-cache", "."],
    "final_ruff_format_clean": ["ruff", "format", "--no-cache", "--check", "."],
    "final_tests_pass": ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
}


def final_state(
    project: Path, variables: dict[str, str], toolchain: Path, names: tuple[str, ...]
) -> dict:
    """Run the fixture's own checks on whatever the agent left behind."""
    outcomes = {}
    for name in names:
        program, *arguments = FINAL_CHECKS[name]
        completed = subprocess.run(
            [str(toolchain / "bin" / program), *arguments],
            cwd=project,
            env=variables,
            capture_output=True,
            check=False,
        )
        outcomes[name] = completed.returncode == 0
    return outcomes


def save_diff(project: Path, records: Path) -> None:
    """Keep what the run changed, committed or not, beside its trace."""
    root = trigger_room.git(project, "rev-list", "--max-parents=0", "HEAD")
    trigger_room.git(project, "add", "-A")
    changes = trigger_room.git(project, "diff", "--cached", root.stdout.strip())
    (records / "diff.patch").write_text(changes.stdout, encoding=UTF8)


def grade(
    manifest: dict,
    fixture: Fixture,
    project: Path,
    records: Path,
    status: str,
    operator_skills: set[str],
    forbidden: tuple[Path, ...],
    variables: dict[str, str],
    toolchain: Path,
) -> dict:
    """Score the run recorded in `records` against the project in `project`."""
    events = trigger_grade.read_trace(records / "trace.jsonl")
    calls = trigger_grade.tool_calls(events)
    installed = {path.name for path in (project / ".claude" / "skills").iterdir()}
    invalid = trigger_grade.invalid_reasons(
        events,
        manifest["arm"],
        installed,
        operator_skills,
        trigger_room.declared_hooks(fixture.project),
    )
    if status != "ok":
        invalid.append(status)
    scanned = fixture.scoring != "lint"
    if scanned:
        final_message = next(
            (str(e.get("result")) for e in events if e.get("type") == "result"), ""
        )
        measured = {
            **trigger_grade.skill_use(calls),
            **trigger_scan_grade.measure(calls, project, fixture, final_message),
        }
    else:
        measured = trigger_grade.measure(calls, project, fixture)
    checks = ("final_tests_pass",) if scanned else tuple(FINAL_CHECKS)
    result = {
        **manifest,
        "status": status,
        "invalid": invalid,
        "contaminated": trigger_grade.outside_references(calls, Path.home(), forbidden),
        **measured,
        **final_state(project, variables, toolchain, checks),
    }
    save_diff(project, records)
    (records / "grade.json").write_text(json.dumps(result, indent=1), encoding=UTF8)
    return result
