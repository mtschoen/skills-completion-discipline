from datetime import date

from toollend.config import Settings
from toollend.domain import Library, Reservation
from toollend.errors import NotAvailable
from toollend.ids import next_id
from toollend.policies.borrowing_limits import require_good_standing
from toollend.policies.loan_periods import loan_days
from toollend.policies.opening_days import due_date
from toollend.policies.reservations import conflicting


def reserve(
    library: Library,
    item_id: str,
    member_id: str,
    start_on: date,
    today: date,
    settings: Settings,
) -> Reservation:
    item = library.item(item_id)
    require_good_standing(library, member_id, settings)
    if start_on < today:
        raise NotAvailable("reservations cannot start in the past")
    end_on = due_date(start_on, loan_days(item.category), settings)
    loan = library.open_loan_for_item(item_id)
    if loan and loan.due_on >= start_on:
        raise NotAvailable(f"{item.name} is out until {loan.due_on.isoformat()}")
    if conflicting(library, item_id, start_on, end_on):
        raise NotAvailable(f"{item.name} is already reserved then")
    reservation = Reservation(
        next_id("RSV", library.reservations), item_id, member_id, start_on, end_on
    )
    library.reservations[reservation.id] = reservation
    return reservation


def cancel(library: Library, reservation_id: str) -> None:
    library.reservation(reservation_id).cancelled = True
