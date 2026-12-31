"""Parse arguments, run one command, save if it changed anything."""

import argparse
import sys

from toollend import __version__, clock
from toollend.cli import (
    commands_import,
    commands_items,
    commands_loans,
    commands_members,
    commands_reports,
    commands_reservations,
    commands_tools,
)
from toollend.cli.context import Context
from toollend.config import DEFAULT_SETTINGS
from toollend.errors import LendingError
from toollend.storage import json_store
from toollend.storage.paths import data_path

COMMAND_MODULES = (
    commands_items,
    commands_members,
    commands_loans,
    commands_reservations,
    commands_reports,
    commands_import,
    commands_tools,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toollend", description="Tool library lending records."
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--data", help="data file (default: toollend.json)")
    parser.add_argument("--today", help="pin today's date, YYYY-MM-DD")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="command")
    for module in COMMAND_MODULES:
        module.register(subparsers)
    return parser


def main(arguments: list[str] | None = None) -> int:
    options = build_parser().parse_args(arguments)
    path = data_path(options.data)
    try:
        context = Context(
            json_store.load(path),
            clock.today(options.today),
            DEFAULT_SETTINGS,
            path,
        )
        output = options.handler(context, options)
        if context.changed:
            json_store.save(context.library, context.path)
    except LendingError as error:
        print(f"toollend: {error}", file=sys.stderr)
        return 1
    print(output)
    return 0


def run() -> None:
    sys.exit(main())
