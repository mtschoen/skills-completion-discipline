# skills-completion-discipline - Test Report

`2026-12-16T06:02:23-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | machine-maintenance (native Windows): 141 total (96 passed, 1 failed, 44 skipped); all changed-behavior cases passed |
| **Git** | `c90a909` plus this commit's changes |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff: 0 findings; markdownlint: 0 findings; shellcheck: 0 findings; PSScriptAnalyzer: 0 error findings; 0 new suppressions or documented exceptions |
| **Isolation** | Scratch pytest directories; focused Windows cases use isolated Git repositories and synthetic forge responses |
| **Pre-existing failure** | `test_locked_temp_directory_does_not_abort_repos_section`: ACL denial remains readable on this host; tracked in #141 |

## Commands

```bash
python -m pytest -q -p no:cacheprovider machine-maintenance/tests --basetemp "$TMPDIR/windows-full-2"
uv run --locked --offline ruff check machine-maintenance/tests
uv run --locked --offline ruff format --check machine-maintenance/tests
markdownlint-cli2 "**/*.md" "!**/.llm-harness/**"
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
pwsh -NoProfile -Command '$files = @("machine-maintenance/scripts/cleanup.ps1", "machine-maintenance/scripts/common/windows-helpers.ps1", "machine-maintenance/scripts/common/windows-repos.ps1"); $files | ForEach-Object { Invoke-ScriptAnalyzer -Path $_ -Severity Error }'
git diff --check
```
