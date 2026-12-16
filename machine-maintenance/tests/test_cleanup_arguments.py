"""cleanup.sh must validate its command line before it reads or deletes anything.

A flag that lost its operand, an unknown flag, and a missing manifest each used
to reach a later check and report something other than the argument that was
wrong, or to run with a default. These cases pin the explicit errors, `--help`,
and the unchanged dry-run behavior. Every case runs against a temporary
manifest and a temporary output directory, so no host cache, worktree, or forge
is touched.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
CLEANUP_SH = SCRIPTS_DIR / "cleanup.sh"
PROCESS_TIMEOUT = int(os.environ.get("MACHINE_MAINTENANCE_TEST_TIMEOUT", "120"))

# Flags that take an operand, and the flags they can swallow when the operand
# is left out.
OPERAND_FLAGS = ["--manifest", "-Manifest", "--output-dir", "-OutputDir"]
SWALLOWED = [
    ("--manifest", "--execute"),
    ("--manifest", "--dry-run"),
    ("--manifest", "--output-dir"),
    ("-Manifest", "-Execute"),
    ("--output-dir", "--manifest"),
    ("--output-dir", "--execute"),
    ("-OutputDir", "-Manifest"),
]
UNKNOWN = ["--frobnicate", "-x", "--dryrun", "--Execute=true", "manifest.json"]


def _bash() -> str:
    if sys.platform == "win32":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    resolved = shutil.which("bash")
    if resolved:
        return resolved
    pytest.skip("bash not found on PATH")


def _run(tmp_path: Path, arguments: list[str]) -> subprocess.CompletedProcess:
    environment = {**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(
        [_bash(), str(CLEANUP_SH), *arguments],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
        cwd=str(tmp_path),
        timeout=PROCESS_TIMEOUT,
    )


def _manifest(tmp_path: Path) -> tuple[Path, Path]:
    """A one-item approved manifest naming a scratch file inside tmp_path."""
    target = tmp_path / "reclaim-me.tmp"
    target.write_text("scratch data", encoding="utf-8")
    manifest = tmp_path / "approved.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "kind": "temp_file",
                    "what": "Temporary test file",
                    "path": str(target),
                    "evidence": "test file",
                    "recommendation": "delete",
                    "confidence": "high",
                    "rationale": "unit test",
                    "action_on_approval": f"rm -f '{target}'",
                    "section": "disk",
                    "os": "linux",
                    "classification": "safe-mechanical",
                    "reclaim_bytes": 12,
                    "precondition": "none",
                    "action": str(target),
                }
            ]
        ),
        encoding="utf-8",
    )
    return manifest, target


def _records(log_path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help_prints_usage_and_exits_zero(tmp_path: Path, flag: str) -> None:
    completed = _run(tmp_path, [flag])
    assert completed.returncode == 0, completed.stderr
    for expected in ("Usage:", "--manifest", "--output-dir", "--dry-run", "--execute"):
        assert expected in completed.stdout, completed.stdout
    assert completed.stderr == ""
    assert list(tmp_path.iterdir()) == [], "Help must not write anything"


@pytest.mark.parametrize("flag", OPERAND_FLAGS)
def test_flag_without_operand_names_the_flag(tmp_path: Path, flag: str) -> None:
    completed = _run(tmp_path, [flag])
    assert completed.returncode != 0
    assert flag in completed.stderr, completed.stderr


@pytest.mark.parametrize(("flag", "swallowed"), SWALLOWED)
def test_flag_shaped_operand_names_the_flag(
    tmp_path: Path, flag: str, swallowed: str
) -> None:
    completed = _run(tmp_path, [flag, swallowed])
    assert completed.returncode != 0
    assert flag in completed.stderr, completed.stderr
    assert "requires a value" in completed.stderr, completed.stderr


@pytest.mark.parametrize("argument", UNKNOWN)
def test_unknown_argument_is_rejected(tmp_path: Path, argument: str) -> None:
    completed = _run(tmp_path, [argument])
    assert completed.returncode != 0
    assert argument in completed.stderr, completed.stderr


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ([], "--manifest"),
        (["--dry-run"], "--manifest"),
        (["--execute"], "--manifest"),
        (["--output-dir", "out"], "--manifest"),
    ],
)
def test_absent_manifest_is_rejected(
    tmp_path: Path, arguments: list[str], expected: str
) -> None:
    completed = _run(tmp_path, arguments)
    assert completed.returncode != 0
    assert expected in completed.stderr, completed.stderr


def test_unreadable_manifest_names_the_path(tmp_path: Path) -> None:
    missing = tmp_path / "absent.json"
    completed = _run(tmp_path, ["--manifest", str(missing)])
    assert completed.returncode != 0
    assert str(missing) in completed.stderr, completed.stderr


@pytest.mark.parametrize(
    "arguments",
    [
        ["--frobnicate"],
        ["--output-dir"],
        ["--output-dir", "--execute"],
        ["--manifest"],
        ["--execute", "--manifest"],
    ],
)
def test_bad_arguments_never_reach_the_manifest(
    tmp_path: Path, arguments: list[str]
) -> None:
    """A rejected command line must not read the manifest, log, or delete."""
    manifest, target = _manifest(tmp_path)
    output_dir = tmp_path / "cleanup-out"
    completed = _run(
        tmp_path,
        ["--manifest", str(manifest), "--output-dir", str(output_dir), *arguments],
    )
    assert completed.returncode != 0, completed.stdout
    assert target.exists(), f"{arguments} deleted the manifest target"
    assert not output_dir.exists(), f"{arguments} created the output directory"


def test_uncreatable_output_directory_stops_before_the_reader(tmp_path: Path) -> None:
    """`set -e` must abort on a failed mkdir instead of running the reader."""
    manifest, _target = _manifest(tmp_path)
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("blocks mkdir", encoding="utf-8")
    completed = _run(
        tmp_path,
        ["--manifest", str(manifest), "--output-dir", str(blocker / "cleanup-out")],
    )
    assert completed.returncode != 0
    combined = completed.stdout + completed.stderr
    assert "Traceback" not in combined, combined
    assert not (blocker / "cleanup-out").exists()


def test_dry_run_against_a_temporary_manifest_is_unchanged(tmp_path: Path) -> None:
    manifest, target = _manifest(tmp_path)
    output_dir = tmp_path / "cleanup-out"
    completed = _run(
        tmp_path,
        ["--manifest", str(manifest), "--output-dir", str(output_dir), "--dry-run"],
    )
    assert completed.returncode == 0, completed.stderr
    assert target.exists(), "A dry run must not delete the target"
    records = _records(output_dir / "cleanup-log.jsonl")
    assert records[0]["kind"] == "temp_file"
    assert records[0]["outcome"] == "dry_run"
    assert records[0]["bytes_before"] == records[0]["bytes_after"] == 12
    assert records[0]["item"] == "Temporary test file"
    assert records[0]["path"] == str(target)
    assert records[0]["action"] == str(target)
    assert records[0]["stderr"] == ""
    assert records[-1]["kind"] == "volume_free_space"
    assert records[-1]["dry_run"] is True


def test_output_dir_defaults_to_the_manifest_directory(tmp_path: Path) -> None:
    manifest, target = _manifest(tmp_path)
    completed = _run(tmp_path, ["--manifest", str(manifest), "--dry-run"])
    assert completed.returncode == 0, completed.stderr
    assert target.exists()
    records = _records(tmp_path / "cleanup-log.jsonl")
    assert [record["outcome"] for record in records if "outcome" in record] == [
        "dry_run"
    ]
