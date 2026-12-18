"""Cross-platform machine-maintenance implementation (issue 145).

Runs on stock Python 3.9 with no third-party dependency: `scripts/mm.py`
guards the floor before this package is imported, and `ci/python-floor.py`
plus the ruff py39 target keep it there. The package contains the audit
sections, cleanup runner and platform probes for Linux, macOS and Windows.
"""
