"""Bounded subprocess runs and capped tree sizing, the two fail-closed seams."""

from __future__ import annotations

import contextlib
import inspect
import itertools
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from mm import measure, proc
from stubtools import write_stub_tool


def test_run_bounded_captures_streams_and_status(tmp_path: Path) -> None:
    result = proc.run_bounded(
        [
            sys.executable,
            "-c",
            "import sys; print('out'); sys.stderr.write('err\\n'); sys.exit(3)",
        ],
        cwd=tmp_path,
    )
    assert result.exit_code == 3
    assert result.stdout.strip() == "out"
    assert result.stderr.strip() == "err"
    assert result.timed_out is False
    assert result.error == ""
    assert result.ok is False


def test_run_bounded_succeeds_on_exit_zero(tmp_path: Path) -> None:
    result = proc.run_bounded([sys.executable, "-c", "print('fine')"], cwd=tmp_path)
    assert result.ok is True
    assert result.stdout.strip() == "fine"


def test_run_bounded_reports_a_missing_tool_without_raising(tmp_path: Path) -> None:
    result = proc.run_bounded(
        ["no-such-tool-anywhere"], env={"PATH": str(tmp_path)}, cwd=tmp_path
    )
    assert result.exit_code == -1
    assert result.ok is False
    assert "no-such-tool-anywhere" in result.error
    assert "PATH" in result.error


def test_run_bounded_empty_environment_does_not_inherit_the_parent_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    write_stub_tool(bin_dir, "isolated-tool")
    monkeypatch.setenv("PATH", str(bin_dir))
    result = proc.run_bounded(["isolated-tool"], env={})
    assert result.ok is False
    assert "PATH" in result.error


def test_run_bounded_kills_a_call_that_exceeds_its_timeout(tmp_path: Path) -> None:
    started = time.monotonic()
    result = proc.run_bounded(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout=0.5,
        cwd=tmp_path,
    )
    assert result.timed_out is True
    assert result.ok is False
    assert "timed out" in result.error
    assert time.monotonic() - started < 20


def test_run_bounded_has_a_default_timeout() -> None:
    """Every bounded call carries a timeout, so nothing can hang a probe."""
    default = inspect.signature(proc.run_bounded).parameters["timeout"].default
    assert default == proc.DEFAULT_TIMEOUT_SECONDS
    assert default > 0


def test_cmd_shim_metacharacters_are_named() -> None:
    assert proc.cmd_shim_violation("npm.cmd", ["cache", "clean", "--force"]) == ""
    violation = proc.cmd_shim_violation("npm.cmd", ["cache", "clean", "a&b"])
    assert "&" in violation
    assert "npm.cmd" in violation
    for argument in ["a|b", "a>b", "a<b", "a^b", "%PATH%", 'a"b', "a\nb"]:
        assert proc.cmd_shim_violation("npm.cmd", [argument]) != "", argument
    # Real Windows paths carry parentheses and apostrophes; refusing them would
    # reject a legitimate target instead of an injection.
    assert (
        proc.cmd_shim_violation("npm.cmd", ["C:\\Program Files (x86)\\O'Brien"]) == ""
    )
    assert proc.cmd_shim_violation("/usr/bin/npm", ["a&b"]) == ""


def test_run_bounded_refuses_metacharacters_for_a_cmd_shim(tmp_path: Path) -> None:
    """The gate is wired into the launcher, proven with a .cmd stub on PATH."""
    bin_dir = tmp_path / "bin"
    marker = tmp_path / "ran.txt"
    write_stub_tool(bin_dir, "tool.cmd", log=marker)
    result = proc.run_bounded(
        ["tool.cmd", "cache", "clean", "a&b"],
        env={"PATH": str(bin_dir)},
        cwd=tmp_path,
    )
    assert result.ok is False
    assert result.exit_code == -1
    assert "metacharacter" in result.error
    assert not marker.exists(), "the shim ran despite the metacharacter gate"
    allowed = proc.run_bounded(
        ["tool.cmd", "cache", "clean"], env={"PATH": str(bin_dir)}, cwd=tmp_path
    )
    assert allowed.ok is True, allowed.error
    assert marker.read_text(encoding="utf-8").strip() == "cache clean"


def _tree(root: Path, files: int, size: int = 10) -> int:
    total = 0
    for index in range(files):
        target = root / f"sub-{index % 3}" / f"file-{index}.bin"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * size)
        total += size
    return total


def test_measure_tree_sums_files_and_reports_the_newest_mtime(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    expected = _tree(root, 5, size=1024)
    result = measure.measure_tree(root)
    assert result.exists is True
    assert result.size_bytes == expected
    assert result.file_count == 5
    assert result.error == ""
    assert result.truncated is False
    assert result.usable is True
    assert result.newest_mtime is not None
    assert result.newest_mtime.endswith("Z")
    parsed = datetime.fromisoformat(result.newest_mtime.replace("Z", "+00:00"))
    assert parsed.year >= 2020
    assert parsed.tzinfo is not None


def test_measure_tree_of_a_missing_path_measures_nothing(tmp_path: Path) -> None:
    result = measure.measure_tree(tmp_path / "absent")
    assert result.exists is False
    assert result.size_bytes == 0
    assert result.file_count == 0
    assert result.error == ""
    assert result.usable is True
    assert result.newest_mtime is None


def test_measure_tree_records_a_root_inspection_failure_as_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "locked" / "cache"
    original_exists = Path.exists

    def refuse_inspection(self: Path) -> bool:
        if self == target:
            raise PermissionError(13, "Permission denied", str(target))
        return original_exists(self)

    monkeypatch.setattr(Path, "exists", refuse_inspection)
    result = measure.measure_tree(target)
    assert result.exists is False
    assert result.usable is False
    assert "could not inspect" in result.error


def test_measure_tree_accepts_a_single_file(tmp_path: Path) -> None:
    target = tmp_path / "one.bin"
    target.write_bytes(b"x" * 4096)
    result = measure.measure_tree(target)
    assert result.exists is True
    assert result.size_bytes == 4096
    assert result.file_count == 1


def test_measure_tree_evaluates_recent_after_for_a_single_file(
    tmp_path: Path,
) -> None:
    target = tmp_path / "one.bin"
    data = b"x" * 128
    target.write_bytes(data)
    cutoff = 1_700_000_000
    os.utime(target, (cutoff + 10, cutoff + 10))
    recent = measure.measure_tree(target, recent_after=cutoff)
    assert recent.exists is True
    assert recent.file_count == 1
    assert recent.size_bytes == len(data)
    assert recent.newest_mtime is not None
    assert recent.recent is True

    os.utime(target, (cutoff, cutoff))
    assert measure.measure_tree(target, recent_after=cutoff).recent is True

    os.utime(target, (cutoff - 10, cutoff - 10))
    assert measure.measure_tree(target, recent_after=cutoff).recent is False

    assert measure.measure_tree(target, recent_after=None).recent is False


def test_measure_tree_does_not_follow_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x" * 4096)
    root = tmp_path / "cache"
    root.mkdir()
    (root / "real.bin").write_bytes(b"x" * 10)
    (root / "link.bin").symlink_to(outside)
    (root / "linked-dir").symlink_to(tmp_path)
    result = measure.measure_tree(root)
    assert result.size_bytes == 10
    assert result.file_count == 1
    assert result.error == ""


def test_measure_tree_does_not_follow_windows_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "junction").mkdir()
    (tmp_path / "junction" / "outside.bin").write_bytes(b"outside")
    (tmp_path / "inside.bin").write_bytes(b"in")
    real_scandir = os.scandir

    class WindowsEntry:
        """A junction is a directory, not a symlink, and carries its own tag."""

        def __init__(self, entry) -> None:
            self._entry = entry

        def __getattr__(self, name):
            return getattr(self._entry, name)

        def stat(self, *, follow_symlinks=True):
            info = self._entry.stat(follow_symlinks=follow_symlinks)
            tag = 0xA0000003 if self._entry.name == "junction" else 0
            return SimpleNamespace(
                st_size=info.st_size, st_mtime=info.st_mtime, st_reparse_tag=tag
            )

    @contextlib.contextmanager
    def windows_scandir(path):
        with real_scandir(path) as iterator:
            yield [WindowsEntry(entry) for entry in iterator]

    monkeypatch.setattr(measure.os, "scandir", windows_scandir)
    measured = measure.measure_tree(tmp_path)
    assert (measured.size_bytes, measured.file_count) == (2, 1)


def test_measure_tree_closes_the_directory_iterator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RecordingIterator:
        closed = False

        def __iter__(self):
            return iter(())

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> None:
            self.closed = True

    iterator = RecordingIterator()
    monkeypatch.setattr(measure.os, "scandir", lambda path: iterator)
    result = measure.measure_tree(tmp_path)
    assert result.error == ""
    assert iterator.closed is True


def test_measure_tree_stops_at_the_file_cap_and_marks_truncated(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    _tree(root, 12, size=1)
    result = measure.measure_tree(root, max_files=4, check_interval=1)
    assert result.truncated is True
    assert result.file_count <= 4
    assert result.usable is True, "a capped measure is a floor, not an error"


def test_measure_tree_stops_at_the_time_cap(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    _tree(root, 6, size=1)
    result = measure.measure_tree(
        root,
        timeout_seconds=5,
        check_interval=1,
        clock=itertools.count(0, 10).__next__,
    )
    assert result.truncated is True
    assert result.usable is True


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="needs POSIX directory permissions and a non-root caller",
)
def test_measure_tree_records_an_inspection_failure_as_an_error(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    inner = root / "locked"
    inner.mkdir(parents=True)
    (inner / "file.bin").write_bytes(b"x" * 10)
    inner.chmod(0o000)
    try:
        result = measure.measure_tree(root)
    finally:
        inner.chmod(0o755)
    assert result.error != ""
    assert result.usable is False, "a failed walk must not publish a size claim"


def test_measure_defaults_bound_the_walk() -> None:
    assert measure.DEFAULT_TIMEOUT_SECONDS > 0
    assert measure.DEFAULT_MAX_FILES > 0


def test_measure_tree_spawns_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sizing is a stdlib walk; it must not shell out to du or PowerShell."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("measure_tree spawned a subprocess")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    root = tmp_path / "cache"
    _tree(root, 3, size=10)
    result = measure.measure_tree(root)
    assert result.size_bytes == 30
    assert result.file_count == 3
