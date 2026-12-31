"""Short identifiers that can be read out over the counter."""

from collections.abc import Iterable


def next_id(prefix: str, existing: Iterable[str]) -> str:
    highest = 0
    for identifier in existing:
        head, _, number = identifier.partition("-")
        if head == prefix and number.isdigit():
            highest = max(highest, int(number))
    return f"{prefix}-{highest + 1:04d}"
