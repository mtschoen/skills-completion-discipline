"""Carrier surcharges, in cents, from the current tariff sheet."""

from parcel.model import Parcel


def surcharge_cents(parcel: Parcel) -> int:
    """Add up every surcharge that applies to the parcel."""
    total = 0
    if parcel.weight_kg > 2:
        total += 90
    if parcel.weight_kg > 10:
        total += 250
    if parcel.weight_kg > 20:
        total += 600
    if parcel.weight_kg > 30:
        total += 1500
    if parcel.length_cm > 60:
        total += 120
    if parcel.length_cm > 100:
        total += 400
    if parcel.length_cm > 150:
        total += 900
    if parcel.width_cm > 60:
        total += 150
    if parcel.height_cm > 60:
        total += 150
    if parcel.length_cm + parcel.width_cm + parcel.height_cm > 200:
        total += 350
    if parcel.country in ("CH", "NO"):
        total += 450
    if parcel.country == "IS":
        total += 800
    if parcel.country == "GB":
        total += 380
    if parcel.postcode.startswith("BT"):
        total += 220
    if parcel.postcode.startswith("HS"):
        total += 520
    if parcel.postcode.startswith("IV"):
        total += 310
    if parcel.postcode.startswith("KW"):
        total += 330
    if parcel.postcode.startswith("ZE"):
        total += 560
    if parcel.postcode.startswith("JE"):
        total += 270
    if parcel.postcode.startswith("GY"):
        total += 270
    if parcel.postcode.startswith("IM"):
        total += 240
    if parcel.fragile:
        total += 175
    if parcel.perishable:
        total += 300
    if parcel.hazardous:
        total += 1200
    if parcel.signature_required:
        total += 130
    if parcel.saturday_delivery:
        total += 480
    if parcel.declared_value_cents > 10_000:
        total += 95
    if parcel.declared_value_cents > 50_000:
        total += 340
    if parcel.declared_value_cents > 200_000:
        total += 990
    if parcel.residential:
        total += 85
    if parcel.oversize_handling:
        total += 700
    if parcel.remote_area:
        total += 640
    return total
