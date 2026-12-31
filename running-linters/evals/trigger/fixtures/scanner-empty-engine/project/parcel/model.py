"""The parcel being priced."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Parcel:
    """Dimensions, destination and handling flags."""

    weight_kg: float
    length_cm: int = 30
    width_cm: int = 20
    height_cm: int = 10
    country: str = "DE"
    postcode: str = ""
    declared_value_cents: int = 0
    fragile: bool = False
    perishable: bool = False
    hazardous: bool = False
    signature_required: bool = False
    saturday_delivery: bool = False
    residential: bool = False
    oversize_handling: bool = False
    remote_area: bool = False
