"""The Claude Code temp-tree audit: staleness, safety routing and budgets.

Every tree is synthetic under ``tmp_path`` with mtimes set by ``os.utime`` and
an injected "now", so no case depends on the wall clock or reads the real temp
tree. Git cases run the real ``git`` against repositories built in that tree.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from mm import locations
from mm.measure import TreeMeasure, measure_tree
from mm.proc import ProcResult, run_bounded
from mm.sections import claude_temp, disk, windows_disk

NOW = 2_000_000_000.0
DAY = 86400.0
OLD = NOW - 30 * DAY
RECENT = NOW - 1 * DAY
BIG = 200 * 1024 * 1024
HOST_OS = "windows" if os.name == "nt" else "linux"
STALE_KIND = "temp_claude_stale"
REVIEW_KIND = "temp_claude_review"


def environment(tmp_path: Path, os_name: str = HOST_OS) -> locations.Environment:
    variables = {
        **os.environ,
        "CLAUDE_CODE_TMPDIR": str(tmp_path / "base"),
        "TEMP": str(tmp_path / "default"),
        "TMPDIR": str(tmp_path / "default"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "config"),
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    variables.pop("CLAUDE_CODE_SESSION_ID", None)
    return locations.Environment(os_name, str(tmp_path / "home"), variables)


def root_of(tmp_path: Path, os_name: str = HOST_OS) -> Path:
    name = "claude" if os_name == "windows" else "claude-1000"
    return tmp_path / "base" / name


def write(path: Path, *, mtime: float = OLD, size: int = 0, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if size:
        with path.open("r+b") as handle:
            handle.truncate(size)
    os.utime(path, (mtime, mtime))
    return path


def age_tree(root: Path, mtime: float = OLD) -> None:
    for current, directories, files in os.walk(root):
        for name in (*directories, *files):
            os.utime(os.path.join(current, name), (mtime, mtime))


def is_dir_inside(tmp_path: Path):
    """Only synthetic directories exist, so a default root is never scanned."""
    prefix = os.path.normcase(str(tmp_path))

    def check(path: str) -> bool:
        return os.path.normcase(path).startswith(prefix) and os.path.isdir(path)

    return check


def probe(tmp_path: Path, *, os_name: str = HOST_OS, **overrides):
    arguments = {
        "runner": run_bounded,
        "directory_exists": is_dir_inside(tmp_path),
        "processes": lambda: ["unrelated --flag"],
        "user_id": lambda: 1000,
        "now": lambda: NOW,
    }
    arguments.update(overrides)
    return claude_temp.probe(environment(tmp_path, os_name), **arguments)


def of_kind(result, kind: str):
    return [finding for finding in result.findings if finding.kind == kind]


def entry_paths(result, key: str) -> list[str]:
    return [row["path"] for row in result.raw[key]]


# A synthetic tree has host paths, so only the host's path family can walk it.
HOST_FAMILY = ["windows"] if os.name == "nt" else ["linux", "macos"]


@pytest.mark.parametrize("os_name", HOST_FAMILY)
def test_stale_scratchpad_is_counted(tmp_path: Path, os_name: str) -> None:
    root = root_of(tmp_path, os_name)
    write(root / "s" / "111111111111" / "scratchpad" / "blob.bin", size=BIG)
    result = probe(tmp_path, os_name=os_name)
    (finding,) = of_kind(result, STALE_KIND)
    assert finding.reclaim_bytes == BIG
    assert finding.classification == "needs-judgment"
    assert finding.section == "disk"
    assert finding.os == os_name
    assert finding.path == str(root)
    assert "1 of 1" in finding.evidence
    assert "claude_temp.stale_entries" in finding.action_on_approval
    assert entry_paths(result, "stale_entries") == [str(root / "s" / "111111111111")]
    assert result.blocked == ()


def test_task_output_shape_is_counted(tmp_path: Path) -> None:
    tasks = root_of(tmp_path) / "0123456789abcdef" / "session-a" / "tasks"
    write(tasks / "one.output", size=BIG)
    write(tasks / "two.output", size=BIG)
    (finding,) = of_kind(probe(tmp_path), STALE_KIND)
    assert finding.reclaim_bytes == 2 * BIG


def test_old_folder_with_recent_inner_file_is_not_stale(tmp_path: Path) -> None:
    entry = root_of(tmp_path) / "s" / "222222222222"
    write(entry / "scratchpad" / "blob.bin", size=BIG)
    write(entry / "scratchpad" / "deep" / "note.txt", mtime=RECENT)
    os.utime(entry / "scratchpad", (OLD, OLD))
    os.utime(entry, (OLD, OLD))
    result = probe(tmp_path)
    assert result.findings == ()
    assert result.raw["live_count"] == 1
    assert result.raw["stale_entries"] == []


def test_only_the_stale_entry_is_offered(tmp_path: Path) -> None:
    root = root_of(tmp_path)
    write(root / "s" / "stale" / "blob.bin", size=BIG)
    write(root / "s" / "recent" / "blob.bin", size=BIG, mtime=RECENT)
    result = probe(tmp_path)
    assert entry_paths(result, "stale_entries") == [str(root / "s" / "stale")]
    assert of_kind(result, STALE_KIND)[0].reclaim_bytes == BIG


def test_registered_live_session_is_excluded(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "project" / "live-session" / "blob.bin", size=BIG)
    write(
        tmp_path / "config" / "sessions" / "1234.json",
        text=json.dumps({"pid": 1234, "sessionId": "live-session"}),
    )
    result = probe(tmp_path)
    assert result.findings == ()
    assert result.raw["live_count"] == 1


def test_session_file_with_trailing_bytes_still_names_its_session(
    tmp_path: Path,
) -> None:
    """A shorter rewrite can leave the old record's tail behind the new one."""
    root = root_of(tmp_path)
    write(root / "project" / "live-session" / "blob.bin", size=BIG)
    write(root / "project" / "finished" / "blob.bin", size=BIG)
    write(
        tmp_path / "config" / "sessions" / "1234.json",
        text=json.dumps({"sessionId": "live-session"}) + 'ng":1}',
    )
    result = probe(tmp_path)
    assert entry_paths(result, "stale_entries") == [str(root / "project" / "finished")]


def test_empty_session_directories_are_counted_apart(tmp_path: Path) -> None:
    (root_of(tmp_path) / "s" / "hollow" / "scratchpad").mkdir(parents=True)
    result = probe(tmp_path)
    assert result.raw["empty_count"] == 1
    assert result.findings == ()


def test_current_session_is_excluded(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "project" / "this-session" / "blob.bin", size=BIG)
    host = environment(tmp_path)
    variables = {**host.variables, "CLAUDE_CODE_SESSION_ID": "this-session"}
    result = claude_temp.probe(
        locations.Environment(host.os_name, host.home, variables),
        directory_exists=is_dir_inside(tmp_path),
        processes=list,
        user_id=lambda: 1000,
        now=lambda: NOW,
    )
    assert result.findings == ()


def test_entry_named_on_a_process_command_line_is_excluded(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "s" / "333333333333" / "blob.bin", size=BIG)
    command = f"python {root_of(tmp_path)}/s/333333333333/scratchpad/server.py"
    result = probe(tmp_path, processes=lambda: [command])
    assert result.findings == ()
    assert result.raw["live_count"] == 1


def test_failed_process_inspection_is_an_error_not_an_offer(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "s" / "444444444444" / "blob.bin", size=BIG)

    def broken() -> list[str]:
        raise OSError("ps unavailable")

    result = probe(tmp_path, processes=broken)
    assert result.findings == ()
    assert result.raw["stale_bytes"] is None
    assert any("ps unavailable" in line for line in result.blocked)
    assert not result.clean


def test_unreadable_session_registry_is_an_error(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "s" / "444444444444" / "blob.bin", size=BIG)
    write(tmp_path / "config" / "sessions" / "1.json", text="{not json")
    result = probe(tmp_path)
    assert result.findings == ()
    assert result.raw["stale_bytes"] is None
    assert any("sessions" in line for line in result.blocked)


@pytest.mark.parametrize("present", [False, True])
def test_missing_or_empty_tree_is_silent(tmp_path: Path, present: bool) -> None:
    if present:
        root_of(tmp_path).mkdir(parents=True)
    result = probe(tmp_path)
    assert result.findings == ()
    assert result.blocked == ()


def test_small_stale_total_is_clean(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "s" / "1" / "note.txt", size=10)
    result = probe(tmp_path)
    assert result.findings == ()
    assert any("under threshold" in line for line in result.clean)


def test_walk_error_is_reported_not_counted_as_zero(tmp_path: Path) -> None:
    write(root_of(tmp_path) / "s" / "555555555555" / "blob.bin", size=BIG)

    def failing(path, **kwargs) -> TreeMeasure:
        return TreeMeasure(str(path), True, 0, 0, error="access denied")

    result = probe(tmp_path, measure=failing)
    assert result.findings == ()
    assert any("access denied" in line for line in result.blocked)
    assert not result.clean
    assert result.raw["lower_bound"] is True


def test_file_cap_leaves_the_entry_unjudged(tmp_path: Path) -> None:
    root = root_of(tmp_path)
    write(root / "s" / "a-small" / "blob.bin", size=BIG)
    for index in range(4):
        write(root / "s" / "b-capped" / f"{index}.bin", size=BIG)
    budget = claude_temp.Budget(entry_files=2, check_interval=1)
    result = probe(tmp_path, budget=budget)
    (finding,) = of_kind(result, STALE_KIND)
    assert finding.reclaim_bytes == BIG
    assert finding.what.startswith("At least ")
    assert result.raw["lower_bound"] is True
    assert result.raw["unexamined_count"] == 1
    assert any("lower bound" in line for line in result.blocked)


def test_total_time_budget_stops_the_scan(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        write(root_of(tmp_path) / "s" / name / "blob.bin", size=BIG)
    ticks = iter(range(0, 1000, 10))
    budget = claude_temp.Budget(total_seconds=15)
    result = probe(tmp_path, budget=budget, clock=lambda: float(next(ticks)))
    assert result.raw["unexamined_count"] >= 1
    assert result.raw["lower_bound"] is True
    assert any("lower bound" in line for line in result.blocked)


def git(path: Path, *arguments: str) -> None:
    subprocess.run(
        (
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *arguments,
        ),
        check=True,
        capture_output=True,
    )


def pushed_clone(tmp_path: Path, checkout: Path) -> Path:
    """A clean clone whose one commit is on a remote outside the temp tree."""
    remote = tmp_path / "remote.git"
    subprocess.run(
        ("git", "init", "--bare", "-b", "main", str(remote)),
        check=True,
        capture_output=True,
    )
    checkout.mkdir(parents=True)
    git(checkout, "init", "-b", "main")
    write(checkout / "file.txt", text="one\n")
    git(checkout, "add", "file.txt")
    git(checkout, "commit", "-m", "one")
    git(checkout, "remote", "add", "origin", str(remote))
    git(checkout, "push", "origin", "main")
    write(checkout / "ballast.bin", size=BIG)
    write(checkout / ".git" / "info" / "exclude", text="ballast.bin\n")
    return checkout


def test_clean_pushed_checkout_is_reclaimable(tmp_path: Path) -> None:
    entry = root_of(tmp_path) / "s" / "clean"
    pushed_clone(tmp_path, entry / "scratchpad" / "clone")
    age_tree(entry)
    result = probe(tmp_path)
    assert result.raw["review_entries"] == []
    assert entry_paths(result, "stale_entries") == [str(entry)]


@pytest.mark.parametrize("state", ["dirty", "unpushed", "stash", "detached"])
def test_checkout_with_unsaved_work_needs_review(tmp_path: Path, state: str) -> None:
    entry = root_of(tmp_path) / "s" / state
    checkout = pushed_clone(tmp_path, entry / "scratchpad" / "clone")
    if state == "dirty":
        write(checkout / "file.txt", text="changed\n")
    elif state == "stash":
        write(checkout / "file.txt", text="changed\n")
        git(checkout, "stash")
    else:
        if state == "detached":
            git(checkout, "checkout", "--detach")
        git(checkout, "commit", "--allow-empty", "-m", "local only")
    age_tree(entry)
    result = probe(tmp_path)
    assert of_kind(result, STALE_KIND) == []
    (finding,) = of_kind(result, REVIEW_KIND)
    assert finding.reclaim_bytes == 0
    assert "200.0 MB" in finding.what
    assert finding.classification == "needs-judgment"
    assert entry_paths(result, "review_entries") == [str(entry)]


def test_linked_worktree_is_flagged_not_reclaimable(tmp_path: Path) -> None:
    main = pushed_clone(tmp_path, tmp_path / "repository")
    entry = root_of(tmp_path) / "s" / "linked"
    entry.mkdir(parents=True)
    git(main, "worktree", "add", "-b", "side", str(entry / "tree"))
    write(entry / "tree" / "ballast.bin", size=BIG)
    age_tree(entry)
    result = probe(tmp_path)
    assert of_kind(result, STALE_KIND) == []
    assert "worktree" in of_kind(result, REVIEW_KIND)[0].evidence


def test_repository_with_outside_worktree_needs_review(tmp_path: Path) -> None:
    entry = root_of(tmp_path) / "s" / "parent"
    checkout = pushed_clone(tmp_path, entry / "clone")
    git(checkout, "worktree", "add", "-b", "side", str(tmp_path / "outside"))
    age_tree(entry)
    result = probe(tmp_path)
    assert entry_paths(result, "review_entries") == [str(entry)]


def test_bare_repository_needs_review(tmp_path: Path) -> None:
    entry = root_of(tmp_path) / "s" / "mirror"
    subprocess.run(
        ("git", "init", "--bare", str(entry / "backup.git")),
        check=True,
        capture_output=True,
    )
    write(entry / "blob.bin", size=BIG)
    age_tree(entry)
    result = probe(tmp_path)
    assert of_kind(result, STALE_KIND) == []
    assert "bare" in of_kind(result, REVIEW_KIND)[0].evidence


def test_failed_git_probe_needs_review(tmp_path: Path) -> None:
    entry = root_of(tmp_path) / "s" / "broken"
    write(entry / "clone" / ".git" / "HEAD", text="garbage")
    write(entry / "blob.bin", size=BIG)

    def failing(argv, **kwargs) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=128, stderr="dubious owner")

    result = probe(tmp_path, runner=failing)
    assert of_kind(result, STALE_KIND) == []
    assert "dubious owner" in of_kind(result, REVIEW_KIND)[0].evidence


@pytest.mark.parametrize(
    ("os_name", "variables", "expected"),
    [
        ("linux", {}, ["/tmp/claude-7"]),
        ("linux", {"TMPDIR": "/var/t"}, ["/var/t/claude-7"]),
        ("macos", {"TMPDIR": "/var/folders/x"}, ["/private/tmp/claude-7"]),
        (
            "linux",
            {"CLAUDE_CODE_TMPDIR": "/data"},
            ["/data/claude-7", "/tmp/claude-7"],
        ),
        ("windows", {"TEMP": "C:\\T"}, ["C:\\T\\claude"]),
        ("windows", {"LOCALAPPDATA": "C:\\L"}, ["C:\\L\\Temp\\claude"]),
    ],
)
def test_temp_roots_per_operating_system(
    os_name: str, variables: dict, expected: list
) -> None:
    host = locations.Environment(os_name, "/model/home", variables)
    assert claude_temp.temp_roots(host, user_id=lambda: 7) == expected


def test_measure_tree_stops_at_the_first_recent_file(tmp_path: Path) -> None:
    write(tmp_path / "new.bin", mtime=RECENT)
    measured = measure_tree(tmp_path, recent_after=NOW - 7 * DAY)
    assert measured.recent is True


def test_measure_tree_collects_marker_names(tmp_path: Path) -> None:
    write(tmp_path / "a" / ".git", text="gitdir: elsewhere")
    measured = measure_tree(tmp_path, marker_names=frozenset({".git"}))
    assert measured.markers == (str(tmp_path / "a" / ".git"),)
    assert measured.recent is False


def test_disk_section_includes_the_finding(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def fake(environment, **kwargs):
        calls.append(environment.os_name)
        return claude_temp.SectionResult(
            clean=("claude temp probed",), raw={"stale_bytes": 0}
        )

    monkeypatch.setattr(claude_temp, "probe", fake)

    def absent(argv, **kwargs) -> ProcResult:
        return ProcResult(argv=tuple(argv), exit_code=-1, error="absent")

    class FakeWindowsProbes:
        def is_elevated(self) -> bool:
            return False

        def command(self, argv, timeout: int = 15) -> ProcResult:
            return absent(argv)

        def query(self, name: str) -> list:
            return []

        def registry_values(self, hive: str, path: str) -> dict:
            return {}

    linux = disk.run(
        locations.Environment("linux", str(tmp_path), {}),
        runner=absent,
        directory_exists=lambda path: False,
    )
    windows = windows_disk.run(
        locations.Environment("windows", str(tmp_path), {}),
        probes=FakeWindowsProbes(),
        runner=absent,
        directory_exists=lambda path: False,
        file_exists=lambda path: False,
        list_dir=lambda path: [],
    )
    assert calls == ["linux", "windows"]
    for result in (linux, windows):
        assert "claude temp probed" in result.clean
        assert result.raw["claude_temp"] == {"stale_bytes": 0}
