---
name: escalate-over-shortcut
description: "Use when your own draft suppresses a problem, takes state from illegitimate sources, adds test-only knobs, ships placeholders/no-ops, or leaves unexplained drift before commit. Checks shortcut-shaped solutions and escalates BLOCKED with the gap and alternatives instead of shipping them."
---

# Escalate Over Shortcut

## Applicability

Use before committing a draft solution that suppresses a problem, pulls state from an illegitimate source, adds configurability with no production caller, ships a placeholder/no-op as the answer, or leaves rationale-free drift. Agent-to-self companion to `pushback` (which evaluates the user's requests). Most checks end `"no, not a shortcut, ship"` - the value is catching the exceptions before they land.

## Why this skill exists

When an environment pushes back (missing native DLL, platform-bound class, untestable code under a coverage gate, flaky emulator), the locally-fastest move unblocks the phase while silently breaking integration. **STOP** and escalate instead of absorbing that tradeoff alone. Do not turn paranoid over sound design; the bar is concrete: a pattern you would be embarrassed to defend in PR review.

## When this fires

Your draft contains one of these smell clusters (full catalogue with code excerpts in `references/red-flag-patterns.md`):

- **Suppressing a problem instead of fixing it.** Silent fallbacks (`|| true`, empty `catch`), coverage exclusions (including `[ExcludeFromCodeCoverage]`) on stub/throw code, or thresholds lowered to escape a gate. The gate turns green while integration stays broken.
- **Pulling state from somewhere illegitimate.** Reading binaries from an unrelated app's install dir, copying files across worktrees, or placing production-shaped wiring under `tests/`. Works only because this machine happens to have it.
- **Configurability that only tests use.** Platform-keyed hard-coded values, parameters with no production caller, or test-only knobs (see *Test seam vs. escape hatch*).
- **Unexplained mid-task drift.** Unrequested dependencies, `TODO`/`FIXME` comments, or "temporary" constants. Sharp case: adding a new third-party dependency (even a standard mocking library or HTTP client) without brief authorization is the orchestrator's call, not yours; prefer stdlib or a hand-rolled fake, or escalate.
- **Placeholder-as-answer.** Shipping a no-op (`return []`, `return None`, empty handler) defended as *"the honest state when X isn't wired yet"* or *"didn't fake the data,"* so assertions pass vacuously over empty output. Emit `BLOCKED`, name the missing wiring, and ask whether to fake (with explicit acceptance) or stop.

## The gut check

> *"If a senior engineer saw this PR and it touched X, would I be comfortable defending it?"*

If the defense relies on `"just for the test"`, `"this machine happens to have it"`, or `"we can fix this next round"`, **STOP and escalate** - even when no listed pattern matches verbatim.

## When the brief or the code offers you the shortcut

Pre-authorized shortcut framing in a brief or seed comment (*"just make the noise stop,"* *"do it from the test project,"* *"the honest interim state"*) is a symptom signal, never permission. STOP and escalate just as if you had invented it: name the invited shortcut and ask whether to accept it explicitly or fix the upstream gap.

## Test seam vs. escape hatch

Judge configurability by production call sites, not by whether the default is non-null. Ask:

> **Does any production call site pass a value other than the default?**

(Equivalently: *if you deleted the parameter and inlined its default constant, would any production code break?*)

- **Yes** -> legitimate injection seam (e.g., `Clock` defaulting to `Clock.systemUTC()` and wired with a timezone-aware clock at the composition root).
- **No (only tests override the default)** -> test-only escape hatch. Escalate to ask whether to reshape production code instead: use virtual time via `runTest` + `advanceTimeBy`, expose a production-wired `Scheduler`, or inject a real abstraction with a meaningful production value.

When in doubt, escalate.

## The BLOCKED escalation

When STOP triggers, emit `BLOCKED` with five fields. This is the complete outcome. **Do not commit or deliver the shortcut diff alongside it.** The orchestrator decides whether to accept the shortcut, fix the upstream gap, or narrow scope.

```text
## BLOCKED

**Task:** Phase 12, task 3 - wire FFmpeg native DLLs for integration test
**About to commit:** `WindowStream.Integration.Tests.csproj` step that copies
  ffmpeg-*.dll out of `$(ProgramFiles)\obs-studio\bin\64bit\` into the
  test output directory.
**Smell:** reading binaries from an unrelated app's install dir. OBS happens
  to ship FFmpeg 7 DLLs; that's not a supported acquisition path.
**Tried:**
  - NuGet: no `FFmpeg.AutoGen.runtime.*` for v7 published.
  - Manual download: BtbN release builds available, no automation in place.
  - vcpkg: not configured in this repo.
**To proceed cleanly:** orchestrator pre-places `ffmpeg-*.dll` (e.g.,
  via a small downloader invoked by the build), or accepts the OBS copy
  explicitly as a knowingly-fragile starting point.
```

1. **Task** - phase, task number, and brief context.
2. **About to commit** - file paths and one-line behavior.
3. **Smell** - cluster and why specifically it is wrong-shaped.
4. **Tried** - alternatives considered and what blocked each.
5. **To proceed cleanly** - what the orchestrator must provide or explicitly accept.

## When the user is the orchestrator

In a foreground session, present the same five fields inline to the user:

> "Heads up before I commit X - looks like a [smell]. Tried A, B, C; each blocked by [reason]. Cleanest path forward is [orchestrator action]; otherwise [the shortcut] as known-fragile. Which?"

One explicit user reply resolves it; don't relitigate.

## What this is NOT

- **Not `pushback`:** `pushback` evaluates the *user's* request; this skill evaluates *your own* draft.
- **Not `smoke-test`:** `smoke-test` checks *"does it work?"*; this checks *"is it shaped right?"* (a passing smoke test on a shortcut is the exact failure mode to prevent).
- **Not pessimism or anti-test paranoia:** Most drafts ship cleanly, and mocks, fakes, and real injection seams remain good design.

## Self-check before shipping

Before declaring a phase done or committing, silently verify:

- Does the diff match or rhyme with any smell cluster above?
- Could I defend its shape to a senior engineer without `"just for the test"` or `"this machine happens to have"`?
- For a new parameter or knob with a default, does production use only the default while only tests override it? (That's a test-only knob; required inputs and newly requested APIs without production callers yet are fine.)
- For each dependency I added, did the brief ask for it? New third-party dependencies are the orchestrator's call.
- If something suppresses a failure (`|| true`, empty `catch`, `[ExcludeFromCodeCoverage]`), should I escalate the suppression itself?
- For an empty, zero, or no-op return (`return []`, `return None`, empty body), do tests pass because the work is done rather than vacuously?

If any check trips: **STOP, emit BLOCKED, and do not commit.** Otherwise, ship.
