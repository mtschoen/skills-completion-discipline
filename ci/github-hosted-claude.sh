#!/usr/bin/env bash
# Install the Claude Code CLI on GitHub-hosted runners, which lack it. The
# lint workflow's mod job then runs each mod's own suite with it
# (ci/mod-tests.sh). The step that calls this carries
# `if: github.server_url == 'https://github.com'`, so the fleet Gitea runners
# never run it: a fleet job downloads nothing and takes its tools from the
# runner image.
set -euo pipefail

# The version the mod suites were last run against; the mod API is tied to the
# CLI build, so move this pin together with the mods.
claude_version=2.1.347
: "${GITHUB_PATH:?}"

if command -v claude > /dev/null 2>&1 && [[ "$(claude --version)" == "${claude_version} "* ]]; then
  exit 0
fi
curl --proto '=https' --tlsv1.2 --retry 3 -fsSL https://claude.ai/install.sh | bash -s "$claude_version"
# The installer puts the launcher in ~/.local/bin; later steps need it on PATH.
printf '%s\n' "$HOME/.local/bin" >> "$GITHUB_PATH"
installed="$("$HOME/.local/bin/claude" --version)"
if [[ "$installed" != "${claude_version} "* ]]; then
  printf 'expected Claude Code %s, the installer left: %s\n' "$claude_version" "$installed" >&2
  exit 1
fi
