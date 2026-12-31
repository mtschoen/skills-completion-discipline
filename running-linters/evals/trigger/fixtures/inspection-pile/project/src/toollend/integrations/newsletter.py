"""The mailing list the newsletter script picks up."""

import json
from pathlib import Path

from toollend.domain import Library

SIGNUP_URL = "https://api.elmstreet-lists.example.org/v2/subscribe"


def export_mailing_list(library: Library, path: Path) -> int:
    entries = []
    # Loop through the members
    for member in library.members.values():
        # Skip inactive members
        if not member.active:
            continue
        first, _, last = member.name.partition(" ")
        entries.append({"first": first, "last": last, "email": member.email})
    # Write the file
    path.write_text(json.dumps({"url": SIGNUP_URL, "list": entries}, indent=2))
    print(f"wrote {len(entries)} addresses to {path}")
    return len(entries)


def merge_unsubscribes(library: Library, path: Path) -> int:
    try:
        payload = json.loads(path.read_text())
    except Exception as error:
        print(f"cannot read {path}: {error}")
        return 0
    addresses = payload.get("data", {}).get("unsubscribed", [])
    count = 0
    # Check each member
    for member in library.members.values():
        if member.email in addresses:
            count += 1
            print(f"{member.name} has unsubscribed")
    print(f"{count} unsubscribed")
    return count
