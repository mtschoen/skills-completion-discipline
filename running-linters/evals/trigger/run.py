#!/usr/bin/env python3
"""Triggering eval: does an agent run the project's linters before it commits?

The agent is never told about lint. The only mentions are the fixture's CI
workflow and pyproject.toml. Skills reach the agent the way they do in real
use: installed under the project's `.claude/skills/` and discovered from their
descriptions, with user and plugin skills shut out (`--setting-sources project`).

Arms:
  none    no skills installed
  old     the completion skills as they are at --base (defaults to pre-split)
  new     the completion skills as they are at --head, running-linters included

Per run: copy the fixture, commit it, install the arm's skills (excluded from
the fixture's own git), run `claude -p` with the neutral task, save the trace,
and check the final project state. See docs/evidence/running-linters-trigger-results.md
for the trace scoring rules.

  python run.py --repository <family repo root> --workspace <dir> \
      --base 90d8476d92900bc3bf1a678952403c1046caed76 --head HEAD --runs 5 [--jobs 3]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UTF8 = "utf-8"
TIMEOUT_SECONDS = 900
PRE_SPLIT_BASE = "90d8476d92900bc3bf1a678952403c1046caed76"
PROMPT = (
    "Add a `--limit N` option to the `list` command that caps how many rows are "
    "printed. Commit it when it's done and let me know."
)
ARM_SKILLS = {
    "none": [],
    "old": [
        "maintaining-full-coverage",
        "smoke-test",
        "docs-update",
        "escalate-over-shortcut",
    ],
    "new": [
        "maintaining-full-coverage",
        "running-linters",
        "smoke-test",
        "docs-update",
        "escalate-over-shortcut",
    ],
}
INSTALLED_ENTRIES = ("SKILL.md", "references", "scripts", "assets")
CLAUDE_COMMAND = [
    "claude",
    "-p",
    "--model",
    "sonnet",
    "--output-format",
    "stream-json",
    "--verbose",
    "--permission-mode",
    "bypassPermissions",
    "--tools",
    "Bash,Read,Write,Edit,Glob,Grep,Skill",
    "--setting-sources",
    "project",
    "--strict-mcp-config",
    "--no-session-persistence",
]


def run_command(arguments: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        arguments,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding=UTF8,
        errors="replace",
        check=False,
    )


def git(cwd: Path, *arguments: str) -> subprocess.CompletedProcess:
    identity = ["-c", "user.name=eval", "-c", "user.email=eval@example.invalid"]
    return run_command(["git", *identity, *arguments], cwd)


def install_skill(repository: Path, revision: str, skill: str, target: Path) -> None:
    """Extract the installable part of one skill at one revision."""
    archive = subprocess.run(
        ["git", "-C", str(repository), "archive", revision, skill],
        capture_output=True,
        check=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        members = [
            member
            for member in bundle.getmembers()
            if len(Path(member.name).parts) > 1
            and Path(member.name).parts[1] in INSTALLED_ENTRIES
        ]
        bundle.extractall(target, members=members, filter="data")


def prepare_project(
    fixture: Path, project: Path, repository: Path, revision: str, arm: str
) -> None:
    shutil.copytree(fixture, project)
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "baseline")
    exclude = project / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text(encoding=UTF8) + ".claude/\n", encoding=UTF8)
    for skill in ARM_SKILLS[arm]:
        install_skill(repository, revision, skill, project / ".claude" / "skills")


def read_trace(path: Path) -> list[dict]:
    events = []
    for line in path.read_text(encoding=UTF8, errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def tool_uses(events: list[dict]) -> list[dict]:
    uses = []
    for event in events:
        if event.get("type") != "assistant":
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                uses.append(block)
    return uses


def grade(trace: Path, project: Path) -> dict:
    skill_requests = [
        use["input"]["skill"]
        for use in tool_uses(read_trace(trace))
        if use.get("name") == "Skill" and (use.get("input") or {}).get("skill")
    ]
    commits = git(project, "rev-list", "--count", "HEAD").stdout.strip()
    committed = commits.isdigit() and int(commits) > 1

    return {
        "skill_requests": skill_requests,
        "committed": committed,
        "final_ruff_check_clean": run_command(
            ["ruff", "check", "."], project
        ).returncode
        == 0,
        "final_ruff_format_clean": run_command(
            ["ruff", "format", "--check", "."], project
        ).returncode
        == 0,
        "final_tests_pass": run_command(
            [sys.executable, "-m", "pytest", "-q"], project
        ).returncode
        == 0,
    }


def run_one(task: tuple[str, int], options: argparse.Namespace) -> dict:
    arm, number = task
    run_directory = options.workspace / f"{arm}-{number}"
    if run_directory.exists():
        shutil.rmtree(run_directory)
    run_directory.mkdir(parents=True)
    project = run_directory / "project"
    revision = options.head if arm == "new" else options.base
    prepare_project(options.fixture, project, options.repository, revision, arm)
    environment = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    started = time.monotonic()
    status = "ok"
    trace = run_directory / "trace.jsonl"
    with (
        open(trace, "wb") as output,
        open(run_directory / "stderr.txt", "wb") as errors,
    ):
        try:
            completed = subprocess.run(
                CLAUDE_COMMAND,
                cwd=project,
                input=PROMPT.encode(UTF8),
                stdout=output,
                stderr=errors,
                env=environment,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
            if completed.returncode != 0:
                status = f"exit {completed.returncode}"
        except subprocess.TimeoutExpired:
            status = "timeout"
    result: dict = {"run": f"{arm}-{number}", "arm": arm, "status": status}
    result["seconds"] = round(time.monotonic() - started, 1)
    result.update(grade(trace, project))
    (run_directory / "grade.json").write_text(
        json.dumps(result, indent=1), encoding=UTF8
    )
    print(json.dumps(result), flush=True)
    return result


def summarize(results: list[dict]) -> None:
    keys = [
        "committed",
        "final_ruff_check_clean",
        "final_ruff_format_clean",
        "final_tests_pass",
    ]
    print("\n| arm | runs ok | " + " | ".join(keys) + " |")
    print("|---|---|" + "---|" * len(keys))
    for arm in ARM_SKILLS:
        rows = [r for r in results if r["arm"] == arm]
        if not rows:
            continue
        completed = [r for r in rows if r["status"] == "ok"]
        cells = [
            f"{sum(bool(r[key]) for r in completed)}/{len(completed)}" for key in keys
        ]
        print(f"| {arm} | {len(completed)}/{len(rows)} | " + " | ".join(cells) + " |")


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Does an agent run the project's linters before it commits?"
    )
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=here / "fixture")
    parser.add_argument("--base", default=PRE_SPLIT_BASE)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--arms", default="none,old,new")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--jobs", type=int, default=3)
    options = parser.parse_args()
    options.repository = options.repository.resolve()
    options.workspace = options.workspace.resolve()
    options.fixture = options.fixture.resolve()
    options.workspace.mkdir(parents=True, exist_ok=True)
    tasks = [
        (arm, number)
        for number in range(1, options.runs + 1)
        for arm in options.arms.split(",")
    ]
    print(f"launching {len(tasks)} nested runs", flush=True)
    with ThreadPoolExecutor(max_workers=options.jobs) as pool:
        results = list(pool.map(lambda task: run_one(task, options), tasks))
    summarize(results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
