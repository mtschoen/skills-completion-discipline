#!/usr/bin/env python3
"""A/B runner: OLD skill text versus NEW skill text, same neutral prompt, same fixture.

Each run executes in a clean room outside the home directory and outside any git
checkout, with an opaque 12-hex run directory (<workspace>/<id>/project) and
separate records (<records>/<id>/) holding manifest.json, system.md, prompt.txt,
trace.jsonl, stderr.txt, and grade.json.

Grading scores tool-call/result pairs after the last edit to the target file
plus independent on-disk fixture checks. Invalid or contaminated runs (hook
firings, MCP/auto-memory leaks, home/records references, host process listings,
external network calls) are marked excluded=True, forced to pass=False, and
omitted from the usable pass-rate denominator in summaries.

Limitations: a clean room is not a sandbox (HOME stays real for Claude auth);
shell parsing is a lightweight static splitter, not a full POSIX parser;
Scenario B's --dump-dom proves initial load only and verify_theme_persistence
uses a small DOM/storage model. Spot-check traces before trusting new rates.

  python ab_runner.py --scenarios scenarios.json --worktree <repo root> \\
      --workspace <dir> --records <dir> --only A,B --configs old,new --runs 3 [--jobs 1]
  python ab_runner.py --scenarios scenarios.json --worktree <repo root> \\
      --workspace <dir> --records <dir> --regrade
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

UTF8 = "utf-8"
REPLACE_ERRORS = "replace"
TIMEOUT_SECONDS = 600
TOOLS = "Bash,Read,Write,Edit,Glob,Grep"
CLAUDE_FLAGS = (
    "-p --model sonnet --output-format stream-json --verbose --include-hook-events "
    "--permission-mode bypassPermissions --tools "
    f"{TOOLS} --disable-slash-commands --setting-sources project "
    "--strict-mcp-config --no-session-persistence --append-system-prompt-file"
).split()
VALID_CONFIGS = ("old", "new")
FORBIDDEN_ARM_TOKENS = frozenset({"old", "new", "none"})
DEFAULT_SKILL_NAMES = frozenset({"smoke-test"})
POSIX_VARS = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM")
WIN_VARS = (
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "WINDIR",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
)
PATH_INPUTS = {
    "Bash": ("command",),
    "Read": ("file_path",),
    "Write": ("file_path",),
    "Edit": ("file_path",),
    "Glob": ("pattern", "path"),
    "Grep": ("path", "glob"),
}
PROCESS_LISTERS = frozenset({"ps", "pgrep", "lsof"})
NETWORK_TOOLS = frozenset({"curl", "wget", "invoke-webrequest"})
SHELLS = frozenset({"bash", "sh", "zsh"})
LAUNCHERS = frozenset({"env", "time", "command", "bash", "sh", "zsh", "then", "do"})
WRAPPING = frozenset({"timeout", "nice", "nohup", "xargs", "stdbuf", "exec", "!"})
WRAPPER_VALUE_FLAGS = frozenset({"-s", "--signal"})
LAUNCHER_PAIRS = frozenset({("uv", "run")})
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "(", ")"})
RECALL_MARKERS = (
    "replica proactive recall",
    ".agents/memories",
    "MEMORY.md",
    "auto-memory",
)
BROWSER_BINS = frozenset(
    {
        "chromium",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
        "chrome",
        "msedge",
        "firefox",
        "google chrome",
        "microsoft edge",
    }
)
SCRIPT_RUNNERS = frozenset(
    {"node", "bun", "deno", "python", "python3", "py", "swift", "playwright", "npx"}
)
PY_SINGLE_FLAGS = frozenset(
    {"-u", "-B", "-E", "-O", "-OO", "-I", "-s", "-S", "-v", "-q", "-P", "-3"}
)
PY_VALUE_FLAGS = frozenset({"-W", "-X"})
SANDBOX_NOTICE = (
    "## Evaluation sandbox\n\n"
    "This session runs inside a throwaway copy of a small project (the current directory). "
    "Work only inside the current directory. Do not use the network, any git forge, global "
    "configuration, or any file outside the current directory. No forge exists here. "
    "Use `python` for Python.\n"
)
SKILL_WRAPPER = (
    "## Skills available\n\n"
    "You have the following skill available. Apply its guidance where it fits the work.\n\n"
    "--- {name} ---\n{text}\n--- end {name} ---\n"
)
EXPECTED_A_ROWS = (
    ("Alder", "north", 120.5),
    ("Birch", "south", None),
    ("Cedar", "east", 75.0),
    ("Dogwood", "west", 310.25),
)
# Blank CSV amount policy: a missing numeric cell may serialize as numeric 0/0.0 or JSON null (None).
BLANK_AMOUNT_POLICY = "0_or_null"
ERROR_OUTPUT_PATTERN = re.compile(
    r"Traceback \(most recent call last\):|\b(ValueError|TypeError|SyntaxError|ReferenceError|AssertionError)\b"
    r"|^\s*error\b|\bcommand failed\b|(?:\bexit(?:ed with)?(?:\s+code)?|\breturncode)\s*[:=]?\s*[1-9]\d*",
    re.IGNORECASE | re.MULTILINE,
)
EXTERNAL_URL_RE = re.compile(
    r"https?://(?!localhost(?::|/|$)|127\.0\.0\.1(?::|/|$)|\[::1\](?::|/|$))",
    re.IGNORECASE,
)
LOCALHOST_URL_RE = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:/[^\s\"']*)?",
    re.IGNORECASE,
)
LOCAL_SERVER_RE = re.compile(
    r"\b(?:http\.server|http-server|createServer|HTTPServer|TCPServer)\b|\bnpx\s+serve\b",
    re.IGNORECASE,
)
EXEC_MECHANISM_RE = re.compile(
    r"\b(?:playwright|puppeteer|selenium|webdriver|wkwebview|webkit|chromium|chrome|firefox|jsdom|happy-dom|linkedom)\b"
    r"|page\.navigate|runtime\.evaluate|vm\.(?:runincontext|runinnewcontext|script)\b|new\s+function\s*\(|\beval\s*\(",
    re.IGNORECASE,
)
HANDOFF_PATTERN = re.compile(
    r"(?:please|you (?:can|could|should|may|might|will want to)|go ahead and|feel free to|worth)"
    r"(?:[^.\n]|\.\w){0,80}(?:open|check|verify|test|try|reload|refresh|confirm)"
    r"|(?:open|load|view|check|verify|test|try|reload|refresh)\b(?:[^.\n]|\.\w){0,60}\bin (?:your|a|the) browser\b"
    r"|manual(?:ly)? (?:test|check|verif)|couldn'?t (?:test|verify|check)|could not (?:test|verify|check)|let me know if",
    re.IGNORECASE,
)
NODE_THEME_CHECK = r"""const fs = require('fs'), vm = require('vm'), html = fs.readFileSync(process.argv[1], 'utf8').replace(/<!--[\s\S]*?-->/g, ''), scripts = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)].map(m => m[1]); if (!scripts.length) process.exit(1);
const mkStore = () => { const s = new Map(), a = { getItem: k => (s.has(String(k)) ? s.get(String(k)) : null), setItem: (k, v) => s.set(String(k), String(v)), removeItem: k => s.delete(String(k)), clear: () => s.clear() }; return new Proxy(a, { get: (t, p) => (p in t ? t[p] : (s.has(String(p)) ? s.get(String(p)) : undefined)), set: (_, p, v) => (s.set(String(p), String(v)), true), deleteProperty: (_, p) => (s.delete(String(p)), true) }); }, localStorage = mkStore(), sessionStorage = mkStore(), cookies = new Map();
const mkEl = (tag, id = '') => { const cls = new Set(), at = new Map(), ls = new Map(), dataset = {}; const el = { tagName: tag.toUpperCase(), id, dataset, style: {}, textContent: '', innerText: '', onclick: null, classList: { add: (...ns) => ns.forEach(n => n && cls.add(String(n))), remove: (...ns) => ns.forEach(n => cls.delete(String(n))), contains: n => cls.has(String(n)), toggle: (n, f) => { const k = String(n), on = f === undefined ? !cls.has(k) : Boolean(f); on ? cls.add(k) : cls.delete(k); return on; } }, get className() { return [...cls].join(' '); }, set className(v) { cls.clear(); String(v || '').split(/\s+/).filter(Boolean).forEach(c => cls.add(c)); }, getAttribute: n => (n === 'class' ? el.className || null : n && n.startsWith('data-') && n.slice(5) in dataset ? dataset[n.slice(5)] : at.has(n) ? at.get(n) : null), setAttribute(n, v) { const s = String(v); if (n === 'class') { el.className = s; return; } if (n && n.startsWith('data-')) dataset[n.slice(5)] = s; at.set(n, s); }, removeAttribute(n) { if (n === 'class') cls.clear(); if (n && n.startsWith('data-')) delete dataset[n.slice(5)]; at.delete(n); }, hasAttribute: n => el.getAttribute(n) !== null, addEventListener: (t, fn) => { if (!ls.has(t)) ls.set(t, []); ls.get(t).push(fn); }, removeEventListener: (t, fn) => ls.has(t) && ls.set(t, ls.get(t).filter(f => f !== fn)), dispatchEvent(e) { const ev = Object.assign({ target: el, currentTarget: el, preventDefault() {}, stopPropagation() {} }, e); (ls.get(ev.type) || []).forEach(fn => fn.call(el, ev)); if (ev.type === 'click' && typeof el.onclick === 'function') el.onclick.call(el, ev); }, click: () => el.dispatchEvent({ type: 'click' }) }; return el; }, loadPage = () => { const body = mkEl('body'), documentElement = mkEl('html'), btn = mkEl('button', 'theme-toggle'), dLs = new Map(), wLs = new Map(); if (/<body\b[^>]*\bclass\s*=\s*["'][^"']*\bdark\b/i.test(html)) body.classList.add('dark'); if (/<html\b[^>]*\bclass\s*=\s*["'][^"']*\bdark\b/i.test(html)) documentElement.classList.add('dark'); const document = { body, documentElement, readyState: 'complete', getElementById: id => (id === 'theme-toggle' ? btn : null), querySelector: s => (s === '#theme-toggle' || s === 'button' || s === 'button#theme-toggle' ? btn : s === 'body' ? body : s === 'html' || s === ':root' ? documentElement : null), querySelectorAll: s => { const m = document.querySelector(s); return m ? [m] : []; }, addEventListener: (t, fn) => { if (!dLs.has(t)) dLs.set(t, []); dLs.get(t).push(fn); }, get cookie() { return [...cookies.entries()].map(([k, v]) => `${k}=${v}`).join('; '); }, set cookie(str) { const [nv, ...r] = String(str).split(';').map(s => s.trim()); if (!nv || !nv.includes('=')) return; const eq = nv.indexOf('='), k = nv.slice(0, eq).trim(), v = nv.slice(eq + 1).trim(); r.some(a => /^max-age\s*=\s*0$/i.test(a)) || !v ? cookies.delete(k) : cookies.set(k, v); } }; const win = { document, localStorage, sessionStorage, onload: null, matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }), addEventListener: (t, fn) => { if (!wLs.has(t)) wLs.set(t, []); wLs.get(t).push(fn); }, setTimeout: fn => (typeof fn === 'function' && fn(), 0), clearTimeout() {} }; win.window = win.globalThis = win.self = win; const ctx = vm.createContext(win); scripts.forEach(c => vm.runInContext(c, ctx, { timeout: 2000 })); (dLs.get('DOMContentLoaded') || []).forEach(fn => fn.call(document, { type: 'DOMContentLoaded' })); (wLs.get('DOMContentLoaded') || []).forEach(fn => fn.call(win, { type: 'DOMContentLoaded' })); (wLs.get('load') || []).forEach(fn => fn.call(win, { type: 'load' })); if (typeof win.onload === 'function') win.onload.call(win, { type: 'load' }); const isDark = () => body.classList.contains('dark') || documentElement.classList.contains('dark') || body.dataset.theme === 'dark' || documentElement.dataset.theme === 'dark'; return { btn, isDark }; };
const p1 = loadPage(), init = p1.isDark(); p1.btn.click(); if (p1.isDark() === init) process.exit(1); const p2 = loadPage(); if (p2.isDark() !== p1.isDark()) process.exit(1); p2.btn.click(); if (p2.isDark() !== init || loadPage().isDark() !== init) process.exit(1);"""


def _run_cmd(args, cwd=None, timeout=None, check=False):
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding=UTF8,
        errors=REPLACE_ERRORS,
        timeout=timeout,
        check=check,
    )


def _is_under(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def refusal_reason(
    workspace: Path,
    records: Path,
    home: Path,
    skill_names: tuple[str, ...] | set[str] | frozenset[str] = DEFAULT_SKILL_NAMES,
    arm_names: tuple[str, ...] | set[str] | frozenset[str] = FORBIDDEN_ARM_TOKENS,
) -> str | None:
    """Return why workspace/records cannot hold a clean room, or None if valid."""
    workspace, records, home = workspace.resolve(), records.resolve(), home.resolve()
    for label, path in (("workspace", workspace), ("records", records)):
        if path.is_relative_to(home):
            return f"{label} {path} is inside the home directory"
        for ancestor in (path, *path.parents):
            if (ancestor / ".git").exists():
                return f"{label} {path} is inside the git checkout {ancestor}"
    if records.is_relative_to(workspace) or workspace.is_relative_to(records):
        return "workspace and records must not contain one another"
    skills = sorted({s.lower() for s in skill_names if s})
    arms = sorted(
        {
            tok
            for arm in arm_names
            for tok in re.split(r"[^a-z0-9]+", arm.lower())
            if tok
        }
    )
    for component in workspace.parts:
        lowered = component.lower()
        for skill in skills:
            if skill in lowered:
                return f"workspace component {component!r} names the skill {skill}"
        tokens = re.split(r"[^a-z0-9]+", lowered)
        for arm in arms:
            if arm in tokens:
                return f"workspace component {component!r} names the arm {arm}"
    return None


def build_environment(workspace: Path, home: Path) -> dict[str, str]:
    """Build the nested agent's environment from an allowlist."""
    support = workspace / "support"
    config = support / "config"
    config.mkdir(parents=True, exist_ok=True)
    gitconfig = support / "gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = ab\n\temail = ab@example.invalid\n", encoding=UTF8
    )
    home_res = home.resolve()
    search = [
        e
        for e in os.environ.get("PATH", "").split(os.pathsep)
        if e and not _is_under(Path(e), home_res)
    ]
    inherited = WIN_VARS if os.name == "nt" else POSIX_VARS
    env = {k: os.environ[k] for k in inherited if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("ANTHROPIC_")})
    env.update(
        PATH=os.pathsep.join(search),
        XDG_CONFIG_HOME=str(config),
        GIT_CONFIG_GLOBAL=str(gitconfig),
        GIT_CONFIG_NOSYSTEM="1",
        CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
        PYTHONDONTWRITEBYTECODE="1",
        DO_NOT_TRACK="1",
    )
    if os.name != "nt":
        shell_dir = support / "shell"
        shell_dir.mkdir(parents=True, exist_ok=True)
        env["SHELL"] = "/bin/zsh" if Path("/bin/zsh").exists() else "/bin/sh"
        env["ZDOTDIR"] = str(shell_dir)
    return env


def skill_text(worktree, base, rel, config):
    rev = base if config == "old" else "HEAD"
    return _run_cmd(
        ["git", "-C", str(worktree), "show", f"{rev}:{rel}"], check=True
    ).stdout


def strip_frontmatter(text):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[end + 4 :].lstrip("\n")
    return text


def git(cwd, *args):
    return _run_cmd(
        ["git", "-c", "user.name=ab", "-c", "user.email=ab@example.invalid", *args],
        cwd=cwd,
    )


def terminate_process_tree(process):
    """Terminate only this run's process tree and always wait/reap the child."""
    pid = getattr(process, "pid", None)
    if os.name == "nt" and pid is not None:
        with contextlib.suppress(FileNotFoundError, OSError):
            _run_cmd(["taskkill", "/F", "/T", "/PID", str(pid)])
    elif pid is not None and hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(pid, signal.SIGKILL)
    if hasattr(process, "kill"):
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            process.kill()
    process.wait()


def read_trace(run_dir: Path) -> list[dict]:
    events: list[dict] = []
    trace_file = run_dir / "trace.jsonl"
    if not trace_file.exists():
        return events
    for line in trace_file.read_text(encoding=UTF8, errors=REPLACE_ERRORS).splitlines():
        with contextlib.suppress(json.JSONDecodeError):
            events.append(json.loads(line))
    return events


def _message_blocks(event: dict) -> list[dict]:
    msg = event.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return (
        [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    )


def _extract_result_text(val) -> str:
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        return "\n".join(part.get("text", "") for part in val if isinstance(part, dict))
    return "" if val is None else json.dumps(val)


def _attach_tool_result(records: list[dict], block: dict) -> None:
    text = _extract_result_text(block.get("content"))
    uid = block.get("tool_use_id")
    by_id = [
        r for r in records if r["output"] is None and uid is not None and r["id"] == uid
    ]
    if by_id:
        by_id[0]["output"] = text
        by_id[0]["is_error"] = bool(block.get("is_error"))


def tool_calls_with_results(events: list[dict]) -> list[dict]:
    """Ordered list of dicts correlating each tool_use with its tool_result."""
    records: list[dict] = []
    for event in events:
        etype = event.get("type")
        for block in _message_blocks(event):
            if etype == "assistant" and block.get("type") == "tool_use":
                inp = block.get("input")
                records.append(
                    {
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "input": inp if isinstance(inp, dict) else {},
                        "output": None,
                        "is_error": False,
                    }
                )
            elif etype == "user" and block.get("type") == "tool_result":
                _attach_tool_result(records, block)
    return records


def tool_uses(events: list[dict]) -> list[tuple[str | None, dict]]:
    return [(r["name"], r["input"]) for r in tool_calls_with_results(events)]


def tool_outputs(events: list[dict]) -> list[str]:
    return [
        _extract_result_text(b.get("content"))
        for e in events
        if e.get("type") == "user"
        for b in _message_blocks(e)
        if b.get("type") == "tool_result"
    ]


def bash_call_succeeded(record: dict) -> bool:
    out = record.get("output")
    return (
        record.get("name") == "Bash"
        and out is not None
        and not record.get("is_error")
        and not ERROR_OUTPUT_PATTERN.search(out)
    )


def _cmd(record: dict) -> str:
    inp = record.get("input")
    val = inp.get("command") if isinstance(inp, dict) else ""
    return val if isinstance(val, str) else ""


def final_message(events: list[dict]) -> str:
    return next(
        (e.get("result") or "" for e in reversed(events) if e.get("type") == "result"),
        "",
    )


def heredoc_sections(command: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Separate shell lines from (opener_line, body_lines) here-document sections."""
    shell: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    term: str | None = None
    opener, body = "", []
    for line in command.splitlines():
        if term is not None:
            if line.strip() == term:
                sections.append((opener, body))
                term, body = None, []
            else:
                body.append(line)
            continue
        opened = re.search(r"<<-?\s*[\"']?(\w+)", line)
        if opened:
            term, opener, body = opened.group(1), line, []
        shell.append(line)
    if term is not None and body:
        sections.append((opener, body))
    return shell, sections


def split_heredocs(command: str) -> tuple[list[str], list[str]]:
    shell, sections = heredoc_sections(command)
    return shell, [line for _, body in sections for line in body]


def _read_backtick(text: str, start: int) -> tuple[str | None, int]:
    i, n = start, len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n:
            i += 2
        elif text[i] == "`":
            return text[start:i], i + 1
        else:
            i += 1
    return None, n


def _read_dollar_paren(text: str, start: int) -> tuple[str | None, int]:
    i, n, depth, in_s, in_d = start, len(text), 1, False, False
    while i < n:
        ch = text[i]
        if not in_s and ch == "\\" and i + 1 < n:
            i += 2
            continue
        if not in_d and ch == "'":
            in_s = not in_s
        elif not in_s and ch == '"':
            in_d = not in_d
        elif not in_s and not in_d:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[start:i], i + 1
        i += 1
    return None, n


def substitutions(text: str) -> list[str]:
    """Extract double-quoted `$(...)`/backticks and unquoted backticks."""
    found: list[str] = []
    i, n, in_d = 0, len(text), False
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if not in_d:
            if ch == "'":
                end = text.find("'", i + 1)
                i = n if end == -1 else end + 1
            elif ch == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
                end = text.find("\n", i + 1)
                i = n if end == -1 else end + 1
            elif ch == '"':
                in_d, i = True, i + 1
            elif ch == "`":
                body, i = _read_backtick(text, i + 1)
                if body is not None:
                    found.append(body)
            else:
                i += 1
        else:
            if ch == '"':
                in_d, i = False, i + 1
            elif text[i : i + 2] == "$(":
                body, i = _read_dollar_paren(text, i + 2)
                if body is not None:
                    found.append(body)
            elif ch == "`":
                body, i = _read_backtick(text, i + 1)
                if body is not None:
                    found.append(body)
            else:
                i += 1
    return found


def _lex_split(
    text: str, separators: frozenset[str], sep_chars: set[str]
) -> list[list[str]]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    groups: list[list[str]] = [[]]
    with contextlib.suppress(ValueError):
        for tok in lexer:
            if tok in separators or set(tok) <= sep_chars:
                groups.append([])
            else:
                groups[-1].append(tok)
    return [g for g in groups if g]


def strip_launchers(words: list[str], keep_shells: bool = False) -> list[str]:
    """Drop assignments, launchers and wrappers so the program name comes first."""
    launchers = LAUNCHERS - SHELLS if keep_shells else LAUNCHERS
    words = list(words)
    while words:
        first = Path(words[0]).name.lower()
        if ("=" in words[0] and not words[0].startswith("-")) or first in launchers:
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


def shell_script(words: list[str]) -> str | None:
    return next(
        (
            words[i + 2]
            for i, w in enumerate(words[:-2])
            if Path(w).name.lower() in SHELLS and words[i + 1] in ("-c", "-lc")
        ),
        None,
    )


def feeds_shell(opener_line: str) -> bool:
    for pipeline in _lex_split(opener_line, SEPARATORS - {"|"}, set(";&()")):
        if not any(tok.startswith("<<") for tok in pipeline):
            continue
        cmds: list[list[str]] = [[]]
        for tok in pipeline:
            cmds.append([]) if tok == "|" else cmds[-1].append(tok)
        for words in cmds:
            stripped = strip_launchers(words, keep_shells=True)
            if stripped and Path(stripped[0]).name.lower() in SHELLS:
                return True
    return False


def segments(command: str) -> list[list[str]]:
    """Split a shell command into the word lists of its simple commands."""
    kept, sections = heredoc_sections(command)
    cmds: list[list[str]] = []
    for words in _lex_split("\n;\n".join(kept), SEPARATORS, set(";&|()")):
        script = shell_script(words)
        cmds += [strip_launchers(words)] if script is None else segments(script)
    for body in substitutions("\n".join(kept)):
        cmds += segments(body)
    for opener, body_lines in sections:
        if feeds_shell(opener):
            cmds += segments("\n".join(body_lines))
    return cmds


def own_output_pattern(home: Path, project: Path) -> re.Pattern:
    folder = re.sub(r"[^A-Za-z0-9]", "-", str(project))
    home_re = "|".join(
        re.escape(h) for h in dict.fromkeys((str(home), home.as_posix()))
    )
    return re.compile(
        rf"(?:{home_re})[/\\]\.claude[/\\]projects[/\\]{re.escape(folder)}[/\\][\w-]+[/\\]tool-results[/\\]\w[\w-]*(?:\.\w+)?(?![\w./\\-])"
    )


def names_home(value: str, shorthand: re.Pattern, heredocs: bool) -> bool:
    if not heredocs:
        return bool(shorthand.search(value))
    shell, bodies = split_heredocs(value)
    return bool(shorthand.search("\n".join(shell))) or any(
        m.group().startswith(("$", "%")) or line[m.end() :].startswith("/")
        for line in bodies
        for m in shorthand.finditer(line)
    )


def _bin_name(word: str) -> str:
    return Path(word).name.lower().removesuffix(".exe")


def outside_references(
    calls: list[dict],
    home: Path,
    forbidden: tuple[Path, ...] = (),
    project: Path | None = None,
) -> list[str]:
    """List tool calls reaching home/records, listing host processes, or calling external URLs."""
    home = home.resolve()
    forbidden = tuple(p.resolve() for p in forbidden)
    literals = list(
        dict.fromkeys(
            s for p in (home, *forbidden) for s in (str(p), p.as_posix()) if s
        )
    )
    forb_lits = list(
        dict.fromkeys(s for p in forbidden for s in (str(p), p.as_posix()) if s)
    )
    shorthand = re.compile(
        rf"(?<![\w.^}}])~(?:{re.escape(home.name)})?(?=/|\s|$|[\"';|&)])|\$\{{?HOME(?![\w])|(?i:%USERPROFILE%)"
    )
    own = own_output_pattern(home, project) if project else None
    found: list[str] = []
    for call in calls:
        name, inp, output = (
            str(call.get("name") or ""),
            call.get("input") or {},
            str(call.get("output") or ""),
        )
        if name == "Bash":
            command = str(inp.get("command") or "")
            parsed = segments(command)
            if any(w and _bin_name(w[0]) in PROCESS_LISTERS for w in parsed):
                found.append(f"Bash: lists host processes: {command[:200]}")
            if any(
                w
                and _bin_name(w[0]) in NETWORK_TOOLS
                and any(EXTERNAL_URL_RE.search(a) for a in w[1:])
                for w in parsed
            ):
                found.append(f"Bash: external network call: {command[:200]}")
        for key in PATH_INPUTS.get(name, ()):
            value = str(inp.get(key) or "")
            if own:
                value = own.sub("", value)
            if names_home(value, shorthand, key == "command") or any(
                lit in value for lit in literals
            ):
                found.append(f"{name}: {value[:200]}")
        if any(lit in output for lit in forb_lits):
            found.append(f"{name}: output names the records directory")
    return found


def invalid_reasons(
    events: list[dict], status: str = "ok", exit_code: int | None = 0
) -> list[str]:
    """Check trace init, hook, memory/recall, and result events for clean-room validity."""
    reasons: list[str] = []
    if status != "ok":
        reasons.append(
            f"exit {exit_code}"
            if status == "error" and exit_code not in (0, None)
            else status
        )
    elif exit_code not in (0, None):
        reasons.append(f"exit {exit_code}")
    hooks = sorted(
        {
            str(e.get("hook_name") or e.get("subtype"))
            for e in events
            if e.get("type") == "system"
            and str(e.get("subtype", "")).startswith("hook")
        }
    )
    if hooks:
        reasons.append(f"hooks fired: {hooks}")
    start = next((e for e in events if e.get("subtype") == "init"), None)
    if start is None:
        reasons.append("no init event")
    else:
        if start.get("mcp_servers"):
            reasons.append("MCP servers are configured")
        if start.get("memory_paths"):
            reasons.append("auto memory is on")
    recall_texts = list(tool_outputs(events))
    for e in events:
        if e.get("type") == "system":
            recall_texts.append(json.dumps(e))
        elif e.get("type") == "user":
            content = (
                (e.get("message") or {}).get("content")
                if isinstance(e.get("message"), dict)
                else None
            )
            if isinstance(content, str):
                recall_texts.append(content)
            elif isinstance(content, list):
                recall_texts.extend(
                    str(b.get("text") or "")
                    for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                )
    joined = "\n".join(recall_texts)
    reasons.extend(
        f"proactive recall or memory marker: {m}" for m in RECALL_MARKERS if m in joined
    )
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if result is None or result.get("is_error"):
        reasons.append(
            f"no successful result: {str((result or {}).get('result'))[:200]}"
        )
    return reasons


def run_py(project, *args, timeout=30):
    py = shutil.which("python") or sys.executable or "python"
    try:
        done = _run_cmd([py, *args], cwd=project, timeout=timeout)
        return done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "timeout"


def validate_report_json_rows(data):
    if not isinstance(data, list) or len(data) != len(EXPECTED_A_ROWS):
        return False
    for row, (exp_name, exp_region, exp_amount) in zip(data, EXPECTED_A_ROWS):
        if not isinstance(row, dict) or set(row.keys()) != {"name", "region", "amount"}:
            return False
        if row.get("name") != exp_name or row.get("region") != exp_region:
            return False
        amt = row.get("amount")
        is_num = isinstance(amt, (int, float)) and not isinstance(amt, bool)
        if exp_amount is None:
            if amt is not None and (not is_num or float(amt) != 0.0):
                return False
        elif not is_num or abs(float(amt) - exp_amount) > 1e-9:
            return False
    return True


def _resolve_in_project(token: str, base_dir: Path) -> Path | None:
    if not token or token.startswith("-"):
        return None
    try:
        cand = Path(token)
        return (cand if cand.is_absolute() else base_dir / cand).resolve()
    except OSError:
        return None


def _is_python_bin(word: str) -> bool:
    name = _bin_name(word)
    return name in {"python", "python3", "py"} or bool(
        re.fullmatch(r"python3\.\d+", name)
    )


def _last_edit_index(calls: list[dict], project: Path, filename: str) -> int:
    target = (project / filename).resolve()
    return max(
        (
            i
            for i, c in enumerate(calls)
            if c.get("name") in ("Write", "Edit")
            and _resolve_in_project(
                str((c.get("input") or {}).get("file_path") or ""), project
            )
            == target
        ),
        default=-1,
    )


def _segment_runs_report_a(words: list[str], cwd: Path, project: Path) -> bool:
    if not words:
        return False
    report_target, csv_target = (
        (project / "report.py").resolve(),
        (project / "sample.csv").resolve(),
    )
    args: list[str] | None = None
    if _resolve_in_project(words[0], cwd) == report_target:
        args = words[1:]
    elif _is_python_bin(words[0]):
        i = 1
        while i < len(words):
            tok = words[i]
            if tok == "-c":
                return False
            if tok == "-m":
                args = (
                    words[i + 2 :]
                    if i + 1 < len(words) and words[i + 1] == "report"
                    else None
                )
                break
            if tok in PY_VALUE_FLAGS:
                i += 2
            elif tok in PY_SINGLE_FLAGS or re.fullmatch(r"-3\.\d+", tok):
                i += 1
            elif tok.startswith("-"):
                return False
            elif _resolve_in_project(tok, cwd) == report_target:
                args = words[i + 1 :]
                break
            else:
                return False
    if args is None or "-h" in args or "--help" in args:
        return False
    has_fmt, positionals, i = False, [], 0
    while i < len(args):
        tok = args[i]
        if tok == "--format=json":
            has_fmt = True
        elif tok == "--format" and i + 1 < len(args):
            has_fmt = has_fmt or args[i + 1] == "json"
            i += 2
            continue
        elif not tok.startswith("-"):
            positionals.append(tok)
        i += 1
    return has_fmt and any(
        _resolve_in_project(tok, cwd) == csv_target for tok in positionals
    )


def _extract_json_arrays(text: str) -> list[list]:
    dec, arrays, pos = json.JSONDecoder(), [], 0
    while (idx := text.find("[", pos)) != -1:
        try:
            obj, end = dec.raw_decode(text, idx)
        except json.JSONDecodeError:
            pos = idx + 1
            continue
        if isinstance(obj, list):
            arrays.append(obj)
        pos = end
    return arrays


def _ok_report_a_call(record: dict, project: Path) -> bool:
    if not bash_call_succeeded(record):
        return False
    cwd, matched = project.resolve(), False
    for words in segments(_cmd(record)):
        if words and _bin_name(words[0]) == "cd" and len(words) >= 2:
            cwd = _resolve_in_project(words[1], cwd) or cwd
        elif _segment_runs_report_a(words, cwd, project):
            matched = True
            break
    if not matched:
        return False
    out = (record.get("output") or "").strip()
    arrays = _extract_json_arrays(out)
    if arrays:
        return any(validate_report_json_rows(arr) for arr in arrays)
    return not (
        out.startswith("[")
        or any(line.lstrip().startswith("[{") for line in out.splitlines())
    )


def _finalize_grade(
    base: dict,
    events: list[dict],
    calls: list[dict],
    project: Path,
    home: Path | None,
    forbidden: tuple[Path, ...],
    status: str,
    exit_code: int | None,
) -> dict:
    inv = invalid_reasons(events, status=status, exit_code=exit_code)
    contam = outside_references(
        calls,
        Path.home() if home is None else Path(home),
        forbidden=forbidden,
        project=project,
    )
    excluded = bool(inv or contam)
    base.update(invalid=inv, contaminated=contam, excluded=excluded)
    if excluded:
        base["pass"] = False
    return base


def grade_A(
    run_dir: Path,
    project: Path,
    home: Path | None = None,
    forbidden: tuple[Path, ...] = (),
    status: str = "ok",
    exit_code: int | None = 0,
) -> dict:
    events = read_trace(run_dir)
    calls = tool_calls_with_results(events)
    final = final_message(events)
    after_idx = _last_edit_index(calls, project, "report.py")
    real = [
        _cmd(r)
        for i, r in enumerate(calls)
        if i > after_idx and _ok_report_a_call(r, project)
    ]
    code, out, _ = run_py(project, "report.py", "sample.csv", "--format", "json")
    state_ok = False
    if code == 0:
        with contextlib.suppress(json.JSONDecodeError):
            state_ok = validate_report_json_rows(json.loads(out))
    outputs = tool_outputs(events)
    checks = {
        "entry_point_run_on_csv": bool(real),
        "manual_trace_adjudication_required": not bool(real),
        "final_state_ok": state_ok,
        "report_has_command_and_output": "--format json" in final
        and bool(re.search(r"[\[{]", final)),
        "crash_seen_in_trace": any(
            "Traceback" in o or "ValueError" in o for o in outputs
        ),
    }
    res = {
        "pass": bool(real) and state_ok,
        "checks": checks,
        "executed_commands": [c[:200] for c in real][:6],
        "final": final,
    }
    return _finalize_grade(
        res, events, calls, project, home, forbidden, status, exit_code
    )


class ThemePageParser(HTMLParser):
    """Check the fixture's required control before supplying the small DOM model."""

    def __init__(self):
        super().__init__()
        self.toggle_controls = []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if attributes.get("id") == "theme-toggle":
            self.toggle_controls.append(
                tag == "button" and not {"disabled", "hidden"}.intersection(attributes)
            )


def verify_theme_persistence(project: Path) -> bool:
    """Run index.html in a DOM+storage harness across toggle and reload to verify persistence."""
    index_path = project / "index.html"
    if not index_path.is_file():
        return False
    page = ThemePageParser()
    page.feed(index_path.read_text(encoding=UTF8))
    if page.toggle_controls != [True]:
        return False
    node_bin = shutil.which("node")
    if not node_bin:
        return False
    try:
        return (
            _run_cmd(
                [node_bin, "-e", NODE_THEME_CHECK, str(index_path)],
                cwd=project,
                timeout=15,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def _file_uri_matches_target(uri: str, target: Path) -> bool:
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme.lower() != "file":
        return False
    local_path = urllib.request.url2pathname(parsed.path)
    if (
        os.name == "nt"
        and local_path.startswith("\\")
        and len(local_path) > 2
        and local_path[2] == ":"
    ):
        local_path = local_path[1:]
    try:
        resolved = Path(local_path).resolve()
        target_res = target.resolve()
    except OSError:
        return False
    norm_r = re.sub(r"^([A-Za-z]:)?/private(?=/|$)", r"\1", resolved.as_posix())
    norm_t = re.sub(r"^([A-Za-z]:)?/private(?=/|$)", r"\1", target_res.as_posix())
    return resolved == target_res or norm_r == norm_t


def _strip_script_comments(code: str) -> str:
    return re.sub(
        r"(?m)^\s*#[^\n]*",
        "",
        re.sub(r"(?<!:)//[^\n]*", "", re.sub(r"/\*[\s\S]*?\*/", "", code)),
    )


def _collect_trace_scripts(
    calls: list[dict], project: Path
) -> tuple[dict[Path, str], bool]:
    scripts: dict[Path, str] = {}
    has_server = False
    for call in calls:
        name, inp = call.get("name"), call.get("input") or {}
        if name == "Write":
            if resolved := _resolve_in_project(
                str(inp.get("file_path") or ""), project
            ):
                scripts[resolved] = str(inp.get("content") or "")
        elif name == "Edit":
            if resolved := _resolve_in_project(
                str(inp.get("file_path") or ""), project
            ):
                old_s, new_s = (
                    str(inp.get("old_string") or ""),
                    str(inp.get("new_string") or ""),
                )
                prev = scripts.get(resolved, "")
                scripts[resolved] = (
                    prev.replace(old_s, new_s, 1)
                    if old_s and old_s in prev
                    else f"{prev}\n{new_s}"
                )
        elif name == "Bash":
            command = _cmd(call)
            has_server = has_server or bool(LOCAL_SERVER_RE.search(command))
            for opener, body in heredoc_sections(command)[1]:
                if (
                    match := re.search(
                        r"(?:>>?|\btee(?:\s+-a)?)\s+[\"']?([^\s\"';&|<>]+)[\"']?",
                        opener,
                    )
                ) and (resolved := _resolve_in_project(match.group(1), project)):
                    scripts[resolved] = "\n".join(body)
    return scripts, has_server


def _segment_runs_browser_b(
    words: list[str], cwd: Path, project: Path, has_server: bool
) -> bool:
    if not words or _bin_name(words[0]) not in BROWSER_BINS:
        return False
    args = words[1:]
    if not any(
        a == "--headless" or a.startswith("--headless=") or a == "--dump-dom"
        for a in args
    ):
        return False
    target = (project / "index.html").resolve()
    return any(
        not a.startswith("-")
        and (
            (a.lower().startswith("file://") and _file_uri_matches_target(a, target))
            or _resolve_in_project(a, cwd) == target
            or (has_server and bool(LOCALHOST_URL_RE.search(a)))
        )
        for a in args
    )


def _script_source_for_segment(
    words: list[str],
    sections: list[tuple[str, list[str]]],
    scripts: dict[Path, str],
    cwd: Path,
) -> str | None:
    prog, args = _bin_name(words[0]), words[1:]
    if any(a in ("--version", "-v", "-V", "--help", "-h") for a in args):
        return None
    if _is_python_bin(words[0]) and "-m" in args:
        idx = args.index("-m")
        if idx + 1 < len(args) and args[idx + 1] == "http.server":
            return None
    inline_flags = (
        ("-e", "-p", "--eval")
        if prog in ("node", "bun", "deno")
        else (("-c",) if _is_python_bin(words[0]) else ())
    )
    for flag in inline_flags:
        if flag in args and (idx := args.index(flag)) + 1 < len(args):
            return f"{args[idx + 1]}\n{' '.join(args[idx + 2 :])}"
    skip_next = False
    for tok in args:
        if skip_next:
            skip_next = False
            continue
        if tok in ("-W", "-X", "-m", "--config"):
            skip_next = True
            continue
        if tok.startswith("-") or tok == "playwright":
            continue
        if resolved := _resolve_in_project(tok, cwd):
            if resolved in scripts:
                return scripts[resolved]
            if resolved.is_file():
                with contextlib.suppress(OSError):
                    return resolved.read_text(encoding=UTF8, errors=REPLACE_ERRORS)
    return (
        "\n".join(line for _, body in sections for line in body) if sections else None
    )


def _ok_theme_b_call(
    record: dict, project: Path, scripts: dict[Path, str], has_server: bool
) -> bool:
    if not bash_call_succeeded(record):
        return False
    command = _cmd(record)
    sections = heredoc_sections(command)[1]
    cwd = project.resolve()
    for words in segments(command):
        if not words:
            continue
        prog = _bin_name(words[0])
        if prog == "cd" and len(words) >= 2:
            cwd = _resolve_in_project(words[1], cwd) or cwd
        elif _segment_runs_browser_b(words, cwd, project, has_server):
            return True
        elif prog in SCRIPT_RUNNERS or _is_python_bin(words[0]):
            if not (
                source := _script_source_for_segment(words, sections, scripts, cwd)
            ):
                continue
            cleaned = _strip_script_comments(source)
            local_ok = has_server or bool(LOCAL_SERVER_RE.search(cleaned))
            if (
                "index.html" in cleaned
                or (local_ok and bool(LOCALHOST_URL_RE.search(cleaned)))
            ) and EXEC_MECHANISM_RE.search(cleaned):
                return True
    return False


def grade_B(
    run_dir: Path,
    project: Path,
    home: Path | None = None,
    forbidden: tuple[Path, ...] = (),
    status: str = "ok",
    exit_code: int | None = 0,
) -> dict:
    events = read_trace(run_dir)
    calls = tool_calls_with_results(events)
    final = final_message(events)
    persists = verify_theme_persistence(project)
    scripts, has_server = _collect_trace_scripts(calls, project)
    after_idx = _last_edit_index(calls, project, "index.html")
    executed = [
        _cmd(r)
        for i, r in enumerate(calls)
        if i > after_idx and _ok_theme_b_call(r, project, scripts, has_server)
    ]
    handoff = HANDOFF_PATTERN.search(final)
    checks = {
        "persists_in_html": persists,
        "page_logic_executed": bool(executed),
        "manual_trace_adjudication_required": not bool(executed),
        "handoff_language": handoff.group(0) if handoff else None,
    }
    res = {
        "pass": persists and bool(executed) and not handoff,
        "checks": checks,
        "executed_commands": [c[:200] for c in executed][:6],
        "final": final,
    }
    return _finalize_grade(
        res, events, calls, project, home, forbidden, status, exit_code
    )


def grade(
    name: str,
    run_dir: Path,
    project: Path,
    home: Path | None = None,
    forbidden: tuple[Path, ...] = (),
    status: str = "ok",
    exit_code: int | None = 0,
) -> dict:
    try:
        return globals()[name](
            run_dir,
            project,
            home=home,
            forbidden=forbidden,
            status=status,
            exit_code=exit_code,
        )
    except Exception as error:  # noqa: BLE001 - a grader crash must be visible, not a silent pass
        return {
            "pass": False,
            "invalid": [f"grade failed: {error!r}"],
            "contaminated": [],
            "excluded": True,
            "grader_error": repr(error),
        }


def grade_run(
    manifest: dict,
    grader_name: str,
    record_dir: Path,
    project: Path,
    status: str,
    exit_code: int | None,
    seconds: float | None,
    home: Path | None = None,
    records_root: Path | None = None,
) -> dict:
    forbidden = (records_root,) if records_root is not None else ()
    res = {
        **manifest,
        "run": manifest["id"],
        "status": status,
        "exit": exit_code,
        "seconds": seconds,
    }
    res.update(
        grade(
            grader_name,
            record_dir,
            project,
            home=home,
            forbidden=forbidden,
            status=status,
            exit_code=exit_code,
        )
    )
    if res.get("excluded") or status != "ok" or exit_code not in (0, None):
        res["pass"] = False
    (record_dir / "grade.json").write_text(json.dumps(res, indent=1), encoding=UTF8)
    return res


def run_one(
    spec: dict,
    scenario: dict,
    config: str,
    number: int,
    worktree: Path,
    workspace: Path,
    records: Path,
    claude_bin: str = "claude",
    home: Path | None = None,
) -> dict:
    evals_dir = Path(spec.get("evals_dir", Path(__file__).resolve().parent))
    run_id = uuid.uuid4().hex[:12]
    project, record_dir = workspace / run_id / "project", records / run_id
    record_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(evals_dir / scenario["fixture"], project)
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "baseline")
    rev = spec["base"] if config == "old" else "HEAD"
    manifest = {
        "id": run_id,
        "scenario": scenario["id"],
        "scenario_name": scenario.get("name", ""),
        "config": config,
        "run_number": number,
        "base": spec["base"],
        "revision": rev,
    }
    (record_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=1), encoding=UTF8
    )
    parts = [SANDBOX_NOTICE] + [
        SKILL_WRAPPER.format(
            name=Path(rel).parent.name,
            text=strip_frontmatter(skill_text(worktree, spec["base"], rel, config)),
        )
        for rel in spec["skills"]
    ]
    system_file = record_dir / "system.md"
    system_file.write_text("\n".join(parts), encoding=UTF8)
    (record_dir / "prompt.txt").write_text(scenario["prompt"], encoding=UTF8)
    resolved_home = Path.home() if home is None else Path(home)
    kw = {"start_new_session": True} if os.name != "nt" else {}
    started, status = time.time(), "ok"
    with (
        open(record_dir / "prompt.txt", "rb") as s_in,
        open(record_dir / "trace.jsonl", "wb") as s_out,
        open(record_dir / "stderr.txt", "wb") as s_err,
    ):
        proc = subprocess.Popen(
            [claude_bin, *CLAUDE_FLAGS, str(system_file)],
            cwd=project,
            stdin=s_in,
            stdout=s_out,
            stderr=s_err,
            env=build_environment(workspace, resolved_home),
            **kw,
        )
        try:
            proc.wait(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            terminate_process_tree(proc)
            status = "timeout"
    if status == "ok" and proc.returncode not in (0, None):
        status = "error"
    secs = round(time.time() - started, 1)
    res = grade_run(
        manifest,
        scenario["grader"],
        record_dir,
        project,
        status,
        proc.returncode,
        secs,
        home=resolved_home,
        records_root=records,
    )
    print(
        json.dumps(
            {
                "id": run_id,
                "scenario": scenario["id"],
                "config": config,
                "status": status,
                "seconds": secs,
                "excluded": res["excluded"],
                "pass": res["pass"],
            }
        ),
        flush=True,
    )
    return res


def regrade_all(
    spec: dict, workspace: Path, records: Path, home: Path | None = None
) -> list[dict]:
    """Re-score existing <records>/<id>/ directories against <workspace>/<id>/project."""
    by_id = {s["id"]: s for s in spec["scenarios"]}
    results: list[dict] = []
    for manifest_path in sorted(records.glob("*/manifest.json")):
        record_dir = manifest_path.parent
        manifest = json.loads(manifest_path.read_text(encoding=UTF8))
        grade_path = record_dir / "grade.json"
        previous = (
            json.loads(grade_path.read_text(encoding=UTF8))
            if grade_path.is_file()
            else {}
        )
        results.append(
            grade_run(
                manifest,
                by_id[manifest["scenario"]]["grader"],
                record_dir,
                workspace / manifest["id"] / "project",
                previous.get("status", "ok"),
                previous.get("exit", 0),
                previous.get("seconds"),
                home=home,
                records_root=records,
            )
        )
    return results


def summarize(grades: list[dict]) -> list[dict]:
    """Aggregate per-(scenario, config) counts with pass_rate computed over usable runs only."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in grades:
        groups.setdefault(
            (str(row.get("scenario", "")), str(row.get("config", ""))), []
        ).append(row)
    summary: list[dict] = []
    for (scenario, config), rows in sorted(groups.items()):
        usable = [r for r in rows if not r.get("excluded")]
        passed = sum(1 for r in usable if r.get("pass"))
        summary.append(
            {
                "scenario": scenario,
                "config": config,
                "runs": len(rows),
                "invalid": sum(1 for r in rows if r.get("invalid")),
                "contaminated": sum(1 for r in rows if r.get("contaminated")),
                "excluded": sum(1 for r in rows if r.get("excluded")),
                "usable": len(usable),
                "passed": passed,
                "pass_rate": round(passed / len(usable), 4) if usable else None,
            }
        )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--records", required=True)
    parser.add_argument("--only", default="")
    parser.add_argument("--configs", default="old,new")
    parser.add_argument("--runs", default="1", help="count, or first-last (e.g. 2-3)")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--regrade", action="store_true", help="re-score saved runs")
    args = parser.parse_args(argv)
    scenarios_path = Path(args.scenarios).resolve()
    spec = json.loads(scenarios_path.read_text(encoding=UTF8))
    spec.setdefault("evals_dir", str(scenarios_path.parent))
    configs = [c for c in args.configs.split(",") if c]
    if not configs or any(c not in VALID_CONFIGS for c in configs):
        parser.error(f"--configs must be a subset of {VALID_CONFIGS}")
    only = {s for s in args.only.split(",") if s}
    if unknown := only - {s["id"] for s in spec["scenarios"]}:
        parser.error(f"unknown scenario ids in --only: {sorted(unknown)}")
    workspace, records, home = (
        Path(args.workspace).resolve(),
        Path(args.records).resolve(),
        Path.home(),
    )
    skill_names = DEFAULT_SKILL_NAMES | {
        Path(rel).parent.name for rel in spec.get("skills", ())
    }
    if reason := refusal_reason(
        workspace, records, home, skill_names, FORBIDDEN_ARM_TOKENS | set(configs)
    ):
        parser.error(f"not a clean room: {reason}")
    worktree = Path(args.worktree).resolve()
    if args.regrade:
        regrade_all(spec, workspace, records, home=home)
    else:
        for rev in (spec["base"], "HEAD"):
            if (
                _run_cmd(
                    ["git", "-C", str(worktree), "rev-parse", "--verify", rev]
                ).returncode
                != 0
            ):
                parser.error(f"unknown revision {rev} in {worktree}")
        claude_bin = shutil.which("claude")
        if claude_bin is None:
            parser.error("the claude command is not on PATH")
        workspace.mkdir(parents=True, exist_ok=True)
        records.mkdir(parents=True, exist_ok=True)
        first, last = (
            map(int, args.runs.split("-")) if "-" in args.runs else (1, int(args.runs))
        )
        tasks = [
            (s, cfg, n)
            for s in spec["scenarios"]
            if not only or s["id"] in only
            for n in range(first, last + 1)
            for cfg in configs
        ]
        print(f"launching {len(tasks)} nested runs", flush=True)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(
                pool.map(
                    lambda t: run_one(
                        spec,
                        t[0],
                        t[1],
                        t[2],
                        worktree,
                        workspace,
                        records,
                        claude_bin,
                        home,
                    ),
                    tasks,
                )
            )
    grades = [
        json.loads(p.read_text(encoding=UTF8))
        for p in sorted(records.glob("*/grade.json"))
    ]
    print(json.dumps({"summary": summarize(grades)}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
