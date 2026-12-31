from datetime import date

from dates import TUESDAY
from toollend.notices.outbox import write_outbox
from toollend.notices.reminders import due_reminders
from toollend.services.checkout import lend


def test_reminders_for_due_soon_and_overdue(library, settings, tmp_path):
    lend(library, "ITM-0001", "MEM-0001", TUESDAY, settings)
    lend(library, "ITM-0002", "MEM-0002", TUESDAY, settings)
    assert due_reminders(library, date(2026, 3, 5), settings) == []
    soon = due_reminders(library, date(2026, 3, 8), settings)
    assert [r.subject for r in soon] == ["Due soon: Cordless drill"]
    late = due_reminders(library, date(2026, 3, 12), settings)
    assert late[0].subject == "Overdue: Cordless drill"
    assert "2 days ago" in late[0].body
    written = write_outbox(late, tmp_path / "out", date(2026, 3, 12))
    assert written[0].read_text(encoding="utf-8").startswith("To: priya@")
