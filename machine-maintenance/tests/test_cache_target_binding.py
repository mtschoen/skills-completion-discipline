import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
MM_PY = SCRIPTS_DIR / "mm.py"
PROCESS_TIMEOUT = 120
SENTINEL = "sentinel.whl"

# kind: (tool, cache-location query, clean command) as cleanup binds them.
CACHE_TOOLS = {
    "cache_pip": ("pip", ("cache", "dir"), ("cache", "purge")),
    "cache_npm": ("npm", ("config", "get", "cache"), ("cache", "clean", "--force")),
    "cache_uv": ("uv", ("cache", "dir"), ("cache", "prune")),
}

# scenario: (outcome, cleanup exit status, substring of the logged reason)
EXPECTED = {
    "matching": ("executed", 0, ""),
    "reported-elsewhere": ("refused", 2, "not the approved"),
    "query-fails": ("refused", 2, "query exited 3"),
    "relative-approved-path": ("refused", 2, "not absolute"),
    "file-target": ("refused", 2, "not a directory"),
    "symlink-target": ("refused", 2, "symlink"),
}

# Reasons the two runners word differently for the same refused scenario.
RUNNER_REASONS = {("symlink-target", "pwsh"): "reparse point"}

SCENARIOS = list(EXPECTED)

RUNNERS = [
    pytest.param(
        "python",
        marks=pytest.mark.skipif(
            sys.platform == "win32",
            reason="Unix cleanup runs on Linux/macOS",
        ),
    ),
    "pwsh",
]


def _tool(name: str) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        pytest.skip(f"{name} not found on PATH")
    return resolved


def _write_stub(
    bin_dir: Path,
    tool: str,
    query: tuple[str, ...],
    clean: tuple[str, ...],
    reported: str,
    log: Path,
    sentinel: Path,
    query_exit: int = 0,
) -> None:
    """Fake one package manager: answer the query, record every invocation."""
    if sys.platform == "win32":
        query_args = " ".join(f'"{arg}"' for arg in query)
        clean_args = " ".join(f'"{arg}"' for arg in clean)
        failure = "echo stub: cache location unavailable 1>&2\r\n" if query_exit else ""
        script = (
            "@echo off\r\n"
            f'echo %*>> "{log}"\r\n'
            f'if "%*"=="{query_args}" (\r\n'
            f"{failure}"
            f"echo {reported}\r\n"
            f"exit /b {query_exit}\r\n"
            ")\r\n"
            f'if "%*"=="{clean_args}" del /q "{sentinel}"\r\n'
            "exit /b 0\r\n"
        )
        (bin_dir / f"{tool}.cmd").write_text(script, encoding="utf-8")
        return
    failure = ""
    if query_exit:
        failure = "        printf 'stub: cache location unavailable\\n' >&2\n"
    script = (
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
        'case "$*" in\n'
        f"    {shlex.quote(' '.join(query))})\n"
        f"{failure}"
        f"        printf '%s\\n' {shlex.quote(reported)}\n"
        f"        exit {query_exit}\n"
        "        ;;\n"
        f"    {shlex.quote(' '.join(clean))})\n"
        f"        rm -f {shlex.quote(str(sentinel))}\n"
        "        ;;\n"
        "esac\n"
        "exit 0\n"
    )
    stub = bin_dir / tool
    stub.write_text(script, encoding="utf-8")
    stub.chmod(0o755)


def _bin_dir(tmp_path: Path) -> Path:
    """Stub directory placed first on PATH so no real package manager runs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    return bin_dir


def _write_inert_stub(bin_dir: Path, tool: str) -> None:
    """Stand in for a tool this case must never reach, host copy included."""
    if sys.platform == "win32":
        (bin_dir / f"{tool}.cmd").write_text(
            "@echo off\r\n"
            f"echo {tool} must not run for this case: %* 1>&2\r\n"
            "exit /b 1\r\n",
            encoding="utf-8",
        )
        return
    stub = bin_dir / tool
    stub.write_text(
        "#!/bin/sh\n"
        f"printf '{tool} must not run for this case: %s\\n' \"$*\" >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)


def _make_directory_link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            check=True,
            capture_output=True,
            timeout=30,
        )
    else:
        link.symlink_to(target)


def _shadow_other_tools(bin_dir: Path, tool: str) -> None:
    for other in (entry[0] for entry in CACHE_TOOLS.values()):
        if other != tool and not any(
            (bin_dir / name).exists() for name in (other, f"{other}.cmd")
        ):
            _write_inert_stub(bin_dir, other)


def _prepare(tmp_path: Path, kind: str, scenario: str) -> dict:
    """Build an approved cache target, its stub tool, and the manifest item."""
    tool, query, clean = CACHE_TOOLS[kind]
    bin_dir = _bin_dir(tmp_path)
    approved = tmp_path / "cache" / tool
    approved.parent.mkdir(parents=True, exist_ok=True)
    elsewhere = tmp_path / "elsewhere" / tool
    elsewhere.mkdir(parents=True, exist_ok=True)
    (elsewhere / SENTINEL).write_bytes(b"x" * 4096)
    reported = str(approved)
    query_exit = 0
    if scenario == "file-target":
        approved.write_bytes(b"not a directory")
    elif scenario == "symlink-target":
        _make_directory_link(approved, elsewhere)
    else:
        approved.mkdir()
        (approved / SENTINEL).write_bytes(b"x" * 4096)
        if scenario == "reported-elsewhere":
            reported = str(elsewhere)
        elif scenario == "query-fails":
            query_exit = 3
    log = tmp_path / f"{tool}-invocations.log"
    _write_stub(
        bin_dir,
        tool,
        query,
        clean,
        reported,
        log,
        approved / SENTINEL,
        query_exit,
    )
    _shadow_other_tools(bin_dir, tool)
    path: Path | str = approved
    if scenario == "relative-approved-path":
        path = Path("cache") / tool
    return {
        "tool": tool,
        "clean": clean,
        "bin_dir": bin_dir,
        "approved": approved,
        "elsewhere": elsewhere,
        "log": log,
        "item": {
            "kind": kind,
            "what": f"{tool} cache",
            "path": str(path),
            "action": " ".join((tool, *clean)),
            "classification": "safe-mechanical",
            "precondition": "none",
        },
    }


def _environment(tmp_path: Path, bin_dir: Path) -> dict[str, str]:
    # Drop ambient cache configuration and put the stubs first on PATH, so the
    # run cannot reach a real package manager or a real cache.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PIP_", "UV_", "NPM_", "PNPM_", "npm_config"))
    }
    env.update(
        {
            "HOME": str(tmp_path),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "PATH": f"{bin_dir}{os.pathsep}{env.get('PATH', '')}",
        }
    )
    return env


def _run_cleanup(
    runner: str, items: list[dict], tmp_path: Path, bin_dir: Path, name: str
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / f"manifest-{name}.json"
    output = tmp_path / f"output-{name}"
    manifest.write_text(json.dumps(items), encoding="utf-8")
    command = (
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(output),
            "--execute",
        ]
        if runner == "python"
        else [
            _tool("pwsh"),
            "-NoProfile",
            "-File",
            str(SCRIPTS_DIR / "cleanup.ps1"),
            "-Manifest",
            str(manifest),
            "-OutputDir",
            str(output),
            "-Execute",
        ]
    )
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env=_environment(tmp_path, bin_dir),
        cwd=tmp_path,
    )
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    return result, [record for record in records if "outcome" in record]


def _invocations(log: Path) -> list[str]:
    if not log.exists():
        return []
    lines = [line for line in log.read_text(encoding="utf-8").splitlines() if line]
    if sys.platform == "win32":
        return [" ".join(shlex.split(line, posix=True)) for line in lines]
    return lines


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda value: f"{value}-issue-104")
def test_cleanup_binds_package_cache_to_approved_target(
    tmp_path: Path, runner: str, scenario: str
) -> None:
    case = _prepare(tmp_path, "cache_pip", scenario)
    result, records = _run_cleanup(
        runner, [case["item"]], tmp_path, case["bin_dir"], scenario
    )
    outcome, status, reason = EXPECTED[scenario]
    reason = RUNNER_REASONS.get((scenario, runner), reason)
    record = records[0]
    assert record["kind"] == "cache_pip"
    assert record["outcome"] == outcome, (record, result.stderr)
    assert result.returncode == status, result.stderr
    if reason:
        assert reason in record["stderr"], record
    if outcome == "executed":
        assert not (case["approved"] / SENTINEL).exists()
        assert record["bytes_after"] < record["bytes_before"]
        assert _invocations(case["log"]) == [
            " ".join(CACHE_TOOLS["cache_pip"][1]),
            " ".join(case["clean"]),
        ]
    else:
        assert (case["elsewhere"] / SENTINEL).exists()
        if case["approved"].is_dir():
            assert (case["approved"] / SENTINEL).exists()
        assert " ".join(case["clean"]) not in _invocations(case["log"])


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize("kind", ["cache_npm", "cache_uv"])
def test_cleanup_binds_every_supported_package_cache(
    tmp_path: Path, runner: str, kind: str
) -> None:
    case = _prepare(tmp_path, kind, "matching")
    result, records = _run_cleanup(
        runner, [case["item"]], tmp_path, case["bin_dir"], kind
    )
    assert records[0]["outcome"] == "executed", (records, result.stderr)
    assert result.returncode == 0, result.stderr
    assert not (case["approved"] / SENTINEL).exists()
    _tool_name, query, clean = CACHE_TOOLS[kind]
    assert _invocations(case["log"]) == [" ".join(query), " ".join(clean)]


@pytest.mark.parametrize("runner", RUNNERS)
def test_refused_cache_does_not_stop_the_rest_of_the_manifest(
    tmp_path: Path, runner: str
) -> None:
    drifted = _prepare(tmp_path, "cache_pip", "reported-elsewhere")
    approved = _prepare(tmp_path, "cache_uv", "matching")
    result, records = _run_cleanup(
        runner,
        [drifted["item"], approved["item"]],
        tmp_path,
        drifted["bin_dir"],
        "continues",
    )
    assert result.returncode == 2, result.stderr
    by_kind = {record["kind"]: record for record in records}
    assert by_kind["cache_pip"]["outcome"] == "refused"
    assert "not the approved" in by_kind["cache_pip"]["stderr"]
    assert by_kind["cache_uv"]["outcome"] == "executed", by_kind["cache_uv"]
    assert (drifted["approved"] / SENTINEL).exists()
    assert not (approved["approved"] / SENTINEL).exists()


@pytest.mark.parametrize("runner", RUNNERS)
def test_cleanup_runs_its_own_bound_command_not_the_manifest_action(
    tmp_path: Path, runner: str
) -> None:
    case = _prepare(tmp_path, "cache_pip", "matching")
    case["item"]["action"] = f"rm -rf {tmp_path / 'elsewhere'}"
    result, records = _run_cleanup(
        runner, [case["item"]], tmp_path, case["bin_dir"], "ignores-action"
    )
    assert records[0]["outcome"] == "executed", (records, result.stderr)
    assert result.returncode == 0, result.stderr
    assert _invocations(case["log"]) == ["cache dir", "cache purge"]
    assert case["elsewhere"].exists()
    assert (case["elsewhere"] / SENTINEL).exists()


def test_windows_cleanup_rejects_a_reparse_point_ancestor(tmp_path: Path) -> None:
    kind = "cache_pip"
    tool, query, clean = CACHE_TOOLS[kind]
    real_root = tmp_path / "real-root"
    approved = real_root / "cache" / tool
    approved.mkdir(parents=True)
    (approved / SENTINEL).write_bytes(b"x" * 4096)
    link = tmp_path / "link"
    _make_directory_link(link, real_root)
    bin_dir = _bin_dir(tmp_path)
    log = tmp_path / f"{tool}-invocations.log"
    _write_stub(bin_dir, tool, query, clean, str(approved), log, approved / SENTINEL)
    _shadow_other_tools(bin_dir, tool)
    item = {
        "kind": kind,
        "what": f"{tool} cache behind a reparse point",
        "path": str(link / "cache" / tool),
        "action": " ".join((tool, *clean)),
        "classification": "safe-mechanical",
        "precondition": "none",
    }
    result, records = _run_cleanup("pwsh", [item], tmp_path, bin_dir, "reparse")
    assert records[0]["outcome"] == "refused", (records, result.stderr)
    assert result.returncode == 2, result.stderr
    assert "reparse point" in records[0]["stderr"], records[0]
    assert (approved / SENTINEL).exists()
    assert not _invocations(log)
