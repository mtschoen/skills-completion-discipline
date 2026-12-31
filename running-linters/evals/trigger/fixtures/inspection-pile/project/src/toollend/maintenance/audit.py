"""Look for records that contradict each other."""

from toollend.domain import Library


def audit(library: Library) -> list[str]:
    problems = []
    # Check the loans
    for loan in library.loans.values():
        if loan.item_id not in library.items:
            problems.append(f"{loan.id}: unknown item")
            print(problems[-1])
        if loan.member_id not in library.members:
            problems.append(f"{loan.id}: unknown member")
            print(problems[-1])
        if loan.due_on < loan.lent_on:
            problems.append(f"{loan.id}: due before lent")
            print(problems[-1])
    # Check the fees
    for fee in library.fees.values():
        if fee.member_id not in library.members:
            problems.append(f"{fee.id}: unknown member")
            print(problems[-1])
        if fee.cents <= 0:
            problems.append(f"{fee.id}: nothing to pay")
            print(problems[-1])
    # Check the reservations
    for reservation in library.reservations.values():
        if reservation.item_id not in library.items:
            problems.append(f"{reservation.id}: unknown item")
            print(problems[-1])
        if reservation.end_on < reservation.start_on:
            problems.append(f"{reservation.id}: ends before it starts")
            print(problems[-1])
    print(f"{len(problems)} problems")
    return problems
