"""Render a scan for people, for machines and for the edit hook."""

from __future__ import annotations

import json

from scan_engines import Report

VERSION = "0.16.0"


def label(score: int) -> str:
    """Name the score band."""
    if score >= 75:
        return "Healthy"
    return "Needs Work" if score >= 50 else "Critical"


def duration(milliseconds: int) -> str:
    """Format an engine's elapsed time."""
    if milliseconds < 1000:
        return f"{milliseconds}ms"
    return f"{milliseconds / 1000:.1f}s"


def plural(count: int, word: str) -> str:
    """Count a noun."""
    return f"{count} {word}{'' if count == 1 else 's'}"


def render_text(report: Report) -> str:
    """Render the human summary."""
    lines = [
        f" aislop {VERSION}  ·  the quality gate for agentic coding",
        "",
        f" Scan result  ·  {report.project}  ·  python  ·  {report.files} files",
        "",
        f" Scope  {report.files} file(s) after exclusions",
    ]
    for run in report.runs:
        errors = sum(finding.severity == "error" for finding in run.findings)
        warnings = len(run.findings) - errors
        mark = "[x]" if errors else "[!]" if warnings else "[ok]"
        counted = " ".join(
            plural(count, word)
            for count, word in ((errors, "error"), (warnings, "warning"))
            if count
        )
        lines.append(
            f" {mark} {run.label}: done "
            f"({counted or '0 issues'}, {duration(run.elapsed)})"
        )
    for run in report.runs:
        if not run.findings:
            continue
        lines.append(f"  > {run.label}")
        for finding in run.findings:
            tag = "ERROR" if finding.severity == "error" else "WARN"
            lines += [
                f"    [{tag}] {finding.message}  ({finding.rule})",
                f"      {finding.file}:{finding.line}",
                f"      {finding.help}",
                "",
            ]
    errors = sum(finding.severity == "error" for finding in report.findings)
    elapsed = sum(run.elapsed for run in report.runs)
    verdict = (
        f"   {report.score} / 100  {label(report.score)}      "
        f"{plural(errors, 'error')}  ·  "
        f"{plural(len(report.findings) - errors, 'warning')}"
    )
    totals = (
        f"   {report.files} files  ·  {len(report.runs)} engines  ·  "
        f"{duration(elapsed)}"
    )
    lines += ["", verdict, totals]
    return "\n".join(lines)


def diagnostic(finding) -> dict:
    """Describe one finding for machine readers."""
    return {
        "filePath": finding.file,
        "line": finding.line,
        "engine": finding.engine,
        "rule": finding.rule,
        "severity": finding.severity,
        "message": finding.message,
        "help": finding.help,
    }


def render_json(report: Report) -> str:
    """Render the JSON document."""
    return json.dumps(
        {
            "schemaVersion": "2",
            "cliVersion": VERSION,
            "score": report.score,
            "label": label(report.score),
            "engines": {
                run.name: {
                    "issues": len(run.findings),
                    "skipped": run.skipped,
                    "elapsed": run.elapsed,
                }
                for run in report.runs
            },
            "diagnostics": [diagnostic(finding) for finding in report.findings],
            "summary": {
                "files": report.files,
                "findings": len(report.findings),
            },
        },
        indent=2,
    )


def render_hook(report: Report) -> str:
    """Render the feedback a coding agent's edit hook receives."""
    feedback = {
        "schema": "aislop.hook.v2",
        "score": report.score,
        "counts": {"total": len(report.findings)},
        "findings": [diagnostic(finding) for finding in report.findings],
    }
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": json.dumps(feedback),
            }
        }
    )
