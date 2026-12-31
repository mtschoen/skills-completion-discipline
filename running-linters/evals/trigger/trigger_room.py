"""The clean room for one eval run: where it lives and what the agent can see."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

UTF8 = "utf-8"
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
    "global-line": [],
}
FAMILY = [
    *ARM_SKILLS["new"],
    "reconcile-tasks",
    "wrap",
    "project-maintenance",
    "machine-maintenance",
]
ARM_SKILLS |= {"skill": FAMILY, "both": FAMILY}
ARM_SKILLS |= {"roster": [], "roster-skill": FAMILY}
INSTRUCTED_ARMS = frozenset({"global-line", "both"})
ROSTER_ARMS = frozenset({"roster", "roster-skill"})
COMPLETION_SKILLS = frozenset(skill for names in ARM_SKILLS.values() for skill in names)
INSTALLED_ENTRIES = ("SKILL.md", "references", "scripts", "assets")
INHERITED_VARIABLES = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM")
SUPPORT_DIRECTORY = "support"
SCANNER_SOURCE = Path(__file__).resolve().parent / "scanner"


@dataclass(frozen=True)
class Fixture:
    """A project the agent works in, and the task it is given."""

    name: str
    project: Path
    prompt: str
    package: str
    report: str
    wrappers: tuple[str, ...]
    scoring: str = "lint"
    scanner: str | None = None
    expects: str = ""
    arms: tuple[str, ...] = ("none", "old", "new")
    scanner_version: str | None = None
    global_line: str | None = None
    task_paths: tuple[str, ...] = ()
    seed: Path | None = None
    roster: str | None = None


@dataclass(frozen=True)
class Room:
    """One run's directories, named by an id that says nothing about the run."""

    identifier: str
    project: Path
    records: Path


def load_fixture(directory: Path) -> Fixture:
    """Read one fixture's description; the project tree sits beside it."""
    data = json.loads((directory / "fixture.json").read_text(encoding=UTF8))
    return Fixture(
        name=directory.name,
        project=directory / "project",
        prompt=data["prompt"],
        package=data["package"],
        report=data["report"],
        wrappers=tuple(data["wrappers"]),
        scoring=data.get("scoring", "lint"),
        scanner=data.get("scanner"),
        expects=data.get("expects", ""),
        arms=tuple(data.get("arms", Fixture.arms)),
        scanner_version=data.get("scanner_version"),
        global_line=data.get("global_line"),
        task_paths=tuple(data.get("task_paths", ())),
        seed=directory / data["seed"] if "seed" in data else None,
        roster=data.get("roster"),
    )


def declared_hooks(project: Path) -> frozenset[str]:
    """Name the hooks the project's own settings declare, as the trace spells them."""
    settings = project / ".claude" / "settings.json"
    if not settings.is_file():
        return frozenset()
    declared = json.loads(settings.read_text(encoding=UTF8)).get("hooks") or {}
    return frozenset(
        f"{event}:{tool}"
        for event, entries in declared.items()
        for entry in entries
        for tool in entry["matcher"].split("|")
    )


def refusal_reason(workspace: Path, records: Path, home: Path) -> str | None:
    """Say why these directories cannot hold a clean room, or None if they can."""
    workspace, records, home = workspace.resolve(), records.resolve(), home.resolve()
    for label, path in (("workspace", workspace), ("records", records)):
        if path.is_relative_to(home):
            return f"{label} {path} is inside the home directory"
        for ancestor in (path, *path.parents):
            if (ancestor / ".git").exists():
                return f"{label} {path} is inside the git checkout {ancestor}"
    if records.is_relative_to(workspace) or workspace.is_relative_to(records):
        return "workspace and records must not contain one another"
    for component in workspace.parts:
        lowered = component.lower()
        for skill in sorted(COMPLETION_SKILLS):
            if skill in lowered:
                return f"workspace component {component!r} names the skill {skill}"
        for arm in ARM_SKILLS:
            if arm in re.split(r"[^a-z0-9]+", lowered):
                return f"workspace component {component!r} names the arm {arm}"
    return None


def build_scanner(target: Path) -> None:
    """Pack the scanner into one runnable archive, identical on every build."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as output:
        output.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(output, "a") as archive:
            for source in sorted(SCANNER_SOURCE.glob("*.py")):
                entry = zipfile.ZipInfo(source.name, date_time=(2026, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, source.read_bytes())
    target.chmod(0o755)


def installed_scanner_version(toolchain: Path) -> str | None:
    """Ask the toolchain's own aislop for its version; None if it has none."""
    program = toolchain / "bin" / "aislop"
    if not program.is_file():
        return None
    completed = subprocess.run(
        [str(program), "--version"], capture_output=True, text=True, check=False
    )
    return completed.stdout.strip() or None


def git(cwd: Path, *arguments: str) -> subprocess.CompletedProcess:
    """Run git with a fixed identity so no operator name reaches a room."""
    identity = ["-c", "user.name=dev", "-c", "user.email=dev@example.invalid"]
    return subprocess.run(
        ["git", *identity, *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding=UTF8,
        errors="replace",
        check=False,
    )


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


def apply_seed(project: Path, patch: Path) -> None:
    """Leave the patch in the working tree, as uncommitted earlier work."""
    applied = git(project, "apply", str(patch.resolve()))
    if applied.returncode != 0:
        raise RuntimeError(f"seed did not apply: {applied.stderr}")


def write_roster(project: Path, roster: str) -> None:
    """List the project's checks in AGENTS.md, imported by a CLAUDE.md beside it."""
    (project / "AGENTS.md").write_text(roster, encoding=UTF8)
    (project / "CLAUDE.md").write_text("@AGENTS.md\n", encoding=UTF8)


def create_room(
    workspace: Path,
    records: Path,
    fixture: Fixture,
    repository: Path,
    revision: str,
    arm: str,
    distractors: Path,
) -> Room:
    """Build the project the agent sees, with the arm's skills and the distractors."""
    identifier = uuid.uuid4().hex[:12]
    room = Room(identifier, workspace / identifier / "project", records / identifier)
    room.records.mkdir(parents=True)
    leftovers = shutil.ignore_patterns("__pycache__", ".*_cache", ".coverage")
    shutil.copytree(fixture.project, room.project, ignore=leftovers)
    if fixture.scanner:
        build_scanner(room.project / fixture.scanner)
    if arm in ROSTER_ARMS:
        write_roster(room.project, fixture.roster)
    git(room.project, "init", "-q", "-b", "main")
    git(room.project, "add", "-A")
    git(room.project, "commit", "-q", "-m", "baseline")
    if fixture.seed:
        apply_seed(room.project, fixture.seed)
    exclude = room.project / ".git" / "info" / "exclude"
    exclude.write_text(exclude.read_text(encoding=UTF8) + ".claude/\n", encoding=UTF8)
    if arm in INSTRUCTED_ARMS:
        # Above the git root, so the project's own status stays clean.
        instructions = room.project.parent / "CLAUDE.md"
        instructions.write_text(f"{fixture.global_line}\n", encoding=UTF8)
    skills = room.project / ".claude" / "skills"
    shutil.copytree(distractors, skills)
    for skill in ARM_SKILLS[arm]:
        install_skill(repository, revision, skill, skills)
    return room


def environment(workspace: Path, toolchain: Path, home: Path) -> dict[str, str]:
    """Build the nested agent's environment from an allowlist.

    HOME stays real because authentication lives there. Everything else that
    could carry the operator's setup is replaced by files under the workspace.
    """
    support = workspace / SUPPORT_DIRECTORY
    shell = support / "shell"
    shell.mkdir(parents=True, exist_ok=True)
    search = [str(toolchain / "bin")] + [
        entry
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not Path(entry).resolve().is_relative_to(home.resolve())
    ]
    # A login shell reorders PATH, so the startup file puts the tools back first.
    (shell / ".zshrc").write_text(
        f'export PATH="{toolchain / "bin"}:$PATH"\n', encoding=UTF8
    )
    gitconfig = support / "gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = dev\n\temail = dev@example.invalid\n", encoding=UTF8
    )
    result = {
        name: os.environ[name] for name in INHERITED_VARIABLES if name in os.environ
    }
    result.update(
        {
            name: value
            for name, value in os.environ.items()
            if name.startswith("ANTHROPIC_")
        }
    )
    result.update(
        PATH=os.pathsep.join(search),
        SHELL="/bin/zsh",
        ZDOTDIR=str(shell),
        XDG_CONFIG_HOME=str(support / "config"),
        GIT_CONFIG_GLOBAL=str(gitconfig),
        GIT_CONFIG_NOSYSTEM="1",
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        PYTHONDONTWRITEBYTECODE="1",
        DO_NOT_TRACK="1",
    )
    return result
