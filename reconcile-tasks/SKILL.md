---
name: reconcile-tasks
description: "Use when asked to audit completed work, check off tasks, or reconcile one project's PLAN.md/TODO.md with recent git history. Matches tasks to commits using the project-tracker CLI or direct file and git-log reads, and presents evidence for approved task updates."
---

# Reconciling Tasks Against Git History

## Applicability

Use when asked to reconcile one project's `PLAN.md`/`TODO.md` against recent git history (e.g., `'what's actually done in project-tracker?'`, `'audit completed work for this project'`, `'any tasks I should check off?'`, `'reconcile the plan with what shipped'`). Single-project only, never fleet-wide. Uses the `project-tracker` CLI when installed, falling back to direct `PLAN.md`/`TODO.md` and `git log` reads. `project-tracker` provides raw JSON with no scoring heuristic; you match tasks to commits using judgment, handling design pivots, partial completion, and multi-commit arcs.

## Steps

### 1. Identify the project

Use the current working directory's project name if inside one; otherwise ask which project. Never reconcile "all projects."

### 2. Read reconciliation data

Run `project-tracker reconciliation <project_name> --json`. Add `--max-cache-age-seconds 0` when auditing just-committed work to force a refresh.

Root fields:

- `project_name`, `project_status` - project identity.
- `cache_age_seconds` - cache age in seconds, or `null` when unknown.
- `cache_refreshed` - `true` if this call refreshed `git-wizard`.
- `truncated` - `true` when any returned collection hit `--limit` and omitted entries.

Task and commit lists exist only per location. Missing root lists are expected and do not imply an empty project. Each `locations` entry contains:

- `path` - absolute project-location path.
- `role` - location role, or `null`.
- `unchecked_tasks` - tasks **unchecked AND not abandoned** at this location (`source_file_absolute`, location-relative `source_file`, `line_number`, `title`, `heading`). The parser excludes `~~...~~` strikethrough titles; if an abandoned task appears, tell the user this is a `project-tracker` bug.
- `recent_commits` - newest-first commits from the `git-wizard` (<https://github.com/mtschoen/git-wizard>) cache.

Audit only a user-specified location when requested; otherwise audit every returned location independently, keeping `path` and `role` attached to its findings. Never silently pick the first location or merge task/commit lists across locations.

Check root `truncated` before matching or counting remaining tasks. `--limit` caps `locations` and nested collections (default 100, maximum 10000; independent of `--max-commits`). If `truncated` is `true`, retry with a larger limit (e.g., `--limit 1000`, up to `--limit 10000`). If still `true` at 10000, read the full task lists directly from all in-scope task files or explicitly report a partial audit before presenting findings or remaining-task counts (omitted locations also prevent an exhaustive project summary).

**Fallback without the CLI:** For each in-scope location, parse its `PLAN.md`/`TODO.md` for unchecked `- [ ]` tasks (skipping `~~...~~` titles), run `git log --oneline -100` in that same location, and apply the same matching workflow below to each location's manual lists separately.

### 3. Handle cache freshness before presenting anything

Read freshness once from the response root and carry its caveat to every audited location:

| Situation | What to do |
|---|---|
| `cache_refreshed: true` | Note "freshly refreshed from git"; high confidence. |
| `cache_age_seconds` < 300 (5 min) | Current; no caveat needed. |
| `cache_age_seconds` between 300 and max_cache_age_seconds, `cache_refreshed: false` | Slightly stale; mention briefly. |
| `cache_age_seconds` > max_cache_age_seconds and `cache_refreshed: false` | **Refresh failed.** Warn prominently: "Warning: I tried to refresh the `git-wizard` cache but it failed, so this audit is running against a cache that's N minutes old. Results may miss recently-completed work." Suggest the user run `project-tracker refresh-git` manually, or offer to retry with `--max-cache-age-seconds 0` after they confirm `git-wizard` is on PATH. |
| `cache_age_seconds: null` | Freshness is unknown, not zero; state this and never call the data current. |
| A location's `recent_commits` is empty | Record no history at this location, continue auditing other locations, and never guess from filesystem state. Claim project-wide absent history only when every in-scope location has a complete, empty history. |

For a project the user just worked in, proactively suggest `--max-cache-age-seconds 0` before presenting findings. For just-committed work, pass it (the default 1-hour threshold misses fresh commits).

### 4. Match tasks to commits using judgment

Match each location's `unchecked_tasks` only against that same location's `recent_commits`:

- Commits reference the feature, function, file, or concept in the task.
- Completion-intent verbs appear (`"add"`, `"implement"`, `"ship"`, `"feat:"`, `"wire up"`).
- Multi-commit arcs that together complete a task count.
- Prefer "no match" when evidence is absent; false positives cost more than false negatives.

### 5. Present findings - ONE ENTRY PER TASK, RAW CONTEXT

Give **each task its own entry**; never group related tasks into one paragraph. Every entry **must** include location `path`, `role` (when non-null), and the verbatim task line from `source_file_absolute` with `line_number` (qualify relative `source_file` with location `path` if displayed; read files via `source_file_absolute`):

```text
**Location:** `/example/active` (implementation)
**Task:** `/example/active/PLAN.md:3`
`- [ ] Add export command`

**Reasoning:** <one-line "why this looks done / doesn't / is ambiguous">

**Evidence from this location:**
- `<hash>` - <commit message>
- `<hash>` - <commit message>

**Recommended operation:** <check | cross out | add note | leave alone>
```

Lead with highest-confidence matches, using prose confidence (`"high confidence"`, `"borderline"`, `"worth a look"`) rather than numeric scores. Omit unmatched tasks, or present them with `"no evidence found"` when you suspect they might have been completed before the history window.

### 6. Explain the four operations available per task

1. **Check** - mark done (`[ ] <-> [x]`) via `task toggle` when commits clearly complete the exact task text.
2. **Cross out (abandoned)** - wrap the title in `~~...~~` while leaving `- [ ]` unchecked when deliberately skipped, pivoted, or obsoleted (preserves historical text; requires a direct file edit).
3. **Add note** - insert an indented italicized explanation below the task for partial or nuanced status (direct file edit). Explain why it was skipped, what replaced it, what's pending, or its actual status as applicable.
4. **Leave alone** - default no-op when evidence is absent or ambiguous.

Ask which operation(s) the user wants per task (accepting task names, line numbers, phrases like `"check 44, cross out 41-43, leave the rest"`, or `"none"`).

### 7. Execute the chosen operations

Execute only approved operations. Keep location `path` bound to task identity. Read and edit `source_file_absolute`, verifying `line_number` and `title`; never resolve relative `source_file` against another location:

- **Check** -> `project-tracker task toggle example /example/active/PLAN.md 3 --expected-title "Add export command" --json` (using `source_file_absolute`; fallback without CLI: use the Edit tool on `source_file_absolute` to change `- [ ]` to `- [x]` after verifying line and title).
- **Cross out** -> use the Edit tool on `source_file_absolute`, wrapping the title in `~~...~~` while keeping `- [ ]`:

  ```text
  - [ ] **Heuristic pass**: for each unchecked task...
  ```

  becomes:

  ```text
  - [ ] ~~**Heuristic pass**: for each unchecked task...~~
  ```

- **Add note** -> use the Edit tool on `source_file_absolute`, inserting a blank line and an indented italicized note immediately below the task:

  ```text
  - [x] **LLM pass (optional)**: ...

    *Note (YYYY-MM-DD): <explanation>*
  ```

- **Leave alone** -> no-op.

### 8. Confirm what changed

After executing, briefly summarize per location and absolute task file (e.g., `"At /example/active, checked /example/active/PLAN.md line 3. This location has 0 unchecked tasks remaining."`). Derive location-specific remaining counts only from complete data; never aggregate an exhaustive project total if any in-scope location or nested collection was omitted.

## What this skill is NOT

- **Not auto-toggle:** Always ask before editing any checkbox or line.
- **Not a rewriter:** Use only the four operations above. Never alter original task text (it is a historical record); for any inaccurate description, use **add note** to explain the difference.
- **Not a ranking algorithm:** Judgment only; no numeric scores or confidence percentages.
- **Not cross-project:** Decline fleet sweeps and suggest running once per project.
- **Not `find-task`:** `find-task` picks tasks to *do*; `reconcile-tasks` audits tasks already *done*.

## Calibration notes

- **Empty states:** An empty `unchecked_tasks` or `recent_commits` applies only to that location; claim project-wide absence only when every in-scope location returned a complete, empty list. Don't invent work or infer every checkbox is complete; abandoned tasks are excluded.
- **Noise:** Omit commits unrelated to any unchecked task.
- **Freshness:** If refresh failed (Step 3), downgrade confidence and tell the user explicitly for each audited location. Never treat `cache_age_seconds: null` as current, and pass `--max-cache-age-seconds 0` for `"did this land?"` checks on just-committed work.
- **Partial completion:** Never mark a parent task `"done"` when only some sub-bullets shipped; surface partial status and recommend **add note**.
- **Design pivots:** Consciously replaced designs are **abandoned** (**cross out** original items + **add note** explaining the pivot on the replacement). When history could mean either a pivot or unfinished work, present both possibilities and let the user decide.
- **Pre-window completion:** If no evidence appears in `git-wizard`'s 100-commit default window but matching functionality might already exist, explicitly flag `"no evidence found"` and suggest checking the code rather than guessing (e.g., `"No evidence in the 100-commit window, but find_stale_projects already exists in core/queries.py - this task might be done from older work. Worth checking the code before deciding."`).
