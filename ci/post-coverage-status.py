#!/usr/bin/env python3
"""Post a pytest-cov line coverage result as a commit status.

Adapted from skills-dev's ci/post-coverage-status.py. COVERAGE_SHA selects
the measured PR head; other runs fall back to GITHUB_SHA.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

CONTEXT = "pr-crew/coverage"
POST_TIMEOUT_SECONDS = 10
RETRY_DELAYS_SECONDS = (1, 2)
RETRYABLE_HTTP_CODES = (408, 429, 500, 502, 503, 504)


def coverage_status(report: Path) -> tuple[str, str]:
    outcome = os.environ.get("COVERAGE_STEP_OUTCOME", "success")
    if outcome != "success":
        print(f"coverage step did not succeed: {outcome}", file=sys.stderr)
        return "error", "coverage step failed"
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
        percent = float(data["totals"]["percent_covered"])
        if not 0 <= percent <= 100:
            raise ValueError(f"coverage percent out of range: {percent}")
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as error:
        print(f"coverage measurement failed: {error}", file=sys.stderr)
        return "error", "coverage measurement failed"
    return "success", f"{round(percent, 2)}% line coverage"


def is_fork_pull_request(repository: str) -> bool:
    """Only classify a 403 as expected when the event proves it is a fork."""
    if os.environ.get("GITHUB_EVENT_NAME") != "pull_request":
        return False
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path or not repository:
        return False
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(event, dict):
        return False
    pull_request = event.get("pull_request")
    if not isinstance(pull_request, dict):
        return False
    head = pull_request.get("head")
    if not isinstance(head, dict):
        return False
    if "repo" in head and head["repo"] is None:
        return True
    head_repository = head.get("repo")
    if not isinstance(head_repository, dict):
        return False
    full_name = head_repository.get("full_name")
    if not isinstance(full_name, str):
        return False
    return bool(full_name) and full_name.casefold() != repository.casefold()


def post_status(state: str, description: str) -> bool:
    server = os.environ["GITHUB_SERVER_URL"].rstrip("/")
    repository = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ.get("COVERAGE_SHA") or os.environ["GITHUB_SHA"]
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    api_root = (os.environ.get("GITHUB_API_URL") or f"{server}/api/v1").rstrip("/")
    request = urllib.request.Request(
        f"{api_root}/repos/{repository}/statuses/{sha}",
        data=json.dumps(
            {
                "context": CONTEXT,
                "state": state,
                "description": description,
                "target_url": f"{server}/{repository}/actions/runs/{run_id}",
            }
        ).encode(),
        method="POST",
        headers={
            "Authorization": f"token {os.environ['GITHUB_TOKEN']}",
            "Content-Type": "application/json",
        },
    )
    for attempt, delay in enumerate((*RETRY_DELAYS_SECONDS, None), start=1):
        try:
            with closing(
                urllib.request.urlopen(request, timeout=POST_TIMEOUT_SECONDS)
            ) as response:
                response.read()
            return True
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
                if error.code == 403 and is_fork_pull_request(repository):
                    print(
                        f"skipping {CONTEXT} status write on fork PR (HTTP 403): "
                        f"{description}",
                        file=sys.stderr,
                    )
                    return False
                if error.code not in RETRYABLE_HTTP_CODES:
                    raise
            if delay is None:
                raise
            print(
                f"coverage status publication attempt {attempt} failed: "
                f"{error}; retrying in {delay}s",
                file=sys.stderr,
            )
            time.sleep(delay)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coverage-json", type=Path, default=Path("coverage.json"))
    arguments = parser.parse_args()
    state, description = coverage_status(arguments.coverage_json)
    if post_status(state, description) and state == "success":
        print(f"posted {CONTEXT} success: {description}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
