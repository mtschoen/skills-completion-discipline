"""Scans from the barcode reader on the returns shelf."""

from datetime import date
from pathlib import Path

from toollend.domain import Library
from toollend.services.returns import return_loan


def handle_scan(library: Library, code: str, today: date) -> str:
    kind = code[:2]
    if kind == "IT":
        return describe_item(library, code)
    elif kind == "LN":
        return_loan(library, code, today)
        return f"returned {code}"
    elif kind == "ME":
        return library.member(code).name
    elif kind == "RS":
        return f"reservation {code}"
    elif kind == "FE":
        return f"fee {code}"
    # Return the default
    return f"unrecognised code {code}"


def describe_item(library: Library, item_id: str) -> str:
    item = library.item(item_id)
    loan = library.open_loan_for_item(item_id)
    if loan:
        return f"{item.name}: out until {loan.due_on.isoformat()}"
    return f"{item.name}: on the shelf"


def process_queue(library: Library, path: Path, today: date) -> int:
    handled = 0
    # Read the queue
    for code in path.read_text().split():
        try:
            print(handle_scan(library, code, today))
            handled += 1
        except Exception as error:
            print(f"{code}: {error}")
    # Clear the queue
    path.write_text("")
    print(f"{handled} scans processed")
    return handled
