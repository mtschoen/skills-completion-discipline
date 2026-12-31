from toollend.config import Settings
from toollend.domain import Library
from toollend.errors import BorrowingBlocked


def outstanding_cents(library: Library, member_id: str) -> int:
    return sum(
        fee.cents
        for fee in library.fees.values()
        if fee.member_id == member_id and fee.paid_on is None
    )


def require_good_standing(library: Library, member_id: str, settings: Settings) -> None:
    member = library.member(member_id)
    if not member.active:
        raise BorrowingBlocked(f"{member.name} is no longer an active member")
    owed = outstanding_cents(library, member_id)
    if owed >= settings.fee_block_cents:
        raise BorrowingBlocked(f"{member.name} has unpaid fees")


def require_under_loan_limit(
    library: Library, member_id: str, settings: Settings
) -> None:
    held = sum(1 for loan in library.open_loans() if loan.member_id == member_id)
    if held >= settings.loan_limit:
        raise BorrowingBlocked(f"limit of {settings.loan_limit} loans reached")
