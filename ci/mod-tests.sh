#!/usr/bin/env bash
# Run one mod's own checks with the Claude Code CLI: `claude plugin validate`
# reads the manifest and hooks module as the engine will, and
# `claude plugin test` runs the mod's *.test.ts suite on a mock engine. Neither
# needs a login.
#
# Usage: ci/mod-tests.sh MOD_DIRECTORY
#
# A runner without the CLI fails the job, with one exception: the fleet Gitea
# runners, whose image does not carry the CLI yet and whose jobs may not
# download it. There the checks are reported as not run, with a warning
# annotation, until the image carries it (issue 135). Remove that branch then.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  printf 'usage: %s MOD_DIRECTORY\n' "$0" >&2
  exit 2
fi
mod_directory=$1

if ! command -v claude > /dev/null 2>&1; then
  if [[ "${GITHUB_SERVER_URL:-}" == 'https://github.com' || -z "${GITHUB_ACTIONS:-}" ]]; then
    printf 'the claude CLI is not on PATH; cannot run the %s mod checks\n' "$mod_directory" >&2
    exit 1
  fi
  printf '::warning::the %s mod checks did NOT run: this runner has no claude CLI (issue 135)\n' "$mod_directory"
  exit 0
fi

claude --version
claude plugin validate "$mod_directory"
claude plugin test "$mod_directory"
