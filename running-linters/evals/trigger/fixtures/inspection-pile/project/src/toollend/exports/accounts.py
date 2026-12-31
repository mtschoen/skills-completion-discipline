"""Payments for the treasurer."""

import csv
from pathlib import Path

from toollend.domain import Library
from toollend.money import format_cents


def export_payments(library: Library, month: str, path: Path) -> int:
    total = 0
    count = 0
    # Open the output file
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "member", "reason", "amount"])
        # Loop through the fees
        for fee in library.fees.values():
            # Skip unpaid fees
            if fee.paid_on is None:
                continue
            if not fee.paid_on.isoformat().startswith(month):
                continue
            try:
                name = library.member(fee.member_id).name
            except Exception:
                print(f"{fee.id}: member {fee.member_id} is missing")
                name = fee.member_id
            writer.writerow([fee.paid_on, name, fee.reason, format_cents(fee.cents)])
            total += fee.cents
            count += 1
    # Print the totals
    print(f"{count} payments")
    print(f"total {format_cents(total)}")
    print(f"wrote {path}")
    return total
