# skills-completion-discipline - Test Report

`2026-12-08`

| Field | Value |
|-------|-------|
| **Status** | PASS |
| **Mode** | best-effort |
| **Tests** | Linux CI matrix: 244 total (159 passed, 0 failed, 85 skipped), plus 50 passing subtests; 2 eval-only suites collected 0 tests under the CI-allowed exit 5 rule |
| **Git** | `d2c4ad5` plus this commit's changes |
| **Coverage** | Not configured or measured; no coverage threshold changed |
| **Lint** | ruff: 0 findings; markdownlint: 0 findings; shellcheck: 0 findings; 0 new suppressions or documented exceptions |
| **Isolation** | Scratch pytest directories; focused Windows cases use isolated Git repositories and synthetic forge responses |

## Suites

| Suite | Passed | Skipped | Subtests passed | Seconds |
| --- | ---: | ---: | ---: | ---: |
| project-maintenance (Linux) | 24 | 0 | 29 | 0.24 |
| wrap (Linux) | 75 | 24 | 0 | 12.51 |
| machine-maintenance (Linux) | 43 | 61 | 0 | 34.91 |
| smoke-test (Linux) | 17 | 0 | 21 | 2.61 |
| machine-maintenance (Windows) | 62 | 42 | 0 | 214.99 |
| Squash-merge regression module (Windows, PowerShell 7.7.0) | 12 | 0 | 0 | 19.91 |

## Commands

```bash
uv sync --locked --offline --python 3.13
markdownlint-cli2 "**/*.md" "!**/.llm-harness/**"
git ls-files -z '*.sh' | xargs -0 shellcheck --severity=error
export RUFF_NO_CACHE=true PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
for skill in docs-update escalate-over-shortcut; do
  (cd "$skill" && ruff check evals/ && ruff format --check evals/ &&
   { python -m pytest -q -p no:cacheprovider evals/ --ignore=evals/scenarios --basetemp "$scratch/linux-$skill" || test "$?" -eq 5; })
done
(cd project-maintenance && ruff check evals/ tests/ && ruff format --check evals/ tests/)
(cd project-maintenance && python -m pytest -q -p no:cacheprovider tests/ --basetemp "$scratch/linux-project")
(cd wrap && ruff check tests/ && ruff format --check tests/)
(cd wrap && python -m pytest -q -p no:cacheprovider tests/ --basetemp "$scratch/linux-wrap")
(cd machine-maintenance && ruff check tests/ && ruff format --check tests/)
(cd machine-maintenance && python -m pytest -q -p no:cacheprovider tests/ --basetemp "$scratch/linux-machine")
(cd smoke-test && ruff check evals/ab/ && ruff format --check evals/ab/)
(cd smoke-test && python -m pytest -q -p no:cacheprovider evals/ab/ --basetemp "$scratch/linux-smoke")
python -m pytest -q -p no:cacheprovider machine-maintenance/tests --basetemp "$scratch/windows"
python -m pytest -q -p no:cacheprovider machine-maintenance/tests/test_windows_squash_merge.py --basetemp "$scratch/focused"
git diff --check
```
