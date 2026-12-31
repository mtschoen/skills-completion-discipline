import shlex
import sys
from pathlib import Path

import pytest
from mm import locations
from mm.proc import ProcResult
from mm.sections import repos

requires_double_quotes_in_path = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows file systems forbid a double quote in a path name",
)

SPECIAL_PATH = "issue-159 $dollar `touch injected` \"double' single"


def _successful_runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
    return ProcResult(argv=tuple(argv), exit_code=0, stdout="head\n")


@requires_double_quotes_in_path
@pytest.mark.parametrize("locked", [False, True], ids=["review", "locked"])
def test_worktree_suggestions_round_trip_special_path_issue_159(
    tmp_path: Path, locked: bool
) -> None:
    repository = tmp_path / "repo"
    worktree = tmp_path / "repo-worktrees" / SPECIAL_PATH
    worktree.mkdir(parents=True)
    common_directory = repository / ".git"
    git_directory = common_directory / "worktrees" / "linked"
    git_directory.mkdir(parents=True)
    if locked:
        (git_directory / "locked").touch()

    def runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
        if "status" in argv:
            return ProcResult(argv=tuple(argv), exit_code=0, stdout=" M file\n")
        if "--absolute-git-dir" in argv:
            return ProcResult(
                argv=tuple(argv), exit_code=0, stdout=f"{git_directory}\n"
            )
        if "--git-common-dir" in argv:
            return ProcResult(
                argv=tuple(argv), exit_code=0, stdout=f"{common_directory}\n"
            )
        if "-z" in argv:
            return ProcResult(
                argv=tuple(argv),
                exit_code=0,
                stdout=f"worktree {repository}\0HEAD head\0\0worktree {worktree}\0HEAD head\0\0",
            )
        return _successful_runner(argv, timeout=timeout, env=env, cwd=cwd)

    finding = repos._worktree_findings(
        runner,
        locations.Environment(os_name="linux", home=str(tmp_path), variables={}),
        str(worktree),
        "",
    )[0]
    command = finding.action_on_approval.removeprefix("Inspect the lock reason with ")
    commands = command.split(" && ")

    assert [shlex.split(item)[2] for item in commands] == [str(worktree)] * len(
        commands
    )


@requires_double_quotes_in_path
def test_prunable_suggestion_round_trips_special_path_issue_159(
    tmp_path: Path,
) -> None:
    repository = tmp_path / SPECIAL_PATH
    repository.mkdir()
    (repository / ".git").touch()

    def runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=0, stdout="prunable gone\n")

    result = repos.run(
        locations.Environment(os_name="linux", home=str(tmp_path), variables={}),
        repo_roots=str(tmp_path),
        runner=runner,
    )

    assert shlex.split(result.findings[0].action_on_approval) == [
        "git",
        "-C",
        str(repository),
        "worktree",
        "prune",
    ]


@pytest.mark.parametrize(
    "bucket",
    [
        pytest.param("my $project-worktrees", id="sibling"),
        pytest.param(".worktrees/my $project", id="home-layout-issue-8417"),
    ],
)
def test_merged_clean_removal_names_the_parent_repository_issue_127(
    tmp_path: Path, bucket: str
) -> None:
    repository = tmp_path / "my $project"
    worktree = tmp_path / bucket / "merged $tree"
    worktree.mkdir(parents=True)
    (repository / ".git").mkdir(parents=True)
    listing = f"worktree {repository}\0HEAD head\0\0worktree {worktree}\0HEAD head\0\0"

    def runner(argv, *, timeout=15.0, env=None, cwd=None) -> ProcResult:
        if "status" in argv:
            return ProcResult(argv=tuple(argv), exit_code=0, stdout="")
        if argv == (
            "git",
            "-C",
            str(repository),
            "worktree",
            "list",
            "--porcelain",
            "-z",
        ):
            return ProcResult(argv=tuple(argv), exit_code=0, stdout=listing)
        if "--absolute-git-dir" in argv:
            return ProcResult(
                argv=tuple(argv),
                exit_code=0,
                stdout=f"{repository / '.git' / 'worktrees' / 'merged'}\n",
            )
        if "--git-common-dir" in argv:
            return ProcResult(
                argv=tuple(argv), exit_code=0, stdout=f"{repository / '.git'}\n"
            )
        return _successful_runner(argv, timeout=timeout, env=env, cwd=cwd)

    result = repos.run(
        locations.Environment(os_name="linux", home=str(tmp_path), variables={}),
        runner=runner,
    )

    (finding,) = result.findings
    assert (finding.kind, finding.path) == ("worktree_merged_clean", str(worktree))
    assert finding.action_on_approval == (
        f"git -C '{repository}' worktree remove --force '{worktree}'"
    )
