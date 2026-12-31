from toollend.cli.context import Context
from toollend.money import format_cents, parse_cents
from toollend.services import billing, membership


def register(subparsers) -> None:
    members = subparsers.add_parser("members", help="manage members")
    actions = members.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="register a member")
    add.add_argument("name")
    add.add_argument("--email", required=True)
    add.set_defaults(handler=add_member)
    leave = actions.add_parser("leave", help="close a membership")
    leave.add_argument("member_id")
    leave.set_defaults(handler=close_membership)
    owes = actions.add_parser("owes", help="show unpaid fees")
    owes.add_argument("member_id")
    owes.set_defaults(handler=show_fees)
    pay = actions.add_parser("pay", help="record a payment")
    pay.add_argument("member_id")
    pay.add_argument("amount", type=parse_cents)
    pay.set_defaults(handler=record_payment)


def add_member(context: Context, options) -> str:
    member = membership.join(
        context.library, options.name, options.email, context.today
    )
    context.changed = True
    return f"added {member.id} {member.name}"


def close_membership(context: Context, options) -> str:
    membership.leave(context.library, options.member_id)
    context.changed = True
    return f"closed {options.member_id}"


def show_fees(context: Context, options) -> str:
    fees = billing.unpaid_fees(context.library, options.member_id)
    lines = [f"{fee.id}  {format_cents(fee.cents)}  {fee.reason}" for fee in fees]
    total = sum(fee.cents for fee in fees)
    return "\n".join([*lines, f"total {format_cents(total)}"])


def record_payment(context: Context, options) -> str:
    settled = billing.pay(
        context.library, options.member_id, options.amount, context.today
    )
    context.changed = True
    return "paid " + ", ".join(fee.id for fee in settled)
