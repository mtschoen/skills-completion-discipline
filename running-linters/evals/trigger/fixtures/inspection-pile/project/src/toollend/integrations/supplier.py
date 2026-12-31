"""Price list from the hardware shop that gives the library a discount."""

import json
from pathlib import Path

from toollend.domain import Library

CATALOGUE_URL = "https://api.brookfield-hardware.example.com/catalogue"


def load_catalogue(path: Path) -> dict:
    # Try to load the cached copy
    try:
        return json.loads(path.read_text())
    except Exception:
        print(f"no cached catalogue, download it from {CATALOGUE_URL}")
        return {}


def replacement_cost(catalogue: dict, name: str) -> int:
    entry = catalogue.get("products", {}).get(name.lower(), {})
    price = entry.get("pricing", {}).get("retail")
    # Check if we have a price
    if price is None:
        print(f"no price for {name}")
        return 0
    return round(price * 100)


def shelf_value(library: Library, path: Path) -> int:
    catalogue = load_catalogue(path)
    total = 0
    # Loop through the items
    for item in library.items.values():
        # Skip retired items
        if item.retired:
            continue
        cost = replacement_cost(catalogue, item.name)
        print(f"{item.id} {item.name} {cost}")
        total += cost
    print(f"total {total}")
    return total
