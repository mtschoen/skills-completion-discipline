"""Settings a library can change without touching the rules themselves."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    library_name: str = "Elm Street Tool Library"
    fee_block_cents: int = 1000
    loan_limit: int = 5
    reminder_days_before: int = 2
    closed_weekdays: tuple[int, ...] = (6, 0)


DEFAULT_SETTINGS = Settings()
