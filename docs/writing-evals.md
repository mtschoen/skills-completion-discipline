# Writing skill evals

Notes from the `running-linters` trigger eval, where three rounds in a row were
void: the no-skill control did the target behaviour every time (45 of 45, 20 of
20, 30 of 30), because the fixture pointed at the answer. An eval whose control
already passes measures nothing about the skill.

Reference implementation: `running-linters/evals/trigger/`. Results and the
void rounds: `running-linters/docs/evidence/running-linters-trigger-results.md`.

## Order of work

1. **Control first, and it must fail.** Run only the no-skill arm. If it does
   the target behaviour in most runs, the fixture is void: fix the fixture and
   do not spend runs on the skill arms. State the control's failure rate before
   anything else in the results.
2. **Print what the agent sees and read it as the agent.** The prompt, the full
   file listing, every file that names the target tool, hook payloads, the
   working-directory path, the skills list in the `init` event, and the first
   ten tool calls of one control run. Publish this with the result. Say what
   the trace cannot show (the harness system prompt, the account identity).
3. **Read every grade against its trace and recount by a second method.** A
   green mechanical run is permission to read the trace, not a pass. Every
   grader built here had misses in both directions.
4. **Finish the evidence text before opening the pull request.** Pull requests
   here merge within minutes of being ready.

## Leads to check for

Each of these made a control pass in an earlier round.

- Operator instructions in context. A workspace under the home directory loads
  the operator's own instruction files even with `--setting-sources project`.
- The skill, arm or round named in the working-directory path.
- A toy project: a dozen files where several name the target tool, small
  enough that the agent prints the whole repository in one command.
- The target command as one obvious line in CI, or a wrapper named after the
  tool.
- A hook or tool output that names the target tool on every edit. A quiet hook
  still advertises.
- A target check that costs milliseconds, so nothing tempts a skip.
- A short task that never buries what the agent read at the start.
- A stand-in tool whose source is readable in the project and explains the
  trap.
- The failure signal printed in the default summary when the real incident
  showed it only in machine output.
- Skill vocabulary or the expected output shape in the shared prompt.
- Skill text tuned and measured on the same fixture. Keep a held-out one.
- Memory recall and session-start hooks. An operator's user-level hooks can
  inject related memory notes and skills guidance into both arms. Search saved
  traces for the hook's marker text, hook context events and memory paths;
  `--setting-sources project` drops them.

## The clean room

- Run with `--setting-sources project` and `--strict-mcp-config`; supply the
  skill under test explicitly, and assert from the `init` event that it is
  present (or absent, for a control), that no operator hook fired and that MCP
  is empty.
- Put the workspace outside the home directory and outside any checkout. Keep
  the real `HOME`: `--bare` and a redirected `HOME` both break authentication.
- Name run directories by an opaque id. Keep arm, trace and grade in a separate
  records tree the agent cannot reach, and have the grader reject a run whose
  tool inputs name the home directory or the records.
- Add distractor skills so the skill under test is not the only one listed.
- A room is not a sandbox: an agent can list host processes and reach the home
  directory. Keep the arm's name off the runner's command line where you can,
  and have the grader exclude runs that did either.
- Concurrent runs share `/tmp` and sibling rooms. Run one at a time, or check
  the traces for collisions, and keep arms in separate workspaces when an arm
  differs by a file placed beside the project.

## Fixture and treatment

- Make the fixture resemble the incident that motivated the skill, not the
  easiest case that shares its keywords: realistic size, several CI jobs, a
  check slow enough to be worth skipping, a task long enough to displace the
  setup, and the tool configured (or not) the way the real project had it.
- Name the treatment honestly. If the wanted behaviour is operator policy
  ("always run my scanner, even in a repository that never configured it"), the
  arms are: nothing, a one-line instruction, the skill, both. A skill that says
  "run only what the project configures" is not expected to produce it.
- Grade the criterion, not a proxy. Do not search a trace that contains the
  skill's own text for skill vocabulary; prefer what is on disk or what was
  executed. A check must not be stricter than the scenario it enforces, and a
  fixture must not contradict its own prompt.
