from dataclasses import dataclass

from toollend.domain.categories import Category


@dataclass
class Item:
    id: str
    name: str
    category: Category
    retired: bool = False
    condition_note: str = ""
