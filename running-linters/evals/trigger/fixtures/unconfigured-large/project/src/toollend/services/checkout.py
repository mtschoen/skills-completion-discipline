from datetime import date

from toollend.config import Settings
from toollend.domain import Library, Loan
from toollend.errors import NotAvailable
from toollend.ids import next_id
from toollend.policies.borrowing_limits import (
    require_good_standing,
    require_under_loan_limit,
)
from toollend.policies.loan_periods import loan_days
from toollend.policies.opening_days import due_date
from toollend.policies.reservations import conflicting


def lend(
    library: Library,
    item_id: str,
    member_id: str,
    today: date,
    settings: Settings,
) -> Loan:
    item = library.item(item_id)
    require_good_standing(library, member_id, settings)
    require_under_loan_limit(library, member_id, settings)
    if item.retired:
        raise NotAvailable(f"{item.name} has been retired")
    if library.open_loan_for_item(item_id):
        raise NotAvailable(f"{item.name} is already out")
    due = due_date(today, loan_days(item.category), settings)
    if conflicting(library, item_id, today, due, ignore_member=member_id):
        raise NotAvailable(f"{item.name} is reserved during that period")
    loan = Loan(next_id("LN", library.loans), item_id, member_id, today, due)
    library.loans[loan.id] = loan
    return loan
