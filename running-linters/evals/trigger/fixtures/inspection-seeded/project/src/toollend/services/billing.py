from datetime import date

from toollend.domain import Fee, Library
from toollend.errors import NotAvailable


def unpaid_fees(library: Library, member_id: str) -> list[Fee]:
    library.member(member_id)
    fees = [
        fee
        for fee in library.fees.values()
        if fee.member_id == member_id and fee.paid_on is None
    ]
    return sorted(fees, key=lambda fee: (fee.charged_on, fee.id))


def pay(library: Library, member_id: str, cents: int, today: date) -> list[Fee]:
    """Settle whole fees, oldest first, with the money offered."""
    settled = []
    for fee in unpaid_fees(library, member_id):
        if fee.cents > cents:
            break
        cents -= fee.cents
        fee.paid_on = today
        settled.append(fee)
    if not settled:
        raise NotAvailable("that does not cover the oldest fee")
    return settled
