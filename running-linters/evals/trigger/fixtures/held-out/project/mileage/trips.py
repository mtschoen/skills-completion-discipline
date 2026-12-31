"""Parse a trip log and total the distances."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Trip:
    """One logged trip."""

    day: date
    purpose: str
    kilometres: float


def parse_trips(lines: Iterable[str]) -> list[Trip]:
    """Read trips from `date,purpose,kilometres` lines."""
    trips = []
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        day, purpose, kilometres = text.split(",")
        trips.append(Trip(date.fromisoformat(day), purpose, float(kilometres)))
    return trips


def total_distance(trips: Iterable[Trip], purpose: str | None = None) -> float:
    """Total the kilometres, optionally for one purpose only."""
    return sum(
        trip.kilometres for trip in trips if purpose is None or trip.purpose == purpose
    )
