"""The monthly figures the committee asks for."""

from toollend.domain import Library
from toollend.money import format_cents


def monthly_activity(library: Library, month: str) -> dict[str, int]:
    """Count what happened in a YYYY-MM month."""

    def inside(day) -> bool:
        return day is not None and day.isoformat().startswith(month)

    loans = library.loans.values()
    return {
        "loans": sum(inside(loan.lent_on) for loan in loans),
        "returns": sum(inside(loan.returned_on) for loan in loans),
        "new_members": sum(inside(m.joined) for m in library.members.values()),
        "fees_charged": sum(
            fee.cents for fee in library.fees.values() if inside(fee.charged_on)
        ),
        "fees_paid": sum(
            fee.cents for fee in library.fees.values() if inside(fee.paid_on)
        ),
    }


def activity_report(library: Library, month: str) -> str:
    figures = monthly_activity(library, month)
    return "\n".join(
        [
            f"Activity for {month}",
            f"  Loans:         {figures['loans']}",
            f"  Returns:       {figures['returns']}",
            f"  New members:   {figures['new_members']}",
            f"  Fees charged:  {format_cents(figures['fees_charged'])}",
            f"  Fees paid:     {format_cents(figures['fees_paid'])}",
        ]
    )
