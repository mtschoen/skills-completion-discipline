# machine-maintenance

A script-driven skill that runs a whole-host health check and cleanup across Windows, Linux, and macOS: disk and package caches, git repositories and worktrees fleet-wide, background processes and startup entries, persisted PATH and environment variables, coding-agent harness configurations, and OS health. The audit is strictly read-only and emits structured JSON findings plus a markdown report; cleanup executes only owner-approved `safe-mechanical` items after verifying per-item runtime preconditions.

## Usage

Run a read-only audit across all six sections (`disk`, `repos`, `processes`, `env`, `harness`, `os`):

```powershell
# Windows (PowerShell 7)
pwsh machine-maintenance/scripts/mm.ps1 audit -OutputDir "$env:TEMP\mm-audit" -SkipElevated
```

```bash
# Linux and macOS
python3 machine-maintenance/scripts/mm.py audit --output-dir "${TMPDIR:-/tmp}/mm-audit" --skip-elevated
```

Run cleanup from an approved manifest (defaults to dry-run; pass `-Execute` or `--execute` to apply):

```powershell
# Windows dry-run, then execute
pwsh machine-maintenance/scripts/mm.ps1 cleanup -Manifest "$env:TEMP\mm-audit\approved.json" -DryRun
pwsh machine-maintenance/scripts/mm.ps1 cleanup -Manifest "$env:TEMP\mm-audit\approved.json" -Execute
```

```bash
# Linux and macOS dry-run, then execute
python3 machine-maintenance/scripts/mm.py cleanup --manifest "${TMPDIR:-/tmp}/mm-audit/approved.json" --dry-run
python3 machine-maintenance/scripts/mm.py cleanup --manifest "${TMPDIR:-/tmp}/mm-audit/approved.json" --execute
python3 machine-maintenance/scripts/mm.py cleanup --help
```

`mm.py cleanup` validates its whole command line before it reads the manifest or changes anything: a flag whose operand is missing, including an operand that is itself a flag, an unknown argument, an absent `--manifest`, and a manifest that is not an existing file each exit non-zero with an error naming the flag or the path. `--help` prints the usage summary and exits 0.

Before removing a merged worktree, cleanup requires the audit's recorded HEAD, branch, merge reference, and merge target. It re-checks cleanliness, administrative lock files, identity, and merge ancestry, except when Windows recorded forge-verified `merge_proof: squash_merged`, and skip the worktree with a logged reason if evidence is missing, changed, or unreadable. Re-run the audit to refresh skipped entries.

Before clearing an approved package cache (`cache_pip`, `cache_npm`, `cache_uv`), cleanup runs the tool's own cache-location query and refuses unless it resolves to the approved path, which must be absolute, exist, and be a real directory. Windows also refuses a reparse point on the target or any ancestor. A refusal or a failed query is logged with its reason and the rest of the manifest still runs.

Cleanup on every OS refuses any approved item whose manifest `path` is empty or not absolute, because a relative path resolves against the runner's working directory instead of the target the owner approved. The refusal is logged with its reason, keeps exit status 2, and the rest of the manifest still runs.

Before executing an item guarded by a `process_stopped` or `no_uv_lock` precondition, cleanup matches full process command lines instead of process names alone, so runtime-hosted forms such as `python -m pip`, `python -m pytest`, `node .../npm-cli.js`, `npx`, `pnpx`, and `uvx` block the item just like the named tool. Patterns are anchored so an unrelated process that merely mentions a tool name in an argument does not block. Unix uses `pgrep -f`; Windows reads `Win32_Process` CIM command lines. If process inspection fails, or on Windows a runtime host's command line cannot be read, the item is refused with a logged reason and the rest of the manifest still runs.

The `disk` section also audits Claude Code's temp directory (session scratchpads and background-task output). It offers only entries with no file changed in 7 days that no live session or unsaved git work holds, and cleanup never deletes them; the rules are in [`references/cleanup-catalog.md`](references/cleanup-catalog.md#claude-code-temp-directory).

The authoritative workflow and operating principles are in [`SKILL.md`](SKILL.md), with detailed per-OS commands and traps in [`references/checklist.md`](references/checklist.md), [`references/cleanup-catalog.md`](references/cleanup-catalog.md), and [`references/systemic-checks.md`](references/systemic-checks.md).

## Current limitations (draft)

For the reporting paths this repair corrected (the Windows npm, DISM, clock-sync, PnP, and `Win32_Process` CIM orphan/MCP process checks, `.ps1`/`.cmd` shim launching, and the Unix failed-unit, journal-usage, git `safe.directory`, PATH-hygiene checks, and the Windows harness `settings.json` hook, `~/.claude.json` MCP command and stale-project, plugin-cache registry, and retired-model probes, and the Windows scheduled-task enumeration, whose failure reports blocked evidence and exports `broken_tasks` as `null`; individual task actions are not all evaluated), "Checked and clean" requires recognized successful evidence, and failed, timed-out, malformed, or unavailable results are listed under "Blocked or skipped" instead. For the Windows `Win32_Process` CIM scan, `raw/processes.json` exports `orphans` and `mcp_instances` as `null` when the query fails versus empty collections (`[]` and `{}`) on an empty successful scan. For the Windows plugin-cache check, `raw/harness.json` exports `stale_plugin_cache` as `null` when `installed_plugins.json` cannot be read, parsed, or matched, or when the cache cannot be enumerated, and the check reports blocked instead of emitting a finding. Audit output publication failures return nonzero without printing `Audit complete`. Cleanup processes the full approved manifest and returns 1 if any action failed, while refusals retain status 2; inspect `cleanup-log.jsonl` for every outcome.

The guarantee is per-check, not host-wide: a check outside the corrected list above may still report clean after a failed probe. Read each "Checked and clean" entry against that list rather than as proof of host health.

The following evaluators remain unimplemented and are reported as blocked or skipped rather than clean:

- Unix hook validation, MCP command resolution, and stale-project evaluation.
- macOS launch-agent and listener health evaluation.
- Linux and macOS SMART and clock-health evaluation. The Linux reboot-required flag remains an independent check.

The checklist describes maintenance guidance, not full cross-platform evaluator coverage.
