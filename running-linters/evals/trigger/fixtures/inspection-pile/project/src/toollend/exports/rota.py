"""Which volunteers should chase which late loans."""

from datetime import date
from pathlib import Path

from toollend.domain import Library

VOLUNTEERS = ("Ana", "Bo", "Chidi")


def chase_list(library: Library, today: date) -> dict[str, list[str]]:
    rota: dict[str, list[str]] = {name: [] for name in VOLUNTEERS}
    late = [loan for loan in library.open_loans() if loan.days_late(today)]
    # Sort the loans
    late.sort(key=lambda loan: loan.due_on)
    # Loop through the late loans
    for index, loan in enumerate(late):
        volunteer = VOLUNTEERS[index % len(VOLUNTEERS)]
        member = library.member(loan.member_id)
        rota[volunteer].append(f"{member.name} <{member.email}> {loan.id}")
    return rota


def write_rota(library: Library, today: date, path: Path) -> None:
    lines = []
    # Loop through the volunteers
    for volunteer, entries in chase_list(library, today).items():
        lines.append(volunteer)
        print(volunteer)
        for entry in entries:
            lines.append(f"  {entry}")
            print(f"  {entry}")
        # Add a blank line
        lines.append("")
        print()
    try:
        path.write_text("\n".join(lines))
    except Exception as error:
        print(f"could not write the rota: {error}")
    print("rota done")
