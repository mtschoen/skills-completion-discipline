#!/usr/bin/env python3
"""Entry point for the machine-maintenance Python package.

Everything in this file must stay parseable and runnable on very old Python 3
(no f-strings, no annotations, no walrus), so an interpreter below the floor
prints one actionable line instead of a SyntaxError traceback. The floor is
Python 3.9, the stock macOS interpreter; see section 5 of
docs/superpowers/specs/2026-12-16-machine-maintenance-python-consolidation-design.md
and the guard pattern agent-statusline established in PR 123.
"""

import os
import sys

MIN_PYTHON = (3, 9)


def is_too_old(version_info):
    """True when version_info is below the supported floor."""
    return tuple(version_info[:2]) < MIN_PYTHON


def too_old_message(version_info, executable):
    """One-line diagnosis for an interpreter that cannot run the package."""
    have = ".".join([str(part) for part in version_info[:3]])
    want = ".".join([str(part) for part in MIN_PYTHON])
    return (
        "mm.py: "
        + str(executable)
        + " is Python "
        + have
        + ", but machine-maintenance needs "
        + want
        + "+. Install Python "
        + want
        + "+ and make python3 resolve to it."
    )


def main(argv):
    """Guard the floor, then delegate to mm.cli."""
    if is_too_old(sys.version_info):
        sys.stderr.write(too_old_message(sys.version_info, sys.executable) + "\n")
        return 1
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        # Running as a script already puts this directory first; the insert
        # keeps `import mm` working when a launcher execs the file by path.
        sys.path.insert(0, here)
    from mm.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
