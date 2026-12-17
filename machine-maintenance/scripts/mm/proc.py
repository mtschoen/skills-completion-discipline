"""Bounded subprocess runs for every probe in the Python package.

Every external call goes through :func:`run_bounded`, so no probe can hang an
audit and a tool that is missing, slow, or refused reports a failure instead
of an empty result. Callers treat a result whose :attr:`ProcResult.ok` is
false as blocked evidence, never as a clean check (design spec section 3).

Outputs are decoded as UTF-8 with replacement so a legacy console code page
cannot turn a probe answer into a crash.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

DEFAULT_TIMEOUT_SECONDS = 15.0

# cmd.exe reparses a batch shim's expanded command line, so an argument
# carrying one of these can run a second command (issue 104 item 6). Windows
# resolves npm, npx, pnpm and yarn to .cmd shims, so their arguments are kept
# inert data instead of being handed to a shim. Parentheses, apostrophes and
# backticks are deliberately absent: the first two appear in real Windows paths
# ("Program Files (x86)", "C:\Users\O'Brien"), and neither they nor the backtick
# is a cmd.exe metacharacter, so refusing them would reject legitimate targets.
CMD_METACHARACTERS = '&|<>^%"\n\r'
CMD_SHIM_SUFFIXES = (".cmd", ".bat")


@dataclass(frozen=True)
class ProcResult:
    """One bounded call's outcome. ``error`` non-empty means untrustworthy."""

    argv: tuple[str, ...]
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and not self.timed_out and self.exit_code == 0


def _refused(argv: Sequence[str], error: str) -> ProcResult:
    return ProcResult(argv=tuple(argv), exit_code=-1, error=error)


def _decode(raw: bytes | None) -> str:
    if not raw:
        return ""
    return raw.decode("utf-8", errors="replace")


def cmd_shim_violation(program: str, arguments: Sequence[str]) -> str:
    """Non-empty reason when a cmd shim would reparse one of the arguments."""
    if not program.lower().endswith(CMD_SHIM_SUFFIXES):
        return ""
    for argument in arguments:
        for character in argument:
            if character in CMD_METACHARACTERS:
                return (
                    f"cmd shim {program} refuses the metacharacter "
                    f"{character!r} in argument {argument!r}"
                )
    return ""


def run_bounded(
    argv: Sequence[str],
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    input_text: str | None = None,
) -> ProcResult:
    """Run one command with a hard timeout and no shell in between."""
    if not argv:
        return _refused(argv, "no command was given")
    arguments = tuple(str(part) for part in argv)
    variables = dict(env) if env is not None else None
    search_path = (
        variables.get("PATH", "") if variables is not None else os.environ.get("PATH")
    )
    resolved = shutil.which(arguments[0], path=search_path)
    if resolved is None:
        return _refused(arguments, f"{arguments[0]} was not found on PATH")
    violation = cmd_shim_violation(resolved, arguments[1:])
    if violation:
        return _refused(arguments, violation)
    try:
        completed = subprocess.run(
            [resolved, *arguments[1:]],
            capture_output=True,
            input=input_text.encode("utf-8") if input_text is not None else None,
            timeout=timeout,
            env=variables,
            cwd=cwd,
            check=False,
        )
    except subprocess.TimeoutExpired:
        # subprocess.run kills the child before raising, so nothing is left
        # running to outlive the audit.
        return ProcResult(
            argv=arguments,
            exit_code=-1,
            timed_out=True,
            error=f"timed out after {timeout:g}s",
        )
    except OSError as exc:
        return ProcResult(argv=arguments, exit_code=-1, error=f"spawn failed: {exc}")
    return ProcResult(
        argv=arguments,
        exit_code=completed.returncode,
        stdout=_decode(completed.stdout),
        stderr=_decode(completed.stderr),
    )
