#!/usr/bin/env bash
# Run one mod's own checks with the Claude Code CLI: `claude plugin validate`
# reads the manifest and hooks module as the engine will, and
# `claude plugin test` runs the mod's *.test.ts suite on a mock engine. Neither
# needs a login.
#
# Usage: ci/mod-tests.sh MOD_DIRECTORY
#
# A missing CLI fails the job. GitHub-hosted runners install it first
# (ci/github-hosted-claude.sh); the fleet runner image carries it.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf 'usage: %s MOD_DIRECTORY\n' "$0" >&2
  exit 2
fi
mod_directory=$1

if ! command -v claude > /dev/null 2>&1; then
  printf 'the claude CLI is not on PATH; cannot run the %s mod checks\n' "$mod_directory" >&2
  exit 1
fi

claude --version
claude plugin validate "$mod_directory"
claude plugin test "$mod_directory"
