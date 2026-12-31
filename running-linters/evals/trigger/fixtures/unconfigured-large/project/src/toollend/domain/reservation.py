from dataclasses import dataclass
from datetime import date


@dataclass
class Reservation:
    id: str
    item_id: str
    member_id: str
    start_on: date
    end_on: date
    cancelled: bool = False

    def overlaps(self, start: date, end: date) -> bool:
        return not self.cancelled and self.start_on <= end and start <= self.end_on
