"""Invoice every customer's orders for a month."""

from datetime import date

from billing.invoice import Invoice, Line, build_invoice


def monthly_invoices(orders: dict[str, list[Line]], issued_on: date) -> list[Invoice]:
    """Build one invoice per customer that ordered something."""
    return [
        build_invoice(customer, lines, issued_on)
        for customer, lines in sorted(orders.items())
        if lines
    ]
