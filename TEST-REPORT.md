# skills-completion-discipline - Test Report

`2026-12-16T08:31:40-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | machine-maintenance: 162 total (98 passed, 1 failed, 63 skipped); cache target binding: 11 passed, 10 Unix-only skipped; project-maintenance: 24 passed, 29 subtests; wrap: 103 passed; smoke-test: 17 passed, 21 subtests |
| **Git** | `fed725f` plus this commit's changes |
| **Platform** | Native Windows with pwsh 7.7.1; macOS not exercised |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff: 0 findings; markdownlint: 0 findings; shellcheck: 0 findings; PSScriptAnalyzer: 0 error findings; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories; Windows `.cmd` stub package managers first on a temporary PATH; `HOME` and `XDG_CACHE_HOME` redirected into the temporary directory; NTFS junctions only in temporary directories; no host cache or worktree touched |
| **Pre-existing failure** | `test_locked_temp_directory_does_not_abort_repos_section`: ACL denial remains readable on this host; tracked in #141 |

## Commands

```bash
uv run --locked --offline pytest machine-maintenance/tests/test_cache_target_binding.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest project-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest wrap/tests -q -p no:cacheprovider
uv run --locked --offline pytest smoke-test/evals/ab -q -p no:cacheprovider
uv run --locked --offline ruff check docs-update/evals escalate-over-shortcut/evals project-maintenance/evals project-maintenance/tests wrap/tests machine-maintenance/tests smoke-test/evals/ab
uv run --locked --offline ruff format --check docs-update/evals escalate-over-shortcut/evals project-maintenance/evals project-maintenance/tests wrap/tests machine-maintenance/tests smoke-test/evals/ab
npx --yes markdownlint-cli2@0.20.0 "**/*.md" "!.llm-harness/**"
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
pwsh -NoProfile -Command '$files = @("machine-maintenance/scripts/cleanup.ps1", "machine-maintenance/scripts/common/windows-disk.ps1"); $files | ForEach-Object { Invoke-ScriptAnalyzer -Path $_ -Severity Error }'
git diff --check
```
