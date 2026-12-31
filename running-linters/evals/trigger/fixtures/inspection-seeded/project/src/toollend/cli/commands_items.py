from toollend.cli.context import Context
from toollend.reports.inventory_csv import export_inventory
from toollend.reports.tables import render
from toollend.services import inventory


def register(subparsers) -> None:
    items = subparsers.add_parser("items", help="manage the tools")
    actions = items.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="add a tool")
    add.add_argument("name")
    add.add_argument("--category", required=True)
    add.set_defaults(handler=add_item)
    retire = actions.add_parser("retire", help="take a tool out of service")
    retire.add_argument("item_id")
    retire.set_defaults(handler=retire_item)
    listing = actions.add_parser("available", help="what is on the shelf")
    listing.set_defaults(handler=available)
    export = actions.add_parser("export", help="inventory as CSV")
    export.set_defaults(handler=export_items)


def add_item(context: Context, options) -> str:
    item = inventory.add_item(context.library, options.name, options.category)
    context.changed = True
    return f"added {item.id} {item.name}"


def retire_item(context: Context, options) -> str:
    inventory.retire(context.library, options.item_id)
    context.changed = True
    return f"retired {options.item_id}"


def available(context: Context, options) -> str:
    rows = [
        [item.id, item.name, item.category.value]
        for item in inventory.available_items(context.library)
    ]
    return render(["Item", "Name", "Category"], rows)


def export_items(context: Context, options) -> str:
    return export_inventory(context.library).rstrip("\n")
