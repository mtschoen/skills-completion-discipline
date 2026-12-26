"""Windows processes, startup, tasks, listeners and WSL audit."""

from __future__ import annotations

import ntpath
import os
import re
from collections import Counter
from pathlib import PureWindowsPath

from .. import locations
from ..findings import Finding
from ..osprobes.win import ProbeError, RegistryMissing, WindowsProbes
from . import SectionResult
from .powershell import powershell_literal

SECTION = "processes"
RUN_KEYS = (
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
    ("HKLM", r"Software\Microsoft\Windows\CurrentVersion\Run"),
    ("HKLM", r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"),
)
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
WATCH_NAMES = {
    "node.exe",
    "python.exe",
    "pwsh.exe",
    "powershell.exe",
    "dotnet.exe",
    "msbuild.exe",
    "vbcscompiler.exe",
    "inspectcode.exe",
}
EXECUTABLE_EXTENSIONS = (".exe", ".com", ".bat", ".cmd", ".scr")


def _key_name(hive: str, path: str) -> str:
    return f"{hive}:\\{path}"


def _startup_command(raw: str):
    stripped = raw.strip()
    quoted = re.match(r'^"([^"]+)"', stripped)
    if quoted:
        target = ntpath.expandvars(quoted.group(1))
        return os.path.isfile(target), True, target
    expanded = ntpath.expandvars(stripped)
    identifiable = None
    for index in range(1, len(expanded) + 1):
        boundary = index == len(expanded) or expanded[index].isspace()
        if not boundary or expanded[index - 1].isspace():
            continue
        candidate = expanded[:index]
        if os.path.isfile(candidate):
            return True, False, raw
        if candidate.lower().endswith(EXECUTABLE_EXTENSIONS) and not os.path.isdir(
            candidate
        ):
            if identifiable is None:
                identifiable = candidate
            else:
                tail = candidate[len(identifiable) :]
                separator = min(
                    [at for at in (tail.find("\\"), tail.find("/")) if at >= 0],
                    default=-1,
                )
                if separator > 0 and os.path.isdir(
                    candidate[: len(identifiable) + separator]
                ):
                    identifiable = candidate
    return False, False, identifiable or raw


def _startup(probes):
    findings, rows, blocked = [], [], []
    approval_failed = False
    try:
        approved_raw = probes.registry_values("HKCU", APPROVED_KEY)
    except RegistryMissing:
        approved_raw = {}
    except ProbeError as exc:
        approved_raw = {}
        approval_failed = True
        blocked.append(f"Could not read StartupApproved: {exc}")
    approved = {
        name: bool(value and value[0] == 2)
        for name, value in approved_raw.items()
        if isinstance(value, (bytes, bytearray))
    }
    for hive, path in RUN_KEYS:
        key = _key_name(hive, path)
        try:
            values = probes.registry_values(hive, path)
        except RegistryMissing:
            continue
        except ProbeError as exc:
            blocked.append(str(exc))
            continue
        for name, raw_value in values.items():
            raw = str(raw_value)
            exists, quoted, target = _startup_command(raw)
            rows.append(
                {
                    "key": key,
                    "name": name,
                    "command": raw,
                    "exists": exists,
                    "enabled": None if approval_failed else approved.get(name, True),
                }
            )
            if exists:
                continue
            if quoted:
                what = f"Startup Run entry '{name}' points to missing executable"
                evidence = f"{name} -> {target} (file does not exist)"
                confidence = "high"
                action = (
                    f"Remove-ItemProperty -LiteralPath {powershell_literal(key)} "
                    f"-Name {powershell_literal(name)}"
                )
            else:
                what = f"Startup Run entry '{name}' executable could not be verified"
                evidence = f"{name} -> {target} (unquoted Run command could not be resolved to an existing file)"
                confidence = "low"
                action = f"Inspect the Run entry '{name}' under '{key}' manually"
            findings.append(
                Finding(
                    kind="startup_missing_binary",
                    what=what,
                    path=key,
                    evidence=evidence,
                    recommendation="needs_human_judgment",
                    confidence=confidence,
                    rationale="Dead or unresolved startup registration left by an application",
                    action_on_approval=action,
                    section=SECTION,
                    os="windows",
                    classification="needs-judgment",
                )
            )
    return findings, rows, blocked


def _processes(probes):
    try:
        rows = probes.query("processes")
    except ProbeError as exc:
        return None, None, [f"Win32_Process CIM query failed: {exc}"]
    live = {int(row.get("ProcessId", 0)) for row in rows}
    orphans = []
    mcp = Counter()
    for row in rows:
        command = str(row.get("CommandLine") or "")
        for key in (
            "project-tracker",
            "agent-walker",
            "inference-manager",
            "desktop-commander",
            "windows-mcp",
        ):
            if key in command:
                mcp[key] += 1
        parent = int(row.get("ParentProcessId") or 0)
        if (
            str(row.get("Name", "")).lower() in WATCH_NAMES
            and parent > 0
            and parent not in live
            and re.search(
                r"InspectCode|pytest|vitest|jest|VBCSCompiler|windows-mcp|mcp",
                command,
                re.IGNORECASE,
            )
        ):
            orphans.append(
                {
                    "pid": row.get("ProcessId"),
                    "parent_pid": parent,
                    "name": row.get("Name"),
                    "command": command[:180],
                }
            )
    return orphans, dict(mcp), []


def _tasks(probes):
    try:
        tasks = probes.query("scheduled_tasks")
    except ProbeError as exc:
        return None, [f"ScheduledTask inspection failed: {exc}"]
    broken = []
    for task in tasks:
        if task.get("State") == "Disabled" or str(task.get("TaskPath", "")).startswith(
            "\\Microsoft\\"
        ):
            continue
        for executable in (task.get("Execute") or "").splitlines():
            if not executable.strip():
                continue
            expanded = ntpath.expandvars(executable.strip('"'))
            if re.match(r"^[A-Za-z]:\\", expanded) and not os.path.exists(expanded):
                broken.append(
                    {
                        "task_path": f"{task.get('TaskPath')}{task.get('TaskName')}",
                        "execute": expanded,
                    }
                )
    return broken, []


def run(
    environment: locations.Environment, *, probes: WindowsProbes | None = None
) -> SectionResult:
    native = probes or WindowsProbes()
    findings, clean, blocked = [], [], []
    try:
        top_memory = [
            {
                "name": row.get("ProcessName"),
                "pid": row.get("Id"),
                "ws_mb": int((row.get("WorkingSet64") or 0) / 1024**2),
                "cpu_s": int(row.get("CPU") or 0),
            }
            for row in native.query("top_memory")
        ]
    except ProbeError as exc:
        top_memory = None
        blocked.append(str(exc))
    orphans, mcp, failed = _processes(native)
    blocked += failed
    if orphans:
        names = ", ".join(f"{row['name']}({row['pid']})" for row in orphans)
        findings.append(
            Finding(
                kind="orphan_processes",
                what=f"{len(orphans)} orphaned background worker/test process(es)",
                evidence=f"Parent PID no longer exists for: {names}",
                recommendation="needs_human_judgment",
                confidence="medium",
                rationale="Orphaned workers hold RAM and file locks",
                action_on_approval=f"Stop-Process -Id {','.join(str(row['pid']) for row in orphans)}",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    elif orphans is not None:
        clean.append("No orphaned test/analyzer/MCP worker processes detected")
    found, startup_items, failed = _startup(native)
    findings += found
    blocked += failed
    broken, failed = _tasks(native)
    blocked += failed
    if broken:
        findings.append(
            Finding(
                kind="scheduled_task_missing_exe",
                what=f"{len(broken)} enabled scheduled task(s) point to missing executables",
                evidence=f"Missing action binaries: {', '.join(row['task_path'] for row in broken)}",
                recommendation="needs_human_judgment",
                confidence="high",
                rationale="Tasks referencing deleted binaries fail on every trigger",
                action_on_approval="Disable-ScheduledTask for broken non-Microsoft tasks",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    elif broken is not None:
        clean.append("All enabled non-Microsoft scheduled task binaries exist on disk")
    try:
        listeners = [
            {
                "address": row.get("LocalAddress"),
                "port": row.get("LocalPort"),
                "pid": row.get("OwningProcess"),
                "process": row.get("Process") or "",
            }
            for row in native.query("listeners")
            if row.get("LocalAddress") in ("0.0.0.0", "::")
            and 1024 <= int(row.get("LocalPort") or 0) < 49152
        ]
    except ProbeError as exc:
        listeners = None
        blocked.append(str(exc))
    wsl_path = str(PureWindowsPath(environment.home, ".wslconfig"))
    wsl_present = os.path.isfile(wsl_path)
    if wsl_present:
        clean.append(f"{wsl_path} is present")
    else:
        findings.append(
            Finding(
                kind="wslconfig_missing",
                what="Missing ~/.wslconfig memory and reclaim policy",
                path=wsl_path,
                evidence=f"{wsl_path} does not exist",
                recommendation="needs_human_judgment",
                confidence="low",
                rationale="Setting autoMemoryReclaim=gradual and a memory cap prevents unbounded vmmemWSL growth",
                action_on_approval=f"Create {wsl_path} with [experimental] autoMemoryReclaim=gradual",
                section=SECTION,
                os="windows",
                classification="needs-judgment",
            )
        )
    try:
        counts = Counter(str(row.get("ProviderName")) for row in native.query("events"))
        events = [
            {"provider": name, "count": count} for name, count in counts.most_common(10)
        ]
    except ProbeError as exc:
        events = None
        blocked.append(str(exc))
    raw = {
        "top_memory": top_memory,
        "orphans": orphans,
        "mcp_instances": mcp,
        "startup_items": startup_items,
        "broken_tasks": broken,
        "wildcard_listeners": listeners,
        "wslconfig_present": wsl_present,
        "app_errors_7d_top": events,
    }
    return SectionResult(tuple(findings), tuple(clean), tuple(blocked), raw)
