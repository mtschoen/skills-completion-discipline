"""Turn records into plain JSON objects and back."""

from datetime import date

from toollend.domain import Category, Fee, Item, Loan, Member, Reservation


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _parse(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def encode_member(member: Member) -> dict:
    return {
        "id": member.id,
        "name": member.name,
        "email": member.email,
        "joined": _day(member.joined),
        "active": member.active,
    }


def decode_member(data: dict) -> Member:
    return Member(
        data["id"],
        data["name"],
        data["email"],
        _parse(data["joined"]),
        data.get("active", True),
    )


def encode_item(item: Item) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "category": item.category.value,
        "retired": item.retired,
        "condition_note": item.condition_note,
    }


def decode_item(data: dict) -> Item:
    return Item(
        data["id"],
        data["name"],
        Category(data["category"]),
        data.get("retired", False),
        data.get("condition_note", ""),
    )


def encode_loan(loan: Loan) -> dict:
    return {
        "id": loan.id,
        "item_id": loan.item_id,
        "member_id": loan.member_id,
        "lent_on": _day(loan.lent_on),
        "due_on": _day(loan.due_on),
        "returned_on": _day(loan.returned_on),
    }


def decode_loan(data: dict) -> Loan:
    return Loan(
        data["id"],
        data["item_id"],
        data["member_id"],
        _parse(data["lent_on"]),
        _parse(data["due_on"]),
        _parse(data.get("returned_on")),
    )


def encode_reservation(reservation: Reservation) -> dict:
    return {
        "id": reservation.id,
        "item_id": reservation.item_id,
        "member_id": reservation.member_id,
        "start_on": _day(reservation.start_on),
        "end_on": _day(reservation.end_on),
        "cancelled": reservation.cancelled,
    }


def decode_reservation(data: dict) -> Reservation:
    return Reservation(
        data["id"],
        data["item_id"],
        data["member_id"],
        _parse(data["start_on"]),
        _parse(data["end_on"]),
        data.get("cancelled", False),
    )


def encode_fee(fee: Fee) -> dict:
    return {
        "id": fee.id,
        "member_id": fee.member_id,
        "cents": fee.cents,
        "reason": fee.reason,
        "charged_on": _day(fee.charged_on),
        "loan_id": fee.loan_id,
        "paid_on": _day(fee.paid_on),
    }


def decode_fee(data: dict) -> Fee:
    return Fee(
        data["id"],
        data["member_id"],
        data["cents"],
        data["reason"],
        _parse(data["charged_on"]),
        data.get("loan_id"),
        _parse(data.get("paid_on")),
    )
