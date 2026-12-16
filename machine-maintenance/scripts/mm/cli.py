"""Command line surface for the Python machine-maintenance implementation.

Slice 2 of issue 145 implements the six Unix audit sections:

- ``audit`` publishes the documented artifacts and ``raw`` section payloads on
  Linux and macOS. Windows section probes stay blocked until migration slice 4
  so an unimplemented probe never reports a clean result.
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
from .sections import SectionResult, disk, env, harness, oshealth, processes, repos

DEFAULT_SECTIONS = ("disk", "repos", "processes", "env", "harness", "os")
EXIT_OK = 0
EXIT_ERROR = 1

WINDOWS_UNIMPLEMENTED = (
    "Section probe is not implemented for Windows yet (issue 145 migration "
    "slice 4); run scripts/audit.ps1 for this section"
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


def _run_section(
    name: str, environment: locations.Environment, namespace: argparse.Namespace
) -> SectionResult:
    """Dispatch one section by name with its documented flags."""
    if name == "disk":
        return disk.run(environment, max_depth=namespace.max_depth)
    if name == "repos":
        return repos.run(
            environment,
            repo_roots=namespace.repo_roots,
            forge_token=namespace.forge_token,
        )
    if name == "processes":
        return processes.run(environment)
    if name == "env":
        return env.run(environment)
    if name == "harness":
        return harness.run(environment)
    return oshealth.run(environment, skip_elevated=namespace.skip_elevated)


def _audit(namespace: argparse.Namespace) -> int:
    try:
        sections = normalize_sections(namespace.sections)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ERROR
    environment = locations.host_environment()
    collected: list[findings.Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    raw: dict[str, object] = {}
    for section in sections:
        if environment.os_name == "windows":
            # Slice 2 implements the Unix sections; the Windows branches arrive
            # in slice 4, so Windows stays honestly blocked rather than running
            # Unix probes against Windows paths.
            blocked.append(findings.section_line(section, WINDOWS_UNIMPLEMENTED))
            continue
        result = _run_section(section, environment, namespace)
        collected.extend(result.findings)
        clean.extend(findings.section_line(section, line) for line in result.clean)
        blocked.extend(findings.section_line(section, line) for line in result.blocked)
        raw[section] = dict(result.raw)
    try:
        paths = findings.publish(
            Path(namespace.output_dir),
            os_name=environment.os_name,
            findings=collected,
            clean=clean,
            blocked=blocked,
            raw=raw,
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
