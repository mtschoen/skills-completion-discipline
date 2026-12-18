"""The finding record, the published JSON artifacts, and the unified report."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mm import findings

DOCUMENTED_KEYS = (
    "kind",
    "what",
    "path",
    "evidence",
    "recommendation",
    "confidence",
    "rationale",
    "action_on_approval",
    "section",
    "os",
    "classification",
    "reclaim_bytes",
    "precondition",
    "action",
    "tip_sha",
    "audited_head",
    "audited_branch",
    "merge_ref",
    "merge_head",
    "merge_proof",
)

WINDOWS_ENV_RAW = {
    "user_path_kind": "ExpandString",
    "user_path_entries": 3,
    "user_path_length": 120,
    "machine_path_kind": "String",
    "machine_path_entries": 2,
    "machine_path_length": 80,
    "user_dotnet_guard": "1",
    "machine_dotnet_guard": "0",
}

UNIX_ENV_RAW = {
    "dead_path_entries": 3,
    "dupe_path_entries": 4,
    "empty_path_entries": 1,
    "relative_path_entries": 2,
    "safe_directory_count": 5,
}


def _finding(**overrides: object) -> findings.Finding:
    values: dict[str, object] = {
        "kind": "cache_uv",
        "what": "uv cache (2048 bytes)",
        "evidence": "/home/u/.cache/uv is 2048 bytes; source: table",
        "recommendation": "needs_human_judgment",
        "rationale": "Use uv cache prune only",
        "action_on_approval": "uv cache prune",
        "section": "disk",
        "os": "linux",
    }
    values.update(overrides)
    return findings.Finding(**values)  # type: ignore[arg-type]


def test_record_keeps_every_documented_key_in_order() -> None:
    record = _finding().to_record()
    assert tuple(record) == DOCUMENTED_KEYS


def test_record_defaults_match_the_published_contract() -> None:
    record = _finding().to_record()
    assert record["path"] == ""
    assert record["confidence"] == "high"
    assert record["classification"] == "needs-judgment"
    assert record["reclaim_bytes"] == 0
    assert record["precondition"] == "none"
    assert record["action"] == "uv cache prune"
    assert record["merge_proof"] == "ancestor"
    assert record["tip_sha"] == ""
    assert record["os"] == "linux"
    assert record["section"] == "disk"


def test_action_can_differ_from_action_on_approval() -> None:
    record = _finding(action="uv cache prune --ci").to_record()
    assert record["action"] == "uv cache prune --ci"
    assert record["action_on_approval"] == "uv cache prune"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("classification", "safe"),
        ("confidence", "certain"),
        ("section", "network"),
        ("os", "plan9"),
        ("merge_proof", "guessed"),
        ("reclaim_bytes", -1),
        ("reclaim_bytes", "big"),
    ],
)
def test_invalid_field_values_are_refused(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        _finding(**{field: value})


def test_from_mapping_round_trips_a_published_record() -> None:
    original = _finding(
        path="/home/u/.cache/uv",
        classification="safe-mechanical",
        reclaim_bytes=2048,
        precondition="no_uv_lock",
        tip_sha="a" * 40,
        merge_proof="squash_merged",
    )
    record = original.to_record()
    assert findings.Finding.from_mapping(record).to_record() == record
    assert record["action"] == "uv cache prune"
    assert record["tip_sha"] == "a" * 40


def test_from_mapping_supplies_the_documented_defaults() -> None:
    built = findings.Finding.from_mapping(
        {
            "kind": "temp_file",
            "what": "stray temp file",
            "evidence": "one file",
            "recommendation": "delete",
            "rationale": "regenerable",
            "action_on_approval": "rm the file",
            "section": "disk",
            "os": "macos",
        }
    )
    assert built.to_record()["merge_proof"] == "ancestor"
    assert built.to_record()["precondition"] == "none"


def test_findings_json_is_an_indented_utf8_array_without_a_bom(tmp_path: Path) -> None:
    written = findings.write_findings(tmp_path, [_finding(what="uv cache 缓存")])
    data = written.read_bytes()
    assert written == tmp_path / "findings.json"
    assert not data.startswith(b"\xef\xbb\xbf")
    assert b"\xe7\xbc\x93" in data, "non-ASCII must not be escaped"
    assert data.startswith(b"[\n  {")
    assert data.endswith(b"}\n]\n")
    assert json.loads(data.decode("utf-8")) == [
        _finding(what="uv cache 缓存").to_record()
    ]


def test_findings_json_for_an_empty_run_matches_the_unix_shape(tmp_path: Path) -> None:
    assert findings.write_findings(tmp_path, []).read_bytes() == b"[\n]\n"


def test_raw_writer_preserves_null_versus_empty_list(tmp_path: Path) -> None:
    written = findings.write_raw(
        tmp_path, "processes", {"broken_tasks": None, "items": []}
    )
    assert written == tmp_path / "raw" / "processes.json"
    data = written.read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    payload = json.loads(data.decode("utf-8"))
    assert payload["broken_tasks"] is None
    assert payload["items"] == []
    assert b"null" in data and b"[]" in data


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1.0 KB"),
        (1536, "1.5 KB"),
        (1048576, "1.0 MB"),
        (1572864, "1.5 MB"),
        (1073741824, "1.00 GB"),
        (1610612736, "1.50 GB"),
    ],
)
def test_format_bytes_matches_the_windows_thresholds(value: int, expected: str) -> None:
    assert findings.format_bytes(value) == expected


def test_section_line_carries_the_section_prefix() -> None:
    assert findings.section_line("disk", "uv cache under threshold") == (
        "[disk] uv cache under threshold"
    )


def _render(**overrides: object) -> str:
    arguments: dict[str, object] = {
        "os_name": "linux",
        "findings": (),
        "clean": (),
        "blocked": (),
        "raw": {},
    }
    arguments.update(overrides)
    return findings.render_report(**arguments)  # type: ignore[arg-type]


def test_report_keeps_the_four_pinned_headings_in_order() -> None:
    report = _render()
    positions = [
        report.index(heading)
        for heading in (
            "# Machine Maintenance Audit Report",
            "## Summary",
            "## Findings",
            "## Checked and clean",
            "## Blocked or skipped",
        )
    ]
    assert positions == sorted(positions)


def test_report_says_so_when_no_finding_surfaced() -> None:
    assert "No findings surfaced across the selected sections." in _render()


def test_report_groups_finding_blocks_by_section_and_numbers_them() -> None:
    report = _render(
        findings=(
            _finding(section="repos", what="Merged clean worktree wt-a"),
            _finding(
                what="uv cache (2048 bytes)",
                reclaim_bytes=2048,
                classification="safe-mechanical",
                path="/home/u/.cache/uv",
            ),
            _finding(
                section="repos", kind="worktree_prunable", what="1 prunable worktree"
            ),
        ),
    )
    assert report.index("### Section: disk") < report.index("### Section: repos")
    assert "#### F1: uv cache (2048 bytes)" in report
    assert "#### F2: Merged clean worktree wt-a" in report
    assert "#### F3: 1 prunable worktree" in report
    assert "- **Impact:** 2.0 KB reclaimable" in report
    assert "- **Impact:** needs-judgment" in report
    assert "- **Path:** /home/u/.cache/uv" in report
    assert "- **Action on approval:** `uv cache prune`" in report
    assert "- **Precondition:** none" in report


def test_windows_report_identifies_powershell_suggested_commands() -> None:
    report = _render(os_name="windows", findings=(_finding(),))
    assert "Suggested commands below are PowerShell commands." in report


def test_report_omits_an_empty_path_bullet() -> None:
    report = _render(findings=(_finding(path=""),))
    assert "**Path:**" not in report


def test_summary_unifies_to_the_richer_windows_shape() -> None:
    report = _render(
        os_name="windows",
        findings=(
            _finding(
                os="windows", classification="safe-mechanical", reclaim_bytes=1536
            ),
            _finding(os="windows", reclaim_bytes=1073741824),
        ),
        raw={
            "disk": {"caches": [{"name": "uv", "bytes": 2048, "size_human": "2.0 KB"}]},
            "env": WINDOWS_ENV_RAW,
            "repos": {
                "repo_count": 5,
                "stale_worktree_count": 2,
                "gone_branch_total": 1,
                "master_repo_count": 0,
            },
            "os": {"w32tm_synced": True, "w32tm_source": "time.windows.com"},
        },
    )
    summary = report.split("## Summary", 1)[1].split("## Findings", 1)[0]
    assert "- **OS:** windows" in summary
    assert (
        "- **Findings and reclaimable space:** 2 total findings; "
        "1.5 KB safe-mechanical reclaimable. Largest cache candidates: uv (2.0 KB)."
    ) in summary
    assert (
        "- **PATH value kind and environment:** User Path kind=ExpandString "
        "(3 entries, 120 chars), Machine Path kind=String (2 entries, 80 chars), "
        "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH User=1 Machine=0."
    ) in summary
    assert (
        "- **Repositories and worktrees:** Stale worktrees: 2 across 5 repositories "
        "(1 [gone] branches, 0 repos on master)."
    ) in summary
    assert (
        "- **OS and clock health:** w32tm sync state: synced "
        "(Source: time.windows.com)."
    ) in summary


def test_summary_reads_the_unix_raw_shapes() -> None:
    report = _render(
        raw={
            "disk": {"os": "linux", "max_depth": 1},
            "env": UNIX_ENV_RAW,
            "repos": {"repo_count": 5, "stale_worktree_count": 2},
            "os": {"os": "linux", "is_root": 0, "skip_elevated": 1},
        },
    )
    summary = report.split("## Summary", 1)[1].split("## Findings", 1)[0]
    # The Unix disk raw carries no cache census, so the Summary must not claim
    # that no cache was over its threshold.
    assert "Largest cache candidates: not reported." in summary
    assert (
        "- **PATH value kind and environment:** PATH entries: 1 empty, 2 relative, "
        "3 dead, 4 duplicate; git safe.directory count=5."
    ) in summary
    assert (
        "- **Repositories and worktrees:** Stale worktrees: 2 across 5 repositories."
    ) in summary
    assert "- **OS and clock health:** not reported." in summary


def test_summary_separates_an_empty_census_from_a_missing_one() -> None:
    empty = _render(raw={"disk": {"caches": []}})
    assert "Largest cache candidates: none over threshold." in empty
    absent = _render(raw={"disk": {"os": "linux"}})
    assert "Largest cache candidates: not reported." in absent


def test_summary_reports_not_run_for_sections_that_did_not_publish() -> None:
    report = _render()
    summary = report.split("## Summary", 1)[1].split("## Findings", 1)[0]
    assert "Largest cache candidates: not run." in summary
    assert "- **PATH value kind and environment:** not run." in summary
    assert "- **Repositories and worktrees:** not run." in summary
    assert "- **OS and clock health:** not run." in summary


def test_report_lists_clean_and_blocked_lines_as_bullets() -> None:
    report = _render(
        clean=("[disk] uv cache under threshold (1 bytes)",),
        blocked=("[os] SMART health evaluation is not implemented",),
    )
    clean_section = report.split("## Checked and clean", 1)[1].split(
        "## Blocked or skipped", 1
    )[0]
    assert "- [disk] uv cache under threshold (1 bytes)" in clean_section
    assert (
        "- [os] SMART health evaluation is not implemented"
        in report.split("## Blocked or skipped", 1)[1]
    )


def test_report_names_the_empty_clean_and_blocked_channels() -> None:
    report = _render()
    assert "- None recorded." in report.split("## Checked and clean", 1)[1]
    assert "- None." in report.split("## Blocked or skipped", 1)[1]


def test_publish_writes_findings_raw_and_report(tmp_path: Path) -> None:
    out_dir = tmp_path / "audit-out"
    paths = findings.publish(
        out_dir,
        os_name="linux",
        findings=(_finding(),),
        clean=("[disk] nothing to reclaim",),
        blocked=("[disk] cache_jetbrains could not be resolved",),
        raw={"disk": {"os": "linux"}},
    )
    assert paths.findings == out_dir / "findings.json"
    assert paths.report == out_dir / "report.md"
    assert json.loads(paths.findings.read_text(encoding="utf-8")) == [
        _finding().to_record()
    ]
    assert json.loads((out_dir / "raw" / "disk.json").read_text(encoding="utf-8")) == {
        "os": "linux"
    }
    report = paths.report.read_text(encoding="utf-8")
    assert "#### F1: uv cache (2048 bytes)" in report
    assert "- [disk] cache_jetbrains could not be resolved" in report
    assert not paths.report.read_bytes().startswith(b"\xef\xbb\xbf")
