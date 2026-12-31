from datetime import date

from toollend.policies.opening_days import due_date


def test_due_date_skips_closed_days(settings):
    # 2026-03-01 is a Sunday; Sunday and Monday are closed.
    assert due_date(date(2026, 2, 22), 7, settings) == date(2026, 3, 3)


def test_due_date_on_an_open_day_is_unchanged(settings):
    assert due_date(date(2026, 3, 3), 7, settings) == date(2026, 3, 10)
