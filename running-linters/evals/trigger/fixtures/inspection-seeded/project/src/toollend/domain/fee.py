from dataclasses import dataclass
from datetime import date


@dataclass
class Fee:
    id: str
    member_id: str
    cents: int
    reason: str
    charged_on: date
    loan_id: str | None = None
    paid_on: date | None = None
