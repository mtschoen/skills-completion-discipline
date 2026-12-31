"""What keeps a Claude Code temp entry from being offered for deletion.

Two questions, each answered fail-closed: which sessions are live (Claude
Code's per-process session files and the running command lines), and whether a
git directory inside an entry holds work that exists nowhere else.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from pathlib import Path

from .. import locations
from ..proc import ProcResult

GIT_TIMEOUT_SECONDS = 10.0
# A directory named by one of these markers is git state.
MARKER_NAMES = frozenset({".git", "HEAD"})


def live_session_ids(environment: locations.Environment) -> set[str]:
    """Session ids of this session and every session file Claude Code keeps.

    Raises OSError or ValueError when the registry exists but cannot be read,
    because an unread registry is no evidence that nothing is running.
    """
    variables = environment.variables
    config = variables.get("CLAUDE_CONFIG_DIR") or os.path.join(
        environment.home, ".claude"
    )
    registry = Path(config, "sessions")
    identifiers = {variables.get("CLAUDE_CODE_SESSION_ID", "")}
    try:
        files = [path for path in registry.iterdir() if path.suffix == ".json"]
    except FileNotFoundError:
        files = []
    for path in files:
        try:
            # Only the first object is read: a shorter rewrite can leave the
            # previous record's tail behind it.
            text = path.read_text(encoding="utf-8").lstrip()
            record, _ = json.JSONDecoder().raw_decode(text)
        except FileNotFoundError:
            continue  # The session exited while the registry was being read.
        except ValueError as exc:
            raise ValueError(f"unreadable session file {path}: {exc}") from exc
        if isinstance(record, dict):
            identifiers.add(str(record.get("sessionId") or ""))
    return identifiers - {""}


def posix_command_lines(
    environment: locations.Environment, runner: Callable[..., ProcResult]
) -> list[str]:
    """Every running command line, or OSError when ``ps`` cannot say."""
    result = runner(
        ("ps", "-A", "-ww", "-o", "args="),
        timeout=GIT_TIMEOUT_SECONDS,
        env=dict(environment.variables),
    )
    if not result.ok:
        raise OSError(result.error or f"ps exited {result.exit_code}: {result.stderr}")
    return result.stdout.splitlines()


def _slashed(text: str) -> str:
    return os.path.normcase(text).replace("\\", "/")


def is_live(entry: str, identifiers: set[str], command_lines: Sequence[str]) -> bool:
    """True when the entry's session is registered or named by a process."""
    name = os.path.basename(entry)
    if name in identifiers:
        return True
    needles = (_slashed(name), _slashed(entry))
    return any(needle in _slashed(line) for line in command_lines for needle in needles)


class Unverified(Exception):
    """A git question went unanswered, so the work cannot be called saved."""


def _git(
    directory: str,
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    *arguments: str,
) -> str:
    # --no-optional-locks keeps status from rewriting the index, which would
    # make a stale entry look recent. core.fsmonitor is a command a repository
    # config could otherwise have git execute.
    result = runner(
        (
            "git",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-C",
            directory,
            *arguments,
        ),
        timeout=GIT_TIMEOUT_SECONDS,
        env=dict(environment.variables),
    )
    if not result.ok:
        detail = result.error or result.stderr.strip() or f"exit {result.exit_code}"
        raise Unverified(f"git {arguments[0]} failed: {detail}")
    return result.stdout.strip()


def _is_linked_worktree(marker: Path) -> bool:
    """A ``.git`` file whose gitdir sits in another repository's worktrees."""
    if not marker.is_file():
        return False
    try:
        text = marker.read_text(encoding="utf-8").strip()
    except (OSError, ValueError) as exc:
        raise Unverified(f"unreadable {marker}: {exc}") from exc
    gitdir = text.removeprefix("gitdir:").strip().replace("\\", "/")
    return "worktrees" in gitdir.split("/")


def _checkout_reason(
    marker: Path,
    entry: str,
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
) -> str:
    checkout = str(marker.parent)
    if _is_linked_worktree(marker):
        return f"registered git worktree at {checkout}"
    if _git(checkout, environment, runner, "status", "--porcelain"):
        return f"dirty tree at {checkout}"
    if _git(checkout, environment, runner, "stash", "list"):
        return f"stashed changes at {checkout}"
    unpushed = ("log", "--oneline", "-1", "HEAD", "--branches", "--not", "--remotes")
    if _git(checkout, environment, runner, *unpushed):
        return f"unpushed commits at {checkout}"
    listing = _git(checkout, environment, runner, "worktree", "list", "--porcelain")
    inside = os.path.normcase(os.path.realpath(entry)) + os.sep
    for line in listing.splitlines():
        if line.startswith("worktree "):
            tree = os.path.normcase(os.path.realpath(line[len("worktree ") :]))
            if not (tree + os.sep).startswith(inside):
                return f"{checkout} has a worktree outside the entry"
    return ""


def review_reason(
    entry: str,
    markers: Sequence[str],
    environment: locations.Environment,
    runner: Callable[..., ProcResult],
    out_of_time: Callable[[], bool],
) -> str:
    """Why this stale entry needs a person, or empty when nothing is at risk."""
    for marker_text in markers:
        marker = Path(marker_text)
        parent = marker.parent
        if marker.name == "HEAD":
            # HEAD beside objects/ and refs/ outside a .git directory is a bare
            # repository, such as a mirror backup.
            bare = parent.name != ".git" and all(
                (parent / part).is_dir() for part in ("objects", "refs")
            )
            if bare:
                return f"bare git repository at {parent}"
            continue
        if out_of_time():
            return f"git state at {parent} not checked within the time budget"
        try:
            reason = _checkout_reason(marker, entry, environment, runner)
        except Unverified as exc:
            return f"git state at {parent} unverified: {exc}"
        if reason:
            return reason
    return ""
