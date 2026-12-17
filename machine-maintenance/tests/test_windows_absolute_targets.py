"""Cleanup must refuse a manifest target it cannot resolve absolutely.

A relative ``path`` resolves against the runner's working directory, so the
directory cleanup acts on is not the one the owner approved. Every case runs
twice: ``cleanup.ps1`` under pwsh and ``mm.py cleanup``, on any host. Stub
tools sit first on a temporary PATH and every target lives inside the pytest
temporary directory.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_cache_target_binding import (
    PROCESS_TIMEOUT,
    SCRIPTS_DIR,
    _environment,
    _tool,
    _write_inert_stub,
)

TOOLS = ("pip", "npm", "uv", "pnpm")

RUNNERS = ["powershell", "python"]

# id: (kind, manifest path, target relative to the runner's working directory)
AMBIGUOUS_TARGETS = {
    "relative-parent": ("temp_file", "../outside/target.tmp", "../outside/target.tmp"),
    "relative-cwd": ("temp_file", "target.tmp", "target.tmp"),
    "empty-path": ("temp_file", "", "target.tmp"),
    "relative-cache-directory": (
        "cache_sublime_index",
        "../outside/cache-dir",
        "../outside/cache-dir",
    ),
}


@pytest.fixture(params=RUNNERS)
def runner(request: pytest.FixtureRequest) -> str:
    return request.param


def _command(runner: str, manifest: Path, output: Path, execute: bool) -> list[str]:
    if runner == "python":
        return [
            sys.executable,
            str(SCRIPTS_DIR / "mm.py"),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(output),
            "--execute" if execute else "--dry-run",
        ]
    return [
        _tool("pwsh"),
        "-NoProfile",
        "-File",
        str(SCRIPTS_DIR / "cleanup.ps1"),
        "-Manifest",
        str(manifest),
        "-OutputDir",
        str(output),
        "-Execute" if execute else "-DryRun",
    ]


def _bin_dir(tmp_path: Path) -> Path:
    """Stub directory first on PATH so no real package manager can run."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for tool in TOOLS:
        _write_inert_stub(bin_dir, tool)
    return bin_dir


def _read_records(output: Path) -> list[dict]:
    records = [
        json.loads(line)
        for line in (output / "cleanup-log.jsonl")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line
    ]
    return [record for record in records if "outcome" in record]


def _run_cleanup(
    items: list[dict],
    tmp_path: Path,
    bin_dir: Path,
    name: str,
    runner: str,
    *,
    work_dir: Path,
    execute: bool = True,
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / f"manifest-{name}.json"
    output = tmp_path / f"output-{name}"
    manifest.write_text(json.dumps(items), encoding="utf-8")
    command = _command(runner, manifest, output, execute)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env=_environment(tmp_path, bin_dir),
        cwd=work_dir,
    )
    return result, _read_records(output)


def _item(kind: str, path: str, what: str) -> dict:
    return {
        "kind": kind,
        "what": what,
        "path": path,
        "action": path or what,
        "classification": "safe-mechanical",
        "precondition": "none",
    }


def _prepare(tmp_path: Path, case: str) -> tuple[dict, Path, Path]:
    """Build the runner's working directory and the approved target."""
    kind, manifest_path, relative_target = AMBIGUOUS_TARGETS[case]
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    target = (work_dir / relative_target).resolve()
    if kind == "temp_file":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("scratch", encoding="utf-8")
    else:
        target.mkdir(parents=True, exist_ok=True)
        (target / "blob.bin").write_bytes(b"x" * 4096)
    return _item(kind, manifest_path, f"Ambiguous {case} target"), target, work_dir


@pytest.mark.parametrize(
    "case", sorted(AMBIGUOUS_TARGETS), ids=sorted(AMBIGUOUS_TARGETS)
)
def test_windows_cleanup_refuses_a_target_that_is_not_absolute(
    tmp_path: Path, case: str, runner: str
) -> None:
    bin_dir = _bin_dir(tmp_path)
    item, target, work_dir = _prepare(tmp_path, case)

    result, records = _run_cleanup(
        [item], tmp_path, bin_dir, case, runner, work_dir=work_dir
    )

    record = records[0]
    assert record["kind"] == item["kind"]
    assert record["outcome"] == "refused", (record, result.stderr)
    assert result.returncode == 2, result.stderr
    assert "not absolute" in record["stderr"], record
    assert target.exists(), f"cleanup acted on the ambiguous target: {target}"


def test_windows_cleanup_refuses_an_ambiguous_target_in_a_dry_run(
    tmp_path: Path, runner: str
) -> None:
    bin_dir = _bin_dir(tmp_path)
    item, target, work_dir = _prepare(tmp_path, "relative-parent")

    result, records = _run_cleanup(
        [item],
        tmp_path,
        bin_dir,
        "dry-run",
        runner,
        work_dir=work_dir,
        execute=False,
    )

    assert records[0]["outcome"] == "refused", (records, result.stderr)
    assert result.returncode == 2, result.stderr
    assert "not absolute" in records[0]["stderr"], records[0]
    assert target.exists()


def test_windows_cleanup_still_executes_an_absolute_target(
    tmp_path: Path, runner: str
) -> None:
    bin_dir = _bin_dir(tmp_path)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    target = tmp_path / "approved" / "target.tmp"
    target.parent.mkdir()
    target.write_text("scratch", encoding="utf-8")

    result, records = _run_cleanup(
        [_item("temp_file", str(target), "Absolute scratch file")],
        tmp_path,
        bin_dir,
        "absolute",
        runner,
        work_dir=work_dir,
    )

    assert records[0]["outcome"] == "executed", (records, result.stderr)
    assert result.returncode == 0, result.stderr
    assert not target.exists()


def test_windows_refused_target_does_not_stop_the_rest_of_the_manifest(
    tmp_path: Path, runner: str
) -> None:
    bin_dir = _bin_dir(tmp_path)
    ambiguous, ambiguous_target, work_dir = _prepare(tmp_path, "relative-cwd")
    approved_target = tmp_path / "approved" / "target.tmp"
    approved_target.parent.mkdir(parents=True)
    approved_target.write_text("scratch", encoding="utf-8")

    result, records = _run_cleanup(
        [ambiguous, _item("temp_file", str(approved_target), "Absolute scratch file")],
        tmp_path,
        bin_dir,
        "continues",
        runner,
        work_dir=work_dir,
    )

    by_item = {record["item"]: record for record in records}
    assert result.returncode == 2, result.stderr
    assert by_item[ambiguous["what"]]["outcome"] == "refused", records
    assert "not absolute" in by_item[ambiguous["what"]]["stderr"], by_item
    assert ambiguous_target.exists()
    assert by_item["Absolute scratch file"]["outcome"] == "executed", records
    assert not approved_target.exists()
