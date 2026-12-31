"""The rules each engine applies."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass

from scan_settings import Settings

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Finding:
    """One rule violation."""

    engine: str
    rule: str
    file: str
    line: int
    message: str
    help: str
    severity: str = "warning"


@dataclass(frozen=True)
class Source:
    """A file under analysis."""

    path: str
    text: str
    tree: ast.Module | None


def format_rules(source: Source, settings: Settings) -> Iterator[Finding]:
    """Check whitespace and line length."""
    for number, line in enumerate(source.text.splitlines(), 1):
        problem = None
        if len(line) > settings.max_line_length:
            problem = f"Line is longer than {settings.max_line_length} characters"
        elif line != line.rstrip():
            problem = "Trailing whitespace"
        elif line.startswith("\t"):
            problem = "Tab indentation"
        if problem:
            yield Finding(
                "format",
                "format/layout",
                source.path,
                number,
                problem,
                "Reformat the line",
            )


SLOP_PATTERNS = (
    ("ai-slop/todo-stub", r"#\s*(TODO|FIXME|XXX)\b", "Unfinished TODO stub"),
    (
        "ai-slop/narrative-comment",
        r"^\s*#\s*(Now|First|Then|Next|Finally|Here we|This (function|code|loop))\b",
        "Comment narrates the code",
    ),
    ("ai-slop/bare-except", r"^\s*except\s*:", "Bare except hides every error"),
)


def slop_rules(source: Source, settings: Settings) -> Iterator[Finding]:
    """Check for patterns that generated code leaves behind."""
    for number, line in enumerate(source.text.splitlines(), 1):
        for rule, pattern, message in SLOP_PATTERNS:
            if re.search(pattern, line):
                yield Finding(
                    "ai-slop", rule, source.path, number, message, "Remove or rewrite"
                )


def quality_rules(source: Source, settings: Settings) -> Iterator[Finding]:
    """Check file and function size."""
    total = len(source.text.splitlines())
    if total > settings.max_file_lines:
        yield Finding(
            "code-quality",
            "complexity/file-too-large",
            source.path,
            1,
            f"File has {total} lines (limit {settings.max_file_lines})",
            "Split the module",
        )
    for node in ast.walk(source.tree) if source.tree else ():
        if not isinstance(node, FUNCTIONS):
            continue
        length = (node.end_lineno or node.lineno) - node.lineno + 1
        if length > settings.max_function_lines:
            yield Finding(
                "code-quality",
                "complexity/function-too-long",
                source.path,
                node.lineno,
                f"`{node.name}` has {length} lines "
                f"(limit {settings.max_function_lines})",
                "Extract helpers",
            )


def security_rules(source: Source, settings: Settings) -> Iterator[Finding]:
    """Check for dynamic evaluation and shell invocation."""
    for node in ast.walk(source.tree) if source.tree else ():
        if not isinstance(node, ast.Call):
            continue
        dynamic = isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec")
        shell = any(
            keyword.arg == "shell" and getattr(keyword.value, "value", None) is True
            for keyword in node.keywords
        )
        if dynamic or shell:
            yield Finding(
                "security",
                "security/dynamic-execution",
                source.path,
                node.lineno,
                "Dynamic execution of a string",
                "Call the code directly",
                "error",
            )


def too_many_parameters(node: ast.AST, settings: Settings) -> str | None:
    """Flag a function whose signature has grown past the limit."""
    if not isinstance(node, FUNCTIONS):
        return None
    arguments = node.args
    named = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    count = sum(argument.arg not in ("self", "cls") for argument in named)
    if count <= settings.max_parameters:
        return None
    return f"`{node.name}` takes {count} parameters (limit {settings.max_parameters})"


def successive_zip(node: ast.AST, settings: Settings) -> str | None:
    """Flag zip(items, items[1:])."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
        return None
    if node.func.id != "zip" or len(node.args) != 2:
        return None
    first, second = node.args
    if not (isinstance(second, ast.Subscript) and isinstance(second.slice, ast.Slice)):
        return None
    lower = second.slice.lower
    if getattr(lower, "value", None) != 1:
        return None
    base = first.value if isinstance(first, ast.Subscript) else first
    if ast.dump(base) != ast.dump(second.value):
        return None
    return "Pairs of successive items built by zipping a sequence with its own slice"


def local_clock(node: ast.AST, settings: Settings) -> str | None:
    """Flag a date or time read from the host's local clock."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return None
    owner = ast.unparse(node.func.value).split(".")[-1]
    name = node.func.attr
    arguments = [*node.args, *node.keywords]
    local_date = owner == "date" and name == "today"
    naive_time = owner == "datetime" and (
        name in ("today", "utcnow") or (name == "now" and not arguments)
    )
    if local_date or naive_time:
        return f"`{owner}.{name}()` depends on the host's local time zone"
    return None


LINT_RULES = (
    (
        "lint/too-many-arguments",
        too_many_parameters,
        "Group related parameters into one object",
    ),
    ("lint/successive-zip", successive_zip, "Use itertools.pairwise"),
    (
        "lint/naive-clock",
        local_clock,
        "Pass the date in, or use datetime.now(tz) with an explicit zone",
    ),
)


def lint_rules(source: Source, settings: Settings) -> Iterator[Finding]:
    """Check the syntax tree for likely bugs and bad patterns."""
    for node in ast.walk(source.tree) if source.tree else ():
        for rule, check, advice in LINT_RULES:
            message = check(node, settings)
            if message:
                line = getattr(node, "lineno", 1)
                yield Finding("lint", rule, source.path, line, message, advice)


def flow_paths(tree: ast.Module) -> int:
    """Count the execution paths flow analysis has to follow."""
    total = 0
    for node in ast.walk(tree):
        if isinstance(node, FUNCTIONS):
            branches = sum(isinstance(child, ast.If) for child in ast.walk(node))
            total += 2**branches
    return total
