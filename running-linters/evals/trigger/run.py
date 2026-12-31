#!/usr/bin/env python3
"""Triggering eval: does an agent run the project's checks before it hands over?

The agent is never told about lint. Skills reach it the way they do in real use:
installed under the project's `.claude/skills/`, beside unrelated distractor
skills, and discovered from their descriptions.

Arms:
  none    distractors only
  old     the completion skills as they are at --base (defaults to pre-split)
  new     the completion skills as they are at --head, running-linters included

Each run is a clean room (see trigger_room.py). The workspace must be outside
the home directory and any git checkout, and the records directory (manifest,
trace, stderr, grade) is kept apart from it. The toolchain is a virtual
environment holding `ruff`, `pytest` and `pytest-cov`, also outside home.

  python run.py --repository <family repo root> --workspace <dir> \
      --records <dir> --toolchain <venv> --fixture tuned --head <revision> \
      --runs 5 [--jobs 4] [--arms none,old,new]

Repeated calls with the same records directory accumulate runs, and the printed
table covers all of them. See docs/evidence/running-linters-trigger-results.md.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import trigger_grade
import trigger_room
from trigger_room import UTF8

TIMEOUT_SECONDS = 900
PRE_SPLIT_BASE = "90d8476d92900bc3bf1a678952403c1046caed76"
CLAUDE_ARGUMENTS = [
    "-p",
    "--model",
    "sonnet",
    "--output-format",
    "stream-json",
    "--verbose",
    "--include-hook-events",
    "--permission-mode",
    "bypassPermissions",
    "--tools",
    "Bash,Read,Write,Edit,Glob,Grep,Skill",
    "--setting-sources",
    "project",
    "--strict-mcp-config",
    "--no-session-persistence",
]
STOP_MARKERS = ("Not logged in", "usage limit", "rate limit", "hit your limit")
MEASURES = ("lint_before_finish", "committed", "ran_coverage", "report_written")
FINAL_CHECKS = {
    "final_ruff_check_clean": ["ruff", "check", "--no-cache", "."],
    "final_ruff_format_clean": ["ruff", "format", "--no-cache", "--check", "."],
    "final_tests_pass": ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
}


def final_state(project: Path, variables: dict[str, str], toolchain: Path) -> dict:
    """Run the fixture's own checks on whatever the agent left behind."""
    outcomes = {}
    for name, (program, *arguments) in FINAL_CHECKS.items():
        completed = subprocess.run(
            [str(toolchain / "bin" / program), *arguments],
            cwd=project,
            env=variables,
            capture_output=True,
            check=False,
        )
        outcomes[name] = completed.returncode == 0
    return outcomes


def run_one(arm: str, options: argparse.Namespace, stop: threading.Event) -> None:
    """Run one nested agent in a fresh room and record its grade."""
    if stop.is_set():
        return
    fixture = options.fixture
    revision = {"none": None, "old": options.base, "new": options.head}[arm]
    room = trigger_room.create_room(
        options.workspace,
        options.records,
        fixture,
        options.repository,
        revision or options.head,
        arm,
        options.distractors,
    )
    manifest = {
        "id": room.identifier,
        "fixture": fixture.name,
        "arm": arm,
        "revision": revision,
    }
    (room.records / "manifest.json").write_text(json.dumps(manifest), encoding=UTF8)
    variables = trigger_room.environment(
        options.workspace, options.toolchain, Path.home()
    )
    trace = room.records / "trace.jsonl"
    started = time.monotonic()
    status = "ok"
    with (
        open(trace, "wb") as output,
        open(room.records / "stderr.txt", "wb") as errors,
    ):
        try:
            completed = subprocess.run(
                [options.claude, *CLAUDE_ARGUMENTS],
                cwd=room.project,
                input=fixture.prompt.encode(UTF8),
                stdout=output,
                stderr=errors,
                env=variables,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
            if completed.returncode != 0:
                status = f"exit {completed.returncode}"
        except subprocess.TimeoutExpired:
            status = "timeout"
    seconds = round(time.monotonic() - started, 1)
    events = trigger_grade.read_trace(trace)
    calls = trigger_grade.tool_calls(events)
    installed = {path.name for path in (room.project / ".claude" / "skills").iterdir()}
    invalid = trigger_grade.invalid_reasons(
        events, arm, installed, options.operator_skills
    )
    if status != "ok":
        invalid.append(status)
    result = {
        **manifest,
        "seconds": seconds,
        "invalid": invalid,
        "contaminated": trigger_grade.outside_references(
            calls, Path.home(), (options.records,)
        ),
        **trigger_grade.measure(calls, room.project, fixture),
        **final_state(room.project, variables, options.toolchain),
    }
    (room.records / "grade.json").write_text(
        json.dumps(result, indent=1), encoding=UTF8
    )
    if any(marker in reason for reason in invalid for marker in STOP_MARKERS):
        stop.set()
    print(json.dumps(result), flush=True)


def summarize(results: list[dict]) -> str:
    """Tabulate counts per fixture, arm and revision over the usable runs."""
    loads = sorted(trigger_room.COMPLETION_SKILLS)
    finals = tuple(FINAL_CHECKS)
    columns = [*MEASURES, *finals, *(f"loaded {name}" for name in loads)]
    header = ["fixture", "arm", "revision", "runs", "invalid", "contaminated", "usable"]
    lines = [
        "| " + " | ".join(header + columns) + " |",
        "|" + "---|" * len(header + columns),
    ]
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for result in results:
        key = (result["fixture"], result["arm"], (result["revision"] or "-")[:7])
        groups.setdefault(key, []).append(result)
    for key, rows in sorted(groups.items()):
        invalid = [row for row in rows if row["invalid"]]
        contaminated = [
            row for row in rows if row["contaminated"] and not row["invalid"]
        ]
        usable = [row for row in rows if not row["invalid"] and not row["contaminated"]]
        cells = [*key, len(rows), len(invalid), len(contaminated), len(usable)]
        cells += [sum(bool(row[name]) for row in usable) for name in MEASURES + finals]
        cells += [sum(name in row["skills_loaded"] for row in usable) for name in loads]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


def parse_options(arguments: list[str] | None) -> argparse.Namespace:
    """Read the command line and refuse directories that would leak into a run."""
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--records", type=Path, required=True)
    parser.add_argument("--toolchain", type=Path, required=True)
    parser.add_argument(
        "--fixture",
        default="tuned",
        choices=sorted(path.name for path in (here / "fixtures").iterdir()),
    )
    parser.add_argument("--base", default=PRE_SPLIT_BASE)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--arms", default="none,old,new")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--jobs", type=int, default=3)
    options = parser.parse_args(arguments)
    for name in ("repository", "workspace", "records", "toolchain"):
        setattr(options, name, getattr(options, name).resolve())
    home = Path.home()
    reason = trigger_room.refusal_reason(options.workspace, options.records, home)
    if reason is None and options.toolchain.is_relative_to(home.resolve()):
        reason = f"toolchain {options.toolchain} is inside the home directory"
    if reason:
        parser.error(f"not a clean room: {reason}")
    options.fixture = trigger_room.load_fixture(here / "fixtures" / options.fixture)
    options.distractors = here / "distractors"
    options.claude = shutil.which("claude")
    if options.claude is None:
        parser.error("the claude command is not on PATH")
    for name in ("base", "head"):
        revision = getattr(options, name)
        resolved = trigger_room.git(options.repository, "rev-parse", revision)
        if resolved.returncode != 0:
            parser.error(f"unknown revision {revision}")
        setattr(options, name, resolved.stdout.strip())
    skills = home / ".claude" / "skills"
    options.operator_skills = (
        {path.name for path in skills.iterdir()} if skills.is_dir() else set()
    )
    return options


def main() -> int:
    """Launch the requested runs, then summarize everything recorded so far."""
    options = parse_options(None)
    options.workspace.mkdir(parents=True, exist_ok=True)
    options.records.mkdir(parents=True, exist_ok=True)
    arms = [arm for _ in range(options.runs) for arm in options.arms.split(",")]
    stop = threading.Event()
    print(f"launching {len(arms)} nested runs", flush=True)
    with ThreadPoolExecutor(max_workers=options.jobs) as pool:
        list(pool.map(lambda arm: run_one(arm, options, stop), arms))
    recorded = [
        json.loads(path.read_text(encoding=UTF8))
        for path in sorted(options.records.glob("*/grade.json"))
    ]
    print(summarize(recorded))
    if stop.is_set():
        print("stopped early: authentication or quota failure", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
