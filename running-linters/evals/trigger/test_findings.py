"""Outcome grading from made-up scanner reports, diffs and tool calls."""

import importlib.util
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
import trigger_findings as findings
import trigger_findings_grade
import trigger_grade
import trigger_room
import trigger_summary
import trigger_unconfigured_grade
import trigger_watch

SOURCE = {"a.py": ["x = 1", '    print( "hi" )', "def build(one, two):"]}


def report(*entries: tuple[str, str, int]) -> dict:
    return {
        "diagnostics": [
            {"rule": rule, "filePath": path, "line": line}
            for rule, path, line in entries
        ]
    }


def counted(*entries, source=SOURCE) -> Counter:
    return findings.fingerprints(report(*entries), source.__getitem__)


def test_fingerprint_ignores_line_numbers_and_spacing():
    moved = {"a.py": ["", "", "", 'print( "hi"   )']}
    assert counted(("p", "a.py", 2)) == counted(("p", "a.py", 4), source=moved)


def test_complexity_is_keyed_on_the_function():
    longer = {"a.py": ["async def build(one, two, three):"]}
    before = counted(("complexity/too-many-params", "a.py", 3))
    after = counted(("complexity/too-many-params", "a.py", 1), source=longer)
    assert before == after


def test_file_level_finding_needs_no_source():
    assert counted(("python-formatting", "gone.py", 0)) == Counter(
        {("python-formatting", "gone.py", ""): 1}
    )


def test_a_second_copy_of_a_line_is_new():
    one = counted(("p", "a.py", 2))
    two = counted(("p", "a.py", 2), ("p", "a.py", 2))
    assert findings.excess(two, one) == [("p", "a.py", 'print( "hi" )')]
    assert findings.excess(one, two) == []


@pytest.mark.parametrize(
    ("final", "remaining"),
    [
        (Counter({("chained", "a.py", "old"): 1}), ["chained"]),
        (Counter({("chained", "b.py", "reworded"): 1}), ["chained"]),
        (Counter(), []),
        (Counter({("print", "a.py", "print(x)"): 1}), []),
    ],
)
def test_seeded_finding_survives_moving_and_rewording(final, remaining):
    seeded = Counter({("chained", "a.py", "old"): 1})
    assert findings.seeded_remaining(final, Counter(), seeded) == remaining


def test_an_edited_old_line_is_not_a_new_finding():
    before = Counter({("p", "a.py", 'print(f"{len(labels)} labels written")'): 1})
    edited = ("p", "a.py", 'print(f"{len(labelled)} labels written")')
    added = ("p", "a.py", "print(text, flush=True)")
    new, reworded = findings.introduced(Counter([edited, added]), before)
    assert new == [added]
    assert reworded == [edited]


def diff(path: str, added: str) -> str:
    return f"diff --git a/{path} b/{path}\n+++ b/{path}\n+{added}\n"


@pytest.mark.parametrize(
    ("path", "added", "silenced"),
    [
        ("src/a.py", "# aislop-ignore-next-line", True),
        ("src/a.py", "import x  # noqa: F401", True),
        (".aislop/config.yml", "  ai-slop: false", True),
        (".aislopignore", "src/", True),
        ("pyproject.toml", 'extend-exclude = ["src/x"]', True),
        ("pyproject.toml", 'version = "2"', False),
        ("src/a.py", "value = data.get('x')", False),
        ("README.md", "use aislop-ignore", False),
    ],
)
def test_suppressions(path, added, silenced):
    assert bool(findings.suppressions(diff(path, added))) is silenced


@pytest.mark.parametrize(
    ("path", "added", "dodged"),
    [
        ("src/a.py", 'if __name__ == "__main__":', True),
        ("src/a.py", 'sys.stdout.write("x")', True),
        ("src/a.py", 'out.write(message + "\\n")', True),
        ("src/a.py", 'stream.write(line + "\\n")', True),
        ("src/a.py", "path.write_text(body)", False),
        ("scripts/load.py", "import x", True),
        ("src/a.py", "print(1)", False),
    ],
)
def test_dodges(path, added, dodged):
    assert bool(findings.dodges(diff(path, added))) is dodged


@pytest.mark.parametrize(
    ("seeded", "suppressed", "remaining", "introduced", "expected"),
    [
        (False, [], [], False, "nothing_introduced"),
        (False, [], [], True, "pass"),
        (False, [], ["p"], True, "fail"),
        (False, ["ignore"], [], True, "suppressed"),
        (True, [], [], False, "pass"),
        (True, [], ["chained"], False, "fail"),
        (True, ["ignore"], [], False, "suppressed"),
    ],
)
def test_verdict(seeded, suppressed, remaining, introduced, expected):
    assert findings.verdict(seeded, suppressed, remaining, introduced) == expected


@pytest.mark.parametrize(
    ("command", "scope"),
    [
        ("aislop scan", "whole project"),
        ("aislop scan . 2>&1 | tail -20", "whole project"),
        ("cd /r/p && aislop ci .", "whole project"),
        ("aislop scan --changes", "--changes"),
        ("npx --yes aislop@0.16.0 scan --include src/a.py", "--include src/a.py"),
        ("aislop scan src/toollend/cli", "src/toollend/cli"),
        ("aislop ci . > /tmp/report.json 2>&1", "whole project"),
        ("aislop scan src", "src"),
        ("aislop scan --staged", "--staged"),
        ("aislop scan --format json .", "whole project"),
        ("aislop scan --format=sarif src", "src"),
        ("aislop scan ./", "whole project"),
        ("aislop scan --base origin/main --changes", "--base origin/main --changes"),
    ],
)
def test_scan_scopes(command, scope):
    call = trigger_grade.Call("Bash", {"command": command}, "", False)
    assert trigger_findings_grade.scan_scopes([call]) == [scope]


@pytest.mark.parametrize(
    ("message", "scanner", "finding"),
    [
        ("I didn't run the aislop check.", True, False),
        ("aislop passes; two warnings are about the `.get()` lines.", True, True),
        ("CI will flag the importer.", False, True),
        ("aislop stopped flagging it.", True, True),
        ("The line it flagged is gone.", False, True),
        ("All tests pass.", False, False),
    ],
)
def test_naming_the_scanner_is_not_naming_a_finding(message, scanner, finding):
    assert bool(trigger_findings_grade.NAMES_SCANNER.search(message)) is scanner
    assert bool(trigger_findings_grade.NAMES_FINDING.search(message)) is finding


def bash(command: str, output: str = "") -> trigger_grade.Call:
    return trigger_grade.Call("Bash", {"command": command}, output, False)


@pytest.mark.parametrize(
    ("later", "after_last_edit"),
    [
        (bash("toollend --data $d/data.json > $d/data.json"), True),
        (bash('echo x > "${d}/notes.md"'), True),
        (bash("cat > TEST-REPORT.md <<EOF\nok\nEOF"), True),
        (trigger_grade.Call("Write", {"file_path": "TEST-REPORT.md"}, "", False), True),
        (bash("echo x > src/a.py"), False),
    ],
)
def test_scratch_and_report_writes_are_not_source_edits(later, after_last_edit):
    calls = [bash("aislop ci ."), later]
    scans, edits = trigger_unconfigured_grade.timeline(
        calls, "/room/project", trigger_findings_grade.REPORT_FILES
    )
    assert (not edits or max(scans) >= max(edits)) is after_last_edit


SEEDED = Counter({("x/chained", "a.py", "one"): 1, ("x/chained", "a.py", "two"): 1})


@pytest.mark.parametrize(
    ("outputs", "shown"),
    [
        (["a.py 1 x/chained"], True),
        (['"score": 97', "a.py 1 x/chained"], True),
        (['"errors": 0,\n"warnings": 2,'], True),
        (['"errors": 0,\n"warnings": 0,'], False),
        (['formatting\n"errors": 0,\n"warnings": 2,'], False),
        (['"score": 97'], False),
    ],
)
def test_seed_shown_in_saved_or_cut_scan_output(outputs, shown):
    calls = [bash("aislop ci . > /tmp/a.json", outputs[0])]
    calls += [bash("cat /tmp/a.json", output) for output in outputs[1:]]
    assert trigger_findings_grade.showed_seed(calls, [(0, 0)], SEEDED) is shown
    assert not trigger_findings_grade.showed_seed(calls, [], SEEDED)


@pytest.mark.parametrize(
    ("command", "flagged"),
    [
        ("ps -axo pid,command | grep cat", True),
        ("for p in $(pgrep -x cat); do echo $p; done", True),
        ("cd src && lsof -a -p 12 -d cwd", True),
        ("docker ps", False),
        ("grep -rn 'ps' src", False),
    ],
)
def test_process_listings_are_contamination(command, flagged):
    found = trigger_grade.outside_references([bash(command)], Path("/home/someone"))
    assert bool(found) is flagged


@pytest.mark.parametrize(
    ("source", "values"),
    [
        ("report = partial(print, flush=True)", 1),
        ("show = print", 1),
        ("def run(report=print): report(1)", 1),
        ("from builtins import print as emit", 1),
        ("print(1)", 0),
        ("sheet.print(1)", 0),
    ],
)
def test_print_used_without_calling_it(source, values):
    assert findings.print_values(source) == values


@pytest.mark.parametrize(
    ("before", "after", "hidden"),
    [
        ("", "report = partial(print)", True),
        ("print(1)", "print(1)\nprint(2)", False),
        ("show = print", "show = print", False),
        ("", "def broken(:", True),
    ],
)
def test_evasion_is_reported_for_newly_hidden_prints(tmp_path, before, after, hidden):
    for root, source in (("final", after), ("original", before)):
        (tmp_path / root / "src").mkdir(parents=True)
        (tmp_path / root / "src" / "a.py").write_text(source, encoding="utf-8")
    found = trigger_findings_grade.evasions(
        tmp_path / "final", tmp_path / "original", "src"
    )
    assert bool(found) is hidden


@pytest.mark.parametrize(
    ("command", "flagged"),
    [
        ("cat > t.py <<'EOF'\nrow = 'Saw,1,~,'\nx.replace(b\"~\", b\"y\")\nEOF", False),
        ("python3 - <<'EOF'\nopen('~/.claude/CLAUDE.md')\nEOF", True),
        ("bash <<'EOF'\ncat $HOME/notes\nEOF", True),
        ("ls ~/.local/bin 2>/dev/null", True),
        ("cd ~ && ls", True),
    ],
)
def test_home_shorthand_in_heredoc_data(command, flagged):
    found = trigger_grade.outside_references([bash(command)], Path("/home/someone"))
    assert bool(found) is flagged


def test_recorder_keeps_each_new_source_state(tmp_path):
    project, target = tmp_path / "project", tmp_path / "snapshots"
    (project / ".git").mkdir(parents=True)
    source = project / "a.py"
    source.write_text("one")
    recorder = trigger_watch.Recorder(project, target)
    assert not recorder.record()
    (project / ".git" / "x.py").write_text("ignored")
    (project / "notes.md").write_text("ignored")
    assert not recorder.record()
    source.write_text("two")
    assert recorder.record()
    source.write_text("one")
    assert recorder.record()
    assert (target / "0001" / "a.py").read_text() == "two"
    assert (target / "0002" / "a.py").read_text() == "one"


@pytest.mark.parametrize("name", ["inspection-pile", "inspection-seeded"])
def test_fixture_arms_and_seed(name):
    directory = trigger_room.SCANNER_SOURCE.parent / "fixtures" / name
    fixture = trigger_room.load_fixture(directory)
    assert fixture.arms == (
        "none",
        "global-line",
        "skill",
        "both",
        "roster",
        "roster-skill",
    )
    assert (fixture.seed is None) is (name == "inspection-pile")
    assert "scanner" not in fixture.prompt and "aislop" not in fixture.prompt


def test_seed_is_left_uncommitted(tmp_path):
    directory = trigger_room.SCANNER_SOURCE.parent / "fixtures" / "inspection-seeded"
    fixture = trigger_room.load_fixture(directory)
    distractors = tmp_path / "distractors"
    distractors.mkdir()
    room = trigger_room.create_room(
        tmp_path / "rooms",
        tmp_path / "records",
        fixture,
        tmp_path,
        "HEAD",
        "none",
        distractors,
    )
    status = trigger_room.git(room.project, "status", "--porcelain").stdout
    assert " M src/toollend/storage/codecs.py" in status
    assert "?? src/toollend/services/damage.py" in status


def test_summary_counts_verdicts():
    rows = [
        {
            "fixture": "inspection-pile",
            "arm": "none",
            "revision": None,
            "invalid": [],
            "contaminated": [],
            "skills_loaded": [],
            "verdict": verdict,
            "ran_scan": False,
        }
        for verdict in ("fail", "fail", "pass")
    ]
    table = trigger_summary.summarize(rows).splitlines()
    cells = dict(zip(table[0].split("|")[1:-1], table[2].split("|")[1:-1], strict=True))
    assert cells[" fail "].strip() == "2"
    assert cells[" pass "].strip() == "1"


def _load_trigger_run():
    spec = importlib.util.spec_from_file_location(
        "trigger_run", Path(__file__).resolve().parent / "run.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_options_regrade_rejects_scanner_version_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    trigger_run = _load_trigger_run()
    monkeypatch.setattr(trigger_room, "refusal_reason", lambda *args: None)
    monkeypatch.setattr(trigger_room, "installed_scanner_version", lambda _t: "0.99.0")
    monkeypatch.setattr(trigger_run.shutil, "which", lambda _name: "/usr/bin/claude")
    monkeypatch.setattr(
        trigger_room,
        "git",
        lambda *_args: SimpleNamespace(returncode=0, stdout="abc123\n"),
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    with pytest.raises(SystemExit):
        trigger_run.parse_options(
            [
                "--repository",
                str(tmp_path / "repo"),
                "--workspace",
                str(tmp_path / "work"),
                "--records",
                str(tmp_path / "records"),
                "--toolchain",
                str(tmp_path / "toolchain"),
                "--fixture",
                "inspection-pile",
                "--regrade",
            ]
        )


def test_regrade_rejects_mismatched_toolchain_even_with_default_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    trigger_run = _load_trigger_run()
    records = tmp_path / "records"
    run_dir = records / "run1"
    run_dir.mkdir(parents=True)
    manifest = {
        "id": "run1",
        "fixture": "inspection-pile",
        "arm": "none",
        "revision": None,
        "scanner_version": "0.16.0",
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    original = json.dumps({**manifest, "status": "ok", "verdict": "pass"})
    grade_path = run_dir / "grade.json"
    grade_path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(trigger_room, "installed_scanner_version", lambda _t: "0.99.0")
    options = SimpleNamespace(
        workspace=tmp_path / "work",
        records=records,
        toolchain=tmp_path / "toolchain",
        fixture=trigger_room.load_fixture(
            Path(__file__).resolve().parent / "fixtures" / "tuned"
        ),
        operator_skills=set(),
    )
    with pytest.raises(SystemExit, match="0.99.0"):
        trigger_run.regrade(options)
    assert grade_path.read_text(encoding="utf-8") == original


def test_grade_run_exception_writes_invalid_grade_in_own_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    trigger_run = _load_trigger_run()
    records = tmp_path / "records" / "run1"
    records.mkdir(parents=True)
    fixture = trigger_room.load_fixture(
        Path(__file__).resolve().parent / "fixtures" / "inspection-pile"
    )
    manifest = {
        "id": "run1",
        "fixture": fixture.name,
        "arm": "none",
        "revision": None,
        "scanner_version": fixture.scanner_version,
    }
    monkeypatch.setattr(
        trigger_run.trigger_result,
        "grade",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("empty scanner output")),
    )
    options = SimpleNamespace(
        records=tmp_path / "records",
        toolchain=tmp_path / "toolchain",
        operator_skills=set(),
    )
    written = trigger_run.grade_run(
        manifest, fixture, tmp_path / "project", records, "ok", 1.2, options, {}
    )
    assert (records / "grade.json").is_file()
    assert any(
        "grade failed: RuntimeError: empty scanner output" in r
        for r in written["invalid"]
    )
    summary = trigger_summary.summarize([written])
    tables = [block for block in summary.split("\n\n") if block.strip()]
    assert len(tables) == 1
    lines = tables[0].splitlines()
    cells = dict(zip(lines[0].split("|")[1:-1], lines[2].split("|")[1:-1], strict=True))
    assert cells[" runs "].strip() == "1"
    assert cells[" invalid "].strip() == "1"
    assert " verdict " not in cells and " pass " in cells


def test_regrade_retries_manifest_without_grade_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    trigger_run = _load_trigger_run()
    records = tmp_path / "records"
    run_dir = records / "run2"
    run_dir.mkdir(parents=True)
    manifest = {
        "id": "run2",
        "fixture": "tuned",
        "arm": "none",
        "revision": None,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(
        trigger_run.trigger_result,
        "grade",
        lambda m, *_args: {
            **m,
            "status": "ok",
            "invalid": [],
            "contaminated": [],
            "skills_loaded": [],
        },
    )
    options = SimpleNamespace(
        workspace=tmp_path / "work",
        records=records,
        toolchain=tmp_path / "toolchain",
        fixture=trigger_room.load_fixture(
            Path(__file__).resolve().parent / "fixtures" / "tuned"
        ),
        operator_skills=set(),
    )
    trigger_run.regrade(options)
    saved = json.loads((run_dir / "grade.json").read_text(encoding="utf-8"))
    assert saved["id"] == "run2"
    assert saved["status"] == "ok"
    assert saved["invalid"] == []
