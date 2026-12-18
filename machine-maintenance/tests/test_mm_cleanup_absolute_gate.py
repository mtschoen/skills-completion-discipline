"""The Python cleanup refuses a manifest target that is not absolute.

A relative or empty ``path`` resolves against the runner's working directory,
so the directory cleanup acts on is not the one the owner approved. This pins
the gate the Windows cleanup runner has (``test_windows_absolute_targets.py`` runs that
script and ``mm.py`` through the same cases) in the shared runner, for both
operating-system names, and in the one handler that did not check it.

Every target lives inside the pytest temporary directory, and the runner's
working directory is a directory inside it as well.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mm import locations
from mm.cleanup import deletion, runner

OS_NAMES = ["linux", "windows"]

# id: (manifest path, file that path would reach from the working directory)
# The last two are not fully qualified under Windows rules and name no file on
# a POSIX host, so they have no file to protect; the disk snapshot covers them.
AMBIGUOUS_PATHS = {
    "relative-parent": ("../outside/target.tmp", "../outside/target.tmp"),
    "relative-cwd": ("target.tmp", "target.tmp"),
    "empty": ("", "target.tmp"),
    "drive-relative": ("C:target.tmp", None),
    "rooted-without-drive": ("\\target.tmp", None),
}


def _environment(tmp_path: Path, os_name: str) -> locations.Environment:
    return locations.Environment(
        os_name=os_name,
        home=str(tmp_path / "home"),
        variables={"HOME": str(tmp_path / "home")},
    )


def _manifest(tmp_path: Path, items: list[dict]) -> tuple[Path, Path]:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(items), encoding="utf-8")
    return manifest, tmp_path / "cleanup-log.jsonl"


def _item(path: str, **overrides: str) -> dict[str, str]:
    item = {
        "kind": "temp_file",
        "what": "Ambiguous target",
        "path": path,
        "action": path or "Ambiguous target",
        "classification": "safe-mechanical",
        "precondition": "none",
    }
    item.update(overrides)
    return item


def _records(log: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in log.read_text(encoding="utf-8").splitlines()
        if line
        if "outcome" in json.loads(line)
    ]


@pytest.fixture
def working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The runner's working directory, where a relative path would land."""
    directory = tmp_path / "work"
    directory.mkdir()
    monkeypatch.chdir(directory)
    monkeypatch.setattr(runner, "_free_space", lambda *_args: {})
    return directory


@pytest.mark.parametrize("execute", [False, True], ids=["dry-run", "execute"])
@pytest.mark.parametrize("os_name", OS_NAMES)
@pytest.mark.parametrize("case", sorted(AMBIGUOUS_PATHS))
def test_runner_refuses_a_target_that_is_not_absolute(
    tmp_path: Path,
    working_directory: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
    os_name: str,
    execute: bool,
) -> None:
    manifest_path, relative_target = AMBIGUOUS_PATHS[case]
    victim = working_directory / relative_target if relative_target else None
    if victim:
        victim.parent.mkdir(parents=True, exist_ok=True)
        victim.write_text("scratch", encoding="utf-8")
    manifest, log = _manifest(tmp_path, [_item(manifest_path)])
    before = sorted(path.name for path in tmp_path.rglob("*"))

    status = runner.run(manifest, log, execute, _environment(tmp_path, os_name))

    [record] = _records(log)
    assert record["outcome"] == "refused", record
    assert "not absolute" in record["stderr"], record
    assert status == runner.EXIT_REFUSED
    assert "not absolute" in capsys.readouterr().err
    if victim:
        assert victim.read_text(encoding="utf-8") == "scratch"
    after = sorted(path.name for path in tmp_path.rglob("*"))
    assert after == sorted([*before, "cleanup-log.jsonl"]), "cleanup touched the disk"


@pytest.mark.parametrize("os_name", OS_NAMES)
def test_runner_refuses_a_relative_target_before_its_precondition(
    tmp_path: Path, working_directory: Path, os_name: str
) -> None:
    (working_directory / "target-dir").mkdir()
    manifest, log = _manifest(
        tmp_path,
        [_item("target-dir", kind="cache_sublime_index", precondition="dir_empty")],
    )

    status = runner.run(manifest, log, False, _environment(tmp_path, os_name))

    [record] = _records(log)
    assert record["outcome"] == "refused", record
    assert status == runner.EXIT_REFUSED
    assert (working_directory / "target-dir").is_dir()


@pytest.mark.parametrize("os_name", OS_NAMES)
def test_runner_keeps_the_uv_cache_clean_refusal_first(
    tmp_path: Path, working_directory: Path, os_name: str
) -> None:
    manifest, log = _manifest(
        tmp_path, [_item("", kind="cache_uv", action="uv cache clean")]
    )

    status = runner.run(manifest, log, True, _environment(tmp_path, os_name))

    [record] = _records(log)
    assert record["outcome"] == "refused", record
    assert "uv cache clean" in record["stderr"], record
    assert "not absolute" not in record["stderr"], record
    assert status == runner.EXIT_REFUSED


@pytest.mark.parametrize("os_name", OS_NAMES)
def test_runner_continues_past_a_refused_target(
    tmp_path: Path, working_directory: Path, os_name: str
) -> None:
    (working_directory / "target.tmp").write_text("scratch", encoding="utf-8")
    approved = tmp_path / "approved" / "target.tmp"
    approved.parent.mkdir()
    approved.write_text("scratch", encoding="utf-8")
    manifest, log = _manifest(tmp_path, [_item("target.tmp"), _item(str(approved))])

    status = runner.run(manifest, log, True, _environment(tmp_path, os_name))

    outcomes = [record["outcome"] for record in _records(log)]
    assert outcomes == ["refused", "executed"]
    assert status == runner.EXIT_REFUSED
    assert (working_directory / "target.tmp").exists()
    assert not approved.exists()


@pytest.mark.parametrize("os_name", OS_NAMES)
def test_runner_still_dry_runs_an_absolute_target(
    tmp_path: Path, working_directory: Path, os_name: str
) -> None:
    approved = tmp_path / "approved" / "target.tmp"
    approved.parent.mkdir()
    approved.write_text("scratch", encoding="utf-8")
    manifest, log = _manifest(tmp_path, [_item(str(approved))])

    status = runner.run(manifest, log, False, _environment(tmp_path, os_name))

    [record] = _records(log)
    assert record["outcome"] == "dry_run", record
    assert status == runner.EXIT_OK
    assert approved.exists()


@pytest.mark.parametrize("case", sorted(AMBIGUOUS_PATHS))
def test_empty_worktree_parent_refuses_a_target_that_is_not_absolute(
    tmp_path: Path, working_directory: Path, case: str
) -> None:
    manifest_path, _ = AMBIGUOUS_PATHS[case]
    (working_directory / "rel-empty").mkdir()
    (tmp_path / "outside").mkdir()
    before = sorted(path.name for path in tmp_path.rglob("*"))
    for candidate in {manifest_path, "rel-empty", "../outside"}:
        outcome, reason = deletion.remove_empty_worktree_parent(
            candidate, _environment(tmp_path, "windows")
        )

        assert outcome == "refused", (candidate, reason)
        assert "not absolute" in reason, (candidate, reason)
    after = sorted(path.name for path in tmp_path.rglob("*"))
    assert after == before, "an empty directory was removed"
