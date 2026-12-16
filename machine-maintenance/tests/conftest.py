"""Shared collection setup for the machine-maintenance suite.

The Python package under test lives in ``scripts/mm``, which is not an
installed distribution, so the tests import it through ``scripts`` on
``sys.path``. Doing it here keeps every test module's imports at the top of
the file, where ruff's E402 expects them.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
