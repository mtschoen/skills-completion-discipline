"""Bounded Unix operating-system probes: journalctl, systemctl, ps, brew, tmutil.

Each probe runs through the injected ``runner`` (defaulting to
:func:`mm.proc.run_bounded`), so every call carries a timeout and a missing or
failing tool reports a blocked message instead of an empty answer that would
read as clean (design spec section 3, PR 55 semantics). The returned message
bodies carry no ``[section]`` prefix; the calling section adds it with
:func:`mm.findings.section_line`.

``pgrep`` serves the cleanup process guard (PR 143, migration slice 3): its
exit codes are evidence the guard in ``mm.cleanup.guards`` interprets, so the
raw bounded result is returned unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence

from ..proc import DEFAULT_TIMEOUT_SECONDS, ProcResult, run_bounded

Runner = Callable[..., ProcResult]

# The orphan census matches these command names, anchored, exactly as audit.sh
# does, so a process called ``nodejs`` or ``python3.13`` is not swept in.
ORPHAN_COMMANDS = ("node", "python", "pytest", "pwsh", "bash")

_NOT_FOUND = "was not found on PATH"


def _detail(result: ProcResult) -> str:
    """One-line evidence for a failed probe call."""
    if result.error:
        return result.error
    text = (result.stderr or result.stdout).strip()
    return text.replace("\n", "; ") or "no output"


def _unavailable(result: ProcResult) -> bool:
    return bool(result.error) and _NOT_FOUND in result.error


def journalctl_disk_usage(runner: Runner = run_bounded) -> tuple[str, str]:
    """``journalctl --disk-usage``.

    Returns ``(output, blocked)``. ``blocked`` is non-empty when the tool is
    absent or the call failed; otherwise ``output`` is the stripped usage line
    for the section to match against its strict regex.
    """
    result = runner(("journalctl", "--disk-usage"), timeout=DEFAULT_TIMEOUT_SECONDS)
    if _unavailable(result):
        return "", (
            "journalctl --disk-usage unavailable; skipped systemd journal usage check"
        )
    if not result.ok:
        code = result.exit_code
        return "", f"journalctl --disk-usage failed (exit {code}): {_detail(result)}"
    return result.stdout.strip(), ""


def systemctl_failed(runner: Runner = run_bounded) -> tuple[str, str]:
    """``systemctl --failed --no-legend --no-pager``.

    Returns ``(output, blocked)``. An empty ``output`` with no ``blocked`` is a
    clean result (zero failed units); the section turns a non-empty one into a
    finding.
    """
    result = runner(
        ("systemctl", "--failed", "--no-legend", "--no-pager"),
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )
    if _unavailable(result):
        return "", "systemctl --failed unavailable; skipped failed-unit check"
    if not result.ok:
        code = result.exit_code
        return "", f"systemctl --failed failed (exit {code}): {_detail(result)}"
    return result.stdout, ""


def ps_orphan_pids(runner: Runner = run_bounded) -> tuple[list[str], str]:
    """``ps -eo pid=,ppid=,tty=,comm=``, parsed to orphan PIDs.

    An orphan has PPID 1, no controlling TTY (``?``) and a command name in
    :data:`ORPHAN_COMMANDS`. Returns ``(pids, blocked)``.
    """
    result = runner(
        ("ps", "-eo", "pid=,ppid=,tty=,comm="), timeout=DEFAULT_TIMEOUT_SECONDS
    )
    if not result.ok:
        if _unavailable(result):
            return [], "ps -eo pid,ppid,tty,comm unavailable; skipped orphan census"
        code = result.exit_code
        return [], f"ps -eo pid,ppid,tty,comm failed (exit {code}): {_detail(result)}"
    pids: list[str] = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        pid, ppid, tty, comm = fields[0], fields[1], fields[2], fields[3]
        if ppid == "1" and tty == "?" and comm in ORPHAN_COMMANDS:
            pids.append(pid)
    return pids, ""


PGREP_TIMEOUT_SECONDS = 30.0


def pgrep_full_match(
    pattern: str,
    runner: Runner = run_bounded,
    env: Mapping[str, str] | None = None,
) -> ProcResult:
    """``pgrep -f PATTERN`` for the cleanup process guard (PR 143).

    Exit 0 means at least one full command line matched the anchored pattern,
    1 means none did, and any other exit, spawn failure or timeout arrives as
    a non-ok result that the guard treats as a failed inspection: refuse the
    item, never proceed.
    """
    return runner(("pgrep", "-f", pattern), timeout=PGREP_TIMEOUT_SECONDS, env=env)


def brew_cleanup_preview(runner: Runner = run_bounded) -> tuple[str, bool]:
    """``brew cleanup -n`` last line, and whether brew ran at all.

    A missing brew is not a blocked entry on macOS: audit.sh skips the finding
    silently, so this returns ``("", False)`` and the section emits nothing.
    """
    result = runner(("brew", "cleanup", "-n"), timeout=DEFAULT_TIMEOUT_SECONDS)
    if _unavailable(result) or not result.ok:
        return "", False
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return (lines[-1].strip() if lines else ""), True


def tmutil_snapshot_count(runner: Runner = run_bounded) -> tuple[int, bool]:
    """Count Time Machine local snapshots on ``/``, and whether tmutil ran."""
    result = runner(
        ("tmutil", "listlocalsnapshots", "/"), timeout=DEFAULT_TIMEOUT_SECONDS
    )
    if _unavailable(result) or not result.ok:
        return 0, False
    count = sum(
        1 for line in result.stdout.splitlines() if "com.apple.TimeMachine" in line
    )
    return count, True


def parse_journal_units(output: str) -> str | None:
    """The size unit letter from a recognized journalctl usage line.

    Returns ``None`` when the output does not match audit.sh's strict regex, so
    the section reports blocked rather than guessing. The returned letter is one
    of ``K M G T P`` or the empty string for a bare byte count.
    """
    match = re.match(
        r"^Archived\s+and\s+active\s+journals\s+take\s+up\s+"
        r"([0-9]+(?:\.[0-9]+)?)([KMGTP]?)B?\s+in\s+the\s+file\s+system\.?$",
        output,
    )
    if match is None:
        return None
    return match.group(2)


def orphan_command_names() -> Sequence[str]:
    """The anchored command names the orphan census matches."""
    return ORPHAN_COMMANDS
