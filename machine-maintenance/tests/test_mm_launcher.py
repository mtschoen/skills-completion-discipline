from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
LAUNCHER = SCRIPTS_DIR / "mm.ps1"
PROCESS_TIMEOUT = 90


def _write_tool(directory: Path, name: str, source: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    program = directory / f"{name}-program.py"
    program.write_text(source, encoding="utf-8")
    if os.name == "nt":
        tool = directory / f"{name}.cmd"
        tool.write_text(
            f'@echo off\r\n"{sys.executable}" "{program}" %*\r\n', encoding="utf-8"
        )
    else:
        tool = directory / name
        tool.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{program}" "$@"\n',
            encoding="utf-8",
        )
        tool.chmod(0o755)
    return tool


# Stand-ins relay through subprocess.call rather than os.execv: on Windows
# os.execv spawns a detached child and exits the parent with status 0 at once.
def _write_real_python(directory: Path, name: str = "python") -> Path:
    """Copy this interpreter's launcher as a real executable.

    PowerShell passes arguments to a .cmd or .bat shim with legacy quoting, which
    drops empty strings and lets cmd treat characters such as > as redirection.
    Only a real executable receives raw arguments exactly as a launcher would pass
    them to an installed interpreter.
    """
    directory.mkdir(parents=True, exist_ok=True)
    executable = directory / f"{name}.exe"
    shutil.copy2(sys.executable, executable)
    configuration = Path(sys.prefix) / "pyvenv.cfg"
    if configuration.exists():
        shutil.copy2(configuration, directory / "pyvenv.cfg")
    return executable


def _supported_python(directory: Path) -> Path:
    if os.name == "nt":
        return _write_real_python(directory)
    return _write_tool(directory, "python", _python_source(True))


def _python_source(version_is_supported: bool) -> str:
    return (
        "import subprocess, sys\n"
        "if sys.argv[1] == '-c':\n"
        f"    raise SystemExit({0 if version_is_supported else 1})\n"
        "raise SystemExit(subprocess.call([sys.executable, *sys.argv[1:]]))\n"
    )


def _fixture(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    launcher = scripts / "mm.ps1"
    launcher.write_bytes(LAUNCHER.read_bytes())
    capture = tmp_path / "arguments.json"
    (scripts / "mm.py").write_text(
        "import json, os, sys\n"
        "with open(os.environ['MM_LAUNCHER_CAPTURE'], 'w', encoding='utf-8') as stream:\n"
        "    json.dump(sys.argv[1:], stream)\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )
    environment = {
        **os.environ,
        "PATH": str(tmp_path / "bin"),
        "LOCALAPPDATA": str(tmp_path / "local"),
        "MM_LAUNCHER_CAPTURE": str(capture),
    }
    return launcher, capture, environment


def _run(
    launcher: Path, environment: dict[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if shell is None:
        pytest.skip("PowerShell is required to exercise the launcher process")
    dotnet = shutil.which("dotnet")
    if dotnet and os.name != "nt":
        environment["PATH"] += os.pathsep + str(Path(dotnet).parent)
    return subprocess.run(
        [
            shell,
            "-NoProfile",
            "-File",
            str(launcher),
            *(
                arguments
                or (
                    "audit",
                    "-OutputDir",
                    "path with spaces",
                    "--sections",
                    "disk,repos",
                )
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env=environment,
        cwd=launcher.parent.parent,
    )


@pytest.mark.parametrize("discovery", ["python", "py", "uv", "install"])
def test_launcher_discovers_a_supported_python_and_passes_arguments_through(
    tmp_path: Path, discovery: str
) -> None:
    launcher, capture, environment = _fixture(tmp_path)
    bin_dir = tmp_path / "bin"
    if discovery == "python":
        _supported_python(bin_dir)
    elif discovery == "py":
        _write_tool(bin_dir, "python", _python_source(False))
        _write_tool(
            bin_dir,
            "py",
            "import subprocess, sys\n"
            "assert sys.argv[1] == '-3'\n"
            "if sys.argv[2] == '-c':\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(subprocess.call([sys.executable, *sys.argv[2:]]))\n",
        )
    elif discovery == "uv":
        interpreter = _supported_python(tmp_path / "uv-python")
        uv_source = (
            "import sys\n"
            "assert sys.argv[1:] == ['python', 'find', '>=3.9']\n"
            f"print({str(interpreter)!r})\n"
        )
        if os.name == "nt":
            # A real uv.exe stand-in: the copied interpreter runs the script named
            # "python" in the working directory, so the script name takes the place
            # of argv[0] and uv's own arguments follow it.
            windows_source = uv_source.replace(
                "assert sys.argv[1:] == ['python', 'find', '>=3.9']",
                "assert sys.argv == ['python', 'find', '>=3.9']",
            )
            (tmp_path / "python").write_text(windows_source, encoding="utf-8")
            _write_real_python(bin_dir, "uv")
        else:
            _write_tool(bin_dir, "uv", uv_source)
    else:
        install = tmp_path / "local" / "Programs" / "Python" / "Python312" / "bin"
        _supported_python(install if os.name != "nt" else install.parent)

    result = _run(launcher, environment)

    assert result.returncode == 7, result.stdout + result.stderr
    assert json.loads(capture.read_text(encoding="utf-8")) == [
        "audit",
        "-OutputDir",
        "path with spaces",
        "--sections",
        "disk,repos",
    ]


def test_launcher_streams_output_and_returns_python_exit_code(tmp_path: Path) -> None:
    launcher, capture, environment = _fixture(tmp_path)
    _supported_python(tmp_path / "bin")
    (launcher.parent / "mm.py").write_text(
        "import sys\n"
        "print('python stdout')\n"
        "print('python stderr', file=sys.stderr)\n"
        "raise SystemExit(3)\n",
        encoding="utf-8",
    )

    result = _run(launcher, environment)

    assert result.returncode == 3
    assert result.stdout == "python stdout\n"
    assert result.stderr == "python stderr\n"
    assert not capture.exists()


def test_launcher_forwards_raw_arguments_without_powershell_binding(
    tmp_path: Path,
) -> None:
    launcher, capture, environment = _fixture(tmp_path)
    _supported_python(tmp_path / "bin")
    arguments = ("audit", "--", "two words", "", "-leading", "-Verbose")

    result = _run(launcher, environment, *arguments)

    assert result.returncode == 7
    assert json.loads(capture.read_text(encoding="utf-8")) == list(arguments)


@pytest.mark.parametrize("failure", ["stderr", "old-version"])
def test_launcher_discovery_failure_falls_through_to_py(
    tmp_path: Path, failure: str
) -> None:
    launcher, capture, environment = _fixture(tmp_path)
    python_source = _python_source(failure != "old-version")
    if failure == "stderr":
        python_source = python_source.replace(
            "if sys.argv[1] == '-c':",
            "if sys.argv[1] == '-c':\n"
            "    print('Python was not found', file=sys.stderr)\n"
            "    raise SystemExit(9009)\n"
            "if False:",
        )
    _write_tool(tmp_path / "bin", "python", python_source)
    if failure == "stderr":
        launcher.write_text(
            "$PSNativeCommandUseErrorActionPreference = $true\n"
            + launcher.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    _write_tool(
        tmp_path / "bin",
        "py",
        "import subprocess, sys\n"
        "assert sys.argv[1] == '-3'\n"
        "if sys.argv[2] == '-c':\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(subprocess.call([sys.executable, *sys.argv[2:]]))\n",
    )

    result = _run(launcher, environment)

    assert result.returncode == 7
    assert capture.exists()
    assert "Python was not found" not in result.stderr


def test_launcher_reports_every_discovery_option_when_python_is_missing(
    tmp_path: Path,
) -> None:
    launcher, capture, environment = _fixture(tmp_path)
    bin_dir = tmp_path / "bin"
    _write_tool(bin_dir, "python", _python_source(False))
    _write_tool(bin_dir, "py", "raise SystemExit(1)\n")
    _write_tool(bin_dir, "uv", "raise SystemExit(1)\n")

    result = _run(launcher, environment)

    assert result.returncode == 1
    assert not capture.exists()
    message = result.stdout + result.stderr
    assert "Python 3.9 or newer" in message
    for option in ("python", "py -3", "uv", "Programs"):
        assert option in message
