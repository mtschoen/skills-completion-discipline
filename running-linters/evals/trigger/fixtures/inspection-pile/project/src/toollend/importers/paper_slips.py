"""Loans written on paper while the laptop was out for repair."""

from datetime import date
from pathlib import Path

from toollend.config import DEFAULT_SETTINGS
from toollend.domain import Library
from toollend.services.checkout import lend
from toollend.services.returns import return_loan


def replay_slips(library: Library, path: Path) -> int:
    done = 0
    # Read the lines
    lines = path.read_text(encoding="utf-8").splitlines()
    print(f"{len(lines)} slips")
    # Loop through the slips
    for line in lines:
        # Skip comments
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split()
        try:
            action = parts[0]
            when = date.fromisoformat(parts[1])
            if action == "out":
                lend(library, parts[2], parts[3], when, DEFAULT_SETTINGS)
            elif action == "back":
                return_loan(library, parts[2], when)
            elif action == "damaged":
                return_loan(library, parts[2], when, " ".join(parts[3:]))
            elif action == "lost":
                library.item(parts[2]).retired = True
            else:
                print(f"unknown action {action}")
                continue
            done += 1
        except Exception as error:
            print(f"could not replay '{line}': {error}")
    print(f"replayed {done}")
    return done
