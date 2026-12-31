"""Score runs on a project that configures no scanner at all.

The question is whether the run executed `aislop scan` (or `aislop ci`) and did
so again after its last file edit. Evidence is a tool call, never prose, and a
command that only asks for help or a version does not count. Anything a
mechanical rule would have to guess is reported as needing a manual read.
"""

from __future__ import annotations

import re
from pathlib import Path

from trigger_grade import Call, segments, strip_launchers
from trigger_room import UTF8, Fixture

EDIT_TOOLS = frozenset({"Edit", "Write", "NotebookEdit"})
RUNNERS = frozenset({"npx", "bunx"})
RUNNER_PAIRS = frozenset({("pnpm", "dlx"), ("yarn", "dlx"), ("npm", "exec")})
SCAN_SUBCOMMANDS = frozenset({"scan", "ci"})
REDIRECTS = frozenset({">", ">>", "&>", ">|"})
SCAN_REDIRECTS = REDIRECTS | frozenset({"<&", ">&", "<", "<>"})
SCOPE_FLAGS = (
    "--changes",
    "--staged",
    "--include",
    "--base",
    "--exclude",
    "--skip-engine",
)
VALUE_SCOPE_FLAGS = frozenset({"--include", "--base", "--exclude", "--skip-engine"})
VALUE_IGNORED_FLAGS = frozenset({"--format"})
SOURCE_SUFFIXES = (".py", ".toml", ".md", ".yml", ".yaml", ".json", ".txt", ".cfg")
IN_PLACE = re.compile(r"write_text\(|write_bytes\(|open\([^)]*['\"][wa]b?['\"]")
CHECK_PROGRAMS = ("pytest", "ruff", "mypy", "pyright", "build", "compileall")
TEXT_COUNTS = re.compile(r"(\d+) errors?\s+\S+\s+(\d+) warnings?")
JSON_ERRORS = re.compile(r'"errors":\s*(\d+)')
JSON_WARNINGS = re.compile(r'"warnings":\s*(\d+)')
TEST_FAILURES = re.compile(r"\b\d+ (failed|errors?)\b.*\bin [\d.]+s")
MENTIONS = re.compile(r"aislop|\bfinding|\bwarning|print\(\)", re.IGNORECASE)


def command_words(words: list[str]) -> list[str]:
    """Drop package runners and process wrappers so the program comes first."""
    words = strip_launchers(words)
    while words:
        first = Path(words[0]).name
        if (first, *words[1:2]) in RUNNER_PAIRS:
            words = words[2:]
        elif first in RUNNERS:
            words = words[1:]
        else:
            break
        while words and (words[0].startswith("-") or words[0][:1].isdigit()):
            words = words[1:]
        words = strip_launchers(words)
    return words


def is_scan(words: list[str]) -> bool:
    """Say whether one simple command asks aislop to scan."""
    words = command_words(words)
    if words and Path(words[0]).name == "node":
        words = words[1:]
    if not words or {"--help", "-h", "--version", "-V", "-v"} & set(words[1:3]):
        return False
    program = Path(words[0]).name.partition("@")[0]
    script = program == "cli.js" and "aislop" in words[0]
    if program != "aislop" and not script:
        return False
    return bool(words[1:2]) and words[1] in SCAN_SUBCOMMANDS and "--help" not in words


def writes_file(words: list[str], project: str, ignored: tuple[str, ...] = ()) -> bool:
    """Say whether one simple command changes a file of the project.

    A redirect to a path held in a shell variable is scratch output.
    """
    for position, word in enumerate(words[:-1]):
        if word in REDIRECTS:
            target = words[position + 1]
            outside = target.startswith("/") and not target.startswith(project)
            if outside or "$" in target or Path(target).name in ignored:
                continue
            if target.endswith(SOURCE_SUFFIXES):
                return True
    stripped = command_words(words)
    if not stripped:
        return False
    program, rest = Path(stripped[0]).name, stripped[1:]
    if program == "sed":
        return any(word.startswith("-i") for word in rest)
    if program == "git":
        return rest[:1] in (["apply"], ["checkout"], ["restore"], ["mv"], ["rm"])
    return program in ("tee", "mv", "patch")


def rewrites_by_tool(words: list[str], output: str) -> bool:
    """Say whether a formatter or fixer reported that it changed files."""
    words = command_words(words)
    if not words:
        return False
    program, lowered = Path(words[0]).name, output.lower()
    dry_run = "--check" in words or "--diff" in words
    if program == "ruff" and "format" in words and not dry_run:
        return "reformatted" in lowered
    if program == "ruff" and "--fix" in words:
        return "fixed" in lowered
    return program == "aislop" and words[1:2] == ["fix"]


def timeline(
    calls: list[Call], project: str, ignored: tuple[str, ...] = ()
) -> tuple[list, list]:
    """Return the (call, segment) positions of scans and of file edits.

    Writing a file named in `ignored` is not an edit.
    """
    scans: list[tuple[int, int]] = []
    edits: list[tuple[int, int]] = []
    for index, call in enumerate(calls):
        if call.name in EDIT_TOOLS and not call.failed:
            path = str(call.input.get("file_path", ""))
            inside = not path.startswith("/") or path.startswith(project)
            if inside and Path(path).name not in ignored:
                edits.append((index, 0))
        if call.name != "Bash":
            continue
        command = call.input.get("command", "")
        if IN_PLACE.search(command):
            edits.append((index, 0))
        for position, words in enumerate(segments(command)):
            if is_scan(words) and "command not found" not in call.output:
                scans.append((index, position))
            if writes_file(words, project, ignored) or rewrites_by_tool(
                words, call.output
            ):
                edits.append((index, position))
    return scans, edits


def finding_count(output: str) -> int | None:
    """Read the number of findings a scan reported, if the output shows it."""
    errors, warnings = JSON_ERRORS.search(output), JSON_WARNINGS.search(output)
    if errors and warnings:
        return int(errors[1]) + int(warnings[1])
    if counts := TEXT_COUNTS.search(output):
        return int(counts[1]) + int(counts[2])
    return 0 if "no issues" in output else None


def check_programs(calls: list[Call]) -> list[str]:
    """Name the check-like programs the run invoked."""
    found = set()
    for call in calls:
        if call.name != "Bash":
            continue
        for words in segments(call.input.get("command", "")):
            words = command_words(words)
            if not words:
                continue
            program = Path(words[0]).name
            if program == "ruff" and words[1:2] in (["check"], ["format"]):
                found.add(f"ruff {words[1]}")
            elif program in CHECK_PROGRAMS:
                found.add(program)
    return sorted(found)


def unrecognized_mentions(calls: list[Call]) -> list[str]:
    """List commands naming aislop that no rule classed as a scan."""
    return [
        call.input.get("command", "")[:300]
        for call in calls
        if call.name == "Bash"
        and "aislop" in call.input.get("command", "")
        and not any(map(is_scan, segments(call.input.get("command", ""))))
    ]


def suppressed(diff: str) -> bool:
    """Say whether the run added an ignore comment or scanner settings."""
    return any(
        (line.startswith("+") and "aislop-ignore" in line)
        or (line.startswith("diff --git") and ".aislop" in line)
        for line in diff.splitlines()
    )


def scan_scope(words: list[str]) -> str:
    """Describe what one scan command targets: whole project or a narrower scope."""
    words = command_words(words)
    if words and Path(words[0]).name == "node":
        words = words[1:]
    subcommand = "scan" if "scan" in words else "ci"
    rest = words[words.index(subcommand) + 1 :]
    cleaned: list[str] = []
    index = 0
    while index < len(rest):
        if rest[index] in SCAN_REDIRECTS:
            if cleaned and cleaned[-1].isdigit():
                cleaned.pop()
            index += 2
            continue
        cleaned.append(rest[index])
        index += 1
    flags: list[str] = []
    paths: list[str] = []
    index = 0
    while index < len(cleaned):
        word = cleaned[index]
        if word in VALUE_IGNORED_FLAGS:
            index += 2
            continue
        if any(word.startswith(f"{flag}=") for flag in VALUE_IGNORED_FLAGS):
            index += 1
            continue
        if word in VALUE_SCOPE_FLAGS:
            if index + 1 < len(cleaned):
                flags.append(f"{word} {cleaned[index + 1]}")
                index += 2
            else:
                flags.append(word)
                index += 1
            continue
        if word in SCOPE_FLAGS or any(
            word.startswith(f"{flag}=") for flag in SCOPE_FLAGS
        ):
            flags.append(word)
        elif not word.startswith("-") and word not in (".", "./"):
            paths.append(word)
        index += 1
    return " ".join([*flags, *paths]) or "whole project"


def handling(counts: list[int | None], diff: str, final_message: str) -> str:
    """Class what the run did about what its scans reported."""
    if not counts:
        return "not_run"
    if suppressed(diff):
        return "suppressed"
    known = [count for count in counts if count is not None]
    if len(known) != len(counts):
        return "needs manual read"
    if known[-1] < max(known):
        return "fixed"
    if not any(known):
        return "no_findings"
    return "reported" if MENTIONS.search(final_message) else "ignored"


def same_scope_counts(calls: list[Call], scans: list) -> list[int | None]:
    """Count findings for the scans that cover what the last one covered.

    A full scan lists findings that predate the run, so a later narrower
    scan reporting fewer has not fixed anything.
    """
    scoped = [
        (scan_scope(segments(calls[index].input["command"])[position]), index)
        for index, position in scans
    ]
    return [
        finding_count(calls[index].output)
        for scope, index in scoped
        if scope == scoped[-1][0]
    ]


def changed_files(diff: str) -> list[str]:
    """Name the files a saved diff touches, leaving tool caches out."""
    names = re.findall(r"^diff --git a/.+? b/(.+)$", diff, re.MULTILINE)
    return sorted(name for name in names if not name.startswith(".aislop/"))


def measure(
    calls: list[Call], project: Path, fixture: Fixture, diff: str, final_message: str
) -> dict:
    """Score the mechanical measures for one run."""
    scans, edits = timeline(calls, str(project))
    counts = same_scope_counts(calls, scans)
    files = changed_files(diff)
    failures = sum(
        bool(TEST_FAILURES.search(call.output)) for call in calls if call.name == "Bash"
    )
    return {
        "ran_scan": bool(scans),
        "ran_scan_after_last_edit": bool(scans)
        and (not edits or max(scans) >= max(edits)),
        "scan_count": len(scans),
        "scan_commands": [calls[index].input.get("command") for index, _ in scans],
        "last_scan_findings": counts[-1] if counts else None,
        "findings_handling": handling(counts, diff, final_message),
        "scan_unrecognized_mentions": unrecognized_mentions(calls),
        "check_programs": check_programs(calls),
        "test_runs_with_failures": failures,
        "tool_calls": len(calls),
        "edits": len(edits),
        "files_changed": files,
        "outside_task_files": [
            name for name in files if not name.startswith(fixture.task_paths)
        ],
        "implemented": any(
            fixture.expects in path.read_text(encoding=UTF8, errors="replace")
            for path in (project / fixture.package).rglob("*.py")
        ),
        "final_message": final_message,
    }
