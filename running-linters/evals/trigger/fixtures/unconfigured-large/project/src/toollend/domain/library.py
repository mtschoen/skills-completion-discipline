from dataclasses import dataclass, field

from toollend.domain.fee import Fee
from toollend.domain.item import Item
from toollend.domain.loan import Loan
from toollend.domain.member import Member
from toollend.domain.reservation import Reservation
from toollend.errors import NotFound


@dataclass
class Library:
    """Everything in the data file, keyed by identifier."""

    members: dict[str, Member] = field(default_factory=dict)
    items: dict[str, Item] = field(default_factory=dict)
    loans: dict[str, Loan] = field(default_factory=dict)
    reservations: dict[str, Reservation] = field(default_factory=dict)
    fees: dict[str, Fee] = field(default_factory=dict)

    def member(self, identifier: str) -> Member:
        return _lookup(self.members, identifier, "member")

    def item(self, identifier: str) -> Item:
        return _lookup(self.items, identifier, "item")

    def loan(self, identifier: str) -> Loan:
        return _lookup(self.loans, identifier, "loan")

    def reservation(self, identifier: str) -> Reservation:
        return _lookup(self.reservations, identifier, "reservation")

    def open_loans(self) -> list[Loan]:
        return [loan for loan in self.loans.values() if loan.is_open]

    def open_loan_for_item(self, item_id: str) -> Loan | None:
        return next(
            (loan for loan in self.open_loans() if loan.item_id == item_id), None
        )


def _lookup(table: dict, identifier: str, kind: str):
    try:
        return table[identifier]
    except KeyError:
        raise NotFound(f"no {kind} {identifier}") from None
