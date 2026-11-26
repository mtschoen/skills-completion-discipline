# Wrap mod design

Date: 2026-11-26. Status: design approved by the owner in session; awaiting spec review.
Tracking issue: [agent-statusline issue 151](https://gitea.fleet.sticktoitive.net/schoen/agent-statusline/issues/151).

## Problem

Wrap behaviour on Claude Code is spread over four pieces in three places:

| Piece | Mechanism today | Lives in |
| --- | --- | --- |
| The wrap skill | Skill | `wrap/` (this repo) |
| Idle wrap | Claude Code mod `idle-wrap@skills-dir` | `idle-wrap/` (this repo) |
| 250K wrap nudge | `UserPromptSubmit` command hook `wrap_nudge.py`, fed by a per-session context file the status line writes on every render | agent-statusline |
| Exit reminder | `SessionEnd` command hook `session-end-reminder.sh` | `wrap/hooks/` (this repo) |

Three things are wrong with that:

- The nudge straddles the status line and the wrap skill. The status line writes
  `~/.claude/state/ctx-<session>.json` only because a `UserPromptSubmit` hook
  cannot see context size. A mod can read it directly.
- The exit reminder reports repository dirtiness, not whether the session was
  wrapped, and its output no longer reaches the terminal (see Evidence).
- `idle-wrap/hooks/register.js` is one 416-line file holding all state in module
  variables. A mod reload loses that state, which is why the "Already wrapped"
  reply workaround exists and why the review of
  [PR 78](https://gitea.fleet.sticktoitive.net/schoen/skills-completion-discipline/pulls/78)
  found it fragile (a quoted reply ends the idle check; a stale status line).

## Decisions already made (owner, 2026-11-26)

- Small mods, one per owning tool, not one mod for everything. Features merge into
  one mod only when they share state.
- The wrap features share the wrap latch, so they are one mod.
- The mod lives inside the wrap skill directory and loads as `wrap@skills-dir`.
  The `idle-wrap` directory is removed.
- The exit reminder is kept, and reports whether wrap ran, not repository state.
- The main status line stays an external command (ruling of 2026-11-17) and is
  out of scope.

## Goals

1. One mod, `wrap`, owns the idle wrap, the context nudge and the exit reminder.
2. The nudge needs nothing from the status line on Claude Code.
3. The exit reminder prints after Claude Code has closed, only when a session
   that did work ended without a wrap.
4. Wrap state survives a mod reload.
5. No behaviour change to the idle wrap beyond the two fixes named under
   Idle wrap, and none to the nudge's text and timing. This is the
   design scope; review added the changes listed under "Changes made during
   review" below.

## Non-goals

- Any change for other harnesses. agy keeps `wrap_nudge.py` and the context
  file; Codex and opencode keep their own nudges.
- The main status line, its 250K colouring, and agent rows.
- Delivering the nudge in the middle of a turn.
- Auto-invoking wrap from the nudge or at session end. The standing rule holds:
  only the idle prompt, configured once by the owner, may lead to a wrap.
- Moving any other hook into a mod. The audit of the rest is recorded on the
  tracking issue, not here.

## Design

### Layout

```text
wrap/
  SKILL.md                    unchanged; still the /wrap skill
  .claude-plugin/plugin.json  name "wrap", userConfig, "types"
  types/index.d.ts            the mod's session state contract
  hooks/hooks.json            { "modules": ["./register.js"] }
  hooks/register.js           wiring only
  hooks/latch.js              shared wrap state and the engine-prompt filter
  hooks/idle.js               idle tick, idle prompt, compaction veto
  hooks/nudge.js              context nudge
  hooks/exit-reminder.js      line printed at session end
  tests/mod/*.test.ts         claude plugin test suite
```

`wrap/.skillpack` gains `.claude-plugin/`, `types/` and the mod tests so the
installer ships them. Copies of the skill mirrored to agy and qwen carry these
files inertly.

### Latch (`latch.js`)

Today's state and transitions moved, not redesigned: session active,
interactive, busy, wrap submitted, wrap in flight, wrap done, manual wrap
pending, attempt count and ids, generation. It also owns "has a main-loop turn
completed" (new, for the exit reminder) and the engine-prompt test
(`origin.kind` is `task-notification` or `auto-continuation`).

Values that must outlive a reload move from module variables to declared
session state (`$.state`): wrap done, turn count, nudge fired. Values that are
only meaningful within one live attempt (in flight, attempt ids, generation)
stay in the module and reset safely on reload.

With wrap-done held in session state, the `ALREADY_WRAPPED_REPLY` path is kept
only if the resume check below shows state is lost across `claude --resume`;
otherwise it is deleted.

### Idle wrap (`idle.js`)

Unchanged behaviour: a 60 second tick; after `idleMinutes` (default 50) idle
with at least `minTokens` (default 60000) of context, submit the idle prompt;
count resumes against a cap of three attempts; veto automatic compaction of an
idle or wrapped session; show a dim footer label while armed.

The footer label changes from `idle-wrap` to `wrap`.

The idle-wrap behaviour changes are the two review fixes from PR 78: the
"Already wrapped" reply must be the whole answer, and it clears a pinned
status line.

A `/clear` raises `session.end` with reason `clear` and no `session.start`
after it, so today's mod goes inert until the next start. The wrap mod keeps
that: every session end turns all three behaviours off. Re-arming after a
`/clear` was cut from this change at the owner's word and returns as its own
change.

### Changes made during review

The two fixes above are the design scope. Review added these, all
described in `wrap/references/mod.md`:

- `/exit` and `/quit` do not clear a finished wrap, so a wrapped session stays
  silent at exit.
- The nudge is reserved before the hand-off to the next handler, so two prompts
  submitted at once share one nudge; a refused prompt releases it.
- State writes go through one writer at the `$.state` boundary: one write in
  flight at a time, each followed by a fresh read of the latch, so the latest
  state wins over a write still being acknowledged, and a restore waits for the
  writer.
- A start gate: only the first `session.start` of a process is awaited by the
  engine, so a later one (reload, enable, worker respawn) sets a promise for
  its whole body, and every other handler waits for it before it reads or
  writes the latch, then runs in the order it was delivered. The writer clears
  its in-flight flag in the same step as its last look at the latch, so no
  save joins a writer that has nothing left to write.
- A reload is the same session: `session.start` resets nothing, keeps the
  idle deadline and a nudge already handed off, and applies the store only in
  a copy of the mod that has not yet written or read it. A start after a
  `session.end` is a new session: inside the gate it waits for the writer,
  resets the ended session's state, and applies the store again. A fresh
  module copy cannot know the earlier activity time and starts its idle clock
  at the start.
- The stored state holds outcomes only (wrap done, turn count, nudge fired),
  as the Latch section intends: a submitted attempt is never stored, and a
  restore sets "submitted" from "done" or an attempt live in the same copy,
  so a fresh copy cannot restore an attempt it has nothing live to finish.
- A finished turn decides its outcome (wrap done, resume, abort) and starts
  its save in one synchronous step as it is delivered; only the new idle
  deadline waits for its clock read. An exit, a compaction or a prompt that
  arrives during the read sees the outcome, and so does the store.
- An owner prompt or command or a finished turn resets what it
  resets (the wrap state, for the owner), starts its save and drops the idle
  deadline it replaces as it is delivered, before it reads the clock, so a
  tick during the read cannot wrap on the old deadline; the new deadline is
  set after the read only if no newer event set one first. A failed read
  (here, in the retry after a failed idle submission, or in a session start)
  leaves the deadline pending, an in-memory token: the deadline starts at the
  next clock reading that begins after the failure, normally the next minute
  tick (the tick reads the clock whether or not it is eligible). A reading
  that began before the failure carries an older time and is not used, so
  the deadline is never early and never absent. A start is armed even when its settings or clock read fails;
  settings fall back to the configured values and defaults. An automatic
  compaction while the clock cannot be read is not vetoed (no idle time to
  compare, as for any fault in the mod), unless the session is wrapped.
- The displayed thousands figure can differ by 1K from the Python text on an
  exact half thousand (see Nudge).
- An idle attempt records the prompt it submitted; its hand-off, its outcome
  and its failure line use that prompt, so a reload that changes the
  configured prompt during the attempt does not change how it is judged.
- Known limit: a prompt queued behind a running turn leaves the mod thinking
  the session is idle while the queued turn runs; tracked separately.
- Known limit: two copies of the mod loaded at once (an old copy still
  settling while its reload starts) are not synchronised; the last write to
  the shared state wins.

### Nudge (`nudge.js`)

On `prompt.submit` on the main loop, when all of these hold:

- the session is interactive,
- context tokens (`$.session.usage().context.tokens`) are at or above
  `nudgeTokens` (default 250000),
- the nudge has not fired this session,
- the latch does not say a wrap is done, running or pending,

attach the nudge text as model-only context on the way down
(`next({ ...e, context: [...(e.context ?? []), text] })`) and mark it fired
after `next` resolves without a drop. The text is today's `format_nudge` sentence
and threshold with the live figure; on an exact half thousand the displayed
figure can differ by 1K (at 250,500 tokens Python `round` shows 250K and
`Math.round` shows 251K). Engine-queued prompts count, as they do today.

The 300K "soft ceiling" figure in the text stays a constant.

### Exit reminder (`exit-reminder.js`)

On `session.end`, when all of these hold:

- the session is interactive,
- `reason` is `prompt_input_exit` or `other`,
- at least one main-loop turn completed,
- the latch does not say wrapped,

print one line to the controlling terminal, synchronously inside the hook:

```text
wrap: this session ended without a wrap. To go back: claude --resume <id>, then /wrap
```

"Wrapped" means the wrap skill expanded on the main loop, that turn completed
without being aborted, and no owner prompt has entered since. Nothing is
printed for a wrapped session. Repository state is not consulted.

The print goes through `$.process.run` writing to the terminal device
(`/dev/tty` on Unix; the Windows equivalent is an open check). A failed write is
ignored. The five-minute rate-limit marker is dropped: the line is now tied to
one session's own state.

### Settings

`userConfig`: `idleMinutes`, `minTokens`, `prompt` (unchanged meaning),
`nudgeTokens` (new). Environment overrides are renamed from `IDLE_WRAP_*` to
`WRAP_MOD_*` (`WRAP_MOD_IDLE_MINUTES`, `WRAP_MOD_MIN_TOKENS`, `WRAP_MOD_PROMPT`,
`WRAP_MOD_NUDGE_TOKENS`, `WRAP_MOD_DISABLED`). The old names are not read.

### Error handling

Every gating hook keeps a `.catch` that passes the event on (`next(e)`): a
fault in the mod must never drop a prompt, block a command or veto a
compaction. `$.ui.status` is used only for the two existing idle outcomes that
need the owner's attention; routine acknowledgements use `$.ui.log`.

## Migration

One release of this repo, plus one change each in agent-statusline and onboard.

1. This repo: add the mod to `wrap/` and delete `idle-wrap/`. Keep
   `wrap/hooks/session-end-reminder.sh` and `.ps1`: other harnesses and
   installs without the mod still use them. On a host where the mod's exit
   line is verified, only their Claude Code registration goes (rollout plan
   Task 8); retiring the files needs its own approved migration.
2. Installer (`install-skills.sh`) and onboard: remove an installed
   `idle-wrap` directory from `~/.claude/skills`, `~/.agents/skills` and the
   agy and qwen mirrors; stop registering the `SessionEnd` reminder command.
3. agent-statusline installer and onboard: stop registering the
   `wrap_nudge.py` `UserPromptSubmit` entry for Claude Code, and remove an
   existing one. Both must change together, or onboard reapplies the entry and
   the session is nudged twice. `wrap_nudge.py`, `statusline_lib/nudge.py` and
   the context file stay for agy.
4. Per host: any `pluginConfigs` saved under `idle-wrap` is re-entered under
   `wrap`.
5. Per host: any `IDLE_WRAP_*` environment override (shell profile,
   `environment.d`, settings `env`) is set again under its `WRAP_MOD_*` name
   (see Settings), since the old names are not read, and a prior opt-out is
   checked to stay off.

PR 78 is closed in favour of this work, which starts from its branch and
resolves its review findings through the session-state change. The crew was
iterating on PR 78 when this was written, so that job is cancelled first.

## Checks the plan runs first

| Question | Why it matters |
| --- | --- |
| Does `$.state` survive `claude --resume` of the same session? | Decides whether wrap-done also needs the cross-session store and whether the "Already wrapped" reply path can be deleted |
| What writes a line to the terminal after exit on Windows? | Gates retiring the Claude Code registration of the reminder script on Windows (the script files stay for other harnesses) |
| Does a `claude --bg` session report `isInteractive`, and should the nudge run there? | Chain mode continues in `--bg` sessions |
| Does `wrap/` loading as a mod change how the `/wrap` skill is listed or invoked? | The skill must keep working unchanged, including `skill.prompt` with skill `wrap` |

## Testing

- `claude plugin test wrap`: the existing idle-wrap cases move over unchanged,
  with the clock mocked. New cases: the nudge fires once at the threshold, not
  below it, not after a wrap, not for a subagent prompt, and not twice after a
  reload; the exit reminder's decision for wrapped, unwrapped, no-turn,
  non-interactive and `clear` sessions, asserted at the `$.process.run`
  boundary with a stub.
- `claude plugin validate wrap` and `claude plugin test wrap` run locally and their
  counts go in the pull request: the fleet runners carry no Claude Code binary.
- Live, once per platform: the tmux run used for the spike (start an
  interactive session with the mod, run one turn, `/exit`, read the pane) for
  the exit line, and a short-threshold run (`WRAP_MOD_NUDGE_TOKENS` set low) for
  the nudge. The test kit never draws, so these are the only detection for the
  terminal line.

## Evidence

Spike on steamdeck, Claude Code 2.1.332, 2026-11-26, an interactive session in
tmux exited with `/exit`, with a throwaway mod loaded by `--plugin-dir`:

- The mod's `session.end` hook ran to completion in 87 ms after the settings
  `SessionEnd` hooks, with `reason=prompt_input_exit`.
- A line written to `/dev/tty` from that hook appeared after Claude Code's
  screen was gone, directly above the shell prompt.
- `$.ui.log` from that hook reached only the debug log.
- `session-end-reminder.sh` ran with status 0 and refreshed its rate-limit
  marker, which it does only when it prints, and its line did not appear on the
  terminal.

Not exercised: Windows, `--bg` sessions, resume.
