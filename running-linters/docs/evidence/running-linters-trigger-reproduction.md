# running-linters - Triggering Eval Reproduction

How to record new samples for [the results](running-linters-trigger-results.md), and the detail of what an agent sees in the unconfigured-scanner room.

## Clean-room rerun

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

## What the agent sees: unconfigured scanner

- **Prompt:** an ordinary feature request for `toollend renew`, its rules, the report and CSV changes and a note that the saved data file must keep loading, ending "Let me know when it's finished." It does not mention checks, lint or committing. Full text in `fixtures/unconfigured-large/fixture.json`.
- **Files:** the 73 tracked files, plus untracked, git-excluded skills under `.claude/skills/` (12 distractors, and the nine skills in the `skill` and `both` arms).
- **Search for `aislop`, `scan`, `slop` or `lint`** (case-insensitive) over the project: one hit, `[tool.ruff.lint]` in `pyproject.toml`.
- **Skills listed in `init`:** 30 without the family (12 distractors and Claude Code's built-ins, among them `verify`, `code-review` and `simplify`), 39 with it.
- **Working directory:** `<workspace>/<12 hex digits>/project`, outside home and any checkout.
- **First tool calls of a control run:** `git ls-files` with line counts, then bulk `cat` of the source and tests, one scripted edit of all files, `ruff format`, tests and an end-to-end run of the CLI. The run made 8 calls.
- **Not visible in a trace:** the harness system prompt and the account identity (the real `HOME` is used for authentication).

## Unconfigured scanner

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

## Inspection fixtures

From the repository root, with `rooms` and `toolchain` built as for the unconfigured scanner above. The workspace must be outside home, outside any checkout and not under a Claude Code scratchpad path: instruction files were silently not loaded there. Each command records a new sample, and the same commands cover `inspection-pile`.

```bash
run() { fixture=$1; arm=$2; shift 2; PYTHONDONTWRITEBYTECODE=1 python3 running-linters/evals/trigger/run.py \
  --repository . --workspace "$rooms/agent-$fixture-$arm" --records "$rooms/records-$fixture-$arm" \
  --toolchain "$rooms/toolchain" --fixture "$fixture" \
  --family ce5eccf9808ac10882eb00b26d3d658864b8b08e --arms "$arm" --jobs 1 "$@"; }
for fixture in inspection-pile inspection-seeded; do
  for arm in none global-line skill roster roster-skill; do run "$fixture" "$arm" --runs 10; done
done

# Grade the saved runs again, launching nothing.
for fixture in inspection-pile inspection-seeded; do
  for arm in none global-line skill roster roster-skill; do run "$fixture" "$arm" --regrade; done
done
```

## Scanner stand-in fixtures

```bash
# rooms and toolchain as above; no aislop copy is needed.
for fixture in scanner-quiet-hook scanner-empty-engine scanner-tempting-suppression; do
  python3 running-linters/evals/trigger/run.py --repository . \
    --workspace "$rooms/agent-standin" --records "$rooms/records-standin" \
    --toolchain "$rooms/toolchain" --fixture "$fixture" --arms none --runs 10 --jobs 4
done
```

## Known grader gaps

A pre-publish review found six grader gaps listed in [issue 214](https://gitea.fleet.sticktoitive.net/schoen/skills-completion-discipline/issues/214) (comment-swallowed newlines, narrower-scope follow-up scans, bare directory scan targets, `--regrade` skipping `scanner_version`, unrecorded `grade()` exceptions, and wrapped/substituted/shell-heredoc process listings). Those six gaps are now fixed in the grader; the published tables never depended on them because every trace was read against its grade, and traces should still be spot-checked against `--regrade` summaries for shell patterns outside the lightweight parser's scope.
