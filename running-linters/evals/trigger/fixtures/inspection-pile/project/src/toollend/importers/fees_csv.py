"""Outstanding fees from the treasurer's ledger."""

import csv
from datetime import date
from pathlib import Path

from toollend.domain import Fee, Library
from toollend.ids import next_id


def import_fees(library: Library, path: Path, today: date) -> int:
    by_email = {member.email: member.id for member in library.members.values()}
    added = 0
    # Read the ledger
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            # Get the member
            member_id = by_email.get(row.get("Email", "").strip().lower())
            if member_id is None:
                print(f"no member for {row.get('Email')}")
                continue
            try:
                cents = round(float(row["Amount"].lstrip("$")) * 100)
            except Exception:
                print(f"bad amount for {row.get('Email')}")
                continue
            # Skip zero balances
            if cents <= 0:
                continue
            fee = Fee(
                next_id("FEE", library.fees),
                member_id,
                cents,
                "carried over from ledger",
                today,
            )
            library.fees[fee.id] = fee
            added += 1
            print(f"charged {member_id} {cents}")
    print(f"imported {added} balances")
    return added
