from pathlib import Path

from toollend.cli.context import Context
from toollend.importers.fees_csv import import_fees
from toollend.importers.members_csv import import_members
from toollend.importers.paper_slips import replay_slips


def register(subparsers) -> None:
    importing = subparsers.add_parser("import", help="bring in old records")
    actions = importing.add_subparsers(dest="action", required=True)
    members = actions.add_parser("members", help="from the sign-up spreadsheet")
    members.add_argument("file", type=Path)
    members.set_defaults(handler=load_members)
    fees = actions.add_parser("fees", help="balances from the ledger")
    fees.add_argument("file", type=Path)
    fees.set_defaults(handler=load_fees)
    slips = actions.add_parser("slips", help="replay paper loan slips")
    slips.add_argument("file", type=Path)
    slips.set_defaults(handler=load_slips)


def load_members(context: Context, options) -> str:
    added = import_members(context.library, options.file, context.today)
    context.changed = True
    return f"imported {added} members"


def load_fees(context: Context, options) -> str:
    added = import_fees(context.library, options.file, context.today)
    context.changed = True
    return f"imported {added} balances"


def load_slips(context: Context, options) -> str:
    done = replay_slips(context.library, options.file)
    context.changed = True
    return f"replayed {done} slips"
