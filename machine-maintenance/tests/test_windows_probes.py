from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm.osprobes import win
from mm.proc import ProcResult

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
NATIVE_MODULES = ("ctypes", "winreg")
PROCESS_TIMEOUT = 60


def test_windows_modules_do_not_eagerly_import_native_modules() -> None:
    """Importing every Windows module must not load a native module.

    A fresh interpreter answers this, and only what the imports add counts: on
    real Windows the interpreter itself already holds winreg at startup, which
    a ``sys.modules`` check in the test process would blame on the code.
    """
    sections = (SCRIPTS_DIR / "mm" / "sections").glob("windows_*.py")
    names = [
        "mm.osprobes.win",
        *sorted(f"mm.sections.{path.stem}" for path in sections),
    ]
    program = (
        "import sys\n"
        f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
        "before = set(sys.modules)\n"
        + "".join(f"import {name}\n" for name in names)
        + f"print(*sorted(set({NATIVE_MODULES!r}) & (set(sys.modules) - before)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", program],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [], result.stdout


def test_powershell_probe_uses_fixed_noninteractive_command() -> None:
    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        return ProcResult(argv=argv, exit_code=0, stdout=json.dumps([{"Name": "ok"}]))

    probes = win.WindowsProbes(runner=runner)
    assert probes.query("processes") == [{"Name": "ok"}]
    argv, options = calls[0]
    assert argv[:4] == ("powershell.exe", "-NoProfile", "-NonInteractive", "-Command")
    assert argv[4] == win.PROBE_SCRIPTS["processes"]
    assert options["timeout"] == 15


@pytest.mark.parametrize(
    "result",
    [
        ProcResult(argv=("x",), exit_code=1, stderr="denied"),
        ProcResult(argv=("x",), exit_code=-1, timed_out=True, error="timeout"),
        ProcResult(argv=("x",), exit_code=0, stdout="not-json"),
    ],
)
def test_failed_probe_raises_instead_of_returning_empty_success(result) -> None:
    probes = win.WindowsProbes(runner=lambda *args, **kwargs: result)
    with pytest.raises(win.ProbeError):
        probes.query("processes")


def test_registry_import_is_lazy_and_value_kind_is_preserved(monkeypatch) -> None:
    class FakeWinreg:
        HKEY_CURRENT_USER = 1
        HKEY_LOCAL_MACHINE = 2
        REG_EXPAND_SZ = 2

        @staticmethod
        def OpenKey(hive, path):
            class Key:
                def __enter__(self):
                    return (hive, path)

                def __exit__(self, *arguments):
                    return None

            return Key()

        @staticmethod
        def QueryValueEx(key, name):
            return "C:\\Tools;%USERPROFILE%\\bin", 2

    monkeypatch.setattr(win, "_import_winreg", lambda: FakeWinreg)
    probes = win.WindowsProbes()
    value = probes.registry_value("HKCU", "Environment", "Path")
    assert value == ("C:\\Tools;%USERPROFILE%\\bin", "ExpandString")


@pytest.mark.parametrize("name", ["processes", "events", "pnp_devices"])
def test_empty_stdout_is_an_empty_array_result(name: str) -> None:
    probes = win.WindowsProbes(
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=0, stdout="")
    )
    assert probes.query(name) == []


@pytest.mark.parametrize("name", ["defender", "w32time_service"])
def test_empty_stdout_is_a_failed_singleton_probe(name: str) -> None:
    probes = win.WindowsProbes(
        runner=lambda argv, **kwargs: ProcResult(argv=argv, exit_code=0, stdout="")
    )
    with pytest.raises(win.ProbeError):
        probes.query(name)


def test_probe_scripts_pin_utf8_enums_and_event_error_contract() -> None:
    assert all(
        script.startswith(win.POWERSHELL_PREFIX)
        for script in win.PROBE_SCRIPTS.values()
    )
    assert "UTF8Encoding]::new($false)" in win.POWERSHELL_PREFIX
    assert "[string]$_.State" in win.PROBE_SCRIPTS["scheduled_tasks"]
    # Windows PowerShell omits Execute when it serializes a whole action.
    assert "$_.Execute" in win.PROBE_SCRIPTS["scheduled_tasks"]
    assert "[string]$_.Status" in win.PROBE_SCRIPTS["w32time_service"]
    assert "[string]$_.StartType" in win.PROBE_SCRIPTS["w32time_service"]
    assert "NoMatchingEventsFound" in win.PROBE_SCRIPTS["events"]
    assert "catch" in win.PROBE_SCRIPTS["events"]
    assert "throw" in win.PROBE_SCRIPTS["events"]


class MissingRegistry:
    HKEY_CURRENT_USER = 1
    HKEY_LOCAL_MACHINE = 2

    @staticmethod
    def OpenKey(hive, path):
        raise FileNotFoundError(2, "missing")


@pytest.mark.parametrize("method", ["registry_value", "registry_values"])
def test_missing_registry_is_distinct_from_unreadable(method: str) -> None:
    probes = win.WindowsProbes(registry=MissingRegistry)
    arguments = ("HKCU", "Environment") + (
        ("Path",) if method == "registry_value" else ()
    )
    with pytest.raises(win.RegistryMissing):
        getattr(probes, method)(*arguments)


def test_elevation_failure_is_not_elevated(monkeypatch) -> None:
    monkeypatch.setattr(
        win, "_is_admin_native", lambda: (_ for _ in ()).throw(OSError("no"))
    )
    assert win.WindowsProbes().is_elevated() is False
