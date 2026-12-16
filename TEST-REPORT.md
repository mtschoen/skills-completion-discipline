# skills-completion-discipline - Test Report

`2026-12-16T10:23:30-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | cleanup.sh argument validation: 31 passed (11 red before the fix); machine-maintenance: 170 passed, 76 skipped, 0 failed; project-maintenance: 24 passed, 29 subtests; wrap: 98 passed, 5 skipped; smoke-test: 17 passed, 21 subtests; docs-update and escalate-over-shortcut collect no tests yet (exit 5, tolerated by CI) |
| **Git** | `b7219f1` plus this commit's changes |
| **Platform** | Linux with GNU bash 5.3.20 and Python 3.13.13; pwsh 7.6.5 is installed but no PowerShell file changed, so no PowerShell case ran; native Windows and macOS were not exercised |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff check: 0 findings across every skill's `evals/` and `tests/`; ruff format --check: 11 files already formatted; shellcheck 0.11.0 `--severity=error`: 0 findings on all tracked `.sh`; markdownlint-cli2 0.20.0: 0 errors in 143 files; `git diff --check`: clean; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories only, with `HOME` pointed inside them; every invocation names a temporary manifest and a temporary output directory, and each rejected command line is asserted to leave the manifest target file present and the output directory uncreated; the manual CLI probe ran in a `mktemp -d` directory and produced nothing but its own log. No host cache, worktree, repository, or forge was read, and no audit or cleanup script ran against this host's real state |
| **Pre-existing failure** | None observed on this host. #141 (`test_locked_temp_directory_does_not_abort_repos_section`) is a Windows-only observation and its file skips here |

## Commands

```bash
uv run --locked --offline pytest machine-maintenance/tests/test_cleanup_arguments.py -q -p no:cacheprovider
uv run --locked --offline pytest machine-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest project-maintenance/tests -q -p no:cacheprovider
uv run --locked --offline pytest wrap/tests -q -p no:cacheprovider
uv run --locked --offline pytest smoke-test/evals/ab -q -p no:cacheprovider
uv run --locked --offline pytest docs-update/evals --ignore=docs-update/evals/scenarios -q -p no:cacheprovider
uv run --locked --offline pytest escalate-over-shortcut/evals --ignore=escalate-over-shortcut/evals/scenarios -q -p no:cacheprovider
uv run --locked --offline ruff check docs-update/evals escalate-over-shortcut/evals project-maintenance/evals \
  project-maintenance/tests wrap/tests machine-maintenance/tests smoke-test/evals/ab
uv run --locked --offline ruff format --check machine-maintenance/tests
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
npx --yes markdownlint-cli2@0.20.0 "**/*.md" "!.llm-harness/**"
git diff --check
```

## Notes

- Red first: the 31 new cases in `machine-maintenance/tests/test_cleanup_arguments.py`
  ran 11 failed, 20 passed against `b7219f1`. The failures were the two `--help`
  forms, all seven flag-shaped-operand cases, the manifest path missing from the
  "not found" error, and the errexit case. After the fix all 31 pass.
- The 76 machine-maintenance skips are the win32-gated files
  (`test_windows_audit_failures.py`, `test_windows_squash_merge.py`,
  `test_windows_cleanup_lock.py`, and the Windows legs of the parametrized
  files), which cannot run on this host. The new file is not platform gated: it
  resolves `bash` the way `test_audit_scripts.py` does, so it reaches Git Bash on
  win32 and ran here on Linux only.
- Errexit is pinned by behavior rather than by reading the source: pointing
  `--output-dir` at a path under a regular file makes `mkdir -p` fail, and
  `test_uncreatable_output_directory_stops_before_the_reader` asserts a non-zero
  exit with no Python traceback in the output. Reverting line 3 to
  `set -uo pipefail` turns exactly that case red (1 failed, 30 passed), which is
  how the mutation was measured.
- The rest of the script was re-read for constructs whose non-zero exit is
  expected under `set -e`: both `command -v` probes sit in `if` conditions, the
  argument `case` branches end in an assignment, a `shift`, or an explicit
  `exit`, and the final `python3 - <<'PYEOF'` reader is the last command, so its
  0, 1, and 2 statuses still become the script's status. The suite's existing
  exit-2 refusal assertions and exit-0 `skipped_precondition` assertions pass
  unchanged.
- `--help` documents the 0, 1, and 2 contract that `README.md` and `SKILL.md`
  already state. A precondition skip on a non-worktree item still exits 0, so the
  usage text does not claim that a skip sets 2.
- Argument handling kept the existing flags, spellings, defaults, and
  `cleanup-log.jsonl` record shape; `test_dry_run_against_a_temporary_manifest_is_unchanged`
  and `test_output_dir_defaults_to_the_manifest_directory` pin the record fields
  and the manifest-directory default. `cleanup.sh` changed by 44 insertions and
  11 deletions.
