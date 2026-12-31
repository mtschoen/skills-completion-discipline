---
name: wrap
description: "Use when asked to /wrap, close or finish a session, wrap and continue in a fresh session, update memory, save learnings or commit everything before exit, or at a natural stop after the soft 250K wrap nudge. Externalizes session knowledge into artifacts and cleans every touched repo for handoff."
---

# wrap

Closes a coding agent session with two equally mandatory jobs: **externalize ephemeral working memory** (what this conversation knows that no file or commit captures yet) into durable artifacts, and **bring every touched repo into a clean state** so the next session doesn't wade through obsolete context.

## When to use

- The user types `/wrap` or says "wrap up", "close out this session", "finish the session", "let's finish for the day". `/wrap --fast` runs the same procedure non-interactively (see "Fast mode").
- The user asks you to update memory, save learnings, or commit everything before exit.
- In Claude Code, the chain triggers: the owner asks to continue in a fresh session, or the 250K or 300K context nudge fires. See "Chain mode" for when each applies.
- In Claude Code, the `wrap` mod's idle check runs `/wrap --fast` on the owner's behalf when the session has sat idle near the prompt-cache cliff. That is the owner's standing ask; treat it exactly like a typed `/wrap --fast`.

## Long waits

Defer the idle wrap only for a wait that ends, with work able to continue, before the idle check's last attempt: three attempts at the defaults, about two and a half hours idle (three times `idleMinutes`, 50). Never answer the idle check with "still waiting" for a longer wait: declining every attempt idles the session past the prompt-cache lifetime, and the next turn pays to rebuild the cache. When the only work left is gated on something that far away (a nightly run, a scheduled job, a timed window), do one of these at the first idle check, or sooner once the gate is known; never start a multi-hour background wait:

- **Wrap with a handoff** whose first next step names the gate and the earliest resume time; the closing summary gives that time as a local date and time.
- **Schedule the successor** to start by itself at that time, where the harness offers a cron or scheduled task; record how in the handoff and say so in the summary.

## When NOT to use

- The user is exiting quickly to restart the session, reboot, or context-switch.
- No explicit wrap intent, chain-mode stopping-point trigger, or idle-check run applies. The exit reminder only nudges the user.
- Mid-task after the soft 250K nudge alone: finish the current ask or plan task first (the 300K nudge overrides this; see "Chain mode").

## Operating principles

1. **Memory offload first, hygiene second.** Externalizing what is about to be destroyed is the headline job; repo cleanup is equally mandatory but secondary. If memory offload fails for a repo, do no destructive cleanup there (Phase 3, "Critical").

2. **Portable.** Any repo, any platform, with or without the `project-tracker` CLI or superpowers. Use the CLI for fleet-wide state when installed, direct repo tools for local checks.

3. **Always fan out.** One `/wrap` covers every repo the session touched, not just the current working directory (Phase 1).

4. **Looser delete semantics than `project-maintenance`.** Wrap may delete untracked files, each **with explicit per-item approval** (Phase 3); project-maintenance forbids it entirely.

5. **Extract loose threads before deleting anything.** Scan any plan, scratch file, or stale memory being removed for "we should fix X later" / "Y might come up again" thoughts, and save them to durable destinations *before* removing the source. See `references/plan-classification.md`.

6. **Current-state driven.** Each invocation acts on what is true right now, so running `/wrap` twice in a row is safe: the second run finds nothing left. In chain mode, the newest handoff plus the forge carry the chain ledger (each link deletes its predecessor's handoff, deferred under `--fast`); check the recorded successor before launching another.

7. **Verify before delete.** Every finding surfaces with evidence, a recommendation, a confidence level, and the exact action on approval. The user approves a batch of findings at once, not item-by-item, unless a rule below says otherwise.

8. **Compress the decision into the question tool first.** In interactive sessions, use `AskUserQuestion` or its equivalent when available and permitted: one question per call, one gate per turn. Put the summary in the question and 2 to 4 choices in the options, the stated default first and marked "(Recommended)", each string one short sentence. Use item descriptions and multi-select for subsets; group only if the owner can still identify every item and what selecting it does. Never rely on mid-turn prose before a tool call: some harnesses collapse it to one line.

   **Prose fallback.** If the full decision will not fit, or the tool is unavailable or disallowed (including headless runs and evals), give the full context in a message that ends the turn on one plain question, with the same choices and defaults.

   If a widget opens the gate and returns no decision, never retry the widget; re-ask once in prose only for a destructive gate. If a prose opener gets no decision, re-ask the short choice once in the widget if available and permitted, otherwise in prose. When no re-ask applies or the re-ask yields no decision, take the stated non-destructive default and announce it in one line.

   **Letters name actions; numbers index items** (prose rendering).

   - A fixed vocabulary of actions takes **mnemonic letters**, learned once: **p** push, **c** commit only, **l** leave as-is.
   - A list of candidates (memory items, plan files, junk directories) takes **numbers**, which subset naturally: *"2 and 5"*, *"1-4"*, *"all"*, *"none"*.
   - Put the token **outside** the word: `**p** - push and commit`, not `(p)ush`.

   **Every question states its default, and the default never destroys.** In prose, name it in the question: *"Leave these files as-is (the default), commit locally, or push?"* In the structured tool, it is the first, "(Recommended)" option. Either way it is the most reversible option; for the user's own work, the one that changes nothing.

   **The default is not always the recommendation.** The default is what happens with no decision; "(Recommended)" is your judgment from the evidence. They are usually the same option. They split when you have verified that a destructive action is safe, for example a backup whose content is confirmed on the default branch, or a merged branch. In that case, put "(Recommended)" on the destructive option, first in the list, and say what you verified in its description. Name the non-destructive default in the question text: *"... If you don't choose, I keep everything."* The safety rules don't change: a dismissal or unmappable answer still takes the stated default, and deletion still needs the per-item selection Phase 3 requires. Never label a keep option "(Recommended)" when your own evidence says the item is redundant.

   **Accept any answer form.** The token, the whole word, a number if the user counted, or a paraphrase - map generously. A dismissal, tool error or genuinely unmappable answer is no decision. An explicit refusal of approval follows the cancellation rule.

9. **No items, no ceremony.** A phase asks only when its research surfaced actual candidates; otherwise it continues silently. If *all* phases find nothing, go straight to Phase 4's empty summary. **Do not invent items** (scenario 1 in `docs/pressure-scenarios.md`): an empty sweep is a pass. A question the invocation already answered is ceremony too, but the one line stating which branch you took and which items it affects is not (Phase 0): skipping a question is economy; skipping the statement is hiding a decision.

10. **Orchestrator retains override authority.** Phase 3's per-repo subagents keep verbose tool output out of main context; they are an optimization, not a delegation contract, never a correctness requirement. The orchestrator may read repos directly, bypass a subagent's draft, or pull work back whenever output looks thin, suspicious or incomplete. Deciding what to save, reviewing drafts, assembling the approval batch and writing the summary stay with the orchestrator.

## Fast mode (`--fast`)

`/wrap --fast` runs the **same five phases in the same sequence**, non-interactively, for a session you won't revisit. Only how gates resolve changes.

**Two hard invariants:**

- **No questions.** Every approval gate in Phases 0-3 takes its fast-mode default from `references/fast-mode.md`; read it before running a `--fast` wrap. Fast mode never blocks on the user.
- **Safe actions only.** Fast mode **writes** (memory files, AGENTS.md edits, wrap's own hygiene commit) but never **destroys or moves** data: no file deletes, no archiving or moving plan files, no stashing, and no committing or pushing the user's pre-existing work. Every destructive or user-facing action is recorded in the Phase 4 summary as *deferred*, not performed.

**Over-share, don't curate, don't deliberate.** When unsure whether a memory item is worth keeping, keep it. With nothing destructive to gate, the per-finding review (principle 10) collapses: extract loose threads, write them, move on, taking subagent findings at face value for memory writes.

A `--fast` run that finishes normally emits the **completed** closing sentinel (the **chained** one when it launched a chain successor); one the user interrupts emits the interrupted sentinel.

## Chain mode

In Claude Code, "wrap and keep going in a fresh session", "wrap and continue", "chain", or "hand off and keep going" selects **w** (wrap with handoff) plus chain mode. The soft 250K wrap nudge selects the same mode at the next natural stopping point, after the current ask or plan task finishes. The 300K nudge selects it at once: start no new work, and hand the unfinished ask and any running lanes over instead of waiting for them.

Run the normal phases and write the handoff using `references/chain.md` in full. Choose the status against the chain's `goal` ("Chain scope"): a met goal ends `done` even with unrelated work left; remaining work for a different goal re-scopes to a new chain name at link 1. A `blocked` or `done` chain stops without a successor. For `continue`, choose the successor harness and model, then follow the gates in "Automatic launch". Only Claude Code successors use the window or tmux launcher, `claude agents --json` confirmation and Claude fallback (`claude -n <chain>-<n+1> --model <model> --permission-mode <successor mode> <quoted resume prompt>`). Other targets follow "Printed command": leave the handoff pending and report the harness's command or the lack of a documented adapter. At its link budget a chain pauses with an estimate of links still needed; the owner authorizes more or continues manually. On repeated wraps, check liveness before launching again.

Every chain handoff records `attendance`. If the owner said in this link they are leaving or not to wait (or the predecessor was unattended and the owner has not spoken since), it says `unattended`: the successor asks no questions, takes conventional defaults on reversible choices, and parks irreversible steps. Attendance never decides how the successor is started. `references/chain.md` "Attendance" has the rules.

Outside chain mode as well (for example when asked to start the next session after a regular wrap or handoff), start any Claude Code successor session only via the printed owner command or `scripts/launch-chain-successor.ps1` / `scripts/launch-chain-successor.sh` - never a bare `claude` command from a tool shell (such as `Start-Process wt.exe ... claude`): a tool shell inherits `NO_COLOR=1`, `CLAUDECODE=1`, `CLAUDE_PID`, and `CLAUDE_CODE_*`, causing missing colors and missing `.jsonl` transcripts.

## Procedure

Wrap runs five phases in strict sequence (0 -> 1 -> 2 -> 3 -> 4), each fault-tolerant: a failure in phase N does not undo earlier phases and (for most failures) does not abort later ones. Phase 4 (the summary) always runs, even after cancellation or failure, and records what completed and what didn't.

The orchestrator runs every phase directly except 3b and 3c, which fan out to per-repo subagents.

### Phase 0 - Outstanding-asks check

Before scoping anything, scan the conversation (not the filesystem) for the user's unresolved asks: features partway through, tasks 1-of-3 done, follow-ups pushed off "until later." The output is a fork.

1. **Recall the user's asks:** what was asked, done, not done, deferred. Read background-task output (e.g. `TaskOutput`) for subagent results that flagged unfinished items.
2. **Filter to the meaningful ones.** Trivial side-asks the user dropped don't count. The bar is *"would the user be surprised this got dropped?"*
3. **If nothing meaningful is unfinished:** continue silently to Phase 1.
4. **If unfinished items exist and the invocation did not pick a branch:** name them in the question or option descriptions and ask which action to take. If they will not fit, list them in the turn-ending prose question instead (principle 8).
   - **f** - **finish first.** Exit wrap immediately, changing nothing; the user can re-invoke `/wrap` when done.
   - **w** - **wrap with handoff** (the default). Continue; the unfinished asks seed Phase 3a memory offload as a handoff plan file or memory entry.
   - **d** - **wrap, drop the rest.** Continue; list the dropped items in the Phase 4 summary.

**Do not ask a fork the invocation already answered - but say which branch you took.** Only wording about the wrap picks a branch: *"/wrap with a handoff"*, *"wrap it up and drop the rest"*, *"I'll finish this bit first, wrap the rest"*. Wording about the work (*"let's stop there"*, *"that's enough for today"*, *"we can finish this later"*) leaves the fork open, so ask it; its default is **w**, the only branch that loses nothing. A chain-mode trigger ("Chain mode") selects **w plus chain mode**; write the chain handoff even when no asks remain, with status `done`.

**Announce the branch before Phase 1 starts, and always before wrap's first action** - before any write, commit, archive, delete or push: one line naming the branch, the wording that chose it, and the items handed off or dropped (plus any chain end or re-scope). Collapsing Phases 0-3 into one message is fine as long as the user can still object. **Reporting it only in the Phase 4 summary is the failure mode** that actually happens: the summary line reads as diligent, so it is easy to mistake for compliance.

### Phase 1 - Detect scope

Determine which repos the session touched. The repo containing the cwd when `/wrap` was invoked is **implicitly in scope**, even if the session never edited it. In order of precedence, find the others:

1. **Recall** (primary source). List every path you edited, created, or ran git commands against.
2. **Dirty-scan cross-check.** For each recalled path plus the cwd (and their parent repos), check whether the working tree is dirty or has unpushed commits. When the CLI is installed, run `project-tracker find-dirty --json` and `project-tracker find-unpushed --json` and scope the results to these repos; otherwise run `git status` and `git log @{u}..HEAD` directly.
3. **Confirm with the user.** Name all detected repos in the question and offer *Wrap these (Recommended)* or *Wrap none*. Accept additions and removals together by name in a free-form answer. If the names will not fit, end the turn with the full list and ask: *"I'll wrap these repos by default: [list]. Name any to add or remove, or say none to wrap no repos."*

Repos the session only *read*, other than the cwd, are not in scope. The per-repo steps use only the confirmed list of repo roots.

### Phase 2 - Session-wide sweep

Once per wrap, before per-repo work, in the orchestrator's main context (it is conversation-bound).

**2a. Memory offload.**

1. Review your conversation context (plus the on-disk session transcript if earlier content was compacted away), including output from background shells and subagents (`TaskOutput` or equivalent), even tasks whose results you never harvested: loose threads there count.
2. Walk the **cross-project categories** section of `references/categories.md` in order, every category even if you think it is empty (quiet sessions must not skip memory offload), and draft candidate items. If the user keeps a work log (a skill or instruction file says where session milestones go), also draft one item per session milestone not yet in it: a PR opened, merged or reviewed, a bug root-caused, a decision made, someone unblocked, a meeting with an outcome, an ops or security issue handled. When unsure, include it: a missing entry leaves a hole in reports built from the log. Their destination is that log, written the way its skill or instructions say; nothing is written to it before step 5. With no work log configured, skip this part silently.
3. Each draft states what to save, where, and why.
   **Settle checks before filing them.** A draft follow-up phrased as "confirm X", "check Y" or "make sure Z" (a todo, a handoff step, a reminder) is often answerable now; filing it hands the user a check you could have done. Try first: read the doc's share state, the PR's merge state, the thread's replies, `git merge-base --is-ancestor`, the sync log. If it's already true, drop the item and record the evidence in the summary. File it only when it can't be checked yet (a future run or event, an answer only someone else can give), and put the exact check (command, URL, field to read) in the item so whoever picks it up can settle it in one step.
4. Number the drafts and ask once for exceptions: *Save all (Recommended)*, or one drop option per item when they fit, each description showing its number, what, where, and why. Group drop options only if those details stay visible for every member. Accept `all`, `none`, or free-form edits by number, such as *"drop 3 and 5"*. If any draft or its rationale would be hidden, use principle 8's prose fallback: show the full numbered list and end with *"I'll save all of these by default; say none to save nothing, or name the numbers to drop or change."*
5. Execute the approved writes (memory files, `MEMORY.md` index entries, etc.).

**2b. Background process sweep.**

Explicitly terminate everything this session started in the background; the harness *may* reap it on exit, but that is undocumented. Exception: a chain successor the wrap started in a window or tmux session, recorded in a handoff header (`references/chain.md`), is the intended continuation; exclude it from the roster and every stop below.

**Enumerate, then verify - for every category, not just teammates:**

- **Build the roster from the harness, not from recall.** Ask the platform what exists (a task-listing command such as `/tasks`, the task-output directory, a process scan) and reconcile it with what you remember spawning. Recall alone misses tasks: you remember the ones whose results you used.
- **Confirm each one is actually stopped.** Having read *a* task's output is not evidence that *every* task ended, and an output file existing is not evidence its task exited - a task that never terminates leaves an empty one. Check the roster off item by item.

When the roster is not empty, or teammate work is known or indicated even if the scan is empty, read `references/background-sweep.md` before finalizing the roster and asking for approval. It holds the per-category protocol, including teammate discovery and report harvesting. The categories:

1. **Background shells** - read output, then stop. A poll loop waiting on a process a scheduler respawns never exits; stop it.
2. **Task/Agent subagents** - harvest output, then stop, including recently completed ones. A hand-back report is a message, not an exit; a completion notice saying `stopped with background work of its own still running` names a mandatory stop target.
3. **Named teammate agents** - they linger idle until shut down. A shutdown request is not a stop: verify N/N against the roster and force-stop stragglers by name.
4. **`Monitor` watchers** - cancel each.
5. **GUI applications running as session children** - "keep it open" is not a valid outcome; relaunch detached first if the user wants the app to survive.

Ask once through principle 8's channel: the one-sentence question gives two counts, the live tasks that will be stopped and the completed tasks whose output is only harvested and whose exit is verified; the default option is *Sweep all listed tasks (Recommended)*, whose description carries the annotated roster when it fits, and the other option is *Cancel the wrap*, which follows the user-cancel rule below. There is no keep-some choice, because the final stop-by-id gate covers every id. Annotate each task with its id, what it is, how long it has been running or how recently it completed, and its last output line or final summary; when that roster does not fit in one-sentence strings, give it in full in principle 8's turn-ending prose fallback. Stopping the session's own background tasks is wrap's own cleanup, not the user's work: the session is ending, so the sweep is the intended outcome and stays the default. If inspecting any surfaces a new loose thread, loop back and amend the 2a offload batch before terminating. Stop tasks with the platform's task-stop tool (e.g. `TaskStop`, which takes background shells, subagents and teammate names alike as `task_id`); named teammates get the polite `shutdown_request` first, per `references/background-sweep.md`. If nothing is running or unharvested, skip the question silently - per principle 9, no ceremony; the stop-by-id gate below still runs.

**Stop-by-id gate (REQUIRED before the closing sentinel).** Approval covers the batch; the stop is per id. The gate runs against the **FINAL session-wide roster after Phase 3**, so it also covers the Phase 3 wrap subagents that the initial 2b sweep leaves to finish: stop them by id too, or show they exited. It runs once, last, immediately before the closing sentinel, on every wrap, including one whose initial roster was empty and whose sweep question was skipped: tasks appear later (a subagent started in Phase 3 can leave a surviving child), so build the final roster from the harness at that point, not from the earlier one. After harvesting outputs, require per-id termination evidence for every id this session spawned (each subagent, background shell and monitor), including those whose notifications already read completed. Stop each id with the harness's task-stop primitive (e.g. `TaskStop` on Claude Code); proof is a stop confirmation or a task-not-found error. Without those primitives, verify termination with the available tools and record what was checked. A completion notification, an output file and a hand-back report are not proof. Then query the agent listing (where available, e.g. `ListAgents` on Claude Code) and confirm every row reads killed or completed, and run one process scan over the session's worktrees and scratchpad for anything a lane left behind. The Phase 4 summary carries the line `Sweep: <stopped>/<spawned> ids stopped, <already gone> already gone, roster empty`; the completed sentinel is not written while that line is missing or its roster is not empty. Only the 2c scratchpad steps come between this gate and the summary.

| Excuse | Reality |
|--------|---------|
| "It reported back, so it's done" | The report is a message. The agent and its children stay alive until a stop tool on its id says otherwise. |
| "Every notification said completed" | Completed means the harness delivered a result, not that nothing it spawned is still running. Stop the id anyway; task-not-found costs one call and is the proof. |
| "The harness reaps them at exit" | Undocumented, and survivors hold the session open past the cache TTL in the meantime. Explicit stops are the only observable end. |
| "I already checked the roster earlier" | Lanes spawn children after they report. The gate runs once, last, immediately before the sentinel. |

**2c. Session scratchpad (REQUIRED).**

The scratchpad is the session-specific temporary directory whose path the system prompt states ("Scratchpad directory"; under `%TEMP%\claude\` on Windows, the POSIX temporary directory elsewhere). Nothing else removes it when the session ends. No stated path: do nothing and write `Scratchpad: none stated` in the summary.

Run these steps after the Phase 3 work and the stop-by-id gate, once every handoff, memory note and forge body is written, and before any chain successor starts. There is no approval question: this is the session's own temporary output, not the user's files.

1. **Size it:** file count and total bytes.
2. **Rescue what is cited.** For every scratchpad path cited by the handoff, resume prompt, a memory note, an issue or PR body, or any other artifact written this session, copy the file somewhere durable, verify the copy, and change the citation to the durable path. Extract loose threads from the rest (principle 5).
3. **Protect unsaved git work.** For each checkout or worktree inside, run `git status --porcelain --untracked-files=all`, `git log --oneline HEAD --not --remotes` and, for a standalone clone, `git log --oneline --branches --not --remotes` and `git stash list`. Any output means keep that directory and report it as a finding. A clean, pushed worktree goes through `git worktree remove`.
4. **Delete everything else inside the scratchpad**, removing links and junctions without following them. Touch nothing outside it (no sibling sessions, no parent temporary directory), and leave the output of a still-running task. Skip this step under `--fast` (report deferred cleanup), in an interrupted wrap, or if memory offload failed.
5. **Report** the Phase 4 scratchpad line with the freed size.

### Phase 3 - Per-repo work

**Per-repo independence rule:** if any sub-phase fails partway through a repo, record the failure in the running Phase 4 summary, skip remaining sub-phases for *that* repo (especially never push if commit failed), and continue to the next repo. Do not abort the whole wrap.

**Inline path.** Do 3b/3c inline when a repo's work is trivially small (one or two files, no plans, no scratch: dispatch's first-turn cost can exceed the savings), or when the harness forbids dispatch (a standing instruction, a permission layer denying the Agent tool, no subagent primitive). Don't ask permission to fan out or narrate the constraint. Inline, the orchestrator MUST still `Read references/plan-classification.md` before 3b and `Read references/hygiene-checklist.md` before 3c; skipping them recreates the conservative-keep drift their "Common mistakes" sections prevent.

**A clean `git status` does not mean 3c is empty.** If this session ran a build, opened an IDE or the Unity Editor, or installed dependencies, 3c must actively scan for the gitignored artifacts it generated or refreshed (`node_modules/`, Unity `Library/`, `bin/`+`obj/`, `target/`, `build/`, `dist/`, `__pycache__/`) and surface them as one *keep-or-clear* opt-in finding, default **keep**, surfaced and not silently skipped ("Junk files" in `references/hygiene-checklist.md` has the exclusions).

**3a. Per-repo memory offload (orchestrator, all repos sequentially).**

For each repo in the Phase 1 list, walk the **per-project categories** section of `references/categories.md` and draft candidate items in main context (project learnings, decisions, AGENTS.md updates, gotchas): recall-driven drafting with no verbose tool output gains nothing from subagents.

Hold the drafts unexecuted and unshown: they join the 3b/3c findings in the approval question and go into each subagent's brief so it doesn't duplicate them.

**3b + 3c. Plans sweep + hygiene pass (per-repo subagents).**

After 3a covers all touched repos, dispatch per-repo subagents (mid tier, mapped to a model by the host's model-routing rules) for 3b and 3c in their own contexts; they read `references/plan-classification.md` and `references/hygiene-checklist.md`, the orchestrator does not. The hygiene pass includes a docs-drift check: for repos with code changes this session, it flags stale statements in the relevant docs (`references/hygiene-checklist.md` and the docs-update skill).

Before dispatching, read `references/subagent-dispatch.md`: the 4-subagent bucketing cap, the five things every brief carries (why the repo is in scope, pre-flagged hotspots, the 3a drafts, what to do, the return schema), and how to review what comes back. Review each return against your knowledge of the session: add what it missed, drop noise, override classifications that don't match how the session went. If findings feel thin, generic, or wrong, bypass them (principle 10) and do 3b/3c inline for that repo: a first-class option, not an emergency escape.

Then ask one approval question per repo (or combine small repos), identifying each finding by repo and file path or memory draft, with its evidence and exact action (principle 7). When all findings are safe wrap work, offer batch approval as the default; findings the checklists mark as opt-in (such as docs-drift edits) sit in the same question but are excluded from that default and stay unchanged without an affirmative choice. If any action is destructive, *Skip / keep* is the default; offer safe work as a batch and destructive items as separate opt-ins. Mark *Skip / keep* "(Recommended)" unless you have verified the destructive items are safe; then apply principle 8's default-versus-recommendation rule instead. Delete an untracked file only if the owner explicitly selects that file by name or displayed item number; a bulk approval never authorizes deletion. If the evidence, targets or choices will not fit, present the full numbered batch in principle 8's prose fallback. Log each approved deletion in the summary with its full path, and each rejection with its reason.

**Execution.** Execute inline (small or single-repo cases) or fan out to mid-tier executor subagents (large or multi-repo cases) that receive the approved findings with their `action_on_approval` strings and report what they actually did. Commit #1 (3d) lands in the repo where the writes landed, whoever executed them.

Critical: destructive actions in 3c gate on 3a + 3b having completed successfully for this repo. If memory offload or plans sweep failed or was cancelled, skip 3c's destructive items too (still show the read-only summary in the final report). Deletes and archives, 3b's plan archiving included, run only after memory offload succeeds for that repo.

#### 3d. Commit and push decision (orchestrator)

At most **two separate commits** per repo, in this order: wrap's own edits auto-commit, then the user-work prompt runs. Never combine them; they must be distinguishable in git history.

**Wrap's own edits (commit #1, automatic).** Everything wrap wrote during 2, 3a, 3b, 3c (memory updates, AGENTS.md edits, archived plans, deleted scratch) auto-commits in one commit per repo with this message format; the `Wrap-Session-Id:` trailer lets future tooling tell wrap commits from user work:

```text
chore: wrap session hygiene

- <one bullet per category of change, e.g. "Archived 2 completed plans">
- <e.g. "Updated AGENTS.md with 3 new project facts">

Wrap-Session-Id: <current session id if known, else a timestamp>
```

On a merge conflict in this commit, stash wrap's edits, leave user work alone, and record the conflict in the summary.

**User work (commit #2, prompted).** Then check `git status --short --untracked-files=all` and, when there is an upstream, `git log --oneline @{u}..HEAD`. In the question or descriptions name the repo, each remaining user file path, and the outgoing commit count with a short id or identifying subject for each commit. If that will not fit, give the full file list and outgoing log summary in the turn-ending prose question. Ask per repo:

```text
**l** - leave as-is: change nothing (the default)
**c** - commit only: commit locally, leave unpushed
**p** - push: commit the changes, then push
```

Describe what each option does to those files and commits, including when there are commits to push but nothing to commit.

Rules for this prompt:

- **Exactly these three options**, through principle 8's channel: structured-tool options with leave-as-is first and "(Recommended)", or lettered prose choices with the token outside the word. Do not drop one as inapplicable, and do not add more. Stashing or branching off uncommitted work is a *working* decision, not a *closing* one: a user who wants either can say so in a free-form answer, and the agent honors it.
- **The default is `l` - change nothing.** Apply principle 8; never fall through to a commit or push.
- Never push without the explicit `p` choice.
- Never force-push. If the push is rejected as non-fast-forward, report "push rejected, commits stay local" and continue.
- If there is no upstream, `p` degrades to `c` for that repo; say so in the option's description rather than omitting it.

### Phase 4 - Session summary

Stitch the subagents' per-repo fragments (commits, plans closed, hygiene findings, leftovers) together and add the cross-repo narrative none of them can write: the session's arc, what still hangs across repos, what to flag for next time.

The summary covers:

- **Accomplishments per repo:** commits, files touched, plans closed, loose threads captured.
- **Memory offload totals:** entries written per destination, grouped by memory type.
- **Session-wide cleanup:** the Phase 2b sweep line `Sweep: <stopped>/<spawned> ids stopped, <already gone> already gone, roster empty`, then one line per stopped item. The line is required whenever the session spawned anything; omit the bullet only when the final reconciled session-wide spawn roster is empty.
- **Scratchpad (REQUIRED, every wrap):** one line from 2c, in one of these forms:
  - `Scratchpad: freed <bytes> (<files> files) of <bytes>; rescued <paths, or none>; kept <paths and why, or none>`
  - `Scratchpad: deferred cleanup of <path>, <bytes> (<files> files); rescued <paths, or none>`
  - `Scratchpad: none stated`
- **Rejected or flagged:** what the user declined, and what needs human judgment.
- **Goal coverage (wide sessions only):** when the owner asked for a wide or single-orchestrator session, a few lines from the coverage table: goals that got lanes this session, goals that did not, and the reason or owner item for each.
- **Leftovers:** per repo, each thing still dirty, unpushed, or in progress, named so the user can decide whether to return to it.

Before publishing, check subagent fragments against `git log` and the disk; subagents occasionally over-claim. If a reported commit, write or deletion didn't happen, correct the summary, note the discrepancy, and do the missing action inline if still appropriate. Keep the summary terse: specific numbers, paths and decisions, no filler.

**Empty case:** If Phases 0-3 found nothing (clean state, idempotent re-run, or genuinely quiet session), the entire summary is one or two lines: *"Nothing to wrap. \<repo names\> are clean, no memory items to offload, no background processes running."* The scratchpad line still appears. Do not pad with bullet points for empty categories.

**Chain-mode closing lines.** After following `references/chain.md`, state the launch immediately before the sentinel, as exactly one of: the successor's name and "open in a new terminal window" with no command; the successor's name and the one tmux attach command; or the line `Not auto-started: <reason>` with the exact filled `claude -n ... --model ... --permission-mode ...` command for Claude Code, or the corresponding filled command for another harness under `references/chain.md`. Never show both an attach command and a launch command. Say in one line which model the successor runs on and why. If a launch failed, say so, keep the handoff, and give the exact filled launch command to run by hand. If the chain stopped (status `blocked` or `done`), write `Chain <chain> is complete at link <n>.` or `Chain <chain> is waiting on the owner at link <n>; nothing is running.` and end with the completed sentinel, since there is no successor. An interrupted wrap launches no successor and ends with the interrupted sentinel.

**Closing sentinel (mandatory, every path).** The very last line of the Phase 4 summary MUST be exactly one of these, verbatim: no variations, embellishments or emoji.

- **Completed wrap** (normal, empty, or proceeded through all phases despite per-repo failures; the Phase 2b stop-by-id gate has run and its roster reads empty):

  > That's a /wrap. Go ahead and close the session.

- **Cancelled or interrupted wrap** (user stopped the wrap mid-procedure, refused a critical approval question, or the wrap aborted before reaching Phase 4 on its own). Never emit the close line here: it would falsely say the session is safe to close.

  > That was an interrupted /wrap. The session is NOT in a clean wrap state - some items may still be dirty, uncommitted, or unsaved.

- **Chained wrap** (a completed wrap with a `continue` handoff; `<n>` is the current link number and `<chain>-<n+1>` the successor's session name, for example `settle-and-cure-6`). Three forms, chosen by what happened to the successor.

  After a confirmed window launch, where no command was printed:

  > `That was a chained /wrap. Link <n> is closed; <chain>-<n+1> is already running in a new terminal window. Do not paste anything.`

  After a confirmed tmux launch, where only the attach command was printed:

  > `That was a chained /wrap. Link <n> is closed; <chain>-<n+1> is already running in tmux. Open it with the command above; do not start another.`

  After a printed launch command, for any reason the successor was not started:

  > `That was a chained /wrap. Link <n> is closed; <chain>-<n+1> has NOT been started. Paste the command above to continue.`

  With no documented adapter, report the limit and handoff and resume-prompt paths instead of a command. End the sentinel at `has NOT been started.`

## Failure handling

- **Subagent failure / timeout:** treat as "no findings for this bucket." Fall back to doing 3b/3c directly for the affected repos (principle 10), or skip with a note in the Phase 4 summary. Never silently lose a repo from the wrap.
- **User cancel (`Ctrl+C` / stop / a refused approval question):** whatever was already approved and executed stays done. Print a "cancelled - completed: X / pending: Y" summary immediately, ending with the **interrupted sentinel** (Phase 4) - never the "go ahead and close" line. Cancellation also stops any in-flight wrap-spawned subagents.

## References

- `references/chain.md` - chain handoff contract, fixed resume prompt, launch forms and failure handling.
- `references/categories.md` - memory-offload category checklist for Phases 2 and 3a.
- `references/plan-classification.md` - Phase 3b plan-file classifier and the extract-loose-threads-first rule.
- `references/hygiene-checklist.md` - Phase 3c items with research notes per check.
- `references/background-sweep.md` - Phase 2b per-category stop protocol.
- `references/subagent-dispatch.md` - Phase 3b/3c bucketing, brief structure, and review.
- `references/finding-schema.md` - the shape of a finding and of the summary's action log (copied from `project-maintenance`, divergence OK). Read by both orchestrator and subagents.
- `references/fast-mode.md` - per-phase fast-mode defaults.
- `references/mod.md` - the Claude Code mod: idle check, context nudge and exit reminder, with settings.
- `references/session-end-reminder.md` - spec for the legacy decoupled `SessionEnd` nudge script. Wrap does not read or touch the hook's marker file; it is a separate system.

## Companion scripts

Shipped alongside the skill. The `find-unwrapped` diagnostics scan the agent's session transcripts (overridable via the `AGENTS_SESSIONS_DIR` env var) and are not invoked during the wrap procedure.

- `scripts/find-unwrapped.sh` (bash) and `scripts/find-unwrapped.ps1` (PowerShell) - list recent agent sessions that did NOT end with `/wrap`, for recovering after a crash or a culled agent process. Run with `--help` (bash) or `Get-Help` (PS) for the default filters and how to override them.
- `scripts/launch-chain-successor.ps1` and `.sh` - run in any new window or tmux session that starts a Claude Code successor (in or outside chain mode): clear inherited Claude Code and color variables, assert none remain, then start `claude` from a prompt file with the chosen model and permission mode (`auto` when unattended, else the launching session's mode).
