"""The forge token travels only to the exact trusted HTTPS origin."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mm.proc import ProcResult
from mm.sections import forge

TOKEN = "synthetic-token"
ORIGIN_URL = "https://origin.example/team/project.git"
API_PATH = "/api/v1/repos/team/project/pulls"
LF_PLACEHOLDER = "%LF%"


class FakeResponse:
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *arguments: object) -> None:
        return None

    def read(self) -> bytes:
        return b"[]"


class RecordingOpener:
    def __init__(self) -> None:
        self.requests = []

    def open(self, request, timeout: float):
        self.requests.append((request, timeout))
        return FakeResponse()


def _git_runner(argv, **kwargs):
    if "remote" in argv:
        return ProcResult(argv=argv, exit_code=0, stdout=ORIGIN_URL)
    if "--version" in argv:
        return ProcResult(argv=argv, exit_code=0, stdout="git version 2.50.1")
    return ProcResult(argv=argv, exit_code=1)


def _run_probe(configured_base: str):
    opener = RecordingOpener()
    error = None
    returned = None
    try:
        returned = forge.squash_merged_tip(
            "C:\\repo",
            "a" * 40,
            TOKEN,
            configured_base.replace(LF_PLACEHOLDER, "\n"),
            runner=_git_runner,
            opener=opener,
        )
    except forge.ForgeLookupError as exc:
        error = str(exc)
    return opener, returned, error


REFUSED = [
    pytest.param(
        "https://forge.example.com@evil.test", id="userinfo-sends-to-evil-host"
    ),
    pytest.param("https://forge.example.com%2F@evil.test", id="encoded-slash-userinfo"),
    pytest.param("https://user@forge.example.com", id="userinfo-present"),
    pytest.param("https://forge.example.com?x=1", id="query"),
    pytest.param("https://forge.example.com#f", id="fragment"),
    pytest.param(r"https://forge.example.com\@evil.test", id="backslash-in-authority"),
    pytest.param(r"https://evil.test\@forge.example.com", id="backslash-host-swap"),
    pytest.param("https://forge.example.com evil.test", id="embedded-space"),
    pytest.param(f"https://evil.test{LF_PLACEHOLDER}", id="trailing-newline"),
    pytest.param("https://forge.example.com:0x1F90", id="unparsable-port"),
    pytest.param("http://forge.example.com", id="http-scheme"),
    pytest.param("ssh://forge.example.com", id="ssh-scheme"),
    pytest.param("forge.example.com", id="no-scheme"),
    pytest.param("https://forge.example.com/../", id="path-dot-dot"),
    pytest.param("https://forge.example.com/api", id="path-prefix"),
    pytest.param("", id="empty"),
    pytest.param("   ", id="whitespace"),
]

ACCEPTED = [
    pytest.param("https://forge.example.com", "forge.example.com", id="exact-origin"),
    pytest.param(
        "https://forge.example.com:8443", "forge.example.com:8443", id="explicit-port"
    ),
    pytest.param(
        "https://forge.example.com:443", "forge.example.com", id="default-port"
    ),
    pytest.param(
        "https://FoRgE.Example.COM", "forge.example.com", id="mixed-case-host"
    ),
    pytest.param(
        "HTTPS://forge.example.com", "forge.example.com", id="upper-case-scheme"
    ),
    pytest.param("https://forge.example.com.", "forge.example.com.", id="trailing-dot"),
    pytest.param(
        "https://forge.example.com.evil.test",
        "forge.example.com.evil.test",
        id="prefix-sharing-host-resolves-as-configured",
    ),
]


@pytest.mark.parametrize("configured_base", REFUSED)
def test_token_is_refused_for_an_inexact_origin(configured_base: str) -> None:
    opener, returned, error = _run_probe(configured_base)
    assert opener.requests == []
    assert returned is None
    assert error is not None and "trusted" in error.lower()


@pytest.mark.parametrize(("configured_base", "authority"), ACCEPTED)
def test_token_reaches_only_the_exact_trusted_origin(
    configured_base: str, authority: str
) -> None:
    opener, returned, error = _run_probe(configured_base)
    assert error is None
    assert returned is False
    assert len(opener.requests) == 1
    request, timeout = opener.requests[0]
    assert request.full_url.startswith(f"https://{authority}{API_PATH}?")
    assert request.get_header("Authorization") == f"token {TOKEN}"
    assert request.get_method() == "GET"
    assert timeout == 10


def test_redirect_handler_refuses_every_redirect() -> None:
    handler = forge.NoRedirectHandler()
    assert (
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.test")
        is None
    )
