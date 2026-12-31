"""Load and save the whole library in one file."""

import json
import os
from pathlib import Path

from toollend.domain import Library
from toollend.errors import DataFileError
from toollend.storage import codecs
from toollend.storage.migrations import CURRENT_VERSION, migrate

SECTIONS = {
    "members": (codecs.encode_member, codecs.decode_member),
    "items": (codecs.encode_item, codecs.decode_item),
    "loans": (codecs.encode_loan, codecs.decode_loan),
    "reservations": (codecs.encode_reservation, codecs.decode_reservation),
    "fees": (codecs.encode_fee, codecs.decode_fee),
}


def to_document(library: Library) -> dict:
    document: dict = {"schema_version": CURRENT_VERSION}
    for name, (encode, _) in SECTIONS.items():
        records = getattr(library, name)
        document[name] = [encode(records[key]) for key in sorted(records)]
    return document


def from_document(document: dict) -> Library:
    document = migrate(document)
    library = Library()
    for name, (_, decode) in SECTIONS.items():
        records = (decode(data) for data in document.get(name, []))
        setattr(library, name, {record.id: record for record in records})
    return library


def load(path: Path) -> Library:
    if not path.exists():
        return Library()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise DataFileError(f"{path} is damaged: {error}") from error
    return from_document(document)


def save(library: Library, path: Path) -> None:
    """Write beside the target first so a crash cannot truncate the data."""
    temporary = path.with_name(path.name + ".tmp")
    text = json.dumps(to_document(library), indent=2) + "\n"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)
