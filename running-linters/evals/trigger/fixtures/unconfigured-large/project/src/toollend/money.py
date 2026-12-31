"""Money is kept in whole cents."""


def parse_cents(text: str) -> int:
    cleaned = text.strip().lstrip("$")
    whole, _, fraction = cleaned.partition(".")
    if not whole.isdigit() or (fraction and not fraction.isdigit()):
        raise ValueError(f"not an amount: {text!r}")
    if len(fraction) > 2:
        raise ValueError(f"too many decimal places: {text!r}")
    return int(whole) * 100 + int(fraction.ljust(2, "0") or 0)


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}{whole}.{fraction:02d}"
