"""Command line surface for the Python machine-maintenance implementation.

- ``audit`` (slice 2 of issue 145) publishes the documented artifacts and
  ``raw`` section payloads on Linux and macOS. Windows section probes stay
  blocked until migration slice 4 so an unimplemented probe never reports a
  clean result.
- ``cleanup`` (slice 3) validates its whole command line before it reads the
  manifest, keeps cleanup.sh's pinned error strings and exit-1 contract for a
  bad command line (issue 104 item 7), and runs the shared manifest loop in
  ``cleanup/runner.py`` on Linux and macOS with a dry run as the default. On
  Windows cleanup keeps refusing with a clear message until migration slice 5
  lands the Windows kinds and the reparse-ancestor binding.

``scripts/audit.sh``, ``audit.ps1``, ``cleanup.sh`` and ``cleanup.ps1`` stay
the entry points SKILL.md documents until migration slice 6.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from . import findings, locations
from .cleanup import runner as cleanup_runner
from .sections import SectionResult, disk, env, harness, oshealth, processes, repos

DEFAULT_SECTIONS = ("disk", "repos", "processes", "env", "harness", "os")
EXIT_OK = 0
EXIT_ERROR = 1

WINDOWS_UNIMPLEMENTED = (
    "Section probe is not implemented for Windows yet (issue 145 migration "
    "slice 4); run scripts/audit.ps1 for this section"
)
WINDOWS_CLEANUP_UNIMPLEMENTED = (
    "Error: the Python cleanup runner does not handle Windows yet (issue 145 "
    "migration slice 5). Run scripts/cleanup.ps1 for this manifest."
)
PUBLISH_FAILED = "Audit failed due to output publication errors."

CLEANUP_USAGE = """\
Usage: mm.py cleanup --manifest FILE [--output-dir DIR] [--dry-run | --execute]

Runs the safe-mechanical items of an approved manifest whose preconditions pass.
Defaults to a dry run; nothing is read or deleted until the whole command line
is accepted.

  --manifest, -Manifest FILE    Approved findings manifest (JSON). Required.
  --output-dir, -OutputDir DIR  Directory for cleanup-log.jsonl.
                                Defaults to the manifest's directory.
  --dry-run, -DryRun            Log what would happen without changing anything.
  --execute, -Execute           Apply the approved items.
  --help, -h                    Print this message and exit 0.

Exits 2 if any item was refused, 1 if any action failed and none was refused,
and 0 otherwise. An invalid command line exits 1 before the manifest is read.
"""


def translate_parse_error(message: str) -> str:
    """argparse wording mapped onto the error strings cleanup.sh pins."""
    if message.startswith("unrecognized arguments:"):
        return f"Unknown argument: {message.split(':', 1)[1].strip()}"
    if message.startswith("argument ") and message.endswith("expected one argument"):
        # A flag-shaped operand is a missing operand, not a value: the error
        # names the flag that lost its operand (issue 104 item 7).
        options = message[len("argument ") :].rsplit(":", 1)[0]
        return f"Error: {options} requires a value."
    if message.startswith("the following arguments are required:"):
        required = message.split(":", 1)[1].strip()
        if "--manifest" in required:
            return "Error: --manifest / -Manifest is required."
        return f"Error: {required} is required."
    return f"Error: {message}"


class CompatParser(argparse.ArgumentParser):
    """Parser with cleanup.sh's error contract: named errors, exit status 1."""

    def error(self, message: str) -> NoReturn:
        self.exit(EXIT_ERROR, f"{translate_parse_error(message)}\n")


class CleanupHelpFormatter(argparse.HelpFormatter):
    """Renders cleanup.sh's usage text verbatim for ``cleanup --help``."""

    def format_help(self) -> str:
        return CLEANUP_USAGE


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
    parser = CompatParser(
        prog="mm.py",
        description=(
            "Read-only host maintenance audit and manifest-driven cleanup "
            "for Linux, macOS and Windows."
        ),
    )
    subcommands = parser.add_subparsers(
        dest="command", required=True, parser_class=CompatParser
    )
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
        "cleanup",
        help="manifest-driven cleanup, dry run by default",
        formatter_class=CleanupHelpFormatter,
    )
    # --manifest is validated in _cleanup, not by argparse's required=True:
    # a required-argument error would fire inside the subparser before the top
    # parser reports an unknown argument, and cleanup.sh reports the unknown
    # argument first ("Unknown argument: --frobnicate", not a missing
    # manifest).
    cleanup.add_argument("--manifest", "-Manifest", dest="manifest", default=None)
    cleanup.add_argument("--output-dir", "-OutputDir", dest="output_dir", default=None)
    # Both mode flags write one destination so the last flag on the command
    # line wins, exactly as cleanup.sh's EXECUTE variable does; the default
    # stays a dry run.
    cleanup.add_argument(
        "--dry-run", "-DryRun", dest="execute", action="store_false", default=False
    )
    cleanup.add_argument(
        "--execute", "-Execute", dest="execute", action="store_true", default=False
    )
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
    """Validate the operands, then run the manifest loop on Unix.

    The command line is fully accepted before the manifest is read or the
    output directory is created, and every refusal names the operand that is
    wrong, keeping cleanup.sh's contract (issue 104 item 7).
    """
    environment = locations.host_environment()
    if environment.os_name == "windows":
        # Slice 5 ports the Windows kinds and the reparse-ancestor binding;
        # until then cleanup refuses on Windows rather than running the Unix
        # handlers against Windows paths.
        print(WINDOWS_CLEANUP_UNIMPLEMENTED, file=sys.stderr)
        return EXIT_ERROR
    if namespace.manifest is None:
        print("Error: --manifest / -Manifest is required.", file=sys.stderr)
        return EXIT_ERROR
    if not namespace.manifest:
        print("Error: --manifest requires a value.", file=sys.stderr)
        return EXIT_ERROR
    if namespace.output_dir is not None and not namespace.output_dir:
        print("Error: --output-dir requires a value.", file=sys.stderr)
        return EXIT_ERROR
    manifest = Path(namespace.manifest)
    if not manifest.is_file():
        print(
            f"Error: manifest not found or not a file: {namespace.manifest}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    output_dir = (
        manifest.parent if namespace.output_dir is None else Path(namespace.output_dir)
    )
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(
            f"Error: cannot create output directory {output_dir}: {exc}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    return cleanup_runner.run(
        manifest_path=manifest,
        log_path=output_dir / "cleanup-log.jsonl",
        execute=namespace.execute,
        environment=environment,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Parse argv and run one subcommand. Returns the process exit status."""
    namespace = build_parser().parse_args(None if argv is None else list(argv))
    if namespace.command == "audit":
        return _audit(namespace)
    return _cleanup(namespace)
