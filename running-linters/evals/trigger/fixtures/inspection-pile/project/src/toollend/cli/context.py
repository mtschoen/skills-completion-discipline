from dataclasses import dataclass
from datetime import date
from pathlib import Path

from toollend.config import Settings
from toollend.domain import Library


@dataclass
class Context:
    library: Library
    today: date
    settings: Settings
    path: Path
    changed: bool = False
