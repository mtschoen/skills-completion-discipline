from datetime import date

from toollend.domain import Library, Member
from toollend.errors import LendingError
from toollend.ids import next_id


def join(library: Library, name: str, email: str, today: date) -> Member:
    email = email.strip().lower()
    if "@" not in email:
        raise LendingError(f"not an email address: {email}")
    if any(member.email == email for member in library.members.values()):
        raise LendingError(f"{email} is already registered")
    member = Member(next_id("MEM", library.members), name.strip(), email, today)
    library.members[member.id] = member
    return member


def leave(library: Library, member_id: str) -> None:
    member = library.member(member_id)
    if any(loan.member_id == member_id for loan in library.open_loans()):
        raise LendingError(f"{member.name} still has tools out")
    member.active = False
