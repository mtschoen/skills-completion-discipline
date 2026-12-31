from parcel import Parcel, quote_cents


def test_base_price():
    assert quote_cents(Parcel(weight_kg=1)) == 590


def test_surcharges_add_up():
    assert quote_cents(Parcel(weight_kg=3, fragile=True)) == 590 + 90 + 175
