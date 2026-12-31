---
name: docs-update
description: "Use when a change is verified (smoke test passed or prose-only N/A), no edits remain, and you are about to declare done, commit, push to main, or open a PR. Checks README, AGENTS.md, other repo docs and inline comments for drift; it runs once after the change settles."
---

# Docs Update

## Applicability

Run once after a change is finished and verified (`smoke-test` passed, or concluded N/A for prose-only work) with no further edits planned - before declaring done, committing, pushing to `main`, or opening a PR. Checks whether the change made any documentation false (`README`, `AGENTS.md`, other in-repo docs, inline doc comments). Most runs conclude `"no docs affected"`; never fire per-edit mid-work.

## The Problem This Solves

Renamed flags, moved commands, changed defaults, and deleted helpers silently turn `README`, `AGENTS.md`, and docstrings into false instructions that mislead humans and future agent sessions. Checking per edit wastes effort on unsettled work; checking once after the change settles prevents drift without churn.

## Where This Fits

Sequenced immediately after `smoke-test` in the completion ritual:

Pre-handoff sequence: tests and coverage (`maintaining-full-coverage`) -> linters and analyzers (`running-linters`) -> `smoke-test` -> `docs-update` -> declare done / commit. An edit made after a step reruns the earlier checks that cover the touched files, so doc edits made here get the project's prose linters (`running-linters`) before the claim. `smoke-test` explains the sequence and may conclude N/A for prose-only changes.

## When to Run

Run once after `smoke-test` passes and no edits remain, whenever the change altered anything a doc could describe.

## When NOT to Run

- Mid-work while edits are still coming.
- Changes with no externally-describable surface (comment-only edits, whitespace passes, undocumented internal variable renames).
- When `smoke-test` failed (fix the code first; never document broken behavior).

## The Check

1. **Identify altered surfaces:** public API, CLI flags, commands, setup/build/test steps, config keys, environment variables, architecture, conventions, observable behavior, defaults.
2. **Check each surface below:** does the change make any statement false or incomplete? Don't rely on memory: grep changed terms (flag, option, default, name, state) across docs, XML doc comments, tooltips and help text, and scripts, and inspect every hit for drift.
3. **Update only what drifted:** minimal, justified edits - no gratuitous rewrites, style passes, or new docs the change doesn't call for.
4. **Bundle doc edits into the same commit / PR** as the code change.
5. **Escalate uncertainty:** if unsure whether changing or removing a statement would mislead someone, flag it to the user rather than silently editing or skipping.
6. **Report docs impact on completion** (even `"no docs affected, checked README + AGENTS.md"`).

## Surfaces To Check

| Surface | What drifts | Why it matters |
|---------|-------------|----------------|
| README | Usage, examples, flag / command references, feature list, install steps | First thing a human reads; wrong examples waste real time |
| AGENTS.md | Build / test commands, conventions, architecture pointers | A future agent session trusts these as ground truth; drift here actively misleads |
| Other in-repo docs | ARCHITECTURE.md, `docs/`, CHANGELOG, API reference | Longer-form descriptions of behavior the change may have altered |
| Inline doc comments | Docstrings, XML doc, module headers next to the changed code | The most local docs; easiest to leave stale after a refactor |

## State the Docs Impact

Include a brief, concrete completion line naming what you checked and changed:

- `"Updated README usage example for the renamed --out flag and the docstring on export(). No other docs affected."`
- `"No docs affected - checked README and AGENTS.md, neither references the internal cache layer I changed."`

## When You'll Be Tempted To Skip

Run the check especially when tempted to skip:

- **Late in a long session** when rushing to wrap up.
- **After a "trivial" change** (rename, default flip, moved command) that invalidates one-line references.
- **After a long debugging win** whose fix may have altered documented behavior.
- **When docs live out of sight** (`docs/`, `CHANGELOG`).

## Non-Goals

- **Authoring brand-new documentation from scratch** beyond fixing drift your change introduced.
- **Style, grammar, or formatting nitpicking.**
- **Fixing drift you didn't introduce.** You may flag it to the user.
- **A blocking CI gate** - judgment of doc drift stays with you.
