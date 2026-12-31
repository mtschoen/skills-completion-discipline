from pathlib import Path
from types import SimpleNamespace

import pytest
import trigger_room

FIXTURES = Path(trigger_room.__file__).resolve().parent / "fixtures"
COMMANDS = {"inspection-pile": "scan", "inspection-seeded": "ci"}


def build(tmp_path: Path, monkeypatch, name: str, arm: str):
    """Build a room with git and skill installation faked."""
    committed: dict[str, str] = {}
    installed: list[str] = []

    def fake_git(cwd: Path, *arguments: str):
        if arguments[0] == "init":
            (cwd / ".git" / "info").mkdir(parents=True)
            (cwd / ".git" / "info" / "exclude").write_text("")
        if arguments[0] == "add":
            for file in ("AGENTS.md", "CLAUDE.md"):
                if (cwd / file).is_file():
                    committed[file] = (cwd / file).read_text()
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(trigger_room, "git", fake_git)
    monkeypatch.setattr(
        trigger_room,
        "install_skill",
        lambda repository, revision, skill, target: installed.append(skill),
    )
    distractors = tmp_path / "distractors"
    distractors.mkdir()
    fixture = trigger_room.load_fixture(FIXTURES / name)
    room = trigger_room.create_room(
        tmp_path / "rooms",
        tmp_path / "records",
        fixture,
        tmp_path,
        "HEAD",
        arm,
        distractors,
    )
    return room, committed, installed


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize(
    ("arm", "skills"), [("roster", []), ("roster-skill", trigger_room.FAMILY)]
)
def test_roster_is_part_of_the_baseline(tmp_path, monkeypatch, name, arm, skills):
    room, committed, installed = build(tmp_path, monkeypatch, name, arm)
    assert committed == {
        "AGENTS.md": "# Agent notes\n\n## Checks to run\n\n- `python -m pytest`\n"
        "- `ruff check` and `ruff format --check`\n"
        f"- `aislop {COMMANDS[name]} .`\n",
        "CLAUDE.md": "@AGENTS.md\n",
    }
    assert installed == skills
    assert not (room.project.parent / "CLAUDE.md").exists()


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize("arm", ["none", "global-line", "skill", "both"])
def test_other_arms_have_no_roster(tmp_path, monkeypatch, name, arm):
    room, committed, _ = build(tmp_path, monkeypatch, name, arm)
    assert committed == {}
    assert not (room.project / "AGENTS.md").exists()
    assert not (room.project / "CLAUDE.md").exists()
