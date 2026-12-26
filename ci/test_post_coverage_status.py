"""Exercise the coverage CLI against a fake commit-status endpoint."""

import io
import json
import runpy
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import pytest

PUBLISHER = Path(__file__).with_name("post-coverage-status.py")


@pytest.fixture
def actions(monkeypatch, tmp_path):
    report = tmp_path / "coverage.json"
    event = tmp_path / "event.json"
    monkeypatch.setattr(sys, "argv", [str(PUBLISHER), "--coverage-json", str(report)])
    for name, value in {
        "GITHUB_SERVER_URL": "https://forge.example.test",
        "GITHUB_API_URL": "https://api.example.test/",
        "GITHUB_REPOSITORY": "owner/project",
        "GITHUB_SHA": "workflow-sha",
        "GITHUB_RUN_ID": "12",
        "GITHUB_TOKEN": "fixture-token",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_EVENT_PATH": str(event),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("COVERAGE_SHA", raising=False)
    monkeypatch.delenv("COVERAGE_STEP_OUTCOME", raising=False)
    response = io.BytesIO(b"{}")
    open_status = Mock(return_value=response)
    sleep = Mock()
    monkeypatch.setattr(urllib.request, "urlopen", open_status)
    monkeypatch.setattr(time, "sleep", sleep)
    return report, event, response, open_status, sleep


def run_publisher():
    assert PUBLISHER.is_file(), "the coverage status CLI is missing"
    with pytest.raises(SystemExit) as exit_result:
        runpy.run_path(str(PUBLISHER), run_name="__main__")
    assert exit_result.value.code == 0


@pytest.mark.parametrize(
    ("report_text", "outcome", "head_sha", "expected_url", "state", "description"),
    [
        pytest.param(
            '{"totals":{"percent_covered":87.346}}',
            "success",
            "pr-head",
            "https://api.example.test/repos/owner/project/statuses/pr-head",
            "success",
            "87.35% line coverage",
            id="pr-head-issue-67",
        ),
        pytest.param(
            '{"totals":{"percent_covered":100}}',
            None,
            None,
            "https://forge.example.test/api/v1/repos/owner/project/statuses/workflow-sha",
            "success",
            "100.0% line coverage",
            id="push-fallback",
        ),
        pytest.param(
            '{"totals":{"percent_covered":100}}',
            "failure",
            "pr-head",
            "https://api.example.test/repos/owner/project/statuses/pr-head",
            "error",
            "coverage step failed",
            id="failed-suite-with-report",
        ),
        *[
            pytest.param(
                invalid_report,
                "success",
                "pr-head",
                "https://api.example.test/repos/owner/project/statuses/pr-head",
                "error",
                "coverage measurement failed",
                id=case,
            )
            for case, invalid_report in [
                ("missing-report", None),
                ("invalid-json", "{"),
                ("missing-total", "{}"),
                ("null-total", '{"totals":null}'),
                ("nonfinite-percent", '{"totals":{"percent_covered":"nan"}}'),
                ("out-of-range", '{"totals":{"percent_covered":101}}'),
            ]
        ],
    ],
)
def test_posts_coverage_status(
    actions,
    monkeypatch,
    report_text,
    outcome,
    head_sha,
    expected_url,
    state,
    description,
):
    report, _, response, open_status, sleep = actions
    if report_text is not None:
        report.write_text(report_text, encoding="utf-8")
    if outcome is not None:
        monkeypatch.setenv("COVERAGE_STEP_OUTCOME", outcome)
    if head_sha:
        monkeypatch.setenv("COVERAGE_SHA", head_sha)
    else:
        monkeypatch.delenv("GITHUB_API_URL")

    run_publisher()

    (request,), keywords = open_status.call_args
    assert request.full_url == expected_url
    assert request.method == "POST"
    assert request.get_header("Authorization") == "token fixture-token"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {
        "context": "pr-crew/coverage",
        "state": state,
        "description": description,
        "target_url": "https://forge.example.test/owner/project/actions/runs/12",
    }
    assert keywords == {"timeout": 10}
    assert response.closed
    sleep.assert_not_called()


def http_error(status):
    return urllib.error.HTTPError(
        "https://api.example.test/", status, "test", {}, io.BytesIO()
    )


@pytest.mark.parametrize(
    ("event_name", "event_text"),
    [
        pytest.param(
            "pull_request",
            '{"pull_request":{"head":{"repo":{"full_name":"fork/project"}}}}',
            id="fork",
        ),
        pytest.param(
            "pull_request", '{"pull_request":{"head":{"repo":null}}}', id="deleted-fork"
        ),
    ],
)
def test_skips_a_verified_fork_permission_denial(
    actions, monkeypatch, capsys, event_name, event_text
):
    report, event, _, open_status, sleep = actions
    report.write_text('{"totals":{"percent_covered":87.346}}', encoding="utf-8")
    event.write_text(event_text, encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_NAME", event_name)
    open_status.side_effect = http_error(403)

    run_publisher()

    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        "skipping pr-crew/coverage status write on fork PR (HTTP 403)" in captured.err
    )
    sleep.assert_not_called()


@pytest.mark.parametrize(
    ("status", "event_name", "event_text"),
    [
        pytest.param(403, "push", None, id="push"),
        pytest.param(403, "pull_request", None, id="missing-event-path"),
        pytest.param(403, "pull_request", "{", id="invalid-event"),
        pytest.param(403, "pull_request", "[]", id="invalid-event-shape"),
        pytest.param(403, "pull_request", '{"pull_request":[]}', id="invalid-pr-shape"),
        pytest.param(
            403, "pull_request", '{"pull_request":{"head":[]}}', id="invalid-head"
        ),
        pytest.param(
            403, "pull_request", '{"pull_request":{"head":{}}}', id="unknown-repo"
        ),
        pytest.param(
            403,
            "pull_request",
            '{"pull_request":{"head":{"repo":{}}}}',
            id="unnamed-repo",
        ),
        pytest.param(
            403,
            "pull_request",
            '{"pull_request":{"head":{"repo":{"full_name":"OWNER/PROJECT"}}}}',
            id="trusted-pr",
        ),
        pytest.param(
            404,
            "pull_request",
            '{"pull_request":{"head":{"repo":{"full_name":"fork/project"}}}}',
            id="other-fork-error",
        ),
    ],
)
def test_propagates_permanent_post_errors(
    actions, monkeypatch, status, event_name, event_text
):
    report, event, _, open_status, sleep = actions
    report.write_text('{"totals":{"percent_covered":87.346}}', encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_NAME", event_name)
    if event_text is None:
        monkeypatch.delenv("GITHUB_EVENT_PATH")
    else:
        event.write_text(event_text, encoding="utf-8")
    failure = http_error(status)
    open_status.side_effect = failure

    with pytest.raises(urllib.error.HTTPError) as raised:
        run_publisher()

    assert raised.value is failure
    sleep.assert_not_called()


def test_retries_transient_post_failure_before_success(actions, capsys):
    report, _, response, open_status, sleep = actions
    report.write_text('{"totals":{"percent_covered":87.346}}', encoding="utf-8")
    open_status.side_effect = [http_error(503), TimeoutError("offline"), response]

    run_publisher()

    assert [call.args for call in sleep.call_args_list] == [(1,), (2,)]
    assert (
        capsys.readouterr().out
        == "posted pr-crew/coverage success: 87.35% line coverage\n"
    )


def test_propagates_final_transient_post_failure(actions, capsys):
    report, _, _, open_status, sleep = actions
    report.write_text('{"totals":{"percent_covered":87.346}}', encoding="utf-8")
    failure = urllib.error.URLError("offline")
    open_status.side_effect = [http_error(429), http_error(503), failure]

    with pytest.raises(urllib.error.URLError) as raised:
        run_publisher()

    assert raised.value is failure
    assert [call.args for call in sleep.call_args_list] == [(1,), (2,)]
    assert capsys.readouterr().out == ""
