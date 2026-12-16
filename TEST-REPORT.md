# skills-completion-discipline - Test Report

`2026-12-16T09:25:13-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | Windows process guards: 13 passed, 16 skipped (14 Unix-leg skips plus 2 platform skips); machine-maintenance: 111 passed, 79 skipped, 1 pre-existing failure (#141); project-maintenance: 24 passed, 29 subtests; wrap: 103 passed; smoke-test: 17 passed, 21 subtests |
| **Git** | `9464480` plus this commit's changes |
| **Platform** | Native Windows with pwsh 7.7.1 and Python 3.14.6; Linux and macOS not exercised in this run |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff: 0 findings; markdownlint: 0 errors in 143 files; shellcheck --severity=error: 0 findings; PSScriptAnalyzer 1.25.0: 0 errors in the three modified PowerShell files; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories; inert stub package managers first on a temporary PATH; `HOME` and `XDG_CACHE_HOME` redirected into the job directory; real-CIM smoke used a disposable manifest, output directory, and scratch file under the job directory; no host cache or worktree touched |
| **Pre-existing failure** | #141: `test_locked_temp_directory_does_not_abort_repos_section` observed `temp_git_dir_count == 2` instead of 1 after the Windows ACL denial fixture; unrelated to this change |

## Commands

```bash
uv run --locked --offline pytest machine-maintenance/tests/test_process_guards.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest project-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest wrap/tests -q -p no:cacheprovider
uv run --locked --offline pytest smoke-test/evals/ab -q -p no:cacheprovider
uv run --locked --offline ruff check machine-maintenance/tests
uv run --locked --offline ruff format --check machine-maintenance/tests
npx --yes markdownlint-cli2@0.20.0 "**/*.md" "!.llm-harness/**"
shellcheck --severity=error machine-maintenance/scripts/cleanup.sh
pwsh -NoProfile -Command '"machine-maintenance/scripts/cleanup.ps1", "machine-maintenance/scripts/common/windows-helpers.ps1", "machine-maintenance/scripts/common/windows-disk.ps1" | ForEach-Object { Invoke-ScriptAnalyzer -Path $_ -Severity Error }'
pwsh -NoProfile -File "$TMPDIR/smoke-process-guard.ps1"  # disposable manifest; real Get-CleanupProcessSnapshot CIM query
git diff --check
```
