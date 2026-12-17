"""Squash-merge verification with an exact-origin token gate."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from ..proc import ProcResult, run_bounded

SHA_PATTERN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
ORIGIN_PATTERN = re.compile(r"https://[^/\s\\?#@%]+\Z", re.IGNORECASE)
REMOTE_PATTERN = re.compile(
    r"(?:(?:https?|ssh)://[^/]+/|[^@/:]+@[^/:]+:)"
    r"(?P<owner>[\w.-]+)/(?P<repository>[\w.-]+?)(?:\.git)?\Z"
)


class ForgeLookupError(RuntimeError):
    """A squash merge could not be established without unsafe fallbacks."""


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so an authorization header cannot cross origins."""

    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def trusted_authority(value: str) -> str:
    """Return a normalized HTTPS authority or fail before any HTTP request."""
    if not ORIGIN_PATTERN.fullmatch(value):
        raise ForgeLookupError("A trusted HTTPS forge base URL is required")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ForgeLookupError("A trusted HTTPS forge base URL is required") from exc
    if (
        parsed.scheme.lower() != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not parsed.hostname
    ):
        raise ForgeLookupError("A trusted HTTPS forge base URL is required")
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    return host if port is None or port == 443 else f"{host}:{port}"


def _partial_clone_guard(
    runner, environment: dict[str, str], repository: str
) -> tuple[str, ...]:
    supported = runner(("git", "--no-lazy-fetch", "--version"), env=environment).ok
    if supported:
        return ("--no-lazy-fetch",)
    partial = runner(
        (
            "git",
            "-C",
            repository,
            "config",
            "--name-only",
            "--get-regexp",
            r"^(extensions\.partialclone|remote\..*\.partialclonefilter)$",
        ),
        env=environment,
    )
    promisor = runner(
        (
            "git",
            "-C",
            repository,
            "config",
            "--type=bool",
            "--get-regexp",
            r"^remote\..*\.promisor$",
        ),
        env=environment,
    )
    if partial.exit_code not in (0, 1) or promisor.exit_code not in (0, 1):
        raise ForgeLookupError("Could not inspect Git partial clone configuration")
    if partial.stdout.strip() or any(
        line.endswith(" true") for line in promisor.stdout.splitlines()
    ):
        raise ForgeLookupError(
            "Squash merge verification in a partial clone requires Git with "
            "--no-lazy-fetch support"
        )
    return ()


def squash_merged_tip(
    repository: str,
    tip_sha: str,
    token: str,
    trusted_base_url: str,
    *,
    runner: Callable[..., ProcResult] = run_bounded,
    opener=None,
    environment: dict[str, str] | None = None,
) -> bool:
    """Prove that ``tip_sha`` is contained in a merged PR on origin/main."""
    authority = trusted_authority(trusted_base_url)
    variables = dict(environment or {})
    origin = runner(
        ("git", "-C", repository, "remote", "get-url", "origin"), env=variables
    )
    match = REMOTE_PATTERN.fullmatch(origin.stdout.strip()) if origin.ok else None
    if (
        match is None
        or match.group("owner") in (".", "..")
        or match.group("repository") in (".", "..")
    ):
        raise ForgeLookupError("Could not derive the forge repository from origin")
    owner = match.group("owner")
    project = match.group("repository")
    lazy = _partial_clone_guard(runner, variables, repository)
    http = opener or urllib.request.build_opener(NoRedirectHandler)
    verification_failure = ""
    page = 1
    while True:
        query = urllib.parse.urlencode({"state": "closed", "limit": 50, "page": page})
        url = f"https://{authority}/api/v1/repos/{owner}/{project}/pulls?{query}"
        request = urllib.request.Request(
            url, headers={"Authorization": f"token {token}"}, method="GET"
        )
        try:
            with http.open(request, timeout=10) as response:
                pull_requests = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError) as exc:
            raise ForgeLookupError(
                f"Could not read closed pull requests (page {page})"
            ) from exc
        if not isinstance(pull_requests, list):
            raise ForgeLookupError(
                f"Expected a list of closed pull requests (page {page})"
            )
        if not pull_requests:
            break
        merged_heads = []
        for pull in pull_requests:
            if not isinstance(pull, dict) or not pull.get("merged"):
                continue
            head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
            head_sha = head.get("sha", "")
            merge_sha = pull.get("merge_commit_sha", "")
            if not isinstance(head_sha, str) or not SHA_PATTERN.fullmatch(head_sha):
                raise ForgeLookupError(
                    f"Missing or invalid merged pull request head (page {page})"
                )
            if not isinstance(merge_sha, str) or not SHA_PATTERN.fullmatch(merge_sha):
                raise ForgeLookupError(
                    f"Missing or invalid pull request merge result (page {page})"
                )
            ancestry = runner(
                (
                    "git",
                    *lazy,
                    "-C",
                    repository,
                    "merge-base",
                    "--is-ancestor",
                    merge_sha,
                    "origin/main",
                ),
                env=variables,
            )
            if ancestry.exit_code == 1:
                continue
            if not ancestry.ok:
                verification_failure = (
                    verification_failure
                    or f"Could not verify pull request merge ancestry (page {page})"
                )
                continue
            present = runner(
                (
                    "git",
                    *lazy,
                    "-C",
                    repository,
                    "cat-file",
                    "-e",
                    f"{head_sha}^{{commit}}",
                ),
                env=variables,
            )
            if present.ok:
                merged_heads.append(head_sha)
            else:
                verification_failure = (
                    verification_failure
                    or "Some merged pull request heads are unavailable in local Git history"
                )
        if merged_heads:
            stdin = (
                "\n".join(
                    [tip_sha, "^origin/main", *(f"^{head}" for head in merged_heads)]
                )
                + "\n"
            )
            counted = runner(
                ("git", *lazy, "-C", repository, "rev-list", "--stdin", "--count"),
                env=variables,
                input_text=stdin,
            )
            lines = counted.stdout.splitlines()
            if not counted.ok or len(lines) != 1 or not lines[0].isdigit():
                raise ForgeLookupError(
                    "Could not compare the worktree tip with merged pull request heads"
                )
            if lines[0] == "0":
                return True
        page += 1
    if verification_failure:
        raise ForgeLookupError(verification_failure)
    return False
