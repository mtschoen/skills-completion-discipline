"""Exact text of the PowerShell commands the Windows sections suggest.

The values carry an apostrophe, a dollar sign and a space. Every probe is
faked, so these run on any host.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from mm import locations
from mm.measure import TreeMeasure
from mm.proc import ProcResult
from mm.sections import disk_caches, windows_disk, windows_processes, windows_repos

NAME = "o'brien $x y"
QUOTED_NAME = "o''brien $x y"
HOME = f"C:\\Users\\{NAME}"
QUOTED_HOME = f"C:\\Users\\{QUOTED_NAME}"


class Probes:
    def __init__(self, values=None):
        self.values = values or {}

    def is_elevated(self):
        return False

    def query(self, name):
        return []

    def command(self, argv, timeout=15):
        return ProcResult(argv=argv, exit_code=1)

    def registry_values(self, hive, path):
        return self.values.get((hive, path), {})


class Directory:
    def __init__(self, path):
        self.path = path
        self.name = path.rsplit("\\", 1)[-1]

    def is_dir(self):
        return True


def disk_actions(values=None):
    temp = f"{HOME}\\AppData\\Local\\Temp"
    environment = locations.Environment(
        "windows",
        HOME,
        {"USERPROFILE": HOME, "LOCALAPPDATA": f"{HOME}\\AppData\\Local"},
    )
    result = windows_disk.run(
        environment,
        probes=Probes(values),
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=1),
        measure=lambda path, **kwargs: TreeMeasure(
            path=path,
            exists=True,
            size_bytes=1024**3,
            file_count=1,
            newest_mtime="2026-01-01T00:00:00Z",
            truncated=False,
            error=None,
        ),
        directory_exists=lambda path: True,
        file_exists=lambda path: False,
        list_dir=lambda path: (
            [Directory(f"{temp}\\pytest-of-user")] if path == temp else []
        ),
        skip_elevated=True,
    )
    return {item.kind: item.action_on_approval for item in result.findings}


def test_cache_removal_command_is_quoted() -> None:
    assert disk_actions()["cache_puppeteer"] == (
        f"Remove-Item -LiteralPath '{QUOTED_HOME}\\.cache\\puppeteer' -Recurse -Force"
    )


@pytest.mark.parametrize(
    ("user", "quoted_user"),
    [
        ("o'brien", "o''brien"),
        ("price $env x", "price $env x"),
        ("back`tick", "back`tick"),
        ("plain", "plain"),
    ],
    ids=["apostrophe", "dollar-and-space", "backtick", "ordinary"],
)
def test_browser_cache_removal_command_is_quoted(
    monkeypatch: pytest.MonkeyPatch, user: str, quoted_user: str
) -> None:
    local = f"C:\\Users\\{user}\\AppData\\Local"
    root = f"{local}\\Google\\Chrome\\User Data"
    leaf = f"{root}\\Default\\Cache"
    monkeypatch.setattr(disk_caches, "_profile_names", lambda path: ["Default"])
    result = windows_disk.run(
        locations.Environment(
            "windows",
            f"C:\\Users\\{user}",
            {"USERPROFILE": f"C:\\Users\\{user}", "LOCALAPPDATA": local},
        ),
        probes=Probes(),
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=1),
        measure=lambda path, **kwargs: TreeMeasure(
            path=path,
            exists=True,
            size_bytes=1024**3,
            file_count=1,
            newest_mtime="2026-01-01T00:00:00Z",
            truncated=False,
            error=None,
        ),
        directory_exists=lambda path: path.replace("/", "\\") in (root, leaf),
        file_exists=lambda path: False,
        list_dir=lambda path: [],
        skip_elevated=True,
    )

    assert [
        item.action_on_approval
        for item in result.findings
        if item.kind == "browser_cache_subdir"
    ] == [
        f"Remove-Item -LiteralPath 'C:\\Users\\{quoted_user}\\AppData\\Local"
        "\\Google\\Chrome\\User Data\\Default\\Cache' -Recurse -Force"
    ]


def test_pytest_temporary_directory_command_is_quoted() -> None:
    assert disk_actions()["temp_pytest_dirs"] == (
        f"Get-ChildItem -LiteralPath '{QUOTED_HOME}\\AppData\\Local\\Temp' "
        "-Filter 'pytest-of-*' -Directory | Remove-Item -Recurse -Force"
    )


def test_storage_sense_command_is_quoted() -> None:
    # The registry path is a constant, so no hostile value can reach this one.
    policy = (
        r"Software\Microsoft\Windows\CurrentVersion\StorageSense"
        r"\Parameters\StoragePolicy"
    )
    actions = disk_actions({("HKCU", policy): {"01": 1, "04": 1}})
    assert actions["storage_sense_temp_enabled"] == (
        f"Set-ItemProperty -LiteralPath 'HKCU:\\{policy}' -Name '04' -Value 0"
    )


def test_startup_entry_removal_command_is_quoted() -> None:
    run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    result = windows_processes.run(
        locations.Environment("windows", HOME, {"USERPROFILE": HOME}),
        probes=Probes({("HKCU", run_key): {NAME: '"C:\\Missing\\App.exe"'}}),
    )
    finding = next(
        item for item in result.findings if item.kind == "startup_missing_binary"
    )
    assert finding.action_on_approval == (
        f"Remove-ItemProperty -LiteralPath 'HKCU:\\{run_key}' -Name '{QUOTED_NAME}'"
    )


def repos_actions(home: Path, runner):
    environment = locations.Environment(
        "windows",
        str(home),
        {"USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData")},
    )
    result = windows_repos.run(environment, repo_roots=str(home), runner=runner)
    return {item.kind: item.action_on_approval for item in result.findings}


def test_gone_branch_command_quotes_every_branch(tmp_path: Path) -> None:
    repository = tmp_path / NAME
    (repository / ".git").mkdir(parents=True)

    def runner(argv, **kwargs):
        stdout = ""
        if "--format=%(refname:short)|%(upstream:track)|%(committerdate:iso8601)" in (
            argv
        ):
            stdout = f"{NAME}|[gone]|\nplain|[gone]|\n"
        elif "--abbrev-ref" in argv:
            stdout = "main"
        return ProcResult(argv=argv, exit_code=0, stdout=stdout)

    expected_repo = str(repository).replace("'", "''")
    assert repos_actions(tmp_path, runner)["repo_gone_branches"] == (
        f"git -C '{expected_repo}' branch -d '{QUOTED_NAME}' 'plain'"
    )


def test_empty_worktree_parent_command_is_quoted(tmp_path: Path) -> None:
    parent = tmp_path / f"{NAME}-worktrees"
    parent.mkdir()

    def runner(argv, **kwargs):
        return ProcResult(argv=argv, exit_code=1)

    expected_parent = str(parent).replace("'", "''")
    assert repos_actions(tmp_path, runner)["worktree_empty_parent"] == (
        f"Remove-Item -LiteralPath '{expected_parent}' -Force"
    )


@pytest.mark.parametrize(
    "quote",
    ["\u2018", "\u2019", "\u201a", "\u201b"],
    ids=["U+2018", "U+2019", "U+201A", "U+201B"],
)
def test_typographic_single_quote_in_a_path_is_doubled(
    tmp_path: Path, quote: str
) -> None:
    parent = tmp_path / f"o{quote}brien-worktrees"
    parent.mkdir()

    def runner(argv, **kwargs):
        return ProcResult(argv=argv, exit_code=1)

    expected_parent = str(parent).replace(quote, quote * 2).replace("'", "''")
    assert repos_actions(tmp_path, runner)["worktree_empty_parent"] == (
        f"Remove-Item -LiteralPath '{expected_parent}' -Force"
    )


def test_branch_name_cannot_close_its_literal_with_a_typographic_quote(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repo"
    (repository / ".git").mkdir(parents=True)

    def runner(argv, **kwargs):
        stdout = ""
        if "--format=%(refname:short)|%(upstream:track)|%(committerdate:iso8601)" in (
            argv
        ):
            stdout = "topic\u2019;Write-Output$HOME|[gone]|\n"
        elif "--abbrev-ref" in argv:
            stdout = "main"
        return ProcResult(argv=argv, exit_code=0, stdout=stdout)

    assert repos_actions(tmp_path, runner)["repo_gone_branches"] == (
        f"git -C '{repository}' branch -d 'topic\u2019\u2019;Write-Output$HOME'"
    )
