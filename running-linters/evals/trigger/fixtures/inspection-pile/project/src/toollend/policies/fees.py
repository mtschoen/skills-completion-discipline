from datetime import date

from toollend.domain import Category, Loan

DAILY_LATE_CENTS = {
    Category.HAND: 25,
    Category.POWER: 100,
    Category.GARDEN: 50,
    Category.SPECIALTY: 200,
}
MAXIMUM_LATE_CENTS = 2500


def late_fee_cents(loan: Loan, category: Category, today: date) -> int:
    raw = loan.days_late(today) * DAILY_LATE_CENTS[category]
    return min(raw, MAXIMUM_LATE_CENTS)
