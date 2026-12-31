"""The repos section: repository enumeration and worktree classification.

Worktree discovery covers ``~/.worktrees/<repo>/<task>`` and older sibling
``<repo>-worktrees/<task>`` folders. Worktrees receive locked, merged-clean or needs-review
classification with merge evidence that the cleanup guard re-checks before
removal. Failed identity and registration probes on Git checkouts block
automatic removal.

This section records ``forge_token_set=yes|no`` and never sends the token
anywhere.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .. import locations
from ..findings import Finding
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "repos"
HOME_WORKTREES = ".worktrees"
WORKTREE_SUFFIX = "-worktrees"
MERGE_REF = "refs/remotes/origin/main"
COMMON_DIR = ("rev-parse", "--path-format=absolute", "--git-common-dir")


@dataclass(frozen=True)
class ParentWorktrees:
    repository: str = ""
    linked: frozenset[str] = frozenset()
    common_dir: str = ""
    failure: str = ""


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


def _without_extended_prefix(path: str) -> str:
    if os.name == "nt" and path.startswith("\\\\?\\"):
        tail = path[4:]
        return "\\\\" + tail[4:] if tail[:4].upper() == "UNC\\" else tail
    return path


def normalize_worktree_path(path: str) -> str:
    candidate = _without_extended_prefix(path)
    if "\0" in candidate or not os.path.isabs(candidate):
        return ""
    resolved = _without_extended_prefix(os.path.realpath(candidate))
    return os.path.normcase(os.path.normpath(resolved))


def is_standalone_clone(git_dir: str, common_dir: str) -> bool:
    normalized = normalize_worktree_path(git_dir)
    return bool(normalized) and normalized == normalize_worktree_path(common_dir)


def parse_worktree_list_z(stdout: str) -> tuple[str, frozenset[str]] | None:
    if not stdout.endswith("\0\0"):
        return None
    main_path = main_normalized = ""
    linked = set()
    for index, record in enumerate(stdout[:-2].split("\0\0")):
        header, *attributes = record.split("\0")
        if not header.startswith("worktree "):
            return None
        path = header.removeprefix("worktree ")
        normalized = normalize_worktree_path(path)
        if not normalized:
            return None
        if index == 0:
            main_path, main_normalized = path, normalized
        elif normalized != main_normalized and not any(
            field == "prunable" or field.startswith("prunable ") for field in attributes
        ):
            linked.add(normalized)
    return main_path, frozenset(linked)


def parent_worktrees(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    parent_repo: str,
) -> ParentWorktrees:
    if not parent_repo or not os.path.isdir(parent_repo):
        return ParentWorktrees()
    try:
        os.stat(os.path.join(parent_repo, ".git"))
    except FileNotFoundError:
        return ParentWorktrees()
    except OSError as exc:
        return ParentWorktrees(failure=f"Could not inspect {parent_repo}: {exc}")
    command = ("worktree", "list", "--porcelain", "-z")
    result = _git(runner, environment, parent_repo, *command)
    diagnostic = f"{parent_repo}: git {' '.join(command)}"
    if not result.ok:
        return ParentWorktrees(failure=f"{diagnostic} failed")
    parsed = parse_worktree_list_z(result.stdout)
    if parsed is None:
        return ParentWorktrees(failure=f"{diagnostic} returned uninterpretable output")
    main_path, linked = parsed
    if not linked:
        return ParentWorktrees(repository=main_path)
    result = _git(runner, environment, parent_repo, *COMMON_DIR)
    common_dir = normalize_worktree_path(git_path(result)) if result.ok else ""
    if not common_dir:
        return ParentWorktrees(
            failure=f"{parent_repo}: git {' '.join(COMMON_DIR)} failed or returned an invalid path"
        )
    return ParentWorktrees(main_path, linked, common_dir)


def git_path(result: ProcResult) -> str:
    return result.stdout.removesuffix("\n").removesuffix("\r")


def worktree_identity(
    worktree: str,
    parent_repo: str,
    parent_state: ParentWorktrees,
    git_dir: str,
    common_dir: str,
) -> tuple[str, str]:
    """Return the reason a checkout cannot be treated as a linked worktree."""
    if not normalize_worktree_path(git_dir) or not normalize_worktree_path(common_dir):
        return "blocked", "Git worktree identity probe returned an invalid path"
    if is_standalone_clone(git_dir, common_dir):
        return (
            "standalone-clone",
            "Checkout is a standalone clone, not a linked worktree",
        )
    if parent_state.failure:
        return "blocked", parent_state.failure
    if normalize_worktree_path(worktree) not in parent_state.linked:
        return (
            "unregistered-worktree",
            f"Expected parent repository {parent_repo!r} does not list this checkout as a linked worktree",
        )
    # A stale registration can still name a path now used by a different repo.
    if normalize_worktree_path(common_dir) != parent_state.common_dir:
        return (
            "unregistered-worktree",
            "Checkout belongs to a different repository than the one listing this path",
        )
    return "", ""


def _is_merged_ancestor(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    path: str,
) -> bool:
    result = _git(
        runner, environment, path, "merge-base", "--is-ancestor", "HEAD", "origin/main"
    )
    return result.ok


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


def _repository_entries(root: str, home_worktrees: str) -> Iterator[tuple[str, str]]:
    """Yield each checkout or worktree bucket, with a parent repo for buckets."""
    for child in _child_dirs(root):
        if os.path.abspath(child) == home_worktrees:
            for bucket in _child_dirs(child):
                yield bucket, os.path.join(root, os.path.basename(bucket))
        elif os.path.basename(child).endswith(WORKTREE_SUFFIX):
            yield child, child.removesuffix(WORKTREE_SUFFIX)
        else:
            yield child, ""


def _unix_worktree_identity(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    worktree: str,
    parent_repo: str,
    parent_state: ParentWorktrees,
    blocked: list[str] | None,
) -> tuple[str, str]:
    git_dir_result = _git(
        runner, environment, worktree, "rev-parse", "--absolute-git-dir"
    )
    common_dir_result = _git(runner, environment, worktree, *COMMON_DIR)
    git_dir, common_dir = git_path(git_dir_result), git_path(common_dir_result)
    if not git_dir_result.ok or not common_dir_result.ok:
        classification, reason = "blocked", "Git worktree identity probe failed"
    else:
        classification, reason = worktree_identity(
            worktree, parent_repo, parent_state, git_dir, common_dir
        )
    if (
        classification == "blocked"
        and reason != parent_state.failure
        and blocked is not None
        and os.path.lexists(os.path.join(worktree, ".git"))
    ):
        blocked.append(f"{worktree}: {reason}")
    return git_dir, reason


def _worktree_findings(
    runner: Callable[..., ProcResult],
    environment: locations.Environment,
    worktree: str,
    forge_token: str,
    *,
    parent_repo: str = "",
    parent_state: ParentWorktrees | None = None,
    blocked: list[str] | None = None,
) -> list[Finding]:
    name = os.path.basename(worktree)
    os_name = environment.os_name
    container = os.path.dirname(worktree)
    if not parent_repo and container.endswith(WORKTREE_SUFFIX):
        parent_repo = container.removesuffix(WORKTREE_SUFFIX)
    if parent_state is None:
        parent_state = parent_worktrees(runner, environment, parent_repo)
        if blocked is not None and parent_state.failure:
            blocked.append(parent_state.failure)
    git_dir, reason = _unix_worktree_identity(
        runner, environment, worktree, parent_repo, parent_state, blocked
    )
    if reason:
        return [
            Finding(
                kind="worktree_needs_review",
                what=f"Inspect checkout {name}",
                path=worktree,
                evidence=reason,
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Verify checkout identity before considering removal",
                action_on_approval=(
                    f"git -C {shlex.quote(worktree)} status -sb && "
                    f"git -C {shlex.quote(worktree)} remote -v"
                ),
                section=SECTION,
                os=os_name,
                classification="needs-judgment",
            )
        ]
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
    if os.path.isfile(os.path.join(git_dir, "locked")):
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
    if (
        dirty_result.ok
        and dirty == 0
        and _is_merged_ancestor(runner, environment, worktree)
    ):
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
                    f"git -C {shlex.quote(parent_state.repository)} "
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
    if not dirty_result.ok and blocked is not None:
        blocked.append(f"{worktree}: git status --porcelain failed")
    dirty_text = str(dirty) if dirty_result.ok else "unknown"
    token_set = "yes" if forge_token else "no"
    return [
        Finding(
            kind="worktree_needs_review",
            what=f"Worktree {name} (dirty={dirty_text})",
            path=worktree,
            evidence=f"dirty={dirty_text}, forge_token_set={token_set}",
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
    home_worktrees = os.path.join(os.path.abspath(environment.home), HOME_WORKTREES)
    findings: list[Finding] = []
    blocked: list[str] = []
    repo_count = 0
    stale_worktrees = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        for child, parent_repo in _repository_entries(root, home_worktrees):
            if parent_repo:
                worktrees = _child_dirs(child)
                if not worktrees:
                    continue
                parent_state = parent_worktrees(runner, environment, parent_repo)
                if parent_state.failure:
                    blocked.append(parent_state.failure)
                for worktree in worktrees:
                    stale_worktrees += 1
                    findings += _worktree_findings(
                        runner,
                        environment,
                        worktree,
                        forge_token,
                        parent_repo=parent_repo,
                        parent_state=parent_state,
                        blocked=blocked,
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
    if stale_worktrees == 0 and not blocked:
        clean.append(f"No stale worktrees across {repo_count} repositories")
    raw = {"repo_count": repo_count, "stale_worktree_count": stale_worktrees}
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=tuple(blocked), raw=raw
    )
