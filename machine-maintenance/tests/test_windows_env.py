from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import locations
from mm.osprobes.win import ProbeError, RegistryMissing
from mm.proc import ProcResult
from mm.sections import windows_env

USER = "Environment"
MACHINE = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"


class Probes:
    def __init__(self, values=None):
        self.values = values or {}

    def registry_value(self, hive, path, name):
        value = self.values.get((hive, path, name))
        if isinstance(value, Exception):
            raise value
        if value is None:
            return None, "None"
        return value


def environment(home: Path):
    return locations.Environment(
        "windows",
        str(home),
        {**os.environ, "USERPROFILE": str(home), "PATH": "C:\\Live"},
    )


def runner(argv, **kwargs):
    return ProcResult(argv=argv, exit_code=1)


def test_path_kind_and_hygiene_findings(tmp_path: Path) -> None:
    live = tmp_path / "live"
    live.mkdir()
    values = {
        ("HKCU", USER, "Path"): (f"{live};{live};C:\\Missing", "String"),
        ("HKLM", MACHINE, "Path"): ("C:\\Machine", "ExpandString"),
        ("HKCU", USER, "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH"): ("true", "String"),
        ("HKLM", MACHINE, "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH"): ("false", "String"),
    }
    result = windows_env.run(
        environment(tmp_path), probes=Probes(values), runner=runner
    )
    kinds = {item.kind for item in result.findings}
    assert "path_user_kind_flattened" in kinds
    assert "path_user_hygiene" in kinds
    assert "dotnet_path_guard_user_missing" in kinds
    assert result.raw["user_path_entries"] == 3
    assert result.raw["user_dupe_entries"] == [str(live)]


def test_registry_failure_is_blocked_not_clean(tmp_path: Path) -> None:
    values = {
        ("HKCU", USER, "Path"): ProbeError("denied"),
        ("HKLM", MACHINE, "Path"): ("C:\\Machine", "ExpandString"),
    }
    result = windows_env.run(
        environment(tmp_path), probes=Probes(values), runner=runner
    )
    assert any(
        "Could not read HKCU Environment Path" in line for line in result.blocked
    )
    assert result.raw["user_path_kind"] == "Unknown"
    assert not any(
        "User Path registry value kind is ExpandString" in line for line in result.clean
    )


def test_unreadable_path_suppresses_scope_results_and_cross_claims(
    tmp_path: Path,
) -> None:
    values = {
        ("HKCU", USER, "Path"): ProbeError("denied"),
        ("HKLM", MACHINE, "Path"): ("C:\\Machine", "ExpandString"),
    }
    result = windows_env.run(
        environment(tmp_path), probes=Probes(values), runner=runner
    )
    assert not any(item.kind.startswith("path_user_") for item in result.findings)
    assert not any("User Path has no dead" in line for line in result.clean)
    for field in (
        "user_dead_entries",
        "user_dupe_entries",
        "user_cross_dupes",
        "live_extra_entries",
    ):
        assert result.raw[field] is None


def test_unreadable_guard_is_blocked_but_missing_guard_keeps_finding(
    tmp_path: Path,
) -> None:
    values = {("HKCU", USER, "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH"): ProbeError("denied")}
    result = windows_env.run(
        environment(tmp_path), probes=Probes(values), runner=runner
    )
    assert any("DOTNET_ADD_GLOBAL_TOOLS_TO_PATH" in line for line in result.blocked)
    assert not any(
        item.kind == "dotnet_path_guard_user_missing" for item in result.findings
    )
    missing = windows_env.run(
        environment(tmp_path),
        probes=Probes(
            {
                ("HKCU", USER, "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH"): RegistryMissing(
                    "missing"
                )
            }
        ),
        runner=runner,
    )
    assert any(
        item.kind == "dotnet_path_guard_user_missing" for item in missing.findings
    )


def test_git_safe_directory_failure_is_blocked(tmp_path: Path) -> None:
    def failed(argv, **kwargs):
        return ProcResult(argv=argv, exit_code=128, stderr="fatal")

    result = windows_env.run(environment(tmp_path), probes=Probes(), runner=failed)
    assert any("safe.directory" in line for line in result.blocked)
    assert result.raw["gitconfig_safe_dirs"] is None
