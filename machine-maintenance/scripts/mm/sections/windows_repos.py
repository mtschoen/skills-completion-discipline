"""Windows repository, worktree, branch and stray-checkout audit."""

from __future__ import annotations

import os
from collections.abc import Callable

from .. import locations
from ..findings import Finding
from ..proc import ProcResult, run_bounded
from . import SectionResult, forge
from .powershell import powershell_literal
from .repos import (
    COMMON_DIR,
    HOME_WORKTREES,
    WORKTREE_SUFFIX,
    git_path,
    parent_worktrees,
    worktree_identity,
)

SECTION = "repos"
MERGE_REF = "refs/remotes/origin/main"


def _git(runner, environment, path, *arguments):
    return runner(("git", "-C", path, *arguments), env=dict(environment.variables))


def _children(root: str):
    return sorted(os.path.join(root, name) for name in os.listdir(root))


def _git_entry(path: str) -> bool:
    os.stat(os.path.join(path, ".git"))
    return True


def _review(worktree, branch, parent, dirty, status, *, identity_reason=""):
    dirty_text = "unknown" if dirty is None else str(dirty)
    inspect = f"git -C {powershell_literal(worktree)}"
    return Finding(
        kind="worktree_needs_review",
        what=f"Worktree {os.path.basename(worktree)} ({branch}, status: {status}, dirty: {dirty_text})",
        path=worktree,
        evidence=(
            f"Parent: {parent}, branch: {branch}, dirty files: {dirty_text}, classification: {status}"
            + (f"; {identity_reason}" if identity_reason else "")
        ),
        recommendation="needs_human_judgment",
        confidence="medium",
        rationale=(
            "Verify checkout identity before considering removal"
            if identity_reason
            else "Worktree has uncommitted changes or non-ancestor commits requiring diff review or squash-merge verification"
        ),
        action_on_approval=(
            f"{inspect} status -sb; {inspect} "
            + ("remote -v" if identity_reason else "diff origin/main..HEAD --stat")
        ),
        section=SECTION,
        os="windows",
        classification="needs-judgment",
    )


def _worktree_probes(runner, environment, worktree):
    remote_main = _git(
        runner, environment, worktree, "show-ref", "--verify", "--quiet", MERGE_REF
    )
    if not remote_main.ok and not (
        remote_main.exit_code == 1
        and not remote_main.error
        and not remote_main.timed_out
    ):
        return {}, f"{worktree}: git show-ref --verify --quiet {MERGE_REF} failed"
    commands = {
        "branch": ("rev-parse", "--abbrev-ref", "HEAD"),
        "branch_ref": ("symbolic-ref", "-q", "HEAD"),
        "tip": ("rev-parse", "HEAD"),
        "merge_head": ("rev-parse", "--verify", MERGE_REF),
        "status": (
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignore-submodules=none",
        ),
        "git_dir": ("rev-parse", "--absolute-git-dir"),
        "common_dir": COMMON_DIR,
        "ancestry": ("merge-base", "--is-ancestor", "HEAD", "origin/main"),
    }
    if remote_main.exit_code == 1:
        commands.pop("merge_head")
        commands.pop("ancestry")
    results = {
        name: _git(runner, environment, worktree, *arguments)
        for name, arguments in commands.items()
    }
    for name, result in results.items():
        legitimate = (
            name in ("branch_ref", "merge_head", "ancestry")
            and result.exit_code == 1
            and not result.error
            and not result.timed_out
        )
        if not result.ok and not legitimate:
            command = "git " + " ".join(commands[name])
            return {}, f"{worktree}: {command} failed"
    return results, ""


def _worktree(
    runner, environment, worktree, parent, parent_state, token, trusted_url, opener
):
    results, failure = _worktree_probes(runner, environment, worktree)
    branch, dirty = "", None
    if failure:
        classification, reason = "blocked", failure
    else:
        git_dir = git_path(results["git_dir"])
        common_dir = git_path(results["common_dir"])
        classification, reason = worktree_identity(
            worktree, parent, parent_state, git_dir, common_dir
        )
        if classification == "blocked" and reason != parent_state.failure:
            failure = f"{worktree}: {reason}"
        if classification != "blocked":
            branch = results["branch"].stdout.strip()
            dirty = len(results["status"].stdout.splitlines())
    if classification:
        summary = {
            "path": worktree,
            "parent_repo": parent,
            "branch": branch,
            "dirty_files": dirty,
            "classification": classification,
        }
        return (
            summary,
            _review(
                worktree, branch, parent, dirty, classification, identity_reason=reason
            ),
            failure,
        )

    branch_ref = results["branch_ref"].stdout.strip()
    tip = results["tip"].stdout.strip()
    merge_head = results["merge_head"].stdout.strip() if "merge_head" in results else ""
    locked = os.path.isfile(os.path.join(git_dir, "locked"))
    ancestor = results["ancestry"].ok if "ancestry" in results else False
    squash = False
    lookup_blocked = ""
    if token and not ancestor and not locked and dirty == 0:
        try:
            if not tip or not os.path.isdir(parent):
                raise forge.ForgeLookupError(
                    "Worktree tip or parent repository is unavailable"
                )
            squash = forge.squash_merged_tip(
                parent,
                tip,
                token,
                trusted_url,
                runner=runner,
                opener=opener,
                environment=dict(environment.variables),
            )
        except forge.ForgeLookupError as exc:
            lookup_blocked = str(exc)
    if locked:
        classification = "locked"
    elif dirty:
        classification = "unmerged-WIP"
    elif ancestor or squash:
        classification = "merged-safe-to-remove"
    elif lookup_blocked:
        classification = "blocked"
    elif not token:
        classification = "unknown"
    else:
        classification = "unmerged-WIP"
    summary = {
        "path": worktree,
        "parent_repo": parent,
        "branch": branch,
        "dirty_files": dirty,
        "classification": classification,
    }
    blocked = (
        f"Could not verify squash merge for {worktree}: {lookup_blocked}"
        if lookup_blocked
        else ""
    )
    if classification != "merged-safe-to-remove":
        return (
            summary,
            _review(worktree, branch, parent, dirty, classification),
            blocked,
        )
    finding = Finding(
        kind="worktree_merged_clean",
        what=f"Merged clean worktree {os.path.basename(worktree)} ({branch})",
        path=worktree,
        evidence=f"Clean working tree; branch tip {tip} is merged into origin/main",
        recommendation="delete",
        confidence="high",
        rationale="Worktree is clean and its commits have landed on origin/main; single --force keeps Git's lock check",
        action_on_approval=f"git -C {powershell_literal(parent)} worktree remove --force {powershell_literal(worktree)}",
        section=SECTION,
        os="windows",
        classification="safe-mechanical",
        precondition="worktree_clean",
        tip_sha=tip,
        audited_head=tip,
        audited_branch=branch_ref,
        merge_ref=MERGE_REF,
        merge_head=merge_head,
        merge_proof="squash_merged" if squash else "ancestor",
    )
    return summary, finding, blocked


def _repo(runner, environment, repository):
    findings = []
    branch_result = _git(
        runner, environment, repository, "rev-parse", "--abbrev-ref", "HEAD"
    )
    if not branch_result.ok and (branch_result.error or branch_result.timed_out):
        return None, [], [f"{repository}: git rev-parse --abbrev-ref HEAD failed"]
    if not branch_result.ok:
        return (
            None,
            [
                Finding(
                    kind="repo_corrupt_git",
                    what=f"Corrupt or unreadable .git in {repository}",
                    path=repository,
                    evidence="git rev-parse HEAD failed",
                    recommendation="needs_human_judgment",
                    confidence="high",
                    rationale="Broken git directory cannot be inspected normally",
                    action_on_approval=f"Inspect {repository}\\.git",
                    section=SECTION,
                    os="windows",
                    classification="needs-judgment",
                )
            ],
            [],
        )
    status_result = _git(
        runner,
        environment,
        repository,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    if not status_result.ok:
        return (
            {
                "path": repository,
                "branch": branch_result.stdout.strip(),
                "dirty_files": None,
                "local_branches": None,
                "gone_branches": None,
                "prunable_wts": None,
            },
            [],
            [f"{repository}: git status --porcelain failed"],
        )
    dirty = len(status_result.stdout.splitlines())
    branch_list_result = _git(
        runner,
        environment,
        repository,
        "branch",
        "--format=%(refname:short)|%(upstream:track)|%(committerdate:iso8601)",
    )
    if not branch_list_result.ok:
        return (
            {
                "path": repository,
                "branch": branch_result.stdout.strip(),
                "dirty_files": None,
                "local_branches": None,
                "gone_branches": None,
                "prunable_wts": None,
            },
            [],
            [f"{repository}: git branch --format failed"],
        )
    branches = branch_list_result.stdout.splitlines()
    gone = [
        line.split("|", 2)[0]
        for line in branches
        if len(line.split("|", 2)) >= 2 and "[gone]" in line.split("|", 2)[1]
    ]
    if gone:
        findings.append(
            Finding(
                kind="repo_gone_branches",
                what=f"{len(gone)} [gone] branch(es) in {os.path.basename(repository)}",
                path=repository,
                evidence=f"Branches with deleted upstream: {', '.join(gone)}",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Verify whether [gone] branches were squash-merged before deleting",
                action_on_approval=f"git -C {powershell_literal(repository)} branch -d {' '.join(map(powershell_literal, gone))}",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    porcelain_result = _git(
        runner, environment, repository, "worktree", "list", "--porcelain"
    )
    if not porcelain_result.ok:
        return (
            {
                "path": repository,
                "branch": branch_result.stdout.strip(),
                "dirty_files": None,
                "local_branches": None,
                "gone_branches": None,
                "prunable_wts": None,
            },
            [],
            [f"{repository}: git worktree list --porcelain failed"],
        )
    porcelain = porcelain_result.stdout
    prunable = sum(line.startswith("prunable ") for line in porcelain.splitlines())
    if prunable:
        findings.append(
            Finding(
                kind="worktree_prunable",
                what=f"{prunable} prunable worktree registration(s) in {os.path.basename(repository)}",
                path=repository,
                evidence=f"git worktree list --porcelain reported {prunable} prunable entry/entries",
                recommendation="delete",
                confidence="high",
                rationale="Worktree directory is gone; prune removes stale metadata",
                action_on_approval=f"git -C {powershell_literal(repository)} worktree prune",
                section=SECTION,
                os="windows",
                classification="safe-mechanical",
            )
        )
    summary = {
        "path": repository,
        "branch": branch_result.stdout.strip(),
        "dirty_files": dirty,
        "local_branches": len(branches),
        "gone_branches": len(gone),
        "prunable_wts": prunable,
    }
    return summary, findings, []


def run(
    environment: locations.Environment,
    *,
    repo_roots: str = "",
    runner: Callable[..., ProcResult] = run_bounded,
    forge_token: str = "",
    trusted_forge_base_url: str = "",
    forge_opener=None,
) -> SectionResult:
    roots = [part.strip() for part in repo_roots.split(",") if part.strip()] or [
        environment.home
    ]
    home_worktrees = os.path.join(os.path.abspath(environment.home), HOME_WORKTREES)
    effective_roots = set()
    repositories = set()
    worktree_parents = []
    parent_keys = set()
    findings, clean, blocked = [], [], []
    scan_incomplete = False
    for root in roots:
        if not os.path.isdir(root):
            continue
        full = os.path.abspath(root)
        if full.casefold() in effective_roots:
            continue
        effective_roots.add(full.casefold())
        try:
            children = _children(full)
        except OSError as exc:
            scan_incomplete = True
            blocked.append(f"Could not inspect {full}: {exc}")
            continue
        for child in children:
            if not os.path.isdir(child):
                continue
            if child.endswith(WORKTREE_SUFFIX):
                if child.casefold() not in parent_keys:
                    parent_keys.add(child.casefold())
                    worktree_parents.append(
                        (child, child.removesuffix(WORKTREE_SUFFIX))
                    )
                continue
            try:
                if child.casefold() == home_worktrees.casefold():
                    worktree_parents.extend(
                        (bucket, os.path.join(full, os.path.basename(bucket)))
                        for bucket in _children(child)
                        if os.path.isdir(bucket)
                    )
                    continue
                has_git = _git_entry(child)
            except FileNotFoundError:
                has_git = False
            except OSError as exc:
                scan_incomplete = True
                blocked.append(f"Could not inspect {child}: {exc}")
                continue
            if has_git:
                repositories.add(child)
    repo_rows, worktree_rows = [], []
    stale = gone_total = master_count = 0
    for repository in sorted(repositories):
        summary, found, failed = _repo(runner, environment, repository)
        findings += found
        blocked += failed
        if summary is None:
            continue
        repo_rows.append(summary)
        if failed:
            continue
        stale += summary["prunable_wts"]
        gone_total += summary["gone_branches"]
        master_count += summary["branch"] == "master"
    for parent, parent_repo in worktree_parents:
        try:
            children = _children(parent)
        except OSError as exc:
            scan_incomplete = True
            blocked.append(f"Could not inspect {parent}: {exc}")
            continue
        if not children:
            stale += 1
            findings.append(
                Finding(
                    kind="worktree_empty_parent",
                    what=f"Empty worktree parent directory {os.path.basename(parent)}",
                    path=parent,
                    evidence=f"{parent} contains 0 entries",
                    recommendation="delete",
                    confidence="high",
                    rationale="Empty worktree container left after worktree removal",
                    action_on_approval=f"Remove-Item -LiteralPath {powershell_literal(parent)} -Force",
                    section=SECTION,
                    os="windows",
                    classification="safe-mechanical",
                    precondition="dir_empty",
                )
            )
            continue
        parent_state = parent_worktrees(runner, environment, parent_repo)
        if parent_state.failure:
            blocked.append(parent_state.failure)
        for worktree in children:
            if not os.path.isdir(worktree):
                continue
            try:
                has_git = _git_entry(worktree)
            except FileNotFoundError:
                continue
            except OSError as exc:
                scan_incomplete = True
                blocked.append(f"Could not inspect {worktree}: {exc}")
                continue
            if not has_git:
                continue
            summary, finding, failure = _worktree(
                runner,
                environment,
                worktree,
                parent_repo,
                parent_state,
                forge_token,
                trusted_forge_base_url,
                forge_opener,
            )
            worktree_rows.append(summary)
            findings.append(finding)
            stale += 1
            if failure:
                blocked.append(failure)
    temp = os.path.join(environment.variables.get("LOCALAPPDATA", ""), "Temp")
    temp_git = []
    temp_incomplete = False
    if os.path.isdir(temp):
        try:
            children = _children(temp)
        except OSError as exc:
            children = []
            temp_incomplete = True
            blocked.append(f"Could not inspect {temp}: {exc}")
        for child in children:
            if not os.path.isdir(child):
                continue
            try:
                has_git = _git_entry(child)
            except FileNotFoundError:
                has_git = False
            except OSError as exc:
                temp_incomplete = True
                blocked.append(f"Could not inspect {child}: {exc}")
                continue
            if has_git:
                temp_git.append(child)
    if temp_git:
        stale += len(temp_git)
        findings.append(
            Finding(
                kind="temp_stray_git_dirs",
                what=f"{len(temp_git)} stray git checkout(s)/worktree(s) in %TEMP%",
                path=temp,
                evidence=f"Found .git in {len(temp_git)} top-level %TEMP% directories",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Temporary git clones outlive test runs",
                action_on_approval=f"Inspect and remove stray git directories under {temp}",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    if (
        stale == 0
        and not scan_incomplete
        and not temp_incomplete
        and not blocked
        and not any(item.kind == "repo_corrupt_git" for item in findings)
    ):
        clean.append(f"No stale worktrees found across {len(repo_rows)} repositories")
    raw = {
        "repo_count": len(repo_rows),
        "master_repo_count": master_count,
        "gone_branch_total": gone_total,
        "stale_worktree_count": stale,
        "temp_git_dir_count": len(temp_git),
        "repos": repo_rows,
        "worktrees": worktree_rows,
    }
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
