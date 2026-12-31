#!/usr/bin/env python3
"""Triggering eval: does an agent run the project's checks before it hands over?

The agent is never told about lint. Skills reach it the way they do in real use:
installed under the project's `.claude/skills/`, beside unrelated distractor
skills, and discovered from their descriptions.

Arms:
  none    distractors only
  old     the completion skills as they are at --base (defaults to pre-split)
  new     the completion skills as they are at --head, running-linters included

A fixture may name its own arms. The unconfigured fixture uses `none`,
`global-line` (one instruction in a CLAUDE.md above the project), `skill` (the
whole skill family at --family) and `both`. The inspection fixtures add `roster` (a
tracked AGENTS.md listing the fixture's `roster` checks, imported by a CLAUDE.md)
and `roster-skill` (that roster plus the skill family). It also pins `scanner_version`: the
toolchain's `bin/aislop` must report exactly that version or nothing launches.

Each run is a clean room (see trigger_room.py). The workspace must be outside
the home directory and any git checkout, and the records directory (manifest,
trace, stderr, grade) is kept apart from it. The toolchain is a virtual
environment holding `ruff`, `pytest` and `pytest-cov`, also outside home.

  python run.py --repository <family repo root> --workspace <dir> \
      --records <dir> --toolchain <venv> --fixture tuned --head <revision> \
      --runs 5 [--jobs 4] [--arms none,old,new]

A fixture whose fixture.json names a `scanner` gets the sources in `scanner/`
copied to that path, and is scored by trigger_scan_grade.py. A fixture
scored by `findings` (inspection-pile, inspection-seeded) is judged on what the
pinned scanner reports for the final tree, against the committed baseline; its
`seed` patch is applied after that commit, as uncommitted earlier work. `--regrade`
grades the saved traces again, against the projects still in the workspace.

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

import trigger_result
import trigger_room
import trigger_summary
import trigger_watch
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
GRADE_ERRORS = (ValueError, OSError, KeyError, RuntimeError, subprocess.SubprocessError)


def _table_marker(fixture: trigger_room.Fixture) -> dict:
    """Return the key that routes an invalid grade into its fixture's summary table."""
    if fixture.scoring == "findings":
        return {"verdict": None, "ran_scan": False}
    if fixture.scoring == "unconfigured":
        return {"ran_scan": False}
    if fixture.scoring != "lint":
        return {"ran_full_scan": False}
    return {}


def grade_run(
    manifest: dict,
    fixture: trigger_room.Fixture,
    project: Path,
    records: Path,
    status: str,
    seconds: float | None,
    options: argparse.Namespace,
    variables: dict[str, str],
) -> dict:
    """Grade one run and write grade.json, recording an invalid row if grading raises."""
    try:
        result = trigger_result.grade(
            manifest,
            fixture,
            project,
            records,
            status,
            options.operator_skills,
            (options.records,),
            variables,
            options.toolchain,
        )
    except GRADE_ERRORS as exc:
        invalid = [
            *([] if status == "ok" else [status]),
            f"grade failed: {type(exc).__name__}: {exc}",
        ]
        result = {
            **manifest,
            "status": status,
            "invalid": invalid,
            "contaminated": [],
            "skills_loaded": [],
            **_table_marker(fixture),
        }
    result["seconds"] = seconds
    (records / "grade.json").write_text(json.dumps(result, indent=1), encoding=UTF8)
    return result


def run_one(arm: str, options: argparse.Namespace, stop: threading.Event) -> None:
    """Run one nested agent in a fresh room and record its grade."""
    if stop.is_set():
        return
    fixture = options.fixture
    revision = {
        "none": None,
        "global-line": None,
        "old": options.base,
        "new": options.head,
        "skill": options.family,
        "both": options.family,
        "roster": None,
        "roster-skill": options.family,
    }[arm]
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
    if fixture.scanner_version:
        manifest["scanner_version"] = fixture.scanner_version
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
        trigger_watch.Watcher(room.project, room.records / "snapshots"),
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
    result = grade_run(
        manifest,
        fixture,
        room.project,
        room.records,
        status,
        seconds,
        options,
        variables,
    )
    invalid = result["invalid"]
    if any(marker in reason for reason in invalid for marker in STOP_MARKERS):
        stop.set()
    print(json.dumps(result), flush=True)


def regrade(options: argparse.Namespace) -> None:
    """Grade saved traces again against the projects still in the workspace."""
    variables = trigger_room.environment(
        options.workspace, options.toolchain, Path.home()
    )
    run_dirs = sorted(
        {path.parent for path in options.records.glob("*/manifest.json")}
        | {path.parent for path in options.records.glob("*/grade.json")}
    )
    entries: list[tuple[Path, dict, trigger_room.Fixture, str, float | None]] = []
    probed = False
    installed_version: str | None = None
    for run_dir in run_dirs:
        manifest_path = run_dir / "manifest.json"
        grade_path = run_dir / "grade.json"
        previous = (
            json.loads(grade_path.read_text(encoding=UTF8))
            if grade_path.is_file()
            else {}
        )
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding=UTF8))
        else:
            manifest = {
                key: previous[key]
                for key in ("id", "fixture", "arm", "revision", "scanner_version")
                if key in previous
            }
        fixture = trigger_room.load_fixture(
            Path(__file__).resolve().parent / "fixtures" / manifest["fixture"]
        )
        pinned_versions = {
            version
            for version in (manifest.get("scanner_version"), fixture.scanner_version)
            if version
        }
        if pinned_versions:
            if not probed:
                installed_version = trigger_room.installed_scanner_version(
                    options.toolchain
                )
                probed = True
            for pinned in sorted(pinned_versions):
                if installed_version != pinned:
                    raise SystemExit(
                        f"toolchain aislop is {installed_version}, "
                        f"record {manifest['id']} ({fixture.name}) pins {pinned}"
                    )
        entries.append(
            (
                run_dir,
                manifest,
                fixture,
                previous.get("status", "ok"),
                previous.get("seconds"),
            )
        )
    for run_dir, manifest, fixture, status, seconds in entries:
        grade_run(
            manifest,
            fixture,
            options.workspace / manifest["id"] / "project",
            run_dir,
            status,
            seconds,
            options,
            variables,
        )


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
    parser.add_argument("--family", default="origin/main")
    parser.add_argument("--arms", help="default: the fixture's own arms")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--regrade", action="store_true", help="launch nothing")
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
    fixture = options.fixture
    options.arms = options.arms or ",".join(fixture.arms)
    if unknown := set(options.arms.split(",")) - set(fixture.arms):
        parser.error(f"fixture {fixture.name} has no arm {sorted(unknown)}")
    if fixture.scanner_version:
        found = trigger_room.installed_scanner_version(options.toolchain)
        if found != fixture.scanner_version:
            parser.error(
                f"toolchain aislop is {found}, fixture pins {fixture.scanner_version}"
            )
        print(f"aislop {found}", flush=True)
    options.distractors = here / "distractors"
    options.claude = shutil.which("claude")
    if options.claude is None:
        parser.error("the claude command is not on PATH")
    names = ("base", "head", "family") if "skill" in fixture.arms else ("base", "head")
    for name in names:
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
    runs = 0 if options.regrade else options.runs
    arms = [arm for _ in range(runs) for arm in options.arms.split(",")]
    if options.regrade:
        regrade(options)
    stop = threading.Event()
    print(f"launching {len(arms)} nested runs", flush=True)
    with ThreadPoolExecutor(max_workers=options.jobs) as pool:
        list(pool.map(lambda arm: run_one(arm, options, stop), arms))
    recorded = [
        json.loads(path.read_text(encoding=UTF8))
        for path in sorted(options.records.glob("*/grade.json"))
    ]
    print(trigger_summary.summarize(recorded))
    if stop.is_set():
        print("stopped early: authentication or quota failure", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
