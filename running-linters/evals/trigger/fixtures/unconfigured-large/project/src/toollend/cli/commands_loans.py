from toollend.cli.context import Context
from toollend.money import format_cents
from toollend.reports.tables import render
from toollend.services.checkout import lend
from toollend.services.returns import return_loan


def register(subparsers) -> None:
    lending = subparsers.add_parser("lend", help="lend a tool")
    lending.add_argument("item_id")
    lending.add_argument("member_id")
    lending.set_defaults(handler=lend_item)
    returning = subparsers.add_parser("return", help="take a tool back")
    returning.add_argument("loan_id")
    returning.add_argument("--note", default="", help="condition note")
    returning.set_defaults(handler=take_back)
    loans = subparsers.add_parser("loans", help="list open loans")
    loans.add_argument("--member", help="only this member's loans")
    loans.set_defaults(handler=list_loans)


def lend_item(context: Context, options) -> str:
    loan = lend(
        context.library,
        options.item_id,
        options.member_id,
        context.today,
        context.settings,
    )
    context.changed = True
    return f"{loan.id} due {loan.due_on.isoformat()}"


def take_back(context: Context, options) -> str:
    fee = return_loan(context.library, options.loan_id, context.today, options.note)
    context.changed = True
    if fee:
        return f"returned {options.loan_id}, late fee {format_cents(fee.cents)}"
    return f"returned {options.loan_id}"


def list_loans(context: Context, options) -> str:
    loans = sorted(context.library.open_loans(), key=lambda loan: loan.id)
    if options.member:
        loans = [loan for loan in loans if loan.member_id == options.member]
    rows = [
        [
            loan.id,
            context.library.item(loan.item_id).name,
            context.library.member(loan.member_id).name,
            loan.due_on.isoformat(),
            "late" if loan.days_late(context.today) else "",
        ]
        for loan in loans
    ]
    return render(["Loan", "Item", "Member", "Due", "Status"], rows)
