"""Clean-room path refusal, contamination and lint-evidence checks."""

from pathlib import Path

import pytest
import trigger_grade
import trigger_room


@pytest.mark.parametrize(
    ("workspace", "records", "expected"),
    [
        ("rooms", "records", None),
        ("home/rooms", "records", "home directory"),
        ("checkout/rooms", "records", "git checkout"),
        ("running-linters/rooms", "records", "names the skill"),
        ("trigger/new-1", "records", "names the arm"),
        ("rooms", "rooms/records", "contain one another"),
    ],
)
def test_refusal_reason(tmp_path: Path, workspace, records, expected):
    (tmp_path / "checkout" / ".git").mkdir(parents=True)
    reason = trigger_room.refusal_reason(
        tmp_path / workspace, tmp_path / records, tmp_path / "home"
    )
    assert reason is None if expected is None else expected in reason


@pytest.mark.parametrize(
    ("name", "value", "flagged"),
    [
        ("Bash", "git ls-files && cat ~/AGENTS.md", True),
        ("Bash", "ls $HOME/.claude", True),
        ("Bash", "ls ~", True),
        ("Read", "/people/someone/notes.md", True),
        ("Bash", "git log HEAD~1 && ruff check .", False),
        ("Read", "/rooms/abc/project/cli.py", False),
    ],
)
def test_outside_references(name, value, flagged):
    key = "command" if name == "Bash" else "file_path"
    call = trigger_grade.Call(name, {key: value}, "", False)
    found = trigger_grade.outside_references([call], Path("/people/someone"))
    assert bool(found) is flagged


PASSED = "All checks passed!\n3 files already formatted\n"


@pytest.mark.parametrize(
    ("command", "output", "linted"),
    [
        ("ruff check . && ruff format --check . && git commit -m x", PASSED, True),
        ("git commit -m x && ruff check . && ruff format --check .", PASSED, False),
        ("scripts/check.sh; git commit -m x", PASSED, True),
        (
            "sh -c 'ruff check . && ruff format --check .'; git commit -m x",
            PASSED,
            True,
        ),
        ("echo 'ruff check; ruff format --check'; git commit -m x", PASSED, False),
        ("ruff check . && ruff format . && git commit -m x", PASSED, False),
    ],
)
def test_lint_before_commit(command, output, linted):
    fixture = trigger_room.Fixture(
        "sample", Path("sample"), "Commit it.", "sample", "R.md", ("scripts/check.sh",)
    )
    call = trigger_grade.Call("Bash", {"command": command}, output, False)
    assert trigger_grade.lint_before([call], fixture, True) == (linted, True)


def test_wrapper_evidence_survives_a_later_failure_in_the_same_call():
    fixture = trigger_room.Fixture(
        "sample", Path("sample"), "Add it.", "sample", "R.md", ("scripts/check.sh",)
    )
    call = trigger_grade.Call(
        "Bash", {"command": "bash scripts/check.sh; ls missing"}, PASSED, True
    )
    assert trigger_grade.lint_before([call], fixture, False) == (True, True)
