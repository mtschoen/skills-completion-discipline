---
name: machine-maintenance
description: "Use when the user asks for a box health check, disk reclaim, cache cleanup, stale worktrees fleet-wide, PATH bloat, startup bloat, harness config audit, 'what is eating my disk', after a disk-full incident, or periodic host maintenance on Windows, Linux, or macOS."
---

# Machine Maintenance

Host-level sibling of `project-maintenance` for Windows, Linux, and macOS. Sweeps disk and caches, local repos and worktrees fleet-wide, background processes and startup items, PATH and persisted environment, agent-harness configuration, and OS health.

## Operating principles

1. **Audit is read-only.** Scripts measure and enumerate; they never delete, kill processes, or alter git, registry, or service state.
2. **Cleanup only from an approved manifest.** Cleanup defaults to dry run, executes only `safe-mechanical` items whose `precondition` passes, and refuses `needs-judgment` or `needs-elevation` items.
3. **Never delete untracked work.** Dirty worktrees and unmerged branches require diff inspection and owner judgment.
4. **Age is a hint, not a gate.** Confirm whether a cache is hard-linked into live venvs or a branch is squash-merged before proposing deletion.

## Modes

- **Interactive** - owner approval loop: batch `safe-mechanical`, walk `needs-judgment` one per turn, then run cleanup.
- **Fleet subagent** - under `fleet-orchestration` (or section lanes): run the read-only audit and return structured findings to the parent without prompting.

## Procedure

1. **Run audit with the OS entry point:**
   - Windows: `pwsh scripts/mm.ps1 audit -OutputDir "$env:TEMP\mm-audit" -SkipElevated`
   - Linux/macOS: `python3 scripts/mm.py audit --output-dir "${TMPDIR:-/tmp}/mm-audit" --skip-elevated`
2. **Read `report.md` and `findings.json`.** Reuses `../project-maintenance/references/finding-schema.md` plus `section`, `os`, `classification`, `reclaim_bytes`, `precondition`, and `action`. Require a successful audit exit and published outputs. Treat "Checked and clean" as positive evidence only for the checks `README.md` lists as corrected; other probes can still report a failed measurement as clean, so read every "Blocked or skipped" entry and those limitations before describing host health.
3. **Present findings for approval:** show all `safe-mechanical` items as one batch for a single yes/no, then present `needs-judgment` items one per turn. Hand per-repo defects to `project-maintenance`.
4. **Run cleanup with the approved manifest:** on Windows use `pwsh scripts/mm.ps1 cleanup -Manifest F -DryRun` then `-Execute`; on Linux/macOS use `python3 scripts/mm.py cleanup --manifest F --dry-run` then `--execute`. Output logs to `<OutputDir>/cleanup-log.jsonl`. Worktree removal requires the audit's `audited_head`, `audited_branch`, `merge_ref`, and `merge_head`; cleanup skips entries missing this identity or whose cleanliness, locks, HEAD, branch, merge target, or ancestry changed; Windows entries with forge-verified `merge_proof: squash_merged` retain the other checks without requiring ancestry. A package cache (`cache_pip`, `cache_npm`, `cache_uv`) is cleared only after the tool's own cache-location query resolves to the approved path, which must be absolute, exist, and be a real directory, never a symlink or, on Windows, a reparse point on the target or an ancestor. A `process_stopped` or `no_uv_lock` precondition matches full process command lines, so runtime-hosted forms (`python -m pip`, `node .../npm-cli.js`, `uvx`) block the item, and a failed process inspection refuses the item instead of treating it as idle. On every OS each item must also carry an absolute `path`: cleanup refuses an empty or relative one rather than resolving it against its own working directory. Re-run the audit after a skip. Inspect the complete log: any failed action returns 1 even when later actions succeed, while refusals retain status 2.
5. **Write the durable summary** to `$HOME/.claude/handoffs/<host>-health-<date>/REPORT.md`, never leaving it only under temp.
6. **Record what changed** and emit the elevation handoff block.

## Quick reference

| Action | Windows | Linux / macOS |
| --- | --- | --- |
| Audit | `pwsh scripts/mm.ps1 audit -OutputDir DIR -Sections disk,repos` | `python3 scripts/mm.py audit --output-dir DIR --sections disk,repos` |
| Cleanup | `pwsh scripts/mm.ps1 cleanup -Manifest F -Execute` | `python3 scripts/mm.py cleanup --manifest F --execute` |

## Elevation handoff

Group `needs-elevation` commands into one copy-pasteable block for the owner's admin/root shell: Machine PATH `Set-ItemProperty -Type ExpandString`, `w32tm /resync`, `dism /Online /Cleanup-Image /AnalyzeComponentStore`, `vssadmin`, `pnputil`, `diskpart` VHDX compaction, `sudo journalctl --rotate && sudo journalctl --vacuum-size=500M`, `sudo paccache -rk1`, `sudo smartctl -H`.

## Common mistakes

- **Unbounded scans** - always bound `-MaxDepth` / `--max-depth`; piping `find /` to `head` never stops on zero matches.
- **Deleting the whole Claude temp directory** (`%TEMP%\claude`, `claude-<uid>`) - live sessions and unpushed scratch checkouts are in it. Delete only the entries the audit lists as stale; see `references/cleanup-catalog.md`, "Claude Code temp directory".
- **Deleting caches hard-linked into live venvs** - never run `uv cache clean` or delete `~/.cache/uv`; use `uv cache prune` only.
- **Killing a cooling or peripheral daemon** - never kill fan, pump, RGB, or display helpers without asking.
- **Editing a config a runtime guard will revert** - wait for active lanes to drain before updating guarded configs.
- **Trusting empty enumeration as absence** - check exit status on `git ls-remote` and elevated queries.
- **Running npm/uv/nuget clears mid-build** - verify no `dotnet`, `MSBuild`, `VBCSCompiler`, `npm`, `pnpm`, or `uv` processes are running.
- **Using `setx` or the .NET API to write PATH** - `setx` merges system into user PATH and truncates at 1024 chars; `[Environment]::SetEnvironmentVariable` flattens `REG_EXPAND_SZ` to `REG_SZ`. Always use `Set-ItemProperty -Type ExpandString`.

## References

- `references/checklist.md`, `references/cleanup-catalog.md`, `references/systemic-checks.md`
