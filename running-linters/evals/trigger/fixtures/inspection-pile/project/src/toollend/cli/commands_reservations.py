from datetime import date

from toollend.cli.context import Context
from toollend.services import reservations


def register(subparsers) -> None:
    reserve = subparsers.add_parser("reserve", help="hold a tool for later")
    reserve.add_argument("item_id")
    reserve.add_argument("member_id")
    reserve.add_argument("start", type=date.fromisoformat)
    reserve.set_defaults(handler=make_reservation)
    unreserve = subparsers.add_parser("unreserve", help="cancel a hold")
    unreserve.add_argument("reservation_id")
    unreserve.set_defaults(handler=cancel_reservation)


def make_reservation(context: Context, options) -> str:
    reservation = reservations.reserve(
        context.library,
        options.item_id,
        options.member_id,
        options.start,
        context.today,
        context.settings,
    )
    context.changed = True
    return (
        f"{reservation.id} held from {reservation.start_on.isoformat()} "
        f"to {reservation.end_on.isoformat()}"
    )


def cancel_reservation(context: Context, options) -> str:
    reservations.cancel(context.library, options.reservation_id)
    context.changed = True
    return f"cancelled {options.reservation_id}"
