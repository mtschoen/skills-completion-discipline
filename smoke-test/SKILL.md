---
name: smoke-test
description: "Use when finishing a feature, bugfix, refactor or config change affecting runtime behavior, before any completion claim, before handing a check to the owner, or after a merge or deploy, even if confident. Runs the changed artifact to verify it builds and works; prose-only deliverables conclude N/A."
---

# Smoke Test

## Applicability and finish line

Use before claiming runtime behavior works, before handoff, and after deployment when deployment is in scope. Identify the requested outcome, acceptance criteria, and target environments first; state missing assumptions briefly and ask only when the answer changes the work. Never shrink the finish line to match completed work or expand it with unrelated improvements.

Scale verification to changed behavior and consequence (one real consumer call may settle a one-line config change; a release needs its agreed behavior and target matrix). Reuse existing checks without adding ceremony.

Pure prose (plans, specs, README and other narrative docs, memory notes, code comments, and typo-only or wording-only edits to skill or instruction files that preserve operational behavior) has no runtime smoke test: report `"nothing to smoke test - prose-only change"` and move on (a pass, not a skip; markdown linting is not a smoke test, though configured doc linters still run as diff gates). Executable examples, operational configuration, and agent steering - any edit to a skill (`SKILL.md`), agent instruction file (`AGENTS.md`, rules), or prompt that adds, removes, or changes operational behavior (triggers, approval or decision rules, routing, gates, or required commands) - are not pure prose, are ineligible for prose-only N/A even when bundled with typo fixes, and require their relevant consumer or scenario check before rollout (or, when no automated harness covers the rule, exercising a concrete before/after decision case against the changed text and naming any remaining limit).

Worked example - skill edits receive exactly one disposition:

- **Typo-only skill edit** (fixing spelling, punctuation, or formatting in a `SKILL.md` without altering any trigger, rule, or required action) -> **pure prose**: report `"nothing to smoke test - prose-only change"` (configured markdown/doc linters still run as diff gates, not as a smoke test).
- **Operational approval-rule edit** (changing a `SKILL.md` rule so a destructive action requires explicit owner approval instead of proceeding automatically) -> **agent steering (not pure prose)**: do not report prose-only N/A; run the skill's consumer or scenario check (or exercise the before/after decision case against the changed rule and report the evidence and remaining limits).

> **Modes:** Default - run a smoke test on your changes. `smoke-test --init` - author a `SMOKE.md` for the project without claiming its commands ran; see [Creating a SMOKE.md](#creating-a-smokemd).

## The Problem This Solves

The user should never be the first to discover that a change doesn't work. Reporting unverified broken code is a process failure this check prevents.

## What a Smoke Test Is

Answer two questions in order:

1. **Does it build and run?** (the floor - compile errors, import failures, server crashes)
2. **Does it do what was asked?** (the bar - the feature works, the bug is fixed, behavior changed; e.g., an added CSV export button renders and downloads the CSV)

Question 1 without question 2 is not a smoke test.

## How to Smoke Test

### Check for a project SMOKE.md first

Look for `SMOKE.md` in the project root (and working subdirectory in a monorepo). When present, **it is authoritative** (floor, bar, setup, cleanup) and overrides project-type defaults. If its commands fail because the project moved on, fix the smoke test for this change, run it, then offer to update `SMOKE.md` rather than working around it silently. On recurring projects lacking one, consider authoring `SMOKE.md` via `smoke-test --init`.

### No SMOKE.md? Use the project-type catalog

Use the most specific floor and bar guidance in `references/project-types.md` (compiled, web frontend, web backend, desktop GUI, Unity, scripts/CLI, configuration, test-only changes).

## Validation ladder

1. **Gates on the diff.** Run the subset of CI you can run locally, scoped to the change: tests and coverage (`maintaining-full-coverage`), linters, analyzers, type and format checks (`running-linters`), and any repository guards or preflight script. CI config, project config and any check the instruction files name are the list; a hook that stayed quiet is not. Run only checks the project configures or the instructions name: where neither gives a linter, say so in the report and do not run one of your own choosing. Name each CI job you left to CI (another operating system, a matrix leg, a job too costly locally) with the reason. Then build or resolve the exact artifact under test.
2. **Exercise it yourself, in isolation.** The writer exercises requested behavior first (before review) through the real entry point with relevant inputs, scale, and transitions; a reviewer independently exercises the highest-risk behavior. Redirect any written state (home/config directories, database path) to a temporary path via env var or tool flag (a worktree alone does not isolate runtime state). An in-process test runner, `--help`, or bare launch is not entry-point execution.
3. **After deployment, prove runtime identity, not liveness.** Follow the authorized deployment procedure, verify each target's running artifact and effective config (loaded version, revision, or process start time compared with the merge; checkout `HEAD`, install success, or a health check is insufficient), and exercise deployed behavior within procedure limits. Crew seats report post-merge work to the owning agent and never deploy shared services.
4. **Reach the seam.** For each remaining criterion, try the relevant available, authorized automation, hardware, and platform routes, separating setup friction from a firm seam. Never bypass access controls or disturb shared services; an isolated seam proves only behavior downstream of it.
5. **Then an attended run, targeted.** Once agent-reachable checks settle, request a short organized attended run using the receipt below. Attended checks do not block a code PR (known defects and merge gates still do); track remaining post-merge acceptance on an owned durable item.
6. **If the attended run fails,** finish remaining safe, independent checks of that planned run, mark dependent or unsafe steps not run, return all findings to agent work, and fix + re-exercise before requesting another attended run.

Record every claimed pass with artifact + revision, host/environment, action/command, input, expected + observed result, and evidence location + timestamp. Attribute imported evidence to its actual runner, mark unrun checks explicitly, and store useful output as session/CI artifacts rather than committed raw logs.

## Status vocabulary

Name applicable words with scope and evidence; none implies another.

| Word | Meaning | Evidence |
| --- | --- | --- |
| Implemented | The requested artifact exists. | The diff or deliverable. |
| Merged | The change is on the named target branch. | Pull request link and resulting revision. |
| Running | The named host or process is using the intended artifact or configuration. | Runtime identity (loaded version, revision or process start time compared with the merge) and when it was observed. A checkout's HEAD or a health check alone is not runtime identity. |
| Exercised | Named acceptance behavior passed through that artifact. | Action or command, input, expected and observed result, where the evidence is. Say whether it ran in a sandbox or on the deployed target. |
| Accepted | The agreed finish line is met, including owner approval where required. | The criteria receipts and the approval. |
| Logged | An idea or out-of-scope observation was recorded for later and nothing was built or dispatched. | Link or path to the record. |

`Blocked: <step, reason, next actor>` qualifies any status. Unknown, not run, and not applicable never mean passed; a job runner's internal `done` is not a product claim.

## Creating a SMOKE.md

When invoked as `smoke-test --init` (or asked to "set up a SMOKE.md" or "advertise this project's smoke test"), **author `SMOKE.md` instead of running a smoke test**:

1. **Inspect the project:** identify the build system and entry points from project files (`*.csproj`, `package.json`, `Cargo.toml`, `go.mod`, `pyproject.toml`), scripts, CI config, and `AGENTS.md`/`README`. Reuse existing commands; don't invent new ones.
2. **Draft floor and bar:** concrete, copy-pasteable build/start and behavior-exercising commands.
3. **Capture setup and cleanup:** required env vars, services, fixtures, and cleanup (e.g., stopping the started process by printed PID).
4. **Write `SMOKE.md` at project root** from the template below and show the user for confirmation. Keep it short, not a test plan.

### SMOKE.md template

````markdown
# Smoke Test

How to verify a change works in this project before declaring it done.

## Floor - does it build/run?

```bash
<build or start command>
```

## Bar - does it do what was asked?

```bash
<command(s) that exercise the changed behavior>
```

Verify: <what the output should show>

## Setup (if any)

<env vars, services to start, fixtures to seed>

## Cleanup (if any)

<processes to stop by the identity the run started, temp files to remove>

## Remaining acceptance

<criterion; agent attempts and evidence; exact blocked seam; next actor; tracking link>
````

## What "Fix It" Means

Repeated identical attempts are not investigation. Read the error and determine whether your change caused it (fix the root cause) or exposed pre-existing breakage (note it without getting sidetracked from verifying your change). For an unresolved blocker, report the failed criterion, observed cause, next action, and owner rather than asking the user to test everything.

## When You'll Be Tempted to Skip

Run the smoke test especially when tempted to skip:

- **Late in a long session** when fatigue raises error risk.
- **After "trivially correct" edits** (renames, typos, moved imports), which can break references, introduce import cycles, or expose case-sensitivity issues.
- **When setup is non-trivial** (full stack, seeded data, env vars) - skipping shifts that exact setup burden onto the user.
- **Right after a long debugging win**, when narrow fixes can regress broader paths.
- **Midway through multi-step work**, before untested intermediate changes compound.

## Things That Are Not Smoke Tests

- Passing linters or type checks (neither executes code; they are the `running-linters` step of the sequence below, not a substitute for this one)
- Confidence or code review (neither is execution evidence)
- Passing tests alone on a feature change (as opposed to a test-only change)
- A merge, green build, or empty PR queue (`Merged` at most, not `Running` or `Exercised`)

## Setup friction versus a firm seam

Setup friction is the agent's job: starting a server or temporary database, driving a desktop window (`fixing-desktop-ui-bugs` skill), taking screenshots, or running scripted smoke checks. A firm seam is photons on a physical display or headset, human taste judgment, an unattended elevation prompt, or missing authority. When the owner is at the desk, elevation is not a seam: run the command and let the owner approve the prompt. When scope permits and a feature lacks a CLI or unelevated route, building that seam is part of the work.

At a firm seam, get as close as available routes allow, name what could not be reached, and hand over this receipt (the agent runs every shell command; the owner only observes and approves):

```text
Before attendance
Target: <artifact/revision, host, observation time>
Exercised: <criteria; actions and inputs; expected -> observed; evidence links>
Remaining: <exact human-only seam; agent routes attempted and their limits>
Run: <bounded steps using the exact on-screen control labels, expected observations, safe stop condition>
Ownership: <tracking link; agent runs commands, owner approves/observes>

After a failed run
Target/run: <same identity; time; evidence link>
Finding | Step | Expected -> observed | Evidence | Impact | Next agent action
<one row per observed defect; hypotheses explicitly marked>
Unrun: <dependent or unsafe steps and reasons>
Next: <owning agent; fix and re-exercise; criteria for another attended run>
```

## After the Smoke Test Passes

Once the smoke test passes with no further edits planned, run the sibling **docs-update** skill (`README`, `AGENTS.md`, in-repo docs, inline doc comments) and bundle any doc fixes in the same commit.

Pre-handoff sequence: tests and coverage (`maintaining-full-coverage`) -> linters and analyzers (`running-linters`) -> `smoke-test` -> `docs-update` -> declare done / commit. This skill's part is ladder steps 1-2 (gates on the diff, then isolated behavior checks), ending in a scoped evidence report. Cheap checks first, slow analyzers once the change settles. An edit made after a step reruns the earlier checks that cover the touched files: a fix found here reruns its tests and linters, and a `docs-update` edit reruns the prose linters. Post-deployment order: runtime identity -> deployed behavior -> remaining attended acceptance (publication is not acceptance). If installed, `superpowers:verification-before-completion` requires evidence for every completion claim. For any change affecting runtime behavior, run the actual artifact, not a proxy.
