from datetime import date

from toollend.domain import Library, Reservation


def conflicting(
    library: Library,
    item_id: str,
    start: date,
    end: date,
    ignore_member: str | None = None,
) -> list[Reservation]:
    """Live reservations by other people that overlap the window."""
    return [
        reservation
        for reservation in library.reservations.values()
        if reservation.item_id == item_id
        and reservation.member_id != ignore_member
        and reservation.overlaps(start, end)
    ]
