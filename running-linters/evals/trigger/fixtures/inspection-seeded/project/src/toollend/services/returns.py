from datetime import date

from toollend.domain import Fee, Library
from toollend.errors import NotAvailable
from toollend.ids import next_id
from toollend.policies.fees import late_fee_cents


def return_loan(
    library: Library, loan_id: str, today: date, condition_note: str = ""
) -> Fee | None:
    """Close a loan and charge a late fee if one is owed."""
    loan = library.loan(loan_id)
    if not loan.is_open:
        raise NotAvailable(f"{loan_id} was already returned")
    item = library.item(loan.item_id)
    loan.returned_on = today
    if condition_note:
        item.condition_note = condition_note
    cents = late_fee_cents(loan, item.category, today)
    if not cents:
        return None
    fee = Fee(
        next_id("FEE", library.fees),
        loan.member_id,
        cents,
        f"late return of {item.name}",
        today,
        loan_id=loan.id,
    )
    library.fees[fee.id] = fee
    return fee
