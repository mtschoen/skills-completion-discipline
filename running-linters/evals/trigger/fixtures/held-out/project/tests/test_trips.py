from datetime import date

from mileage.trips import Trip, parse_trips, total_distance

LOG = [
    "# march",
    "2026-03-02,office,18.5",
    "",
    "2026-03-09,client,40",
    "2026-04-01,office,18.5",
]


def test_parse_trips():
    trips = parse_trips(LOG)
    assert len(trips) == 3
    assert trips[0] == Trip(date(2026, 3, 2), "office", 18.5)


def test_total_distance():
    trips = parse_trips(LOG)
    assert total_distance(trips) == 77.0
    assert total_distance(trips, "office") == 37.0
    assert total_distance(trips, "holiday") == 0
