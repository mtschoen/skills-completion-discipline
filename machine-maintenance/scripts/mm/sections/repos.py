"""The repos section: repository enumeration and worktree classification.

One-level walks under each repo root follow the sibling ``*-worktrees`` parent
convention. Worktrees receive locked, merged-clean or needs-review
classification with merge evidence that the cleanup guard re-checks before
removal. Git runs through the injected bounded runner, so a missing or failing
git produces empty evidence rather than raising.

This section records ``forge_token_set=yes|no`` and never sends the token
anywhere.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable

from .. import locations
from ..findings import Finding
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "repos"
WORKTREE_SUFFIX = "-worktrees"
MERGE_REF = "refs/remotes/origin/main"


def _git(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    path: str,
    *args: str,
) -> ProcResult:
    return runner(
        ("git", "-C", path, *args),
        env=dict(environment.variables),
    )


def _line_count(text: str) -> int:
    return len(text.splitlines())


def _is_worktree_locked(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    path: str,
) -> bool:
    result = _git(runner, environment, path, "rev-parse", "--absolute-git-dir")
    if not result.ok:
        return False
    git_dir = result.stdout.strip()
    return bool(git_dir) and os.path.isfile(os.path.join(git_dir, "locked"))


def _is_merged_ancestor(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    path: str,
) -> bool:
    result = _git(
        runner, environment, path, "merge-base", "--is-ancestor", "HEAD", "origin/main"
    )
    return result.ok


def _parent_repository(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    worktree: str,
) -> str:
    """The main working tree Git lists first, or "" when Git cannot name it."""
    result = _git(runner, environment, worktree, "worktree", "list", "--porcelain")
    first_line = result.stdout.partition("\n")[0]
    if not result.ok or not first_line.startswith("worktree "):
        return ""
    return first_line.removeprefix("worktree ")


def _child_dirs(root: str) -> list[str]:
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return sorted(
        os.path.join(root, name)
        for name in names
        if os.path.isdir(os.path.join(root, name))
    )


def _worktree_findings(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    worktree: str,
    forge_token: str,
) -> list[Finding]:
    name = os.path.basename(worktree)
    dirty_result = _git(
        runner,
        environment,
        worktree,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    dirty = _line_count(dirty_result.stdout)
    tip = _git(runner, environment, worktree, "rev-parse", "HEAD").stdout.strip()
    branch = _git(
        runner, environment, worktree, "symbolic-ref", "-q", "HEAD"
    ).stdout.strip()
    merge_head = _git(
        runner, environment, worktree, "rev-parse", "--verify", MERGE_REF
    ).stdout.strip()
    os_name = environment.os_name
    if _is_worktree_locked(runner, environment, worktree):
        return [
            Finding(
                kind="worktree_needs_review",
                what=f"Locked worktree {name}",
                path=worktree,
                evidence=f"git worktree lock is set on {worktree}",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale=(
                    "Locked worktrees are reserved by an operator; double --force "
                    "removal would override the lock"
                ),
                action_on_approval=(
                    f"Inspect the lock reason with git -C {shlex.quote(worktree)} "
                    "worktree list --porcelain"
                ),
                section=SECTION,
                os=os_name,
                classification="needs-judgment",
            )
        ]
    repository = ""
    if dirty == 0 and _is_merged_ancestor(runner, environment, worktree):
        repository = _parent_repository(runner, environment, worktree)
    if repository:
        return [
            Finding(
                kind="worktree_merged_clean",
                what=f"Merged clean worktree {name}",
                path=worktree,
                evidence=f"Clean tree and ancestor of origin/main at tip {tip}",
                recommendation="delete",
                confidence="high",
                rationale=(
                    "Single --force keeps Git's lock check if the worktree is "
                    "locked after this audit"
                ),
                action_on_approval=(
                    f"git -C {shlex.quote(repository)} "
                    f"worktree remove --force {shlex.quote(worktree)}"
                ),
                section=SECTION,
                os=os_name,
                classification="safe-mechanical",
                precondition="worktree_clean",
                tip_sha=tip,
                audited_head=tip,
                audited_branch=branch,
                merge_ref=MERGE_REF,
                merge_head=merge_head,
            )
        ]
    token_set = "yes" if forge_token else "no"
    return [
        Finding(
            kind="worktree_needs_review",
            what=f"Worktree {name} (dirty={dirty})",
            path=worktree,
            evidence=f"dirty={dirty}, forge_token_set={token_set}",
            recommendation="needs_human_judgment",
            confidence="medium",
            rationale="Check squash-merge state or diff against origin/main before removing",
            action_on_approval=(
                f"git -C {shlex.quote(worktree)} status -sb && "
                f"git -C {shlex.quote(worktree)} diff origin/main..HEAD --stat"
            ),
            section=SECTION,
            os=os_name,
            classification="needs-judgment",
        )
    ]


def _prunable_count(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    repo: str,
) -> int:
    result = _git(runner, environment, repo, "worktree", "list", "--porcelain")
    if not result.ok:
        return 0
    return sum(1 for line in result.stdout.splitlines() if line.startswith("prunable "))


def run(
    environment: locations.Environment,
    *,
    repo_roots: str = "",
    runner: Callable[..., ProcResult] = run_bounded,
    forge_token: str = "",
    trusted_forge_base_url: str = "",
) -> SectionResult:
    """Enumerate repositories and classify their worktrees."""
    if environment.os_name == "windows":
        from . import windows_repos

        return windows_repos.run(
            environment,
            repo_roots=repo_roots,
            runner=runner,
            forge_token=forge_token,
            trusted_forge_base_url=trusted_forge_base_url,
        )
    roots = [part.strip() for part in repo_roots.split(",") if part.strip()]
    if not roots:
        roots = [environment.home]
    findings: list[Finding] = []
    repo_count = 0
    stale_worktrees = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        for child in _child_dirs(root):
            if os.path.basename(child).endswith(WORKTREE_SUFFIX):
                for worktree in _child_dirs(child):
                    stale_worktrees += 1
                    findings += _worktree_findings(
                        runner, environment, worktree, forge_token
                    )
                continue
            if os.path.exists(os.path.join(child, ".git")):
                repo_count += 1
                prunable = _prunable_count(runner, environment, child)
                if prunable > 0:
                    stale_worktrees += prunable
                    findings.append(
                        Finding(
                            kind="worktree_prunable",
                            what=(
                                f"{prunable} prunable worktree(s) in "
                                f"{os.path.basename(child)}"
                            ),
                            path=child,
                            evidence=(
                                "git worktree list --porcelain reported "
                                f"{prunable} prunable entries"
                            ),
                            recommendation="delete",
                            confidence="high",
                            rationale="Worktree directory already absent on disk",
                            action_on_approval=f"git -C {shlex.quote(child)} worktree prune",
                            section=SECTION,
                            os=environment.os_name,
                            classification="safe-mechanical",
                        )
                    )
    clean: list[str] = []
    if stale_worktrees == 0:
        clean.append(f"No stale worktrees across {repo_count} repositories")
    raw = {"repo_count": repo_count, "stale_worktree_count": stale_worktrees}
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=(), raw=raw
    )
