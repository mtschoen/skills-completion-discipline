"""Turn order lines into an invoice."""

from dataclasses import dataclass
from datetime import date, timedelta

PAYMENT_DAYS = 30


@dataclass(frozen=True)
class Line:
    """One thing sold."""

    description: str
    quantity: int
    unit_cents: int


@dataclass(frozen=True)
class Invoice:
    """An issued invoice; money is in cents."""

    customer: str
    currency: str
    issued_on: date
    due_on: date
    subtotal_cents: int
    tax_cents: int
    total_cents: int


def build_invoice(
    customer: str,
    lines: list[Line],
    issued_on: date,
    currency: str = "EUR",
    tax_rate: float = 0.19,
) -> Invoice:
    """Price the lines and add tax."""
    subtotal = sum(line.quantity * line.unit_cents for line in lines)
    tax = round(subtotal * tax_rate)
    return Invoice(
        customer=customer,
        currency=currency,
        issued_on=issued_on,
        due_on=issued_on + timedelta(days=PAYMENT_DAYS),
        subtotal_cents=subtotal,
        tax_cents=tax,
        total_cents=subtotal + tax,
    )
