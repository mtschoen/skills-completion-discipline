from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import locations
from mm.osprobes.win import ProbeError, RegistryMissing
from mm.proc import ProcResult
from mm.sections import windows_oshealth


class Probes:
    def __init__(self, responses=None, command=None):
        self.responses = responses or {}
        self.command_result = command or ProcResult(
            argv=("w32tm.exe",), exit_code=0, stdout="Source: time.windows.com"
        )

    def query(self, name):
        value = self.responses.get(name, [])
        if isinstance(value, Exception):
            raise value
        return value

    def command(self, argv, timeout=15):
        return self.command_result

    def registry_key_exists(self, hive, path):
        return False

    def registry_value(self, hive, path, name):
        if name == "LongPathsEnabled":
            return 1, "DWord"
        return None, "None"

    def is_elevated(self):
        return True


def environment():
    return locations.Environment("windows", "C:\\Users\\test", dict(os.environ))


def runner(argv, **kwargs):
    return ProcResult(argv=argv, exit_code=1)


@pytest.mark.parametrize(
    ("command", "category", "synced", "source"),
    [
        (
            ProcResult(argv=(), exit_code=0, stdout="Source: time.windows.com"),
            "clean",
            True,
            "time.windows.com",
        ),
        (
            ProcResult(argv=(), exit_code=0, stdout="Source: Local CMOS Clock"),
            "finding",
            False,
            "Local CMOS Clock",
        ),
        (
            ProcResult(argv=(), exit_code=0, stdout="Source: Unknown"),
            "blocked",
            None,
            "Unavailable",
        ),
        (
            ProcResult(argv=(), exit_code=1, stderr="stopped"),
            "blocked",
            None,
            "Unavailable",
        ),
        (
            ProcResult(argv=(), exit_code=-1, timed_out=True, error="timeout"),
            "blocked",
            None,
            "Unavailable",
        ),
    ],
)
def test_clock_requires_usable_source(command, category, synced, source) -> None:
    result = windows_oshealth.run(
        environment(), probes=Probes(command=command), runner=runner
    )
    assert result.raw["w32tm_synced"] is synced
    assert result.raw["w32tm_source"] == source
    if category == "clean":
        assert any("Windows Time synced" in line for line in result.clean)
    elif category == "finding":
        assert any(item.kind == "w32tm_unsynced" for item in result.findings)
    else:
        assert any("w32tm /query /status" in line for line in result.blocked)


@pytest.mark.parametrize(
    ("devices", "category", "count", "known"),
    [
        (ProbeError("denied"), "blocked", None, 0),
        ([], "blocked", 0, 0),
        ([{"Status": "Unknown"}], "blocked", 1, 0),
        (
            [{"Status": "OK", "FriendlyName": "Adapter", "InstanceId": "PCI\\1"}],
            "clean",
            1,
            1,
        ),
        (
            [{"Status": "Error", "FriendlyName": "Device", "InstanceId": "USB\\1"}],
            "finding",
            1,
            1,
        ),
    ],
)
def test_pnp_health_requires_observed_known_devices(
    devices, category, count, known
) -> None:
    result = windows_oshealth.run(
        environment(), probes=Probes({"pnp_devices": devices}), runner=runner
    )
    assert result.raw["pnp_device_count"] == count
    assert result.raw["pnp_known_device_count"] == known
    if category == "finding":
        assert any(item.kind == "pnp_problem_devices" for item in result.findings)
    elif category == "clean":
        assert any("PnP devices report Status OK" in line for line in result.clean)
    else:
        assert any("Get-PnpDevice" in line for line in result.blocked)


class RegistryProbes(Probes):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def registry_value(self, hive, path, name):
        raise self.error


def test_unreadable_pending_rename_blocks_clean_reboot_claim() -> None:
    result = windows_oshealth.run(
        environment(), probes=RegistryProbes(ProbeError("denied")), runner=runner
    )
    assert result.blocked
    assert "No pending reboot indicators set" not in result.clean


def test_missing_pending_rename_does_not_block() -> None:
    result = windows_oshealth.run(
        environment(), probes=RegistryProbes(RegistryMissing("missing")), runner=runner
    )
    assert not any("PendingFileRenameOperations" in line for line in result.blocked)


def test_unreadable_longpaths_blocks_finding_and_nulls_raw() -> None:
    result = windows_oshealth.run(
        environment(), probes=RegistryProbes(ProbeError("denied")), runner=runner
    )
    assert result.raw["long_paths_enabled"] is None
    assert not any(
        item.kind == "windows_longpaths_disabled" for item in result.findings
    )


def test_missing_longpaths_means_disabled_finding() -> None:
    result = windows_oshealth.run(
        environment(), probes=RegistryProbes(RegistryMissing("missing")), runner=runner
    )
    assert result.raw["long_paths_enabled"] is False
    assert any(item.kind == "windows_longpaths_disabled" for item in result.findings)


def test_empty_disk_probe_is_blocked() -> None:
    result = windows_oshealth.run(environment(), probes=Probes(), runner=runner)
    assert any("Get-PhysicalDisk returned no disks" in line for line in result.blocked)
    assert not any("physical disk(s) report Healthy" in line for line in result.clean)
