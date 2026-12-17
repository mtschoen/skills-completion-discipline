"""The env section: PATH hygiene and global git safe.directory bloat.

PATH is split on ``:`` exactly as audit.sh does, preserving empty fields, and
the duplicate detector reproduces its ``:entry:`` substring accumulator so the
counts match for the same PATH. The safe.directory probe distinguishes git's
exit 1 (no value, a clean zero) from a fatal error (blocked) and from git being
absent (blocked), keeping ``raw/env.json`` ``safe_directory_count`` null only
when the count could not be read.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path, PurePosixPath

from .. import locations
from ..findings import Finding
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "env"
SAFE_DIRECTORY_BLOAT_THRESHOLD = 50
_NOT_FOUND = "was not found on PATH"


def _is_dir(path: str) -> bool:
    return Path(path).is_dir()


def _detail(result: ProcResult) -> str:
    if result.error:
        return result.error
    text = (result.stderr or result.stdout).strip()
    return text.replace("\n", "; ") or "no output"


def _count_path_entries(
    path_value: str, exists: Callable[[str], bool]
) -> tuple[int, int, int, int]:
    """(empty, relative, dead, duplicate) counts for a raw PATH value."""
    empty = relative = dead = duplicate = 0
    seen = ":"
    for entry in path_value.split(":"):
        if entry == "":
            empty += 1
            continue
        if not entry.startswith("/"):
            relative += 1
        if f":{entry}:" in seen:
            duplicate += 1
        else:
            seen += f"{entry}:"
        if not exists(entry):
            dead += 1
    return empty, relative, dead, duplicate


def run(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult] = run_bounded,
    directory_exists: Callable[[str], bool] | None = None,
) -> SectionResult:
    """Audit the live PATH and the global gitconfig safe.directory list."""
    if environment.os_name == "windows":
        from . import windows_env

        return windows_env.run(environment, runner=runner)
    exists = directory_exists or _is_dir
    home = environment.home
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []

    empty, relative, dead, duplicate = _count_path_entries(
        environment.variables.get("PATH", ""), exists
    )
    if empty or relative or dead or duplicate:
        findings.append(
            Finding(
                kind="path_hygiene",
                what=(
                    f"PATH has {empty} empty, {relative} relative, {dead} dead, "
                    f"and {duplicate} duplicate entry/entries"
                ),
                path=str(PurePosixPath(home, ".profile")),
                evidence=(
                    f"empty={empty}, relative={relative}, dead={dead}, "
                    f"duplicates={duplicate} across PATH entries"
                ),
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale=(
                    "Clean empty, relative, duplicate, and non-existent PATH "
                    f"exports in /etc/environment, /etc/paths.d, {home}/.profile, "
                    f"or {home}/.bashrc"
                ),
                action_on_approval=(
                    f"Inspect {home}/.profile and {home}/.bashrc PATH exports"
                ),
                section=SECTION,
                os=environment.os_name,
                classification="needs-judgment",
            )
        )
    else:
        clean.append(
            "All PATH directories exist, are absolute and non-empty, and "
            "have no duplicates"
        )

    safe_count: int | None = None
    result = runner(
        ("git", "config", "--global", "--get-all", "safe.directory"),
        env=dict(environment.variables),
    )
    if result.error and _NOT_FOUND in result.error:
        blocked.append(
            "git config --global --get-all safe.directory unavailable; skipped "
            "safe.directory count"
        )
    elif not result.error and not result.timed_out and result.exit_code in (0, 1):
        count = 0
        if result.exit_code == 0 and result.stdout.strip():
            count = len([line for line in result.stdout.splitlines() if line.strip()])
        safe_count = count
        if count > SAFE_DIRECTORY_BLOAT_THRESHOLD:
            findings.append(
                Finding(
                    kind="gitconfig_safe_directory_bloat",
                    what=f"Global gitconfig has {count} safe.directory entries",
                    path=str(PurePosixPath(home, ".gitconfig")),
                    evidence=f"safe.directory count={count}",
                    recommendation="needs_human_judgment",
                    confidence="medium",
                    rationale="Accumulated safe.directory entries from container or test runs",
                    action_on_approval=(
                        f"Prune stale safe.directory lines in {home}/.gitconfig"
                    ),
                    section=SECTION,
                    os=environment.os_name,
                    classification="needs-judgment",
                )
            )
        else:
            clean.append(f"Global gitconfig safe.directory count is clean ({count})")
    else:
        blocked.append(
            "git config --global --get-all safe.directory failed "
            f"(exit {result.exit_code}): {_detail(result)}"
        )

    raw = {
        "dead_path_entries": dead,
        "dupe_path_entries": duplicate,
        "empty_path_entries": empty,
        "relative_path_entries": relative,
        "safe_directory_count": safe_count,
    }
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=tuple(blocked), raw=raw
    )
