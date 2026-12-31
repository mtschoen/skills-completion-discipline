---
name: docs-update
description: "Use when a change is verified (smoke test passed or prose-only N/A), no edits remain, and you are about to declare done, commit, push to main, or open a PR. Checks README, AGENTS.md, other repo docs and inline comments for drift; it runs once after the change settles."
---

# Docs Update

## Applicability

Run once after the project gates pass and `smoke-test` passes (or concludes N/A for prose-only work), when no further implementation edits are planned - before declaring done, committing, pushing to `main`, or opening a PR. Checks whether the change made any documentation false (`README`, `AGENTS.md`, other in-repo docs, inline doc comments). Most runs conclude `"no docs affected"`; never fire per-edit mid-work.

## The Problem This Solves

Renamed flags, moved commands, changed defaults, and deleted helpers silently turn `README`, `AGENTS.md`, and docstrings into false instructions that mislead humans and future agent sessions. Checking per edit wastes effort on unsettled work; checking once after the change settles prevents drift without churn.

## Where This Fits

Sequenced immediately after `smoke-test` in the completion ritual:

Pre-handoff sequence: tests and coverage (`maintaining-full-coverage`) -> linters and analyzers (`running-linters`) -> `smoke-test` -> `docs-update` -> declare done / commit. `smoke-test` explains the sequence and may conclude N/A for prose-only changes.

If `docs-update` makes edits, re-verify before declaring done or committing:

- **Pure prose:** For narrative docs or non-executable comments that do not feed builds, source checks, or runtime output, rerun only the checks that cover the prose (for example, Markdown lint). Prior smoke evidence still stands.
- **Runtime-facing docs:** CLI help text, tooltips, helper/install scripts, executable examples, and source doc comments that feed builds, source lint, doctests, or runtime output invalidate prior evidence for the affected checks and smoke test. Rerun the affected build, tests, and linters/analyzers; rerun coverage if runtime code changed. Then rerun `smoke-test` for the changed surface, or exercise it directly, against the final artifact.

## When to Run

Run once at the verified handoff described above whenever the settled change altered anything a doc could describe.

## When NOT to Run

- Mid-work while edits are still coming.
- Changes with no externally-describable surface (comment-only edits, whitespace passes, undocumented internal variable renames).
- When `smoke-test` failed (fix the code first; never document broken behavior).

## The Check

1. **Identify altered surfaces:** public API, CLI flags, commands, setup/build/test steps, config keys, environment variables, architecture, conventions, observable behavior, defaults.
2. **Check each surface below:** does the change make any statement false or incomplete? Don't rely on memory: grep changed terms (flag, option, default, name, state) across docs, XML doc comments, tooltips and help text, and scripts, and inspect every hit for drift.
3. **Update only what drifted:** minimal, justified edits - no gratuitous rewrites, style passes, or new docs the change doesn't call for.
4. **Re-verify after edits:** use the rules above. For pure prose, run the applicable doc checks; for runtime-facing edits, rerun the affected project gates, then exercise the changed surface on the final artifact. Fix any failures before handoff.
5. **Bundle doc edits into the same commit / PR** as the code change.
6. **Escalate uncertainty:** if unsure whether changing or removing a statement would mislead someone, flag it to the user rather than silently editing or skipping.
7. **Report docs impact on completion** (even `"no docs affected, checked README + AGENTS.md"`). For runtime-facing edits, report the post-edit check results and what the final artifact did.

## Surfaces To Check

| Surface | What drifts | Why it matters |
|---------|-------------|----------------|
| README | Usage, examples, flag / command references, feature list, install steps | First thing a human reads; wrong examples waste real time |
| AGENTS.md | Build / test commands, conventions, architecture pointers | A future agent session trusts these as ground truth; drift here actively misleads |
| Other in-repo docs | ARCHITECTURE.md, `docs/`, CHANGELOG, API reference | Longer-form descriptions of behavior the change may have altered |
| Inline doc comments | Docstrings, XML doc, module headers next to the changed code | The most local docs; easiest to leave stale after a refactor |
| Runtime-facing docs and scripts | CLI help text, tooltips, helper/install scripts, executable examples | Changes affect the built or runnable artifact; rerun affected gates and smoke verification on the final artifact |

## State the Docs Impact

Include a brief, concrete completion line naming what you checked and changed:

- `"Updated README usage example for the renamed --out flag and the docstring on export(). No other docs affected."`
- `"No docs affected - checked README and AGENTS.md, neither references the internal cache layer I changed."`
- `"Corrected the export help text; rebuild and CLI tests passed, and the rebuilt CLI's --help showed --output in place of --out."`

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
