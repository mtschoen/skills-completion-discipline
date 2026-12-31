import pytest

from dates import TUESDAY
from toollend.errors import LendingError
from toollend.services.checkout import lend
from toollend.services.inventory import available_items, retire
from toollend.services.membership import join, leave


def test_email_is_unique(library):
    with pytest.raises(LendingError):
        join(library, "Other Priya", "PRIYA@example.org", TUESDAY)


def test_cannot_leave_with_tools_out(library, settings):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    with pytest.raises(LendingError):
        leave(library, "MEM-0001")


def test_available_items_excludes_lent_and_retired(library, settings):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    retire(library, "ITM-0002")
    assert [item.id for item in available_items(library)] == ["ITM-0003"]
