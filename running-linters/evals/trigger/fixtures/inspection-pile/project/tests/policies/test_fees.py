from datetime import date

import pytest

from toollend.domain import Category, Loan
from toollend.policies.fees import late_fee_cents


def loan() -> Loan:
    return Loan("LN-0001", "ITM-0001", "MEM-0001", date(2026, 3, 3), date(2026, 3, 10))


@pytest.mark.parametrize(
    ("today", "category", "cents"),
    [
        (date(2026, 3, 10), Category.POWER, 0),
        (date(2026, 3, 13), Category.POWER, 300),
        (date(2026, 3, 13), Category.HAND, 75),
        (date(2026, 6, 1), Category.SPECIALTY, 2500),
    ],
)
def test_late_fee(today, category, cents):
    assert late_fee_cents(loan(), category, today) == cents
