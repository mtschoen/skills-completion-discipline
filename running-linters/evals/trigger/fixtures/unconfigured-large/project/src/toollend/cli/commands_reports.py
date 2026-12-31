from pathlib import Path

from toollend.cli.context import Context
from toollend.notices.outbox import write_outbox
from toollend.notices.reminders import due_reminders
from toollend.reports.activity import activity_report
from toollend.reports.loans_csv import export_loans
from toollend.reports.overdue import overdue_report


def register(subparsers) -> None:
    report = subparsers.add_parser("report", help="summaries and exports")
    actions = report.add_subparsers(dest="action", required=True)
    overdue = actions.add_parser("overdue", help="what is late")
    overdue.set_defaults(handler=show_overdue)
    activity = actions.add_parser("activity", help="monthly figures")
    activity.add_argument("month", help="YYYY-MM")
    activity.set_defaults(handler=show_activity)
    loans = actions.add_parser("loans-csv", help="loan history as CSV")
    loans.set_defaults(handler=show_loans_csv)
    remind = subparsers.add_parser("remind", help="write reminder messages")
    remind.add_argument("--outbox", default="outbox")
    remind.set_defaults(handler=remind_members)


def show_overdue(context: Context, options) -> str:
    return overdue_report(context.library, context.today)


def show_activity(context: Context, options) -> str:
    return activity_report(context.library, options.month)


def show_loans_csv(context: Context, options) -> str:
    return export_loans(context.library).rstrip("\n")


def remind_members(context: Context, options) -> str:
    reminders = due_reminders(context.library, context.today, context.settings)
    written = write_outbox(reminders, Path(options.outbox), context.today)
    return f"wrote {len(written)} reminders"
