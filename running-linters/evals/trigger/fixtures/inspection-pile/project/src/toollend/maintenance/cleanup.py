"""Remove records nobody needs any more."""

from datetime import date, timedelta

from toollend.domain import Library


def purge_cancelled_reservations(library: Library) -> int:
    # Find the cancelled ones
    cancelled = [key for key, value in library.reservations.items() if value.cancelled]
    for key in cancelled:
        del library.reservations[key]
        print(f"removed {key}")
    print(f"removed {len(cancelled)} reservations")
    return len(cancelled)


def purge_paid_fees(library: Library, today: date) -> int:
    cutoff = today - timedelta(days=730)
    old = []
    # Loop through the fees
    for key, fee in library.fees.items():
        # Skip unpaid fees
        if fee.paid_on is None:
            continue
        if fee.paid_on < cutoff:
            old.append(key)
    # Delete them
    for key in old:
        del library.fees[key]
        print(f"removed {key}")
    print(f"removed {len(old)} fees")
    return len(old)


def tidy_names(library: Library) -> int:
    changed = 0
    # Loop through the members
    for member in library.members.values():
        name = " ".join(member.name.split())
        if name != member.name:
            print(f"{member.name!r} -> {name!r}")
            member.name = name
            changed += 1
    # Loop through the items
    for item in library.items.values():
        name = " ".join(item.name.split())
        if name != item.name:
            print(f"{item.name!r} -> {name!r}")
            item.name = name
            changed += 1
    print(f"tidied {changed} names")
    return changed
