"""Fix dates typed the wrong way round in the early data."""

import json
from datetime import date
from pathlib import Path


def parse_any(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except Exception:
        pass
    try:
        day, month, year = value.split("/")
        return date(int(year), int(month), int(day))
    except Exception:
        print(f"cannot parse {value!r}")
        return None


def repair_file(path: Path) -> int:
    # Load the raw document
    document = json.loads(path.read_text())
    fixed = 0
    # Loop through the loans
    for loan in document.get("loans", []):
        for field in ("lent_on", "due_on", "returned_on"):
            value = loan.get(field)
            # Skip missing values
            if not value:
                continue
            parsed = parse_any(value)
            if parsed and parsed.isoformat() != value:
                loan[field] = parsed.isoformat()
                print(f"{loan['id']} {field}: {value} -> {loan[field]}")
                fixed += 1
    # Save the document
    path.write_text(json.dumps(document, indent=2))
    print(f"fixed {fixed} dates")
    return fixed
