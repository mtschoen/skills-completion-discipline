from datetime import date

from toollend.domain import Library, Loan
from toollend.money import format_cents
from toollend.policies.fees import late_fee_cents
from toollend.reports.tables import render


def overdue_loans(library: Library, today: date) -> list[Loan]:
    late = [loan for loan in library.open_loans() if loan.days_late(today) > 0]
    return sorted(late, key=lambda loan: (loan.due_on, loan.id))


def overdue_report(library: Library, today: date) -> str:
    rows = []
    for loan in overdue_loans(library, today):
        item = library.item(loan.item_id)
        fee = late_fee_cents(loan, item.category, today)
        rows.append(
            [
                loan.id,
                item.name,
                library.member(loan.member_id).name,
                loan.due_on.isoformat(),
                str(loan.days_late(today)),
                format_cents(fee),
            ]
        )
    return render(["Loan", "Item", "Member", "Due", "Days", "Fee"], rows)
