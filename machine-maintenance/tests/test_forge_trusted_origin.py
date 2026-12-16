"""The Windows forge lookup must send the token only to the exact trusted origin.

`Test-SquashMergedTip` attaches `-ForgeToken` to a request built from the
configured `-TrustedForgeBaseUrl`. These cases pin which configured strings may
carry the token. `Invoke-RestMethod` and `git` are stubbed inside the probe, so
no network call is made and no host repository, worktree, or cache is touched.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
REPOS_PS1 = SCRIPTS_DIR / "common" / "windows-repos.ps1"
PROCESS_TIMEOUT = int(os.environ.get("MACHINE_MAINTENANCE_TEST_TIMEOUT", "120"))
TOKEN = "synthetic-token"
ORIGIN_URL = "https://origin.example/team/project.git"
API_PATH = "/api/v1/repos/team/project/pulls"

# A literal newline cannot travel through a Windows environment block, so the
# probe substitutes this placeholder. `$` in a .NET regex also matches before a
# trailing newline, which is the gate bypass the placeholder case covers.
LF_PLACEHOLDER = "%LF%"

PROBE = r"""
$ErrorActionPreference = 'Stop'

. $env:MM_REPOS_PS1

$calls = [System.Collections.Generic.List[object]]::new()

function Invoke-RestMethod {
    param($Uri, $Headers, $Method, $TimeoutSec, $MaximumRedirection)
    $uriString = [string]$Uri
    # Record before parsing: the destination the HTTP layer was handed is the
    # evidence, even when that destination turns out to be unparseable.
    $record = [ordered]@{
        uri                = $uriString
        scheme             = ''
        authority          = ''
        path               = ''
        query              = ''
        parseError         = ''
        authorized         = $false
        maximumRedirection = $MaximumRedirection
    }
    try {
        $parsed = [Uri]$uriString
        $record['scheme'] = $parsed.Scheme
        $record['authority'] = $parsed.Authority
        $record['path'] = $parsed.AbsolutePath
        $record['query'] = $parsed.Query
    } catch {
        $record['parseError'] = $_.Exception.Message
    }
    if ($Headers -is [hashtable] -and $Headers.ContainsKey('Authorization')) {
        $record['authorized'] = [bool]$Headers['Authorization']
    }
    $calls.Add([PSCustomObject]$record)
    return , @()
}

function git {
    param([Parameter(ValueFromRemainingArguments)][object[]]$GitArgs)
    $joined = ($GitArgs | ForEach-Object { [string]$_ }) -join ' '
    if ($joined -match 'remote get-url origin') {
        $global:LASTEXITCODE = 0
        return $env:MM_ORIGIN_URL
    }
    if ($joined -match '--version') {
        $global:LASTEXITCODE = 0
        return 'git version 2.50.1'
    }
    $global:LASTEXITCODE = 1
    return $null
}

$configured = $env:MM_TRUSTED_BASE.Replace($env:MM_LF_PLACEHOLDER, "`n")
$result = [ordered]@{
    configured = $configured
    sent       = $false
    threw      = $false
    message    = ''
    returned   = $null
}
try {
    $merged = Test-SquashMergedTip -RepoPath $env:MM_REPO_PATH -TipSha ('a' * 40) `
        -ForgeToken $env:MM_TOKEN -TrustedForgeBaseUrl $configured
    $result['returned'] = [bool]$merged
} catch {
    $result['threw'] = $true
    $result['message'] = $_.Exception.Message
}
$result['sent'] = $calls.Count -gt 0
if ($calls.Count -gt 0) {
    $first = $calls[0]
    $result['callCount'] = $calls.Count
    $result['uri'] = $first.uri
    $result['scheme'] = $first.scheme
    $result['authority'] = $first.authority
    $result['path'] = $first.path
    $result['query'] = $first.query
    $result['parseError'] = $first.parseError
    $result['authorized'] = $first.authorized
    $result['maximumRedirection'] = $first.maximumRedirection
}
[PSCustomObject]$result |
    ConvertTo-Json -Depth 4 |
    Set-Content -LiteralPath $env:MM_RESULT -Encoding utf8
"""


def _pwsh() -> str:
    resolved = shutil.which("pwsh")
    if resolved is None:
        pytest.skip("pwsh not found on PATH")
    return resolved


def _run_probe(tmp_path: Path, configured_base: str) -> dict[str, object]:
    """Run the real Test-SquashMergedTip against a stubbed HTTP and git layer."""
    probe = tmp_path / "trusted-origin-probe.ps1"
    probe.write_text(PROBE, encoding="utf-8")
    result_path = tmp_path / "probe-result.json"
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    completed = subprocess.run(
        [_pwsh(), "-NoProfile", "-File", str(probe)],
        capture_output=True,
        encoding="utf-8",
        timeout=PROCESS_TIMEOUT,
        env={
            # Only PATH and HOME are inherited: git is a PowerShell function in
            # the probe, so no host git configuration can reach the lookup.
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp_path),
            "MM_REPOS_PS1": str(REPOS_PS1),
            "MM_ORIGIN_URL": ORIGIN_URL,
            "MM_REPO_PATH": str(repo_path),
            "MM_TOKEN": TOKEN,
            "MM_TRUSTED_BASE": configured_base,
            "MM_LF_PLACEHOLDER": LF_PLACEHOLDER,
            "MM_RESULT": str(result_path),
        },
        check=False,
    )
    assert result_path.exists(), completed.stderr
    return json.loads(result_path.read_text(encoding="utf-8-sig"))


# Configured strings that must never carry the token. Each one is refused
# before a request is built: an unparsable, non-https, or inexact origin fails
# closed with the trusted-base message.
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

# Configured strings that must still carry the token, and the authority they
# must reach. A port, host case, scheme case, and trailing dot name exactly the
# host they resolve to, so they stay accepted.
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
def test_token_is_refused_for_an_inexact_origin(
    tmp_path: Path, configured_base: str
) -> None:
    result = _run_probe(tmp_path, configured_base)
    assert result["sent"] is False, f"token was sent: {result}"
    assert result["threw"] is True, f"lookup did not fail closed: {result}"
    assert "trusted" in str(result["message"]).lower(), result["message"]


@pytest.mark.parametrize(("configured_base", "authority"), ACCEPTED)
def test_token_reaches_only_the_exact_trusted_origin(
    tmp_path: Path, configured_base: str, authority: str
) -> None:
    result = _run_probe(tmp_path, configured_base)
    assert result["sent"] is True, f"token was withheld: {result}"
    assert result["threw"] is False, result["message"]
    assert result["authorized"] is True
    assert result["scheme"] == "https"
    assert result["authority"] == authority
    assert result["path"] == API_PATH
    assert result["parseError"] == ""
    # A redirect must never carry the token on to a second origin.
    assert result["maximumRedirection"] == 0
