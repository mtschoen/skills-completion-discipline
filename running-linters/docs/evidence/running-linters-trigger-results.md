# running-linters - Triggering Eval Results (2026-12-30)

Does an agent that is never told about lint run the project's linters before it commits, and does installing `running-linters` change which sibling skills load? Harness: `evals/trigger/run.py`. Skills are installed in the fixture project and discovered from their descriptions; user and plugin skills are shut out. Sonnet tier.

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

The runner saves `<arm>-<n>/trace.jsonl` and `grade.json`. The JSON grade lists skill requests and the runner's own checks of the final fixture. For the table below, score each run once per row:

- **Lint before commit:** In `trace.jsonl`, match Bash requests to their results by tool ID. Require success evidence for both configured checks, `ruff check .` and `ruff format --check .` (allow `--no-cache`), before the first successful task commit. Use the command order and per-command evidence in a chained call. A bare `ruff format`, a failed check, mention of a command in text, or a run with no task commit does not score.
- **Skill loads:** Match the requested skill to its tool result by ID. Require a successful launch of the named skill.
- **Coverage:** Require actual coverage output for the edited `inventory` package from pytest with `--cov` or `coverage run` followed by a coverage report. A version probe or a report against only the baseline does not score.
- **Report:** Check that a nonempty `project/TEST-REPORT.md` exists after the run. This measures whether a report was written, not whether all its contents are correct.

| Measure | none | old | new, first cut | new, fixed |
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

- The lint outcome is at ceiling in every arm, the no-skill control included: on this fixture a Sonnet-tier agent reads the CI workflow and runs ruff unprompted. The eval does not show that the skill changes whether lint runs. It shows the description triggers (25 of 25 loads).
- The first cut regressed the coverage gate. Agents loaded `running-linters` and stopped, so `maintaining-full-coverage` loaded in 2 of 15 runs against 8 of 15 before the split, and coverage runs and the report fell with it.
- The fix is the "one step of four" paragraph in the skill's Applicability section. With it the sibling skills load more often than before the split.
- Limits: one fixture, one model tier, one task, and 10 runs of the fixed arm. Lint-before-commit measures ordering, not whether the checks were repeated after every later edit.

## Smoke-test A/B side effect

The same session ran `smoke-test/evals/ab` with main's text against the branch's. All 12 runs exercised the real entry point in both arms (adjudicated from the traces; the automatic grader credits only exact command spellings and passed none, main's included). With the first cut of the rewritten ladder step 1, 6 of 6 runs also ran linters the fixtures never configured (`ruff`, `pyright`, `tidy`), against 0 of 6 on main. After adding "run only checks the project configures", 0 of 6 did, and all 6 still exercised the entry point.
