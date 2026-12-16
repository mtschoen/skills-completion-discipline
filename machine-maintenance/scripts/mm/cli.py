"""Command line surface for the Python machine-maintenance implementation.

Slice 1 of issue 145 ships the scaffold only, and both subcommands stay
honest about it:

- ``audit`` publishes the documented artifacts, and because no section probe
  exists yet every requested section is published as a blocked entry. An
  unimplemented probe never reports a clean result (design spec section 4),
  and it publishes no ``raw`` payload either, so the report Summary reads
  "not run" instead of implying a measurement.
- ``cleanup`` refuses to run at all until migration slice 3 lands
  ``cleanup/runner.py``. A runner with no handlers must not write
  ``cleanup-log.jsonl`` records that read like real cleanup results.

``scripts/audit.sh``, ``audit.ps1``, ``cleanup.sh`` and ``cleanup.ps1`` stay
the entry points SKILL.md documents until migration slice 6.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from . import findings, locations

DEFAULT_SECTIONS = ("disk", "repos", "processes", "env", "harness", "os")
EXIT_OK = 0
EXIT_ERROR = 1

UNIMPLEMENTED_SECTION = (
    "Section probe is not implemented yet (issue 145 migration slice 2); "
    "run scripts/audit.sh or scripts/audit.ps1 for this section"
)
UNIMPLEMENTED_CLEANUP = (
    "Error: the Python cleanup runner is not implemented yet (issue 145 "
    "migration slice 3). Run scripts/cleanup.sh or scripts/cleanup.ps1 for "
    "this manifest."
)
PUBLISH_FAILED = "Audit failed due to output publication errors."


def normalize_sections(value: str) -> tuple[str, ...]:
    """Lowercase, split and de-duplicate a --sections value, as both scripts do."""
    selected: list[str] = []
    for part in value.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name == "all":
            selected.extend(
                section for section in DEFAULT_SECTIONS if section not in selected
            )
            continue
        if name not in DEFAULT_SECTIONS:
            raise ValueError(f"Unknown section: {name}")
        if name not in selected:
            selected.append(name)
    return tuple(selected)


def build_parser() -> argparse.ArgumentParser:
    """The documented flags, in both the Unix and the PowerShell spelling."""
    parser = argparse.ArgumentParser(
        prog="mm.py",
        description=(
            "Read-only host maintenance audit and manifest-driven cleanup "
            "for Linux, macOS and Windows."
        ),
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    audit = subcommands.add_parser("audit", help="read-only host audit")
    audit.add_argument("--output-dir", "-OutputDir", dest="output_dir", required=True)
    audit.add_argument(
        "--sections",
        "-Sections",
        dest="sections",
        default="all",
        help=f"comma separated subset of {', '.join(DEFAULT_SECTIONS)}, or all",
    )
    audit.add_argument("--repo-roots", "-RepoRoots", dest="repo_roots", default="")
    audit.add_argument(
        "--max-depth", "-MaxDepth", dest="max_depth", type=int, default=1
    )
    audit.add_argument(
        "--skip-elevated", "-SkipElevated", dest="skip_elevated", action="store_true"
    )
    audit.add_argument("--forge-token", "-ForgeToken", dest="forge_token", default="")
    audit.add_argument(
        "--trusted-forge-base-url",
        "-TrustedForgeBaseUrl",
        dest="trusted_forge_base_url",
        default="",
    )
    audit.add_argument("--json", "-Json", dest="as_json", action="store_true")
    cleanup = subcommands.add_parser(
        "cleanup", help="manifest-driven cleanup, dry run by default"
    )
    cleanup.add_argument("--manifest", "-Manifest", dest="manifest", required=True)
    cleanup.add_argument("--output-dir", "-OutputDir", dest="output_dir", default="")
    cleanup.add_argument("--dry-run", "-DryRun", dest="dry_run", action="store_true")
    cleanup.add_argument("--execute", "-Execute", dest="execute", action="store_true")
    return parser


def _audit(namespace: argparse.Namespace) -> int:
    try:
        sections = normalize_sections(namespace.sections)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ERROR
    collected: tuple[findings.Finding, ...] = ()
    blocked = [
        findings.section_line(section, UNIMPLEMENTED_SECTION) for section in sections
    ]
    environment = locations.host_environment()
    try:
        paths = findings.publish(
            Path(namespace.output_dir),
            os_name=environment.os_name,
            findings=collected,
            blocked=blocked,
        )
    except OSError as exc:
        print(f"{PUBLISH_FAILED} {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"Audit complete. Findings: {len(collected)}. Report: {paths.report}")
    return EXIT_OK


def _cleanup(namespace: argparse.Namespace) -> int:
    """Refuse until the shared runner exists; never write log records."""
    print(UNIMPLEMENTED_CLEANUP, file=sys.stderr)
    return EXIT_ERROR


def main(argv: Sequence[str] | None = None) -> int:
    """Parse argv and run one subcommand. Returns the process exit status."""
    namespace = build_parser().parse_args(None if argv is None else list(argv))
    if namespace.command == "audit":
        return _audit(namespace)
    return _cleanup(namespace)
