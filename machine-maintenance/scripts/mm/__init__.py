"""Cross-platform machine-maintenance implementation (issue 145).

Runs on stock Python 3.9 with no third-party dependency: `scripts/mm.py`
guards the floor before this package is imported, and `ci/python-floor.py`
plus the ruff py39 target keep it there. Migration slices 2 to 6 fill in the
audit sections, the cleanup runner and the platform probes; until then the
bash and PowerShell scripts stay the documented entry points.
"""
