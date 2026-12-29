# Background process sweep (Phase 2b)

Part of the `wrap` skill: the per-category stop protocol for everything the session started in the background. SKILL.md Phase 2b holds the roster and verification disciplines and the stop-by-id gate; this file holds what each category needs, how to ask for the sweep, and the excuses the gate rejects.

## Asking for the sweep

Ask once through principle 8's channel. The one-sentence question gives two counts: the live tasks that will be stopped, and the completed tasks whose output is only harvested and whose exit is verified. The default option is *Sweep all listed tasks (Recommended)*, whose description carries the annotated roster when it fits; the other option is *Cancel the wrap*, which follows SKILL.md's user-cancel rule. There is no keep-some choice, because the final stop-by-id gate covers every id. Annotate each task with its id, what it is, how long it has been running or how recently it completed, and its last output line or final summary; when that roster does not fit in one-sentence strings, give it in full in principle 8's turn-ending prose fallback.

Stopping the session's own background tasks is wrap's own cleanup, not the user's work: the session is ending, so the sweep is the intended outcome and stays the default. Stop tasks with the platform's task-stop tool (e.g. `TaskStop`, which takes background shells, subagents and teammate names alike as `task_id`); named teammates get the polite `shutdown_request` first (section 3).

## Excuses the stop-by-id gate rejects

| Excuse | Reality |
|--------|---------|
| "It reported back, so it's done" | The report is a message. The agent and its children stay alive until a stop tool on its id says otherwise. |
| "Every notification said completed" | Completed means the harness delivered a result, not that nothing it spawned is still running. Stop the id anyway; task-not-found costs one call and is the proof. |
| "The harness reaps them at exit" | Undocumented, and survivors hold the session open past the cache TTL in the meantime. Explicit stops are the only observable end. |
| "I already checked the roster earlier" | Lanes spawn children after they report. The gate runs once, last, immediately before the sentinel. |

## 1. Background shells

Background Bash shells (`run_in_background: true`) are tasks. Read their output (e.g. via `TaskOutput`, or by reading the output file) before stopping them, then confirm termination.

Watch for **wait-loops that can never exit**: a backgrounded `while <process X is running>; do sleep N; done` never terminates when a scheduler respawns X on a cycle (a driver loop, a cron, a supervisor restart). This shape looks finished - it was "waiting for one thing" - and is easy to mark harvested when it is still spinning. Wait on a specific PID or a terminal log line instead, and treat any surviving poll loop as an item to stop, not a finished task.

## 2. Task/Agent subagents

Subagents (`run_in_background: true`) follow the same rule: read output first, *then* terminate.

- **Recently-completed-but-unharvested tasks are in scope.** A subagent that finished 2 seconds ago is as much a source of ephemeral findings as one still mid-run. Do not skip the scan just because the task is no longer running; what matters is whether its output has been absorbed yet.
- **A hand-back report is a message, not an exit.** A subagent that has reported can still be alive with background shells of its own, and those shells count against this session: the harness says so in its completion notice (`stopped with background work of its own still running`). Every such notice names a mandatory `TaskStop` target. Survivors hold the session open past the prompt-cache TTL the wrap exists to beat.

## 3. Named teammate agents

Teammates are spawned via the Agent tool with a `name:` and addressable through `SendMessage`. They do NOT exit when their task ends: they linger idle (emitting `idle_notification` heartbeats) and survive past the wrap unless explicitly shut down. The sweep is a **roster-driven, verified shutdown** in four steps, and *sending a shutdown request is NOT the same as stopping an agent*:

1. **Build the roster first.** List every named agent spawned this session, from your own recall of Agent-tool calls, spawn results, and `idle_notification` traffic. Where the harness offers an agent-listing tool (Claude Code has `ListAgents`), query it and reconcile against that recall rather than trusting either alone - a listing can report only *reachable* agents, and recall misses the ones whose results you never used. The sweep is judged complete against the reconciled roster.
2. **Harvest owed reports.** An agent that went idle WITHOUT posting its final report owes one - ping it via `SendMessage` and absorb the reply before shutting it down.
3. **Send each a shutdown request:** `{"type": "shutdown_request", "reason": "session wrap complete"}`. A healthy agent replies `shutdown_approved` and the harness emits a `teammate_terminated` confirmation for it.
4. **Verify N/N against the roster, then force-stop stragglers.** Check off each `teammate_terminated` confirmation against the roster. Any agent still unconfirmed once its peers have confirmed (or after about a minute) gets `TaskStop` with its teammate name as `task_id` - TaskStop resolves teammate names and kills the in-process teammate task deterministically. Do not declare the sweep complete until every rostered agent is confirmed down; report the count ("9/9 teammates down") in the Phase 4 summary.

Skipping the sweep leaves idle agents outliving the closed session for hours. Treating "requests sent" as "agents stopped" leaves a partial fleet behind: shutdown requests can stall silently (no approval, no termination), and only a per-name `TaskStop` clears them.

## 4. Monitor watchers

Cancel each active `Monitor` watcher.

## 5. GUI applications running as session children

A Unity Editor or browser launched via a backgrounded shell earlier in the session is a child of the session process tree: it holds the session open at exit, and closing the session (or stopping its task) kills it. So "keep it open" is NOT a valid sweep outcome for a session-child app; it blocks `/exit` and then dies anyway.

If the user wants the app to survive the wrap, **relaunch it detached first** (Windows: the PowerShell tool's `Start-Process -FilePath <exe> -ArgumentList ...`; POSIX: `setsid`/`nohup ... & disown`), verify the new process is parented outside the session, and only then stop the original task.
