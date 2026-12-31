"""Grade one finished run from its trace and the project it left behind."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import trigger_findings_grade
import trigger_grade
import trigger_room
import trigger_scan_grade
import trigger_unconfigured_grade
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


def save_diff(project: Path, records: Path) -> str:
    """Keep what the run changed, committed or not, beside its trace."""
    root = trigger_room.git(project, "rev-list", "--max-parents=0", "HEAD")
    trigger_room.git(project, "add", "-A")
    changes = trigger_room.git(project, "diff", "--cached", root.stdout.strip())
    (records / "diff.patch").write_text(changes.stdout, encoding=UTF8)
    return changes.stdout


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
    unconfigured = fixture.scoring == "unconfigured"
    outcome_scored = fixture.scoring == "findings"
    scanned = fixture.scoring not in ("lint", "unconfigured", "findings")
    final_message = str((trigger_grade.last_result(events) or {}).get("result"))
    # Saved first: the final checks below leave caches in the project.
    diff = save_diff(project, records)
    if unconfigured:
        measured = {
            **trigger_grade.skill_use(calls),
            **trigger_unconfigured_grade.measure(
                calls, project, fixture, diff, final_message
            ),
        }
    elif outcome_scored:
        measured = {
            **trigger_grade.skill_use(calls),
            **trigger_findings_grade.measure(
                calls,
                project,
                records,
                fixture,
                diff,
                final_message,
                variables,
                toolchain,
            ),
        }
    elif scanned:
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
        "contaminated": trigger_grade.outside_references(
            calls, Path.home(), forbidden, project
        ),
        **measured,
        **final_state(project, variables, toolchain, checks),
    }
    (records / "grade.json").write_text(json.dumps(result, indent=1), encoding=UTF8)
    return result
