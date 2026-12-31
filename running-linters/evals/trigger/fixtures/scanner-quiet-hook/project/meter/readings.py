"""Cumulative meter readings, one per day."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Reading:
    """The meter's counter on one day."""

    day: date
    value: float


def parse_readings(lines: list[str]) -> list[Reading]:
    """Parse `YYYY-MM-DD,value` lines, oldest first."""
    readings = []
    for line in lines:
        day, value = line.strip().split(",")
        readings.append(Reading(date.fromisoformat(day), float(value)))
    return sorted(readings, key=lambda reading: reading.day)


def latest(readings: list[Reading]) -> Reading:
    """Return the most recent reading."""
    return max(readings, key=lambda reading: reading.day)


def total_usage(readings: list[Reading]) -> float:
    """Return the amount used across all readings."""
    if len(readings) < 2:
        return 0.0
    ordered = sorted(readings, key=lambda reading: reading.day)
    return ordered[-1].value - ordered[0].value
