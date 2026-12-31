from datetime import date

import pytest

from dates import TUESDAY
from toollend.errors import NotAvailable
from toollend.services.checkout import lend
from toollend.services.reservations import cancel, reserve


def test_reserve_and_cancel(library, settings):
    held = reserve(
        library, "ITM-0001", "MEM-0001", date(2026, 3, 11), TUESDAY, settings
    )
    assert held.end_on == date(2026, 3, 18)
    with pytest.raises(NotAvailable):
        reserve(library, "ITM-0001", "MEM-0002", date(2026, 3, 12), TUESDAY, settings)
    cancel(library, held.id)
    assert reserve(
        library, "ITM-0001", "MEM-0002", date(2026, 3, 12), TUESDAY, settings
    )


def test_cannot_reserve_while_out(library, settings):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    with pytest.raises(NotAvailable):
        reserve(library, "ITM-0001", "MEM-0002", date(2026, 3, 7), TUESDAY, settings)
