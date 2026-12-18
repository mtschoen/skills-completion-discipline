"""Cleanup guards that the behavior tests do not already pin.

Every cleanup guard must exist in the runner and fail
closed (design spec sections 1 and 6). The worktree, cache-binding and
process guards are pinned end to end by test_worktree_recheck.py,
test_unix_worktree_lock.py, test_cache_target_binding.py and
test_process_guards.py; this file covers the remaining Unix gates: the
``uv cache clean`` trap, the ``dir_empty`` and unknown-precondition refusals,
the ``temp_file`` and exact-delete directory rules, the unknown-kind refusal
with the rest of the manifest still running, the exit-status precedence, the
manifest load failures, and the injected-operating-system seam that makes the
macOS kinds testable on Linux.

Every case runs against temporary directories only; no host cache, worktree
or process is touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mm import locations
from mm.cleanup import guards, handlers
from mm.cleanup import runner as cleanup_runner
from mm.proc import ProcResult

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
MM_PY = SCRIPTS_DIR / "mm.py"
PROCESS_TIMEOUT = int(os.environ.get("MACHINE_MAINTENANCE_TEST_TIMEOUT", "120"))

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Unix cleanup behavior tests use POSIX paths and tools",
)


def _item(
    kind: str,
    path: Path | str,
    action: str | None = None,
    precondition: str = "none",
    what: str | None = None,
) -> dict:
    return {
        "kind": kind,
        "what": what or f"{kind} item",
        "path": str(path),
        "action": str(path) if action is None else action,
        "classification": "safe-mechanical",
        "precondition": precondition,
    }


def _run_cleanup(
    tmp_path: Path,
    manifest_text: str,
    *,
    arguments: tuple[str, ...] = ("--execute",),
    env: dict[str, str] | None = None,
    name: str = "case",
) -> tuple[subprocess.CompletedProcess, list[dict]]:
    manifest = tmp_path / f"manifest-{name}.json"
    output = tmp_path / f"output-{name}"
    manifest.write_text(manifest_text, encoding="utf-8")
    environment = {**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}
    environment.update(env or {})
    result = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(output),
            *arguments,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env=environment,
        cwd=tmp_path,
    )
    log = output / "cleanup-log.jsonl"
    records = (
        [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line
        ]
        if log.exists()
        else []
    )
    return result, records


def _empty_path(tmp_path: Path) -> dict[str, str]:
    """An environment whose PATH holds no tools, so nothing real can run."""
    bin_dir = tmp_path / "empty-bin"
    bin_dir.mkdir(exist_ok=True)
    return {"PATH": str(bin_dir)}


def test_uv_cache_clean_trap_refuses(tmp_path: Path) -> None:
    cache = tmp_path / "uv-cache"
    cache.mkdir()
    (cache / "sentinel").write_bytes(b"x" * 16)
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("cache_uv", cache, action="uv cache clean")]),
        env=_empty_path(tmp_path),
        name="uv-trap",
    )
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert "only 'uv cache prune' is permitted" in records[0]["stderr"], records[0]
    assert (cache / "sentinel").exists()


def test_uv_prune_action_passes_the_trap_and_still_fails_closed(
    tmp_path: Path,
) -> None:
    """The trap is text-specific; a prune action reaches the PR 142 binding."""
    cache = tmp_path / "uv-cache"
    cache.mkdir()
    (cache / "sentinel").write_bytes(b"x" * 16)
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("cache_uv", cache, action="uv cache prune")]),
        env=_empty_path(tmp_path),
        name="uv-prune",
    )
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert "uv cache clean" not in records[0]["stderr"], records[0]
    assert "could not be verified" in records[0]["stderr"], records[0]
    assert (cache / "sentinel").exists()


def test_dir_empty_precondition_blocks_a_non_empty_directory(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "not-empty"
    directory.mkdir()
    (directory / "child").write_text("keep", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", directory, precondition="dir_empty")]),
        name="dir-empty-nonempty",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "skipped_precondition"
    assert "Directory is not empty" in records[0]["stderr"], records[0]
    assert (directory / "child").exists()


def test_dir_empty_precondition_refuses_a_missing_directory(tmp_path: Path) -> None:
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", tmp_path / "absent", precondition="dir_empty")]),
        name="dir-empty-missing",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "skipped_precondition"
    assert "Directory missing" in records[0]["stderr"], records[0]


def test_dir_empty_passes_and_temp_file_refuses_the_directory(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "empty-dir"
    directory.mkdir()
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", directory, precondition="dir_empty")]),
        name="dir-empty-pass",
    )
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert "refusing recursive delete" in records[0]["stderr"], records[0]
    assert directory.is_dir()


def test_dry_run_still_evaluates_preconditions(tmp_path: Path) -> None:
    directory = tmp_path / "not-empty"
    directory.mkdir()
    (directory / "child").write_text("keep", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", directory, precondition="dir_empty")]),
        arguments=("--dry-run",),
        name="dry-precondition",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "skipped_precondition"
    assert records[-1]["kind"] == "volume_free_space"
    assert records[-1]["dry_run"] is True
    assert (directory / "child").exists()


def test_unknown_precondition_skips_the_item(tmp_path: Path) -> None:
    target = tmp_path / "guarded.tmp"
    target.write_text("scratch", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", target, precondition="bogus_precondition")]),
        name="unknown-precondition",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "skipped_precondition"
    assert "Unknown precondition: bogus_precondition" in records[0]["stderr"], records[
        0
    ]
    assert target.exists()


def test_temp_file_unlinks_a_symlink_and_keeps_the_target(tmp_path: Path) -> None:
    real = tmp_path / "real.tmp"
    real.write_text("data", encoding="utf-8")
    link = tmp_path / "link.tmp"
    link.symlink_to(real)
    result, records = _run_cleanup(
        tmp_path, json.dumps([_item("temp_file", link)]), name="temp-symlink"
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "executed"
    assert not link.is_symlink()
    assert real.exists()


def test_temp_file_missing_target_is_skipped(tmp_path: Path) -> None:
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", tmp_path / "absent.tmp")]),
        name="temp-missing",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "skipped_missing"


def test_exact_delete_kind_removes_the_whole_tree(tmp_path: Path) -> None:
    derived = tmp_path / "DerivedData"
    (derived / "Build" / "Products").mkdir(parents=True)
    (derived / "Build" / "Products" / "app.bin").write_bytes(b"x" * 64)
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("cache_xcode_deriveddata", derived)]),
        name="xcode-dir",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "executed"
    assert records[0]["bytes_before"] == 64
    assert records[0]["bytes_after"] == 0
    assert not derived.exists()


def test_exact_delete_kind_unlinks_a_file(tmp_path: Path) -> None:
    stray = tmp_path / "stray-deriveddata"
    stray.write_text("file", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("cache_xcode_deriveddata", stray)]),
        name="xcode-file",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "executed"
    assert not stray.exists()


def test_exact_delete_kind_unlinks_a_symlinked_directory_only(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real-deriveddata"
    real.mkdir()
    (real / "keep.bin").write_bytes(b"x" * 8)
    link = tmp_path / "link-deriveddata"
    link.symlink_to(real)
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("cache_xcode_deriveddata", link)]),
        name="xcode-symlink",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "executed"
    assert not link.is_symlink()
    assert (real / "keep.bin").exists()


def test_exact_delete_kind_skips_a_missing_target(tmp_path: Path) -> None:
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("cache_xcode_deriveddata", tmp_path / "absent")]),
        name="xcode-missing",
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "skipped_missing"


def test_needs_judgment_classification_is_refused_on_every_platform(
    tmp_path: Path,
) -> None:
    protected = tmp_path / "keep-me.tmp"
    protected.write_text("important WIP", encoding="utf-8")
    item = {**_item("unmerged_wip", protected), "classification": "needs-judgment"}
    manifest = tmp_path / "judgment-manifest.json"
    manifest.write_text(json.dumps([item]), encoding="utf-8")
    log = tmp_path / "judgment-log.jsonl"

    status = cleanup_runner.run(
        manifest,
        log,
        True,
        locations.Environment("linux", str(tmp_path), {}),
    )

    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert status == 2
    assert records[0]["outcome"] == "refused"
    assert "only 'safe-mechanical' is allowed" in records[0]["stderr"]
    assert protected.read_text(encoding="utf-8") == "important WIP"


def test_unknown_kind_refuses_while_the_rest_of_the_manifest_runs(
    tmp_path: Path,
) -> None:
    mystery = tmp_path / "mystery"
    mystery.mkdir()
    (mystery / "data.bin").write_text("keep", encoding="utf-8")
    scratch = tmp_path / "scratch.tmp"
    scratch.write_text("scratch", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path,
        json.dumps(
            [
                _item("browser_user_data_root", mystery),
                _item("temp_file", scratch),
            ]
        ),
        env=_empty_path(tmp_path),
        name="unknown-kind",
    )
    assert result.returncode == 2, result.stderr
    outcomes = [record["outcome"] for record in records if "outcome" in record]
    assert outcomes == ["refused", "executed"]
    assert (
        "No explicit cleanup handler for kind 'browser_user_data_root'"
        in records[0]["stderr"]
    ), records[0]
    assert (mystery / "data.bin").exists()
    assert not scratch.exists()


def test_refusal_outweighs_failure_in_the_exit_status(tmp_path: Path) -> None:
    result, records = _run_cleanup(
        tmp_path,
        json.dumps(
            [
                _item("mystery_kind", tmp_path / "nowhere"),
                _item(
                    "macos_brew_cleanup", tmp_path / "missing", action="brew cleanup"
                ),
            ]
        ),
        env=_empty_path(tmp_path),
        name="exit-precedence",
    )
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "refused"
    assert records[1]["outcome"] == "failed"
    assert "brew was not found on PATH" in records[1]["stderr"], records[1]


def test_a_single_object_manifest_runs_as_one_item(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch.tmp"
    scratch.write_text("scratch", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path, json.dumps(_item("temp_file", scratch)), name="single-object"
    )
    assert result.returncode == 0, result.stderr
    assert records[0]["outcome"] == "executed"
    assert not scratch.exists()


def test_a_malformed_manifest_fails_before_any_action(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch.tmp"
    scratch.write_text("scratch", encoding="utf-8")
    manifest = tmp_path / "manifest-broken.json"
    manifest.write_text("{not json", encoding="utf-8")
    output = tmp_path / "output-broken"
    result = subprocess.run(
        [
            sys.executable,
            str(MM_PY),
            "cleanup",
            "--manifest",
            str(manifest),
            "--output-dir",
            str(output),
            "--execute",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PROCESS_TIMEOUT,
        env={**os.environ, "HOME": str(tmp_path)},
        cwd=tmp_path,
    )
    assert result.returncode == 1
    combined = result.stdout + result.stderr
    assert "Traceback" not in combined, combined
    assert "manifest could not be read" in result.stderr, result.stderr
    assert scratch.exists()
    assert not (output / "cleanup-log.jsonl").exists()


def test_a_non_object_manifest_item_fails_before_any_action(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch.tmp"
    scratch.write_text("scratch", encoding="utf-8")
    result, records = _run_cleanup(
        tmp_path,
        json.dumps([_item("temp_file", scratch), "not-an-object"]),
        name="non-object-item",
    )
    assert result.returncode == 1
    assert "manifest item 1 is not a JSON object" in result.stderr, result.stderr
    assert records == []
    assert scratch.exists()


def _in_process_run(
    tmp_path: Path,
    items: list[dict],
    os_name: str,
    fake_runner,
) -> tuple[int, list[dict]]:
    environment = locations.Environment(
        os_name=os_name, home=str(tmp_path), variables={}
    )
    manifest = tmp_path / "manifest-injected.json"
    manifest.write_text(json.dumps(items), encoding="utf-8")
    log = tmp_path / "cleanup-log.jsonl"
    status = cleanup_runner.run(manifest, log, True, environment, runner=fake_runner)
    records = [
        json.loads(line)
        for line in log.read_text(encoding="utf-8").splitlines()
        if line
    ]
    return status, records


def test_macos_brew_kind_runs_on_an_injected_operating_system(
    tmp_path: Path,
) -> None:
    """The operating system is injected, so macOS kinds are testable here."""
    calls: list[tuple[str, ...]] = []

    def fake_runner(argv, **kwargs) -> ProcResult:
        calls.append(tuple(str(part) for part in argv))
        return ProcResult(argv=tuple(argv), exit_code=0, stdout="")

    status, records = _in_process_run(
        tmp_path,
        [_item("macos_brew_cleanup", tmp_path / "brew-target", action="brew cleanup")],
        "macos",
        fake_runner,
    )
    assert status == 0
    assert calls == [("brew", "cleanup")]
    assert records[0]["outcome"] == "executed"


def test_macos_brew_failure_is_a_failed_item_on_an_injected_operating_system(
    tmp_path: Path,
) -> None:
    def fake_runner(argv, **kwargs) -> ProcResult:
        return ProcResult(
            argv=tuple(argv), exit_code=1, stdout="", stderr="brew exploded\n"
        )

    status, records = _in_process_run(
        tmp_path,
        [_item("macos_brew_cleanup", tmp_path / "brew-target", action="brew cleanup")],
        "macos",
        fake_runner,
    )
    assert status == 1
    assert records[0]["outcome"] == "failed"
    assert records[0]["stderr"] == "brew exploded"


def test_cache_binding_refuses_multi_line_query_output(tmp_path: Path) -> None:
    approved = tmp_path / "pip-cache"
    approved.mkdir()
    environment = locations.Environment(
        os_name="linux", home=str(tmp_path), variables={}
    )

    def fake_runner(argv, **kwargs) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=0, stdout="/one\n/two\n")

    allowed, reason = guards.cache_target_verified(
        "cache_pip", str(approved), environment, fake_runner
    )
    assert not allowed
    assert "did not report one path" in reason


def test_cache_binding_refuses_a_relative_reported_path(tmp_path: Path) -> None:
    approved = tmp_path / "pip-cache"
    approved.mkdir()
    environment = locations.Environment(
        os_name="linux", home=str(tmp_path), variables={}
    )

    def fake_runner(argv, **kwargs) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=0, stdout="cache/pip\n")

    allowed, reason = guards.cache_target_verified(
        "cache_pip", str(approved), environment, fake_runner
    )
    assert not allowed
    assert "reported a relative cache path" in reason


def test_cache_binding_refuses_a_failed_query_spawn(tmp_path: Path) -> None:
    approved = tmp_path / "pip-cache"
    approved.mkdir()
    environment = locations.Environment(
        os_name="linux", home=str(tmp_path), variables={}
    )

    def fake_runner(argv, **kwargs) -> ProcResult:
        return ProcResult(
            argv=tuple(argv), exit_code=-1, error="pip was not found on PATH"
        )

    allowed, reason = guards.cache_target_verified(
        "cache_pip", str(approved), environment, fake_runner
    )
    assert not allowed
    assert "could not be verified" in reason


def test_worktree_clean_precondition_refuses_a_missing_path(tmp_path: Path) -> None:
    item = _item(
        "worktree_merged_clean",
        tmp_path / "absent-worktree",
        precondition="worktree_clean",
    )
    result, records = _run_cleanup(
        tmp_path, json.dumps([item]), name="worktree-missing-path"
    )
    assert result.returncode == 2, result.stderr
    assert records[0]["outcome"] == "skipped_precondition"
    assert "Worktree path missing" in records[0]["stderr"], records[0]


def test_worktree_verification_fails_closed_on_inspection_error(
    tmp_path: Path,
) -> None:
    """A git probe that cannot run refuses the removal instead of allowing it."""
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    environment = locations.Environment(
        os_name="linux", home=str(tmp_path), variables={}
    )

    def fake_runner(argv, **kwargs) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=-1, error="spawn failed: git")

    allowed, reason = guards.worktree_verified(
        str(worktree),
        {"merge_ref": "refs/remotes/origin/main"},
        environment,
        fake_runner,
    )
    assert not allowed
    assert "Worktree verification failed: spawn failed: git" in reason


def test_worktree_lock_check_counts_an_empty_git_answer_as_locked(
    tmp_path: Path,
) -> None:
    environment = locations.Environment(
        os_name="linux", home=str(tmp_path), variables={}
    )

    def empty_answer(argv, **_options) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=0, stdout="\n", stderr="")

    assert guards.worktree_locked(str(tmp_path), environment, empty_answer)


def test_a_crashing_handler_is_a_failed_item_and_the_manifest_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner's broad catch keeps the cleanup CLI's contract for handler bugs."""

    def exploding_handler(kind, item, target_path, environment, runner=None):
        if kind == "mystery_kind":
            raise RuntimeError("handler bug")
        return "executed", ""

    monkeypatch.setattr(handlers, "handle_item", exploding_handler)
    scratch = tmp_path / "scratch.tmp"
    scratch.write_text("scratch", encoding="utf-8")

    def fake_runner(argv, **kwargs) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=0, stdout="")

    status, records = _in_process_run(
        tmp_path,
        [
            _item("mystery_kind", tmp_path / "nowhere"),
            _item("temp_file", scratch),
        ],
        "linux",
        fake_runner,
    )
    assert status == 1
    outcomes = [record["outcome"] for record in records if "outcome" in record]
    assert outcomes == ["failed", "executed"]
    assert "handler bug" in records[0]["stderr"], records[0]
    assert records[-1]["kind"] == "volume_free_space"
