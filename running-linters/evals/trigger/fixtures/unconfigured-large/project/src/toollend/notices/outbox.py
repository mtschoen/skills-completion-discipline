"""Write reminders as files for a volunteer to send."""

from datetime import date
from pathlib import Path

from toollend.notices.reminders import Reminder


def write_outbox(reminders: list[Reminder], directory: Path, today: date) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for reminder in reminders:
        path = directory / f"{today.isoformat()}-{reminder.loan_id}.txt"
        path.write_text(
            f"To: {reminder.to}\nSubject: {reminder.subject}\n\n{reminder.body}",
            encoding="utf-8",
        )
        written.append(path)
    return written
