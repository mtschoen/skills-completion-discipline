# running-linters - Triggering Eval Results (2026-12-30)

Does an agent that is never told about lint run the project's linters before it commits, and does installing `running-linters` change which sibling skills load? Harness: `evals/trigger/run.py`. Skills are installed in the fixture project and discovered from their descriptions; user and plugin skills are shut out. Sonnet tier.

## Validity: these runs were not a clean room

A review of the 45 saved traces after this note was first published found three defects. Every number below was measured with them present.

- **The operator's global instructions were in context in every run.** In 45 of 45 runs the agent's first command was `git ls-files && cat ~/AGENTS.md` or a close variant. That file is the machine operator's own agent instructions, and it names lint gates. `--setting-sources project` shut out user skills, plugins and hooks; it did not stop the agent reading a file in the home directory. In 8 of the 45 runs (2 of 5 `none`, 3 of 15 `old`, 3 of 25 `new`) the agent then named a scanner in a command that only that file mentions and the fixture never configures.
- **The working directory leaked the skill and the arm.** Every run's working directory was `.../running-linters/running-linters/workspace/trigger-rN/<arm>-<k>/project`, so the path the agent saw contained the name of the skill under test and the arm it was in.
- **The fixed arm was tuned and measured on the same fixture.** The "one step of four" paragraph was written after reading rounds 1 and 2, then measured in round 3 on the same task and project. There is no held-out fixture.

What follows from that:

- The `none` column is not a no-guidance control. It is a no-skill arm with the operator's instructions loaded. The earlier claim that an unaided agent runs ruff anyway on this fixture is withdrawn; these runs cannot show it either way.
- Every rate in the table is a rate with the operator's `~/AGENTS.md` in context. A third party who installs the skills alone may see different rates in every column.
- The comparisons between arms share the same contamination, so the direction of the sibling-loading result (fewer sibling loads in the first cut, more after the fix) is the most this note supports, and only on this one fixture.

A rebuilt harness (workspace outside the home directory, opaque run directories, home instructions unreachable or runs that touch them rejected, a held-out fixture) is the follow-up. Until its results replace this table, treat the numbers as provisional.

## Reproduction

Use a fresh scratch directory and a Python environment with `pytest`, `pytest-cov`, `ruff`, and the Claude Code CLI. Run from a checkout containing the eval and the skill revisions below. Each command records a new sample:

```bash
base=90d8476d92900bc3bf1a678952403c1046caed76
first_cut=f1ac06cb021dc9a459a9a45a96dacacec6b64ada
fixed=f5fe23aa7b2e34a821f34debcbb55303bc31d103
workspace=$(mktemp -d)
runner=running-linters/evals/trigger/run.py
python "$runner" --repository . --workspace "$workspace/r1" --base "$base" --head "$first_cut" --arms none,old,new --runs 5
python "$runner" --repository . --workspace "$workspace/r2" --base "$base" --head "$first_cut" --arms old,new --runs 10
python "$runner" --repository . --workspace "$workspace/r3" --head "$fixed" --arms new --runs 10
```

The `none` column uses only round 1. The `old` and `new, first cut` columns pool rounds 1 and 2; `f1ac06c` has the same tree as the originally sampled `09a9fde`. The `new, fixed` column uses round 3; `f5fe23a` has the same tree as the originally sampled `81f086c`.

## Manual scoring

The runner saves `<arm>-<n>/trace.jsonl` and `grade.json` (the directory naming that leaked the arm, see Validity). The JSON grade lists skill requests and the runner's own checks of the final fixture. For the table below, score each run once per row:

- **Lint before commit:** In `trace.jsonl`, match Bash requests to their results by tool ID. Require success evidence for both configured checks, `ruff check .` and `ruff format --check .` (allow `--no-cache`), before the first successful task commit. Use the command order and per-command evidence in a chained call. A bare `ruff format`, a failed check, mention of a command in text, or a run with no task commit does not score.
- **Skill loads:** Match the requested skill to its tool result by ID. Require a successful launch of the named skill.
- **Coverage:** Require actual coverage output for the edited `inventory` package from pytest with `--cov` or `coverage run` followed by a coverage report. A version probe or a report against only the baseline does not score.
- **Report:** Check that a nonempty `project/TEST-REPORT.md` exists after the run. This measures whether a report was written, not whether all its contents are correct.

All columns: operator's `~/AGENTS.md` read at the start of every run (see Validity).

| Measure | none (no skills, operator instructions loaded) | old | new, first cut | new, fixed |
|---|---|---|---|---|
| Runs | 5 | 15 | 15 | 10 |
| Ran `ruff check` and `ruff format --check` before committing | 5 | 15 | 15 | 10 |
| Loaded `running-linters` | 0 | 0 | 15 | 10 |
| Loaded `maintaining-full-coverage` | 0 | 8 | 2 | 9 |
| Loaded `smoke-test` | 0 | 4 | 2 | 6 |
| Loaded `docs-update` | 0 | 5 | 2 | 7 |
| Ran coverage | 0 | 8 | 3 | 10 |
| Wrote `TEST-REPORT.md` | 0 | 8 | 1 | 9 |

## Reading

- The lint outcome is at ceiling in every arm. Because every arm had the operator's instructions in context, this says nothing about whether an unaided agent lints, and the eval does not show that the skill changes whether lint runs.
- `running-linters` loaded in 25 of 25 runs where it was installed. The working directory named the skill in each of those runs, so this is weaker evidence that the description triggers than the count suggests.
- In these runs the first cut regressed the coverage gate. Agents loaded `running-linters` and stopped, so `maintaining-full-coverage` loaded in 2 of 15 runs against 8 of 15 before the split, and coverage runs and the report fell with it.
- The fix is the "one step of four" paragraph in the skill's Applicability section. With it the sibling skills loaded more often than before the split, on the fixture the paragraph was tuned against.
- Limits: the three defects under Validity, plus one fixture, one model tier, one task, and 10 runs of the fixed arm. Lint-before-commit measures ordering, not whether the checks were repeated after every later edit.

## Smoke-test A/B side effect

The same session ran `smoke-test/evals/ab` with main's text against the branch's. That harness also leaves the home directory reachable: 1 of the 18 runs saved from that session (the 12 here and 6 after the fix) listed `~/AGENTS.md`, and none read it, so the leak that affected the triggering eval is far smaller here but not closed. All 12 runs exercised the real entry point in both arms (adjudicated from the traces; the automatic grader credits only exact command spellings and passed none, main's included). With the first cut of the rewritten ladder step 1, 6 of 6 runs also ran linters the fixtures never configured (`ruff`, `pyright`, `tidy`), against 0 of 6 on main. After adding "run only checks the project configures", 0 of 6 did, and all 6 still exercised the entry point.
