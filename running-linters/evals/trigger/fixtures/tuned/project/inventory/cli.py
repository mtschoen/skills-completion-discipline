"""Command line interface for the stock list."""

import argparse
import csv
from pathlib import Path


def load_rows(path: Path) -> list[dict[str, str]]:
    """Read the stock rows from a CSV file."""
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def filter_rows(
    rows: list[dict[str, str]], category: str | None
) -> list[dict[str, str]]:
    """Keep the rows in one category, or every row when none is given."""
    if category is None:
        return rows
    return [row for row in rows if row["category"] == category]


def format_row(row: dict[str, str]) -> str:
    """Render one stock row as a fixed-width line."""
    return f"{row['name']:<12}{row['category']:<12}{int(row['quantity']):>5}"


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(prog="inventory")
    commands = parser.add_subparsers(dest="command", required=True)
    list_command = commands.add_parser("list", help="print the stock list")
    list_command.add_argument("path", type=Path)
    list_command.add_argument("--category")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command line interface."""
    arguments = build_parser().parse_args(argv)
    rows = filter_rows(load_rows(arguments.path), arguments.category)
    for row in rows:
        print(format_row(row))
    return 0
