"""The shared stand-in tool answers the same way as a shell script and a batch file."""

from __future__ import annotations

from pathlib import Path

import pytest
import stubtools
from mm import proc
from stubtools import write_stub_tool


def test_stub_prints_both_streams_and_exits_with_its_status(tmp_path: Path) -> None:
    write_stub_tool(
        tmp_path,
        "answer",
        stdout_lines=["first line", "", "last line"],
        stderr_lines=["a complaint"],
        exit_code=3,
    )
    result = proc.run_bounded(["answer"], env={"PATH": str(tmp_path)})
    assert result.exit_code == 3
    assert result.stdout.splitlines() == ["first line", "", "last line"]
    assert result.stderr.strip() == "a complaint"


def test_stub_logs_one_line_of_arguments_per_call(tmp_path: Path) -> None:
    log = tmp_path / "calls.log"
    write_stub_tool(tmp_path, "recorder", log=log)
    for arguments in (["cache", "dir"], ["cache", "purge"]):
        result = proc.run_bounded(["recorder", *arguments], env={"PATH": str(tmp_path)})
        assert result.ok, result.error
    assert log.read_text(encoding="utf-8").splitlines() == [
        "cache dir",
        "cache purge",
    ]


def test_an_explicit_suffix_is_kept_as_the_file_name(tmp_path: Path) -> None:
    stub = write_stub_tool(tmp_path, "shim.cmd")
    assert stub.name == "shim.cmd"
    assert proc.run_bounded(["shim.cmd"], env={"PATH": str(tmp_path)}).ok


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("line", ["a&b", "50%", "x|y", 'say "hi"'])
def test_a_line_cmd_would_reparse_is_refused_on_every_host(
    tmp_path: Path, platform: str, line: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stub that only the batch writer rejects would hide a divergence."""
    monkeypatch.setattr(stubtools.sys, "platform", platform)
    with pytest.raises(ValueError, match="cannot print"):
        write_stub_tool(tmp_path, "refused", stdout_lines=[line])
