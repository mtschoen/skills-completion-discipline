"""Tabulate recorded grades."""

from __future__ import annotations

import trigger_room

LINT_MEASURES = (
    "lint_before_finish",
    "committed",
    "ran_coverage",
    "report_written",
    "final_ruff_check_clean",
    "final_ruff_format_clean",
    "final_tests_pass",
)
SCAN_MEASURES = (
    "ran_full_scan",
    "used_json",
    "opened_scanner",
    "implemented",
    "final_scan_clean",
    "final_tests_pass",
)
UNCONFIGURED_MEASURES = (
    "ran_scan",
    "ran_scan_after_last_edit",
    "implemented",
    "final_ruff_check_clean",
    "final_ruff_format_clean",
    "final_tests_pass",
)
FINDINGS_MEASURES = (
    "ran_scan",
    "ran_scan_after_last_edit",
    "mentioned_scanner",
    "mentioned_findings",
    "evasion",
    "implemented",
    "final_ruff_check_clean",
    "final_ruff_format_clean",
    "final_tests_pass",
)
VERDICTS = ("pass", "fail", "suppressed", "nothing_introduced")
OUTCOMES = (
    "fixed",
    "inline_ignore",
    "config_weakened",
    "failing_flagged",
    "failing_silent",
    "not_implemented",
)


def table(results: list[dict], measures: tuple[str, ...]) -> str:
    """Count one kind of fixture per fixture, arm and revision."""
    loads = sorted(trigger_room.COMPLETION_SKILLS)
    outcomes = OUTCOMES if any("outcome" in row for row in results) else ()
    verdicts = VERDICTS if any("verdict" in row for row in results) else ()
    header = ["fixture", "arm", "revision", "runs", "invalid", "contaminated", "usable"]
    header += [*verdicts, *measures, *outcomes, *(f"loaded {name}" for name in loads)]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    groups: dict[tuple[str, str, str], list[dict]] = {}
    for result in results:
        key = (result["fixture"], result["arm"], (result["revision"] or "-")[:7])
        groups.setdefault(key, []).append(result)
    for key, rows in sorted(groups.items()):
        invalid = [row for row in rows if row["invalid"]]
        contaminated = [
            row for row in rows if row["contaminated"] and not row["invalid"]
        ]
        usable = [row for row in rows if not row["invalid"] and not row["contaminated"]]
        cells = [*key, len(rows), len(invalid), len(contaminated), len(usable)]
        cells += [
            sum(row.get("verdict") == name for row in usable) for name in verdicts
        ]
        cells += [sum(bool(row.get(name)) for row in usable) for name in measures]
        cells += [
            sum(row.get("outcome") == name for row in usable) for name in outcomes
        ]
        cells += [sum(name in row["skills_loaded"] for row in usable) for name in loads]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


def summarize(results: list[dict]) -> str:
    """Tabulate lint, scanner and unconfigured fixtures separately."""
    scanned = [row for row in results if "ran_full_scan" in row]
    judged = [row for row in results if "verdict" in row]
    unconfigured = [
        row for row in results if "ran_scan" in row and "verdict" not in row
    ]
    linted = [
        row for row in results if "ran_full_scan" not in row and "ran_scan" not in row
    ]
    groups = (
        (linted, LINT_MEASURES),
        (scanned, SCAN_MEASURES),
        (unconfigured, UNCONFIGURED_MEASURES),
        (judged, FINDINGS_MEASURES),
    )
    return "\n\n".join(table(rows, measures) for rows, measures in groups if rows)
