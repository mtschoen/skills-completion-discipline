# running-linters

A skill that makes an agent run every static check CI runs (linters, analyzers, type checkers, format checks) before it hands work over, prove each one actually ran, and route findings through a fixed ladder instead of suppressing them.

This skill is part of the completion suite: `maintaining-full-coverage`, `running-linters`, `smoke-test`, `docs-update`, `escalate-over-shortcut`, and `wrap`. Each works standalone; treat cross-references to missing suite members as optional.

## Where it fits

```text
tests and coverage (maintaining-full-coverage) -> linters and analyzers (running-linters) -> smoke-test -> docs-update -> declare done / commit
```

`smoke-test` explains the sequence. An edit made after a lint run makes that run stale for the files it touched.

## What it does

1. **An explicit lint step.** Per-edit hooks only run checks that finish in well under a second. Analyzers that need a build or a type graph take seconds to minutes and scale with project size, so the agent runs them itself once the change settles: find the checks (CI config is the ground truth), run them the way CI does, read per-tool findings.
2. **Proof the check ran.** A timed-out, skipped or sandbox-blocked analyzer looks exactly like a clean one. The skill lists the signs and what to do about each.
3. **Three bars**, matching the coverage skill's modes: hold zero, reach zero, or ratchet on a dirty project.
4. **A finding ladder:** fix, restructure, ask the human, per-case suppression only with explicit approval, documented exception. A suspected false positive is reported, never silently suppressed.
5. **Tool traps** in `references/tool-traps.md`: sandboxed shells and C# analysis, aggregate scanners hiding a timed-out engine, `roslynator` and `.editorconfig` code style, JetBrains `inspectcode` namespace checks.

## Install

Copy `SKILL.md` and `references/` to `~/.agents/skills/running-linters/` (or wherever your agent harness reads skills from).

## How it was tested

The discovery, slow-analyzer, inherited-debt, false-positive and multi-language rules were pressure-tested while they lived in `maintaining-full-coverage`; [AUDIT.md](AUDIT.md) lists the scenarios and where their records are. The rules added here (proof the check ran, hook silence, rerun after later edits) had no-guidance baselines run on 2026-12-30: see [docs/evidence/running-linters-baseline-results.md](docs/evidence/running-linters-baseline-results.md). The [triggering eval results](docs/evidence/running-linters-trigger-results.md) come from `evals/trigger/run.py`, a clean-room harness (workspace outside the home directory, opaque run directories, distractor skills, a held-out fixture). In 70 runs the skill loaded from its description in 13 of 30 runs that had it installed, always together with its siblings, and after the implementation was written. A Sonnet-tier agent with no skills ran the configured ruff checks in 20 of 20 runs, so that eval does not show the skill changes whether ordinary lint runs. The same note records an earlier, contaminated eval and why its numbers were withdrawn.

In later fixtures with the same model, an instruction line got an unconfigured
scanner run in one fixture and got seeded findings fixed in another. See
[Put the checks in your instruction file](../README.md#put-the-checks-in-your-instruction-file)
for the examples, counts, and limits.
