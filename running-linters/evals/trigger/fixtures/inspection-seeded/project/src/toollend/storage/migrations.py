"""Bring older data files up to the current layout, one version at a time."""

from collections.abc import Callable

from toollend.errors import DataFileError

CURRENT_VERSION = 3


def _add_reservations(document: dict) -> dict:
    document.setdefault("reservations", [])
    return document


def _fees_to_cents(document: dict) -> dict:
    for fee in document.get("fees", []):
        if "amount" in fee:
            fee["cents"] = round(fee.pop("amount") * 100)
    return document


MIGRATIONS: dict[int, Callable[[dict], dict]] = {
    1: _add_reservations,
    2: _fees_to_cents,
}


def migrate(document: dict) -> dict:
    version = document.get("schema_version", 1)
    if version > CURRENT_VERSION:
        raise DataFileError("the data file was written by a newer toollend")
    while version < CURRENT_VERSION:
        document = MIGRATIONS[version](document)
        version += 1
    document["schema_version"] = CURRENT_VERSION
    return document
