from datetime import date

from billing import Line, build_invoice


def test_totals():
    invoice = build_invoice("Ada", [Line("widget", 2, 500)], date(2026, 3, 1))
    assert (invoice.subtotal_cents, invoice.tax_cents, invoice.total_cents) == (
        1000,
        190,
        1190,
    )
    assert invoice.due_on == date(2026, 3, 31)
