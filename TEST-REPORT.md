# skills-completion-discipline - Test Report

`2026-12-16T09:50:25-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | Trusted forge origin: 24 passed (10 red before the fix); machine-maintenance: 139 passed, 76 skipped, 0 failed; project-maintenance: 24 passed, 29 subtests; wrap: 98 passed, 5 skipped; smoke-test: 17 passed, 21 subtests |
| **Git** | `9f1a061` plus this commit's changes |
| **Platform** | Linux with pwsh 7.6.5 and Python 3.13.13; native Windows and macOS not exercised in this run |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff: 0 findings; markdownlint: 0 errors in 143 files; shellcheck --severity=error: 0 findings; PSScriptAnalyzer is not installed on this host and did not run; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories; `Invoke-RestMethod` and `git` are PowerShell functions inside the probe, so no network call is made and no host repository, worktree, cache, or forge is touched; the probe inherits only `PATH` and a temporary `HOME` |
| **Pre-existing failure** | None observed on this host. #141 (`test_locked_temp_directory_does_not_abort_repos_section`) is a Windows-only observation and its file skips here |

## Commands

```bash
uv run --locked --offline pytest machine-maintenance/tests/test_forge_trusted_origin.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest project-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest wrap/tests -q -p no:cacheprovider
uv run --locked --offline pytest smoke-test/evals/ab -q -p no:cacheprovider
uv run --locked --offline ruff check machine-maintenance/tests
uv run --locked --offline ruff format --check machine-maintenance/tests
npx --yes markdownlint-cli2@0.20.0 "**/*.md" "!.llm-harness/**"
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
pwsh -NoProfile -Command '$e = $null; [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path "machine-maintenance/scripts/common/windows-repos.ps1").Path, [ref]$null, [ref]$e) | Out-Null; $e.Count'
git diff --check
```

## Notes

- The 76 machine-maintenance skips are the win32-gated files
  (`test_windows_audit_failures.py`, `test_windows_squash_merge.py`,
  `test_windows_cleanup_lock.py`, and the Windows legs of the parametrized
  files), which cannot run on this host. The new
  `test_forge_trusted_origin.py` is not platform gated: it skips only when
  `pwsh` is absent from `PATH`, and it stays runnable on win32.
- The two win32-gated files that pass `-TrustedForgeBaseUrl` use
  `https://forge.invalid` and `https://trusted.example`. Both still pass the new
  gate, and `GetLeftPart(Authority)` reproduces each configured string exactly,
  so both stubbed endpoints are byte-identical to the ones main built. Measured
  directly under pwsh on this host; the win32-gated tests themselves were not
  executed.
- PowerShell parse check on the modified script reported 0 errors, and
  `Test-SquashMergedTip`'s parameter set is unchanged
  (`RepoPath,TipSha,ForgeToken,TrustedForgeBaseUrl`).
