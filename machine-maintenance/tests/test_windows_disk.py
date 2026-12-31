from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm import locations
from mm.findings import Finding
from mm.measure import TreeMeasure
from mm.osprobes.win import ProbeError, RegistryMissing
from mm.proc import ProcResult
from mm.sections import SectionResult, merge_results, windows_disk, windows_temp

TEST_USER = "test"
DEFAULT_HOME = f"C:\\Users\\{TEST_USER}"


def environment(home=DEFAULT_HOME):
    return locations.Environment(
        "windows",
        home,
        {
            "USERPROFILE": home,
            "LOCALAPPDATA": home + "\\AppData\\Local",
            "APPDATA": home + "\\AppData\\Roaming",
            "ProgramFiles": "C:\\Program Files",
        },
    )


def measured(size=0):
    return TreeMeasure(
        path="",
        exists=True,
        size_bytes=size,
        file_count=1,
        newest_mtime="2026-01-01T00:00:00Z",
        truncated=False,
        error=None,
    )


class Probes:
    def __init__(self, dism):
        self.dism = dism

    def is_elevated(self):
        return True

    def command(self, argv, timeout=15):
        return self.dism

    def query(self, name):
        return []

    def registry_values(self, hive, path):
        return {}


def run_disk(dism):
    return windows_disk.run(
        environment(),
        probes=Probes(dism),
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=1),
        measure=lambda path, **kwargs: measured(),
        directory_exists=lambda path: False,
        file_exists=lambda path: False,
        list_dir=lambda path: [],
    )


@pytest.mark.parametrize(
    ("stdout", "category", "raw"),
    [
        ("Component Store Cleanup Recommended : No", "clean", False),
        ("Component Store Cleanup Recommended : Yes", "finding", True),
        ("", "blocked", None),
        ("Bereinigung empfohlen: Nein", "blocked", None),
    ],
)
def test_dism_requires_recognized_output(stdout, category, raw) -> None:
    result = run_disk(ProcResult(argv=("dism.exe",), exit_code=0, stdout=stdout))
    assert result.raw["dism_cleanup_recommended"] is raw
    if category == "clean":
        assert "WinSxS component store analyze clean" in result.clean
    elif category == "finding":
        assert [item.kind for item in result.findings] == ["dism_component_store"]
    else:
        assert any("DISM AnalyzeComponentStore" in line for line in result.blocked)


@pytest.mark.parametrize(
    "dism",
    [
        ProcResult(argv=("dism.exe",), exit_code=1, stderr="failed"),
        ProcResult(argv=("dism.exe",), exit_code=-1, timed_out=True, error="timeout"),
    ],
)
def test_dism_failure_is_blocked(dism) -> None:
    result = run_disk(dism)
    assert result.raw["dism_cleanup_recommended"] is None
    assert any("DISM AnalyzeComponentStore" in line for line in result.blocked)
    assert "WinSxS component store analyze clean" not in result.clean


class StorageProbes(Probes):
    def __init__(self, error):
        super().__init__(ProcResult(argv=(), exit_code=1))
        self.error = error

    def registry_values(self, hive, path):
        raise self.error


def test_missing_storage_policy_is_absent_not_blocked() -> None:
    result = windows_disk._storage_sense(StorageProbes(RegistryMissing("missing")))
    assert result.raw["storage_sense"] == {
        "present": False,
        "enabled": False,
        "temp_cleanup": False,
    }
    assert result.blocked == ()


def test_unreadable_storage_policy_is_blocked_with_null_fields() -> None:
    result = windows_disk._storage_sense(StorageProbes(ProbeError("denied")))
    assert result.raw["storage_sense"] == {
        "present": None,
        "enabled": None,
        "temp_cleanup": None,
    }
    assert result.blocked


class Entry:
    def __init__(self, path, *, directory=False, stat_error=False):
        self.path = path
        self.name = path.rsplit("\\", 1)[-1]
        self.directory = directory
        self.stat_error = stat_error

    def is_dir(self):
        return self.directory

    def is_file(self):
        return not self.directory

    def stat(self):
        if self.stat_error:
            raise OSError("denied")

        class Info:
            st_size = 10
            st_mtime = 0

        return Info()


def test_unity_editors_fill_raw_census() -> None:
    root = "C:\\Program Files\\Unity\\Hub\\Editor"
    children = [
        Entry(f"{root}\\{version}", directory=True)
        for version in ("2022", "2023", "2024")
    ]
    result = windows_disk.run(
        environment(),
        probes=Probes(ProcResult(argv=(), exit_code=1)),
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=1),
        measure=lambda path, **kwargs: measured(4 * 1024**3),
        directory_exists=lambda path: path == root,
        file_exists=lambda path: False,
        list_dir=lambda path: children if path == root else [],
        skip_elevated=True,
    )
    assert [row["version"] for row in result.raw["unity_editors"]] == [
        "2022",
        "2023",
        "2024",
    ]
    assert all(row["bytes"] == 4 * 1024**3 for row in result.raw["unity_editors"])


def test_vhdx_stat_failure_is_blocked_not_an_abort() -> None:
    env = environment()
    local = env.variables["LOCALAPPDATA"]
    vhdx = Entry(local + "\\Docker\\disk.vhdx", stat_error=True)
    result = windows_disk._vhdx(
        env,
        lambda path: path.endswith("Docker"),
        lambda path: [vhdx],
        lambda path: True,
    )
    assert result.raw["vhdx_files"] == []
    assert result.blocked and "disk.vhdx" in result.blocked[0]


def test_cache_targets_come_from_resolver_and_raw_census() -> None:
    env = environment()
    cache = env.variables["LOCALAPPDATA"] + "\\uv\\cache"

    def exists(path):
        return path == cache

    result = windows_disk.run(
        env,
        probes=Probes(ProcResult(argv=(), exit_code=1)),
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=1),
        measure=lambda path, **kwargs: measured(200 * 1024 * 1024),
        directory_exists=exists,
        file_exists=lambda path: False,
        list_dir=lambda path: [],
        skip_elevated=True,
    )
    entry = next(item for item in result.raw["caches"] if item["path"] == cache)
    assert entry["bytes"] == 200 * 1024 * 1024
    finding = next(item for item in result.findings if item.kind == "cache_uv")
    assert finding.path == cache
    assert "source: table" in finding.evidence


class VolumeProbes(Probes):
    """Reports Get-Volume rows the way ConvertTo-Json writes them."""

    def __init__(self, volumes):
        super().__init__(ProcResult(argv=(), exit_code=1))
        self.volumes = volumes

    def query(self, name):
        return self.volumes if name == "volumes" else []


@pytest.mark.parametrize(
    ("fixed", "removable"),
    [(3, 2), ("Fixed", "Removable")],
    ids=["numeric", "named"],
)
def test_other_drives_scan_every_fixed_drive_except_c(fixed, removable) -> None:
    """ConvertTo-Json writes DriveType as 3 for a fixed drive, never the name."""
    volumes = [
        {"DriveLetter": "C", "DriveType": fixed},
        {"DriveLetter": "D", "DriveType": fixed},
        {"DriveLetter": "E", "DriveType": removable},
    ]
    listed = []

    def list_dir(path):
        listed.append(path)
        return [Entry(path + "model-cache", directory=True)] if path == "D:\\" else []

    result = windows_disk.run(
        environment(),
        probes=VolumeProbes(volumes),
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=1),
        measure=lambda path, **kwargs: measured(1024),
        directory_exists=lambda path: False,
        file_exists=lambda path: False,
        list_dir=list_dir,
        skip_elevated=True,
    )
    assert listed == ["D:\\"]
    assert [row["path"] for row in result.raw["other_drives"]] == ["D:\\model-cache"]


def test_merge_results_preserves_order_and_does_not_mutate_inputs() -> None:
    finding_a = Finding(
        kind="a",
        what="a",
        evidence="a",
        recommendation="delete",
        rationale="a",
        action_on_approval="a",
        section="disk",
        os="windows",
    )
    finding_b = Finding(
        kind="b",
        what="b",
        evidence="b",
        recommendation="delete",
        rationale="b",
        action_on_approval="b",
        section="disk",
        os="windows",
    )
    raw_first: dict[str, object] = {"first": 1}
    raw_second: dict[str, object] = {"second": 2}
    part_a = SectionResult((finding_a,), ("clean-a",), ("blocked-a",), raw_first)
    part_b = SectionResult((finding_b,), ("clean-b",), ("blocked-b",), raw_second)

    merged = merge_results([part_a, part_b], raw={"extra": 3})

    assert merged.findings == (finding_a, finding_b)
    assert merged.clean == ("clean-a", "clean-b")
    assert merged.blocked == ("blocked-a", "blocked-b")
    assert merged.raw == {"first": 1, "second": 2, "extra": 3}
    assert raw_first == {"first": 1}
    assert raw_second == {"second": 2}


def test_windows_temp_probe_reports_opencode_and_pytest_findings() -> None:
    env = environment()
    temp = env.variables["LOCALAPPDATA"] + "\\Temp"
    opencode = f"{temp}\\opencode"
    pytest_dir = f"{temp}\\pytest-of-test"
    children = [Entry(opencode, directory=True), Entry(pytest_dir, directory=True)]

    def measure(path, **kwargs):
        if path == opencode:
            return measured(120 * 1024 * 1024)
        return measured(60 * 1024 * 1024)

    result = windows_temp.probe(
        env,
        measure=measure,
        directory_exists=lambda path: path == temp,
        list_dir=lambda path: children if path == temp else [],
    )

    assert [f.kind for f in result.findings] == [
        "temp_opencode_diag",
        "temp_pytest_dirs",
    ]
    assert result.blocked == ()
    assert [row["name"] for row in result.raw["temp_children"]] == ["opencode"]


def test_windows_temp_probe_enumeration_failure_is_blocked() -> None:
    env = environment()
    temp = env.variables["LOCALAPPDATA"] + "\\Temp"

    def fail_list(path):
        raise OSError("access denied")

    result = windows_temp.probe(
        env,
        measure=lambda path, **kwargs: measured(),
        directory_exists=lambda path: path == temp,
        list_dir=fail_list,
    )

    assert result.findings == ()
    assert result.raw == {"temp_children": []}
    assert result.blocked and "Could not enumerate" in result.blocked[0]
