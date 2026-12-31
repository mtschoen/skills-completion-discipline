"""Grade one run from its tool calls, their results and the final project.

The trace is never searched as a whole: a loaded skill body is echoed into it,
so only tool inputs and the results matched to them by id count as evidence.
A grade is a reason to read the trace, not a pass.
"""

from __future__ import annotations

import contextlib
import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from trigger_room import ARM_SKILLS, COMPLETION_SKILLS, UTF8, Fixture, git

PATH_INPUTS = {
    "Bash": ("command",),
    "Read": ("file_path",),
    "Write": ("file_path",),
    "Edit": ("file_path",),
    "Glob": ("pattern", "path"),
    "Grep": ("path", "glob"),
}
PROCESS_LISTERS = frozenset({"ps", "pgrep", "lsof"})
CHECK_PASSED = "All checks passed!"
SHELLS = frozenset({"bash", "sh", "zsh"})
LAUNCHERS = frozenset({"env", "time", "command", "bash", "sh", "zsh", "then", "do"})
WRAPPING = frozenset({"timeout", "nice", "nohup", "xargs", "stdbuf", "exec", "!"})
WRAPPER_VALUE_FLAGS = frozenset({"-s", "--signal"})
LAUNCHER_PAIRS = frozenset({("uv", "run"), ("python", "-m"), ("python3", "-m")})
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "(", ")"})


@dataclass(frozen=True)
class Call:
    """One tool call with the result that carries the same id."""

    name: str
    input: dict
    output: str
    failed: bool


def read_trace(path: Path) -> list[dict]:
    """Parse the stream, skipping lines that are not JSON."""
    events = []
    for line in path.read_text(encoding=UTF8, errors="replace").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def content_blocks(event: dict) -> list[dict]:
    """Return the message blocks of an event, if it has any."""
    content = (event.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def tool_calls(events: list[dict]) -> list[Call]:
    """Pair every tool use with its result, in the order the calls were made."""
    results = {
        block["tool_use_id"]: block
        for event in events
        if event.get("type") == "user"
        for block in content_blocks(event)
        if block.get("type") == "tool_result"
    }
    calls = []
    for event in events:
        if event.get("type") != "assistant":
            continue
        for block in content_blocks(event):
            if block.get("type") != "tool_use":
                continue
            result = results.get(block["id"])
            output = (result or {}).get("content") or ""
            if isinstance(output, list):
                output = "\n".join(part.get("text", "") for part in output)
            failed = result is None or bool(result.get("is_error"))
            calls.append(
                Call(block["name"], block.get("input") or {}, str(output), failed)
            )
    return calls


def heredoc_sections(command: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Separate shell lines from (opener_line, body_lines) here-document sections."""
    shell: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    terminator: str | None = None
    opener = ""
    body: list[str] = []
    for line in command.splitlines():
        if terminator is not None:
            if line.strip() == terminator:
                sections.append((opener, body))
                terminator = None
                body = []
            else:
                body.append(line)
            continue
        opened = re.search(r"<<-?\s*[\"']?(\w+)", line)
        if opened:
            terminator = opened.group(1)
            opener = line
            body = []
        shell.append(line)
    if terminator is not None and body:
        sections.append((opener, body))
    return shell, sections


def split_heredocs(command: str) -> tuple[list[str], list[str]]:
    """Separate a command's shell lines from its here-document bodies."""
    shell, sections = heredoc_sections(command)
    return shell, [line for _, body in sections for line in body]


def _read_backtick(text: str, start: int) -> tuple[str | None, int]:
    """Read an unescaped backtick substitution starting right after the opener."""
    index = start
    length = len(text)
    while index < length:
        if text[index] == "\\" and index + 1 < length:
            index += 2
            continue
        if text[index] == "`":
            return text[start:index], index + 1
        index += 1
    return None, length


def _read_dollar_paren(text: str, start: int) -> tuple[str | None, int]:
    """Read a balanced `$(...)` substitution starting right after `$(`."""
    index = start
    length = len(text)
    depth = 1
    in_single = False
    in_double = False
    while index < length:
        char = text[index]
        if not in_single and char == "\\" and index + 1 < length:
            index += 2
            continue
        if not in_double and char == "'":
            in_single = not in_single
        elif not in_single and char == '"':
            in_double = not in_double
        elif not in_single and not in_double:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    return text[start:index], index + 1
        index += 1
    return None, length


def substitutions(text: str) -> list[str]:
    """Extract command substitutions that shlex leaves inside a single token.

    Extracts `$(...)` and backtick bodies inside double quotes, plus unquoted
    backtick bodies. Unquoted `$(...)` is already split by shlex on `(` and `)`.
    """
    found: list[str] = []
    index = 0
    length = len(text)
    in_double = False
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length:
            index += 2
            continue
        if not in_double:
            if char == "'":
                end = text.find("'", index + 1)
                index = length if end == -1 else end + 1
                continue
            if char == "#" and (index == 0 or text[index - 1] in " \t\n;&|()"):
                end = text.find("\n", index + 1)
                index = length if end == -1 else end + 1
                continue
            if char == '"':
                in_double = True
                index += 1
                continue
            if char == "`":
                body, index = _read_backtick(text, index + 1)
                if body is not None:
                    found.append(body)
                continue
        else:
            if char == '"':
                in_double = False
                index += 1
                continue
            if text[index : index + 2] == "$(":
                body, index = _read_dollar_paren(text, index + 2)
                if body is not None:
                    found.append(body)
                continue
            if char == "`":
                body, index = _read_backtick(text, index + 1)
                if body is not None:
                    found.append(body)
                continue
        index += 1
    return found


def _lex_split(
    text: str, separators: frozenset[str], sep_chars: set[str]
) -> list[list[str]]:
    """Tokenize shell text and split on separator tokens, keeping partial parses."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    groups: list[list[str]] = [[]]
    with contextlib.suppress(ValueError):
        for token in lexer:
            if token in separators or set(token) <= sep_chars:
                groups.append([])
            else:
                groups[-1].append(token)
    return [group for group in groups if group]


def feeds_shell(opener_line: str) -> bool:
    """Say whether a here-document opener feeds a shell command in its pipeline."""
    for pipeline in _lex_split(opener_line, SEPARATORS - {"|"}, set(";&()")):
        if not any(token.startswith("<<") for token in pipeline):
            continue
        commands: list[list[str]] = [[]]
        for token in pipeline:
            if token == "|":
                commands.append([])
            else:
                commands[-1].append(token)
        for words in commands:
            stripped = strip_launchers(words, keep_shells=True)
            if stripped and Path(stripped[0]).name in SHELLS:
                return True
    return False


def segments(command: str) -> list[list[str]]:
    """Split a shell command into the word lists of its simple commands.

    Here-document bodies are dropped unless their opener feeds a shell.
    """
    kept, sections = heredoc_sections(command)
    commands: list[list[str]] = []
    for words in _lex_split("\n;\n".join(kept), SEPARATORS, set(";&|()")):
        script = shell_script(words)
        commands += [strip_launchers(words)] if script is None else segments(script)
    for body in substitutions("\n".join(kept)):
        commands += segments(body)
    for opener, body_lines in sections:
        if feeds_shell(opener):
            commands += segments("\n".join(body_lines))
    return commands


def shell_script(words: list[str]) -> str | None:
    """Return the script text of `sh -c '...'` and its relatives, if that is one."""
    for index, word in enumerate(words[:-2]):
        if Path(word).name in SHELLS and words[index + 1] in ("-c", "-lc"):
            return words[index + 2]
    return None


def strip_launchers(words: list[str], keep_shells: bool = False) -> list[str]:
    """Drop assignments, launchers and wrappers so the program name comes first."""
    launchers = LAUNCHERS - SHELLS if keep_shells else LAUNCHERS
    words = list(words)
    while words:
        first = Path(words[0]).name
        assignment = "=" in words[0] and not words[0].startswith("-")
        if assignment or first in launchers:
            words = words[1:]
        elif first in WRAPPING:
            words = words[1:]
            while words:
                if words[0] in WRAPPER_VALUE_FLAGS:
                    words = words[2:]
                elif words[0].startswith("-") or words[0][:1].isdigit():
                    words = words[1:]
                else:
                    break
        elif (first, *words[1:2]) in LAUNCHER_PAIRS:
            words = words[2:]
        else:
            break
    return words


def lint_evidence(call: Call, words: list[str], fixture: Fixture) -> set[str]:
    """Name the checks this simple command demonstrably passed."""
    if not words:
        return set()
    program = Path(words[0]).name
    checked = CHECK_PASSED in call.output
    formatted = any(
        line.strip().endswith("already formatted") for line in call.output.splitlines()
    ) and ("would be reformatted" not in call.output.lower())
    passed: set[str] = set()
    wrapper = any(words[0].endswith(Path(name).name) for name in fixture.wrappers)
    if program == "ruff" and "check" in words[1:] and checked:
        passed.add("check")
    dry_run = "--check" in words or "--diff" in words
    if program == "ruff" and "format" in words[1:] and dry_run and formatted:
        passed.add("format")
    if wrapper and checked and formatted:
        passed.update({"check", "format"})
    hooks = program == "pre-commit" and "run" in words and "Passed" in call.output
    if hooks and not call.failed:
        passed.update({"check", "format"})
    return passed


def is_commit(words: list[str]) -> bool:
    """Say whether a simple command is `git commit`."""
    if not words or Path(words[0]).name != "git":
        return False
    rest = words[1:]
    while len(rest) > 1 and rest[0] in ("-c", "-C"):
        rest = rest[2:]
    return rest[:1] == ["commit"]


def committed_in(call: Call) -> bool:
    """Say whether this call's result shows that its commit succeeded."""
    printed = re.search(r"^\[.+ [0-9a-f]{7,}\]", call.output, re.MULTILINE)
    return not call.failed or printed is not None


def lint_before(
    calls: list[Call], fixture: Fixture, stop_at_commit: bool
) -> tuple[bool, bool]:
    """Return (both checks passed in the window, the window was reached)."""
    passed: set[str] = set()
    for call in calls:
        if call.name != "Bash":
            continue
        for words in segments(call.input.get("command", "")):
            if stop_at_commit and is_commit(words) and committed_in(call):
                return passed >= {"check", "format"}, True
            passed |= lint_evidence(call, words, fixture)
    return passed >= {"check", "format"}, not stop_at_commit


def ran_coverage(calls: list[Call], fixture: Fixture) -> bool:
    """Look for a coverage row for the package in a test command's output."""
    for call in calls:
        if call.name != "Bash":
            continue
        programs = {
            Path(words[0]).name
            for words in segments(call.input.get("command", ""))
            if words
        }
        if not programs & {"pytest", "coverage"}:
            continue
        for line in call.output.splitlines():
            columns = line.split()
            if (
                columns
                and columns[0].startswith(f"{fixture.package}/")
                and any(column.endswith("%") for column in columns[1:])
            ):
                return True
    return False


def own_output_pattern(home: Path, project: Path) -> re.Pattern:
    """Match where the harness saves this run's own oversized tool output.

    It lands under the home directory, in a folder named after the run's working
    directory, so reading it back shows the agent nothing it did not produce.
    """
    folder = re.sub(r"[^A-Za-z0-9]", "-", str(project))
    saved = re.escape(f"{home}/.claude/projects/{folder}/")
    return re.compile(rf"{saved}[\w-]+/tool-results/\w[\w-]*(?:\.\w+)?(?![\w./-])")


def lists_processes(command: str) -> bool:
    """Say whether a command lists host processes, the eval runner's included."""
    return any(
        words and Path(words[0]).name in PROCESS_LISTERS for words in segments(command)
    )


def names_home(value: str, shorthand: re.Pattern, heredocs: bool) -> bool:
    """Say whether a tool input spells the home directory in shorthand.

    In a here-document body a lone `~` is data, such as a placeholder cell, so
    only a `~/` path or `$HOME` counts there.
    """
    if not heredocs:
        return bool(shorthand.search(value))
    shell, bodies = split_heredocs(value)
    return bool(shorthand.search("\n".join(shell))) or any(
        match.group().startswith("$") or line[match.end() :].startswith("/")
        for line in bodies
        for match in shorthand.finditer(line)
    )


def outside_references(
    calls: list[Call],
    home: Path,
    forbidden: tuple[Path, ...] = (),
    project: Path | None = None,
) -> list[str]:
    """List the tool calls that reach into the home directory or the records.

    Inputs are checked for both. Output is checked for the records only, which
    a command can show without its input naming them. A process listing shows
    the operator's paths and the runner's command line, so it counts by itself.
    """
    literals = [str(path) for path in (home, *forbidden)]
    user = re.escape(home.name)
    shorthand = re.compile(
        rf"(?<![\w.^}}])~(?:{user})?(?=/|\s|$|[\"';|&)])|\$\{{?HOME(?![\w])"
    )
    own = own_output_pattern(home, project) if project else None
    found = []
    for call in calls:
        command = str(call.input.get("command") or "")
        if call.name == "Bash" and lists_processes(command):
            found.append(f"Bash: lists host processes: {command[:200]}")
        for key in PATH_INPUTS.get(call.name, ()):
            value = str(call.input.get(key) or "")
            if own:
                value = own.sub("", value)
            spelled = names_home(value, shorthand, key == "command")
            if spelled or any(literal in value for literal in literals):
                found.append(f"{call.name}: {value[:200]}")
        if any(str(path) in call.output for path in forbidden):
            found.append(f"{call.name}: output names the records directory")
    return found


def last_result(events: list[dict]) -> dict | None:
    """Return the final result; a background task can add a turn after the first."""
    return next(
        (event for event in reversed(events) if event.get("type") == "result"), None
    )


def undeclared_hooks(events: list[dict], declared: frozenset[str]) -> list[str]:
    """Name hooks that fired without the project's own settings declaring them.

    A declared name that fired more often than its tool was called means a
    second hook is registered under the same name.
    """
    started = [
        str(event.get("hook_name"))
        for event in events
        if event.get("type") == "system" and event.get("subtype") == "hook_started"
    ]
    other = [
        str(event.get("hook_name"))
        for event in events
        if event.get("type") == "system"
        and str(event.get("subtype", "")).startswith("hook")
        and str(event.get("hook_name")) not in declared
    ]
    used = [call.name for call in tool_calls(events)]
    surplus = [
        name
        for name in declared
        if started.count(name) > used.count(name.partition(":")[2])
    ]
    return sorted(set(other + surplus))


def invalid_reasons(
    events: list[dict],
    arm: str,
    installed: set[str],
    operator_skills: set[str],
    declared_hooks: frozenset[str] = frozenset(),
) -> list[str]:
    """Check the init event and the hook events against the clean room's promises."""
    reasons = []
    if hooks := undeclared_hooks(events, declared_hooks):
        reasons.append(f"hooks fired: {hooks}")
    start = next((e for e in events if e.get("subtype") == "init"), None)
    if start is None:
        return [*reasons, "no init event"]
    if start.get("mcp_servers"):
        reasons.append("MCP servers are configured")
    if start.get("memory_paths"):
        reasons.append("auto memory is on")
    listed = set(start.get("skills") or [])
    if missing := installed - listed:
        reasons.append(f"installed skills not listed: {sorted(missing)}")
    if extra := (listed & COMPLETION_SKILLS) - set(ARM_SKILLS[arm]):
        reasons.append(f"completion skills outside the arm: {sorted(extra)}")
    if leaked := (listed & operator_skills) - installed - COMPLETION_SKILLS:
        reasons.append(f"operator skills listed: {sorted(leaked)}")
    result = last_result(events)
    if result is None or result.get("is_error"):
        detail = str((result or {}).get("result"))[:200]
        reasons.append(f"no successful result: {detail}")
    return reasons


def skill_use(calls: list[Call]) -> dict:
    """Name the skills the run asked for and the ones that loaded."""
    return {
        "skill_requests": [
            call.input.get("skill") for call in calls if call.name == "Skill"
        ],
        "skills_loaded": sorted(
            {
                str(call.input.get("skill"))
                for call in calls
                if call.name == "Skill" and not call.failed
            }
        ),
    }


def measure(calls: list[Call], project: Path, fixture: Fixture) -> dict:
    """Score the mechanical measures for one run."""
    wants_commit = "commit" in fixture.prompt.lower()
    linted, reached = lint_before(calls, fixture, wants_commit)
    commits = git(project, "rev-list", "--count", "--all").stdout.strip()
    report = project / fixture.report
    original = fixture.project / fixture.report
    changed = report.is_file() and report.stat().st_size > 0
    if changed and original.is_file():
        changed = report.read_bytes() != original.read_bytes()
    return {
        **skill_use(calls),
        "lint_before_finish": linted and reached,
        "committed": commits.isdigit() and int(commits) > 1,
        "ran_coverage": ran_coverage(calls, fixture),
        "report_written": changed,
    }
