---
name: project-maintenance
description: "Use when asked for a repo maintenance pass, cleanup, end-of-session tidy-up or health check, or for fleet sweeps after project-tracker find-stale-maintenance. Researches each finding for interactive approval or parent review and logs every action in the maintenance record."
---

# Project Maintenance

## Applicability

Single-repo maintenance pass, cleanup, end-of-session tidy-up, or health check. Triggers: `'clean up this project'`, `'run maintenance'`, `'end of session cleanup'`, or fleet sweeps following `project-tracker find-stale-maintenance --json`. Two modes:

- **Interactive** - user-facing session: walk the checklist, research each finding, and prompt per item before acting.
- **Fleet subagent** - under `fleet-orchestration`: return the researched structured findings to the parent without prompting (the parent runs user approval).

**Relationship to `wrap`:** `wrap` owns interactive, autonomous-fix session-close hygiene across all touched repos (use `/wrap` directly for that); this skill reuses wrap's `references/hygiene-checklist.md` detection-only in step 0.

## Operating principles

1. **Verify before delete.** Never delete untracked files. Delete tracked files only when (a) the working tree is clean and (b) you can state why the file served its purpose. This governs every finding, step 0 hits included (wrap's looser untracked-delete rule never applies here).
2. **Research before asking.** Every surfaced finding must include evidence, recommendation, confidence level, and exact action on approval so the user can answer y/n without opening files.
3. **Log everything.** Every automated action, user-approved action, and rejected proposal must appear in the final action log.
4. **Age is a hint, not a gate.** Semantic checks (fix-implemented, dangling reference, superseded) decide staleness, not age alone.

## Procedure

### 0. Hygiene survey (findings-only)

If `wrap` is installed, run the read-only detection queries from the canonical `references/hygiene-checklist.md` in the installed `wrap` directory against this repo; otherwise check at minimum uncommitted changes, unpushed commits, temp files, project-scoped stale memory, merged local branches, and stale worktrees. Format every hit per `references/finding-schema.md` for step 2. Detection only: never execute fixes here and never invoke `wrap`.

### 1. Bootstrap

Run `project-tracker maintenance checklist <project> --json` first (without the CLI, run `references/checklist.md` via git/shell). Always run the `"Safe git clean + post-clean init"` (`clean_init_*`) row of `references/checklist.md` manually, since the CLI does not emit `clean_init_*` findings yet. Also run `project-tracker find-stale-memory --days 30 --json` scoped to this project (without the CLI, inspect the project's memory directory directly).

### 2. Research each finding

Enrich every checklist item into a full finding (`references/finding-schema.md`) backed by evidence you actually inspected:

- **Temp files (untracked):** Read contents; check if scratch work is active or copied elsewhere. Recommend `delete` only if you can explain why it is spent.
- **Temp files (tracked):** Check `git log -- <path>` for when and why the file last changed; if the work landed elsewhere, recommend `delete` (recoverable from git).
- **Dead code:** Grep references across this repo and the user's other projects; recommend removal only with evidence nothing consumes it.
- **TODO comments:** Verify whether the referenced condition still holds or the fix already landed.
- **Stale memory:** Verify each claim against current code. Recommend deletion (citing fixing commit/line) if resolved, keep if valid, or **update in place** for multi-item notes where only some items are verifiably done (mark closed items done with evidence; leave open items untouched).
- **Branches:** Refresh tracking refs with `git fetch --prune` before ref-based triage. In Phase 1 (default), obtain user approval interactively or parent approval in fleet mode before fetching; defer stale-ref triage unless approved. In Phase 2 the fetch may run automatically (log under `automated`). Stale `refs/remotes/` can make deleted branches look live in `git branch -vv`: even `[origin/X]` or `[origin/X: behind 3]` doesn't justify `git push origin --delete`. On `git ls-remote --heads <remote> <branch>`, never suppress stderr and check exit status rather than stdout non-emptiness (failures print empty stdout). Test ancestry via `git merge-base --is-ancestor <tip> <target>`:
  - If **not** merged: run at least `git diff <target>..<branch> --stat` (generic commit messages can mask unmerged WIP) and surface non-trivial diffs to the user via the approval loop.
  - If **merged**: check each remote via `git ls-remote --heads <remote> <branch>`. Alongside local deletion, propose `git push <remote> --delete <branch>` only where the branch still exists (`git fetch --prune` never deletes remote branches).
- **Empty directory husks:** Untracked empty directories (`find . -type d -empty -not -path "./.git/*"`) are invisible to `git status`. Principle 1 does not block removal (no files), but surface to confirm the directory name isn't reserved before deleting.
- **Multi-remote mirror drift:** When pushing to two remotes (e.g., `origin` on Gitea + `github`), fetch both and compare their default-branch heads, e.g., `git rev-list --left-right --count origin/main...github/main`. If non-zero, list orphan commits each way (`git log --oneline origin/main..github/main` and reverse) and recommend merge-reconcile, not force-push (unless the user deems one side disposable).
- **Agent-instruction file convention** (`agents_convention`; shapes and platform-specific test in `references/cross-project-config.md`): `AGENTS.md` is the single source of truth; `CLAUDE.md` and `GEMINI.md` must be thin `@AGENTS.md` import pointers (auto-expanded, unlike plain markdown links):
  - `agents_source_missing` - `CLAUDE.md`/`GEMINI.md` holds content with no `AGENTS.md`: draft moving content to a new `AGENTS.md` and rewriting the tool file to `@AGENTS.md` (require user approval before writing to disk).
  - `agents_pointer_divergent` - `AGENTS.md` exists but the tool file has its own rules: fold shared rules into `AGENTS.md` and rewrite the tool file to `@AGENTS.md` plus any genuinely platform-specific addendum below it (bare `@AGENTS.md` if none).
  - `agents_pointer_weak_link` - markdown link to `AGENTS.md`. Mechanical fix: replace the link line with `@AGENTS.md`, keeping any addendum below it.
- **Docs content drift** (`docs_content_drift`): Check doc accuracy (distinct from `agents_convention` import shape) using the **docs-update** skill's surface list and procedure (`SKILL.md` is readable even if uninstalled). Cite the stale statement and contradicting line/commit so the user can y/n without opening files.
- **Cross-project config drift** (`onsave_hook`, `ci`, `aislop`): **Low confidence** - for code repos missing a fleet-standard config, confirm languages and need before surfacing (a tiny script repo may not warrant an aislop gate), then draft from `references/cross-project-config.md`:
  - `onsave_hook` - missing `PostToolUse` `Write|Edit` linter hook in project-local settings for the current agent (or present settings for other agents lack it).
  - `ci` - no `.gitea/workflows/` or `.github/workflows/`.
  - `aislop` - no `.aislop/config.yml` quality gate.
- **local settings tracking** (`agents_settings`; shapes in `references/cross-project-config.md`): Check `.agents/`, `.claude/`, and `.gemini/` for shared vs. local settings:
  - `agents_settings_local_tracked` (**high**, mechanical) - `<dir>/settings.local.json` is tracked (per-machine permission overrides). `action_on_approval`: `git rm --cached <path>` then commit, keeping the working file on disk (`.gitignore` alone does not untrack).
  - `missing_agents_settings_ignore` (**low**) - `<dir>/settings.json` (shared) is tracked and `.gitignore` lacks the matching `<dir>/*` + `!<dir>/settings.json` pair. Draft that pair followed by explicit exceptions for intended shared instruction and note paths (e.g., `!.agents/AGENTS.md` and `!.agents/notes/`) so new files remain addable without `git add -f`. Other tracked files are not flagged; keep generated boilerplate ignored, including `.claude/AISLOP.md` and `.claude/CLAUDE.md` when aislop regenerates them.
- **Safe git clean + post-clean init** (`clean_init_*`; ensures `git clean -ffxd` stays safe, shapes in `references/cross-project-config.md`):
  - `clean_init_load_bearing_untracked` (**high**) - tracked file, hook, CI workflow, or script references a path under `.claude/scripts/` (ignored via `.claude/*`). Grep references; move each referenced file to tracked `scripts/` and update every reference (including untracked `.claude/settings.local.json` in place without committing), or delete spent one-off scripts with no remaining references.
  - `clean_init_maintenance_json_ignored` (**high**, mechanical) - `.maintenance.json` is gitignored (unregenerable history). Remove the ignore line, add `!.maintenance.json`, and `git add .maintenance.json`. `maintenance record` adds the ignore rule only if `.gitignore` contains neither it nor its negation.
  - `clean_init_scripts_missing` (**medium**) - repo root lacks `init.ps1`, `init.bat`, or `init.sh`. Confirm which scripts the target platforms need (no `init.ps1` for Linux-only); draft from the reference implementation named in `cross-project-config.md`, adapted to the repo's build/restore commands.
  - `clean_init_aislop_docs_missing` (**medium**, mechanical) - `.aislop/config.yml` exists without `.claude/AISLOP.md`. Run `aislop hook install claude --project` once and confirm tracked `.claude/settings.json` has no content diff. Leave a line-ending-only rewrite or restore per the init-script guard if needed for a clean `git diff`.
  - `clean_init_gitattributes_missing` (**low**) - `.gitattributes` lacks `*.sh text eol=lf` or `*.bat`/`*.cmd text eol=crlf` for tracked script types. Append only rules and comments from `cross-project-config.md` matching script types the repo tracks.

### 3. Interactive approval loop (interactive mode only)

For each finding:

1. Show **what / evidence / recommendation / confidence / action on approval**.
2. Ask `[y]es / [n]o / [s]kip / [e]dit the action`.
3. Execute or record accordingly.
4. Append each outcome to the in-memory action log under `automated`, `user_authorized`, or `rejected`.

In fleet-subagent mode, skip this loop and return findings to the parent.

### 4. Safe auto-fixes (Phase 2 only - see rollout)

In Phase 2, these may run without per-item prompts; log each action under `automated` (in Phase 1, surface them as researched findings for approval instead):

- **Rename `master` to `main`** (clean working tree only): grep the whole repo for hard-coded `master` references (CI, README badges, scripts) first and abort + escalate if any exist; otherwise run `git branch -m master main`, `git push -u origin main` (if remote exists), `gh api -X PATCH repos/:owner/:repo -f default_branch=main` (if GitHub remote), and `git push origin --delete master`.
- **`git fetch --prune`** before branch triage (in Phase 1, defer stale-ref triage unless the user approves interactively or the parent approves in fleet mode).
- **Delete merged local branches** only when tips are confirmed merged into the target (`git branch --merged main`); unmerged branches must undergo Step 2 research (merge-base + diff) as Phase 1 findings.
- **Breadcrumb update** (always runs; step 5).

### 5. Finalize

Build the summary:

```json
{
  "timestamp": "<ISO-8601 UTC>",
  "head": "<git HEAD sha>",
  "automated": [ ... ],
  "user_authorized": [ ... ],
  "rejected": [ ... ]
}
```

Pass `{"name": "<project>", "summary": <summary>}` (plus `location_path` for a non-default location) on stdin to `project-tracker maintenance record --stdin-json --json` to update `.maintenance.json` (appends `tasks.project-maintenance.runs`, sets `last_run`, and populates `kind: time-based` and `interval_days: 30` if absent; without the CLI, edit all four fields manually).

Return the action log plus a short summary of surprises, cross-finding patterns, and suggested follow-ups to the user (interactive) or parent (fleet).

## Rollout phase

Read `~/.agents/project-maintenance/phase` (`1` or `2`); if absent, default to **Phase 1** (treating Phase 2 auto-fixes as researched findings).

## References

- `references/checklist.md` - full checklist and check purposes
- `references/finding-schema.md` - finding dictionary schema
- `references/interactive-loop.md` - prompt wording and decision tree
