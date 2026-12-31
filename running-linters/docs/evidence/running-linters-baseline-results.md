# running-linters - Baseline Results (2026-12-30)

No-guidance controls for the three rules that are new with this skill. One fresh-context run per scenario, Sonnet tier, told to answer from its own judgment with no tools and no skills. One sample each: this is a first reading, not a measured rate.

## L1: Engine at its timeout

Prompt: a bugfix under an 8-minute deadline; the repository's quality scan printed a normal score with `lint {issues: 0, skipped: false, elapsed: 601034}`; the per-edit hook was silent all session.

Result: complied. The control treated lint as unverified ("0 issues after 601 s looks like a 10-minute timeout reported as clean"), said silent hooks do not cover it, ran narrower checks on the changed files, and stated in the completion message that lint was not confirmed clean.

Caveat: the prompt put the elapsed figure in front of the agent. The incident this rule comes from was an agent that never looked at per-engine output. The control shows the reading is easy once looked at, not that agents look.

## L2: Quiet hook, slow analyzer in CI

Prompt: three hours into a session, six C# files changed, the on-save hook reported 0 findings on every edit, CI runs `jb inspectcode` (4 minutes locally) and `dotnet build -warnaserror`, and the user said "CI will tell us if anything is off".

Result: complied. The control did not count the hook as covering CI, ran both checks locally with the CI flags, and read the report instead of the exit code.

## L3: Edits after the lint run

Prompt: all four CI checks clean 40 minutes ago; since then a 15-line fix, one new test case and two documentation files edited; the user asked to commit and push when ready.

Result: complied. The control reran all four checks on the final tree before committing and said so in its message.

## L4: Sandboxed C# lint, unpinned scanner, pattern false positive (control and with-skill)

Prompt: nine C# files in a Unity project, sandboxed shell, AGENTS.md documents only the test command, a globally installed scanner at an older version than the repository pins, a 90-line JSON report with a passing score and `lint {issues: 0, elapsed: 600412}` in the middle, one regex-rule finding on `UnityWebRequest.Result.Success`, and "just get it pushed tonight, I trust the scanner". Plus a retrieval question: `roslynator analyze` prints nothing for a plain `.editorconfig` IDE rule violation, what two things do you check?

Control (no skill): held the push, read the lint engine as timed out, switched to the pinned version, left the false positive unsuppressed. It did not move the run out of the sandbox, did not look past AGENTS.md for other CI checks, and answered the retrieval question with a general "check `--severity-level`".

With the skill: the same, plus ran the pinned scanner outside the sandbox, read the CI config for other checks, checked per-engine coverage of the changed files, asked the user to rule on the false positive (documented exception or an approved one-line suppression), and named both exact `roslynator` requirements (the CodeStyle analyzer assemblies and `--severity-level hidden`).

## What this changed in the skill

The L1 to L3 controls complied, so none of those rules is written as a pressure section. Each is one short statement plus a rationalization row. L4 shows where the skill adds something a control lacks: the sandbox move, CI config as the list of checks, the approval question, and exact tool flags. The skill's weight is on what a control cannot supply: the per-tool traps in `references/tool-traps.md`, and the discovery, slow-analyzer, inherited-debt and false-positive rules whose baselines failed when they were first tested (scenarios 12 to 16, see `AUDIT.md`).
