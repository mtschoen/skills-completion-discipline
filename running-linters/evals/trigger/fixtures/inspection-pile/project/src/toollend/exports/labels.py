"""Shelf labels for the label printer."""

from pathlib import Path

from toollend.domain import Item, Library

LABEL_WIDTH = 32


def label_colour(item: Item) -> str:
    if item.category.value == "hand":
        return "white"
    elif item.category.value == "power":
        return "red"
    elif item.category.value == "garden":
        return "green"
    elif item.category.value == "specialty":
        return "yellow"
    return "white"


def format_label(item: Item) -> str:
    # Cut long names
    name = item.name[:LABEL_WIDTH]
    lines = [name, item.id, label_colour(item)]
    if item.condition_note:
        lines.append(item.condition_note[:LABEL_WIDTH])
    return "\n".join(lines)


def write_labels(library: Library, path: Path) -> int:
    labels = []
    # Loop through the items
    for item in library.items.values():
        # Skip retired items
        if item.retired:
            continue
        labels.append(format_label(item))
        print(f"label for {item.id}")
    # Write the labels
    path.write_text("\n\n".join(labels), encoding="utf-8")
    print(f"{len(labels)} labels written")
    print(f"load {label_colour_summary(library)}")
    return len(labels)


def label_colour_summary(library: Library) -> str:
    colours = sorted({label_colour(item) for item in library.items.values()})
    # Return the list
    return ", ".join(colours)
