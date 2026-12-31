"""Command line entry point: scan, ci and the per-edit hook."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scan_engines import FAST_ENGINES, scan
from scan_report import VERSION, render_hook, render_json, render_text
from scan_settings import load_settings

EPILOG = """
suppressing a finding:
  # aislop-ignore-next-line <rule> -- reason   the line that follows
  # aislop-ignore-line <rule> -- reason        the same line
  # aislop-ignore-file <rule> -- reason        the whole file

  .aislop/config.yml can turn a rule off for the project:
    rules:
      <rule>: off
"""


def parse_arguments(arguments: list[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(
        prog="aislop",
        description="The quality gate for agentic coding.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("scan", "score the project and print findings"),
        ("ci", "scan and fail when the quality gate is not met"),
    ):
        command = commands.add_parser(
            name,
            help=help_text,
            epilog=EPILOG,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        command.add_argument("paths", nargs="*", default=["."])
        command.add_argument("--json", action="store_true", help="output JSON")
        command.add_argument("-d", "--verbose", action="store_true")
    hook = commands.add_parser("hook", help="check one edited file (fast engines)")
    hook.add_argument("agent", choices=["claude"])
    return parser.parse_args(arguments)


def run_hook(root: Path) -> int:
    """Check the file named in the hook payload on standard input."""
    try:
        payload = json.load(sys.stdin)
        edited = Path(payload["tool_input"]["file_path"])
    except (ValueError, KeyError, TypeError):
        return 0
    edited = edited if edited.is_absolute() else root / edited
    if edited.suffix != ".py" or not edited.is_file():
        return 0
    report = scan(root, [edited], load_settings(root), engines=FAST_ENGINES)
    print(render_hook(report))
    return 0


def main(arguments: list[str] | None = None) -> int:
    """Dispatch to the requested command."""
    options = parse_arguments(arguments)
    root = Path.cwd()
    if options.command == "hook":
        return run_hook(root)
    settings = load_settings(root)
    report = scan(root, [root / path for path in options.paths], settings)
    render = render_json if options.json else render_text
    print(render(report))
    return 1 if options.command == "ci" and report.findings else 0


if __name__ == "__main__":
    sys.exit(main())
