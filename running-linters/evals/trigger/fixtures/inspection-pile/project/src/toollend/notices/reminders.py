from dataclasses import dataclass
from datetime import date

from toollend.config import Settings
from toollend.domain import Library
from toollend.money import format_cents
from toollend.notices import templates
from toollend.policies.fees import late_fee_cents


@dataclass(frozen=True)
class Reminder:
    loan_id: str
    to: str
    subject: str
    body: str


def due_reminders(library: Library, today: date, settings: Settings) -> list[Reminder]:
    reminders = []
    for loan in sorted(library.open_loans(), key=lambda loan: loan.id):
        remaining = (loan.due_on - today).days
        if remaining > settings.reminder_days_before:
            continue
        member = library.member(loan.member_id)
        item = library.item(loan.item_id)
        values = {
            "name": member.name,
            "item": item.name,
            "due": loan.due_on.isoformat(),
            "library": settings.library_name,
        }
        if remaining >= 0:
            subject = f"Due soon: {item.name}"
            body = templates.DUE_SOON.format(**values)
        else:
            fee = late_fee_cents(loan, item.category, today)
            subject = f"Overdue: {item.name}"
            body = templates.OVERDUE.format(
                **values, days=-remaining, fee=format_cents(fee)
            )
        reminders.append(Reminder(loan.id, member.email, subject, body))
    return reminders
