"""Price a parcel."""

from parcel.model import Parcel
from parcel.surcharges import surcharge_cents

BASE_CENTS = 590


def quote_cents(parcel: Parcel) -> int:
    """Return the price of sending the parcel."""
    return BASE_CENTS + surcharge_cents(parcel)
