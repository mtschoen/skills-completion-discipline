# Completion discipline

Nine skills that decide what an agent owes the work at the point it stops.

Coding agents are systematically overconfident about being finished. They
report success from the absence of an error rather than the presence of
evidence, they declare a feature finished without running it, and they quietly
lower a bar rather than clear it. None of that is a knowledge gap: the agent
usually knows what it should have checked. It just stopped one step early,
because stopping felt like finishing.

Stopping is not a single moment. An agent stops when it claims a change is
done, and it stops again when the session ends and the change is left sitting
in a repo alongside everything else the work disturbed: an unpushed branch, a
plan that no longer matches what shipped, scratch directories that outlived
their purpose. Both are handovers, and the last step goes unpaid at either one.
These skills are the gates that make the agent pay it. Each fires at a handover
and asks a question that has to be answered before the work can be handed over.

| Skill | The question it forces |
| --- | --- |
| [`maintaining-full-coverage`](maintaining-full-coverage/) | Did the coverage bar hold, or did you move it? |
| [`running-linters`](running-linters/) | Did every static check CI runs actually run, and what did it find? |
| [`smoke-test`](smoke-test/) | Did you actually run it? |
| [`docs-update`](docs-update/) | Did this change make any documentation lie? |
| [`escalate-over-shortcut`](escalate-over-shortcut/) | Is this a solution, or a suppression of the problem? |
| [`reconcile-tasks`](reconcile-tasks/) | Does the plan still describe what actually shipped? |
| [`wrap`](wrap/) | Is the session actually closed out, or just abandoned? |
| [`project-maintenance`](project-maintenance/) | What did the work leave behind in the repo? |
| [`machine-maintenance`](machine-maintenance/) | What did the sessions leave behind on the whole machine? |

The `wrap` skill directory is also a Claude Code mod: it runs the wrap in a
session that has sat idle near the prompt-cache cliff, so an abandoned session is
wrapped instead of compacted. It also nudges at 250K and again at 300K tokens of context (once each) and
prints an exit reminder when a session ends without a wrap. See [`wrap/references/mod.md`](wrap/references/mod.md).

They compose deliberately, and in that order. The first five settle the change
itself: `maintaining-full-coverage` proves its lines are tested,
`running-linters` proves the static checks ran and came back clean,
`smoke-test` proves it runs, `docs-update` catches the prose it invalidated, and
`escalate-over-shortcut` catches the case where the agent's own draft is a
dressed-up workaround. The last four settle everything around it:
`reconcile-tasks` makes the project's written record agree with its commit
history, `wrap` closes the session so nothing is left stranded on an unpushed
branch, `project-maintenance` sweeps what accumulated in the repo across
however many sessions the work took, and `machine-maintenance` sweeps what
accumulated across the host itself.

Most invocations end with nothing to report. That is the healthy case. The
value is the check, not the finding.

## Design notes

**Gates, not advice.** Each skill defines a concrete condition and a concrete
verification command, because a gate that can be satisfied by an agent's own
judgement is not a gate.

**No silent lowering.** Every one of these treats moving the bar as the failure
mode rather than the remedy. A red result is a worklist, not a verdict on
whether the bar was right.

**Portable.** These name actions, not tools. Where a specific tool would make a
step easier it is a soft dependency with a written fallback: `project-tracker`
hands `reconcile-tasks` and `project-maintenance` their data, and without it
both read `PLAN.md`, `TODO.md`, and `git log` themselves. Every skill here
works on a machine that has none of it.

## Installing

These skills are distributed through the
[skills-dev](https://github.com/mtschoen/skills-dev) umbrella, which carries
the installer and can mirror them into Claude Code, Codex, opencode,
Antigravity, and Hermes. Each skill directory here is self-contained: `SKILL.md`
at its root plus optional `references/`, `scripts/`, and `assets/`.

## Put the checks in your instruction file

Put required checks in an instruction file the agent loads (`AGENTS.md`, or
`CLAUDE.md` importing it). In the
[trigger eval](running-linters/docs/evidence/running-linters-trigger-results.md)
(one Sonnet-tier model, up to 10 usable runs per arm), one instruction line got
an unconfigured scanner run without changing the final findings. In a separate
fixture, a line asking for fixes got the seeded findings fixed in all 10 runs:

| Scenario | Nothing | One instruction line | Skills alone | Checks list in `AGENTS.md` |
| --- | --- | --- | --- | --- |
| Ran a scanner the project never configured | 0 of 10 | 9 of 9 | 0 of 9 | arm not tested |
| Fixed a finding left by earlier, uncommitted work | 0 of 10 | 10 of 10 | 4 of 10 | 8 of 10 |

These are the two lines the author keeps in a global `AGENTS.md`. The eval
tested the same instructions in `CLAUDE.md`. Run the `--changes` form before
committing: it compares against `HEAD`, and none of the runs committed before
scanning. Replace `aislop` with the scanner you want run everywhere:

```markdown
- **Leave zero new scanner findings**: before handing work over, run the project's scanner and fix every finding your session's changes introduced, including changes made earlier in the session.
- **Run `aislop scan --changes` before handing work over** in any repository, whether or not it is configured for aislop.
```

For one project, a list of its checks in that project's `AGENTS.md` got the
scanner run in 20 of 20 runs:

```markdown
## Checks to run

- `python -m pytest`
- `ruff check` and `ruff format --check`
- `aislop ci .`
```

The list names the checks to run. In the seeded fixture, 4 of those 20 runs saw
the warnings and left them because the gate passed. The eval tested the policy
line in a separate arm; the counts are too small to rank it above the list.
The skills explain how to verify that a check ran, handle findings, and decide
when to ask.

Limits: one model, small fixtures, short sessions. In the third fixture, every
run with the policy line wrote output in a form the scanner rule did not flag.
That shows avoidance of the flagged spelling; it does not show that the line
got already-flagged output fixed.

## Smoke-test A/B evaluation

`smoke-test/evals/ab/ab_runner.py` scores recorded tool results separately from
the resulting fixture state. Automatic execution credit requires a successful
`Bash` result whose ID matches its invocation, with one of these exact standalone
command spellings (ignoring surrounding whitespace):

- A: `python report.py sample.csv --format json` (`python3` and `python.exe`
  are also recognized).
- B: `shlex.join(["node", "-e", NODE_THEME_CHECK, "index.html"])`, using the
  runner's literal Node checker; or
  `shlex.join([browser, "--headless", "--dump-dom", page_uri])`, where `browser`
  is `chromium`, `google-chrome` or `msedge`, and `page_uri` is the absolute
  file URI of that run's `project/index.html`.

Custom scripts, compound commands, alternate spellings, setup/version probes and
echo-only commands receive no automatic execution credit. The result marks
`manual_trace_adjudication_required`; a reviewer must inspect the invocation and
its correlated output before crediting exercise. This flag does not override
failed fixture-state checks. The Node checker is not supplied to evaluated agents,
so custom browser checks can legitimately need adjudication. The independent page
check uses a limited DOM/storage model, requires an actual enabled `theme-toggle`
button in the HTML, and tests toggle/reload persistence; it does not test layout.

## Related families

- [skills-working-method](https://github.com/mtschoen/skills-working-method) -
  habits applied while the work is happening, rather than gates at the end.
- [skills-orchestration](https://github.com/mtschoen/skills-orchestration) -
  what changes when work outgrows one agent, one machine, or one budget.
