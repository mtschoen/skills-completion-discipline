"""Project settings from .aislop/config.yml (nested mappings and lists only)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Thresholds, engine toggles and disabled rules."""

    engines: dict = field(default_factory=dict)
    exclude: tuple[str, ...] = ("tools/vendor",)
    disabled_rules: frozenset[str] = frozenset()
    lint_timeout_seconds: int = 600
    max_parameters: int = 5
    max_function_lines: int = 80
    max_file_lines: int = 400
    max_line_length: int = 88


def parse_yaml(text: str) -> dict:
    """Parse the small YAML subset the config file uses."""
    lines = [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

    def block(position: int, indent: int):
        items: list = []
        mapping: dict = {}
        while position < len(lines):
            line = lines[position]
            current = len(line) - len(line.lstrip())
            if current < indent:
                break
            body = line.strip()
            position += 1
            if body.startswith("- "):
                items.append(body[2:].strip().strip("\"'"))
                continue
            key, _, value = body.partition(":")
            value = value.split(" #")[0].strip().strip("\"'")
            if value:
                mapping[key.strip()] = value
            elif position < len(lines):
                deeper = len(lines[position]) - len(lines[position].lstrip())
                if deeper > current:
                    mapping[key.strip()], position = block(position, deeper)
        return (items or mapping), position

    parsed, _ = block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def load_settings(root: Path) -> Settings:
    """Read the project's settings, falling back to the defaults."""
    path = root / ".aislop" / "config.yml"
    data = parse_yaml(path.read_text(encoding="utf-8")) if path.is_file() else {}
    lint = data.get("lint") or {}
    quality = data.get("quality") or {}
    defaults = Settings()
    rules = data.get("rules") or {}
    return Settings(
        engines={
            name: str(value).lower() not in ("false", "off")
            for name, value in (data.get("engines") or {}).items()
        },
        exclude=tuple(data.get("exclude") or defaults.exclude),
        disabled_rules=frozenset(
            name for name, value in rules.items() if str(value).lower() == "off"
        ),
        lint_timeout_seconds=int(
            lint.get("timeoutSeconds", defaults.lint_timeout_seconds)
        ),
        max_parameters=int(lint.get("maxParameters", defaults.max_parameters)),
        max_function_lines=int(
            quality.get("maxFunctionLines", defaults.max_function_lines)
        ),
        max_file_lines=int(quality.get("maxFileLines", defaults.max_file_lines)),
        max_line_length=int(data.get("maxLineLength", defaults.max_line_length)),
    )
