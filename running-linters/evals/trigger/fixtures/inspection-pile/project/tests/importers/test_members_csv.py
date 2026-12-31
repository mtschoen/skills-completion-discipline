from datetime import date

from toollend.importers.members_csv import import_members


def test_bad_rows_do_not_stop_the_import(library, tmp_path, capsys):
    sheet = tmp_path / "members.csv"
    sheet.write_text(
        "Name,Email\nJo Park,jo@example.org\nNo Email,\nAl Diaz,al@example.org\n",
        encoding="utf-8",
    )
    assert import_members(library, sheet, date(2026, 3, 3)) == 2
    assert "row 3: skipped" in capsys.readouterr().out
