# running-linters - Triggering Eval Results (2026-12-30)

Does an agent that is never told about lint run the project's linters before it finishes, does it load `running-linters` from its description, and does installing it change which sibling skills load? Harness: `evals/trigger/run.py`. Sonnet tier (`claude-sonnet-5-6`, Claude Code 2.1.358).

This note holds two evals. The clean-room rerun is the current evidence. The first eval, further down, was contaminated and is kept only as a record of what went wrong.

## Summary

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
