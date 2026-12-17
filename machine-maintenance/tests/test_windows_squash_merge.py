import io
import json
import urllib.parse
from pathlib import Path

import pytest
from mm import findings as findings_writer
from mm import locations
from mm.proc import run_bounded
from mm.sections import forge, windows_repos
from test_windows_audit_failures import (
    _create_merged_worktree,
    _git_environment,
    _run_git,
)

PROBE = r"""
$ErrorActionPreference = 'Stop'

if ($env:MM_LEGACY_GIT -eq '1') {
    $nativeGit = (Get-Command git -CommandType Application | Select-Object -First 1).Source
    function git {
        if ($args -contains '--no-lazy-fetch') {
            [Console]::Error.WriteLine('unknown option: --no-lazy-fetch')
            $global:LASTEXITCODE = 129
        } elseif ($args -contains '--stdin') {
            $input | & $nativeGit @args
        } else {
            & $nativeGit @args
        }
    }
}

if ($env:MM_PROOF_COUNT_FAULT) {
    $nativeGit = (Get-Command git -CommandType Application | Select-Object -First 1).Source
    function git {
        if ($args -notcontains '--stdin') {
            & $nativeGit @args
        } elseif ($env:MM_PROOF_COUNT_FAULT -eq 'absent') {
            # Git succeeds, but its count never reaches the caller.
            $input | & $nativeGit @args | Out-Null
        } else {
            $input | & $nativeGit @args
            '0'
        }
    }
}

function Invoke-RestMethod {
    [CmdletBinding()]
    param([uri]$Uri, [hashtable]$Headers, [string]$Method, [int]$TimeoutSec, [int]$MaximumRedirection)
    if ($Uri.GetLeftPart('Path') -ne 'https://trusted.example/api/v1/repos/team/project/pulls' -or
        $Headers.Authorization -ne 'token synthetic-token' -or $Method -ne 'Get' -or
        $Uri.Query -notmatch '[?&]state=closed(?:&|$)') {
        throw 'Unexpected forge request'
    }
    $unfetchedMerge = @{ merged = $true; head = @{ sha = $env:MM_TIP }; merge_commit_sha = $env:MM_UNFETCHED_MERGE }
    switch ($env:MM_FORGE_RESPONSE) {
        'failure' { throw 'Synthetic forge outage' }
        'empty' { return ,@() }
        'missing-head' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') { return ,@() }
            return ,@(@{ merged = $true; head = @{ sha = '1' * 40 }; merge_commit_sha = $env:MM_MERGE_RESULT })
        }
        'unfetched-merge' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') { return ,@() }
            return ,@($unfetchedMerge)
        }
        'merged' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') { return ,@() }
            return ,@(@{ merged = $true; head = @{ sha = $env:MM_TIP }; merge_commit_sha = $env:MM_MERGE_RESULT })
        }
        'older' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') {
                return ,@(@{ merged = $true; head = @{ sha = $env:MM_TIP }; merge_commit_sha = $env:MM_MERGE_RESULT })
            }
            if ($Uri.Query -match '[?&]page=3(?:&|$)') { return ,@() }
            return ,@(1..50 | ForEach-Object { @{ merged = $false; head = @{ sha = $env:MM_TIP } } })
        }
        'unrelated-merge' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') { return ,@() }
            return ,@(@{ merged = $true; head = @{ sha = $env:MM_MERGE_RESULT }; merge_commit_sha = $env:MM_MERGE_RESULT })
        }
        'other-branch' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') { return ,@() }
            $page = @(1..49 | ForEach-Object { @{ merged = $false; head = @{ sha = $env:MM_TIP } } })
            $page += @{ merged = $true; head = @{ sha = $env:MM_TIP }; merge_commit_sha = $env:MM_MERGE_RESULT }
            return ,$page
        }
        'proven-before-outage' {
            if ($Uri.Query -match '[?&]page=2(?:&|$)') { throw 'Synthetic forge outage' }
            $page = @($unfetchedMerge)
            $page += @(1..48 | ForEach-Object { @{ merged = $false; head = @{ sha = $env:MM_TIP } } })
            $page += @{ merged = $true; head = @{ sha = $env:MM_TIP }; merge_commit_sha = $env:MM_MERGE_RESULT }
            return ,$page
        }
        default { throw 'Unexpected forge response mode' }
    }
}

if ($env:MM_FORGE_RESPONSE -in 'merged', 'older', 'other-branch') {
    . $env:MM_REPOS_PS1
    Test-SquashMergedTip -RepoPath $env:MM_REPOSITORY -TipSha $env:MM_TIP `
        -ForgeToken synthetic-token -TrustedForgeBaseUrl https://trusted.example |
        ConvertTo-Json
} else {
    & $env:MM_AUDIT_PS1 -OutputDir $env:MM_OUTPUT -Sections repos `
        -ForgeToken synthetic-token -TrustedForgeBaseUrl https://trusted.example
}
"""


@pytest.fixture
def divergent_worktree(tmp_path: Path) -> tuple[Path, Path, str]:
    home = tmp_path / "home"
    home.mkdir()
    worktree, _ = _create_merged_worktree(home, home, "project")
    repository = home / "project"
    # Two sibling commits stand in for the PR tip and the squash commit.
    for path, message in ((repository, "squashed"), (worktree, "pull request")):
        _run_git(
            home,
            "-C",
            str(path),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            message,
        )
    _run_git(
        home, "-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD"
    )
    tip = _run_git(home, "-C", str(worktree), "rev-parse", "HEAD").stdout.strip()
    return home, repository, tip


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class _ForgeOpener:
    def __init__(self, mode: str, tip: str, merge: str, unfetched: str):
        self.mode, self.tip, self.merge, self.unfetched = mode, tip, merge, unfetched

    def _page(self, page: int) -> list[dict]:
        merged = {
            "merged": True,
            "head": {"sha": self.tip},
            "merge_commit_sha": self.merge,
        }
        unfetched = {
            "merged": True,
            "head": {"sha": self.tip},
            "merge_commit_sha": self.unfetched,
        }
        missing = {
            "merged": True,
            "head": {"sha": "1" * 40},
            "merge_commit_sha": self.merge,
        }
        unrelated = {
            "merged": True,
            "head": {"sha": self.merge},
            "merge_commit_sha": self.merge,
        }
        filler = [{"merged": False, "head": {"sha": self.tip}} for _ in range(50)]
        if self.mode == "failure" or (
            self.mode == "proven-before-outage" and page == 2
        ):
            raise OSError("Synthetic forge outage")
        if self.mode == "empty":
            return []
        if self.mode == "missing-head":
            return [] if page == 2 else [missing]
        if self.mode == "unfetched-merge":
            return [] if page == 2 else [unfetched]
        if self.mode == "merged":
            return [] if page == 2 else [merged]
        if self.mode == "older":
            return [] if page == 3 else ([merged] if page == 2 else filler)
        if self.mode == "unrelated-merge":
            return [] if page == 2 else [unrelated]
        if self.mode == "other-branch":
            return [] if page == 2 else [*filler[:49], merged]
        if self.mode == "proven-before-outage":
            return [unfetched, *filler[:48], merged]
        raise AssertionError(self.mode)

    def open(self, request, timeout: int) -> _Response:
        assert timeout == 10
        parsed = urllib.parse.urlsplit(request.full_url)
        assert parsed.path == "/api/v1/repos/team/project/pulls"
        assert request.get_header("Authorization") == "token synthetic-token"
        assert request.get_method() == "GET"
        query = urllib.parse.parse_qs(parsed.query)
        assert query["state"] == ["closed"]
        page = int(query.get("page", ["1"])[0])
        return _Response(json.dumps(self._page(page)).encode("utf-8"))


def _run_probe(
    tmp_path: Path,
    worktree: tuple[Path, Path, str],
    origin: str,
    forge_response: str,
    *,
    unfetched_merge: str = "2" * 40,
    legacy_git: bool = False,
    proof_count_fault: str = "",
) -> str:
    home, repository, tip = worktree
    _run_git(home, "-C", str(repository), "remote", "add", "origin", origin)
    merge = _run_git(home, "-C", str(repository), "rev-parse", "HEAD").stdout.strip()
    environment = _git_environment(home)

    def runner(argv, **kwargs):
        argv = tuple(argv)
        if legacy_git and "--no-lazy-fetch" in argv:
            from mm.proc import ProcResult

            return ProcResult(argv, 129, stderr="unknown option: --no-lazy-fetch")
        kwargs.pop("env", None)
        result = run_bounded(argv, env=environment, **kwargs)
        if proof_count_fault and "--stdin" in argv:
            from mm.proc import ProcResult

            output = "" if proof_count_fault == "absent" else result.stdout + "0\n"
            return ProcResult(argv, result.exit_code, output, result.stderr)
        return result

    opener = _ForgeOpener(forge_response, tip, merge, unfetched_merge)
    if forge_response in {"merged", "older", "other-branch"}:
        return json.dumps(
            forge.squash_merged_tip(
                str(repository),
                tip,
                "synthetic-token",
                "https://trusted.example",
                runner=runner,
                opener=opener,
                environment=environment,
            )
        )
    result = windows_repos.run(
        locations.Environment("windows", str(home), environment),
        repo_roots=str(home),
        runner=runner,
        forge_token="synthetic-token",
        trusted_forge_base_url="https://trusted.example",
        forge_opener=opener,
    )
    output = tmp_path / "out"
    findings_writer.publish(
        output,
        os_name="windows",
        findings=result.findings,
        clean=[f"[repos] {line}" for line in result.clean],
        blocked=[f"[repos] {line}" for line in result.blocked],
        raw={"repos": result.raw},
    )
    return ""


@pytest.mark.parametrize(
    ("origin", "forge_response", "legacy_git"),
    [
        pytest.param(
            "gitea@origin.example:team/project.git", "merged", False, id="ssh-issue-92"
        ),
        pytest.param(
            "https://origin.example/team/project", "merged", False, id="https"
        ),
        pytest.param(
            "https://origin.example/team/project",
            "merged",
            True,
            id="https-legacy-git-issue-92",
        ),
        pytest.param(
            "https://origin.example/team/project.git", "older", False, id="page-two"
        ),
    ],
)
def test_forge_recognizes_squash_merged_tip(
    tmp_path: Path,
    divergent_worktree: tuple[Path, Path, str],
    origin: str,
    forge_response: str,
    legacy_git: bool,
) -> None:
    assert json.loads(
        _run_probe(
            tmp_path, divergent_worktree, origin, forge_response, legacy_git=legacy_git
        )
    )


def test_forge_rejects_tip_merged_only_to_another_branch(
    tmp_path: Path,
    divergent_worktree: tuple[Path, Path, str],
) -> None:
    home, repository, _ = divergent_worktree
    _run_git(
        home,
        "-C",
        str(repository),
        "update-ref",
        "refs/remotes/origin/main",
        "HEAD^",
    )

    assert not json.loads(
        _run_probe(
            tmp_path,
            divergent_worktree,
            "gitea@origin.example:team/project.git",
            "other-branch",
        )
    )


@pytest.mark.parametrize(
    ("forge_response", "classification"),
    [
        pytest.param("failure", "blocked", id="forge-outage-issue-92"),
        pytest.param("missing-head", "blocked", id="missing-local-head"),
        pytest.param("unfetched-merge", "blocked", id="unfetched-merge-issue-92"),
        pytest.param(
            "proven-before-outage",
            "merged-safe-to-remove",
            id="proof-after-unfetched-merge-before-outage-issue-92",
        ),
        pytest.param("empty", "unmerged-WIP", id="successful-no-match"),
    ],
)
def test_audit_reports_forge_lookup_outcome(
    tmp_path: Path,
    divergent_worktree: tuple[Path, Path, str],
    forge_response: str,
    classification: str,
) -> None:
    _run_probe(
        tmp_path,
        divergent_worktree,
        "https://origin.example/team/project",
        forge_response,
    )
    output = tmp_path / "out"
    raw = json.loads((output / "raw" / "repos.json").read_text(encoding="utf-8-sig"))
    assert [row["classification"] for row in raw["worktrees"]] == [classification]
    if classification == "merged-safe-to-remove":
        findings = json.loads(
            (output / "findings.json").read_text(encoding="utf-8-sig")
        )
        merged = next(
            item for item in findings if item["kind"] == "worktree_merged_clean"
        )
        assert merged["merge_proof"] == "squash_merged"
    report = (output / "report.md").read_text(encoding="utf-8-sig")
    blocked = report.split("## Blocked or skipped", maxsplit=1)[1]
    assert ("[repos]" in blocked) == (classification == "blocked")


@pytest.mark.parametrize(
    ("proof_count_fault", "classification"),
    [
        pytest.param("", "unmerged-WIP", id="delivered-count-control"),
        pytest.param("absent", "blocked", id="absent-count-issue-124"),
        pytest.param("extra-zero", "blocked", id="extra-count-line-issue-124"),
    ],
)
def test_audit_requires_one_delivered_proof_count(
    tmp_path: Path,
    divergent_worktree: tuple[Path, Path, str],
    proof_count_fault: str,
    classification: str,
) -> None:
    # The only merged head is an ancestor of origin/main, so the tip stays unmerged.
    _run_probe(
        tmp_path,
        divergent_worktree,
        "https://origin.example/team/project",
        "unrelated-merge",
        proof_count_fault=proof_count_fault,
    )
    output = tmp_path / "out"
    raw = json.loads((output / "raw" / "repos.json").read_text(encoding="utf-8-sig"))
    findings = json.loads((output / "findings.json").read_text(encoding="utf-8-sig"))
    assert (
        [row["classification"] for row in raw["worktrees"]],
        [item["kind"] for item in findings if item["kind"] == "worktree_merged_clean"],
    ) == ([classification], [])
    report = (output / "report.md").read_text(encoding="utf-8-sig")
    blocked = report.split("## Blocked or skipped", maxsplit=1)[1]
    assert ("Could not compare the worktree tip" in blocked) == (
        classification == "blocked"
    )


@pytest.mark.parametrize(
    ("legacy_git", "blocked_reason"),
    [
        pytest.param(
            False, "Could not verify pull request merge ancestry", id="current-git"
        ),
        pytest.param(
            True, "requires Git with --no-lazy-fetch support", id="legacy-git-issue-92"
        ),
    ],
)
def test_audit_blocks_unfetched_merge_without_fetching(
    tmp_path: Path,
    divergent_worktree: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    legacy_git: bool,
    blocked_reason: str,
) -> None:
    source_home, source, tip = divergent_worktree
    _run_git(source_home, "-C", str(source), "branch", "pull-request", tip)
    _run_git(source_home, "-C", str(source), "config", "uploadpack.allowFilter", "true")
    home = tmp_path / "partial-home"
    home.mkdir()
    repository = home / "project"
    _run_git(
        home,
        "clone",
        "--filter=blob:none",
        "--origin",
        "promisor",
        source.as_uri(),
        str(repository),
    )
    worktree_parent = home / "project-worktrees"
    worktree_parent.mkdir()
    _run_git(
        home,
        "-C",
        str(repository),
        "worktree",
        "add",
        "--detach",
        str(worktree_parent / "pull-request"),
        tip,
    )
    _run_git(
        home, "-C", str(repository), "update-ref", "refs/remotes/origin/main", "HEAD"
    )

    # Only the file promisor has this commit, which was created after cloning.
    unfetched_merge = _run_git(
        source_home,
        "-C",
        str(source),
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit-tree",
        "HEAD^{tree}",
        "-p",
        "HEAD",
        "-m",
        "unfetched squash",
    ).stdout.strip()
    _run_git(
        source_home,
        "-C",
        str(source),
        "update-ref",
        "refs/heads/unfetched",
        unfetched_merge,
    )
    pack_directory = repository / ".git" / "objects" / "pack"
    packs_before = set(pack_directory.glob("*.pack"))
    assert packs_before
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "0")

    _run_probe(
        tmp_path,
        (home, repository, tip),
        "gitea@origin.example:team/project.git",
        "unfetched-merge",
        unfetched_merge=unfetched_merge,
        legacy_git=legacy_git,
    )

    raw = tmp_path / "out" / "raw" / "repos.json"
    findings = json.loads(raw.read_text(encoding="utf-8-sig"))
    classifications = [row["classification"] for row in findings["worktrees"]]
    new_packs = set(pack_directory.glob("*.pack")) - packs_before
    assert (classifications, new_packs) == (["blocked"], set())
    report = (tmp_path / "out" / "report.md").read_text(encoding="utf-8-sig")
    assert blocked_reason in report.split("## Blocked or skipped", maxsplit=1)[1]
