"""Where today's date comes from."""

from datetime import date


def today(override: str | None = None) -> date:
    if override:
        return date.fromisoformat(override)
    return date.today()
