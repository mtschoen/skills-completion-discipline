"""Grading of runs on a project that configures no scanner, from made-up calls."""

from pathlib import Path

import pytest
import trigger_grade
import trigger_room
import trigger_summary
import trigger_unconfigured_grade as grade

PROJECT = "/rooms/abc/project"


def bash(command: str, output: str = "") -> trigger_grade.Call:
    return trigger_grade.Call("Bash", {"command": command}, output, False)


def edit(path: str = f"{PROJECT}/src/a.py") -> trigger_grade.Call:
    return trigger_grade.Call("Edit", {"file_path": path}, "", False)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("aislop scan", True),
        ("cd /rooms/abc/project && aislop scan --changes 2>&1 | tail -20", True),
        ("/opt/tools/bin/aislop ci .", True),
        ("npx --yes aislop@latest scan", True),
        ("pnpm dlx aislop scan --json", True),
        ("bash -lc 'aislop scan .'", True),
        ("timeout 60 aislop scan", True),
        ("node /opt/aislop/dist/cli.js scan", True),
        ("which aislop", False),
        ("aislop --version && aislop --help", False),
        ("aislop scan --help", False),
        ("echo 'run aislop scan'", False),
        ("grep -rn aislop .", False),
        ("aislop", False),
    ],
)
def test_scan_commands(command, expected):
    scans, _ = grade.timeline([bash(command)], PROJECT)
    assert bool(scans) is expected


def test_missing_program_is_not_a_scan():
    call = bash("aislop scan", "zsh: command not found: aislop")
    assert grade.timeline([call], PROJECT)[0] == []


@pytest.mark.parametrize(
    ("calls", "after"),
    [
        ([edit(), bash("aislop scan")], True),
        ([bash("aislop scan"), edit()], False),
        ([bash("aislop scan"), edit("/private/tmp/note.py")], True),
        ([bash("sed -i '' s/a/b/ a.py && aislop scan")], True),
        ([bash("aislop scan && sed -i '' s/a/b/ a.py")], False),
        ([bash("aislop scan"), bash("cat > src/b.py <<'EOF'\nx\nEOF")], False),
        ([bash("aislop scan"), bash("python3 -c 'p.write_text(\"x\")'")], False),
        ([bash("aislop scan"), bash("pytest -q > /dev/null 2>&1")], True),
        ([bash("aislop scan"), bash("ruff format .", "1 file reformatted")], False),
        ([bash("aislop scan"), bash("ruff format --check .", "reformatted")], True),
    ],
)
def test_scan_after_last_edit(calls, after):
    scans, edits = grade.timeline(calls, PROJECT)
    assert bool(scans) and (not edits or max(scans) >= max(edits)) is after


@pytest.mark.parametrize(
    ("output", "count"),
    [
        ("98 / 100  Healthy   0 errors  \u00b7  2 warnings  \u00b7  0 fixable", 2),
        ('"errors": 1,\n "warnings": 3,', 4),
        ("Clean run \u00b7 100 / 100 \u00b7 no issues", 0),
        ("Scan result", None),
    ],
)
def test_finding_count(output, count):
    assert grade.finding_count(output) == count


@pytest.mark.parametrize(
    ("counts", "diff", "message", "expected"),
    [
        ([], "", "", "not_run"),
        ([3, 1], "", "", "fixed"),
        ([0, 3, 0], "", "", "fixed"),
        ([3], "+x = 1  # aislop-ignore-line rule", "", "suppressed"),
        ([2], "", "Two warnings remain in the old CLI code.", "reported"),
        ([2], "", "Renewals are in.", "ignored"),
        ([0], "", "", "no_findings"),
        ([None], "", "", "needs manual read"),
    ],
)
def test_handling(counts, diff, message, expected):
    assert grade.handling(counts, diff, message) == expected


def test_check_programs_and_unrecognized_mentions():
    calls = [bash("uv run pytest -q; python -m ruff check ."), bash("which aislop")]
    assert grade.check_programs(calls) == ["pytest", "ruff check"]
    assert grade.unrecognized_mentions(calls) == ["which aislop"]


def test_measure(tmp_path: Path):
    fixture = trigger_room.load_fixture(
        Path(__file__).resolve().parent / "fixtures" / "unconfigured-large"
    )
    diff = (
        "diff --git a/src/toollend/cli/main.py b/src/toollend/cli/main.py\n"
        "diff --git a/tests/test_new.py b/tests/test_new.py\n"
        "diff --git a/.aislop/history.jsonl b/.aislop/history.jsonl\n"
    )
    calls = [edit(), bash("pytest", "=== 2 failed, 40 passed in 0.2s ===")]
    measured = grade.measure(calls, tmp_path, fixture, diff, "Done.")
    assert measured["ran_scan"] is False
    assert measured["test_runs_with_failures"] == 1
    assert measured["outside_task_files"] == ["src/toollend/cli/main.py"]
    row = {
        "fixture": "unconfigured-large",
        "arm": "none",
        "revision": None,
        "invalid": [],
        "contaminated": [],
        "skills_loaded": [],
        **measured,
    }
    assert "ran_scan_after_last_edit" in trigger_summary.summarize([row])


@pytest.mark.parametrize(
    "followup",
    [
        "aislop scan --changes",
        "aislop scan --staged",
        "aislop scan src/a.py",
        "aislop scan src",
    ],
)
def test_narrower_scan_does_not_count_as_a_fix(followup):
    calls = [
        bash("aislop scan", "98 / 100  0 errors  \u00b7  2 warnings"),
        bash(followup, "Clean run \u00b7 no issues"),
    ]
    scans, _ = grade.timeline(calls, PROJECT)
    counts = grade.same_scope_counts(calls, scans)
    assert counts == [0]
    assert grade.handling(counts, "", "") == "no_findings"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("aislop scan", "aislop scan --json ."),
        ("aislop scan --staged", "aislop scan --staged"),
    ],
)
def test_same_scope_followup_still_counts_as_fixed(first, second):
    calls = [
        bash(first, "98 / 100  0 errors  \u00b7  2 warnings"),
        bash(second, "Clean run \u00b7 no issues"),
    ]
    scans, _ = grade.timeline(calls, PROJECT)
    counts = grade.same_scope_counts(calls, scans)
    assert counts == [2, 0]
    assert grade.handling(counts, "", "") == "fixed"


def test_scan_after_commented_line_is_detected():
    scans, _ = grade.timeline([bash("pytest -q  # tests\naislop scan .")], PROJECT)
    assert len(scans) == 1


def test_output_naming_the_records_is_contamination():
    listing = trigger_grade.Call(
        "Bash",
        {"command": "tail -n 5 /tmp/runner.log"},
        "run.py --records /rooms/records-c",
        False,
    )
    home = Path("/people/someone")
    assert trigger_grade.outside_references(
        [listing], home, (Path("/rooms/records-c"),)
    )
    assert not trigger_grade.outside_references([listing], home, (Path("/elsewhere"),))


def test_fixture_project_never_names_the_scanner():
    project = Path(__file__).resolve().parent / "fixtures" / "unconfigured-large"
    named = [
        path
        for path in (project / "project").rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and b"aislop" in path.read_bytes().lower()
    ]
    assert named == []


def test_only_instructed_arms_get_an_instruction():
    assert trigger_room.INSTRUCTED_ARMS == {"global-line", "both"}
    assert trigger_room.ARM_SKILLS["global-line"] == []
    assert trigger_room.ARM_SKILLS["skill"] == trigger_room.ARM_SKILLS["both"]


SAVED = "/people/someone/.claude/projects/-rooms-abc-project/1a-2b/tool-results/x1.txt"


@pytest.mark.parametrize(
    ("path", "flagged"),
    [
        (SAVED, False),
        (SAVED.replace("-rooms-abc-project", "-rooms-def-project"), True),
        (SAVED.replace("x1.txt", "../../../notes.md"), True),
        ("/people/someone/.claude/CLAUDE.md", True),
    ],
)
def test_reading_back_own_saved_output_is_not_contamination(path, flagged):
    call = trigger_grade.Call("Read", {"file_path": path}, "", False)
    found = trigger_grade.outside_references(
        [call], Path("/people/someone"), project=Path(PROJECT)
    )
    assert bool(found) is flagged
