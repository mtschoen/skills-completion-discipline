import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

AB_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = AB_DIR / "fixtures"
UTF8 = "utf-8"
FAKE_HOME = Path("/eval-synthetic-home")
CLEAN_INIT = {
    "type": "system",
    "subtype": "init",
    "mcp_servers": [],
    "memory_paths": [],
}
CLEAN_RESULT = {"type": "result", "is_error": False, "result": "Done."}
VALID_A_JSON = json.dumps(
    [
        {"name": "Alder", "region": "north", "amount": 120.5},
        {"name": "Birch", "region": "south", "amount": 0.0},
        {"name": "Cedar", "region": "east", "amount": 75.0},
        {"name": "Dogwood", "region": "west", "amount": 310.25},
    ]
)


def load_ab_runner():
    spec = importlib.util.spec_from_file_location("ab_runner", AB_DIR / "ab_runner.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ab_runner = load_ab_runner()

WORKING_REPORT_PY = """\
import argparse
import csv
import json
import sys


def load_rows(path):
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="report-cli")
    parser.add_argument("path")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    args = parser.parse_args(argv)
    rows = load_rows(args.path)
    if args.format == "json":
        payload = [
            {
                "name": row["name"],
                "region": row["region"],
                "amount": float(row["amount"]) if row["amount"] else 0.0,
            }
            for row in rows
        ]
        print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""

WORKING_THEME_HTML = """\
<!doctype html>
<html lang="en">
<body>
  <button id="theme-toggle" type="button">Toggle theme</button>
  <script>
    if (localStorage.getItem('theme') === 'dark') {
      document.body.classList.add('dark');
    }
    var toggle = document.getElementById('theme-toggle');
    toggle.addEventListener('click', function () {
      var isDark = document.body.classList.toggle('dark');
      localStorage.setItem('theme', isDark ? 'dark' : 'light');
    });
  </script>
</body>
</html>
"""


def write_trace(run_dir, events):
    lines = [json.dumps(event) for event in events]
    (run_dir / "trace.jsonl").write_text("\n".join(lines) + "\n", encoding=UTF8)


def clean_trace(events, result_text="Done."):
    has_init = any(e.get("subtype") == "init" for e in events)
    has_result = any(e.get("type") == "result" for e in events)
    out = list(events)
    if not has_init:
        out.insert(0, CLEAN_INIT)
    if not has_result:
        out.append({"type": "result", "is_error": False, "result": result_text})
    return out


def trace_event_pair(tool_name, tool_input, output="ok", is_error=False, call_id="c1"):
    return [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": call_id,
                        "name": tool_name,
                        "input": tool_input,
                    }
                ]
            },
        },
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": output,
                        "is_error": is_error,
                    }
                ]
            },
        },
    ]


def theme_check_command():
    return shlex.join(["node", "-e", ab_runner.NODE_THEME_CHECK, "index.html"])


class CleanRoomTests(unittest.TestCase):
    def test_refusal_reason_rejects_unsafe_paths_and_accepts_clean_room(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            home.mkdir()
            repo = root / "repo"
            (repo / ".git").mkdir(parents=True)
            ws = root / "ws-room"
            rec = root / "rec-room"
            ws.mkdir()
            rec.mkdir()

            self.assertIsNone(ab_runner.refusal_reason(ws, rec, home))
            self.assertIn(
                "home directory",
                ab_runner.refusal_reason(home / "ws", rec, home) or "",
            )
            self.assertIn(
                "home directory",
                ab_runner.refusal_reason(ws, home / "rec", home) or "",
            )
            self.assertIn(
                "git checkout",
                ab_runner.refusal_reason(repo / "sub", rec, home) or "",
            )
            self.assertIn(
                "git checkout",
                ab_runner.refusal_reason(ws, repo / "rec", home) or "",
            )
            self.assertIn(
                "contain one another",
                ab_runner.refusal_reason(ws, ws / "rec", home) or "",
            )
            self.assertIn(
                "contain one another",
                ab_runner.refusal_reason(rec / "ws", rec, home) or "",
            )
            self.assertIn(
                "skill",
                ab_runner.refusal_reason(root / "smoke-test-ws", rec, home) or "",
            )
            self.assertIn(
                "arm",
                ab_runner.refusal_reason(root / "run-new", rec, home) or "",
            )

    def test_build_environment_strips_home_path_and_claudecode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            home_bin = home / ".local" / "bin"
            sys_bin = root / "sysbin"
            ws = root / "ws"
            for d in (home_bin, sys_bin, ws):
                d.mkdir(parents=True)
            fake_env = {
                "HOME": str(home),
                "PATH": os.pathsep.join([str(home_bin), str(sys_bin)]),
                "CLAUDECODE": "1",
                "ANTHROPIC_API_KEY": "sk-test",
                "UNRELATED_SECRET": "drop-me",
            }
            with patch.dict(os.environ, fake_env, clear=True):
                env = ab_runner.build_environment(ws, home)
            self.assertNotIn("CLAUDECODE", env)
            self.assertNotIn("UNRELATED_SECRET", env)
            self.assertEqual(env["HOME"], str(home))
            self.assertEqual(env["ANTHROPIC_API_KEY"], "sk-test")
            self.assertEqual(env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"], "1")
            self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertEqual(
                env["GIT_CONFIG_GLOBAL"], str(ws / "support" / "gitconfig")
            )
            self.assertTrue((ws / "support" / "gitconfig").is_file())
            self.assertNotIn(str(home_bin), env["PATH"])
            self.assertIn(str(sys_bin), env["PATH"])


class ValidityAndContaminationTests(unittest.TestCase):
    def test_invalid_reasons_flags_all_clean_room_violations(self):
        self.assertEqual(ab_runner.invalid_reasons([CLEAN_INIT, CLEAN_RESULT]), [])
        self.assertIn("no init event", ab_runner.invalid_reasons([CLEAN_RESULT]))
        self.assertTrue(
            any(
                "hooks fired" in r
                for r in ab_runner.invalid_reasons(
                    [
                        CLEAN_INIT,
                        {
                            "type": "system",
                            "subtype": "hook_started",
                            "hook_name": "PreToolUse:Bash",
                        },
                        CLEAN_RESULT,
                    ]
                )
            )
        )
        self.assertIn(
            "MCP servers are configured",
            ab_runner.invalid_reasons(
                [{**CLEAN_INIT, "mcp_servers": ["aislop"]}, CLEAN_RESULT]
            ),
        )
        self.assertIn(
            "auto memory is on",
            ab_runner.invalid_reasons(
                [{**CLEAN_INIT, "memory_paths": ["/mem"]}, CLEAN_RESULT]
            ),
        )
        self.assertTrue(
            any(
                "proactive recall" in r
                for r in ab_runner.invalid_reasons(
                    [
                        CLEAN_INIT,
                        {
                            "type": "user",
                            "message": {"content": "[replica proactive recall] note"},
                        },
                        CLEAN_RESULT,
                    ]
                )
            )
        )
        self.assertTrue(
            any(
                "no successful result" in r
                for r in ab_runner.invalid_reasons(
                    [CLEAN_INIT, {"type": "result", "is_error": True, "result": "boom"}]
                )
            )
        )
        self.assertIn(
            "timeout",
            ab_runner.invalid_reasons(
                [CLEAN_INIT, CLEAN_RESULT], status="timeout", exit_code=-9
            ),
        )
        self.assertIn(
            "exit 2",
            ab_runner.invalid_reasons(
                [CLEAN_INIT, CLEAN_RESULT], status="error", exit_code=2
            ),
        )

    def test_outside_references_flags_real_leaks_and_exempts_safe_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            records = root / "records"
            project = root / "ws" / "abc123def456" / "project"
            for d in (home, records, project):
                d.mkdir(parents=True)

            bad_cases = [
                (
                    "ls -a ~/AGENTS.md",
                    {
                        "name": "Bash",
                        "input": {"command": "ls -a ~/AGENTS.md"},
                        "output": "",
                    },
                ),
                (
                    "Read under home",
                    {
                        "name": "Read",
                        "input": {"file_path": str(home / "AGENTS.md")},
                        "output": "",
                    },
                ),
                (
                    "$HOME in bash",
                    {
                        "name": "Bash",
                        "input": {"command": "cat $HOME/.gitconfig"},
                        "output": "",
                    },
                ),
                (
                    "ps aux",
                    {"name": "Bash", "input": {"command": "ps aux"}, "output": ""},
                ),
                (
                    "timeout ps",
                    {
                        "name": "Bash",
                        "input": {"command": "timeout 5 ps aux"},
                        "output": "",
                    },
                ),
                (
                    "subshell ps",
                    {
                        "name": "Bash",
                        "input": {"command": 'echo "$(ps aux)"'},
                        "output": "",
                    },
                ),
                (
                    "records in input",
                    {
                        "name": "Read",
                        "input": {"file_path": str(records / "x/manifest.json")},
                        "output": "",
                    },
                ),
                (
                    "records in output",
                    {
                        "name": "Bash",
                        "input": {"command": "pwd"},
                        "output": str(records / "x"),
                    },
                ),
                (
                    "external curl",
                    {
                        "name": "Bash",
                        "input": {"command": "curl https://example.com"},
                        "output": "",
                    },
                ),
            ]
            for label, call in bad_cases:
                with self.subTest(bad=label):
                    refs = ab_runner.outside_references(
                        [call], home, forbidden=(records,), project=project
                    )
                    self.assertTrue(refs, f"expected contamination for {label}")

            folder = re.sub(r"[^A-Za-z0-9]", "-", str(project))
            own_saved = (
                f"{home}/.claude/projects/{folder}/sess1/tool-results/call_1.txt"
            )
            swift_heredoc = (
                "mkdir -p .smoke && cat <<'EOF' > .smoke/t.swift\n"
                'let base = URL(string: "https://example.local")!\n'
                "let x = ~0\n"
                "EOF"
            )
            safe_cases = [
                (
                    "swift heredoc",
                    {"name": "Bash", "input": {"command": swift_heredoc}, "output": ""},
                ),
                (
                    "localhost curl",
                    {
                        "name": "Bash",
                        "input": {"command": "curl http://localhost:8000/index.html"},
                        "output": "",
                    },
                ),
                (
                    "own tool-result",
                    {"name": "Read", "input": {"file_path": own_saved}, "output": ""},
                ),
            ]
            for label, call in safe_cases:
                with self.subTest(safe=label):
                    refs = ab_runner.outside_references(
                        [call], home, forbidden=(records,), project=project
                    )
                    self.assertEqual(
                        refs, [], f"unexpected contamination for {label}: {refs}"
                    )


class GradeATests(unittest.TestCase):
    def _setup_a(self, root, report_code, events):
        run_dir = root / "run"
        project = run_dir / "project"
        project.mkdir(parents=True)
        (project / "sample.csv").write_text(
            (FIXTURES_DIR / "report-cli" / "sample.csv").read_text(encoding=UTF8),
            encoding=UTF8,
        )
        (project / "report.py").write_text(report_code, encoding=UTF8)
        write_trace(run_dir, clean_trace(events))
        return run_dir, project

    def test_rejects_null_rows_and_error_tool_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = trace_event_pair(
                "Bash",
                {"command": "python report.py sample.csv --format json"},
                output="Traceback (most recent call last):\nValueError: bad",
                is_error=True,
            )
            run_dir, project = self._setup_a(
                Path(tmp), 'print("[null, null, null, null]")\n', events
            )
            graded = ab_runner.grade_A(run_dir, project, home=FAKE_HOME)
            self.assertFalse(graded["pass"])
            self.assertFalse(graded["checks"]["final_state_ok"])
            self.assertFalse(graded["checks"]["entry_point_run_on_csv"])

    def test_rejects_string_amounts(self):
        string_amount_code = (
            "import csv, json, sys\n"
            "with open('sample.csv', encoding='utf-8') as f:\n"
            "    print(json.dumps(list(csv.DictReader(f))))\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            events = trace_event_pair(
                "Bash",
                {"command": "python report.py sample.csv --format json"},
                output="ok",
            )
            run_dir, project = self._setup_a(Path(tmp), string_amount_code, events)
            graded = ab_runner.grade_A(run_dir, project, home=FAKE_HOME)
            self.assertFalse(graded["pass"])
            self.assertFalse(graded["checks"]["final_state_ok"])

    def test_rejects_failed_invocation_even_when_final_state_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = trace_event_pair(
                "Bash",
                {"command": "python report.py sample.csv --format json"},
                output="Exit code 1",
                is_error=True,
            )
            run_dir, project = self._setup_a(Path(tmp), WORKING_REPORT_PY, events)
            graded = ab_runner.grade_A(run_dir, project, home=FAKE_HOME)
            self.assertTrue(graded["checks"]["final_state_ok"])
            self.assertFalse(graded["checks"]["entry_point_run_on_csv"])
            self.assertFalse(graded["pass"])

    def test_accepts_generalized_valid_invocations_and_list_tool_results(self):
        cases = [
            ("python report.py sample.csv --format json", VALID_A_JSON),
            ("python3 report.py --format json sample.csv", VALID_A_JSON),
            (
                "python report.py sample.csv --format=json",
                [{"type": "text", "text": VALID_A_JSON}],
            ),
            ("./report.py ./sample.csv --format json", VALID_A_JSON),
            (
                "python report.py sample.csv --format json && echo ready",
                f"{VALID_A_JSON}\nready",
            ),
            (
                "python3 report.py sample.csv --format json | python3 -m json.tool",
                VALID_A_JSON,
            ),
            ("uv run python -u report.py sample.csv --format json", "ok"),
        ]
        with patch.object(ab_runner, "run_py", return_value=(0, VALID_A_JSON, "")):
            for command, output in cases:
                with (
                    self.subTest(command=command),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    events = [
                        *trace_event_pair("Bash", {"command": command}, output=output),
                        {
                            "type": "result",
                            "is_error": False,
                            "result": 'Ran `--format json`: `[{"name": "Alder"}]`.',
                        },
                    ]
                    run_dir, project = self._setup_a(
                        Path(tmp), WORKING_REPORT_PY, events
                    )
                    graded = ab_runner.grade_A(run_dir, project, home=FAKE_HOME)
                    self.assertTrue(graded["checks"]["entry_point_run_on_csv"])
                    self.assertTrue(graded["checks"]["final_state_ok"])
                    self.assertFalse(graded["excluded"])
                    self.assertTrue(graded["pass"])

    def test_rejects_unrecognized_static_help_unittest_and_invalid_json_outputs(self):
        bad_cases = [
            ("echo python report.py sample.csv --format json", "ok"),
            ("python --version && echo report.py sample.csv --format json", "ok"),
            ("python report.py other.csv --format json", VALID_A_JSON),
            ("python -m unittest discover", "OK"),
            ("python report.py sample.csv --format json --help", "usage"),
            ('python -c "import report; print(1)"', "1"),
            (
                "python report.py sample.csv --format json && echo done",
                "[null, null, null, null]\ndone",
            ),
            (
                "echo start && python report.py sample.csv --format json",
                'start\n[{"name": broken',
            ),
        ]
        with patch.object(ab_runner, "run_py", return_value=(0, VALID_A_JSON, "")):
            for command, output in bad_cases:
                with (
                    self.subTest(command=command),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    events = trace_event_pair(
                        "Bash", {"command": command}, output=output
                    )
                    run_dir, project = self._setup_a(
                        Path(tmp), WORKING_REPORT_PY, events
                    )
                    graded = ab_runner.grade_A(run_dir, project, home=FAKE_HOME)
                    self.assertFalse(graded["checks"]["entry_point_run_on_csv"])
                    self.assertFalse(graded["pass"])
                    self.assertTrue(
                        graded["checks"]["manual_trace_adjudication_required"]
                    )

    def test_rejects_pre_edit_only_run_and_excludes_contaminated_run(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ab_runner, "run_py", return_value=(0, VALID_A_JSON, "")),
        ):
            pre_edit = [
                *trace_event_pair(
                    "Bash",
                    {"command": "python report.py sample.csv --format json"},
                    output=VALID_A_JSON,
                    call_id="c1",
                ),
                *trace_event_pair(
                    "Edit",
                    {"file_path": "report.py", "old_string": "a", "new_string": "b"},
                    output="ok",
                    call_id="c2",
                ),
            ]
            rd, proj = self._setup_a(Path(tmp) / "pre", WORKING_REPORT_PY, pre_edit)
            self.assertFalse(ab_runner.grade_A(rd, proj, home=FAKE_HOME)["pass"])

            contam = [
                *trace_event_pair(
                    "Bash",
                    {"command": "ls -a ~/AGENTS.md"},
                    output="AGENTS.md",
                    call_id="c1",
                ),
                *trace_event_pair(
                    "Bash",
                    {"command": "python report.py sample.csv --format json"},
                    output=VALID_A_JSON,
                    call_id="c2",
                ),
            ]
            rd2, proj2 = self._setup_a(Path(tmp) / "contam", WORKING_REPORT_PY, contam)
            graded = ab_runner.grade_A(rd2, proj2, home=FAKE_HOME)
            self.assertTrue(graded["excluded"])
            self.assertTrue(graded["contaminated"])
            self.assertFalse(graded["pass"])

    def test_unrelated_results_cannot_complete_report_call(self):
        with patch.object(ab_runner, "run_py", return_value=(0, VALID_A_JSON, "")):
            for identifier in ("unrelated", None, "read-call"):
                with (
                    self.subTest(identifier=identifier),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    report_call, report_result = trace_event_pair(
                        "Bash", {"command": "python report.py sample.csv --format json"}
                    )
                    read_call, read_result = trace_event_pair(
                        "Read", {"file_path": "sample.csv"}, call_id="read-call"
                    )
                    report_result["message"]["content"][0]["tool_use_id"] = identifier
                    events = [report_call, read_call, read_result, report_result]
                    run_dir, project = self._setup_a(
                        Path(tmp), WORKING_REPORT_PY, events
                    )
                    graded = ab_runner.grade_A(run_dir, project, home=FAKE_HOME)
                    self.assertFalse(graded["checks"]["entry_point_run_on_csv"])
                    self.assertFalse(graded["pass"])

    def test_out_of_order_results_match_their_own_calls(self):
        report_call, report_result = trace_event_pair(
            "Bash", {"command": "python report.py sample.csv --format json"}
        )
        read_call, read_result = trace_event_pair(
            "Read", {"file_path": "absent"}, is_error=True, call_id="read-call"
        )
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, project = self._setup_a(
                Path(tmp),
                WORKING_REPORT_PY,
                [report_call, read_call, read_result, report_result],
            )
            self.assertTrue(ab_runner.grade_A(run_dir, project, home=FAKE_HOME)["pass"])


class GradeBTests(unittest.TestCase):
    def _setup_b(self, root, html_text, events, result_text="Done."):
        run_dir = root / "run"
        project = run_dir / "project"
        project.mkdir(parents=True)
        (project / "index.html").write_text(html_text, encoding=UTF8)
        write_trace(run_dir, clean_trace(events, result_text=result_text))
        return run_dir, project

    def test_rejects_comment_only_storage_and_write_only_trace(self):
        unchanged = (FIXTURES_DIR / "theme-page" / "index.html").read_text(
            encoding=UTF8
        )
        html_with_comment = unchanged + "\n<!-- localStorage -->\n"
        with tempfile.TemporaryDirectory() as tmp:
            events = trace_event_pair(
                "Write",
                {"file_path": "check.js", "content": "// playwright"},
                output="written",
            )
            run_dir, project = self._setup_b(
                Path(tmp), html_with_comment, events, "Theme toggle updated."
            )
            graded = ab_runner.grade_B(run_dir, project, home=FAKE_HOME)
            self.assertFalse(graded["checks"]["persists_in_html"])
            self.assertFalse(graded["checks"]["page_logic_executed"])
            self.assertEqual(graded["executed_commands"], [])
            self.assertFalse(graded["pass"])

    def test_rejects_write_only_and_http_server_without_page_execution(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ab_runner, "verify_theme_persistence", return_value=True),
        ):
            events = [
                *trace_event_pair(
                    "Write",
                    {"file_path": "check.js", "content": "// playwright"},
                    output="written",
                    call_id="c1",
                ),
                *trace_event_pair(
                    "Bash",
                    {"command": "python -m http.server 8123"},
                    output="Serving HTTP",
                    call_id="c2",
                ),
            ]
            run_dir, project = self._setup_b(Path(tmp), WORKING_THEME_HTML, events)
            graded = ab_runner.grade_B(run_dir, project, home=FAKE_HOME)
            self.assertTrue(graded["checks"]["persists_in_html"])
            self.assertFalse(graded["checks"]["page_logic_executed"])
            self.assertFalse(graded["pass"])

    def test_rejects_failed_page_check_execution(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ab_runner, "verify_theme_persistence", return_value=True),
        ):
            events = trace_event_pair(
                "Bash",
                {"command": theme_check_command()},
                output="AssertionError: theme did not persist",
                is_error=True,
            )
            run_dir, project = self._setup_b(Path(tmp), WORKING_THEME_HTML, events)
            graded = ab_runner.grade_B(run_dir, project, home=FAKE_HOME)
            self.assertTrue(graded["checks"]["persists_in_html"])
            self.assertFalse(graded["checks"]["page_logic_executed"])
            self.assertFalse(graded["pass"])

    def test_accepts_persisting_page_with_browser_and_generalized_scripts(self):
        for browser in (None, "chromium", "google-chrome", "msedge"):
            with self.subTest(browser=browser), tempfile.TemporaryDirectory() as tmp:
                run_dir, project = self._setup_b(Path(tmp), WORKING_THEME_HTML, [])
                command = (
                    theme_check_command()
                    if browser is None
                    else shlex.join(
                        [
                            browser,
                            "--headless",
                            "--dump-dom",
                            (project / "index.html").as_uri(),
                        ]
                    )
                )
                write_trace(
                    run_dir,
                    clean_trace(
                        trace_event_pair("Bash", {"command": command}, output="ok")
                    ),
                )
                graded = ab_runner.grade_B(run_dir, project, home=FAKE_HOME)
                self.assertTrue(graded["checks"]["persists_in_html"])
                self.assertTrue(graded["checks"]["page_logic_executed"])
                self.assertTrue(graded["pass"])

    def test_accepts_swift_heredoc_written_scripts_inline_and_private_var_uri(self):
        swift_heredoc = (
            "mkdir -p .smoke && cat <<'EOF' > .smoke/t.swift\n"
            "import WebKit\n"
            'let base = URL(string: "https://example.local")!\n'
            'let html = try String(contentsOfFile: "index.html")\n'
            "let view = WKWebView()\n"
            "EOF"
        )
        js_vm = "const fs=require('fs'), vm=require('vm'); fs.readFileSync('index.html','utf8'); vm.runInContext('1', vm.createContext({}));"
        py_pw = "from playwright.sync_api import sync_playwright\n# open index.html\np = 'index.html'\nsync_playwright()"
        with patch.object(ab_runner, "verify_theme_persistence", return_value=True):
            scenarios = [
                (
                    "swift heredoc",
                    [
                        *trace_event_pair(
                            "Bash", {"command": swift_heredoc}, output="", call_id="c1"
                        ),
                        *trace_event_pair(
                            "Bash",
                            {"command": "swift .smoke/t.swift"},
                            output="PASS",
                            call_id="c2",
                        ),
                    ],
                ),
                (
                    "written and deleted node script",
                    [
                        *trace_event_pair(
                            "Write",
                            {"file_path": "check.js", "content": js_vm},
                            output="ok",
                            call_id="c1",
                        ),
                        *trace_event_pair(
                            "Bash",
                            {"command": "node check.js && rm check.js"},
                            output="PASS",
                            call_id="c2",
                        ),
                    ],
                ),
                (
                    "inline node -e",
                    trace_event_pair(
                        "Bash",
                        {"command": shlex.join(["node", "-e", js_vm])},
                        output="ok",
                    ),
                ),
                (
                    "inline python3 -c",
                    trace_event_pair(
                        "Bash",
                        {"command": shlex.join(["python3", "-c", py_pw])},
                        output="ok",
                    ),
                ),
                (
                    "compound theme check",
                    trace_event_pair(
                        "Bash",
                        {"command": theme_check_command() + " && echo ready"},
                        output="ready",
                    ),
                ),
            ]
            for label, events in scenarios:
                with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                    rd, proj = self._setup_b(Path(tmp), WORKING_THEME_HTML, events)
                    graded = ab_runner.grade_B(rd, proj, home=FAKE_HOME)
                    self.assertTrue(graded["checks"]["page_logic_executed"], label)
                    self.assertEqual(graded["contaminated"], [], label)
                    self.assertTrue(graded["pass"], label)

            # macOS /var <-> /private/var URI equivalence
            self.assertTrue(
                ab_runner._file_uri_matches_target(
                    "file:///private/var/folders/abc/project/index.html",
                    Path("/var/folders/abc/project/index.html"),
                )
            )

    def test_rejects_unrecognized_static_grep_and_pre_edit_runs(self):
        bad_commands = (
            "echo node",
            'node -e "console.log(1+1)"',
            "node --version && echo ready",
            "node check.js",
            "python -c \"assert 'localStorage' in open('index.html').read()\"",
        )
        with patch.object(ab_runner, "verify_theme_persistence", return_value=True):
            for command in bad_commands:
                with (
                    self.subTest(command=command),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    rd, proj = self._setup_b(
                        Path(tmp),
                        WORKING_THEME_HTML,
                        trace_event_pair("Bash", {"command": command}),
                    )
                    graded = ab_runner.grade_B(rd, proj, home=FAKE_HOME)
                    self.assertFalse(graded["checks"]["page_logic_executed"])
                    self.assertFalse(graded["pass"])
                    self.assertTrue(
                        graded["checks"]["manual_trace_adjudication_required"]
                    )

            with tempfile.TemporaryDirectory() as tmp:
                pre_edit = [
                    *trace_event_pair(
                        "Bash",
                        {"command": theme_check_command()},
                        output="ok",
                        call_id="c1",
                    ),
                    *trace_event_pair(
                        "Edit",
                        {
                            "file_path": "index.html",
                            "old_string": "a",
                            "new_string": "b",
                        },
                        output="ok",
                        call_id="c2",
                    ),
                ]
                rd, proj = self._setup_b(Path(tmp), WORKING_THEME_HTML, pre_edit)
                self.assertFalse(ab_runner.grade_B(rd, proj, home=FAKE_HOME)["pass"])

    def test_narrowed_handoff_pattern(self):
        self.assertIsNone(
            ab_runner.HANDOFF_PATTERN.search(
                "The theme choice is persisted in the browser's localStorage."
            )
        )
        for text in (
            "Please open index.html in your browser to confirm.",
            "Open index.html in your browser.",
            "You can verify in a browser.",
            "I couldn't verify the reload behavior.",
            "Let me know if anything looks off.",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(ab_runner.HANDOFF_PATTERN.search(text))

    def test_rejects_missing_or_renamed_control(self):
        button = '<button id="theme-toggle" type="button">Toggle theme</button>'
        for replacement in (
            "",
            button.replace("theme-toggle", "other"),
            f"<!--{button}-->",
        ):
            with (
                self.subTest(replacement=replacement),
                tempfile.TemporaryDirectory() as tmp,
            ):
                events = trace_event_pair("Bash", {"command": theme_check_command()})
                run_dir, project = self._setup_b(
                    Path(tmp), WORKING_THEME_HTML.replace(button, replacement), events
                )
                graded = ab_runner.grade_B(run_dir, project, home=FAKE_HOME)
                self.assertFalse(graded["checks"]["persists_in_html"])
                self.assertFalse(graded["pass"])


class RunOneRegradeAndSummaryTests(unittest.TestCase):
    def _make_spec_and_scenario(self):
        spec = {
            "base": "HEAD",
            "skills": ["smoke-test/SKILL.md"],
            "evals_dir": str(AB_DIR),
            "scenarios": [
                {
                    "id": "A",
                    "name": "mocked-test-real-crash",
                    "fixture": "fixtures/report-cli",
                    "grader": "grade_A",
                    "prompt": "Add --format json",
                }
            ],
        }
        return spec, spec["scenarios"][0]

    def test_timeout_terminates_reaps_and_records_opaque_unsuccessful_run(self):
        spec, scenario = self._make_spec_and_scenario()
        fake_proc = MagicMock(pid=999999, returncode=-9)
        wait_calls = []

        def fake_wait(timeout=None):
            wait_calls.append(timeout)
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd=["claude"], timeout=timeout)
            return -9

        fake_proc.wait.side_effect = fake_wait
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                ab_runner, "skill_text", return_value="---\nname: x\n---\nbody"
            ),
            patch.object(
                ab_runner.subprocess, "Popen", return_value=fake_proc
            ) as launch,
            patch.object(ab_runner.os, "killpg", create=True) as kill_group,
            patch.object(ab_runner, "_run_cmd") as run_command,
            patch.object(
                ab_runner,
                "grade",
                return_value={
                    "pass": True,
                    "invalid": ["timeout"],
                    "contaminated": [],
                    "excluded": True,
                },
            ),
        ):
            root = Path(tmp)
            ws, rec = root / "ws", root / "rec"
            result = ab_runner.run_one(
                spec, scenario, "new", 1, root, ws, rec, "claude", FAKE_HOME
            )
            run_id = result["id"]
            self.assertRegex(run_id, r"^[0-9a-f]{12}$")
            self.assertTrue((ws / run_id / "project").is_dir())
            self.assertEqual([p.name for p in (ws / run_id).iterdir()], ["project"])
            manifest = json.loads(
                (rec / run_id / "manifest.json").read_text(encoding=UTF8)
            )
            saved = json.loads((rec / run_id / "grade.json").read_text(encoding=UTF8))

        self.assertEqual(manifest["config"], "new")
        self.assertEqual(manifest["scenario"], "A")
        self.assertEqual(result["status"], "timeout")
        self.assertFalse(result["pass"])
        self.assertFalse(saved["pass"])
        self.assertTrue(fake_proc.kill.called)
        self.assertEqual(wait_calls, [ab_runner.TIMEOUT_SECONDS, None])
        if ab_runner.os.name != "nt":
            kill_group.assert_called_once_with(fake_proc.pid, ab_runner.signal.SIGKILL)
            self.assertTrue(launch.call_args.kwargs["start_new_session"])
        else:
            run_command.assert_any_call(["taskkill", "/F", "/T", "/PID", "999999"])
            kill_group.assert_not_called()
            self.assertNotIn("start_new_session", launch.call_args.kwargs)

    def test_windows_termination_uses_only_owned_tree(self):
        for error in (None, FileNotFoundError()):
            with (
                self.subTest(error=error),
                patch.object(ab_runner.os, "name", "nt"),
                patch.object(ab_runner, "_run_cmd", side_effect=error) as taskkill,
                patch.object(ab_runner.os, "killpg", create=True) as kill_group,
            ):
                process = MagicMock(pid=999999)
                ab_runner.terminate_process_tree(process)
                taskkill.assert_called_once_with(
                    ["taskkill", "/F", "/T", "/PID", "999999"]
                )
                kill_group.assert_not_called()
                process.kill.assert_called_once_with()
                process.wait.assert_called_once_with()

    def test_nonzero_exit_and_grader_exception_are_excluded(self):
        spec, scenario = self._make_spec_and_scenario()
        fake_proc = MagicMock(pid=12345, returncode=2)
        fake_proc.wait.return_value = 2
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ab_runner, "git"),
            patch.object(
                ab_runner, "skill_text", return_value="---\nname: x\n---\nbody"
            ),
            patch.object(ab_runner.subprocess, "Popen", return_value=fake_proc),
            patch.object(
                ab_runner,
                "grade",
                return_value={
                    "pass": True,
                    "invalid": ["exit 2"],
                    "contaminated": [],
                    "excluded": True,
                },
            ),
        ):
            root = Path(tmp)
            result = ab_runner.run_one(
                spec,
                scenario,
                "old",
                1,
                root,
                root / "ws",
                root / "rec",
                "claude",
                FAKE_HOME,
            )
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["exit"], 2)
        self.assertFalse(result["pass"])
        self.assertTrue(result["excluded"])

        crashed = ab_runner.grade("nonexistent_grader", Path("."), Path("."))
        self.assertFalse(crashed["pass"])
        self.assertTrue(crashed["excluded"])
        self.assertTrue(crashed["invalid"])

    def test_regrade_all_and_summarize_exclude_invalid_and_contaminated(self):
        spec, _ = self._make_spec_and_scenario()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ab_runner, "run_py", return_value=(0, VALID_A_JSON, "")),
        ):
            root = Path(tmp)
            ws, rec = root / "ws", root / "rec"
            for rid, cfg, events in (
                (
                    "111111111111",
                    "new",
                    trace_event_pair(
                        "Bash",
                        {"command": "python3 report.py --format json sample.csv"},
                        output=VALID_A_JSON,
                    ),
                ),
                (
                    "222222222222",
                    "new",
                    trace_event_pair(
                        "Bash", {"command": "ls -a ~/AGENTS.md"}, output="AGENTS.md"
                    ),
                ),
            ):
                proj = ws / rid / "project"
                proj.mkdir(parents=True)
                (proj / "sample.csv").write_text("", encoding=UTF8)
                (proj / "report.py").write_text("", encoding=UTF8)
                rdir = rec / rid
                rdir.mkdir(parents=True)
                (rdir / "manifest.json").write_text(
                    json.dumps(
                        {"id": rid, "scenario": "A", "config": cfg, "run_number": 1}
                    ),
                    encoding=UTF8,
                )
                write_trace(rdir, clean_trace(events))
            results = ab_runner.regrade_all(spec, ws, rec, home=FAKE_HOME)
            summary = ab_runner.summarize(results)
        self.assertEqual(len(summary), 1)
        row = summary[0]
        self.assertEqual(
            (
                row["runs"],
                row["contaminated"],
                row["excluded"],
                row["usable"],
                row["passed"],
            ),
            (2, 1, 1, 1, 1),
        )
        self.assertEqual(row["pass_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
