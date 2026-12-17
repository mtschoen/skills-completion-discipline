from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import locations
from mm.osprobes.win import ProbeError, RegistryMissing
from mm.sections import windows_processes

RUN_KEY = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"


class Probes:
    def __init__(self, responses=None, values=None):
        self.responses = responses or {}
        self.values = values or {}

    def query(self, name):
        value = self.responses.get(name, [])
        if isinstance(value, Exception):
            raise value
        return value

    def registry_values(self, hive, path):
        return self.values.get((hive, path), {})


def environment(home: Path):
    return locations.Environment(
        "windows", str(home), {"USERPROFILE": str(home), **os.environ}
    )


def test_process_failure_is_blocked_and_raw_null(tmp_path: Path) -> None:
    result = windows_processes.run(
        environment(tmp_path),
        probes=Probes({"processes": ProbeError("simulated failure")}),
    )
    assert result.raw["orphans"] is None
    assert result.raw["mcp_instances"] is None
    assert any("Win32_Process CIM query failed" in line for line in result.blocked)
    assert not any("No orphaned" in line for line in result.clean)


def test_empty_process_census_is_clean(tmp_path: Path) -> None:
    result = windows_processes.run(environment(tmp_path), probes=Probes())
    assert result.raw["orphans"] == []
    assert result.raw["mcp_instances"] == {}
    assert "No orphaned test/analyzer/MCP worker processes detected" in result.clean


def test_wildcard_listeners_name_their_process(tmp_path: Path) -> None:
    row = {"LocalAddress": "::", "LocalPort": 3389, "OwningProcess": 7}
    rows = [{**row, "Process": "svchost"}, {**row, "Process": None}]
    result = windows_processes.run(
        environment(tmp_path), probes=Probes({"listeners": rows})
    )
    names = [item["process"] for item in result.raw["wildcard_listeners"]]
    assert names == ["svchost", ""]


def test_scheduled_task_missing_binary_and_failure(tmp_path: Path) -> None:
    missing = r"C:\Missing\Task.exe"
    tasks = [
        {
            "TaskPath": "\\Vendor\\",
            "TaskName": "Sync",
            "State": "Ready",
            "Execute": f"\n{missing}",
        }
    ]
    result = windows_processes.run(
        environment(tmp_path), probes=Probes({"scheduled_tasks": tasks})
    )
    assert result.raw["broken_tasks"] == [
        {"task_path": "\\Vendor\\Sync", "execute": missing}
    ]
    assert any(item.kind == "scheduled_task_missing_exe" for item in result.findings)
    failed = windows_processes.run(
        environment(tmp_path), probes=Probes({"scheduled_tasks": ProbeError("denied")})
    )
    assert failed.raw["broken_tasks"] is None
    assert not any("scheduled task binaries" in line for line in failed.clean)


def test_unquoted_startup_commands_with_spaces(tmp_path: Path) -> None:
    present = tmp_path / "Vendor Suite" / "App.exe"
    present.parent.mkdir()
    present.write_bytes(b"")
    missing = tmp_path / "Vendor Missing" / "Missing App.exe"
    quoted = tmp_path / "Quoted Suite" / "Quoted App.exe"
    quoted.parent.mkdir()
    quoted.write_bytes(b"")
    values = {
        ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"): {
            "Present": f"{present} --startup",
            "Missing": f"{missing} --startup",
            "Quoted": f'"{quoted}" --startup',
        }
    }
    result = windows_processes.run(environment(tmp_path), probes=Probes(values=values))
    items = {item["name"]: item for item in result.raw["startup_items"]}
    assert items["Present"]["exists"] is True
    assert items["Quoted"]["exists"] is True
    assert items["Missing"]["exists"] is False
    finding = next(
        item for item in result.findings if item.kind == "startup_missing_binary"
    )
    assert finding.confidence == "low"
    assert str(missing) in finding.evidence


class RegistryProbes(Probes):
    def __init__(self, approved_error=None, run_error=None):
        super().__init__()
        self.approved_error = approved_error
        self.run_error = run_error

    def registry_values(self, hive, path):
        if path == windows_processes.APPROVED_KEY and self.approved_error:
            raise self.approved_error
        if path.endswith("CurrentVersion\\Run"):
            if self.run_error:
                raise self.run_error
            return {"App": "C:\\Missing\\App.exe"}
        return {}


def test_missing_run_keys_are_normal() -> None:
    result = windows_processes.run(
        environment(Path("C:\\Users\\test")),
        probes=RegistryProbes(RegistryMissing("missing"), RegistryMissing("missing")),
    )
    assert result.raw["startup_items"] == []
    assert not any("CurrentVersion\\Run" in line for line in result.blocked)


def test_unreadable_startup_approval_blocks_and_nulls_enabled() -> None:
    result = windows_processes.run(
        environment(Path("C:\\Users\\test")),
        probes=RegistryProbes(approved_error=ProbeError("denied")),
    )
    assert any("StartupApproved" in line for line in result.blocked)
    assert result.raw["startup_items"][0]["enabled"] is None


def test_wsl_advice_uses_experimental_section(tmp_path: Path) -> None:
    result = windows_processes.run(environment(tmp_path), probes=Probes())
    finding = next(item for item in result.findings if item.kind == "wslconfig_missing")
    assert "[experimental] autoMemoryReclaim=gradual" in finding.action_on_approval
