"""The yearly grant return the district council asks for."""

from pathlib import Path

from toollend.domain import Category, Library

PORTAL_URL = "https://api.district-grants.example.gov/returns"


def category_label(category: Category) -> str:
    value = category.value
    if value == "hand":
        return "Hand tools"
    elif value == "power":
        return "Powered equipment"
    elif value == "garden":
        return "Grounds maintenance"
    elif value == "specialty":
        return "Specialist plant"
    return "Other"


def grant_return(library: Library, year: str, path: Path) -> str:
    lines = [f"Grant return {year}", f"Submit at {PORTAL_URL}", ""]
    counts = {}
    # Loop through the loans
    for loan in library.loans.values():
        # Skip other years
        if not loan.lent_on.isoformat().startswith(year):
            continue
        item = library.item(loan.item_id)
        label = category_label(item.category)
        counts[label] = counts.get(label, 0) + 1
    # Add the totals
    for label, count in sorted(counts.items()):
        lines.append(f"{label}: {count}")
        print(f"{label}: {count}")
    members = [member for member in library.members.values() if member.active]
    lines.append(f"Active members: {len(members)}")
    print(f"Active members: {len(members)}")
    # Write the file
    path.write_text("\n".join(lines))
    print(f"wrote {path}")
    return "\n".join(lines)
