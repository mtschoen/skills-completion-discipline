"""The processes section: failed systemd units and the orphan census.

Linux reproduces audit.sh's ``run_processes_audit``: a failed-unit check that
reports blocked rather than clean when ``systemctl`` is absent or errors, and an
orphan census over ``ps`` output. macOS keeps the two unimplemented-health
blocked stubs (design spec non-goals); the listener and launch-agent checks
stay unimplemented, so they are reported blocked and never clean.
"""

from __future__ import annotations

from collections.abc import Callable

from .. import locations
from ..findings import Finding
from ..osprobes import posix
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "processes"


def _failed_units(output: str) -> int:
    return len([line for line in output.splitlines() if line.strip()])


def run(
    environment: locations.Environment,
    *,
    runner: Callable[..., ProcResult] = run_bounded,
) -> SectionResult:
    """Probe failed units and orphaned processes for the injected OS."""
    os_name = environment.os_name
    if os_name == "windows":
        from . import windows_processes

        return windows_processes.run(environment)
    findings: list[Finding] = []
    clean: list[str] = []
    blocked: list[str] = []
    if os_name == "linux":
        output, units_blocked = posix.systemctl_failed(runner)
        if units_blocked:
            blocked.append(units_blocked)
        elif not output.strip():
            clean.append("systemctl --failed is clean (0 failed units)")
        else:
            count = _failed_units(output)
            findings.append(
                Finding(
                    kind="systemd_failed_units",
                    what=f"{count} failed systemd unit(s)",
                    evidence=f"systemctl --failed reported {count} unit(s)",
                    recommendation="needs_human_judgment",
                    confidence="high",
                    rationale="Failed systemd units indicate crashing services or timers",
                    action_on_approval="systemctl --failed",
                    section=SECTION,
                    os=os_name,
                    classification="needs-judgment",
                )
            )
        pids, ps_blocked = posix.ps_orphan_pids(runner)
        if ps_blocked:
            blocked.append(ps_blocked)
        elif pids:
            joined = " ".join(pids)
            findings.append(
                Finding(
                    kind="orphan_processes",
                    what="Orphaned background process(es) with PPID 1",
                    evidence=f"Orphan PIDs: {joined}",
                    recommendation="needs_human_judgment",
                    confidence="medium",
                    rationale=(
                        "Processes reparented to PID 1 without a TTY may be "
                        "leaked test or agent subprocesses"
                    ),
                    action_on_approval=f"ps -fp {joined}",
                    section=SECTION,
                    os=os_name,
                    classification="needs-judgment",
                )
            )
        else:
            clean.append("No orphaned node/python/pytest/bash processes with PPID 1")
    else:
        blocked.append(
            "macOS launch-agent health is not evaluated; launchctl inspection "
            "is unimplemented"
        )
        blocked.append(
            "macOS listener health is not evaluated; listening-port inspection "
            "is unimplemented"
        )
    raw = {"os": os_name}
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=tuple(blocked), raw=raw
    )
