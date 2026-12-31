---
name: maintaining-full-coverage
description: "Use when test coverage, coverage gates, uncovered lines, coverage exclusions or TEST-REPORT.md arise; after production-code edits; before completion claims, summaries, commits, or pushes; or when establishing coverage tracking. Enforces a mode-aware coverage gate and a factual report."
---

# Maintaining Full Coverage

## Applicability

Use when the user mentions coverage, 100% coverage, coverage gate, uncovered lines, coverage exclusions, test report, or `TEST-REPORT.md`; BEFORE declaring work done, summarizing what you built, or saying `'all passing/working/done'`; BEFORE committing or pushing; when completing any feature, bugfix, or refactor in a project that tracks test coverage; or when establishing coverage tracking. Applies whenever you wrote or changed production code, with no exceptions (Three Modes calibrates the bar for pre-existing debt). Linters, analyzers, type checkers and format checks are the `running-linters` skill's step, run alongside this gate.

**Report contract:** The project's report file (`TEST-REPORT.md` by default, or the project's existing report file) is a single current factual snapshot: status, mode, git revision, test counts, coverage, lint findings, exclusions, and commands. Replace the previous snapshot; never append a session summary, implementation narrative, or handoff instructions (put change explanations in the PR body or commit message). Read the full skill before applying the gate, and follow explicit user instructions and repository policy for report generation and Git disposition.

## Overview

**Core principle:** Every line of production code must be exercised by a test. Uncovered lines are unneeded (delete), reachable by an existing test (widen it), or genuinely untested (add a case; a new test function comes last).

**Coverage is the bar; test count is a cost.** Hold coverage at 100% (or the active mode's bar), minimize suite runtime and maintenance cost, and report the count. **REQUIRED SUB-SKILL:** `writing-tests` governs how lines get covered and how new tests get consolidated whenever you add, change, or remove a test.

**Why this matters:** Coverage earns its keep by surfacing latent bugs: an unreachable branch revealing dead code, an error path nothing has ever exercised. Treat an uncovered line as evidence first, noise second.

**Tests are not the only validators.** Linters, analyzers, type checkers and format checks gate completion too; `running-linters` owns finding, running and reading them.

**All code, all languages, entire repo.** Every compilable or runnable language with production code needs its own coverage tool and tests (e.g., C# + C++ needs `dotnet-coverage` + `gcov`/`llvm-cov`; Python + JS needs `coverage.py` + `istanbul`/`c8`). No language gets a pass. **Violating the letter of this rule is violating the spirit of this rule.**

Testing-discipline lineage:

1. `test-driven-development` - failing test before code
2. `writing-tests` - test shape and which existing test owns it
3. `verification-before-completion` - evidence tests pass
4. `maintaining-full-coverage` - metric gate: every line covered, added tests consolidated, report updated

Pre-handoff sequence: tests and coverage (`maintaining-full-coverage`) -> linters and analyzers (`running-linters`) -> `smoke-test` -> `docs-update` -> declare done / commit. An edit made after a step reruns the earlier checks that cover the touched files. `smoke-test` explains the sequence and what subset of CI to run locally.

## Three Modes: what "the bar" means here

Inspect the project's existing report file (`TEST-REPORT.md` by default, or its existing custom report file/path, if any) plus a fresh coverage run first, then select the active mode. `running-linters` applies the same three bars to lint findings; one mode governs both in a given task.

**1. Maintain - already clean.** Coverage is 100% (report + fresh run confirm). Hold the bar strictly: no coverage drop below 100%. The full gate and escalation ladder apply.

**2. Close the gap - reaching the bar IS the task.** The project is below 100%, and the user asked to reach it ("add coverage", "get this to green", "set up the gate"). 100% is the deliverable; the full escalation ladder applies to every uncovered line, including inherited ones.

**3. Best effort - dirty project, unrelated task.** The project is below 100%, and your task is a feature, bugfix, or refactor rather than cleanup. Do not block unrelated work on whole-repo cleanup; enforce a **ratchet**:

- **Cover what you touch.** New and changed production code must be tested; the escalation ladder governs your own lines.
- **Don't regress the pre-change baseline.** Coverage percentage must not fall versus the prior report or, when no prior report exists, a pre-change base measurement: run full coverage on the unmodified base revision (`HEAD` / merge-base) before editing and record its commit hash and figures; if edits are already in progress, measure the unmodified base without disturbing working changes (e.g., a clean temporary `git worktree`, removed afterward) or use exact coverage numbers from a CI run on that exact base commit. A post-edit snapshot alone never establishes non-regression.
- **When the baseline cannot be established** (no clean base revision, inseparable pre-existing uncommitted changes with no prior report or base CI run, or the base revision fails to build/run coverage): still cover all touched production code, do not claim `Status: PASS` or "baseline held" from a post-edit snapshot alone, record the post-edit figures with `Status: FAIL` and `baseline unestablished (<reason>)`, and ask the human to accept the post-edit snapshot as the initial baseline (only explicit approval allows `PASS`), supply a baseline, or switch to `close-the-gap`.
- **Surface pre-existing debt.** Record inherited uncovered code as the baseline in the report file and flag them (suggest a cleanup task); never hide them or let them grow.

**When ambiguous, ask.** If a dirty project leaves mode 2 vs. mode 3 unclear, ask one short question instead of defaulting to hardline or lax. Record the active mode and baseline in the report file.

## When to Use

Run the gate before any completion event: after writing or changing production code; before saying "all passing", "here's what changed", or summarizing work; before committing or pushing (including when the user asks you to commit); when completing a feature, bugfix, or refactor; when establishing coverage tracking for a new project; or when reviewing commit readiness.

A passing new test is not the finish line: finish requires suite-wide 100% (modes 1-2) or touched code covered with baseline held (mode 3), plus consolidated added tests in every mode.

**Throughout development:** Write tests alongside code; never batch test-writing to the end. Periodically check whether tests would cover what you just wrote. For each path, including both sides of every `if`, `try`/`except` paths and early `return` conditions, ask in order: (1) does production need this path? (delete identical branches or `except` blocks around code that cannot raise), and (2) does a test reach it through the behavior's entry point?

## The Completion Gate

Before declaring done or committing, run and gate on coverage in every language (the lint step that runs alongside is `running-linters`):

```text
BEFORE claiming completion:

1. FIND the repo's coverage command. Check in order:
   a. AGENTS.md - documented coverage commands (and report path, if specified)
   b. Scripts directory - run-coverage, coverage, or test scripts
   c. Project config - pyproject.toml [tool.coverage], package.json
      test scripts, coverlet / runsettings, CMake coverage presets
   d. Pre-commit / CI config - .pre-commit-config.yaml, .github/workflows,
      .gitea/workflows, Makefile
   e. If no coverage command exists, construct one that covers ALL test
      projects in the repo (not just one).
2. VERIFY the commands cover all production code IN EVERY LANGUAGE.
   Do NOT trust AGENTS.md or existing scripts blindly - they
   may be incomplete. Scan the repo for ALL production code; each
   language needs its own coverage tool.
   Example: C# managed code + a C++ native library needs BOTH
   dotnet-coverage AND gcov/llvm-cov.
   Example: a Python API + React frontend needs BOTH coverage.py AND
   istanbul/c8. The frontend JS is not optional.
3. RUN everything - fresh, full repo, no cache.
4. READ the output - actual coverage percentage and uncovered lines.
5. Is it 100% coverage (read through the active mode - see Three
   Modes)?
   - YES -> continue to step 6
   - NO  -> enter the Escalation Ladder below.
           Do NOT claim completion. Do NOT skip to exclusions.
6. CONSOLIDATE the tests this change added (the Consolidation Pass
   below). Meeting the bar is not the stopping point; meeting it at the
   lowest honest cost is. If the pass changed anything, repeat steps 3-5.
7. WRITE or UPDATE the project's report file (format below): if the
   project already keeps a report under another filename/path (for
   example, `QUALITY.md`, found via AGENTS.md, repo docs/CI, or existing
   repo files), update that file in place instead of creating a second
   report; default to `TEST-REPORT.md` at the repo root only when no
   existing report file is present. Include the Lint row from the
   `running-linters` step when any linter is configured. The report is a
   REQUIRED artifact - current git hash, test count, coverage numbers,
   per-tool findings.
8. APPLY the repository's policy for the report file. Check explicit user
   instructions for the current task, then AGENTS.md, CI and
   repository documentation. This skill neither requires nor forbids staging
   or committing the report.
9. STATE the test delta in the completion message and the PR body:
   net-new test functions, net-new cases, test-line delta, measured
   against the change's base.
10. ONLY after the report is written, the repository policy is applied,
    and the delta is stated: done.
```

Step 5 reflects Maintain and Close-the-Gap modes (where inherited uncovered lines enter the Escalation Ladder in full). In Best-Effort mode, step 5 checks instead whether touched code is covered and non-regression holds against an established pre-change baseline (prior report or pre-change base measurement); if so, record mode `best-effort` with the baseline and surface the remaining gap. If the baseline could not be established, record `Status: FAIL` (`baseline unestablished`) and ask the human for a disposition per Three Modes before claiming completion.

## The Consolidation Pass

Gate step 6 runs in every mode once the bar is met, over tests added by this change (five green tests differing by one literal remain unfinished work).

**REQUIRED SUB-SKILL:** `writing-tests` owns the moves, limits, and worked cases ("The consolidation pass"; `references/coverage-without-bloat.md` there):

| What you see in the tests you added | Move |
|-------------------------------------|------|
| Same path, different input | cases of one parametrized test, in the existing neighbor if there is one |
| Same act as an existing test, another fact about the outcome | add the assertion to that test |
| Asserts only that a mock was called | rewrite to assert the outcome, or drop it |
| Imports a private helper | move the check to the caller's entry point |
| Reaches production code nothing else calls | delete the code and the test |

Prove nothing was lost via `writing-tests` safe-deletion checks: touched-module coverage unchanged at three decimals, AND each surviving case turns red when the line it guards breaks ("coverage did not drop" alone is never proof).

If nothing needed folding, state `"nothing to consolidate"` in the completion message. There is no test-count cap (caps create omnibus tests); instead enforce limits: one act per test id, one assertion template per parametrize, never collapse golden/contract values, and keep issue references on regression cases. Report step 9's delta (net-new test functions, cases, and test lines) in the completion message and PR body, never in the report file; negative test-line delta with held coverage is a good outcome.

## The Escalation Ladder

When coverage is below 100% (per active mode), follow these steps **in order without skipping**. Lint findings have their own ladder in `running-linters`.

**Step 1 - Cover it the cheapest honest way.** For uncovered lines, follow the `writing-tests` authoring order (first match wins):

1. If only tests can reach the line, delete it and any test that exists solely for it.
2. Widen the nearest existing test (one more assertion or parametrize case).
3. Add a new case.
4. Add a new test function last.

Test-first requires a failing assertion first, not a new function: a failing parametrize case satisfies TDD, and an issue-tagged case id guards a bug fix.

**Step 2 - Heroic testing / restructuring.** Simulate failures at real external boundaries, mock OS calls, or use framework hooks (see Heroic Coverage Scenarios), or restructure the production code (see Restructure Over Exclude).

**Step 3 - Ask the human.** Do not guess when stuck. If the code is confirmed unreachable/dead, **delete it** (dead code is a bug). If the human suggests a testing approach, try it.

**Step 4 - Framework exclusions.** `# pragma: no cover`, `/* istanbul ignore */`, `[ExcludeFromCodeCoverage]` require **explicit human approval**. Never add them silently or exclude a whole category; a unilateral exclusion is a shortcut governed by `escalate-over-shortcut`.

**Step 5 - Documented exceptions.** Absolute last resort: list uncovered lines and their rationale in the report file as the new baseline.

Update the report file once resolved.

## Restructure Over Exclude

Before requesting an exclusion (step 4), check whether refactoring untangles the problem (startup side effects, singletons, network calls inline with business logic). If it does, refactor rather than exclude tests or weaken assertions.

### Uncovered branches

Cooperative-cancellation loops often create a synthetic false branch coverage tools cannot reach. Remove the branch instead of excluding it:

```kotlin
// Before: Kover counts the while-false branch as uncovered
while (isActive) { delay(1000); evictExpired() }

// After: no unreachable branch (delay() throws CancellationException on cancellation)
while (true) { delay(1000); evictExpired() }
```

Because cancellation exits via exception rather than loop condition, `while (true)` preserves behavior with no unreachable branch. Apply the same pattern to Python `asyncio.CancelledError` (`while running:` -> `while True:`) and .NET `CancellationToken.ThrowIfCancellationRequested()` inside `while (true)` (replacing `while (!token.IsCancellationRequested)`).

The same lever applies to analyzer findings; `running-linters` carries that worked example ("Restructure over suppress").

### The legitimate exclusion case

Exclude genuinely untestable platform bindings (Android `MediaCodec`, `NSDManager`, XR Compose composables requiring a live runtime) *specifically*, never via whole-class blanket exclusions on production logic. An exclusion on a class not ending in `Binding`, `Adapter`, or a similar platform-glue suffix is a smell that calls for restructuring first.

## Report File Convention

Maintain the project's report file (`TEST-REPORT.md` at the repo root by default, or the existing report file/path the project already uses) on every gate run (step 7), overwriting it with fresh `git rev-parse --short HEAD`, test counts, coverage, and the lint figures from the `running-linters` step.

### Minimal required format

Keep every field in this skeleton:

````markdown
# <project> - Test Report

`<ISO 8601 timestamp>`

| Field | Value |
|-------|-------|
| **Status** | PASS \| FAIL |
| **Mode** | maintain \| close-the-gap \| best-effort |
| **Tests** | `<total>` total (`<passed>` passed, `<failed>` failed, `<skipped>` skipped) |
| **Git** | `<short hash>` (`<branch or commit message>`) |
| **Coverage** | `<covered>/<total>` statements (`<pct>%`), `<N>` uncovered, `<N>` exclusion annotations |
| **Lint** | `<tool>`: `<N>` findings (`<N>` errors, `<N>` warnings); `<N>` per-case suppressions, `<N>` documented exceptions |

## Commands

```bash
<the exact coverage command that was run>
<the exact lint command that was run, one line per tool>
```
````

Escape literal pipes inside table cells as `\|` (e.g., `PASS \| FAIL`, shell pipelines, `... \|\| true`). Include the **Lint** row whenever any linter or analyzer is configured, naming every tool (`ruff`, `mypy`, `eslint`, `clang-tidy`, `inspectcode`/`jbinspect`, `golangci-lint`, Roslyn analyzers, etc.).

When more than one tool or module is in play, add `##` breakdown tables while keeping the summary rows as totals:

````markdown
## Lint

| Tool | Findings | Errors | Warnings |
|------|----------|--------|----------|
| ruff | 0 | 0 | 0 |
| eslint | 3 | 0 | 3 |

## Coverage

| Module | Statements | Covered | Percent |
|--------|------------|---------|---------|
| api | 812 | 812 | 100% |
| web | 391 | 372 | 95% |
````

`Status` depends on **Mode**:

- **maintain / close-the-gap:** `PASS` only at 100% coverage AND 0 lint findings across all tools (approved per-case suppressions and documented exceptions count as cleared, like `pragma: no cover`).
- **best-effort:** `PASS` when touched code is covered and lint-clean AND either non-regression is proved against a pre-change baseline (prior report, pre-edit base run, clean base worktree run, or base-commit CI numbers) or the human explicitly approved the post-edit snapshot as the initial baseline. Record the baseline and its source/base revision inline (`| **Coverage** | 312/400 statements (78%), baseline held vs. base abc1234 (77.5%) |`, `| **Coverage** | 312/400 statements (78%), initial baseline accepted by owner |`, `| **Lint** | eslint: 1244 findings (baseline held vs. base abc1234, +0 this change) |`). When no pre-change baseline can be established and no human approval exists, record `Status: FAIL` with `baseline unestablished (<reason>)`.

Projects may add extra sections (per-suite breakdowns, branch coverage, UI audit stats, timing).

### One snapshot, not a journal

The report file holds only the latest run: overwrite the entire file each pass and never append or retain prior runs. Include facts only (status, mode, git ref, test counts with pass/fail/skip breakdown when available, coverage numbers, exclusions, one line per lint tool with counts, and the `## Commands` fence). Omit implementation narrative, code snippets, changelogs, mode explanations, docs-drift audits, smoke-test walkthroughs, "Concerns" sections, and machine-workaround notes (put change context in commit/PR text, and record host-specific test gotchas in persistent agent memory/notes if available).

### Report file rules

- **Path:** Reuse the project's existing report file/path (e.g., `QUALITY.md`, found via `AGENTS.md`, repo docs/CI, or existing repo files) instead of creating a second report; default to `TEST-REPORT.md` at the repo root only when no existing report file exists.
- **Valid forge markdown:** Must render cleanly on Gitea/GitHub, not just in a terminal: headers, tables, fenced commands, blank lines between blocks, ASCII only, escaped cell pipes. No box-drawing rules (`===`, `___`, U+2550), no em-dashes, and no bare indented field lists (which collapse into run-on paragraphs). Verify in a markdown preview.
- **Git disposition:** Follows explicit user instructions and repository policy; this skill neither requires nor forbids tracking, staging, or committing the report.
- **Immediate update:** Update during the task whenever tests or coverage change, never "later."
- **Git hash above coverage results** to identify the measured revision.
- **AGENTS.md** documents the coverage command and references the project's actual report file (`TEST-REPORT.md` by default, or its existing custom filename/path).
- **CI vs. local:** With CI, PRs that regress coverage are rejected unless exempted with a new baseline; without CI, the local report records evidence for manual comparison.

## Heroic Coverage Scenarios

Apply these patterns only after confirming production needs the line, following the `writing-tests` authoring order (usually a new case in a neighboring test):

- **OS/platform-specific code:** Mock `platform.system()`, `Path.read_text()` with `PurePosixPath` comparison, or `os.execv()` to exercise both branches on one OS.
- **External failure paths:** Simulate database errors, network timeouts, or permission failures at the external boundary. If the guarded code cannot raise that error in production, delete the dead handler instead of mocking an impossible failure.
- **Elevated/admin paths:** Mock the privilege check for both branches. For genuinely unmockable prompts (e.g., UAC), interactive tests are optional; if used, show an instructional dialog before the system prompt ("you should say yes to this one").
- **Browser/integration coverage:** Drive every route and handler with Puppeteer/Playwright and track exercised pages, functions, and handlers via UI audit scripts.
- **Startup/shutdown:** Test initialization with mocked dependencies and invoke teardown/cleanup paths explicitly.

Apparent untestability usually means either a boundary simulation exists or the line cannot occur in production (delete it). Ask the human if you cannot tell which.

## Rationalization Table

| Excuse | Reality |
|--------|---------|
| "That line is unreachable" | Delete it. Dead code is a bug, not an exception. |
| "It's just error handling / platform-specific code" | Simulate real errors/platforms at the boundary and cover both branches; if the error cannot occur, delete the handler. |
| "Coverage is 98%, close enough" | Find the uncovered lines: delete unneeded ones, otherwise cover them via the nearest existing test. |
| "I'll add tests later" | Run the gate now. |
| "This is just config/glue code" | Config and glue fail too; cover them via the entry point that uses them (usually widening an existing test). |
| "Each uncovered line needs its own test" | A cluster of red lines is usually one untested path; default to one new case through the front door in an existing test. |
| "Coverage is 100% and everything is green - done" | Step 6 is mandatory: consolidate the tests you added before stopping. |
| "The user is waiting / consolidating can be a follow-up" | Follow-up consolidation never happens; folding fresh tests takes minutes. |
| "Folding tests risks losing coverage, so leaving them is safer" | The pass requires proof: coverage unchanged at three decimals and each surviving case turns red when its line breaks. |
| "Test-first means a new test function per behavior or per fix" | A parametrize case suffices. The assertion must fail before the change, including for a regression case; tag that case with its issue. |
| "The framework makes this untestable" | Ask the human; they may know a trick or recommend restructuring. |
| "Adding `pragma: no cover` is faster / asking takes longer" | Exclusions require explicit human approval; fix it or ask. |
| "I'll update the report file after" | Update the report file now; Git disposition is a separate repo-policy step. |
| "The report must always be committed" / "The report must never be committed" | Neither comes from this skill; follow explicit user and repository policy. |
| "Both branches do the same thing, testing one is enough" / "...so I'll test both" | Collapse identical branches or defensive branches nothing can trigger. |
| "The C++/JS/other-language code is a separate concern" / "I got 100% on the main language" | Every language with production code in the repo requires its own coverage tool. |
| "Coverage is done, so the gate is done" | The lint step (`running-linters`) runs alongside; its result fills the report's Lint row. |
| "There's no prior report, so this post-edit run is the baseline" | A post-edit snapshot alone cannot prove non-regression. Measure the unmodified base revision (or use base-commit CI numbers); if you cannot, record `Status: FAIL` (`baseline unestablished (<reason>)`) and ask the human for a disposition. |

## Red Flags - STOP and Reconsider

- Reaching for `pragma: no cover`, `/* istanbul ignore */`, or `[ExcludeFromCodeCoverage]` before trying to test/restructure or asking the human
- Claiming completion with uninvestigated uncovered lines
- Assuming code is unreachable without verifying (delete confirmed dead code)
- Batching test-writing to the end
- Treating the report file as optional or claiming completion before updating it
- Creating a second `TEST-REPORT.md` when the repository already keeps its report under another filename/path
- Inventing or overriding the report file's Git commit policy instead of following user and repository instructions
- Skipping straight to step 4 or 5 of the Escalation Ladder
- Writing line-ticking tests that ignore behavior - delete the test, then cover via an existing behavior test or delete the line (`writing-tests`: the tick test)
- Leaving a needed branch unreached, or testing both sides of identical branches
- Adding a new test function where one more case in an existing test reaches the line
- Mocking an error a collaborator cannot raise in production just to turn a handler green
- Keeping production code called only by tests
- Declaring done with near-duplicate new tests differing by one literal, or without stating the test delta
- Claiming 100% coverage after checking only one language in a multi-language repo
- Marking best-effort `PASS` or "baseline held" from a post-edit snapshot without an established pre-change baseline or explicit human approval
