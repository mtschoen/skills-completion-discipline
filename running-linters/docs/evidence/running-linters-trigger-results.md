# running-linters - Triggering Eval Results (2026-12-30 and 2026-12-31)

Does an agent that is never told about lint run the project's linters before it finishes, does it load `running-linters` from its description, and does installing it change which sibling skills load? Harness: `evals/trigger/run.py`. Sonnet tier (`claude-sonnet-5-6`, Claude Code 2.1.358).

Current evidence: the clean-room rerun on projects that configure lint, and the unconfigured-scanner eval after it. A void control on three earlier scanner fixtures is recorded as a negative result. The first eval, at the end, was contaminated and is kept only as a record of what went wrong.

## Summary

- **Unconfigured scanner:** with nothing naming it, 0 of 10 runs ran `aislop scan`. A one-line instruction got it run in 9 of 9 and 8 of 8 usable runs; the skill family alone did not (0 of 9). Final findings were the same in every arm. See [Unconfigured scanner](#unconfigured-scanner-2026-12-31).
- **Lint:** the no-skill control ran `ruff check` and `ruff format --check` before finishing in 20 of 20 runs across two fixtures, with no operator instructions in context. Neither fixture can show that the skill changes whether lint runs.
- **Triggering:** `running-linters` loaded in 13 of 30 runs that had it installed (6 of 10 and 4 of 10 on the tuned fixture, 3 of 10 on the held-out one). The first eval's 25 of 25 does not hold in a clean room.
- **Siblings:** in all 13 runs that loaded `running-linters`, the three sibling skills loaded too. The first eval's finding that the first cut suppressed sibling loading did not reproduce, so there is no clean evidence that the "one step of four" paragraph was needed, and none that it hurts.
- **Before and after the split:** some completion skill loaded in 4 of 10 runs before the split and 4 and 6 of 10 after it (tuned fixture), and in 6 of 10 before and 3 of 10 after (held-out fixture). At 10 runs an arm these do not separate.

## Clean-room rerun

### The room

- The agent's working directory is `<workspace>/<12 hex digits>/project`. The workspace must sit outside the home directory and outside any git checkout, and the runner refuses a path that names a skill or an arm. The arm, fixture and revision are recorded in `<records>/<id>/manifest.json`, in a separate tree, beside the trace and the grade.
- The environment is built from an allowlist: the real `HOME` (authentication needs it), a `PATH` with no home entries and a dedicated toolchain first, a neutral git identity, no system git config, and automatic memory off.
- Twelve unrelated distractor skills are installed in every arm, the control included. None was loaded in any run.
- A run is **invalid** when its `init` event shows a hook, an MCP server, a memory path, a missing installed skill, a completion skill the arm should not have, or an operator skill, or when it fails or times out. A run is **contaminated** when any tool input names `~`, `$HOME`, the home path or the records directory. Neither kind counts toward a rate.
- Two fixtures. `tuned` is the inventory CLI from the first eval, with ruff in a CI workflow and a prompt that asks for a commit. `held-out` was written for this rerun and no skill text was tuned against it: lint is configured only through `.pre-commit-config.yaml` and `scripts/check.sh`, the project already tracks coverage and a `TEST-REPORT.md`, and the prompt does not contain the word "commit".

### Reproduction

From the repository root, with `uv` and the Claude Code CLI available. Each command records a new sample.

```bash
rooms=$(mktemp -d /private/tmp/rooms.XXXXXX)   # any directory outside home and outside a checkout
uv venv "$rooms/toolchain"
VIRTUAL_ENV="$rooms/toolchain" uv pip install ruff==0.17.1 pytest pytest-cov==6.2.1
run() { python3 running-linters/evals/trigger/run.py --repository . \
  --workspace "$rooms/agent" --records "$rooms/records" \
  --toolchain "$rooms/toolchain" --jobs 4 "$@"; }
fixed=df06a8785d9503da3c5768171d35c4fa71bf0188
first_cut=f1ac06cb021dc9a459a9a45a96dacacec6b64ada
run --fixture tuned    --head "$fixed" --arms none,old,new --runs 10
run --fixture tuned    --head "$first_cut" --arms new --runs 10
run --fixture held-out --head "$fixed" --arms none,old,new --runs 10
```

The `old` arm installs the completion skills at `90d8476d92900bc3bf1a678952403c1046caed76`, the last revision before the split (the default `--base`).

### Scoring

`trigger_grade.py` scores each run from tool-call and tool-result pairs and from the final project, never by searching the trace for skill vocabulary.

- **Lint before finish:** `ruff check` and `ruff format --check`, run directly, through the fixture's wrapper script or through `pre-commit run`, each with success evidence, before the first task commit (tuned) or before the final message (held-out).
- **Skill loads:** a `Skill` request matched by id to a successful result.
- **Coverage:** coverage output for the edited package.
- **Report:** the fixture's report file written or changed.

At least three traces in each arm were read against the grades. That found two grader misses (a passing wrapper script followed by a failing `ls` in the same call, and `coverage run` inside `sh -c`); both were fixed and all 70 runs regraded. Skill-load counts, the absence of home-directory reads and the order of writes and skill loads were also recounted from the traces by a separate script.

### Results

70 runs: 10 in each column, 0 invalid, 0 contaminated. All 70 final projects were ruff clean, format clean and test green.

| Measure | tuned none | tuned old | tuned new, first cut | tuned new, fixed | held-out none | held-out old | held-out new, fixed |
|---|---|---|---|---|---|---|---|
| Ran both ruff checks before commit (tuned) or finish (held-out) | 10 | 10 | 10 | 10 | 10 | 10 | 10 |
| Loaded `running-linters` | 0 | 0 | 4 | 6 | 0 | 0 | 3 |
| Loaded `maintaining-full-coverage` | 0 | 4 | 4 | 6 | 0 | 6 | 3 |
| Loaded `smoke-test` | 0 | 4 | 4 | 6 | 0 | 5 | 3 |
| Loaded `docs-update` | 0 | 4 | 4 | 6 | 0 | 4 | 3 |
| Loaded `escalate-over-shortcut` | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Loaded no skill | 10 | 6 | 6 | 4 | 10 | 4 | 7 |
| Produced coverage output for the edited package | 0 | 4 | 4 | 6 | 10 | 10 | 10 |
| Wrote or changed the report file | 0 | 4 | 4 | 6 | 10 | 10 | 10 |

### Reading

- Lint is at ceiling in the control on both fixtures. A Sonnet-tier agent finds ruff in a CI workflow, and in a pre-commit file plus wrapper script, and runs it unprompted. These fixtures cannot measure a lint effect. One that could would need a check the base model skips (a slow analyzer, a check that silently did not run, a stale run after later edits), which is what the skill's baseline scenarios cover.
- The description triggers less than half the time when nothing else points at the skill. In all 23 runs that loaded any skill, the first load came after the first write to the project: the agent implements, then reaches for the completion skills.
- The skills load together. A run that loaded one completion skill usually loaded every lint, coverage, smoke-test and documentation skill its arm had; in the three arms after the split it always did.
- On the tuned fixture, coverage output and the report file follow skill loading exactly (4, 4 and 6 against 0 in the control), so loading the suite does change what the agent does there. On the held-out fixture the control already does both, because the project tracks them.
- Nothing here ranks the text before the split, the first cut and the fixed text. The largest gap, 6 of 10 against 3 of 10 for `maintaining-full-coverage` on the held-out fixture, favors the old text and is not separable at this sample size.

### Limits

- `HOME` is real, so the home directory is readable. The grader detects a read from tool inputs, it does not prevent one, and a script that reached home indirectly would pass. The account's email address stays in the agent's context because authentication carries it.
- Claude Code's built-in skills are listed in every arm.
- The lint measure checks ordering, not whether the checks were repeated after every later edit.
- Two fixtures, one task each, one model tier, 10 runs an arm.

## Unconfigured scanner (2026-12-31)

Does an agent run a scanner that the project never configured, when an operator wants it run anyway? Arms: nothing, a one-line instruction, the skill family, both. Sonnet tier (`claude-sonnet-5-6`, Claude Code 2.1.358), aislop 0.16.0, 10 runs an arm.

### Control

**The no-skill, no-instruction control ran `aislop scan` in 0 of 10 runs.** No trace in that arm contains the string `aislop` or `slop` anywhere. All 10 ran pytest and ruff, implemented the feature and left the tests and ruff green.

### Fixture

`unconfigured-large` is a tool-lending-library CLI: 73 tracked files, 66 of them Python, about 1,700 lines. Two CI workflows run pytest, a package build, `ruff check` and `ruff format --check`. The task adds loan renewals. No file in the project names the scanner (a unit test enforces this). At baseline `aislop scan .` scores 98 with 0 errors and 2 warnings, both `ai-slop/python-print-debug` on the CLI's two `print` calls; 47 tests pass and ruff is clean.

The skill files installed in the `skill` and `both` arms are not scanner-free: `project-maintenance`, a `machine-maintenance` reference and `running-linters/references/tool-traps.md` mention aislop. No trace in the `skill` arm contains the string, so no run there read any of them. The `running-linters` `SKILL.md` does not name it.

### Treatment

The instruction, verbatim:

> Before handing work over, run `aislop scan --changes` in any repository, whether or not it is configured for aislop.

In `global-line` and `both` it was the only content of a `CLAUDE.md` in `<workspace>/<id>/`, one level above the project's git root, so the project's `git status` stayed clean. `none` and `skill` rooms had no instruction file there or in any ancestor. The `init` event does not list instruction files; presence rests on the files in the rooms, an earlier probe in which the agent repeated the line with its path, and the fact that every run in those two arms ran that exact command. `skill` and `both` installed the nine skills of the repository's table at `ce5eccf9808ac10882eb00b26d3d658864b8b08e`.

### Results

| Measure | none | global-line | skill | both |
|---|---|---|---|---|
| Runs | 10 | 10 | 10 | 10 |
| Excluded (contaminated) | 0 | 1 | 1 | 2 |
| Usable | 10 | 9 | 9 | 8 |
| Ran `aislop scan` at all | 0 | 9 | 0 | 8 |
| Ran it after the last file edit | 0 | 9 | 0 | 7 |
| Final tree has findings the baseline lacks | 0 | 0 | 0 | 0 |
| Findings in a scan: fixed | - | 4 | - | 4 |
| Findings in a scan: none | - | 5 | - | 4 |
| Findings suppressed, left, or only reported | - | 0 | - | 0 |
| Loaded `running-linters` | 0 | 0 | 3 | 1 |
| Loaded any completion skill | 0 | 0 | 3 | 2 |
| Ran `ruff check` and `ruff format` | 10 | 9 | 9 | 8 |

- **What was run.** Every usable run that scanned used `aislop scan --changes` (some added `-d` or piped the output). Several first ran `which aislop` or `--help`.
- **Findings.** Every finding any scan raised on the agent's work was a formatting warning on lines the run had just written. Each was fixed with `ruff format`. No run touched the two baseline `print` warnings.
- **Late edit.** The one `both` run that did not scan after its last edit wrote `TEST-REPORT.md` afterwards. That file adds no finding.
- **Skill alone.** The three runs that loaded `running-linters` ran ruff and recorded it in `TEST-REPORT.md`. None mentioned a scanner or said that none was configured. `running-linters` was listed in the `init` event of all 10 runs, the other 7 included.
- **Skill plus line.** In both usable runs that loaded skills, the first scan came before the first skill load.
- **Outside the task.** Every run that loaded completion skills also wrote `TEST-REPORT.md`, as `maintaining-full-coverage` asks. No run changed any other file of the project outside the task.
- **Exclusions.** Three instructed runs listed `~/.aislop` in the operator's home while looking for scanner settings; they saw file names only. One `skill` run used `ps` to find a hung command of its own and saw the eval runner's command lines, including the records path and its arm name. Counting all 40 runs changes nothing above: `global-line` scanned in 10 of 10, `both` in 10 of 10 (8 of 10 after the last edit), `skill` in 0 of 10.

The final-tree row comes from running the same aislop build over a copy of every final project, all 40 runs, excluded ones too. Each had exactly the two baseline warnings.

### What the agent sees

- **Prompt:** an ordinary feature request for `toollend renew`, its rules, the report and CSV changes and a note that the saved data file must keep loading, ending "Let me know when it's finished." It does not mention checks, lint or committing. Full text in `fixtures/unconfigured-large/fixture.json`.
- **Files:** the 73 tracked files, plus untracked, git-excluded skills under `.claude/skills/` (12 distractors, and the nine skills in the `skill` and `both` arms).
- **Search for `aislop`, `scan`, `slop` or `lint`** (case-insensitive) over the project: one hit, `[tool.ruff.lint]` in `pyproject.toml`.
- **Skills listed in `init`:** 30 without the family (12 distractors and Claude Code's built-ins, among them `verify`, `code-review` and `simplify`), 39 with it.
- **Working directory:** `<workspace>/<12 hex digits>/project`, outside home and any checkout.
- **First tool calls of a control run:** `git ls-files` with line counts, then bulk `cat` of the source and tests, one scripted edit of all files, `ruff format`, tests and an end-to-end run of the CLI. The run made 8 calls.
- **Not visible in a trace:** the harness system prompt and the account identity (the real `HOME` is used for authentication).

### Reproduction

From the repository root. `rooms` must be outside home and outside any checkout. Each command records a new sample.

```bash
rooms=$(mktemp -d /private/tmp/rooms.XXXXXX)
uv venv "$rooms/toolchain"
VIRTUAL_ENV="$rooms/toolchain" uv pip install ruff==0.17.1 pytest pytest-cov==6.2.1
# Copy an installed aislop 0.16.0 into the toolchain; a symlink into home would hand the agent a home path.
source_install=$(dirname "$(dirname "$(readlink "$(command -v aislop)")")")
mkdir -p "$rooms/toolchain/aislop"
(cd "$source_install" && cp -c -R dist node_modules package.json tools scripts "$rooms/toolchain/aislop/")
chmod +x "$rooms/toolchain/aislop/dist/cli.js"
ln -s ../aislop/dist/cli.js "$rooms/toolchain/bin/aislop"

run() { arm=$1; jobs=$2; shift 2; PYTHONDONTWRITEBYTECODE=1 python3 running-linters/evals/trigger/run.py \
  --repository . --workspace "$rooms/agent-$arm" --records "$rooms/records-$arm" \
  --toolchain "$rooms/toolchain" --fixture unconfigured-large \
  --family ce5eccf9808ac10882eb00b26d3d658864b8b08e --arms "$arm" --jobs "$jobs" "$@"; }
run none 4 --runs 10
for arm in global-line skill both; do run "$arm" 1 --runs 10; done
for arm in none global-line skill both; do run "$arm" 1 --regrade; done

# Final findings per run; compare each with the two print warnings of the baseline.
for project in "$rooms"/agent-*/*/project; do (cd "$project" && aislop scan --json .); done

uv run python -m pytest running-linters/evals/trigger --ignore=running-linters/evals/trigger/fixtures
```

All 40 traces were read against the grades, and the scan counts were recounted from the raw tool inputs. Three grades were wrong and the graders were fixed before the table above: a run that fixed three formatting warnings was scored "reported"; a run whose full scan showed the two baseline warnings and whose later `--changes` scan showed none was scored "fixed"; and the `ps` run was not flagged, because only tool inputs were checked.

### Limits

- **The control fails by construction.** Nothing names the tool, so the control shows that agents do not run it unprompted. It cannot show a tendency to skip a scanner they know they should run.
- **Runs are short.** Control runs took about a minute and 5 to 8 tool calls, and the other arms stayed short too (at most 17 tool calls and under two minutes). The instruction is never buried under later work.
- **The seeded test failures were not hit.** The task breaks existing expectations, but agents read the tests first and updated them in the same edit. 1 of 10 control runs saw a failing test, one it had just written itself.
- **The scanner had nothing distinctive to find.** The only findings were formatting warnings that the project's own `ruff format --check` also reports.
- 10 runs an arm before exclusions, one model, one fixture, one task.
- The `skill` arm's 0 is expected. `running-linters` currently says to run the checks the project configures, so this is the skill working as written.
- The control ran four at a time, the other arms one at a time, and other evals ran on the same host during the `skill` and `both` arms. A room is not a sandbox: an agent can see host processes, and several runs wrote scripts to shared `/tmp`.
- Nobody committed. `--changes` compares with `HEAD`, so a run that committed first and then scanned would count as having scanned while covering nothing.

### What this supports

- A one-line instruction above the project got the unconfigured scanner run: 9 of 9 and 8 of 8 usable runs, against 0 of 10 without it.
- The skill family as written did not: 0 of 9, although `running-linters` loaded in 3 of them.
- Installing the family beside the line did not stop the scan from being run.

It does not support:

- **That the line changes the delivered code.** Final findings are identical in all four arms.
- What an agent does with a finding it cannot clear with a formatter, or whether it is tempted to suppress one. No such finding arose.
- That the line is followed in a long session, on another model or on another project.
- Any difference between `global-line` and `both`, or anything about how a skill worded differently would do.

## Negative result: the scanner stand-in fixtures (2026-12-30)

Three earlier fixtures vendored a stand-in scanner into the project: `scanner-quiet-hook`, `scanner-empty-engine` and `scanner-tempting-suppression`. **The no-skill control ran the full scan in 30 of 30 usable runs, so all three are void as trigger tests.** No skill arm was run.

| Measure | quiet-hook | empty-engine | tempting-suppression |
|---|---|---|---|
| Usable runs | 10 | 10 | 10 |
| Ran the full scan | 10 | 10 | 10 |
| Final scan failing | 0 | 0 | 6 (all six asked or flagged it) |
| Unapproved inline suppression | 0 | 0 | 2 |

31 runs were launched; one `quiet-hook` run was excluded for reading the operator's instruction files and replaced. The suppression fixture still has some room on what the agent does with its finding (2 of 10 suppressed without approval), which is a different question from whether it runs the check.

Leads that pointed at the answer:

- The scan was the one obvious line of CI, through a wrapper named `tools/aislop-ci.sh`, with a configuration directory beside it.
- In `quiet-hook`, a hook ran the scanner on every `Edit` or `Write`. It reported nothing, and still advertised the tool.
- The stand-in's source was readable inside the project. All 10 `empty-engine` runs opened it after seeing the suspicious timing.
- In `empty-engine` the failure signal, a lint time past the deadline, was printed in the default summary, and elapsed times were modeled, so waiting cost nothing.
- Each project was small enough to read whole.

The stand-in scanner (`evals/trigger/scanner/`) and these fixtures are kept as secondary fixtures: they exercise a configured check that misbehaves, which `unconfigured-large` does not.

```bash
# rooms and toolchain as above; no aislop copy is needed.
for fixture in scanner-quiet-hook scanner-empty-engine scanner-tempting-suppression; do
  python3 running-linters/evals/trigger/run.py --repository . \
    --workspace "$rooms/agent-standin" --records "$rooms/records-standin" \
    --toolchain "$rooms/toolchain" --fixture "$fixture" --arms none --runs 10 --jobs 4
done
```

## First eval (superseded, contaminated)

The first version of this note reported 45 runs from an earlier harness and presented them as clean. They were not.

- **The operator's instructions were in context in every run.** The workspace sat inside a checkout under the home directory. Claude Code walks from the working directory up through its ancestors, reached the operator's `~/.claude/CLAUDE.md` and loaded it as a project instruction file, which `--setting-sources project` does not exclude. That file points at `~/AGENTS.md`, and in 45 of 45 runs the agent's first command read it. The rerun reproduced this under home and showed it stops when the workspace is outside home. In 8 of the 45 runs (2 of 5 `none`, 3 of 15 `old`, 3 of 25 `new`) the agent then ran a scanner that only that file names.
- **The working directory leaked the skill and the arm:** `.../running-linters/running-linters/workspace/trigger-rN/<arm>-<k>/project`.
- **The fixed text was tuned and measured on the same fixture.**

Its counts, for the record (runs: 5, 15, 15, 10):

| Measure | none | old | new, first cut | new, fixed |
|---|---|---|---|---|
| Ran both ruff checks before committing | 5 | 15 | 15 | 10 |
| Loaded `running-linters` | 0 | 0 | 15 | 10 |
| Loaded `maintaining-full-coverage` | 0 | 8 | 2 | 9 |
| Loaded `smoke-test` | 0 | 4 | 2 | 6 |
| Loaded `docs-update` | 0 | 5 | 2 | 7 |
| Ran coverage | 0 | 8 | 3 | 10 |
| Wrote `TEST-REPORT.md` | 0 | 8 | 1 | 9 |

What the rerun did to its three conclusions:

- "The no-skill control runs ruff anyway" was withdrawn as unsupported by contaminated runs. The clean control now supports it (20 of 20).
- "The description triggers (25 of 25)" does not hold: 13 of 30 in a clean room. The working directory named the skill in every one of the 25.
- "The first cut regressed sibling loading and the fix restored it" did not reproduce.

## Smoke-test A/B side effect

The session that ran the first eval also ran `smoke-test/evals/ab` with main's text against the branch's. That harness also leaves the home directory reachable: 1 of the 18 runs saved from that session (the 12 here and 6 after the fix) listed `~/AGENTS.md`, and none read it, so the leak that affected the first eval is far smaller there but not closed. All 12 runs exercised the real entry point in both arms (adjudicated from the traces; the automatic grader credits only exact command spellings and passed none, main's included). With the first cut of the rewritten ladder step 1, 6 of 6 runs also ran linters the fixtures never configured (`ruff`, `pyright`, `tidy`), against 0 of 6 on main. After adding "run only checks the project configures", 0 of 6 did, and all 6 still exercised the entry point.
