#!/usr/bin/env python3
"""Mechanical Python 3.9 floor gate for the machine-maintenance package.

``ast.parse(source, feature_version=(3, 9))`` rejects the syntax the floor
forbids on whatever interpreter the fleet image bakes, so the floor holds even
where no 3.9 exists (design spec section 5, item 2). It cannot see stdlib
calls newer than 3.9 or annotations evaluated at import time; the
GitHub-hosted 3.9 pytest leg in .github/workflows/lint.yml covers those.

Usage: ci/python-floor.py DIRECTORY [DIRECTORY ...]

Exits 1 when any file parses only on a newer Python, 2 on a usage error.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

FLOOR = (3, 9)


def check_file(path: Path) -> str:
    """Empty when the file parses at the floor, otherwise one reason."""
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"could not be read: {exc}"
    try:
        ast.parse(source, filename=str(path), feature_version=FLOOR)
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    return ""


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: ci/python-floor.py DIRECTORY [DIRECTORY ...]", file=sys.stderr)
        return 2
    roots = [Path(item) for item in argv]
    missing = [str(root) for root in roots if not root.is_dir()]
    if missing:
        # Fail closed on the gate's own input: a step pointed at a path that
        # does not exist must not look like a passing floor check.
        print(f"not a directory: {', '.join(missing)}", file=sys.stderr)
        return 1
    floor = f"{FLOOR[0]}.{FLOOR[1]}"
    failures = 0
    checked = 0
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            checked += 1
            reason = check_file(path)
            if reason:
                failures += 1
                print(f"{path}: needs a Python newer than {floor}, {reason}")
    print(f"Python {floor} floor: {checked - failures} of {checked} files parse")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
