from datetime import date

from dates import TUESDAY
from toollend.reports.activity import activity_report
from toollend.reports.inventory_csv import export_inventory
from toollend.reports.loans_csv import export_loans
from toollend.reports.overdue import overdue_report
from toollend.reports.tables import render
from toollend.services.checkout import lend
from toollend.services.returns import return_loan


def test_empty_table():
    assert render(["A"], []) == "(nothing to show)"


def test_overdue_report(library, settings):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    report = overdue_report(library, date(2026, 3, 12))
    assert "Cordless drill" in report
    assert "2.00" in report


def test_loans_csv(library, settings):
    loan = lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    return_loan(library, loan.id, date(2026, 3, 7))
    lend(library, "ITM-0002", "MEM-0002", TUESDAY, settings)
    assert export_loans(library).splitlines() == [
        "loan_id,item,member,lent_on,due_on,returned_on",
        "LN-0001,Cordless drill,Priya Raman,2026-03-03,2026-03-10,2026-03-07",
        "LN-0002,Hand saw,Sam Okafor,2026-03-03,2026-03-17,",
    ]


def test_inventory_csv(library, settings):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    lines = export_inventory(library).splitlines()
    assert lines[1] == "ITM-0001,Cordless drill,power,out,"
    assert lines[2] == "ITM-0002,Hand saw,hand,in,"


def test_activity_report(library, settings):
    loan = lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    return_loan(library, loan.id, date(2026, 3, 12))
    assert activity_report(library, "2026-03") == (
        "Activity for 2026-03\n"
        "  Loans:         1\n"
        "  Returns:       1\n"
        "  New members:   0\n"
        "  Fees charged:  2.00\n"
        "  Fees paid:     0.00"
    )
