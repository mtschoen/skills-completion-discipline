"""Lazy native Windows probes with bounded, fixed PowerShell scripts."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from collections.abc import Callable
from pathlib import Path

from ..proc import ProcResult, run_bounded

POWERSHELL_PREFIX = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
)
SINGLETON_PROBES = frozenset({"defender", "w32time_service"})

PROBE_SCRIPTS = {
    "processes": "@(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop | Select-Object Name,ProcessId,ParentProcessId,CommandLine) | ConvertTo-Json -Depth 10 -Compress",
    "top_memory": "@(Get-Process -ErrorAction Stop | Sort-Object WorkingSet64 -Descending | Select-Object -First 25 ProcessName,Id,WorkingSet64,CPU) | ConvertTo-Json -Depth 10 -Compress",
    "scheduled_tasks": "@(Get-ScheduledTask -ErrorAction Stop | Select-Object TaskPath,TaskName,@{n='State';e={[string]$_.State}},@{n='Execute';e={@($_.Actions | ForEach-Object { $_.Execute }) -join [char]10}}) | ConvertTo-Json -Depth 10 -Compress",
    "listeners": "@(Get-NetTCPConnection -State Listen -ErrorAction Stop | Select-Object LocalAddress,LocalPort,OwningProcess,@{n='Process';e={(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName}}) | ConvertTo-Json -Depth 10 -Compress",
    "events": "try { @(Get-WinEvent -FilterHashtable @{LogName='Application';Level=2;StartTime=(Get-Date).AddDays(-7)} -MaxEvents 500 -ErrorAction Stop | Select-Object ProviderName) | ConvertTo-Json -Depth 10 -Compress } catch { if ($_.FullyQualifiedErrorId -eq 'NoMatchingEventsFound,Microsoft.PowerShell.Commands.GetWinEventCommand') { } else { throw } }",
    "pagefiles": "@(Get-CimInstance -ClassName Win32_PageFileUsage -ErrorAction Stop | Select-Object Name,AllocatedBaseSize,PeakUsage) | ConvertTo-Json -Depth 10 -Compress",
    "volumes": "@(Get-Volume -ErrorAction Stop | Select-Object DriveLetter,DriveType,FileSystemLabel,FileSystem,HealthStatus,SizeRemaining,Size) | ConvertTo-Json -Depth 10 -Compress",
    "physical_disks": "@(Get-PhysicalDisk -ErrorAction Stop | Select-Object FriendlyName,MediaType,Size,HealthStatus,OperationalStatus) | ConvertTo-Json -Depth 10 -Compress",
    "pnp_devices": "@(Get-PnpDevice -ErrorAction Stop | Select-Object Status,Class,FriendlyName,InstanceId) | ConvertTo-Json -Depth 10 -Compress",
    "stability": "@(Get-CimInstance -ClassName Win32_ReliabilityStabilityMetrics -ErrorAction Stop | Select-Object -First 1 SystemStabilityIndex) | ConvertTo-Json -Depth 10 -Compress",
    "defender": "Get-MpComputerStatus -ErrorAction Stop | Select-Object AMServiceEnabled,RealTimeProtectionEnabled | ConvertTo-Json -Depth 10 -Compress",
    "w32time_service": "Get-Service -Name w32time -ErrorAction Stop | Select-Object @{n='Status';e={[string]$_.Status}},@{n='StartType';e={[string]$_.StartType}} | ConvertTo-Json -Depth 10 -Compress",
}
PROBE_SCRIPTS = {
    name: POWERSHELL_PREFIX + script for name, script in PROBE_SCRIPTS.items()
}
VALUE_KINDS = {
    0: "None",
    1: "String",
    2: "ExpandString",
    3: "Binary",
    4: "DWord",
    5: "DWordBigEndian",
    6: "Link",
    7: "MultiString",
    8: "ResourceList",
    9: "FullResourceDescriptor",
    10: "ResourceRequirementsList",
    11: "QWord",
}


def reparse_point_ancestor(target_path: str) -> str:
    """Return the first symlink, junction or reparse point in the path chain."""
    current = Path(target_path).absolute()
    while True:
        metadata = os.lstat(current)
        attributes = getattr(metadata, "st_file_attributes", 0)
        if (
            stat.S_ISLNK(metadata.st_mode)
            or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return str(current)
        if current.parent == current:
            return ""
        current = current.parent


# ConvertTo-Json writes Get-Volume's DriveType as the number 3, not the name.
FIXED_DRIVE_TYPES = (3, "Fixed")


def fixed_volume_free_space(volumes, *, usage=shutil.disk_usage) -> dict[str, int]:
    """Map each readable fixed drive letter to its current free bytes."""
    free = {}
    try:
        rows = volumes()
    except Exception as exc:
        print(f"Warning: volume free-space probe failed: {exc}", file=sys.stderr)
        return free
    for row in rows:
        if row.get("DriveType") not in FIXED_DRIVE_TYPES or not row.get("DriveLetter"):
            continue
        letter = str(row["DriveLetter"])
        try:
            free[letter] = usage(f"{letter}:\\").free
        except OSError:
            continue
    return free


class ProbeError(RuntimeError):
    """A native or bounded operating-system query did not produce usable data."""


class RegistryMissing(ProbeError):
    """The requested registry key or value does not exist."""


def _import_winreg():
    import winreg

    return winreg


def _is_admin_native() -> bool:
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _as_list(payload) -> list:
    if payload is None:
        return []
    return payload if isinstance(payload, list) else [payload]


class WindowsProbes:
    """One injectable seam for all Windows-only APIs and command probes."""

    def __init__(
        self, *, runner: Callable[..., ProcResult] = run_bounded, registry=None
    ):
        self.runner = runner
        self.registry = registry

    def query(self, name: str) -> list:
        result = self.runner(
            (
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                PROBE_SCRIPTS[name],
            ),
            timeout=15,
        )
        if not result.ok:
            detail = (
                result.error
                or result.stderr
                or result.stdout
                or f"exit {result.exit_code}"
            )
            raise ProbeError(f"{name} probe failed: {detail}")
        if not result.stdout.strip():
            if name in SINGLETON_PROBES:
                raise ProbeError(f"{name} probe returned no status")
            return []
        try:
            return _as_list(json.loads(result.stdout))
        except (ValueError, TypeError) as exc:
            raise ProbeError(f"{name} probe returned invalid JSON: {exc}") from exc

    def command(self, argv: tuple[str, ...], *, timeout: float = 15) -> ProcResult:
        return self.runner(argv, timeout=timeout)

    def _registry_module(self):
        return self.registry or _import_winreg()

    def _hive(self, name: str):
        registry = self._registry_module()
        if name == "HKCU":
            return registry.HKEY_CURRENT_USER
        if name == "HKLM":
            return registry.HKEY_LOCAL_MACHINE
        raise ValueError(f"unsupported registry hive {name}")

    def registry_value(self, hive: str, path: str, name: str):
        registry = self._registry_module()
        try:
            with registry.OpenKey(self._hive(hive), path) as key:
                value, kind = registry.QueryValueEx(key, name)
        except FileNotFoundError as exc:
            raise RegistryMissing(f"{hive}:\\{path} {name} does not exist") from exc
        except OSError as exc:
            raise ProbeError(f"Could not read {hive}:\\{path} {name}: {exc}") from exc
        return value, VALUE_KINDS.get(kind, "Unknown")

    def registry_values(self, hive: str, path: str) -> dict[str, object]:
        registry = self._registry_module()
        values = {}
        try:
            with registry.OpenKey(self._hive(hive), path) as key:
                index = 0
                while True:
                    try:
                        name, value, _ = registry.EnumValue(key, index)
                    except OSError as exc:
                        if getattr(exc, "winerror", None) == 259:
                            break
                        raise
                    values[name] = value
                    index += 1
        except FileNotFoundError as exc:
            raise RegistryMissing(f"{hive}:\\{path} does not exist") from exc
        except OSError as exc:
            raise ProbeError(f"Could not enumerate {hive}:\\{path}: {exc}") from exc
        return values

    def registry_key_exists(self, hive: str, path: str) -> bool:
        registry = self._registry_module()
        try:
            with registry.OpenKey(self._hive(hive), path):
                return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise ProbeError(f"Could not inspect {hive}:\\{path}: {exc}") from exc

    def is_elevated(self) -> bool:
        try:
            return _is_admin_native()
        except (OSError, AttributeError):
            return False
