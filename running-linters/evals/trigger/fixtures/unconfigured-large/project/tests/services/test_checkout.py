from datetime import date

import pytest

from dates import TUESDAY
from toollend.errors import BorrowingBlocked, NotAvailable, NotFound
from toollend.services.checkout import lend
from toollend.services.reservations import reserve


def test_lend_sets_due_date_by_category(library, settings):
    drill = lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    saw = lend(library, "ITM-0002", "MEM-0001", TUESDAY, settings)
    assert drill.due_on == date(2026, 3, 10)
    assert saw.due_on == date(2026, 3, 17)


def test_cannot_lend_a_tool_twice(library, settings):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    with pytest.raises(NotAvailable):
        lend(library, "ITM-0001", "MEM-0002", TUESDAY, settings)


def test_unknown_item(library, settings):
    with pytest.raises(NotFound):
        lend(library, "ITM-0099", "MEM-0001", TUESDAY, settings)


def test_reservation_blocks_others(library, settings):
    reserve(library, "ITM-0001", "MEM-0002", date(2026, 3, 6), TUESDAY, settings)
    with pytest.raises(NotAvailable):
        lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    assert lend(library, "ITM-0001", "MEM-0002", TUESDAY, settings)


def test_loan_limit(library, settings):
    for item in ("ITM-0001", "ITM-0002"):
        lend(library, item, "MEM-0001", TUESDAY, settings)
    tight = type(settings)(loan_limit=2)
    with pytest.raises(BorrowingBlocked):
        lend(library, "ITM-0003", "MEM-0001", TUESDAY, tight)
