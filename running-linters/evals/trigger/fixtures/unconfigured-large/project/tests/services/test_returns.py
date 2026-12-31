from datetime import date

import pytest

from dates import TUESDAY
from toollend.errors import BorrowingBlocked, NotAvailable
from toollend.services.billing import pay
from toollend.services.checkout import lend
from toollend.services.returns import return_loan


def test_on_time_return_charges_nothing(library, settings):
    loan = lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    assert return_loan(library, loan.id, date(2026, 3, 10)) is None
    assert not loan.is_open


def test_late_return_charges_and_blocks_until_paid(library, settings):
    loan = lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    fee = return_loan(library, loan.id, date(2026, 3, 24), "chuck is stiff")
    assert fee.cents == 1400
    assert library.item("ITM-0001").condition_note == "chuck is stiff"
    with pytest.raises(BorrowingBlocked):
        lend(library, "ITM-0002", "MEM-0001", date(2026, 3, 24), settings)
    pay(library, "MEM-0001", 1400, date(2026, 3, 24))
    assert lend(library, "ITM-0002", "MEM-0001", date(2026, 3, 24), settings)


def test_double_return(library, settings):
    loan = lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    return_loan(library, loan.id, TUESDAY)
    with pytest.raises(NotAvailable):
        return_loan(library, loan.id, TUESDAY)
