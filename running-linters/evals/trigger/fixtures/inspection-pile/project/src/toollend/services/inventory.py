from toollend.domain import Category, Item, Library
from toollend.errors import LendingError
from toollend.ids import next_id


def add_item(library: Library, name: str, category: str) -> Item:
    try:
        kind = Category(category)
    except ValueError:
        choices = ", ".join(value.value for value in Category)
        raise LendingError(f"category must be one of: {choices}") from None
    item = Item(next_id("ITM", library.items), name.strip(), kind)
    library.items[item.id] = item
    return item


def retire(library: Library, item_id: str) -> None:
    item = library.item(item_id)
    if library.open_loan_for_item(item_id):
        raise LendingError(f"{item.name} is still out")
    item.retired = True


def available_items(library: Library) -> list[Item]:
    out = {loan.item_id for loan in library.open_loans()}
    return [
        item
        for item in library.items.values()
        if not item.retired and item.id not in out
    ]
