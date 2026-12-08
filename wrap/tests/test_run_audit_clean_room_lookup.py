import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_launch_chain_successor import find_posix_shell_executable

AUDIT_SCRIPT = Path(__file__).parent / "run-audit.sh"

# Stands in for the umbrella helper: reaching it is the proof the lookup worked.
STUB_LIBRARY = (
    "clean_room_require_outside_home() {\n"
    '\techo "REACHED-SHARED-HELPER" >&2\n'
    "\texit 77\n"
    "}\n"
)

NO_COMMAND_RESULT = "#!/bin/sh\nexit 0\n"

SHELL = find_posix_shell_executable()


def build_wrap_tests_directory(skill_parent: Path) -> Path:
    tests_directory = skill_parent / "wrap" / "tests"
    tests_directory.mkdir(parents=True)
    shutil.copy(AUDIT_SCRIPT, tests_directory / "run-audit.sh")
    return tests_directory


def run_clean_room(tests_directory: Path, flag: str, tmp_path: Path):
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    sentinel = fake_bin / "claude"
    sentinel.write_text(NO_COMMAND_RESULT, encoding="utf-8", newline="\n")
    sentinel.chmod(0o755)
    environment = dict(os.environ)
    environment["PATH"] = str(fake_bin) + os.pathsep + environment["PATH"]
    return subprocess.run(
        [SHELL, "run-audit.sh", flag, "-o", str(tmp_path / "out")],
        cwd=tests_directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.skipif(SHELL is None, reason="no POSIX shell available")
@pytest.mark.parametrize("flag", ["-c", "-C"])
def test_umbrella_layout_reaches_shared_helper(tmp_path, flag):
    umbrella = tmp_path / "umbrella"
    (umbrella / "scripts").mkdir(parents=True)
    (umbrella / "scripts" / "clean-room.sh").write_text(
        STUB_LIBRARY, encoding="utf-8", newline="\n"
    )
    tests_directory = build_wrap_tests_directory(umbrella / "completion-discipline")
    result = run_clean_room(tests_directory, flag, tmp_path)
    assert "REACHED-SHARED-HELPER" in result.stderr, result.stderr
    assert result.returncode == 77


@pytest.mark.skipif(SHELL is None, reason="no POSIX shell available")
@pytest.mark.parametrize("flag", ["-c", "-C"])
def test_standalone_copy_explains_missing_helper(tmp_path, flag):
    tests_directory = build_wrap_tests_directory(tmp_path / "installed-skills")
    result = run_clean_room(tests_directory, flag, tmp_path)
    assert result.returncode == 2
    assert "skills-dev" in result.stderr
    assert "umbrella" in result.stderr
