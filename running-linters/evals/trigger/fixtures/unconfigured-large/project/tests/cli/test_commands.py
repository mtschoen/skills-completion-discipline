from pathlib import Path

SNAPSHOTS = Path(__file__).resolve().parent.parent / "snapshots"


def snapshot(name: str) -> str:
    return (SNAPSHOTS / name).read_text(encoding="utf-8")


def test_lend_and_list(stocked):
    stocked("lend", "ITM-0001", "MEM-0001")
    stocked("lend", "ITM-0002", "MEM-0002")
    assert stocked("loans", today="2026-03-12") == snapshot("loans.txt")


def test_return_late(stocked):
    stocked("lend", "ITM-0001", "MEM-0001")
    output = stocked("return", "LN-0001", today="2026-03-12")
    assert output == "returned LN-0001, late fee 2.00\n"
    assert "total 2.00" in stocked("members", "owes", "MEM-0001")


def test_refusal_is_reported(stocked):
    stocked("lend", "ITM-0001", "MEM-0001")
    error = stocked("lend", "ITM-0001", "MEM-0002", expect=1)
    assert error == "toollend: Cordless drill is already out\n"


def test_reserve(stocked):
    output = stocked("reserve", "ITM-0001", "MEM-0001", "2026-03-10")
    assert output == "RSV-0001 held from 2026-03-10 to 2026-03-17\n"


def test_help(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    from toollend.cli.main import build_parser

    assert build_parser().format_help() == snapshot("help.txt")
