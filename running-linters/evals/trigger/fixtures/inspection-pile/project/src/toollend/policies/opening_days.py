from datetime import date, timedelta

from toollend.config import Settings


def next_open_day(day: date, settings: Settings) -> date:
    while day.weekday() in settings.closed_weekdays:
        day += timedelta(days=1)
    return day


def due_date(start: date, days: int, settings: Settings) -> date:
    return next_open_day(start + timedelta(days=days), settings)
