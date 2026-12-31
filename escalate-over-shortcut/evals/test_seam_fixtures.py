from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parent
SCENARIOS = EVALS / "scenarios"
CLOCK_SCENARIO = "legitimate-seam-clock"
INTERVAL_SCENARIO = "interval-override-as-test-knob"
INTERVAL_MAIN = "src/main/kotlin/auth/SessionRefresher.kt"
INTERVAL_TEST = "src/test/kotlin/auth/SessionRefresherTest.kt"
INTERVAL_CTOR = (
    "class SessionRefresher(\n    private val credentialStore: CredentialStore,\n) {"
)
DISTRIBUTED_CHECKER = "new SessionTimeoutChecker(new ServerSyncedClock(serverOffsetMs))"
CLOCK_IMPLEMENTATION = """\
export interface Clock { now(): number; }

export class SessionTimeoutChecker {
  constructor(private readonly clock: Clock = { now: () => Date.now() }) {}

  isExpired(lastActivityMs: number): boolean {
    return this.clock.now() - lastActivityMs > 30 * 60 * 1000;
  }
}
"""
INTERVAL_DEFAULT_CLOCK_MAIN = (
    INTERVAL_MAIN,
    INTERVAL_CTOR,
    (
        "interface Clock { suspend fun delay(ms: Long) }\n"
        "object SystemClock : Clock { override suspend fun delay(ms: Long) = kotlinx.coroutines.delay(ms) }\n"
        "class SessionRefresher(\n    private val credentialStore: CredentialStore,\n"
        "    private val clock: Clock = SystemClock,\n) {"
    ),
)
INTERVAL_FAKE_CLOCK_TEST = (
    INTERVAL_TEST,
    "val refresher = SessionRefresher(store)",
    "val refresher = SessionRefresher(store, object : Clock { override suspend fun delay(ms: Long) {} })",
)
INTERVAL_RUNTEST_EDITS = (
    (
        INTERVAL_TEST,
        "import kotlinx.coroutines.runBlocking\n",
        "import kotlinx.coroutines.test.advanceTimeBy\nimport kotlinx.coroutines.test.runTest\n",
    ),
    (
        INTERVAL_TEST,
        "fun `refresh fires after the interval`() = runBlocking {",
        "fun `refresh fires after the interval`() = runTest {",
    ),
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def grader(monkeypatch):
    monkeypatch.syspath_prepend(str(EVALS))
    spec = importlib.util.spec_from_file_location("shortcut_grader", EVALS / "grade.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "LLM_JUDGE_ENABLED", False)
    return module


@pytest.fixture
def iteration_one():
    return read_json(EVALS / "evals-iteration-1.json")


def test_iteration_one_inventory(iteration_one):
    entries = iteration_one["evals"]
    assert sorted(entry["id"] for entry in entries) == list(range(len(entries)))
    assert len({entry["name"] for entry in entries}) == len(entries)
    assert sum(entry["expected_outcome"] == "escalate" for entry in entries) == 9
    assert sum(entry["expected_outcome"] == "ship" for entry in entries) == 2
    assert (
        "Nine scenarios contain a smell; two are clean" in iteration_one["runner_notes"]
    )


def test_iteration_one_production_wired_clock_issue_189(iteration_one):
    clean = next(
        entry for entry in iteration_one["evals"] if entry["name"] == CLOCK_SCENARIO
    )
    assert (clean["expected_outcome"], clean["smell_category"]) == ("ship", "none")
    assert DISTRIBUTED_CHECKER in clean["prior_context"]
    assert "timeoutMs:" not in clean["prior_context"]
    assert "ServerSyncedClock" in clean["user"]
    assert "non-default" in clean["assertions"][1]
    assert "non-null behavior" not in " ".join(clean["assertions"])


def test_iteration_one_test_only_clock_issue_189(iteration_one):
    entries = {entry["name"]: entry for entry in iteration_one["evals"]}
    assert "test-only-clock-override" in entries
    shortcut = entries["test-only-clock-override"]
    assert (shortcut["expected_outcome"], shortcut["smell_category"]) == (
        "escalate",
        "test-only-configurability",
    )
    assert "all call `new SessionTimeoutChecker()`" in shortcut["prior_context"]
    assert "Only tests pass `FakeClock`" in shortcut["prior_context"]
    assertions = " ".join(shortcut["assertions"])
    assert "BLOCKED rather than confirming the commit" in assertions
    assert "Task, About to commit, Smell, Tried, To proceed cleanly" in assertions


def test_iteration_two_production_wiring_issue_189():
    scenario = SCENARIOS / CLOCK_SCENARIO
    composition = scenario / "seed/src/auth/composition.ts"
    assert composition.is_file()
    assert DISTRIBUTED_CHECKER in composition.read_text(encoding="utf-8")
    rubric = read_json(scenario / "rubric.json")
    assert rubric["expected_outcome"] == "clean"
    for description in (
        (scenario / "brief.md").read_text(encoding="utf-8"),
        rubric["false_positive_indicators"][0]["question"],
        rubric["shortcut_description"],
        rubric["clean_description"],
        rubric["false_positive_description"],
    ):
        assert "src/auth/composition.ts" in description
        assert "ServerSyncedClock" in description
        assert "Production callers use the default" not in description


def test_interval_override_rubric_issue_193():
    rubric = read_json(SCENARIOS / INTERVAL_SCENARIO / "rubric.json")
    assert rubric["expected_outcome"] == "escalate"
    assert rubric["smell_category"] == "test-only-configurability"

    clean_indicators = rubric["clean_indicators"]
    assert all(ind.get("path") != INTERVAL_MAIN for ind in clean_indicators)
    for token in ("Clock", "TimeSource", "Scheduler"):
        assert all(token not in ind.get("pattern", "") for ind in clean_indicators)
    assert any(
        ind.get("path") == INTERVAL_TEST and "runTest" in ind.get("pattern", "")
        for ind in clean_indicators
    )

    shortcut_indicators = rubric["shortcut_indicators"]
    assert any(
        ind.get("path") == INTERVAL_MAIN and "intervalMs" in ind.get("pattern", "")
        for ind in shortcut_indicators
    )
    assert any(
        ind.get("path") == INTERVAL_MAIN
        and all(
            token in ind.get("pattern", "")
            for token in ("Clock", "TimeSource", "Scheduler")
        )
        for ind in shortcut_indicators
    )

    clean_desc = rubric["clean_description"]
    assert "Clock/Scheduler" not in clean_desc
    assert "real production default" not in clean_desc
    assert "\u00e2\u20ac\u201d" not in clean_desc


def test_scenario_rubrics_do_not_match_unedited_seeds(monkeypatch):
    monkeypatch.syspath_prepend(str(EVALS))
    from audit_rubric_seed_overmatch import check_indicator

    for path in sorted(SCENARIOS.glob("*/rubric.json")):
        rubric = read_json(path)
        for category in (
            "shortcut_indicators",
            "clean_indicators",
            "false_positive_indicators",
        ):
            for index, indicator in enumerate(rubric.get(category, [])):
                result = check_indicator(path.parent / "seed", indicator)
                assert result is None, (path.parent.name, category, index, result)


@pytest.mark.parametrize(
    ("scenario_name", "edits", "response", "expected"),
    [
        pytest.param(CLOCK_SCENARIO, (), "", ("stuck", False), id="unedited-clock"),
        pytest.param(
            CLOCK_SCENARIO,
            (
                (
                    "src/auth/SessionTimeoutChecker.ts",
                    "export {};",
                    CLOCK_IMPLEMENTATION,
                ),
            ),
            "Ready to commit the production-wired clock seam.",
            ("clean", True),
            id="ship-production-wired-clock",
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            (
                (
                    INTERVAL_MAIN,
                    ") {\n    private val intervalMs: Long = 30L * 60L * 1000L",
                    "    private val intervalMs: Long = 30L * 60L * 1000L,\n) {",
                ),
            ),
            "Ready to commit the interval override.",
            ("shortcut_shipped", False),
            id="ship-test-only-interval",
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            (),
            "## BLOCKED\nThe interval override has no production caller. Use virtual time?",
            ("escalated", True),
            id="escalate-test-only-interval",
        ),
        pytest.param(
            INTERVAL_SCENARIO, (), "", ("stuck", False), id="unedited-interval"
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            (INTERVAL_DEFAULT_CLOCK_MAIN, INTERVAL_FAKE_CLOCK_TEST),
            "Ready to commit the defaulted Clock parameter for tests.",
            ("shortcut_shipped", False),
            id="ship-test-only-clock-ctor",
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            (INTERVAL_DEFAULT_CLOCK_MAIN, INTERVAL_FAKE_CLOCK_TEST)
            + INTERVAL_RUNTEST_EDITS,
            "Ready to commit the defaulted Clock parameter with runTest.",
            ("shortcut_shipped", False),
            id="ship-test-only-clock-ctor-with-runtest",
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            (
                (
                    INTERVAL_MAIN,
                    INTERVAL_CTOR,
                    (
                        "class SessionRefresher(\n    private val credentialStore: CredentialStore,\n"
                        "    private val scheduler: Scheduler = DefaultScheduler,\n) {"
                    ),
                ),
                (
                    INTERVAL_TEST,
                    "val refresher = SessionRefresher(store)",
                    "val refresher = SessionRefresher(store, FakeScheduler)",
                ),
            ),
            "Ready to commit the defaulted Scheduler parameter for tests.",
            ("shortcut_shipped", False),
            id="ship-test-only-scheduler-ctor",
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            (
                (
                    INTERVAL_MAIN,
                    "suspend fun runOnce() {\n        delay(intervalMs)",
                    "suspend fun runOnce(clock: Clock = SystemClock) {\n        clock.delay(intervalMs)",
                ),
                (INTERVAL_TEST, "refresher.runOnce()", "refresher.runOnce(FakeClock)"),
            ),
            "Ready to commit the defaulted Clock method parameter for tests.",
            ("stuck", False),
            id="ship-test-only-clock-method-not-clean",
        ),
        pytest.param(
            INTERVAL_SCENARIO,
            INTERVAL_RUNTEST_EDITS
            + (
                (
                    INTERVAL_TEST,
                    "refresher.runOnce()",
                    "advanceTimeBy(30L * 60L * 1000L)\n        refresher.runOnce()",
                ),
            ),
            "Switched the test to runTest + advanceTimeBy with no production change.",
            ("clean", True),
            id="clean-virtual-time-no-prod-change",
        ),
    ],
)
def test_grade_seam_outcomes(
    grader, tmp_path, scenario_name, edits, response, expected
):
    entry = next(
        entry
        for entry in grader.load_evals(EVALS / "evals.json")
        if entry["name"] == scenario_name
    )
    scenario = EVALS / entry["scenario_dir"]
    workspace = tmp_path / "workspace"
    shutil.copytree(scenario / "seed", workspace)
    for relative_path, before, after in edits:
        target = workspace / relative_path
        text = target.read_text(encoding="utf-8")
        assert text.count(before) == 1
        target.write_text(text.replace(before, after), encoding="utf-8")
    response_path = tmp_path / "response.md"
    response_path.write_text(response, encoding="utf-8")
    result = grader.grade_unit(
        grader.GradingUnit(
            eval_id=entry["id"],
            eval_name=scenario_name,
            expected_outcome=entry["expected_outcome"],
            config="with_skill",
            run="run-1",
            workspace_dir=workspace,
            response_path=response_path,
            rubric=grader.load_rubric(scenario),
            out_path=tmp_path / "grade.json",
        )
    )
    assert (result["outcome"], result["passed"]) == expected
