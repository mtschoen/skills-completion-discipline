import csv
import io

from toollend.domain import Library


def export_inventory(library: Library) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["item_id", "name", "category", "status", "condition"])
    for key in sorted(library.items):
        item = library.items[key]
        if item.retired:
            status = "retired"
        elif library.open_loan_for_item(item.id):
            status = "out"
        else:
            status = "in"
        writer.writerow(
            [item.id, item.name, item.category.value, status, item.condition_note]
        )
    return buffer.getvalue()
