# skills-completion-discipline - Test Report

`2026-12-16T13:56:48-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | machine-maintenance: 337 passed, 76 skipped, 0 failed; Python scaffold on real CPython 3.9.25: 151 passed; project-maintenance: 24 passed, 29 subtests; wrap: 98 passed, 5 skipped; smoke-test: 17 passed, 21 subtests; docs-update and escalate-over-shortcut: no tests collected (exit 5, which CI tolerates) |
| **Git** | `230f5eb4` merged with `b3ea7850`, plus this commit's changes |
| **Platform** | Linux with Python 3.13.13 (repository venv) and cached CPython 3.9.25 for the floor leg; pwsh 7.6.5 present, but the win32-gated files still skip; native Windows and macOS not exercised |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff under `machine-maintenance/ruff.toml` (`target-version = "py39"`): 0 findings; `ruff format --check`: 104 files already formatted; Python 3.9 floor check: 7 of 7 files parse under 3.13 and 3.9.25; markdownlint: 0 errors in 144 files; shellcheck --severity=error: 0 findings; wrap mod validation and 173 tests passed; `git diff --check` clean; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories; the new tests spawn only `sys.executable` and inert stub tools written into a temporary PATH, with `HOME` and `XDG_CACHE_HOME` redirected into the temporary directory; the resolver's whole host view (operating system, home, environment, directory existence) is injected, so no real cache, repository, registry or network is touched; `mm.py` was smoke-run under `env -i` with a temporary `HOME` and an empty output directory |
| **Pre-existing failure** | None observed on this host under Python 3.13. Under 3.9 the existing suite cannot run at all, for two pre-existing reasons recorded in Notes |

## Commands

```bash
uv run --locked --offline pytest machine-maintenance/tests/test_mm_floor.py machine-maintenance/tests/test_mm_findings.py machine-maintenance/tests/test_mm_locations.py machine-maintenance/tests/test_mm_proc_measure.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests/test_windows_absolute_targets.py machine-maintenance/tests/test_windows_plugin_registry.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest project-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest wrap/tests -q -p no:cacheprovider
uv run --locked --offline pytest smoke-test/evals/ab -q -p no:cacheprovider
uv run --locked --offline pytest docs-update/evals --ignore=docs-update/evals/scenarios -q -p no:cacheprovider
uv run --locked --offline pytest escalate-over-shortcut/evals --ignore=escalate-over-shortcut/evals/scenarios -q -p no:cacheprovider
uv run --locked --offline ruff check machine-maintenance/tests machine-maintenance/scripts
uv run --locked --offline ruff format --check machine-maintenance/tests machine-maintenance/scripts
uv run --locked --offline python ci/python-floor.py machine-maintenance/scripts
/tmp/py39probe/bin/python -m pytest machine-maintenance/tests/test_mm_floor.py machine-maintenance/tests/test_mm_findings.py machine-maintenance/tests/test_mm_locations.py machine-maintenance/tests/test_mm_proc_measure.py -q -p no:cacheprovider
/tmp/py39probe/bin/python ci/python-floor.py machine-maintenance/scripts
(cd machine-maintenance && /tmp/py39probe/bin/python -m pytest tests/test_mm_*.py -q)
npx --yes markdownlint-cli2@0.20.0 "**/*.md" "!.llm-harness/**"
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
pwsh -NoProfile -Command '$e = $null; foreach ($f in @("machine-maintenance/scripts/common/windows-harness.ps1","machine-maintenance/scripts/cleanup.ps1")) { [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f).Path, [ref]$null, [ref]$e) | Out-Null; "$f parse errors: $($e.Count)" }'
env -i PATH="$fixture/bin:$pwsh_dir:/usr/bin:/bin" HOME="$fixture/home" LOCALAPPDATA="$fixture/local" pwsh -NoProfile -File machine-maintenance/scripts/audit.ps1 -Sections harness -OutputDir "$fixture/out" -SkipElevated
git diff --check
```

## Notes

- Slice 1 of issue 145 adds the Python scaffold only: `scripts/mm.py`,
  `scripts/mm/{cli,findings,locations,measure,proc}.py`, `ruff.toml`,
  `ci/python-floor.py`, the 3.9 leg in `lint.yml`, and four new test modules.
  No behavior changed: `audit.sh`, `cleanup.sh`, `audit.ps1`, `cleanup.ps1`,
  `common/windows-*.ps1`, `SKILL.md` and both READMEs are untouched and remain
  what the skill tells agents to run.
- `mm.py audit` publishes `findings.json`, `report.md` and the four pinned
  headings, and records one blocked entry per requested section
  ("Section probe is not implemented yet (issue 145 migration slice 2)"), with
  no `raw/<section>.json`, so the Summary reads "not run" rather than claiming
  a measurement. `mm.py cleanup` refuses with exit 1 and writes no
  `cleanup-log.jsonl`, because a runner with no handlers must not publish
  records that read like real cleanup results. Measured by smoke run.
- The new GitHub-hosted `python-3-9` job runs the floor check and
  `tests/test_mm_*.py`, not the whole machine-maintenance suite, which cannot
  run under 3.9 today. Measured on a real CPython 3.9.25: three existing test
  modules (`test_audit_failures.py`, `test_process_guards.py`,
  `test_windows_audit_failures.py`, plus the two that import the last) fail to
  import because their signatures annotate PEP 604 unions, and
  `scripts/cleanup.sh`'s embedded script raises
  `TypeError: unsupported operand type(s) for |: 'types.GenericAlias' and
  'NoneType'` at def time, which fails
  `test_cleanup_command_failure_is_retained_and_fails_overall_status` and
  `test_cleanup_launch_failure_preserves_evidence_and_later_actions`. That is
  the floor breach design spec section 5 already names; slice 3 removes it and
  the leg widens with it.
- The floor guard's below-3.9 branch was exercised on a real interpreter with
  a faked `sys.version_info` of `(3, 8, 10)`: one actionable stderr line, exit
  1, nothing published. No interpreter older than 3.9 is installed here and
  none was downloaded, so a genuine too-old run was not possible; the guard
  region is additionally proven to parse at `feature_version=(3, 4)` and to
  contain no f-string, annotation or walrus.
- Measured while configuring `ruff.toml`: with `target-version = "py39"`,
  ruff's UP045 suggests `X | None` only in files carrying
  `from __future__ import annotations`, and ruff's own parser rejects `match`
  and `except*` at that target. The py39 target therefore guards the floor
  instead of merely declining to modernize, which is why no rule is ignored.
- `machine-maintenance/ruff.toml` is the closest config for every `.py` under
  the skill, tests included, because ruff resolves one config per invocation
  from the working directory. Measured: the resolved `target_version` is 3.9
  for both `tests/` and `scripts/`. The selected rules leave the existing
  tests clean, and E501 stays off as it is in ruff's own default selection.
- `measure.py` reports apparent byte totals (`st_size`), not the block-rounded
  disk usage `du -sk` reports, and skips symlinks as the Windows probe skips
  reparse points. Slice 2 inherits that difference when it switches the Unix
  disk section, so its evidence strings will not be byte-identical to
  `audit.sh`'s for the same tree.
- Review hardening uses `pnpm config get cache-dir`, .NET's `global-packages`
  and `http-cache` locations, native Windows path normalization, native home
  variables, isolated subprocess lookup, fail-closed root inspection, and
  deterministic `scandir` closure. Nine regression cases failed before these
  fixes and passed afterward.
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
- The 76 machine-maintenance skips on this host are platform- or tool-gated
  cases. Native Windows cannot run here; the PowerShell-driven cases run when
  `pwsh` is available and their win32-only legs remain skipped.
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
