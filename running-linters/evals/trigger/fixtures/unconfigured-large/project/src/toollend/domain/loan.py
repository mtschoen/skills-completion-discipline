from dataclasses import dataclass
from datetime import date


@dataclass
class Loan:
    id: str
    item_id: str
    member_id: str
    lent_on: date
    due_on: date
    returned_on: date | None = None

    @property
    def is_open(self) -> bool:
        return self.returned_on is None

    def days_late(self, today: date) -> int:
        end = self.returned_on or today
        return max((end - self.due_on).days, 0)
