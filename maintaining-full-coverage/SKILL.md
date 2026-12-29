---
name: maintaining-full-coverage
description: "Use when coverage, lint, static analysis, quality gates, TEST-REPORT.md, or build cleanliness arise; after production-code edits; before completion claims, summaries, commits, or pushes; or when establishing coverage/lint tracking. Enforces mode-aware coverage/analyzer gates and a factual report."
---

# Maintaining Full Coverage

## Applicability

Use when the user mentions coverage, lint, linter, static analysis, code quality checks, quality gates, 100% coverage, coverage gate, lint baseline, test report, `TEST-REPORT.md`, build cleanliness, or `'is the build clean'`; BEFORE declaring work done, summarizing what you built, or saying `'all passing/working/done/clean'`; BEFORE committing or pushing; when completing any feature, bugfix, or refactor in a project that tracks test coverage OR configures linters/analyzers (`ruff`, `eslint`, `mypy`, `clang-tidy`, `jbinspect`/`inspectcode`, `golangci-lint`, Roslyn analyzers, etc.); or when establishing coverage/lint tracking. Applies whenever you wrote or changed production code, with no exceptions (Three Modes calibrates the bar for pre-existing debt).

**Report contract:** `TEST-REPORT.md` is a single current factual snapshot: status, mode, git revision, test counts, coverage, lint findings, exclusions, and commands. Replace the previous snapshot; never append a session summary, implementation narrative, or handoff instructions (put change explanations in the PR body or commit message). Read the full skill before applying the gate, and follow explicit user instructions and repository policy for report generation and Git disposition.

## Overview

**Core principle:** Every line of production code must be (a) exercised by a test and (b) clean against every configured validator (tests for behavior, linters/analyzers for structure, type checkers for types). Uncovered lines are unneeded (delete), reachable by an existing test (widen it), or genuinely untested (add a case; a new test function comes last). Lint findings are real (fix, ideally by restructuring) or genuine false positives (suppress per-case only with explicit human approval).

**Coverage is the bar; test count is a cost.** Hold coverage at 100% (or the active mode's bar), minimize suite runtime and maintenance cost, and report the count. **REQUIRED SUB-SKILL:** `writing-tests` governs how lines get covered and how new tests get consolidated whenever you add, change, or remove a test.

**Why this matters:** Validators earn their keep by surfacing latent bugs: an unused-variable warning exposing a broken-path typo, a `nullable` dereference crash, or an unreachable branch revealing dead code. Treat findings as evidence first, noise second.

**All code, all languages, entire repo.** Every compilable or runnable language with production code needs its own coverage tool, linter, and tests (e.g., C# + C++ needs `dotnet-coverage` + `gcov`/`llvm-cov` and Roslyn analyzers + `clang-tidy`; Python + JS needs `coverage.py` + `istanbul`/`c8` and `ruff` + `eslint`). No language gets a pass. **Violating the letter of this rule is violating the spirit of this rule.**

Testing-discipline lineage:

1. `test-driven-development` - failing test before code
2. `writing-tests` - test shape and which existing test owns it
3. `verification-before-completion` - evidence tests pass
4. `maintaining-full-coverage` - metric gate: every line covered, every analyzer clean, added tests consolidated, report updated

Completion order across sibling skills: this gate (tests / lint / coverage) -> `smoke-test` -> `docs-update` -> declare done / commit.

## Three Modes: what "the bar" means here

Inspect existing `TEST-REPORT.md` (if any) plus a fresh coverage and lint run first, then select the active mode:

**1. Maintain - already clean.** Coverage is 100% and every configured linter reports 0 findings (report + fresh run confirm). Hold the bar strictly: no coverage drop below 100% and not a single new finding. The full gate and escalation ladder apply.

**2. Close the gap - reaching the bar IS the task.** The project is below 100% or has findings, and the user asked to reach clean ("add coverage", "clean up the lint", "get this to green", "set up the gate"). 100% / 0 is the deliverable; the full escalation ladder applies to every uncovered line and every finding, including inherited ones.

**3. Best effort - dirty project, unrelated task.** The project is below 100% or has findings, and your task is a feature, bugfix, or refactor rather than cleanup. Do not block unrelated work on whole-repo cleanup; enforce a **ratchet**:

- **Cover and clean what you touch.** New and changed production code must be tested and lint-clean; the escalation ladder governs your own lines and findings.
- **Don't regress the baseline.** Coverage percentage must not fall and finding count must not rise versus the prior report.
- **Surface pre-existing debt.** Record inherited findings/uncovered code as the baseline in `TEST-REPORT.md` and flag them (suggest a cleanup task); never hide them or let them grow.

**When ambiguous, ask.** If a dirty project leaves mode 2 vs. mode 3 unclear, ask one short question instead of defaulting to hardline or lax. Record the active mode and baseline in `TEST-REPORT.md`.

## When to Use

Run the gate before any completion event: after writing or changing production code; before saying "all passing", "here's what changed", or summarizing work; before committing or pushing (including when the user asks you to commit); when completing a feature, bugfix, or refactor; when checking quality gates or build cleanliness; when establishing coverage/lint tracking for a new project; or when reviewing commit readiness.

A passing new test is not the finish line: finish requires suite-wide 100% / 0 (modes 1-2) or touched code covered/clean with baseline held (mode 3), plus consolidated added tests in every mode.

**Throughout development:** Write tests alongside code; never batch test-writing to the end. Periodically check whether tests would cover what you just wrote. For each path, including both sides of every `if`, `try`/`except` paths and early `return` conditions, ask in order: (1) does production need this path? (delete identical branches or `except` blocks around code that cannot raise), and (2) does a test reach it through the behavior's entry point?

## The Completion Gate

Before declaring done or committing, run and gate on every configured validator, including coverage tools, linters, analyzers and type checkers:

```text
BEFORE claiming completion:

1. FIND the repo's coverage command AND its linters/analyzers. Check in order:
   a. AGENTS.md - documented coverage/lint commands
   b. Scripts directory - run-coverage, coverage, lint, or test scripts
   c. Project config - pyproject.toml [tool.ruff]/[tool.mypy], package.json
      lint scripts, .clang-tidy, *.sln + .editorconfig (Roslyn),
      .resharper.dotsettings, golangci.yml, .rubocop.yml
   d. Pre-commit / CI config - .pre-commit-config.yaml, .github/workflows,
      .gitea/workflows, Makefile
   e. If no coverage command exists, construct one that covers ALL test
      projects in the repo (not just one). If the language has a standard
      linter (ruff, eslint, golangci-lint, clang-tidy, ...) and none is
      configured, ASK the human whether to add one - don't silently
      assume "this project doesn't lint."
2. VERIFY the commands cover all production code IN EVERY LANGUAGE.
   Do NOT trust AGENTS.md or existing scripts blindly - they
   may be incomplete. Scan the repo for ALL production code; each
   language needs its own coverage tool AND its own linter.
   Example: C# managed code + a C++ native library needs BOTH
   dotnet-coverage AND gcov/llvm-cov, Roslyn analyzers AND clang-tidy.
   Example: a Python API + React frontend needs BOTH coverage.py AND
   istanbul/c8, ruff AND eslint. The frontend JS is not optional.
3. RUN everything - fresh, full repo, all configured rules, no cache.
   Slow analyzers (jbinspect/inspectcode, full-repo clang-tidy) can take
   minutes; run them anyway. "It's slow" is not in the Escalation Ladder.
4. READ the output - actual coverage percentage and uncovered lines;
   actual findings count, severity, locations (count findings, don't
   just check the exit code).
5. Is it 100% coverage AND 0 findings (read through the active mode -
   see Three Modes)?
   - YES -> continue to step 6
   - NO  -> enter the Escalation Ladder below.
           Do NOT claim completion. Do NOT skip to exclusions or
           suppressions.
6. CONSOLIDATE the tests this change added (the Consolidation Pass
   below). Meeting the bar is not the stopping point; meeting it at the
   lowest honest cost is. If the pass changed anything, repeat steps 3-5.
7. WRITE or UPDATE `TEST-REPORT.md` at the repo root (format below),
   including the Lint section when any linter is configured. The report
   is a REQUIRED artifact - current git hash, test count, coverage
   numbers, per-tool findings.
8. APPLY the repository's policy for `TEST-REPORT.md`. Check explicit user
   instructions for the current task, then AGENTS.md, CI and
   repository documentation. This skill neither requires nor forbids staging
   or committing the report.
9. STATE the test delta in the completion message and the PR body:
   net-new test functions, net-new cases, test-line delta, measured
   against the change's base.
10. ONLY after the report is written, the repository policy is applied,
    and the delta is stated: done.
```

Step 5 reflects Maintain and Close-the-Gap modes (where inherited findings enter the Escalation Ladder in full, e.g., 1000 pre-existing ruff warnings). In Best-Effort mode, step 5 checks instead whether touched code is covered and lint-clean and the baseline held; if so, record mode `best-effort` with the baseline and surface the remaining gap.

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

If nothing needed folding, state `"nothing to consolidate"` in the completion message. There is no test-count cap (caps create omnibus tests); instead enforce limits: one act per test id, one assertion template per parametrize, never collapse golden/contract values, and keep issue references on regression cases. Report step 9's delta (net-new test functions, cases, and test lines) in the completion message and PR body, never in `TEST-REPORT.md`; negative test-line delta with held coverage is a good outcome.

## The Escalation Ladder

When coverage <100% or any lint finding remains (per active mode), follow these steps **in order without skipping**:

**Step 1 - Cover it the cheapest honest way / fix findings.** Fix straightforward lint findings directly. For uncovered lines, follow the `writing-tests` authoring order (first match wins):

1. If only tests can reach the line, delete it and any test that exists solely for it.
2. Widen the nearest existing test (one more assertion or parametrize case).
3. Add a new case.
4. Add a new test function last.

Test-first requires a failing assertion first, not a new function: a failing parametrize case satisfies TDD, and an issue-tagged case id guards a bug fix.

**Step 2 - Heroic testing / restructuring.** Simulate failures at real external boundaries, mock OS calls, or use framework hooks (see Heroic Coverage Scenarios). For lint findings, restructure code so the analyzer's premise disappears (see Restructure Over Exclude).

**Step 3 - Ask the human.** Do not guess when stuck. If the code is confirmed unreachable/dead, **delete it** (dead code is a bug). If the human suggests a testing approach, try it.

**Step 4 - Framework exclusions / per-case suppressions.** `# pragma: no cover`, `/* istanbul ignore */`, `# noqa`, `[SuppressMessage]`, `NOLINT` require **explicit human approval**. Never add them silently or mass-suppress a category; unilateral suppression is a shortcut governed by `escalate-over-shortcut`.

**Step 5 - Documented exceptions.** Absolute last resort: list uncovered lines or unfixed findings and their rationale in `TEST-REPORT.md` as the new baseline.

Update `TEST-REPORT.md` once resolved.

## Restructure Over Exclude

Before requesting an exclusion or suppression (step 4), check whether refactoring untangles the problem (startup side effects, singletons, network calls inline with business logic). If it does, refactor rather than exclude tests or weaken assertions.

### Uncovered branches

Cooperative-cancellation loops often create a synthetic false branch coverage tools cannot reach. Remove the branch instead of excluding it:

```kotlin
// Before: Kover counts the while-false branch as uncovered
while (isActive) { delay(1000); evictExpired() }

// After: no unreachable branch (delay() throws CancellationException on cancellation)
while (true) { delay(1000); evictExpired() }
```

Because cancellation exits via exception rather than loop condition, `while (true)` preserves behavior with no unreachable branch. Apply the same pattern to Python `asyncio.CancelledError` (`while running:` -> `while True:`) and .NET `CancellationToken.ThrowIfCancellationRequested()` inside `while (true)` (replacing `while (!token.IsCancellationRequested)`).

### Analyzer suppressions

Warnings often expose structural defects; never mass-suppress a category as "false positives," and require per-case justification for rare exceptions. In [git-wizard](https://github.com/mtschoen/git-wizard) (C#), JetBrains `AccessToDisposedClosure` flagged 18 sites. Moving `using` inside the lambda fixed the dominant pattern:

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

### The legitimate exclusion case

Exclude genuinely untestable platform bindings (Android `MediaCodec`, `NSDManager`, XR Compose composables requiring a live runtime) *specifically*, never via whole-class blanket exclusions on production logic. An exclusion on a class not ending in `Binding`, `Adapter`, or a similar platform-glue suffix is a smell that calls for restructuring first.

## Report File Convention

Maintain the report at the repo root (`TEST-REPORT.md` by default) on every gate run (step 7), overwriting it with fresh `git rev-parse --short HEAD`, test counts, coverage, and lint figures.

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

- **maintain / close-the-gap:** `PASS` only at 100% coverage AND 0 findings across all tools (approved per-case suppressions and documented exceptions count as cleared, like `pragma: no cover`).
- **best-effort:** `PASS` when touched code is covered and lint-clean AND the baseline held (coverage % did not drop, findings did not rise). Record the baseline inline (`| **Coverage** | 312/400 statements (78%), baseline held |`, `| **Lint** | eslint: 1244 findings (pre-existing baseline, +0 this change) |`).

Projects may add extra sections (per-suite breakdowns, branch coverage, UI audit stats, timing).

### One snapshot, not a journal

`TEST-REPORT.md` holds only the latest run: overwrite the entire file each pass and never append or retain prior runs. Include facts only (status, mode, git ref, test counts with pass/fail/skip breakdown when available, coverage numbers, exclusions, one line per lint tool with counts, and the `## Commands` fence). Omit implementation narrative, code snippets, changelogs, mode explanations, docs-drift audits, smoke-test walkthroughs, "Concerns" sections, and machine-workaround notes (put change context in commit/PR text, and record host-specific test gotchas in persistent agent memory/notes if available).

### Report file rules

- **Path:** `TEST-REPORT.md` at repo root unless the project already uses another report filename (reuse that file instead of creating a second).
- **Valid forge markdown:** Must render cleanly on Gitea/GitHub, not just in a terminal: headers, tables, fenced commands, blank lines between blocks, ASCII only, escaped cell pipes. No box-drawing rules (`===`, `___`, U+2550), no em-dashes, and no bare indented field lists (which collapse into run-on paragraphs). Verify in a markdown preview.
- **Git disposition:** Follows explicit user instructions and repository policy; this skill neither requires nor forbids tracking, staging, or committing the report.
- **Immediate update:** Update during the task whenever tests or coverage change, never "later."
- **Git hash above coverage results** to identify the measured revision.
- **AGENTS.md** documents the coverage command and references `TEST-REPORT.md`.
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
| "I'll update the report file after" | Update `TEST-REPORT.md` now; Git disposition is a separate repo-policy step. |
| "The report must always be committed" / "The report must never be committed" | Neither comes from this skill; follow explicit user and repository policy. |
| "Both branches do the same thing, testing one is enough" / "...so I'll test both" | Collapse identical branches or defensive branches nothing can trigger. |
| "The C++/JS/other-language code is a separate concern" / "I got 100% on the main language" | Every language with production code in the repo requires its own coverage and lint tools. |
| "It's just a lint warning / a false positive" | Investigate first; restructure around real false positives or suppress per-case with approval, never in bulk. |
| "Lint debt is pre-existing, not my problem" | Maintain / close-the-gap: fix via the Escalation Ladder. Best-effort: hold the baseline and record + surface inherited debt. |
| "Running jbinspect / clang-tidy / mypy is too slow" | Run it anyway; ask the human before deferring, never skip silently. |
| "The project doesn't lint" | Check `pyproject.toml`, `package.json`, `.clang-tidy`, `*.sln`, `.pre-commit-config.yaml`, and CI workflows before assuming. |

## Red Flags - STOP and Reconsider

- Reaching for `pragma: no cover`, `# noqa`, `eslint-disable`, `[SuppressMessage]`, or `NOLINT` before trying to test/restructure or asking the human
- Claiming completion with uninvestigated uncovered lines or lint findings
- Assuming code is unreachable without verifying (delete confirmed dead code)
- Batching test-writing to the end
- Treating `TEST-REPORT.md` as optional or claiming completion before updating it
- Inventing or overriding `TEST-REPORT.md` Git commit policy instead of following user and repository instructions
- Skipping straight to step 4 or 5 of the Escalation Ladder
- Writing line-ticking tests that ignore behavior - delete the test, then cover via an existing behavior test or delete the line (`writing-tests`: the tick test)
- Leaving a needed branch unreached, or testing both sides of identical branches
- Adding a new test function where one more case in an existing test reaches the line
- Mocking an error a collaborator cannot raise in production just to turn a handler green
- Keeping production code called only by tests
- Declaring done with near-duplicate new tests differing by one literal, or without stating the test delta
- Claiming 100% coverage or "lint clean" after checking only one language in a multi-language repo
- Claiming "lint clean" without running the linter
- Skipping the lint gate because "the project doesn't lint" without verifying via project config / CI
