"""A stand-in command-line tool that runs on the host operating system.

A test that needs a command on ``PATH`` to answer a fixed way writes it here
instead of hand-writing a ``#!/bin/sh`` file. Windows never runs an
extensionless shell script, so the same stub is a ``.cmd`` batch file there and
a ``/bin/sh`` script elsewhere. Both print the same lines, exit with the same
status and append the same argument line to an optional log.
"""

from __future__ import annotations

import shlex
import sys
from collections.abc import Sequence
from pathlib import Path

# Characters cmd.exe would reparse inside an ``echo`` line. A stub line that
# carries one is refused so the batch and shell stubs can never diverge.
CMD_ACTIVE_CHARACTERS = '&|<>^%"!\n\r'


def stub_filename(name: str) -> str:
    """The file name a stub called ``name`` gets on this host."""
    if sys.platform == "win32" and not Path(name).suffix:
        return f"{name}.cmd"
    return name


def _batch_text(
    stdout_lines: Sequence[str],
    stderr_lines: Sequence[str],
    exit_code: int,
    log: Path | None,
) -> str:
    rows = ["@echo off"]
    if log is not None:
        rows.append(f'echo %*>>"{log}"')
    rows += [f"echo {line}" if line else "echo." for line in stdout_lines]
    rows += [f"echo {line} 1>&2" if line else "echo. 1>&2" for line in stderr_lines]
    rows.append(f"exit /b {exit_code}")
    return "\r\n".join(rows) + "\r\n"


def _shell_text(
    stdout_lines: Sequence[str],
    stderr_lines: Sequence[str],
    exit_code: int,
    log: Path | None,
) -> str:
    rows = ["#!/bin/sh"]
    if log is not None:
        rows.append(f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}")
    rows += [f"printf '%s\\n' {shlex.quote(line)}" for line in stdout_lines]
    rows += [f"printf '%s\\n' {shlex.quote(line)} >&2" for line in stderr_lines]
    rows.append(f"exit {exit_code}")
    return "\n".join(rows) + "\n"


def write_stub_tool(
    bin_dir: Path,
    name: str,
    *,
    stdout_lines: Sequence[str] = (),
    stderr_lines: Sequence[str] = (),
    exit_code: int = 0,
    log: Path | None = None,
) -> Path:
    """Write the stub into ``bin_dir`` and return its path.

    ``name`` is the command as a caller types it. It gains ``.cmd`` on Windows
    unless it already carries a suffix, which is kept so a test can name a
    batch shim such as ``tool.cmd`` on either host.
    """
    for line in (*stdout_lines, *stderr_lines):
        if any(character in line for character in CMD_ACTIVE_CHARACTERS):
            raise ValueError(f"a cmd stub cannot print {line!r}")
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / stub_filename(name)
    if sys.platform == "win32":
        text = _batch_text(stdout_lines, stderr_lines, exit_code, log)
        stub.write_bytes(text.encode("utf-8"))
    else:
        text = _shell_text(stdout_lines, stderr_lines, exit_code, log)
        stub.write_text(text, encoding="utf-8")
        stub.chmod(0o755)
    return stub
