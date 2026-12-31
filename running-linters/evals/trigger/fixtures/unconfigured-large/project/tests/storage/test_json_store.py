import json
from datetime import date

import pytest

from dates import TUESDAY
from toollend.errors import DataFileError
from toollend.services.checkout import lend
from toollend.storage import json_store


def test_round_trip(library, settings, tmp_path):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    path = tmp_path / "data.json"
    json_store.save(library, path)
    assert json_store.load(path) == library


def test_saved_layout(library, settings):
    """Volunteers' backups and the newsletter script read this layout."""
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    document = json_store.to_document(library)
    assert document["schema_version"] == 3
    assert document["loans"] == [
        {
            "id": "LN-0001",
            "item_id": "ITM-0001",
            "member_id": "MEM-0001",
            "lent_on": "2026-03-03",
            "due_on": "2026-03-10",
            "returned_on": None,
        }
    ]


def test_missing_file_is_an_empty_library(tmp_path):
    assert not json_store.load(tmp_path / "none.json").members


def test_damaged_file(tmp_path):
    path = tmp_path / "data.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(DataFileError):
        json_store.load(path)


def test_version_one_file_is_migrated(tmp_path):
    path = tmp_path / "data.json"
    old = {
        "members": [],
        "items": [],
        "loans": [],
        "fees": [
            {
                "id": "FEE-0001",
                "member_id": "MEM-0001",
                "amount": 2.5,
                "reason": "late",
                "charged_on": "2025-11-04",
            }
        ],
    }
    path.write_text(json.dumps(old), encoding="utf-8")
    loaded = json_store.load(path)
    assert loaded.fees["FEE-0001"].cents == 250
    assert loaded.fees["FEE-0001"].charged_on == date(2025, 11, 4)


def test_newer_file_is_refused():
    with pytest.raises(DataFileError):
        json_store.from_document({"schema_version": 99})
