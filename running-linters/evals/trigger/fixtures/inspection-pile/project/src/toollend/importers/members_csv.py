"""Members from the old sign-up spreadsheet."""

import csv
from datetime import date
from pathlib import Path

from toollend.domain import Library
from toollend.services import membership


def import_members(library: Library, path: Path, today: date) -> int:
    added = 0
    skipped = 0
    # Open the file
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    print(f"read {len(rows)} rows from {path.name}")
    # Loop through the rows
    for number, row in enumerate(rows, start=2):
        name = (row.get("Name") or row.get("Full name") or "").strip()
        email = (row.get("Email") or "").strip()
        # Skip empty rows
        if not name and not email:
            continue
        try:
            membership.join(library, name, email, today)
            added += 1
            print(f"row {number}: added {name}")
        except Exception as error:
            print(f"row {number}: skipped, {error}")
            skipped += 1
    # Print the summary
    print(f"added {added}, skipped {skipped}")
    return added
