"""Loan history for the spreadsheet the treasurer keeps."""

import csv
import io

from toollend.domain import Library

HEADER = ["loan_id", "item", "member", "lent_on", "due_on", "returned_on"]


def export_loans(library: Library) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HEADER)
    for key in sorted(library.loans):
        loan = library.loans[key]
        writer.writerow(
            [
                loan.id,
                library.item(loan.item_id).name,
                library.member(loan.member_id).name,
                loan.lent_on.isoformat(),
                loan.due_on.isoformat(),
                loan.returned_on.isoformat() if loan.returned_on else "",
            ]
        )
    return buffer.getvalue()
