# skills-completion-discipline - Test Report

`2026-12-16T10:31:30-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | Absolute cleanup targets and plugin registry: 16 passed (13 red before the fix); machine-maintenance: 186 passed, 76 skipped, 0 failed (rebased onto PR 147); project-maintenance: 24 passed, 29 subtests; wrap: 98 passed, 5 skipped; smoke-test: 17 passed, 21 subtests |
| **Git** | `33262ea` plus this commit's changes |
| **Platform** | Linux with pwsh 7.6.5 and Python 3.13.13; native Windows and macOS not exercised in this run |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff check and ruff format --check on `machine-maintenance/tests`: 0 findings; markdownlint: 0 errors in 143 files; shellcheck --severity=error: 0 findings, and no `.sh` file changed; PowerShell parse check: 0 errors on `cleanup.ps1` and `common/windows-harness.ps1`; PSScriptAnalyzer is not installed on this host and did not run; `git diff --check` clean; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories only. The harness cases dot-source the real section module and override `Invoke-CommandWithTimeout`, so no real `npm`, plugin registry, cache, worktree, or forge is reached. The cleanup cases run `cleanup.ps1` with stub package managers first on a temporary `PATH` and every target inside the temporary directory. The two `audit.ps1 -Sections harness` end-to-end runs used a fixture `HOME`, a stub `npm`, and a restricted `PATH`; no audit or cleanup script ran against this host's real state |
| **Pre-existing failure** | None observed on this host. #141 (`test_locked_temp_directory_does_not_abort_repos_section`) is a Windows-only observation and its file skips here |

## Commands

```bash
uv run --locked --offline pytest machine-maintenance/tests/test_windows_absolute_targets.py machine-maintenance/tests/test_windows_plugin_registry.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest project-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest wrap/tests -q -p no:cacheprovider
uv run --locked --offline pytest smoke-test/evals/ab -q -p no:cacheprovider
uv run --locked --offline ruff check machine-maintenance/tests
uv run --locked --offline ruff format --check machine-maintenance/tests
npx --yes markdownlint-cli2@0.20.0 "**/*.md" "!.llm-harness/**"
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
pwsh -NoProfile -Command '$e = $null; foreach ($f in @("machine-maintenance/scripts/common/windows-harness.ps1","machine-maintenance/scripts/cleanup.ps1")) { [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f).Path, [ref]$null, [ref]$e) | Out-Null; "$f parse errors: $($e.Count)" }'
env -i PATH="$fixture/bin:$pwsh_dir:/usr/bin:/bin" HOME="$fixture/home" LOCALAPPDATA="$fixture/local" pwsh -NoProfile -File machine-maintenance/scripts/audit.ps1 -Sections harness -OutputDir "$fixture/out" -SkipElevated
git diff --check
```

## Notes

- Before the change, `cleanup.ps1` deleted `../outside/target.tmp` relative to its
  own working directory and exited 0; after it, the same manifest item is refused
  with `approved target path is not absolute`, the file survives, and the run
  exits 2. The refusal also appears in a `-DryRun` preview, and the rest of the
  manifest still executes. Both runs are in `104w-red.log` and `104w-green.log`.
- Before the change, a truncated `installed_plugins.json` still produced a
  `plugin_cache_stale` finding and no blocked entry; after it, the harness section
  reports `Plugin registry could not be verified: ...`, exports
  `raw/harness.json` `stale_plugin_cache` as `null`, and emits no finding. A
  verified registry now suppresses the clones it registers, so only unreferenced
  `temp_git_*` clones are reported, each with its own byte count instead of the
  section total.
- The 76 machine-maintenance skips are the win32-gated files
  (`test_windows_audit_failures.py`, `test_windows_squash_merge.py`,
  `test_windows_cleanup_lock.py`, and the Windows legs of the parametrized
  files), which cannot run on this host. The two new files are not platform
  gated: they skip only when `pwsh` is absent from `PATH`, and they stay runnable
  on win32.
- Native Windows was not run. On this host PowerShell's `Join-Path` normalizes the
  scripts' `\` separators, so one plugin fixture layout
  (`$HOME/.claude/plugins/...`) exercises the section here and on win32; the
  Windows-only path forms (`\\?\` prefixes, drive-relative `C:foo`) were not
  exercised, and `[IO.Path]::IsPathFullyQualified` was measured only through its
  POSIX behaviour.
- Issue 104 item 6(b) (cmd shim metacharacters) and 6(d) (blocked reporting for a
  failed global npm audit) needed no change. Main already passes every `.cmd`
  token through a per-invocation environment variable expanded with `/V:ON`, and
  `test_command_shim_preserves_arguments_without_command_injection` asserts that
  `& echo injected > injected.txt &`, `%PATH%`, `^|<>!`, and `!!bang!!` arrive as
  literal data with nothing created; the reference design's
  `throw 'Unsafe cmd shim argument'` would fail that test and refuse legitimate
  arguments. `windows-harness.ps1` already reports
  `npm outdated -g --json could not be evaluated` with a `null` raw export, which
  `test_npm_outdated_requires_recognized_command_and_json_results` covers. Both
  tests are win32 gated and skip here, so that evidence is the code and the test
  text, not a local run.
- Known gap left by this lane: `cleanup.sh` resolves a non-cache item's `path`
  against its working directory the same way `cleanup.ps1` did, and Unix scripts
  were out of scope for this change.
