"""Read-only harness configuration checks for the Unix audit."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil


class HarnessAudit:
    def load_json(self, path):
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text())
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            return data
        except (OSError, ValueError) as error:
            self.blocked.append(f"Read JSON {path}: {error}")
            return {}

    def inspect_command(self, command, path, kind):
        if not isinstance(command, str):
            self.blocked.append(f"Command in {path} is not a JSON string")
            return
        try:
            tokens = shlex.split(command)
        except ValueError as error:
            self.finding(
                "harness", kind, "Malformed configured command", path, str(error)
            )
            return
        if not tokens:
            self.finding("harness", kind, "Empty configured command", path)
            return
        executable = os.path.expandvars(os.path.expanduser(tokens[0]))
        if not shutil.which(executable):
            self.finding(
                "harness",
                kind,
                "Configured executable does not resolve",
                path,
                executable,
            )
        # Check literal script arguments without executing shell commands or substitutions.
        for token in tokens[1:]:
            candidate = os.path.expandvars(os.path.expanduser(token))
            if candidate.endswith((".sh", ".py", ".js", ".mjs", ".ps1")):
                if os.path.isabs(candidate) and not Path(candidate).is_file():
                    self.finding(
                        "harness", kind, "Configured script is missing", path, candidate
                    )
                elif not os.path.isabs(candidate):
                    self.blocked.append(
                        f"Relative script requires runtime working-directory inspection: {path}: {token}"
                    )

    def config_value(self, value, expected, path):
        if not isinstance(value, expected):
            self.blocked.append(
                f"Unexpected JSON configuration shape in {path}: expected {expected.__name__}"
            )
            return expected()
        return value

    def harness(self):
        for name in ("settings.json", "settings.local.json"):
            path = self.home / ".claude" / name
            data = self.load_json(path)
            for groups in self.config_value(data.get("hooks", {}), dict, path).values():
                for group in self.config_value(groups, list, path):
                    group = self.config_value(group, dict, path)
                    for hook in self.config_value(group.get("hooks", []), list, path):
                        hook = self.config_value(hook, dict, path)
                        if "timeout" not in hook:
                            self.finding(
                                "harness",
                                "hook_missing_timeout",
                                "Hook has no timeout",
                                path,
                                str(hook.get("command", "")),
                            )
                        if hook.get("type", "command") == "command":
                            self.inspect_command(
                                hook.get("command", ""), path, "hook_missing_command"
                            )
        path = self.home / ".claude.json"
        data = self.load_json(path)
        projects = self.config_value(data.get("projects", {}), dict, path)
        scopes = [data, *projects.values()]
        for scope in scopes:
            scope = self.config_value(scope, dict, path)
            for server in self.config_value(
                scope.get("mcpServers", {}), dict, path
            ).values():
                server = self.config_value(server, dict, path)
                if "command" in server:
                    arguments = self.config_value(server.get("args", []), list, path)
                    if not all(
                        isinstance(value, str)
                        for value in [server["command"], *arguments]
                    ):
                        self.blocked.append(
                            f"MCP command and arguments must be JSON strings in {path}"
                        )
                        continue
                    command = shlex.join([server["command"], *arguments])
                    self.inspect_command(command, path, "mcp_unresolved_command")
        for project in projects:
            if not Path(project).is_dir():
                self.finding(
                    "harness",
                    "stale_project",
                    "Configured project directory is missing",
                    path,
                    project,
                )
        for relative in (
            ".config/opencode/opencode.json",
            ".qwen/settings.json",
            ".codex/config.toml",
            ".pr-crew/config.toml",
            ".claude/settings.json",
        ):
            path = self.home / relative
            if not path.exists():
                continue
            try:
                text = path.read_text()
            except OSError as error:
                self.blocked.append(f"Read {path}: {error}")
                continue
            if re.search(r"gpt-5\.6|terra|[a-z0-9.]+-fast\b", text, re.I):
                self.finding(
                    "harness",
                    "harness_retired_model_ids",
                    "Retired or -fast model ID",
                    path,
                    "Matched retired model policy",
                )
