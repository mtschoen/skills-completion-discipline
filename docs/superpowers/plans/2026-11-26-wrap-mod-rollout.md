# Wrap Mod Host Rollout Plan

> **Owner review gate:** the owner reviews this plan before any task runs. It touches four repos (skills-completion-discipline, skills-dev, agent-statusline, schoen-lab) and live host config on three hosts.
>
> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to run this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every host runs the `wrap` mod as `wrap@skills-dir`, with the `idle-wrap` mod, the Unix `SessionEnd` reminder and the Claude Code `wrap_nudge.py` hook gone, so nothing nudges or idle-checks twice.

**Architecture:** Three repo changes (a skills-dev pin bump, an agent-statusline installer change, an onboard change) land, then one schoen-lab pull request carries the onboard change and both satellite pin bumps together, so a host that pulls gets all of it at once. Host steps run after that merge, one host at a time.

**Spec:** `docs/superpowers/specs/2026-11-26-wrap-mod-design.md`, section "Migration". **Implementation plan:** `docs/superpowers/plans/2026-11-26-wrap-mod.md`.

## Global Constraints

- Prerequisite for every task: the wrap mod pull request (branch `feat/wrap-mod`) has merged to `main` in skills-completion-discipline. Record its merge commit as `MERGE_SHA`.
- Writing lanes use sibling worktrees (`~/<repo>-worktrees/<task>`), never a primary checkout or a submodule checkout. Pull requests open as the `claude-code` bot; each body starts with `## Problem`.
- Pull requests: skills-dev (Task 1), agent-statusline (Task 2), schoen-lab (Tasks 3 and 4, one pull request). skills-completion-discipline gets one more pull request only in Task 8.
- Host order: this steamdeck first (Tasks 5 and 6), then chonkers (Windows), then llamabox, which is powered off until 2026-11-29 (Task 7).
- Before changing a host, back up into `~/.local/state/wrap-mod-rollback/` (Windows: `%LOCALAPPDATA%\wrap-mod-rollback\`). The rollback section depends on it.
- Windows keeps the `session-end-reminder.ps1` registration until Task 8 verifies a terminal write there.
- agy (Antigravity CLI) keeps `wrap_nudge.py`; only the Claude Code registration goes.
- No em-dashes (U+2014). Full-word identifiers. Commit style `<type>: <imperative summary>`, a body saying why, then the session's `Co-Authored-By` line.

## Out of scope

The mod's own behaviour (the implementation plan owns it), deleting `wrap_nudge.py`, `statusline_lib/nudge.py` or the context file (agy still uses them), and any change to the replica or claude-hook-bridge hooks.

## Installer finding: `idle-wrap` is not pruned

`satellites/skills-dev/install-skills.sh` builds its work list from the source tree (`discover_skills`, line 442, and the loop at line 464) and mirrors each discovered skill into `$dest_root/$name` (`install_skill_to_destination`, line 335). Its pruning (`rsync --delete` in `mirror_tree`, line 149, or `prune_removed`, line 121) is scoped to that one skill's directory. Nothing lists a destination root, so a skill directory that left the source tree stays installed. `install-skills.bat` has the same shape (`for /d` over `%SRC_ROOT%`, line 234; `robocopy /MIR` per skill, line 355). Onboard's ownership manifest (`~/.config/schoen-lab/skills-manifest.json`, `packages/onboard/src/onboard/features/_skill_ownership.py`) still lists `idle-wrap`, but it only grows and is read only by `remove()`.

**Recommendation: remove the copies by hand (Tasks 5 and 7).** This is one directory, four roots and three hosts, once. A root-level prune in the installer cannot tell its own copies from skills other sources put there (relocated `packages/*/skills/*`, `statusline`, `synced`), so it would need an ownership record, and turning onboard's manifest into a prune is a new mechanism that needs owner consent. The hand step also moves the copy into the rollback backup instead of deleting it.

---

### Task 1: skills-dev bumps its `completion-discipline` pin

**Files:** `completion-discipline` gitlink in skills-dev (pinned today at `e57f777`).

- [ ] **Step 1:** In a skills-dev worktree, move the submodule to the merge commit:

```bash
git -C completion-discipline fetch origin && git -C completion-discipline checkout "$MERGE_SHA"
git add completion-discipline
git commit -F - <<'EOF2'
chore: bump completion-discipline to the wrap mod release
...
EOF2
```

- [ ] **Step 2: Check.** `git ls-tree HEAD completion-discipline` prints `MERGE_SHA`; `test ! -d completion-discipline/idle-wrap && test -f completion-discipline/wrap/.claude-plugin/plugin.json && echo ok` prints `ok`; `./install-skills.sh --check --claude wrap` lists the new `wrap` files as drift (it writes nothing). skills-dev CI passes (`agentskills validate`, markdownlint).
- [ ] **Step 3:** Open the skills-dev pull request; merge it. Record its merge commit as `SKILLS_DEV_SHA`.

### Task 2: agent-statusline stops registering `wrap_nudge.py` for Claude Code

On agent-statusline `main` the installer code lives in `installer.py` (`install.py` is a Python-floor shim). Branch from `origin/main`, not from the schoen-lab pin.

**Files:**

- Modify: `installer.py`: `_install_claude_family` (line 250) gains a `register_nudge` argument, true by default; `_install_claude` (line 328) passes false; `_install_antigravity` (line 388) is unchanged.
- Modify: `statusline_lib/nudge_install.py`: add `_remove_nudge_hook(settings, markers)` beside `_merge_nudge_hook` (line 93), dropping matcher groups the removal empties, and an absence test beside `_nudge_hook_current` (line 86).
- Modify: `statusline_lib/claude_family_install.py`: `statusline_family_already_current` (line 92) and `merge_statusline_family_settings` (line 117) treat "no nudge" as "the sentinel entry is absent" and remove it; `describe_statusline_family` (line 74) omits the `UserPromptSubmit` line.
- Test: `scripts/verify_install_nudge_merge.py` and `scripts/verify_install_settings_merge.py`: Claude settings that carry the sentinel entry come out without it and with every other `UserPromptSubmit` entry intact; Antigravity settings keep it; a second run reports `already current`.

- [ ] **Step 1:** Write the failing verify cases, then the change. Keep the verify suite at its 100% line coverage (`AGENTS.md`, "verify suite").
- [ ] **Step 2: Check.** `for test in scripts/verify_*.py; do python3 "$test" || echo "FAILED $test"; done` prints no `FAILED`; on a scratch copy, `HOME=<scratch> python3 install.py --repo "$PWD" --platform claude --dry-run` prints settings with no `#managed-by:agent-statusline/wrap-nudge`.
- [ ] **Step 3:** Open the agent-statusline pull request; merge it. Record its merge commit as `STATUSLINE_SHA`.

Onboard needs no statusline change: `StatuslineFeature.detect` never looks for the nudge, and its only touch is the uninstall strip in `_remove_statusline_from_dict` (`packages/onboard/src/onboard/features/statusline.py`, line 456), which stays.

### Task 3: Onboard registers the `SessionEnd` reminder on Windows only

**Files:**

- Modify: `packages/onboard/src/onboard/features/skills.py`: `SkillHookSpec` (line 68) gains `platforms: frozenset[Platform]`, defaulting to every platform; the `wrap` `SessionEnd` spec (lines 126 to 133) sets `frozenset({Platform.WINDOWS})`. `_wire_claude_skill_hooks` (line 454), `_missing_claude_hooks` (line 347) and `_repair_existing_hook` (line 375) skip specs whose `platforms` exclude the host. Wiring on another platform removes an existing entry whose command holds the spec's `identifying_token` (`wrap/hooks/session-end-reminder`), and `detect` reports that entry as `STALE` so `apply` runs.
- Test: `packages/onboard/tests/test_skills_feature.py`: `test_detect_present_when_hooks_wired` (line 338, fixture at 412) and `test_apply_linux_success` (line 503, assertion at 619) expect no Unix `SessionEnd` reminder; new cases: Linux and macOS `apply` remove an existing reminder entry and keep the replica and claude-hook-bridge `SessionEnd` entries; Linux `detect` with the old entry is `STALE`. `test_apply_windows_success` (line 837, at 955) and `test_detect_stale_and_wire_repairs_existing_userprofile_hooks` (line 2282, at 2346) still expect the ps1. `packages/onboard/tests/test_skills_hook_workspace.py` (fixture at line 307) is updated to match.

- [ ] **Step 1:** Write the failing tests, then the change.
- [ ] **Step 2: Check.** `COVERAGE_CORE=sysmon uv run pytest packages/onboard/tests/test_skills_feature.py packages/onboard/tests/test_skills_hook_workspace.py packages/onboard/tests/test_skill_ownership.py packages/onboard/tests/test_relocated_skills.py packages/onboard/tests/test_windows_command.py -q` passes; `ruff check .` and `bash tools/aislop-ci.sh` are clean.

### Task 4: One schoen-lab pull request: the onboard change and both pin bumps

**Files:** Task 3's files, the `satellites/skills-dev` gitlink (today `3823bee`) moved to `SKILLS_DEV_SHA`, the `satellites/agent-statusline` gitlink (today `f8d2a35`) moved to `STATUSLINE_SHA`.

The agent-statusline bump also brings the agent rows mod, PR 147 (commit `0e423c6`, "feat: draw agent rows from a Claude Code mod"), which is not in `f8d2a35`. `git log --oneline f8d2a35..origin/main`, read on 2026-11-26 after a fetch, lists 21 commits; the pull request body names these:

- `927eb61` installer honors `CLAUDE_CONFIG_DIR` for Claude Code `settings.json` (PR 149).
- `0e423c6` agent rows drawn by a Claude Code mod in `claude-mod/`, registered with `claude plugin install`, and `subagentStatusLine` dropped when it registers (PR 147).
- `0a796e4` Haiku 5.5, Fable 5.2 and Sonnet 5.5 pricing (PR 142); `eb4ec8c` Claude spinner driven by the render clock (PR 134).
- `cb8059b` hooks and statusline on stock macOS Python 3.9 (PR 123); `ffa6517`, `f092757`, `8bf3335`, `38f0722`: kimi, qwen, codex and cache-pricing fixes.
- CI and housekeeping: `e7b1e86` download-free CI, `5542ce9`, `cb2ed10`, `6101b29`, `baa3407`, and seven aislop fork pin bumps.

- [ ] **Step 1:** In a schoen-lab worktree, commit Task 3, then `git -C satellites/skills-dev checkout "$SKILLS_DEV_SHA" && git -C satellites/agent-statusline checkout "$STATUSLINE_SHA"` and commit both gitlinks.
- [ ] **Step 2: Check.** `git ls-tree HEAD satellites/skills-dev satellites/agent-statusline` prints the two new SHAs; `git -C satellites/agent-statusline merge-base --is-ancestor 0e423c6 HEAD && echo has-147` prints `has-147`; `bash tools/ci-preflight.sh --changed-from main` passes.
- [ ] **Step 3:** Open the schoen-lab pull request with the commit list above; merge it. Until Task 5 runs on a host, that host keeps its old installed copies, because nothing installs skills on pull.

### Task 5: Apply on the steamdeck

- [ ] **Step 1: Back up and record.** `pluginConfigs` saved under `idle-wrap` are re-entered under `wrap` (spec Migration item 4); on 2026-11-26 this Deck had none.

```bash
backup=~/.local/state/wrap-mod-rollback && mkdir -p "$backup"
cp ~/.claude/settings.json "$backup/claude-settings.json"
python3 -c "import json,os; print(json.load(open(os.path.expanduser('~/.claude/settings.json'))).get('pluginConfigs', {}).get('idle-wrap@skills-dir'))"
```

- [ ] **Step 1a: Carry over the old environment overrides** (spec Migration item 5). The old mod read `IDLE_WRAP_IDLE_MINUTES`, `IDLE_WRAP_MIN_TOKENS`, `IDLE_WRAP_PROMPT` and `IDLE_WRAP_DISABLED`; the wrap mod reads only the `WRAP_MOD_*` names, with no compatibility path, so an override left under an old name silently stops applying. Find every place this host sets one:

```bash
grep -n 'IDLE_WRAP_' ~/.bashrc ~/.bash_profile ~/.profile ~/.zshrc ~/.config/environment.d/*.conf 2>/dev/null
python3 -c "import json,os; env=json.load(open(os.path.expanduser('~/.claude/settings.json'))).get('env', {}); print({k: v for k, v in env.items() if k.startswith('IDLE_WRAP_')})"
env | grep '^IDLE_WRAP_'
```

For each value the owner set on purpose, set it again in the same place under its new name (`WRAP_MOD_IDLE_MINUTES`, `WRAP_MOD_MIN_TOKENS`, `WRAP_MOD_PROMPT`, `WRAP_MOD_DISABLED`) and remove the old line; record in `$backup/env-overrides.txt`, one line per override, the source (file path, the settings `env` block, or the OS user environment), the old name and value, and the new name, or record that none were found. Rollback restores from that file. If `IDLE_WRAP_DISABLED` was set, Task 6 Check 6 applies.

- [ ] **Step 2: Remove the four `idle-wrap` copies** (moved, not deleted):

```bash
for pair in claude:.claude/skills agents:.agents/skills qwen:.qwen/skills gemini:.gemini/config/skills; do
  name=${pair%%:*}; root=~/${pair#*:}
  [ -d "$root/idle-wrap" ] && mkdir -p "$backup/$name" && mv "$root/idle-wrap" "$backup/$name/"
done
ls -d ~/.claude/skills/idle-wrap ~/.agents/skills/idle-wrap ~/.qwen/skills/idle-wrap ~/.gemini/config/skills/idle-wrap 2>&1 | grep -c 'No such file'   # expect 4
```

- [ ] **Step 3: Pull and apply.**

```bash
cd ~/schoen-lab && git pull --ff-only && git submodule update --init --recursive satellites/skills-dev satellites/agent-statusline && uv sync --all-packages
uv run schoen-lab-onboard apply skills
python3 satellites/agent-statusline/install.py --repo "$PWD/satellites/agent-statusline" --platform claude
python3 satellites/agent-statusline/install.py --repo "$PWD/satellites/agent-statusline" --platform antigravity
```

The two `install.py` runs are explicit because onboard's statusline `detect` stays `present` and would not rerun the installer.

- [ ] **Step 4: Check the settings.**

```bash
python3 - <<'EOF2'
import json, os
hooks = json.load(open(os.path.expanduser("~/.claude/settings.json")))["hooks"]
commands = lambda event: [h.get("command", "") for g in hooks.get(event, []) for h in g.get("hooks", [])]
assert not any("session-end-reminder" in c for c in commands("SessionEnd"))
assert any("replica/hooks/session_end.py" in c for c in commands("SessionEnd"))
assert any("claude-hook-bridge" in c for c in commands("SessionEnd"))
assert not any("agent-statusline/wrap-nudge" in c for c in commands("UserPromptSubmit"))
print("ok")
EOF2
grep -c 'agent-statusline/wrap-nudge' ~/.gemini/antigravity-cli/settings.json   # expect 1: agy keeps it
uv run schoen-lab-onboard status --check skills=present --check statusline=present
test -f ~/.claude/skills/wrap/.claude-plugin/plugin.json && echo mod-installed
```

- [ ] **Step 5: Clean up.** The `wrap-nudge-*` markers in `~/.claude/state` are left in place because the agy hook shares them:

```bash
rm -f ~/.claude/wrap_nudge_hook.log ~/.agents/wrap/nudge-last-fired
```

### Task 6: First-host live checks

Run from `~/schoen-lab` (already trusted), with the tmux recipe in `~/.agents/memories/reference_claude_code_mods_in_session_automation.md` (its last section), driven by a background script because foreground `sleep` is blocked. No `--plugin-dir`: this checks the installed mod.

```bash
tmux new-session -d -s wraproll -x 180 -y 45 -c ~/schoen-lab 'bash --norc --noprofile'
tmux send-keys -t wraproll "export PS1='SHELL> '; claude --debug-file /tmp/wrap-roll-debug.log" Enter
```

- [ ] **Check 1: listed once.** Type `/wrap` without Enter; `tmux capture-pane -t wraproll -p | grep -c '^ */wrap '` prints `1`, and the debug log shows `Loaded 1 skills from plugin wrap`. Clear the input line.
- [ ] **Check 2: idle-wrap gone.** `claude plugin list` shows `wrap@skills-dir` and no `idle-wrap`; `grep -c idle-wrap /tmp/wrap-roll-debug.log` prints `0`.
- [ ] **Check 3: wrapped exit is silent.** Submit one prompt, then `/wrap`, let it finish, then `/exit`. `tmux capture-pane -t wraproll -p -S -200 | tail -5` shows `SHELL>` with no `wrap:` line above it.
- [ ] **Check 4: unwrapped exit speaks.** Start `claude` again, submit `reply with the single word ok`, then `/exit`. The capture shows `wrap: this session ended without a wrap. To go back: claude --resume <id>, then /wrap` directly above `SHELL>`.
- [ ] **Check 5: `--bg` exit.** In the same pane: `claude --bg "reply ok"`, read its session id, `claude stop <id>`. Capture the pane, and read the debug log's `session.end` line for reason `other` and the `session.start` `isInteractive` value. Record what reached `/dev/tty` (expected: nothing, if `isInteractive` is false); a line in the launching pane is a finding for the mod, not a rollout blocker.
- [ ] **Check 6: a prior opt-out stays off** (only when Task 5 Step 1a migrated `IDLE_WRAP_DISABLED`). Read the migrated value at the source `$backup/env-overrides.txt` names: for a shell profile or `environment.d`, `echo "$WRAP_MOD_DISABLED"` in a fresh login shell prints it; for the settings `env` block, `python3 -c "import json,os; print(json.load(open(os.path.expanduser('~/.claude/settings.json'))).get('env', {}).get('WRAP_MOD_DISABLED'))"` prints it. Then, from a fresh login shell, start `WRAP_MOD_IDLE_MINUTES=2 WRAP_MOD_MIN_TOKENS=1 claude`, submit one prompt and wait three minutes: no idle prompt is submitted and the footer shows no `wrap` label.
- [ ] **Step 6:** `tmux kill-session -t wraproll`. Record the results of Checks 1 to 5 (and 6 when it applies) on the schoen-lab pull request from Task 4.

### Task 7: chonkers and llamabox

- [ ] **chonkers (Windows):** Task 5 with Windows paths: back up `%USERPROFILE%\.claude\settings.json`; carry over `IDLE_WRAP_*` overrides as in Task 5 Step 1a (user environment variables, `[Environment]::GetEnvironmentVariables('User')`, and the settings `env` block); move `idle-wrap` out of `%USERPROFILE%\.claude\skills`, `\.agents\skills`, `\.qwen\skills` and `\.gemini\config\skills`; pull, `uv run schoen-lab-onboard apply skills`, then `py -3 satellites\agent-statusline\install.py --repo <checkout>\satellites\agent-statusline --platform claude`. Check: the `SessionEnd` entry is still the ps1 reminder (Windows keeps it), no `wrap-nudge` sentinel under `UserPromptSubmit`, `claude plugin list` shows `wrap@skills-dir` and no `idle-wrap`. Live Checks 1 to 3 apply, with Check 3 read as "no reminder from the mod": while the legacy PowerShell hook remains it reports repository dirtiness, not the wrap latch, so silence for a wrapped session is verified only after Task 8 replaces that hook. Check 4 does not apply until Task 8.
- [ ] **llamabox (after 2026-11-29):** Task 5 as written, before any onboard run there after it boots. Then Checks 1 to 4.

### Task 8: Windows terminal write, then retire the Claude Code registration of the legacy script

Today `wrap/hooks/exit-reminder.js` returns early when `machine.sysname === 'Windows_NT'` (lines 30 and 31), so Windows prints nothing at exit.

- [ ] **Step 1: Spike on chonkers.** Copy the mod to a scratch directory and replace the early return with one candidate write through `$.process.run`, for example `cmd /c` with `echo <line> > CON`, or `powershell -NoProfile -Command` writing to `CONOUT$`. Run `claude --plugin-dir <scratch>` in Windows Terminal, submit one prompt, `/exit`. To capture without the owner, also drive it from this Deck through `ssh -t` inside tmux (OpenSSH on Windows hosts the session in a pseudo console) and read `tmux capture-pane`. Pass: the line sits above the returning prompt, and the session's exit is not delayed past `WRITE_TIMEOUT_MS`. If neither candidate passes, stop and report: the ps1 stays.
- [ ] **Step 2: Only after a verified write,** one skills-completion-discipline pull request: the Windows branch in `exit-reminder.js` with a test in `wrap/tests/mod/exit-reminder.test.ts`; update `wrap/README.md` (line 36) and `wrap/references/mod.md` (the exit reminder's Windows sentence) so Claude Code on Windows no longer registers the ps1. Keep `wrap/hooks/session-end-reminder.sh`, `wrap/hooks/session-end-reminder.ps1` and `wrap/references/session-end-reminder.md`: other harnesses and installs where the mod does not load still use them (`wrap/README.md` step 2), and retiring them needs a separately approved migration for those consumers. Check: `claude plugin test wrap` passes.
- [ ] **Step 3:** Repeat Tasks 1 and 4 for the new pin, with the onboard part being removal of the `wrap` `SessionEnd` spec from `SKILL_HOOKS` (the onboard Windows spec) and its Windows tests (`test_skills_feature.py` lines 955 and 2346). Existing ps1 entries are unwired by keeping the token in a retired list or by hand on chonkers; the pull request says which. On chonkers, run Check 4 and remove `%USERPROFILE%\.agents\wrap\nudge-last-fired`.

## Rollback

If the mod misbehaves on a host, without waiting on a revert:

1. Silence the mod: add `"WRAP_MOD_DISABLED": "1"` under `env` in `~/.claude/settings.json`. The idle check, the nudge and the exit line all stop at the next session start.
2. Restore the old environment overrides before the old mod can run: for each line of `~/.local/state/wrap-mod-rollback/env-overrides.txt` (Task 5 Step 1a), set the old `IDLE_WRAP_*` name and value again at the recorded source (shell profile, `environment.d`, the settings `env` block, or on Windows the user environment variables). The old mod reads only those names, so an opt-out left only under `WRAP_MOD_DISABLED` would not stop it.
3. Put idle-wrap back: `mv ~/.local/state/wrap-mod-rollback/<harness>/idle-wrap <root>/` for each of the four roots.
4. Restore the old hooks, keeping the new mod off: either `cp ~/.local/state/wrap-mod-rollback/claude-settings.json ~/.claude/settings.json` (only if no other setting changed since), or re-add by hand from that file the two hook entries and any `IDLE_WRAP_*` keys of its `env` block. That backup predates step 1, so either way add `"WRAP_MOD_DISABLED": "1"` under `env` in `~/.claude/settings.json` again before any Claude session starts: the `wrap` mod files are still installed, and without it a fresh session loads both mods.
5. Check before using the host: `python3 -c "import json,os; print(json.load(open(os.path.expanduser('~/.claude/settings.json'))).get('env', {}).get('WRAP_MOD_DISABLED'))"` prints `1`. Then, in a fresh login shell, start `IDLE_WRAP_IDLE_MINUTES=2 IDLE_WRAP_MIN_TOKENS=1 WRAP_MOD_IDLE_MINUTES=2 WRAP_MOD_MIN_TOKENS=1 claude`, submit one prompt and wait three minutes: exactly one idle prompt is submitted, from the old mod, and the footer shows the `idle-wrap` label and no `wrap` label. When `IDLE_WRAP_DISABLED` was recorded, no idle prompt is submitted at all.
6. Fleet-wide: revert the Task 4 schoen-lab pull request, pull, `git submodule update --init --recursive`, then `uv run schoen-lab-onboard apply skills`. The old pins reinstall `wrap` without `.claude-plugin/`, so it stops loading as a mod; rerun the old `install.py --platform claude` to put the nudge back. On each host where Task 5 ran, do steps 1 to 5 first, so the new mod stays off until the old pins remove its `.claude-plugin/`. Do not use the onboard skills `remove()`: it deletes every managed skill.
