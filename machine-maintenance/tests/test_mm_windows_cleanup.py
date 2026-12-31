from __future__ import annotations

import errno
import json
import os
import shutil
from pathlib import Path

import pytest
from mm import locations
from mm.cleanup import deletion, guards, handlers
from mm.osprobes import win
from mm.proc import ProcResult


def _environment(tmp_path: Path, os_name: str = "windows") -> locations.Environment:
    return locations.Environment(
        os_name=os_name,
        home=str(tmp_path),
        variables={
            "USERPROFILE": str(tmp_path),
            "LOCALAPPDATA": str(tmp_path),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
        },
    )


def _probe_result(stdout: str = "", exit_code: int = 0, stderr: str = "") -> ProcResult:
    return ProcResult(
        argv=("powershell.exe",), exit_code=exit_code, stdout=stdout, stderr=stderr
    )


def test_windows_process_snapshot_accepts_one_json_object() -> None:
    process = {"Name": "uv.exe", "ProcessId": 42, "CommandLine": "uv sync"}
    probes = win.WindowsProbes(
        runner=lambda *_args, **_kwargs: _probe_result(json.dumps(process))
    )
    assert probes.query("processes") == [process]


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (
            _probe_result("[]", exit_code=1, stderr="CIM denied"),
            "Process inspection failed",
        ),
        (_probe_result("not json"), "Process inspection failed"),
    ],
)
def test_windows_process_probe_failures_refuse(
    tmp_path: Path, result: ProcResult, reason: str
) -> None:
    allowed, detail = guards.windows_processes_stopped(
        ["pip"],
        lambda: win.WindowsProbes(runner=lambda *_a, **_k: result).query("processes"),
    )
    assert not allowed
    assert reason in detail


@pytest.mark.parametrize("entries", [[], [{"ProcessId": 42}], [{"Name": ""}]])
def test_windows_process_guard_refuses_empty_or_unusable_snapshot(entries) -> None:
    allowed, reason = guards.windows_processes_stopped(["pip"], lambda: entries)
    assert not allowed
    assert "Process inspection failed" in reason


def test_windows_process_guard_matches_runtime_and_unreadable_command_line(
    tmp_path: Path,
) -> None:
    entries = [
        {"Name": "python.exe", "ProcessId": 42, "CommandLine": "python -m pip install"}
    ]
    allowed, reason = guards.windows_processes_stopped(["pip"], lambda: entries)
    assert not allowed
    assert "running a protected operation" in reason
    allowed, reason = guards.windows_processes_stopped(
        ["pip"], lambda: [{"Name": "python.exe", "ProcessId": 42, "CommandLine": None}]
    )
    assert not allowed
    assert "Cannot inspect command line" in reason


def test_reparse_ancestor_refuses_cache_binding_before_tool_query(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    target = real / "cache" / "pip"
    target.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    called = False

    def query(*_args, **_kwargs) -> ProcResult:
        nonlocal called
        called = True
        return ProcResult(argv=(), exit_code=0, stdout=str(target))

    allowed, reason = guards.cache_target_verified(
        "cache_pip", str(link / "cache" / "pip"), _environment(tmp_path), query
    )
    assert not allowed
    assert "reparse point" in reason
    assert not called


def test_reparse_inspection_failure_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "cache"
    target.mkdir()
    monkeypatch.setattr(
        guards,
        "reparse_point_ancestor",
        lambda _path: (_ for _ in ()).throw(OSError("denied")),
    )
    allowed, reason = guards.cache_target_verified(
        "cache_pip",
        str(target),
        _environment(tmp_path),
        lambda *_a, **_k: ProcResult((), 0, str(target)),
    )
    assert not allowed
    assert "could not be inspected" in reason


SHARED_KINDS = (
    "cache_sublime_index",
    "cache_nvidia_glcache",
    "cache_puppeteer",
    "cache_go_build",
)


@pytest.mark.parametrize("kind", SHARED_KINDS)
@pytest.mark.parametrize("os_name", ["linux", "macos", "windows"])
def test_shared_exact_delete_kinds_remove_the_resolved_target(
    tmp_path: Path, kind: str, os_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / os_name / kind
    target.mkdir(parents=True)
    (target / "cache.bin").write_bytes(b"cache")
    monkeypatch.setattr(
        locations,
        "resolve",
        lambda *_args, **_kwargs: locations.Resolution(
            kind, os_name, str(target), "table"
        ),
    )
    outcome, reason = handlers.handle_item(
        kind, {}, str(target), _environment(tmp_path, os_name)
    )
    assert (outcome, reason) == ("executed", "")
    assert not target.exists()


@pytest.mark.parametrize("kind", ["cache_nvidia_dxcache", "cache_d3dscache"])
@pytest.mark.parametrize("os_name", ["linux", "macos"])
def test_directx_exact_deletes_are_refused_elsewhere(
    tmp_path: Path, kind: str, os_name: str
) -> None:
    target = tmp_path / kind
    target.mkdir()
    outcome, reason = handlers.handle_item(
        kind, {}, str(target), _environment(tmp_path, os_name)
    )
    assert outcome == "refused"
    assert "Windows" in reason
    assert target.exists()


def test_exact_delete_refuses_target_that_differs_from_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approved = tmp_path / "approved"
    approved.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(
        locations,
        "resolve",
        lambda *_args, **_kwargs: locations.Resolution(
            "cache_go_build", "linux", str(approved), "table"
        ),
    )
    outcome, _ = handlers.handle_item(
        "cache_go_build", {}, str(other), _environment(tmp_path, "linux")
    )
    assert outcome == "refused"
    assert other.exists()


@pytest.mark.parametrize("unsafe", ["root", "home", "cache-parent"])
def test_exact_delete_refuses_roots_homes_and_cache_parents(
    tmp_path: Path, unsafe: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = Path(tmp_path.anchor) if unsafe == "root" else tmp_path
    if unsafe == "cache-parent":
        target = tmp_path / "cache"
        target.mkdir()
    monkeypatch.setattr(
        locations,
        "resolve",
        lambda *_args, **_kwargs: locations.Resolution(
            "cache_go_build", "linux", str(target), "table"
        ),
    )
    outcome, _ = handlers.handle_item(
        "cache_go_build", {}, str(target), _environment(tmp_path, "linux")
    )
    assert outcome == "refused"
    assert target.exists()


def test_exact_delete_unlinks_inside_tree_and_preserves_outside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "cache" / "go-build"
    target.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    (target / "escape").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(
        locations,
        "resolve",
        lambda *_args, **_kwargs: locations.Resolution(
            "cache_go_build", "linux", str(target), "table"
        ),
    )
    outcome, reason = handlers.handle_item(
        "cache_go_build", {}, str(target), _environment(tmp_path, "linux")
    )
    assert (outcome, reason) == ("executed", "")
    assert not target.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_exact_delete_rmtree_failure_is_failed_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "cache" / "go-build"
    target.mkdir(parents=True)
    first = target / "first"
    second = target / "second"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")
    monkeypatch.setattr(
        locations,
        "resolve",
        lambda *_args, **_kwargs: locations.Resolution(
            "cache_go_build", "linux", str(target), "table"
        ),
    )

    def partial_remove(_target, **_kwargs):
        first.unlink()
        raise OSError("second entry cannot be removed")

    monkeypatch.setattr(shutil, "rmtree", partial_remove)
    outcome, reason = handlers.handle_item(
        "cache_go_build", {}, str(target), _environment(tmp_path, "linux")
    )
    assert outcome == "failed"
    assert "second entry cannot be removed" in reason
    assert not first.exists()
    assert second.exists()


@pytest.mark.parametrize("kind", ["cache_go_build", "cache_xcode_deriveddata"])
def test_recursive_delete_clears_read_only_files(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / kind
    target.mkdir()
    read_only = target / "read-only.txt"
    read_only.write_text("cache", encoding="utf-8")
    read_only_stat = os.lstat(read_only)
    if kind == "cache_go_build":
        monkeypatch.setattr(
            locations,
            "resolve",
            lambda *_args, **_kwargs: locations.Resolution(
                kind, "linux", str(target), "table"
            ),
        )
    real_unlink = os.unlink
    attempts = []

    def fail_read_only_once(path, *args, **kwargs):
        if not attempts:
            dir_fd = kwargs.get("dir_fd")
            if dir_fd is not None:
                is_target = os.path.samestat(
                    os.lstat(path, dir_fd=dir_fd), read_only_stat
                )
            else:
                is_target = Path(path) == read_only
            if is_target:
                attempts.append(path)
                raise PermissionError(errno.EACCES, "read-only file", path)
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", fail_read_only_once)
    outcome, reason = handlers.handle_item(
        kind, {}, str(target), _environment(tmp_path, "linux")
    )
    assert (outcome, reason) == ("executed", "")
    assert attempts
    assert not target.exists()


@pytest.mark.parametrize("function", [os.open, os.scandir])
def test_recursive_delete_retries_only_unlink_and_rmdir(
    function, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "unreadable"
    target.mkdir()
    denied = PermissionError(errno.EACCES, "unreadable directory", str(target))

    def fail_opening(path, onerror) -> None:
        onerror(function, str(path), (PermissionError, denied, None))

    monkeypatch.setattr(shutil, "rmtree", fail_opening)
    outcome, reason = deletion.remove_tree(str(target), _environment(tmp_path, "linux"))
    assert outcome == "failed"
    assert "unreadable directory" in reason


def test_empty_worktree_parent_refuses_a_newly_nonempty_directory(
    tmp_path: Path,
) -> None:
    target = tmp_path / "project-worktrees"
    target.mkdir()
    (target / "new-worktree").mkdir()
    outcome, _ = handlers.handle_item(
        "worktree_empty_parent", {}, str(target), _environment(tmp_path)
    )
    assert outcome == "refused"
    assert target.exists()


def test_empty_worktree_parent_uses_the_safe_tree_delete(tmp_path: Path) -> None:
    target = tmp_path / "project-worktrees"
    target.mkdir()
    outcome, _ = handlers.handle_item(
        "worktree_empty_parent", {}, str(target), _environment(tmp_path)
    )
    assert outcome == "executed"
    assert not target.exists()


def test_empty_worktree_parent_rejects_reparse_ancestor(tmp_path: Path) -> None:
    real = tmp_path / "real"
    target = real / "project-worktrees"
    target.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    outcome, _ = handlers.handle_item(
        "worktree_empty_parent", {}, str(link / target.name), _environment(tmp_path)
    )
    assert outcome == "refused"
    assert target.exists()


@pytest.mark.parametrize("leaf", ["Cache", "Code Cache", "GPUCache"])
def test_browser_cache_leaf_allowlist_deletes_only_approved_leaves(
    tmp_path: Path, leaf: str
) -> None:
    target = tmp_path / "Profile" / leaf
    target.mkdir(parents=True)
    outcome, _ = handlers.handle_item(
        "browser_cache_subdir", {}, str(target), _environment(tmp_path, "linux")
    )
    assert outcome == "executed"
    assert not target.exists()


def test_browser_cache_leaf_allowlist_refuses_profile_root(tmp_path: Path) -> None:
    target = tmp_path / "Profile"
    target.mkdir()
    outcome, reason = handlers.handle_item(
        "browser_cache_subdir", {}, str(target), _environment(tmp_path, "linux")
    )
    assert outcome == "refused"
    assert "recognized browser cache" in reason
    assert target.exists()


def test_squash_merge_proof_skips_only_ancestry_probe(tmp_path: Path) -> None:
    item = {
        "audited_head": "1" * 40,
        "audited_branch": "",
        "merge_ref": "refs/remotes/origin/main",
        "merge_head": "2" * 40,
        "merge_proof": "squash_merged",
    }
    calls = []

    def fake_git(argv, **_kwargs) -> ProcResult:
        calls.append(tuple(argv))
        if "--absolute-git-dir" in argv:
            return ProcResult(tuple(argv), 0, str(tmp_path) + "\n")
        if "--verify" in argv:
            return ProcResult(tuple(argv), 0, item["merge_head"] + "\n")
        outputs = {
            "status": "",
            "rev-parse": item["audited_head"],
            "symbolic-ref": "",
        }
        operation = next((name for name in outputs if name in argv), "")
        output = outputs.get(operation, "")
        return ProcResult(tuple(argv), 0, output + ("\n" if output else ""))

    allowed, reason = guards.worktree_verified(
        str(tmp_path), item, _environment(tmp_path, "linux"), fake_git
    )
    assert allowed, reason
    assert not any("merge-base" in call for call in calls)


def test_worktree_prunable_timeout_preserves_evidence(tmp_path: Path) -> None:
    calls = []

    def timed_out(argv, **_kwargs) -> ProcResult:
        calls.append(tuple(argv))
        return ProcResult(tuple(argv), -1, timed_out=True, error="timed out after 30s")

    outcome, reason = handlers.handle_item(
        "worktree_prunable",
        {},
        str(tmp_path / "space repo"),
        _environment(tmp_path),
        timed_out,
    )

    assert outcome == "failed"
    assert reason == "timed out after 30s"
    assert calls == [("git", "-C", str(tmp_path / "space repo"), "worktree", "prune")]


@pytest.mark.parametrize("repository_name", ["space repo", "café repo"])
def test_registration_recheck_handles_repository_path_characters(
    tmp_path: Path, repository_name: str
) -> None:
    worktree = tmp_path / repository_name / "merged café"

    def still_registered(argv, **_kwargs) -> ProcResult:
        return ProcResult(
            tuple(argv), 0, stdout=f"worktree {worktree}\0HEAD {'1' * 40}\0\0"
        )

    outcome, reason = handlers.registration_recheck_after_failure(
        str(worktree),
        str(tmp_path / repository_name / ".git"),
        str(worktree),
        "fatal: simulated lock kept worktree registered",
        _environment(tmp_path),
        still_registered,
    )

    assert outcome == "failed"
    assert "worktree remains registered at" in reason
    assert str(worktree) in reason


def test_registration_recheck_uses_windows_case_insensitive_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(handlers.os.path, "normcase", lambda path: path.lower())
    worktree = tmp_path / "space repo-worktrees" / "merged"
    altered_case = str(worktree).replace("space repo", "SPACE REPO")

    def still_registered(argv, **_kwargs) -> ProcResult:
        return ProcResult(tuple(argv), 0, stdout=f"worktree {worktree}\0\0")

    outcome, reason = handlers.registration_recheck_after_failure(
        altered_case,
        str(tmp_path / "space repo" / ".git"),
        str(worktree),
        "fatal: simulated lock kept worktree registered",
        _environment(tmp_path),
        still_registered,
    )

    assert outcome == "failed"
    assert "worktree remains registered at" in reason


def test_registration_recheck_matches_manifest_symlink_to_git_root(
    tmp_path: Path,
) -> None:
    worktree = tmp_path / "café repo-worktrees" / "merged café"
    worktree.mkdir(parents=True)
    alias = tmp_path / "workspace-link"
    alias.symlink_to(worktree.parent.parent, target_is_directory=True)
    manifest_path = alias / worktree.parent.name / worktree.name

    def still_registered(argv, **_kwargs) -> ProcResult:
        return ProcResult(tuple(argv), 0, stdout=f"worktree {worktree}\0\0")

    outcome, reason = handlers.registration_recheck_after_failure(
        str(manifest_path),
        str(tmp_path / "café repo" / ".git"),
        str(worktree),
        "fatal: simulated lock kept worktree registered",
        _environment(tmp_path),
        still_registered,
    )

    assert outcome == "failed"
    assert f"worktree remains registered at {manifest_path}" in reason


def test_locked_worktree_with_non_ascii_path_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = tmp_path / "café repo-worktrees" / "merged café"
    worktree.mkdir(parents=True)
    monkeypatch.setattr(guards, "worktree_verified", lambda *_args: (True, ""))
    monkeypatch.setattr(guards, "worktree_locked", lambda *_args: True)

    def must_not_remove(argv, **_kwargs) -> ProcResult:
        if "rev-parse" in argv and "HEAD" in argv:
            return ProcResult(tuple(argv), 0, "1" * 40 + "\n")
        raise AssertionError("locked worktree must not reach removal")

    outcome, reason = handlers.handle_item(
        "worktree_merged_clean",
        {"tip_sha": "1" * 40},
        str(worktree),
        _environment(tmp_path),
        must_not_remove,
    )

    assert outcome == "refused"
    assert reason == "Worktree is locked; refusing removal"
    assert worktree.is_dir()


def test_failed_worktree_removal_rechecks_porcelain_registration(
    tmp_path: Path,
) -> None:
    common = tmp_path / "common.git"
    target = tmp_path / "worktree"
    calls = []

    def fake_git(argv, **_kwargs) -> ProcResult:
        argv = tuple(argv)
        calls.append(argv)
        if "rev-parse" in argv and "--git-common-dir" in argv:
            return ProcResult(argv, 0, f"{common}\n{target}\n")
        if "remove" in argv:
            return ProcResult(argv, 1, stderr="simulated removal failure")
        if "list" in argv:
            other = tmp_path / "other"
            return ProcResult(argv, 0, stdout=f"worktree {other}\0HEAD {'1' * 40}\0\0")
        return ProcResult(argv, 1)

    outcome, reason = handlers.registration_recheck_after_failure(
        str(target),
        str(common),
        str(target),
        "simulated removal failure",
        _environment(tmp_path, "linux"),
        fake_git,
    )
    assert outcome == "removed"
    assert "deregistered" in reason
    assert any("list" in call and "-z" in call for call in calls)


def test_registration_recheck_rejects_malformed_output(tmp_path: Path) -> None:
    def fake_git(argv, **_kwargs) -> ProcResult:
        argv = tuple(argv)
        if "--git-common-dir" in argv:
            return ProcResult(argv, 0, f"{tmp_path / 'common.git'}\n{tmp_path}\n")
        if "list" in argv:
            return ProcResult(argv, 0, stdout="not porcelain")
        return ProcResult(argv, 1)

    outcome, reason = handlers.registration_recheck_after_failure(
        str(tmp_path),
        str(tmp_path / "common.git"),
        str(tmp_path),
        "removal failed",
        _environment(tmp_path, "linux"),
        fake_git,
    )
    assert outcome == "failed"
    assert "uninterpretable" in reason


def _listing_of(*lines: str):
    """A porcelain listing for a worktree path the test supplies."""
    return lambda worktree: ProcResult(
        (), 0, stdout="".join(line.format(worktree=worktree) for line in lines)
    )


@pytest.mark.parametrize(
    ("listing", "expected"),
    [
        (lambda _worktree: ProcResult((), 1, stderr="listing denied"), "check failed"),
        (_listing_of(""), "uninterpretable"),
        (_listing_of("worktree {worktree}\0\0"), "remains registered"),
        (_listing_of("worktree relative/path\0\0"), "uninterpretable"),
    ],
    ids=["listing-fails", "empty-listing", "still-registered", "relative-registration"],
)
def test_registration_recheck_failure_modes(
    tmp_path: Path, listing, expected: str
) -> None:
    # Built from tmp_path so the path is absolute on every host: a POSIX-style
    # literal is not absolute to Windows Python 3.13 and later.
    worktree = str(tmp_path / "worktree")

    def fake_git(argv, **_kwargs) -> ProcResult:
        argv = tuple(argv)
        if "--git-common-dir" in argv:
            return ProcResult(argv, 0, f"{tmp_path / 'common.git'}\n{tmp_path}\n")
        if "list" in argv:
            return listing(worktree)
        return ProcResult(argv, 1)

    outcome, reason = handlers.registration_recheck_after_failure(
        worktree,
        str(tmp_path / "common.git"),
        worktree,
        "removal failed",
        _environment(tmp_path),
        fake_git,
    )
    assert outcome == "failed"
    assert expected in reason


def _removal_runner(tmp_path: Path, removal_stderr: str, calls: list):
    """A fake git whose forced removal fails with ``removal_stderr``."""
    common = tmp_path / "common.git"

    def fake_git(argv, **_kwargs) -> ProcResult:
        argv = tuple(argv)
        calls.append(argv)
        if "--git-common-dir" in argv:
            return ProcResult(argv, 0, f"{common}\n{tmp_path}\n")
        if "rev-parse" in argv and "HEAD" in argv:
            return ProcResult(argv, 0, "1" * 40 + "\n")
        if "remove" in argv:
            return ProcResult(argv, 128, stderr=removal_stderr)
        if "list" in argv:
            return ProcResult(argv, 0, stdout=f"worktree {tmp_path}\0\0")
        return ProcResult(argv, 1)

    return fake_git


@pytest.fixture
def verified_worktree(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(guards, "worktree_verified", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(guards, "worktree_locked", lambda *_a, **_k: False)
    return {"tip_sha": "1" * 40}


@pytest.mark.parametrize(
    "removal_stderr",
    [
        "fatal: cannot remove a locked working tree, lock reason: in use",
        "warning: noise first\nfatal: cannot remove a locked working tree",
        "fatal: '/work/tree' is a locked working tree",
        "hint: noise first\nfatal: C:/work/tree is a locked working tree",
    ],
    ids=[
        "cannot-remove",
        "cannot-remove-after-noise",
        "is-a-locked",
        "is-a-locked-after-noise",
    ],
)
def test_git_locked_tree_fatal_in_either_spelling_is_a_refusal(
    tmp_path: Path, verified_worktree: dict[str, str], removal_stderr: str
) -> None:
    calls: list = []
    outcome, reason = handlers.handle_item(
        "worktree_merged_clean",
        verified_worktree,
        str(tmp_path),
        _environment(tmp_path),
        _removal_runner(tmp_path, removal_stderr, calls),
    )
    assert outcome == "refused", reason
    assert "locked working tree" in reason
    assert not any("list" in call for call in calls), "refusal must skip the recheck"


@pytest.mark.parametrize(
    "removal_stderr",
    [
        "fatal: validation failed, cannot remove working tree",
        "error: the tree is a locked working tree",
        "note: a locked working tree is mentioned mid-line, fatal: nothing",
    ],
)
def test_other_removal_failures_still_recheck_registration(
    tmp_path: Path, verified_worktree: dict[str, str], removal_stderr: str
) -> None:
    calls: list = []
    outcome, _ = handlers.handle_item(
        "worktree_merged_clean",
        verified_worktree,
        str(tmp_path),
        _environment(tmp_path),
        _removal_runner(tmp_path, removal_stderr, calls),
    )
    assert outcome == "failed"
    assert any("list" in call for call in calls)


# Get-Volume | ConvertTo-Json writes DriveType as a number (3 is fixed, 2 is
# removable); the name form is accepted too.
@pytest.mark.parametrize(
    ("fixed", "removable"), [(3, 2), ("Fixed", "Removable")], ids=["numeric", "named"]
)
def test_windows_volume_summary_uses_fixed_drive_map(
    fixed: object, removable: object
) -> None:
    volumes = [
        {"DriveLetter": "C", "DriveType": fixed},
        {"DriveLetter": "D", "DriveType": fixed},
        {"DriveLetter": "E", "DriveType": removable},
    ]
    usage = {
        "C:\\": type("Usage", (), {"free": 100})(),
        "D:\\": type("Usage", (), {"free": 200})(),
    }
    summary = win.fixed_volume_free_space(
        lambda: volumes, usage=lambda path: usage[path]
    )
    assert summary == {"C": 100, "D": 200}


def test_failed_volume_probe_warns_and_returns_empty_map(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def failed_probe():
        raise RuntimeError("Get-Volume denied")

    assert win.fixed_volume_free_space(failed_probe) == {}
    assert "Get-Volume denied" in capsys.readouterr().err


@pytest.mark.parametrize("line_ending", ["\n", "\r\n"])
def test_cache_query_accepts_one_path_with_either_line_ending(
    line_ending: str, tmp_path: Path
) -> None:
    verified, reason = guards.cache_target_verified(
        "cache_pip",
        str(tmp_path),
        _environment(tmp_path, "linux"),
        runner=lambda *_args, **_kwargs: _probe_result(f"{tmp_path}{line_ending}"),
    )
    assert (verified, reason) == (True, "")


def test_cache_query_refuses_two_windows_lines(tmp_path: Path) -> None:
    verified, reason = guards.cache_target_verified(
        "cache_pip",
        str(tmp_path),
        _environment(tmp_path, "linux"),
        runner=lambda *_args, **_kwargs: _probe_result(f"{tmp_path}\r\nextra\r\n"),
    )
    assert not verified
    assert "did not report one path" in reason
