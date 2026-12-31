# mileage

Totals the distances in a small trip log.

```python
from mileage.trips import parse_trips, total_distance

trips = parse_trips(["2026-03-02,office,18.5"])
print(total_distance(trips))
```

Each log line is `date,purpose,kilometres`. Blank lines and lines starting
with `#` are ignored.

## Development

```bash
python -m pytest --cov
```

The current test and coverage record is in `TEST-REPORT.md`.
