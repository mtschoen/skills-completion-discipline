from pathlib import Path

from toollend.cli.context import Context
from toollend.exports.accounts import export_payments
from toollend.exports.labels import write_labels
from toollend.exports.rota import write_rota
from toollend.integrations.council import grant_return
from toollend.integrations.kiosk import process_queue
from toollend.integrations.newsletter import export_mailing_list, merge_unsubscribes
from toollend.integrations.supplier import shelf_value
from toollend.maintenance.audit import audit
from toollend.maintenance.cleanup import (
    purge_cancelled_reservations,
    purge_paid_fees,
    tidy_names,
)
from toollend.maintenance.repair_dates import repair_file


def register(subparsers) -> None:
    tools = subparsers.add_parser("tools", help="exports and housekeeping")
    tools.add_argument(
        "job",
        choices=sorted(JOBS),
        help="which job to run",
    )
    tools.add_argument("--file", type=Path, default=Path("out.txt"))
    tools.add_argument("--period", default="", help="year or YYYY-MM")
    tools.set_defaults(handler=run_job)


JOBS = {
    "payments": lambda c, o: export_payments(c.library, o.period, o.file),
    "labels": lambda c, o: write_labels(c.library, o.file),
    "rota": lambda c, o: write_rota(c.library, c.today, o.file),
    "grant": lambda c, o: grant_return(c.library, o.period, o.file),
    "kiosk": lambda c, o: process_queue(c.library, o.file, c.today),
    "newsletter": lambda c, o: export_mailing_list(c.library, o.file),
    "unsubscribes": lambda c, o: merge_unsubscribes(c.library, o.file),
    "value": lambda c, o: shelf_value(c.library, o.file),
    "audit": lambda c, o: audit(c.library),
    "purge-reservations": lambda c, o: purge_cancelled_reservations(c.library),
    "purge-fees": lambda c, o: purge_paid_fees(c.library, c.today),
    "tidy": lambda c, o: tidy_names(c.library),
    "repair-dates": lambda c, o: repair_file(c.path),
}

CHANGES_DATA = {"kiosk", "purge-reservations", "purge-fees", "tidy"}


def run_job(context: Context, options) -> str:
    JOBS[options.job](context, options)
    context.changed = options.job in CHANGES_DATA
    return f"{options.job} finished"
