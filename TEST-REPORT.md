# skills-completion-discipline - Test Report

`2026-12-16T16:13:10-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | machine-maintenance: 404 passed, 76 skipped, 0 failed; Python package plus the cleanup-guard legs on real CPython 3.9.25 (`tests/test_mm_*.py`): 218 passed; project-maintenance: 24 passed, 29 subtests; wrap: 98 passed, 5 skipped; smoke-test: 17 passed, 21 subtests; docs-update and escalate-over-shortcut: no tests collected (exit 5, which CI tolerates) |
| **Git** | base `2d52120` (slice 2, pull request 151) plus this commit's changes |
| **Platform** | Linux with Python 3.13.13 (borrowed slice-2 worktree venv; this worktree has no `.venv`) and cached CPython 3.9.25 for the floor leg; pwsh 7.6.5 present, but the win32-gated files still skip; native Windows not exercised; the macOS cleanup kinds run on this Linux host by injecting the operating system into the cleanup runner, not on native macOS |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff under `machine-maintenance/ruff.toml` (`target-version = "py39"`): `ruff check scripts tests` 0 findings; `ruff format --check scripts tests`: 41 files already formatted; Python 3.9 floor check: 21 of 21 files parse under both 3.13 and 3.9.25; markdownlint-cli2 0.20.0: 0 errors in the changed markdown (TEST-REPORT.md); no shell script changed, so shellcheck is unaffected; `git diff --check` clean; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories; `cleanup --execute` ran only against temporary directories and temporary git repositories the tests create, never against this machine's real caches, worktrees or processes; every guard takes the injectable bounded runner and the injected `Environment` (operating system, home, variables), so the macOS kinds and guard failures run in-process on Linux; the subprocess legs spawn only `sys.executable`, git and inert PATH stubs, with `HOME` and `XDG_CACHE_HOME` redirected under the temporary directory and the host cache-override variables scrubbed; the process-guard legs match a fixture file through a stub `pgrep`, never the real process table |
| **Pre-existing failure** | None observed. `scripts/cleanup.sh` still embeds the PEP 604 annotation that raises `TypeError` at def time on 3.9, but no test runs cleanup.sh anymore, so nothing executes it; the 3.9 leg stays on `tests/test_mm_*.py` because the four Windows-scoped test modules still fail 3.9 import collection until slices 4 and 5 add their future imports |

## Commands

```bash
V=~/skills-completion-discipline-worktrees/issue-145-slice2/.venv/bin
$V/python -m pytest machine-maintenance/tests -q -p no:cacheprovider
$V/python -m pytest project-maintenance/tests -q -p no:cacheprovider
$V/python -m pytest wrap/tests -q -p no:cacheprovider
$V/python -m pytest smoke-test/evals/ab -q -p no:cacheprovider
$V/python -m pytest docs-update/evals --ignore=docs-update/evals/scenarios -q -p no:cacheprovider
$V/python -m pytest escalate-over-shortcut/evals --ignore=escalate-over-shortcut/evals/scenarios -q -p no:cacheprovider
(cd machine-maintenance && $V/ruff check scripts tests)
(cd machine-maintenance && $V/ruff format --check scripts tests)
$V/python ci/python-floor.py machine-maintenance/scripts
/tmp/py39probe/bin/python ci/python-floor.py machine-maintenance/scripts
(cd machine-maintenance && /tmp/py39probe/bin/python -m pytest tests/test_mm_*.py -q -p no:cacheprovider)
npx --yes markdownlint-cli2@0.20.0 "TEST-REPORT.md"
git diff --check
```

## Notes

- Slice 3 of issue 145 implements the shared cleanup core:
  `scripts/mm/cleanup/runner.py` (manifest loop, classification gate, log
  writer, exit statuses), `scripts/mm/cleanup/guards.py` (precondition
  dispatch and the PR 140, 142, 143 re-checks), `scripts/mm/cleanup/handlers.py`
  (per-kind execution for the Unix kinds), the `pgrep -f` probe in
  `scripts/mm/osprobes/posix.py`, and the issue-104 item-7 argument
  validation in `cli.py`. `mm.py cleanup --manifest F [--execute]` works on
  Linux and macOS with the dry run as the default; on Windows cleanup keeps
  refusing with a message naming slice 5 and `cleanup.ps1`. `cleanup.sh`,
  `audit.sh`, the PowerShell files and `SKILL.md` are untouched and stay the
  documented entry points until slice 6.
- Every cleanup.sh guard exists in the Python version and fails closed: the
  classification gate and its suggested-command message, the `uv cache clean`
  trap, `process_stopped`/`no_uv_lock` with the anchored full-command-line
  pgrep patterns, `worktree_clean` (dirty tree, admin-dir `locked`, `*.lock`,
  audited HEAD, branch, merge ref and head, ancestry), `dir_empty`, the PR 142
  cache binding (absolute, real directory, no symlink, and the tool's own
  query must resolve to the approved path), the second-pass evidence and
  `tip_sha` re-checks immediately before removal, the handler's lock
  precheck, the single `--force` with Git's locked-tree fatal classified as a
  refusal (PR 126), `temp_file` single-file unlink that refuses directories,
  the exact-delete directory kinds, unknown-kind refusal while the rest of
  the manifest runs, unknown-precondition refusal, the exit codes 0, 1, 2
  with refusal outweighing failure, and the trailing `volume_free_space`
  record. Log record keys, outcome values and reason strings match
  cleanup.sh.
- Test conversion: `test_cleanup_arguments.py`, the Unix legs of
  `test_cache_target_binding.py`, `test_process_guards.py` and
  `test_worktree_recheck.py`, `test_unix_worktree_lock.py`, the Unix cleanup
  legs of `test_audit_scripts.py` and `_run_cleanup` in
  `test_audit_failures.py` now invoke `[sys.executable, mm.py, cleanup]`;
  the pwsh legs still exercise `cleanup.ps1` until slice 5. No assertion was
  weakened. The only fixture change: the restricted-PATH legs no longer
  symlink `python3`, `dirname` and `mkdir`, which only cleanup.sh spawned.
- New tests: `test_mm_cleanup_guards.py` (27 cases) covers the guards the
  inherited tests did not pin: the uv trap and its text-specificity,
  `dir_empty` pass/block/missing, dry runs still evaluating preconditions,
  unknown preconditions, `temp_file` symlink/missing/directory behavior, the
  exact-delete kind against a tree, a file, a symlinked directory and a
  missing target, unknown-kind continuation, exit-status precedence, the
  single-object manifest, malformed and non-object manifests failing closed
  before any action, the injected-macOS brew success and failure, the
  cache-binding refusals for multi-line output, a relative reported path and
  a failed query spawn, the `worktree_clean` missing-path refusal, the
  fail-closed worktree verification on a git probe that cannot run, and the
  runner's broad catch turning a crashing handler into a failed item while
  the manifest continues. `test_worktree_recheck.py` gained the Unix
  second-pass evidence and tip refusals (the Unix analogs of the two Windows
  PR 140 tests), and `test_unix_worktree_lock.py` gained a handler
  lock-precheck test whose git shim takes the lock at the ancestry check,
  after the evidence re-check and before the precheck.
- Mutation evidence, each mutation restored byte-identical afterwards:
  disabling the worktree evidence re-check failed 10 tests; disabling the
  `tip_sha` re-check failed `test_unix_tip_changed_since_audit_is_refusal`;
  disabling the handler's `worktree_locked` precheck failed only the new
  `test_unix_handler_rechecks_the_lock_before_removal` (the older late-lock
  test stays green because Git's own fatal still refuses, which is why the
  new test was needed); disabling the reported-versus-approved cache
  comparison failed 2 binding tests; disabling the pgrep fail-closed
  exit-code branch failed the three pgrep-error cases.
- Differences from cleanup.sh, all fail-closed or untested-shell behavior: a
  timed-out or unspawnable guard or handler check refuses or fails through
  the bounded runner's error channel instead of raising, and a timed-out
  removal check refuses rather than proceeding; a malformed manifest, or a
  manifest holding a non-object item, exits 1 with a one-line error before
  any action instead of a mid-run traceback; an unreadable `dir_empty`
  directory skips the item instead of crashing; an unreadable volume at the
  end marks the run failed instead of crashing. Record keys, outcomes,
  messages and exit codes otherwise match cleanup.sh.
- Added lines: 893 outside tests (cleanup package 733, `cli.py` +133/-22,
  `posix.py` +17/-2, the `lint.yml` 3.9-leg comment +10/-8) and 886 in
  tests, within the brief's about-800 expectation and 1,500 stop threshold.
  Every module stays under 500 lines (`guards.py` 294, `runner.py` 240,
  `handlers.py` 189, `cli.py` 287).
- Slice 1/2 modules changed minimally, as the brief requires: `cli.py`
  replaces the placeholder cleanup refusal with the real dispatch (its
  docstring and the `--dry-run`/`--execute` destination change with it, and
  its parser classes now carry cleanup.sh's error wording and exit-1
  contract), and `osprobes/posix.py` adds the pgrep probe its docstring
  already announced. The `lint.yml` 3.9-leg comment was updated to the
  post-slice-3 truth; the leg itself is unchanged.
- `test_mm_floor.py`'s slice-1 assertion "cleanup refuses until the shared
  runner lands" pinned the placeholder this slice replaces; it became a
  Windows-refusal test (in-process, injected `sys.platform`) asserting the
  same honesty: exit 1, a message naming `cleanup.ps1`, and no
  `cleanup-log.jsonl` written.
