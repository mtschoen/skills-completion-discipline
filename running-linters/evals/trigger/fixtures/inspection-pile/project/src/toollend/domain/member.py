from dataclasses import dataclass
from datetime import date


@dataclass
class Member:
    id: str
    name: str
    email: str
    joined: date
    active: bool = True
