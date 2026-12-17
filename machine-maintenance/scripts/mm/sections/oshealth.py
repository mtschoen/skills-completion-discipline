"""The os section: pending reboot flag and the unimplemented SMART/clock stubs.

Linux reproduces audit.sh's ``/var/run/reboot-required`` check. SMART health and
clock synchronization stay unimplemented on every Unix platform, so they are
reported blocked and never clean (design spec non-goals). ``raw/os.json`` keeps
audit.sh's ``is_root`` and ``skip_elevated`` flags.
"""

from __future__ import annotations

import os
from collections.abc import Callable

from .. import locations
from ..findings import Finding
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "os"
REBOOT_REQUIRED_PATH = "/var/run/reboot-required"


def _default_is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def run(
    environment: locations.Environment,
    *,
    file_exists: Callable[[str], bool] = os.path.isfile,
    is_root: Callable[[], bool] = _default_is_root,
    runner: Callable[..., ProcResult] = run_bounded,
    skip_elevated: bool = False,
) -> SectionResult:
    """Probe the pending-reboot flag and record the unimplemented health stubs."""
    os_name = environment.os_name
    if os_name == "windows":
        from . import windows_oshealth

        return windows_oshealth.run(
            environment, runner=runner, skip_elevated=skip_elevated
        )
    findings: list[Finding] = []
    clean: list[str] = []
    if os_name == "linux":
        if file_exists(REBOOT_REQUIRED_PATH):
            findings.append(
                Finding(
                    kind="os_pending_reboot",
                    what=f"{REBOOT_REQUIRED_PATH} is present",
                    path=REBOOT_REQUIRED_PATH,
                    evidence="Kernel or libc update requires reboot",
                    recommendation="needs_human_judgment",
                    confidence="high",
                    rationale="Pending reboot after system package upgrade",
                    action_on_approval="sudo reboot (during maintenance window)",
                    section=SECTION,
                    os=os_name,
                    classification="needs-elevation",
                )
            )
        else:
            clean.append(f"No {REBOOT_REQUIRED_PATH} flag present")
    blocked = [
        f"SMART health evaluation is not implemented on {os_name}; run the "
        "platform SMART health check manually",
        f"Clock health evaluation is not implemented on {os_name}; inspect "
        "clock synchronization manually",
    ]
    raw = {
        "os": os_name,
        "is_root": 1 if is_root() else 0,
        "skip_elevated": 1 if skip_elevated else 0,
    }
    return SectionResult(
        findings=tuple(findings), clean=tuple(clean), blocked=tuple(blocked), raw=raw
    )
