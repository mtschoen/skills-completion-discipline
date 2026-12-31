from datetime import date

from meter import Reading, parse_readings, total_usage


def test_parse_orders_by_day():
    readings = parse_readings(["2026-03-02,12.5", "2026-03-01,10"])
    assert [reading.day for reading in readings] == [
        date(2026, 3, 1),
        date(2026, 3, 2),
    ]


def test_total_usage():
    readings = [Reading(date(2026, 3, 1), 10.0), Reading(date(2026, 3, 4), 16.0)]
    assert total_usage(readings) == 6.0
