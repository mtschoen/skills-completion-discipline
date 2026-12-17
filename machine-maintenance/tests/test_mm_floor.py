"""The Python 3.9 floor: mm.py's guard region, the ast gate, and the CLI surface.

These tests pin the three mechanical gates the design spec section 5 asks for
(guard region, ast floor check, ruff py39 target) and the honest boundary of the
two subcommands. Slice 2 of issue 145 implements the Unix audit sections, so
``audit`` now runs real probes: a probe that cannot run reports blocked and
never clean, and each selected section publishes a raw payload. Slice 3 lands
the shared cleanup runner for Linux and macOS; on Windows ``cleanup`` keeps
refusing until migration slice 5 lands the Windows kinds.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SKILL_DIR.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
MM_PY = SCRIPTS_DIR / "mm.py"
FLOOR_CHECK = REPO_ROOT / "ci" / "python-floor.py"
PROCESS_TIMEOUT = 90
REPORT_HEADINGS = (
    "## Summary",
    "## Findings",
    "## Checked and clean",
    "## Blocked or skipped",
)


def _load_entry_shim():
    """Import mm.py without running its __main__ branch."""
    spec = importlib.util.spec_from_file_location("mm_entry_shim", MM_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_shim(tmp_path: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run mm.py in an environment that cannot reach a real cache or tool."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    environment = {
        **os.environ,
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "PATH": str(bin_dir),
    }
    return subprocess.run(
        [sys.executable, str(MM_PY), *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        cwd=tmp_path,
        env=environment,
    )


def test_entry_shim_guard_region_parses_on_old_python_3() -> None:
    """The guard must print its line, not a SyntaxError traceback, on 3.4."""
    source = MM_PY.read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 4))


def test_entry_shim_guard_region_avoids_annotations_and_walrus() -> None:
    tree = ast.parse(MM_PY.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        assert not isinstance(node, ast.JoinedStr), "guard region uses an f-string"
        assert not isinstance(node, ast.NamedExpr), "guard region uses := "
        assert not isinstance(node, ast.AnnAssign), "guard region annotates a name"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert node.returns is None, "guard region annotates a return"
            for argument in list(node.args.args) + list(node.args.kwonlyargs):
                assert argument.annotation is None, "guard region annotates an arg"


@pytest.mark.parametrize(
    ("version_info", "expected"),
    [
        ((3, 4, 6, "final", 0), True),
        ((3, 8, 10, "final", 0), True),
        ((3, 9, 0, "final", 0), False),
        ((3, 9, 6, "final", 0), False),
        ((3, 13, 1, "final", 0), False),
    ],
)
def test_guard_flags_only_interpreters_below_the_floor(
    version_info: tuple[int, ...], expected: bool
) -> None:
    shim = _load_entry_shim()
    assert shim.is_too_old(version_info) is expected


def test_guard_message_names_the_floor_the_interpreter_and_one_line() -> None:
    shim = _load_entry_shim()
    message = shim.too_old_message((3, 8, 10, "final", 0), "/usr/bin/python3")
    assert message.startswith("mm.py: ")
    assert "/usr/bin/python3" in message
    assert "3.8.10" in message
    assert "3.9" in message
    assert "\n" not in message
    assert shim.is_too_old((3, 8, 10, "final", 0)) is True


def test_floor_check_passes_over_the_new_package(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(FLOOR_CHECK), str(SCRIPTS_DIR)],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("statement", ["match", "except*"])
def test_floor_check_rejects_syntax_newer_than_the_floor(
    tmp_path: Path, statement: str
) -> None:
    """Mutation proof: the gate fails a package the floor forbids."""
    package = tmp_path / "scripts"
    package.mkdir()
    if statement == "match":
        body = "def probe(value):\n    match value:\n        case 1:\n            return 1\n    return 0\n"
    else:
        body = (
            "def probe():\n"
            "    try:\n"
            "        return 1\n"
            "    except* ValueError:\n"
            "        return 0\n"
        )
    (package / "probe.py").write_text(body, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(FLOOR_CHECK), str(package)],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        cwd=tmp_path,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "probe.py" in result.stdout + result.stderr
    assert "3.9" in result.stdout + result.stderr


def test_floor_check_reports_a_clean_tree_and_needs_a_directory(
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    passed = subprocess.run(
        [sys.executable, str(FLOOR_CHECK), str(empty)],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        cwd=tmp_path,
    )
    assert passed.returncode == 0, passed.stdout + passed.stderr
    missing = subprocess.run(
        [sys.executable, str(FLOOR_CHECK), str(tmp_path / "absent")],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        cwd=tmp_path,
    )
    assert missing.returncode == 1, missing.stdout + missing.stderr


def test_audit_publishes_report_and_raw_for_the_selected_sections(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "out"
    result = _run_shim(
        tmp_path, "audit", "--output-dir", str(out_dir), "--sections", "harness,env"
    )
    assert result.returncode == 0, result.stderr
    assert "Audit complete." in result.stdout
    assert str(out_dir / "report.md") in result.stdout
    assert isinstance(
        json.loads((out_dir / "findings.json").read_text(encoding="utf-8")), list
    )
    report = (out_dir / "report.md").read_text(encoding="utf-8")
    for heading in REPORT_HEADINGS:
        assert heading in report
    # Slice 2 runs the Unix sections, so each selected section publishes a raw
    # payload and an unselected one does not.
    assert (out_dir / "raw" / "harness.json").is_file()
    assert (out_dir / "raw" / "env.json").is_file()
    assert not (out_dir / "raw" / "os.json").exists()
    blocked = report.split("## Blocked or skipped", 1)[1]
    # A probe that cannot run with an empty PATH reports blocked, never clean.
    # The Unix sections also keep their unimplemented checks as blocked stubs;
    # the Windows sections name the missing tool instead.
    if sys.platform == "win32":
        assert "[harness] npm outdated -g --json could not be evaluated" in blocked
        assert "[env] git config --global --get-all safe.directory failed" in blocked
    else:
        assert "[harness] Unix hook validation is not implemented" in blocked
        assert "git config --global --get-all safe.directory unavailable" in blocked
    assert "[os] SMART health" not in blocked


def test_audit_honors_a_section_selection_and_rejects_an_unknown_one(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "selected"
    selected = _run_shim(
        tmp_path, "audit", "-OutputDir", str(out_dir), "-Sections", "harness,env"
    )
    assert selected.returncode == 0, selected.stderr
    report = (out_dir / "report.md").read_text(encoding="utf-8")
    blocked = report.split("## Blocked or skipped", 1)[1]
    assert "[harness]" in blocked and "[env]" in blocked
    assert "[disk]" not in blocked and "[os]" not in blocked
    unknown = _run_shim(
        tmp_path, "audit", "--output-dir", str(out_dir), "--sections", "bogus"
    )
    assert unknown.returncode == 1, unknown.stdout
    assert "Unknown section: bogus" in unknown.stderr


def test_audit_requires_an_output_directory(tmp_path: Path) -> None:
    result = _run_shim(tmp_path, "audit")
    assert result.returncode != 0
    assert "output-dir" in (result.stderr + result.stdout)


def test_cleanup_supports_windows_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Windows cleanup reaches the shared manifest loop and writes its summary."""
    from mm import cli

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "kind": "cache_pip",
                    "classification": "safe-mechanical",
                    "path": str(tmp_path / "pip-cache"),
                }
            ]
        ),
        encoding="utf-8",
    )
    from mm.osprobes import win

    def unreachable_volumes(self, name):
        raise win.ProbeError("the volume probe is unreachable in this test")

    # The warning is the contract under test, so the probe must fail on a real
    # Windows host too, where PowerShell would otherwise answer it.
    monkeypatch.setattr(win.WindowsProbes, "query", unreachable_volumes)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    status = cli.main(
        ["cleanup", "--manifest", str(manifest), "--output-dir", str(tmp_path)]
    )
    captured = capsys.readouterr()
    assert status == 0
    assert "Warning: volume free-space probe failed:" in captured.err
    records = [
        json.loads(line)
        for line in (tmp_path / "cleanup-log.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert records[0]["outcome"] == "dry_run"
    assert records[-1]["kind"] == "volume_free_space"


def test_cleanup_requires_a_manifest(tmp_path: Path) -> None:
    result = _run_shim(tmp_path, "cleanup")
    assert result.returncode != 0
    assert "manifest" in (result.stderr + result.stdout).lower()


@pytest.mark.parametrize("subcommand", ["audit", "cleanup"])
def test_help_documents_the_subcommand_flags(tmp_path: Path, subcommand: str) -> None:
    result = _run_shim(tmp_path, subcommand, "--help")
    assert result.returncode == 0, result.stderr
    expected = "--manifest" if subcommand == "cleanup" else "--output-dir"
    assert expected in result.stdout
    if subcommand == "audit":
        for flag in (
            "--sections",
            "--repo-roots",
            "--max-depth",
            "--skip-elevated",
            "--forge-token",
            "--trusted-forge-base-url",
        ):
            assert flag in result.stdout


def test_shim_delegates_to_the_package_cli(tmp_path: Path) -> None:
    """mm.py is a shim: the argument surface lives in mm.cli."""
    from mm import cli

    parser = cli.build_parser()
    namespace = parser.parse_args(["audit", "--output-dir", str(tmp_path / "x")])
    assert namespace.output_dir == str(tmp_path / "x")
    assert cli.normalize_sections(namespace.sections) == cli.DEFAULT_SECTIONS
    assert cli.normalize_sections("Disk, REPOS ,disk") == ("disk", "repos")
    with pytest.raises(ValueError):
        cli.normalize_sections("bogus")
