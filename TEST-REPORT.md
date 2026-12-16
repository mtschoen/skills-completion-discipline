# skills-completion-discipline - Test Report

`2026-12-16T14:53:35-08:00`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | machine-maintenance: 373 passed, 76 skipped, 0 failed; Python package plus the new disk-cache legs on real CPython 3.9.25 (`tests/test_mm_*.py`): 190 passed; project-maintenance: 24 passed, 29 subtests; wrap: 98 passed, 5 skipped; smoke-test: 17 passed, 21 subtests; docs-update and escalate-over-shortcut: no tests collected (exit 5, which CI tolerates) |
| **Git** | base `731d0c6` (slice 1, pull request 149) plus this commit's changes |
| **Platform** | Linux with Python 3.13.13 (repository venv) and cached CPython 3.9.25 for the floor leg; pwsh 7.6.5 present, but the win32-gated files still skip; native Windows not exercised; the macOS branches run on this Linux host by injecting the operating system into the section probes, not on native macOS |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff under `machine-maintenance/ruff.toml` (`target-version = "py39"`): `ruff check scripts tests` 0 findings; `ruff format --check scripts tests`: 36 files already formatted; Python 3.9 floor check: 17 of 17 files parse under both 3.13 and 3.9.25; markdownlint-cli2 0.20.0: 0 errors in 144 files; no shell script changed, so shellcheck is unaffected; `git diff --check` clean; 0 new suppressions or documented exceptions |
| **Isolation** | pytest temporary directories; every section probe takes injected seams (the bounded runner, the tree measurer, the directory-existence check and the operating system), so all six sections, both the Linux and macOS branches and every ruling-2 cache kind run on Linux against temporary directories; the new tests spawn only `sys.executable` and inert PATH stubs, with `HOME`, `XDG_CACHE_HOME` and `XDG_DATA_HOME` redirected under the temporary directory and the host cache-override variables scrubbed; the parity run was read-only against the real host into separate output directories under the lane-report directory, with no forge token, and the repos leg used a small synthetic root rather than scanning `$HOME` |
| **Pre-existing failure** | None observed on this host under Python 3.13. Under 3.9 the whole machine-maintenance suite still cannot run, because `scripts/cleanup.sh` embeds a PEP 604 union annotation in a def signature, which raises `TypeError` at def time on 3.9; slice 3 removes it, and the 3.9 leg runs `tests/test_mm_*.py` until then |

## Commands

```bash
.venv/bin/python -m pytest machine-maintenance/tests -q -p no:cacheprovider
.venv/bin/python -m pytest project-maintenance/tests -q -p no:cacheprovider
.venv/bin/python -m pytest wrap/tests -q -p no:cacheprovider
.venv/bin/python -m pytest smoke-test/evals/ab -q -p no:cacheprovider
.venv/bin/python -m pytest docs-update/evals --ignore=docs-update/evals/scenarios -q -p no:cacheprovider
.venv/bin/python -m pytest escalate-over-shortcut/evals --ignore=escalate-over-shortcut/evals/scenarios -q -p no:cacheprovider
(cd machine-maintenance && ../.venv/bin/ruff check scripts tests)
(cd machine-maintenance && ../.venv/bin/ruff format --check scripts tests)
.venv/bin/python ci/python-floor.py machine-maintenance/scripts
/tmp/py39probe/bin/python ci/python-floor.py machine-maintenance/scripts
(cd machine-maintenance && /tmp/py39probe/bin/python -m pytest tests/test_mm_*.py -q -p no:cacheprovider)
npx --yes markdownlint-cli2@0.20.0 "TEST-REPORT.md"
git diff --check
# Parity, read-only against the real host, separate output directories, no forge token:
bash machine-maintenance/scripts/audit.sh --sections disk,env,harness,os,processes --output-dir "$PARITY/sh" --skip-elevated
.venv/bin/python machine-maintenance/scripts/mm.py audit --sections disk,env,harness,os,processes --output-dir "$PARITY/py" --skip-elevated
bash machine-maintenance/scripts/audit.sh --sections repos --repo-roots "$PARITY/repos-root" --output-dir "$PARITY/repos-sh"
.venv/bin/python machine-maintenance/scripts/mm.py audit --sections repos --repo-roots "$PARITY/repos-root" --output-dir "$PARITY/repos-py"
```

## Notes

- Slice 2 of issue 145 implements the Unix audit sections: the six
  `scripts/mm/sections/` modules (`disk`, `repos`, `processes`, `env`,
  `harness`, `oshealth`), the cache-spec data table extracted to
  `sections/cache_specs.py` to keep `disk.py` under the 500-line budget, and
  `scripts/mm/osprobes/posix.py` (bounded journalctl, systemctl, ps, brew and
  tmutil probes). `cli.py` dispatches the selected sections and prefixes each
  clean and blocked line with its `[section]` tag. `audit.sh`, `cleanup.sh`,
  the PowerShell files and `SKILL.md` are untouched and stay the documented
  entry points until slice 6. `mm.py cleanup` still refuses until slice 3.
- Added lines: 1,643 in `scripts/` and 538 in `tests/` (2,181 total, 143
  deleted), under the 2,200 stop threshold. The implementation exceeds the
  design's "about 1,300" estimate mainly because `cache_specs.py` carries the
  Windows-shaped metadata (name, class, precondition, action, threshold,
  rationale) for all 17 single-directory cache kinds, and the disk section
  also enumerates Unity Editors and browser profile leaves.
- On Windows the cli short-circuits every section to a blocked entry naming
  slice 4, so the Unix probes never run against Windows paths; the Windows
  branches arrive in slice 4. This is the only platform the cli still reports
  as unimplemented.
- Parity against `audit.sh` on this host (read-only, separate output dirs):
  for `disk,env,harness,os,processes` every shared kind matched by count
  (`cache_uv`, `cache_pip`, `cache_npm`, `cache_pnpm`, `linux_journal_vacuum`,
  `orphan_processes`, `path_hygiene`, `systemd_failed_units`,
  `harness_retired_model_ids`), and `mm.py` added only the ruling-2 kinds new
  to Unix that are present on this host (`cache_go_mod`, `cache_nuget`,
  `cache_nuget_http`, `cache_pnpm_http`, `cache_puppeteer`). For `repos` on a
  small synthetic root the findings, their paths, the merge evidence
  (`tip_sha`, `audited_head`, `audited_branch`, `merge_ref`, `merge_head`) and
  `raw/repos.json` were identical. Evidence in `1452-parity/comparison.log`.
- Differences from `audit.sh`, all either named by the design or forced by the
  shared resolver and measurer: (1) cache paths come from `locations.py`
  (tool query, then env override, then table) instead of hardcoded paths, so
  `cache_pnpm` resolved to the real `pnpm store path`
  (`.../pnpm/store/v11`) rather than audit.sh's `.../pnpm/store`, and the
  evidence carries a `source:` tag; (2) sizes are `measure.py` apparent byte
  totals (`st_size`) instead of `du -sk` block-rounded usage, so byte counts
  differ for the same tree (already flagged in the slice 1 report); (3) an
  absent cache is skipped with no entry, so the `cache_uv` "under threshold
  (0 bytes)" clean line audit.sh emits for a missing uv cache is not emitted;
  (4) `merge_proof` is added to every finding (design exception 1), which
  `cleanup.sh` tolerates; (5) the orphan `action_on_approval` has no trailing
  space; (6) the ruling-2 kinds use the Windows probe's `>=` threshold and
  Format-Bytes evidence and emit an "under threshold" clean line, while the
  four audit.sh package caches keep its strict `>` and raw-byte evidence;
  (7) the unified Summary (design exception 3) replaces audit.sh's OS-and-count
  Summary, and the Unix `raw/disk.json` keeps audit.sh's `{os, max_depth}`
  shape with no cache census, so the Summary's cache bullet reads
  "not reported" on Unix.
- Test conversion: `test_audit_failures.py` and the Unix legs of
  `test_audit_scripts.py` now invoke `mm.py audit`; the cleanup legs stay on
  `cleanup.sh` until slice 3, and the worktree-guard cases feed `mm.py`'s
  findings.json straight into `cleanup.sh` as a manifest, proving the record
  contract is compatible. `test_audit_failures.py` gained
  `from __future__ import annotations`. No assertion was weakened: the failed
  `du` probe leg became a failed `measure_tree` walk (an unreadable inner
  directory) asserting the same blocked-not-clean behavior; the harness
  read-failure leg moved from a `grep` exit-2 stub to an unreadable config
  file; the macOS process and SMART/clock legs moved from a stubbed `uname` to
  direct section calls with an injected operating system, so macOS is covered
  on Linux. Two audit.sh-internals legs were dropped as obsolete: the
  `.findings.jsonl` publication destination (mm.py has no such temp file; the
  other four destinations still prove publication failure returns nonzero) and
  the external-python3 renderer-failure leg (mm.py renders in process, and the
  publication-failure leg still proves a failure is never masked by a success
  message).
- Two slice-1 scaffold assertions in `test_mm_floor.py` pinned "every requested
  section is blocked" and "no raw payload"; slice 2 replaces that behavior, so
  they were rewritten to assert the new contract (selected sections publish a
  raw payload, unselected ones do not, and a probe that cannot run with an
  empty PATH reports blocked rather than clean). The floor-guard, ast-gate and
  CLI-surface tests are unchanged.
- New per-kind legs in `tests/test_mm_disk_caches.py` (39 cases) assert, for
  every ruling-2 kind, the resolved path against a relocated cache root, the
  threshold (over emits a finding, under emits the clean line), the `source:`
  tag (env, table and query), `XDG_CACHE_HOME` respect, blocked-on-measure-
  failure, blocked-on-unformable-location, the macOS column, the browser leaf
  allowlist and the Unity Editor cap. The file matches `tests/test_mm_*.py`, so
  the GitHub-hosted 3.9 leg now exercises the disk section under 3.9 too.
- The audit is read-only: it deletes, prunes and fetches nothing, sends the
  forge token nowhere (the Unix repos section still records only
  `forge_token_set=yes|no`; the gated lookup is slice 4), and writes only under
  `--output-dir`. Every probe runs through `proc.run_bounded` with a timeout
  and fails closed to a blocked entry.
