# machine-maintenance

A script-driven skill that runs a whole-host health check and cleanup across Windows, Linux, and macOS: disk and package caches, git repositories and worktrees fleet-wide, background processes and startup entries, persisted PATH and environment variables, coding-agent harness configurations, and OS health. The audit scripts are strictly read-only and emit structured JSON findings plus a markdown report; the cleanup scripts execute only owner-approved `safe-mechanical` items after verifying per-item runtime preconditions.

## Usage

Requirements: PowerShell 7+ on Windows; Bash and Python 3.9+ on Linux/macOS.

Run a read-only audit across all six sections (`disk`, `repos`, `processes`, `env`, `harness`, `os`):

```powershell
# Windows (PowerShell 7)
pwsh machine-maintenance/scripts/audit.ps1 -OutputDir "$env:TEMP\mm-audit" -SkipElevated
```

```bash
# Linux and macOS
bash machine-maintenance/scripts/audit.sh --output-dir "${TMPDIR:-/tmp}/mm-audit" --skip-elevated
```

Run cleanup from an approved manifest (defaults to dry-run; pass `-Execute` or `--execute` to apply):

```powershell
# Windows dry-run, then execute
pwsh machine-maintenance/scripts/cleanup.ps1 -Manifest "$env:TEMP\mm-audit\approved.json" -DryRun
pwsh machine-maintenance/scripts/cleanup.ps1 -Manifest "$env:TEMP\mm-audit\approved.json" -Execute
```

```bash
# Linux and macOS dry-run, then execute
bash machine-maintenance/scripts/cleanup.sh --manifest "${TMPDIR:-/tmp}/mm-audit/approved.json" --dry-run
bash machine-maintenance/scripts/cleanup.sh --manifest "${TMPDIR:-/tmp}/mm-audit/approved.json" --execute
```

The authoritative workflow and operating principles are in [`SKILL.md`](SKILL.md), with detailed per-OS commands and traps in [`references/checklist.md`](references/checklist.md), [`references/cleanup-catalog.md`](references/cleanup-catalog.md), and [`references/systemic-checks.md`](references/systemic-checks.md).

Copy complete findings into the approved manifest, preserving their exact `path` and worktree evidence fields. Cleanup pins package commands to the approved directory, validates their resolved target, and rechecks worktree commits, branches, merge references, locks, and untracked/submodule changes. Failed inspections or actions produce a nonzero exit while other manifest items continue. Cache sizes are candidate-byte upper bounds, not guaranteed reclaimed space.

Windows squash-merge inspection requires both `-ForgeToken` and an explicit `-TrustedForgeOrigin https://forge.example`. Credentials are sent only to a matching HTTPS remote origin, without redirects. Squash-only evidence requires judgment; mechanical worktree removal requires local ancestry evidence. Unix worktree verification uses local `origin/main`.

## Verification

Run `pytest machine-maintenance/tests -q`, `ruff check machine-maintenance`, and `shellcheck machine-maintenance/scripts/*.sh`. The Windows fixture cases require Windows and PowerShell 7; Unix tests exercise both Linux and macOS command responses in disposable fixtures. Native macOS execution remains a separate platform check.
