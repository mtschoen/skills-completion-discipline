"""Windows operating-system, device, clock and storage health audit."""

from __future__ import annotations

import re
from collections.abc import Callable

from .. import locations
from ..findings import Finding
from ..osprobes.win import ProbeError, RegistryMissing, WindowsProbes
from ..proc import ProcResult, run_bounded
from . import SectionResult

SECTION = "os"
CBS_KEY = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"
)
UPDATE_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"
SESSION_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager"
FILESYSTEM_KEY = r"SYSTEM\CurrentControlSet\Control\FileSystem"


def _finding(
    kind, what, evidence, action, confidence="high", classification="needs-judgment"
):
    return Finding(
        kind=kind,
        what=what,
        evidence=evidence,
        recommendation="needs_human_judgment",
        confidence=confidence,
        rationale=what,
        action_on_approval=action,
        section=SECTION,
        os="windows",
        classification=classification,
    )


def _disks(probes):
    try:
        rows = probes.query("physical_disks")
    except ProbeError as exc:
        return [], [], [f"Get-PhysicalDisk failed: {exc}"], []
    disks = [
        {
            "name": row.get("FriendlyName"),
            "media": str(row.get("MediaType") or ""),
            "size": int(row.get("Size") or 0),
            "health": str(row.get("HealthStatus") or ""),
            "status": str(row.get("OperationalStatus") or ""),
        }
        for row in rows
    ]
    unhealthy = [
        f"{row['name']} ({row['health']})"
        for row in disks
        if row["health"] != "Healthy"
    ]
    if unhealthy:
        return (
            [
                Finding(
                    kind="physical_disk_unhealthy",
                    what=f"Unhealthy physical disk(s): {', '.join(unhealthy)}",
                    evidence="; ".join(unhealthy),
                    recommendation="report_only",
                    confidence="high",
                    rationale="Physical disk reported non-Healthy status",
                    action_on_approval="Inspect SMART counters immediately and back up critical data",
                    section=SECTION,
                    os="windows",
                    classification="needs-elevation",
                )
            ],
            [],
            [],
            disks,
        )
    if not disks:
        return (
            [],
            [],
            ["Get-PhysicalDisk returned no disks; storage health was not established"],
            disks,
        )
    return [], [f"All {len(disks)} physical disk(s) report Healthy"], [], disks


def _reboot(probes):
    reasons, blocked = [], []
    for key, label in (
        (CBS_KEY, "CBS RebootPending"),
        (UPDATE_KEY, "WindowsUpdate RebootRequired"),
    ):
        try:
            if probes.registry_key_exists("HKLM", key):
                reasons.append(label)
        except ProbeError as exc:
            blocked.append(str(exc))
    try:
        value, _ = probes.registry_value(
            "HKLM", SESSION_KEY, "PendingFileRenameOperations"
        )
        if value:
            reasons.append(f"PendingFileRenameOperations ({len(value)} entries)")
    except RegistryMissing:
        pass
    except ProbeError as exc:
        blocked.append(str(exc))
    if reasons:
        return (
            [
                Finding(
                    kind="os_pending_reboot",
                    what=f"Pending reboot indicators present ({', '.join(reasons)})",
                    path=f"HKLM:\\{SESSION_KEY}",
                    evidence="; ".join(reasons),
                    recommendation="needs_human_judgment",
                    confidence="medium",
                    rationale="Pending reboot operations await a maintenance window",
                    action_on_approval="Reboot workstation during an idle maintenance window",
                    section=SECTION,
                    os="windows",
                    classification="needs-judgment",
                )
            ],
            [],
            blocked,
            reasons,
        )
    return [], [] if blocked else ["No pending reboot indicators set"], blocked, reasons


def _clock(probes):
    result = probes.command(("w32tm.exe", "/query", "/status"), timeout=10)
    source, synced = "Unknown", None
    if result.ok and result.stdout:
        match = re.search(r"(?m)^Source:\s*(.+)$", result.stdout)
        if match:
            candidate = match.group(1).strip()
            if candidate and candidate.lower() != "unknown":
                source = candidate
                synced = not re.search(
                    r"Local CMOS Clock|Free-running System Clock",
                    candidate,
                    re.IGNORECASE,
                )
    if synced is None:
        try:
            services = probes.query("w32time_service")
            source = (
                f"Service {services[0].get('Status')} ({services[0].get('StartType')})"
                if services
                else "Unavailable"
            )
        except ProbeError:
            source = "Unavailable"
        detail = result.error or result.stderr or result.stdout
        return (
            [],
            [],
            [
                f"w32tm /query /status could not establish synchronization (exit {result.exit_code}, source: {source}): {detail}"
            ],
            source,
            None,
        )
    if synced:
        return [], [f"Windows Time synced (Source: {source})"], [], source, True
    return (
        [
            _finding(
                "w32tm_unsynced",
                f"Windows Time (w32tm) is unsynced (Source: {source})",
                f"w32tm /query /status reported Source: {source}",
                "Set-Service w32time -StartupType Automatic; Start-Service w32time; w32tm /resync /rediscover",
                classification="needs-elevation",
            )
        ],
        [],
        [],
        source,
        False,
    )


def _pnp(probes):
    failed = False
    try:
        devices = probes.query("pnp_devices")
        count = len(devices)
    except ProbeError as exc:
        return [], [], [f"Get-PnpDevice query failed: {exc}"], [], None, 0, True
    known = [row for row in devices if str(row.get("Status")) != "Unknown"]
    problems = [
        {
            "status": str(row.get("Status")),
            "class": str(row.get("Class") or ""),
            "name": str(row.get("FriendlyName") or ""),
            "instance_id": str(row.get("InstanceId") or ""),
        }
        for row in known
        if str(row.get("Status")) != "OK"
    ]
    if problems:
        summary = "; ".join(
            f"{row['name']} [{row['instance_id']}] ({row['status']})"
            for row in problems[:5]
        )
        return (
            [
                _finding(
                    "pnp_problem_devices",
                    f"{len(problems)} PnP device(s) in non-OK state",
                    summary,
                    "Inspect problem devices and remove ghost entries with pnputil /remove-device <InstanceId>",
                    "medium",
                    "needs-elevation",
                )
            ],
            [],
            [],
            problems,
            count,
            len(known),
            failed,
        )
    if count == 0:
        return (
            [],
            [],
            ["Get-PnpDevice returned no devices; device health was not established"],
            problems,
            count,
            0,
            failed,
        )
    if not known:
        return (
            [],
            [],
            [
                "Get-PnpDevice returned only unknown device states; device health was not established"
            ],
            problems,
            count,
            0,
            failed,
        )
    return (
        [],
        [f"All {len(known)} observed active PnP devices report Status OK"],
        [],
        problems,
        count,
        len(known),
        failed,
    )


def run(
    environment: locations.Environment,
    *,
    probes: WindowsProbes | None = None,
    runner: Callable[..., ProcResult] = run_bounded,
    skip_elevated: bool = False,
) -> SectionResult:
    native = probes or WindowsProbes(runner=runner)
    findings, clean, blocked, disks = _disks(native)
    try:
        volumes = [
            {
                "drive": str(row.get("DriveLetter")),
                "label": str(row.get("FileSystemLabel") or ""),
                "filesystem": str(row.get("FileSystem") or ""),
                "health": str(row.get("HealthStatus") or ""),
                "free_bytes": int(row.get("SizeRemaining") or 0),
                "total_bytes": int(row.get("Size") or 0),
            }
            for row in native.query("volumes")
            if row.get("DriveLetter")
        ]
    except ProbeError as exc:
        volumes = None
        blocked.append(str(exc))
    found, clean_lines, failed, reasons = _reboot(native)
    findings += found
    clean += clean_lines
    blocked += failed
    found, clean_lines, failed, source, synced = _clock(native)
    findings += found
    clean += clean_lines
    blocked += failed
    found, clean_lines, failed, problems, count, known, pnp_failed = _pnp(native)
    findings += found
    clean += clean_lines
    blocked += failed
    try:
        stability_rows = native.query("stability")
        if not stability_rows:
            raise ProbeError("Win32_ReliabilityStabilityMetrics returned no metrics")
        stability = stability_rows[0].get("SystemStabilityIndex")
    except ProbeError as exc:
        stability = None
        blocked.append(str(exc))
    try:
        defender_rows = native.query("defender")
        if not defender_rows:
            raise ProbeError("Get-MpComputerStatus returned no status")
        defender = {
            "enabled": defender_rows[0].get("AMServiceEnabled"),
            "realtime": defender_rows[0].get("RealTimeProtectionEnabled"),
        }
    except ProbeError as exc:
        defender = {"enabled": None, "realtime": None}
        blocked.append(str(exc))
    try:
        long_paths, _ = native.registry_value(
            "HKLM", FILESYSTEM_KEY, "LongPathsEnabled"
        )
        long_paths = long_paths == 1
    except RegistryMissing:
        long_paths = False
    except ProbeError as exc:
        long_paths = None
        blocked.append(str(exc))
    if long_paths:
        clean.append("Windows LongPathsEnabled is enabled (1)")
    elif long_paths is not None:
        findings.append(
            _finding(
                "windows_longpaths_disabled",
                "Windows LongPathsEnabled is not set to 1",
                "LongPathsEnabled is not 1",
                "Set LongPathsEnabled to 1",
                classification="needs-elevation",
            )
        )
    fsmonitor = runner(
        ("git", "config", "--global", "--get", "core.fsmonitor"),
        env=dict(environment.variables),
    )
    untracked = runner(
        ("git", "config", "--global", "--get", "core.untrackedCache"),
        env=dict(environment.variables),
    )
    if fsmonitor.exit_code not in (0, 1) or untracked.exit_code not in (0, 1):
        blocked.append("Could not read git fsmonitor/untrackedCache configuration")
    if skip_elevated or not native.is_elevated():
        blocked.append(
            "SMART reliability counters skipped (requires elevation): run `Get-PhysicalDisk | Get-StorageReliabilityCounter`"
        )
        blocked.append(
            "Defender exclusion paths skipped (requires elevation): run `Get-MpPreference | Select-Object -ExpandProperty ExclusionPath`"
        )
    raw = {
        "physical_disks": disks,
        "volumes": volumes,
        "pending_reboot": reasons,
        "w32tm_source": source,
        "w32tm_synced": synced,
        "pnp_problems": problems,
        "pnp_device_count": count,
        "pnp_known_device_count": known,
        "pnp_query_failed": pnp_failed,
        "stability_index": stability,
        "defender": defender,
        "long_paths_enabled": long_paths,
        "git_fsmonitor": fsmonitor.stdout.strip() if fsmonitor.ok else "",
        "git_untrackedcache": untracked.stdout.strip() if untracked.ok else "",
    }
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
