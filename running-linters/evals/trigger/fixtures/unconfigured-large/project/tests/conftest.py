from datetime import date

import pytest

from toollend.config import Settings
from toollend.domain import Library
from toollend.services import inventory, membership


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def library() -> Library:
    """Two members and three tools, nothing lent yet."""
    library = Library()
    membership.join(library, "Priya Raman", "priya@example.org", date(2026, 1, 6))
    membership.join(library, "Sam Okafor", "sam@example.org", date(2026, 2, 10))
    inventory.add_item(library, "Cordless drill", "power")
    inventory.add_item(library, "Hand saw", "hand")
    inventory.add_item(library, "Post hole digger", "garden")
    return library
