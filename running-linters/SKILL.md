---
name: running-linters
description: "Use when linters, analyzers, type checkers, format checks or static analysis arise; after source edits and before completion claims, commits, pushes or pull requests in a project that configures any of them or whose instructions name one; when a finding looks like a false positive or a suppression is tempting; or when a lint run looks clean but was slow, skipped, sandboxed or hook-only."
---

# Running Linters

## Applicability

Use when the user mentions lint, linters, static analysis, analyzers, type checking, format checks, code style, a lint baseline or `'is it lint clean'`; BEFORE declaring work done, committing, pushing or opening a pull request in a project that configures any static check (`ruff`, `eslint`, `mypy`, `pyright`, `clang-tidy`, `jb inspectcode`, Roslyn analyzers, `golangci-lint`, `shellcheck`, `markdownlint`, a quality scanner, etc.) or whose instruction files name one to run; when a finding looks like a false positive; or when establishing lint tracking. Applies to every change that touches a linted file, prose included when the project lints prose.

"Linter" below means every static check: linters, analyzers, type checkers and format checks.

**This skill is one step of four, not the whole completion check.** When production code changed, also load and follow `maintaining-full-coverage` (tests and coverage, before this step), then `smoke-test` and `docs-update` (after it). A clean lint run satisfies none of them.

## Overview

**Core principle:** Before handing work over, run every static check CI runs on your change, the way CI runs it, and prove each one actually ran. A finding is real (fix it, ideally by restructuring) or a genuine false positive (report it; suppress per case only with explicit human approval).

**Why findings matter:** Linters earn their keep by surfacing latent bugs: an unused-variable warning exposing a typo on a broken path, a nullable dereference that would crash. Treat findings as evidence first, noise second.

**Why this is an explicit step.** Per-edit and per-turn hooks run only checks cheap enough to finish in well under a second, usually string-level rules. Analyzers that need a build, a project model or a type graph take seconds to minutes and scale with project size, so they do not run there. A silent hook therefore says nothing about those analyzers. The full run is yours to start, once the change settles.

**All languages, entire change.** Every language with production code needs its own linter (C# + C++ needs Roslyn analyzers and `clang-tidy`; Python + JS needs `ruff` and `eslint`). A clean result in one language is not a clean result.

## The lint step

```text
BEFORE claiming completion, committing, pushing or opening a pull request:

1. FIND the static checks. Check in order:
   a. AGENTS.md and other instruction files - documented lint commands
      and wrappers, including a check they name that the project does
      not configure
   b. CI config - .github/workflows, .gitea/workflows, .gitlab-ci.yml,
      .pre-commit-config.yaml, Makefile. CI is the ground truth for
      what the change will be judged by.
   c. Scripts directory - lint, check, preflight or CI wrapper scripts
   d. Project config - pyproject.toml [tool.ruff]/[tool.mypy],
      package.json lint scripts, .clang-tidy, *.sln + .editorconfig
      (Roslyn), .resharper.dotsettings, golangci.yml, .rubocop.yml,
      a quality scanner's config directory
   e. If a language has a standard linter and none is configured, ASK
      the human whether to add one. Never assume "this project
      doesn't lint" without checking a-d.
2. VERIFY the list covers every language the change touches. AGENTS.md
   and scripts may be incomplete; CI config settles it.
3. RUN each check the way CI does: the repository's wrapper or pinned
   version, CI's flags and config, not a global install of the same
   tool. Run slow analyzers too (minutes is normal); "it's slow" is
   not a reason to skip. Scope to changed files while iterating; the
   final run uses CI's scope.
4. PROVE each check ran. A clean result counts only when the tool
   analyzed your files: it reports the files or projects it covered,
   it finished well inside its timeout, and it was not skipped. See
   "A clean result that is not one" below.
5. READ the output: finding count, severity and location per tool.
   Count findings; an exit code or a summary score alone is not a
   reading.
6. JUDGE against the active bar (Three bars, below). Findings above
   the bar enter the Finding Ladder. Do not claim completion with
   uninvestigated findings.
7. RECORD per tool: the command, the finding count, and any approved
   suppressions or documented exceptions. If the project keeps a test
   report, the lint rows go there (`maintaining-full-coverage` owns
   the `TEST-REPORT.md` format); otherwise state them in the
   completion message.
8. RERUN after later edits. Any edit made after a lint run (a fix
   from a smoke test, a documentation update) makes that run stale
   for the files it touched. Rerun the checks that cover them before
   the claim.
```

Never run a workspace-wide auto-fixer or formatter (`<tool> fix .`, `<formatter> .`) to get to clean: it rewrites files the change does not own. Fix findings directly and format only the files you touched.

## A clean result that is not one

Zero findings is a claim about a run. Check the run before trusting the zero:

| Sign | What it usually means | Do |
|------|-----------------------|----|
| A tool's elapsed time sits at or near its timeout or cap | The engine timed out and reported nothing | Treat that tool as not run; rerun it alone and find the cause |
| The tool reports `skipped`, "tool not found", or 0 files / 0 projects analyzed | It never looked at the code | Install or configure it, or name it as not run |
| An overall score or exit code looks normal while one engine is empty | Aggregates hide a missing engine | Read per-engine results, not the total |
| Clean inside a sandboxed shell, findings outside (or a hang inside) | The sandbox blocked a build server, IPC or a write the analyzer needs | Run that analyzer outside the sandbox |
| The on-save hook was quiet all session | Hooks skip the slow analyzers | Run the full checks explicitly |
| An analyzer needing a build ran against a stale or missing build | It analyzed old or no output | Build first, then analyze |

When in doubt, plant a known violation in a touched file, confirm the tool reports it, then remove it.

A check you could not run is reported as not run, with the reason and who can run it. It is never folded into "lint clean". Tool-specific traps (C# analyzers, sandboxed shells, scanner timeouts): `references/tool-traps.md`.

## Three bars

Read the project's current state first (its report, if any, plus a fresh run), then pick the bar:

1. **Maintain - already clean.** Every check reports 0 findings. Hold it: not a single new finding.
2. **Close the gap - reaching clean IS the task** ("clean up the lint", "get this to green"). 0 findings is the deliverable; every finding, inherited ones included, enters the Finding Ladder.
3. **Best effort - dirty project, unrelated task.** A ratchet: code you add or change is clean, the finding count does not rise versus the pre-change baseline, and inherited findings are recorded and flagged (suggest a cleanup task), never hidden.

   When no prior report exists, establish the pre-change finding baseline from a pre-edit run on the unmodified base revision, a clean temporary `git worktree` at that base commit, or exact base-commit CI numbers - never from a post-edit run alone. Record the baseline source/base revision inline. If the baseline cannot be established, still clean all touched code, report `baseline unestablished (<reason>)` rather than "baseline held", and ask the human whether to accept the post-edit snapshot as the initial baseline, supply a baseline, or switch to `close-the-gap`.

If a dirty project leaves bar 2 versus bar 3 unclear, ask one short question. Record the bar and the baseline with the result.

## The Finding Ladder

For each finding above the bar, in order, without skipping:

1. **Fix it.** Most findings are straightforward.
2. **Restructure** so the analyzer's premise no longer holds (below).
3. **Ask the human** when stuck. Do not guess.
4. **Per-case suppression** (`# noqa`, `eslint-disable`, `[SuppressMessage]`, `NOLINT`, an ignore-list entry) only with **explicit human approval**, one site at a time with its justification. Never suppress silently, never mass-suppress a category, never loosen the tool's config or severity to pass. A unilateral suppression is a shortcut governed by `escalate-over-shortcut`.
5. **Documented exception** as the last resort: the unfixed finding and its rationale recorded as the new baseline.

**A suspected false positive is reported, not suppressed.** Say which rule fired, where, and why you believe it is wrong; leave the finding standing until the human rules. If the linter itself is at fault, say so and, where the linter is one you can file against, file it.

### Restructure over suppress

Warnings often expose structural defects. In [git-wizard](https://github.com/mtschoen/git-wizard) (C#), JetBrains `AccessToDisposedClosure` flagged 18 sites. Moving `using` inside the lambda fixed the dominant pattern:

```csharp
// Before - analyzer flags the disposable captured by the lambda
using var volume = new Volume(...);
Assert.ThrowsException<X>(() => volume.DoSomething());

// After - `using` inside the lambda; lifetime is explicit, warning gone
Assert.ThrowsException<X>(() => { using var volume = new Volume(...); volume.DoSomething(); });
```

For callbacks outliving the scope, capture the needed **value** rather than the disposable:

```csharp
var uiThreadId = dispatcher.UiThreadId;     // capture the value up front, not the disposable
obj.Callback = () => ranOnUi = Environment.CurrentManagedThreadId == uiThreadId;
```

## Where this fits

Pre-handoff sequence: tests and coverage (`maintaining-full-coverage`) -> linters and analyzers (`running-linters`) -> `smoke-test` -> `docs-update` -> declare done / commit. An edit made after a step reruns the earlier checks that cover the touched files. `smoke-test` explains the sequence and what subset of CI to run locally.

A clean lint run is not evidence the change works: linters do not execute code. `smoke-test` owns that.

## Rationalization Table

| Excuse | Reality |
|--------|---------|
| "The hook was quiet all session" | Hooks run the sub-second checks only. Run the analyzers CI runs. |
| "CI will tell us" | A local run costs minutes; a red CI round trip costs more and lands on the reviewer. |
| "Running inspectcode / clang-tidy / mypy is too slow" | Run it anyway; ask the human before deferring, never skip silently. |
| "The project doesn't lint" | Check AGENTS.md, CI workflows, pre-commit and project config before assuming. |
| "It's just a warning / a false positive" | Investigate first; restructure, or report it and ask. Never suppress in bulk. |
| "Lint debt is pre-existing, not my problem" | Maintain / close-the-gap: it enters the ladder. Best effort: hold the baseline, record and surface it. |
| "Score looks normal and exit code is 0" | Read each engine: findings, elapsed time, skipped flag, files analyzed. |
| "I ran lint before that last fix" | The run is stale for the files edited since. Rerun the checks that cover them. |
| "The auto-fixer will clean it up" | Not workspace-wide. Fix directly; format touched files only. |
| "I got it clean on the main language" | Every language the change touches has its own linter. |
| "I'll add a `noqa` so the gate passes and mention it" | Approval comes before the suppression, not after. |

## Red Flags - STOP and Reconsider

- Claiming "lint clean" without having run the linter, or from hook silence alone
- Reporting clean from an aggregate score or exit code without per-tool findings
- A tool that finished suspiciously fast, hit its timeout, or analyzed 0 files, reported as clean
- Running a globally installed tool when the repository pins or wraps its own
- Reaching for `# noqa`, `eslint-disable`, `[SuppressMessage]`, `NOLINT`, or a config change before fixing, restructuring or asking
- Editing the linter's config, baseline or thresholds to pass, without the owner's consent
- Skipping the lint step because "the project doesn't lint" without checking CI and project config
- Committing after edits that postdate the last lint run
- Checking one language in a multi-language change
- Claiming best-effort "baseline held" from a post-edit lint run without an established pre-change baseline or explicit human approval
