# The wrap mod

## Applicability

Explains the wrap mod, which has three behaviours in Claude Code: an idle check that prompts a session sitting near the prompt-cache cliff to resume or wrap, a context nudge when the context grows large (one at the threshold, one past 300K), and an exit reminder when a session ends without a wrap. Use when the owner asks how idle wrap works, why a session wrapped itself, resumed on its own or carried a wrap note, why a line appeared after exit, or how to tune or disable any of it.

A Claude Code mod, not a procedure. The directory carries a plugin manifest
and a hooks module, so Claude Code loads it in every session from the skills
directory, as `wrap@skills-dir`. Claude Code only: no other harness has
the idle-compaction cliff or the mods API.

## Idle check

Triggers on a session that sat idle. It never wraps a session that is not interactive, never acts on a subagent, and never runs a wrap other than by submitting a prompt.

- Records the time of every prompt and every finished main-loop turn.
- Once a minute, in an interactive session, checks how long the session has
  been idle and how many context tokens it holds.
- When the idle time reaches the threshold (default 50 minutes, just ahead of
  idle compaction at about 54) and the context is above the minimum (default
  60,000 tokens), submits the idle prompt as the owner's own words. The
  default prompt asks the model to decide: if the last turn ended while
  waiting on something (a background command, a subagent, a CI run, an
  announced next step), pick up where it left off and do not wrap; only when
  nothing is in progress run `/wrap --fast`. A wait is worth deferring the wrap
  for only when it ends, and the work can continue, before the last attempt
  (three attempts at the defaults, three times the idle threshold, about two
  and a half hours of idleness in total). A longer wait is not in progress:
  declining every attempt leaves the session idle past the prompt-cache
  lifetime, so the next turn pays to rebuild the cache; the session wraps with
  a handoff that says when to resume, or schedules the successor, at the first
  idle check, instead of resuming. Either way the turn runs in the
  same session with the whole conversation still in context and still on the
  one-hour prompt cache.
- Knows which way the model went by watching for the `wrap` skill expanding
  during that turn. A turn that resumed work instead arms the mod again, so
  the next idle stretch prompts once more; resumes count against the same
  three-attempt cap as failed submissions, so a session cannot resume forever.
- Treats a manual wrap as done: when the `wrap` skill expands on the main loop
  outside the mod's own turn (the owner ran `/wrap`, or the model did) and that
  turn completes without aborting, the session counts as wrapped and no idle
  prompt fires until the owner's next prompt or command. It says so with one
  dim transcript line and pins no status line, since nothing is wrong. A wrap
  run by a subagent does not count.
- Recognizes a wrap by its closing sentinel too: a main-loop turn whose answer
  ends in the completed or a chained sentinel counts as wrapped, with or
  without the skill expanding. Once the skill is in context the model wraps
  again without loading it, so a second wrap in one session raises no skill
  expansion. The interrupted sentinel, an aborted turn and a sentinel quoted
  before the last line do not count.
- Keeps a wrap through prompts that are not the owner: a background task
  notification, a subagent's hand-back, another session's message or another
  plugin's prompt, arriving while the wrap runs or after it finished, does not
  re-arm the check; only the owner's next prompt or command does. A plugin
  prompt submitted as the owner's own words counts as the owner.
- Stands down when the model answers the idle prompt with the line
  `Already wrapped; nothing to do.`, which the default prompt asks for when an
  earlier wrap still stands (one the mod does not remember after a new process, such as `claude --resume`, or a failed state read).
  That answer is not counted as a resume. A custom prompt gets the same
  behaviour by asking for that line.
- Vetoes automatic compaction of an idle session, so the owner comes back to
  a wrap, never a summary. Manual `/compact` and compaction during live work
  pass through untouched.
- Shows it is armed as a dim `wrap` label among the prompt footer's
  mode labels (beside `focus` or `memory paused`), not as a status line: the
  status line is drawn as a warning, and nothing is wrong until the idle turn
  runs.
- After that turn finishes, shows one status line under the prompt: either
  read the summary, then `/exit` so the session id stays one start-to-wrap
  arc, or that it resumed unfinished work and wraps on the next idle stretch.

## Context nudge

Has two stages, each sent once per session when the context reaches it: the
nudge threshold (default 250,000 tokens), then 300,000 tokens. A stage goes out
beside the next prompt (a background-task notification counts) or after the
next tool result, whichever comes first, so one long turn cannot pass both
marks unseen. A session that first reaches 300,000 tokens gets only the second
stage.

The first note is soft: it asks the model to run the wrap skill in chain mode at
a natural stopping point, and says plainly that in-progress work should not be
interrupted. The second is an instruction: "Wrap now. Start no new work. Hand
running lanes over."

The nudge never runs the wrap itself and never repeats a stage in the session.
Two prompts submitted at once, or tool calls run in parallel, share one note; a
refused prompt or a denied tool call does not use it up. It never fires on a
subagent's turn, a slash command, or a prompt the mod submitted itself. It never
fires while a wrap is running, pending or done; the owner's next prompt after a
wrap clears that.

Any end of the session, a `/clear` included, turns all three behaviours off
until the next session start. The one exception is an in-REPL `/resume`: it ends
the session with reason `resume` and Claude Code raises no session start for the
resumed conversation (seen live on Claude Code 2.1.332), so the mod starts a new
session itself and stays armed, with the idle clock restarted and the ended
conversation's stored outcomes cleared. Claude Code raises no session start after a
`/clear`, so the mod stays off until one arrives (a reload of the mod, or the
next process), as the `idle-wrap` mod did: no idle check, no nudge and no
exit reminder for the conversation after a `/clear`. A start that does arrive
after a `/clear` takes whatever the store then holds, which can be the
cleared conversation's outcomes.

Within a session, a newer prompt does not undo a busy turn that is still
running, and a main-loop turn start marks the session busy while that turn
runs (including turns started from prompts queued behind an earlier turn). An owner prompt or command, or a finished turn, takes effect as it
arrives: it clears a wrap where it should and drops the idle deadline it
replaces before it reads the clock, so a tick during that read never wraps on
the old deadline, and a newer event during the read keeps its own. An owner
prompt counts as the owner coming back even when it is then refused: it
clears a finished wrap. If the clock read of an event that sets the idle
deadline fails (a prompt, command, finished turn, failed idle prompt or
session start), the deadline is pending: it starts at the next clock reading
that begins after the failure, normally the next minute tick, and is never
early (a reading that began before the failure is not used). A start whose
settings read fails keeps the configured values and defaults and is armed
either way. An automatic compaction that arrives while the clock cannot be
read goes through (there is no idle time to compare), unless the session is
already wrapped. A turn's outcome (wrapped, resumed or aborted) is settled and
saved as its completion arrives, before that read, so an exit or a compaction
right after it sees the wrap. The idle turn's outcome is judged by the prompt
it submitted, even if a reload changed the configured prompt meanwhile.

State saved for a reload holds outcomes only: whether a wrap finished, the
turn count and whether each nudge stage fired. An idle prompt still running belongs
to the copy of the mod that sent it, so it is never stored; a fresh copy that
cannot see it arms the idle check again. It is written one write at a time,
each followed by a fresh read of the wrap state, so the latest state is what
ends up stored, and a reload reads the store only after the last write
finished. A failed write is logged and retried on the next save; it never
stops an event, and a prompt or command is handed on without waiting for its
write.

A reload is the same session. Only the first `session.start` of a process
is awaited by Claude Code, so a reload's start runs while other events arrive:
every other event (prompt, command, wrap skill, turn start, turn completion,
session end and its exit reminder, compaction) waits at a start gate until the start has
read its settings and the stored state, and is then handed on in the order it
came. The idle check's tick does not wait: it is skipped while the gate is
held, and the next scheduled tick checks again. A reload's start resets
nothing: the copy of the mod that was already running keeps its idle
deadline, its turn count, its nudge (including one handed off with a prompt)
and any finished wrap, so a reload is not owner activity and never postpones
the idle wrap or the compaction veto. A fresh copy, which starts from the
defaults, takes the stored values; it cannot know the earlier activity time,
so its idle clock starts at the start. A start that follows the end of a
session in the same copy begins a new session: it drops the ended session's
state and takes the stored values as a fresh copy would. One limit: two
copies of the mod loaded at once are not synchronised, and the last one to
write wins.

## Exit reminder

Triggers when an interactive session ends because the owner left or the
process was told to stop (not a `/clear`, a resume or a logout), after at
least one turn completed, and no wrap ran or the owner prompted again after
the last one. It writes one line straight to the
terminal, after the screen is gone, with the command to go back:
`wrap: this session ended without a wrap. To go back: claude --resume <id>, then /wrap`.
Typing `/exit` or `/quit` does not clear a finished wrap, so a wrapped session stays silent. It reports whether the wrap ran, never the repository's state, and never runs
the wrap. It writes nothing on Windows, where the terminal write is not
verified; the legacy script (`session-end-reminder.md`) covers that host.

## Tune or disable it

Durable values go through `/plugin configure wrap` or the `pluginConfigs` key
in user settings. Per-session environment overrides are read at session start
and win over the settings.

| Setting | Environment | Default | Effect |
| --- | --- | --- | --- |
| `idleMinutes` | `WRAP_MOD_IDLE_MINUTES` | `50` | Minutes idle before the wrap prompt is submitted |
| `minTokens` | `WRAP_MOD_MIN_TOKENS` | `60000` | Context tokens below which an idle session is left alone |
| `prompt` | `WRAP_MOD_PROMPT` | the resume-or-wrap prompt | The text submitted instead of the default prompt; plain text goes to the model, a slash command (such as `/wrap --fast`) runs as typed with no resume check |
| `nudgeTokens` | `WRAP_MOD_NUDGE_TOKENS` | `250000` | Context tokens at which the first nudge stage fires (the second is fixed at 300K) |
| (none) | `WRAP_MOD_DISABLED` | unset | `1` turns all three behaviours off for the session |

Pair the mod with `"idleCompaction": false` in user settings so nothing
compacts an idle session even when the mod does not load.

## Verify a change

From the `wrap` directory: `claude plugin validate .` lists the events
and calls, `claude plugin test` runs the tests under `tests/mod/` on a mock
clock. The test kit never draws, so the exit line needs a live check in a
terminal. For a live check, start a throwaway session with
`WRAP_MOD_IDLE_MINUTES=2 WRAP_MOD_MIN_TOKENS=1 claude --plugin-dir <path>`,
send one prompt, and wait two minutes.
